"""Agent-Brain workflow core operators:
- Local offline RAG knowledge-base indexing & BM25 retrieval with citations
- Multi-class intent/question classifier router
- Schema-driven structured parameter extractor
- Multi-branch variable aggregator & list operator
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
import time
from collections import Counter
from pathlib import Path
from typing import Any

from astronverse.actionlib.atomic import atomicMg

_TOKEN_RE = re.compile(r"[a-zA-Z0-9_]+|[\u4e00-\u9fff]")


def _tokenize(text: str) -> list[str]:
    raw = str(text or "").lower()
    tokens = _TOKEN_RE.findall(raw)
    # Add CJK bigrams for stronger Chinese phrase recall
    bigrams: list[str] = []
    for i in range(len(tokens) - 1):
        if len(tokens[i]) == 1 and len(tokens[i + 1]) == 1 and ord(tokens[i]) > 127 and ord(tokens[i + 1]) > 127:
            bigrams.append(tokens[i] + tokens[i + 1])
    return tokens + bigrams


def _chunk_text(text: str, chunk_size: int = 400, overlap: int = 60) -> list[str]:
    s = str(text or "").strip()
    if not s:
        return []
    size = max(80, int(chunk_size))
    ov = max(0, min(int(overlap), size // 2))
    chunks: list[str] = []
    start = 0
    while start < len(s):
        end = min(len(s), start + size)
        chunks.append(s[start:end].strip())
        if end >= len(s):
            break
        start = max(start + 1, end - ov)
    return [c for c in chunks if c]


class LocalKnowledgeBase:
    """Zero-dependency SQLite-backed offline RAG store with BM25 ranking and source citations."""

    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path).expanduser().resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS kb_chunks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    kb_name TEXT NOT NULL,
                    doc_id TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT '',
                    chunk_index INTEGER NOT NULL,
                    content TEXT NOT NULL,
                    tokens_json TEXT NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        return conn

    def ingest_document(
        self,
        kb_name: str,
        doc_id: str,
        content: str,
        source: str = "",
        chunk_size: int = 400,
        overlap: int = 60,
    ) -> dict[str, Any]:
        kb = str(kb_name or "default").strip() or "default"
        did = str(doc_id or f"doc_{int(time.time())}").strip()
        chunks = _chunk_text(content, chunk_size=chunk_size, overlap=overlap)
        now = time.time()
        with self._connect() as conn:
            conn.execute("DELETE FROM kb_chunks WHERE kb_name = ? AND doc_id = ?", (kb, did))
            for idx, ch in enumerate(chunks):
                toks = _tokenize(ch)
                conn.execute(
                    """
                    INSERT INTO kb_chunks (kb_name, doc_id, source, chunk_index, content, tokens_json, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (kb, did, str(source or did), idx, ch, json.dumps(toks, ensure_ascii=False), now),
                )
        return {"ok": True, "kb_name": kb, "doc_id": did, "chunk_count": len(chunks)}

    def search(self, kb_name: str, query: str, top_k: int = 5) -> dict[str, Any]:
        kb = str(kb_name or "default").strip() or "default"
        q_tokens = _tokenize(query)
        if not q_tokens:
            return {"ok": True, "kb_name": kb, "query": query, "hits": []}
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM kb_chunks WHERE kb_name = ?", (kb,)).fetchall()
        if not rows:
            return {"ok": True, "kb_name": kb, "query": query, "hits": []}

        docs_tokens = [json.loads(r["tokens_json"]) for r in rows]
        n_docs = len(docs_tokens)
        avgdl = sum(len(t) for t in docs_tokens) / max(1, n_docs)
        df: Counter[str] = Counter()
        for toks in docs_tokens:
            for tok in set(toks):
                df[tok] += 1

        k1, b = 1.5, 0.75
        scored: list[tuple[float, sqlite3.Row]] = []
        for row, toks in zip(rows, docs_tokens):
            tf = Counter(toks)
            dl = len(toks) or 1
            score = 0.0
            for qt in set(q_tokens):
                f = tf.get(qt, 0)
                if f <= 0:
                    continue
                idf = math.log(1.0 + (n_docs - df[qt] + 0.5) / (df[qt] + 0.5))
                score += idf * ((f * (k1 + 1.0)) / (f + k1 * (1.0 - b + b * dl / avgdl)))
            if score > 0:
                scored.append((score, row))

        scored.sort(key=lambda pair: pair[0], reverse=True)
        hits = [
            {
                "doc_id": str(r["doc_id"]),
                "source": str(r["source"]),
                "chunk_index": int(r["chunk_index"]),
                "score": round(sc, 4),
                "content": str(r["content"]),
            }
            for sc, r in scored[: max(1, int(top_k))]
        ]
        return {"ok": True, "kb_name": kb, "query": query, "hit_count": len(hits), "hits": hits}


class AgentBrainExt:
    """Visual AI Agent workflow operators (RAG retrieval, classifier, parameter extractor, aggregator)."""

    @staticmethod
    @atomicMg.atomic(
        "AgentBrainExt",
        inputList=[
            atomicMg.param("kb_name", types="Str"),
            atomicMg.param("doc_id", types="Str"),
            atomicMg.param("content", types="Str"),
            atomicMg.param("source", types="Str", required=False),
            atomicMg.param("chunk_size", types="Int", required=False),
            atomicMg.param("db_path", types="Str", required=False),
        ],
        outputList=[atomicMg.param("ingest_result", types="Dict")],
    )
    def kb_ingest_document(
        kb_name: str,
        doc_id: str,
        content: str,
        source: str = "",
        chunk_size: int = 400,
        db_path: str = "",
    ) -> dict[str, Any]:
        """Slice and index a document into the local offline RAG knowledge base."""
        p = Path(db_path) if db_path else (Path.home() / ".astron-rpa" / "local_kb.sqlite3")
        return LocalKnowledgeBase(p).ingest_document(
            kb_name=kb_name, doc_id=doc_id, content=content, source=source, chunk_size=chunk_size
        )

    @staticmethod
    @atomicMg.atomic(
        "AgentBrainExt",
        inputList=[
            atomicMg.param("kb_name", types="Str"),
            atomicMg.param("query", types="Str"),
            atomicMg.param("top_k", types="Int", required=False),
            atomicMg.param("db_path", types="Str", required=False),
        ],
        outputList=[atomicMg.param("retrieval_result", types="Dict")],
    )
    def kb_retrieve(kb_name: str, query: str, top_k: int = 5, db_path: str = "") -> dict[str, Any]:
        """Retrieve top-K relevant document chunks with citations from the local offline RAG store."""
        p = Path(db_path) if db_path else (Path.home() / ".astron-rpa" / "local_kb.sqlite3")
        return LocalKnowledgeBase(p).search(kb_name=kb_name, query=query, top_k=top_k)

    @staticmethod
    @atomicMg.atomic(
        "AgentBrainExt",
        inputList=[
            atomicMg.param("text", types="Str"),
            atomicMg.param("categories", types="Dict"),
            atomicMg.param("default_category", types="Str", required=False),
        ],
        outputList=[atomicMg.param("classification", types="Dict")],
    )
    def classify_intent(
        text: str,
        categories: dict[str, list[str]],
        default_category: str = "other",
    ) -> dict[str, Any]:
        """Classify user/business text into one of the configured intent routes with confidence scores."""
        s = str(text or "").lower()
        t_set = set(_tokenize(s))
        scores: dict[str, float] = {}
        matched_map: dict[str, list[str]] = {}
        for cat, cues in (categories or {}).items():
            hits: list[str] = []
            sc = 0.0
            for cue in cues or []:
                c_low = str(cue).strip().lower()
                if not c_low:
                    continue
                if c_low in s:
                    hits.append(str(cue))
                    sc += 2.0
                else:
                    overlap = t_set & set(_tokenize(c_low))
                    if overlap:
                        sc += 0.5 * len(overlap)
            scores[str(cat)] = round(sc, 3)
            matched_map[str(cat)] = hits

        best_cat = default_category
        best_score = 0.0
        for cat, sc in scores.items():
            if sc > best_score:
                best_cat, best_score = cat, sc
        total = sum(scores.values()) or 1.0
        confidence = round(best_score / total, 3) if best_score > 0 else 0.0
        return {
            "ok": True,
            "category": best_cat,
            "confidence": confidence,
            "matched_keywords": matched_map.get(best_cat, []),
            "scores": scores,
        }

    @staticmethod
    @atomicMg.atomic(
        "AgentBrainExt",
        inputList=[
            atomicMg.param("text", types="Str"),
            atomicMg.param("schema", types="List"),
        ],
        outputList=[atomicMg.param("extracted", types="Dict")],
    )
    def extract_parameters(text: str, schema: list[dict[str, Any]]) -> dict[str, Any]:
        """Extract typed structured parameters from free-form text according to field schema definitions."""
        src = str(text or "")
        result: dict[str, Any] = {}
        missing: list[str] = []

        for field in list(schema or []):
            if not isinstance(field, dict):
                continue
            name = str(field.get("name") or "").strip()
            if not name:
                continue
            ftype = str(field.get("type") or "str").strip().lower()
            pattern = str(field.get("pattern") or "").strip()
            labels = [str(x) for x in (field.get("labels") or [name])]
            val: Any = None

            if pattern:
                m = re.search(pattern, src)
                if m:
                    val = m.group(1) if m.lastindex else m.group(0)
            if val is None:
                if ftype == "email":
                    m = re.search(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", src)
                    val = m.group(0) if m else None
                elif ftype == "phone":
                    m = re.search(r"\b1[3-9]\d{9}\b", src)
                    val = m.group(0) if m else None
                elif ftype == "date":
                    m = re.search(r"\b\d{4}[-/.年]\d{1,2}[-/.月]\d{1,2}日?\b", src)
                    val = m.group(0) if m else None
                else:
                    for lbl in labels:
                        m = re.search(rf"{re.escape(lbl)}\s*[:：=是为]\s*([^\s,，。；;\n]+)", src, re.I)
                        if m:
                            val = m.group(1).strip()
                            break

            if val is not None:
                if ftype == "int":
                    digits = re.search(r"-?\d+", str(val).replace(",", ""))
                    val = int(digits.group(0)) if digits else None
                elif ftype in {"float", "number", "amount"}:
                    digits = re.search(r"-?\d+(?:\.\d+)?", str(val).replace(",", ""))
                    val = float(digits.group(0)) if digits else None
                elif ftype == "bool":
                    val = str(val).strip().lower() in {"1", "true", "yes", "是", "开启"}

            if val is None and "default" in field:
                val = field["default"]
            if val is None and field.get("required"):
                missing.append(name)
            result[name] = val

        return {"ok": len(missing) == 0, "values": result, "missing_required": missing}

    @staticmethod
    @atomicMg.atomic(
        "AgentBrainExt",
        inputList=[
            atomicMg.param("candidates", types="List"),
            atomicMg.param("strategy", types="Str", required=False),
        ],
        outputList=[atomicMg.param("aggregated", types="Any")],
    )
    def aggregate_variables(candidates: list[Any], strategy: str = "first_non_empty") -> Any:
        """Aggregate outputs from multiple conditional branches (first_non_empty / merge_list / merge_dict / concat_text)."""
        items = list(candidates or [])
        strat = str(strategy or "first_non_empty").strip().lower()
        if strat == "first_non_empty":
            for it in items:
                if it not in (None, "", [], {}):
                    return it
            return None
        if strat == "merge_list":
            out_list: list[Any] = []
            for it in items:
                if isinstance(it, list):
                    out_list.extend(it)
                elif it is not None:
                    out_list.append(it)
            return out_list
        if strat == "merge_dict":
            out_dict: dict[str, Any] = {}
            for it in items:
                if isinstance(it, dict):
                    out_dict.update(it)
            return out_dict
        if strat == "concat_text":
            return "\n".join(str(it) for it in items if it not in (None, ""))
        raise ValueError(f"Unsupported aggregation strategy: {strategy}")
