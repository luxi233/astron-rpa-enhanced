"""Offline SQLite FTS5 Local Knowledge Base with document chunking and structured citation provenance."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any


def _extract_text_from_file(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in (".md", ".txt", ".csv", ".json", ".yaml", ".yml", ".py", ".log", ".html", ".xml"):
        return path.read_text(encoding="utf-8", errors="ignore")
    if ext == ".pdf":
        try:
            from pypdf import PdfReader

            reader = PdfReader(str(path))
            return "\n\n".join(f"[Page {i + 1}]\n{page.extract_text() or ''}" for i, page in enumerate(reader.pages))
        except Exception:
            pass
    if ext == ".docx":
        try:
            from docx import Document

            doc = Document(str(path))
            return "\n".join(p.text for p in doc.paragraphs if p.text.strip())
        except Exception:
            pass
    return path.read_text(encoding="utf-8", errors="ignore")


def _chunk_text(text: str, *, chunk_size: int = 450, overlap: int = 60) -> list[dict[str, Any]]:
    raw = text or ""
    if not raw.strip():
        return []
    step = max(50, int(chunk_size) - max(0, int(overlap)))
    chunks: list[dict[str, Any]] = []
    pos = 0
    idx = 0
    n = len(raw)
    while pos < n:
        end = min(n, pos + max(80, int(chunk_size)))
        snippet = raw[pos:end].strip()
        if snippet:
            chunks.append({"chunk_index": idx, "char_start": pos, "char_end": end, "content": snippet})
            idx += 1
        if end >= n:
            break
        pos += step
    return chunks


class LocalKnowledgeBase:
    """Zero-external-dependency local knowledge index with FTS5 + CJK hybrid search and exact citations."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS kb_documents (
                    doc_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    source_path TEXT NOT NULL,
                    content_sha256 TEXT NOT NULL,
                    tags_json TEXT NOT NULL,
                    chunk_count INTEGER NOT NULL,
                    indexed_at INTEGER NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS kb_chunks (
                    chunk_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    doc_id TEXT NOT NULL,
                    chunk_index INTEGER NOT NULL,
                    char_start INTEGER NOT NULL,
                    char_end INTEGER NOT NULL,
                    content TEXT NOT NULL
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_kb_chunks_doc ON kb_chunks(doc_id)")
            try:
                conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS kb_chunks_fts USING fts5(content, doc_id UNINDEXED, chunk_id UNINDEXED)")
            except sqlite3.OperationalError:
                pass

    def index_text(
        self,
        *,
        title: str,
        text: str,
        source_path: str = "",
        tags: list[str] | None = None,
        chunk_size: int = 450,
    ) -> dict[str, Any]:
        content = str(text or "")
        if not content.strip():
            raise ValueError("Cannot index empty document text")
        digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
        src = str(source_path or title)
        tags_list = [str(t).strip() for t in (tags or []) if str(t).strip()]
        chunks = _chunk_text(content, chunk_size=chunk_size)
        now = int(time.time())

        with self._connect() as conn:
            existing = conn.execute("SELECT doc_id, content_sha256, chunk_count FROM kb_documents WHERE source_path=?", (src,)).fetchone()
            if existing and existing["content_sha256"] == digest:
                return {
                    "doc_id": existing["doc_id"],
                    "action": "unchanged",
                    "chunk_count": existing["chunk_count"],
                    "sha256": digest,
                }
            if existing:
                doc_id = existing["doc_id"]
                conn.execute("DELETE FROM kb_chunks WHERE doc_id=?", (doc_id,))
                try:
                    conn.execute("DELETE FROM kb_chunks_fts WHERE doc_id=?", (doc_id,))
                except sqlite3.OperationalError:
                    pass
                action = "reindexed"
            else:
                doc_id = f"doc_{uuid.uuid4().hex[:12]}"
                action = "indexed"

            conn.execute(
                """
                INSERT OR REPLACE INTO kb_documents(doc_id, title, source_path, content_sha256, tags_json, chunk_count, indexed_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (doc_id, str(title or Path(src).name), src, digest, json.dumps(tags_list, ensure_ascii=False), len(chunks), now),
            )
            for ch in chunks:
                cur = conn.execute(
                    "INSERT INTO kb_chunks(doc_id, chunk_index, char_start, char_end, content) VALUES (?, ?, ?, ?, ?)",
                    (doc_id, ch["chunk_index"], ch["char_start"], ch["char_end"], ch["content"]),
                )
                try:
                    conn.execute(
                        "INSERT INTO kb_chunks_fts(content, doc_id, chunk_id) VALUES (?, ?, ?)",
                        (ch["content"], doc_id, cur.lastrowid),
                    )
                except sqlite3.OperationalError:
                    pass

        return {"doc_id": doc_id, "action": action, "title": title, "chunk_count": len(chunks), "sha256": digest}

    def index_file(self, file_path: str | Path, *, tags: list[str] | None = None, chunk_size: int = 450) -> dict[str, Any]:
        p = Path(file_path).expanduser().resolve()
        if not p.is_file():
            raise FileNotFoundError(f"Document not found: {file_path}")
        text = _extract_text_from_file(p)
        return self.index_text(title=p.name, text=text, source_path=str(p), tags=tags, chunk_size=chunk_size)

    def search(self, query: str, *, top_k: int = 5, tag: str = "") -> dict[str, Any]:
        q = str(query or "").strip()
        if not q:
            raise ValueError("query is required")
        tokens = [t.lower() for t in re.findall(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]{1,4}", q) if t.strip()]
        if not tokens:
            tokens = [q.lower()]

        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT c.chunk_id, c.doc_id, c.chunk_index, c.char_start, c.char_end, c.content,
                       d.title, d.source_path, d.tags_json
                FROM kb_chunks c
                JOIN kb_documents d ON d.doc_id = c.doc_id
                """
            ).fetchall()

        scored: list[tuple[float, dict[str, Any]]] = []
        q_low = q.lower()
        for r in rows:
            doc_tags = json.loads(r["tags_json"])
            if tag and tag not in doc_tags:
                continue
            body_low = r["content"].lower()
            title_low = r["title"].lower()
            score = 0.0
            if q_low in body_low:
                score += 5.0
            if q_low in title_low:
                score += 2.0
            for tok in tokens:
                cnt = body_low.count(tok)
                if cnt > 0:
                    score += min(3.0, float(cnt)) * (1.2 if len(tok) >= 2 else 0.5)
            if score > 0:
                scored.append(
                    (
                        round(score, 3),
                        {
                            "doc_id": r["doc_id"],
                            "title": r["title"],
                            "source_path": r["source_path"],
                            "tags": doc_tags,
                            "chunk_index": r["chunk_index"],
                            "char_start": r["char_start"],
                            "char_end": r["char_end"],
                            "snippet": r["content"][:280],
                            "score": round(score, 3),
                        },
                    )
                )

        scored.sort(key=lambda x: x[0], reverse=True)
        hits = []
        for rank, (_, item) in enumerate(scored[: max(1, int(top_k))], 1):
            item["citation_tag"] = f"[{rank}]"
            item["citation_label"] = f"[{rank}] {item['title']}#chunk{item['chunk_index']}:{item['char_start']}-{item['char_end']}"
            hits.append(item)

        return {"query": q, "count": len(hits), "citations": hits}

    def list_documents(self) -> dict[str, Any]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM kb_documents ORDER BY indexed_at DESC").fetchall()
        docs = [
            {
                "doc_id": r["doc_id"],
                "title": r["title"],
                "source_path": r["source_path"],
                "tags": json.loads(r["tags_json"]),
                "chunk_count": r["chunk_count"],
                "sha256": r["content_sha256"],
                "indexed_at": r["indexed_at"],
            }
            for r in rows
        ]
        return {"count": len(docs), "documents": docs}

    def delete_document(self, doc_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM kb_documents WHERE doc_id=?", (doc_id,))
            conn.execute("DELETE FROM kb_chunks WHERE doc_id=?", (doc_id,))
            try:
                conn.execute("DELETE FROM kb_chunks_fts WHERE doc_id=?", (doc_id,))
            except sqlite3.OperationalError:
                pass
        return {"doc_id": doc_id, "deleted": cur.rowcount > 0}
