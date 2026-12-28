"""Agent Long-Term Memory Store, Automatic Delivery Review Engine, and Structured Work Record Reporter."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any


class AgentMemoryStore:
    """SQLite-backed long-term agent memory with extraction, recall, TTL expiry, and user profile synthesis."""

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
                CREATE TABLE IF NOT EXISTS agent_memories (
                    memory_id TEXT PRIMARY KEY,
                    category TEXT NOT NULL,
                    mem_key TEXT NOT NULL,
                    mem_value TEXT NOT NULL,
                    tags_json TEXT NOT NULL,
                    confidence REAL NOT NULL DEFAULT 1.0,
                    hit_count INTEGER NOT NULL DEFAULT 0,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    expires_at INTEGER
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_mem_cat_key ON agent_memories(category, mem_key)")

    def remember(
        self,
        key: str,
        value: str,
        *,
        category: str = "preference",
        tags: list[str] | None = None,
        confidence: float = 1.0,
        ttl_days: int | None = None,
    ) -> dict[str, Any]:
        k = str(key or "").strip()
        v = str(value or "").strip()
        if not k or not v:
            raise ValueError("key and value are required")
        now = int(time.time())
        exp = (now + int(ttl_days) * 86400) if ttl_days else None
        tags_list = [str(t).strip() for t in (tags or []) if str(t).strip()]
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT memory_id FROM agent_memories WHERE category=? AND mem_key=?",
                (category, k),
            ).fetchone()
            if existing:
                mid = existing["memory_id"]
                conn.execute(
                    """
                    UPDATE agent_memories
                    SET mem_value=?, tags_json=?, confidence=?, updated_at=?, expires_at=?
                    WHERE memory_id=?
                    """,
                    (v, json.dumps(tags_list, ensure_ascii=False), float(confidence), now, exp, mid),
                )
                action = "updated"
            else:
                mid = f"mem_{uuid.uuid4().hex[:12]}"
                conn.execute(
                    """
                    INSERT INTO agent_memories
                    (memory_id, category, mem_key, mem_value, tags_json, confidence, hit_count, created_at, updated_at, expires_at)
                    VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
                    """,
                    (mid, category, k, v, json.dumps(tags_list, ensure_ascii=False), float(confidence), now, now, exp),
                )
                action = "created"
        return {"memory_id": mid, "action": action, "category": category, "key": k, "value": v, "tags": tags_list}

    def recall(self, query: str = "", *, category: str = "", limit: int = 20) -> dict[str, Any]:
        now = int(time.time())
        q = str(query or "").strip().lower()
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM agent_memories
                WHERE (expires_at IS NULL OR expires_at > ?)
                ORDER BY updated_at DESC
                """,
                (now,),
            ).fetchall()
            matched: list[dict[str, Any]] = []
            for r in rows:
                if category and r["category"] != category:
                    continue
                blob = f"{r['mem_key']} {r['mem_value']} {r['tags_json']}".lower()
                if q and not all(tok in blob for tok in q.split()):
                    continue
                conn.execute("UPDATE agent_memories SET hit_count = hit_count + 1 WHERE memory_id=?", (r["memory_id"],))
                matched.append(
                    {
                        "memory_id": r["memory_id"],
                        "category": r["category"],
                        "key": r["mem_key"],
                        "value": r["mem_value"],
                        "tags": json.loads(r["tags_json"]),
                        "confidence": r["confidence"],
                        "hit_count": r["hit_count"] + 1,
                        "updated_at": r["updated_at"],
                    }
                )
                if len(matched) >= max(1, int(limit)):
                    break
        return {"count": len(matched), "items": matched}

    def forget(self, memory_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM agent_memories WHERE memory_id=?", (memory_id,))
        return {"memory_id": memory_id, "deleted": cur.rowcount > 0}

    def extract_from_transcript(self, text: str) -> dict[str, Any]:
        """Heuristically extract durable user preferences, recurring paths, and workflow rules from text."""
        extracted: list[dict[str, Any]] = []
        # 1. Explicit rules ("记住：...", "以后一律...", "默认使用...")
        for m in re.finditer(r"(?:记住|以后一律|默认使用|规范要求)[：:\s]*([^\n。！？!?]{4,120})", text):
            rule = m.group(1).strip()
            rec = self.remember(f"rule_{hashlib.md5(rule.encode('utf-8')).hexdigest()[:6]}", rule, category="rule", tags=["extracted"])
            extracted.append(rec)
        # 2. Frequently referenced workspace / export paths
        for m in re.finditer(r"(?:[A-Za-z]:\\[^\s'\"<>|]{4,120}|/(?:Users|home|data|workspace)/[^\s'\"<>|]{4,120})", text):
            path_val = m.group(0).rstrip(".,;)")
            rec = self.remember(f"path_{Path(path_val).name}", path_val, category="path", tags=["extracted"])
            extracted.append(rec)
        return {"extracted_count": len(extracted), "items": extracted}

    def profile_summary(self) -> dict[str, Any]:
        all_items = self.recall(limit=200)["items"]
        by_cat: dict[str, list[dict[str, Any]]] = {}
        for it in all_items:
            by_cat.setdefault(it["category"], []).append(it)
        return {
            "total_memories": len(all_items),
            "categories": {k: len(v) for k, v in by_cat.items()},
            "top_rules": [x["value"] for x in by_cat.get("rule", [])[:10]],
            "top_preferences": [{x["key"]: x["value"]} for x in by_cat.get("preference", [])[:10]],
        }


class AutoReviewEngine:
    """Automatic delivery quality gate and artifact ledger verifier before task handoff."""

    @staticmethod
    def review_delivery(
        *,
        task_goal: str,
        expected_artifacts: list[str] | None = None,
        actual_artifacts: list[str] | None = None,
        execution_log: str = "",
        warnings: list[str] | None = None,
    ) -> dict[str, Any]:
        exp = [str(x).strip() for x in (expected_artifacts or []) if str(x).strip()]
        act = [str(x).strip() for x in (actual_artifacts or []) if str(x).strip()]
        all_paths = list(dict.fromkeys(exp + act))

        ledger: list[dict[str, Any]] = []
        missing: list[str] = []
        empty: list[str] = []

        for raw_p in all_paths:
            p = Path(raw_p)
            if not p.is_file():
                missing.append(raw_p)
                ledger.append({"path": raw_p, "exists": False, "bytes": 0, "sha256": None})
            else:
                data = p.read_bytes()
                if len(data) == 0:
                    empty.append(raw_p)
                ledger.append(
                    {
                        "path": str(p),
                        "exists": True,
                        "bytes": len(data),
                        "sha256": hashlib.sha256(data).hexdigest(),
                    }
                )

        error_hits = re.findall(r"(?:Traceback|Exception|ERROR|CRITICAL|PermissionError|FileNotFoundError)[^\n]{0,120}", execution_log or "")
        warn_list = list(warnings or [])

        score = 100
        score -= len(missing) * 25
        score -= len(empty) * 15
        score -= min(30, len(error_hits) * 10)
        score -= min(15, len(warn_list) * 5)
        score = max(0, score)

        recs: list[str] = []
        if missing:
            recs.append(f"补齐缺失交付产物：{missing}")
        if empty:
            recs.append(f"检查空文件产物：{empty}")
        if error_hits:
            recs.append("执行日志中检测到异常报错，请确认关键步骤已重试成功。")
        if not recs:
            recs.append("所有预期交付物完整且无阻断性错误，可直接交付。")

        return {
            "task_goal": task_goal,
            "score": score,
            "passed": score >= 75 and not missing and not empty,
            "missing_artifacts": missing,
            "empty_artifacts": empty,
            "error_count": len(error_hits),
            "error_samples": error_hits[:5],
            "warning_count": len(warn_list),
            "artifact_ledger": ledger,
            "recommendations": recs,
        }


class WorkRecordReporter:
    """Structured task execution ledger & periodic productivity summary reporter."""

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
                CREATE TABLE IF NOT EXISTS work_records (
                    record_id TEXT PRIMARY KEY,
                    task_name TEXT NOT NULL,
                    status TEXT NOT NULL,
                    duration_sec REAL NOT NULL,
                    saved_minutes REAL NOT NULL,
                    tokens_used INTEGER NOT NULL,
                    artifacts_json TEXT NOT NULL,
                    review_score INTEGER,
                    created_at INTEGER NOT NULL
                )
                """
            )

    def record_task(
        self,
        *,
        task_name: str,
        status: str = "success",
        duration_sec: float = 0.0,
        saved_minutes: float = 0.0,
        tokens_used: int = 0,
        artifacts: list[str] | None = None,
        review_score: int | None = None,
    ) -> dict[str, Any]:
        rid = f"wrk_{uuid.uuid4().hex[:12]}"
        now = int(time.time())
        arts = list(artifacts or [])
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO work_records
                (record_id, task_name, status, duration_sec, saved_minutes, tokens_used, artifacts_json, review_score, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (rid, task_name, status, float(duration_sec), float(saved_minutes), int(tokens_used), json.dumps(arts, ensure_ascii=False), review_score, now),
            )
        return {"record_id": rid, "task_name": task_name, "status": status, "created_at": now}

    def generate_summary(self, *, days: int = 7) -> dict[str, Any]:
        cutoff = int(time.time()) - max(1, int(days)) * 86400
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM work_records WHERE created_at >= ? ORDER BY created_at DESC",
                (cutoff,),
            ).fetchall()
        total = len(rows)
        succeeded = sum(1 for r in rows if r["status"] == "success")
        total_duration = round(sum(float(r["duration_sec"]) for r in rows), 2)
        total_saved = round(sum(float(r["saved_minutes"]) for r in rows), 2)
        total_tokens = sum(int(r["tokens_used"]) for r in rows)
        scores = [int(r["review_score"]) for r in rows if r["review_score"] is not None]
        avg_score = round(sum(scores) / len(scores), 1) if scores else None

        records = [
            {
                "record_id": r["record_id"],
                "task_name": r["task_name"],
                "status": r["status"],
                "duration_sec": r["duration_sec"],
                "saved_minutes": r["saved_minutes"],
                "tokens_used": r["tokens_used"],
                "artifacts": json.loads(r["artifacts_json"]),
                "review_score": r["review_score"],
                "created_at": r["created_at"],
            }
            for r in rows[:50]
        ]
        md = (
            f"# 工作台账汇总（近 {days} 天）\n\n"
            f"- 总执行任务：{total} 次（成功 {succeeded} 次，成功率 {round(succeeded * 100 / total, 1) if total else 0.0}%）\n"
            f"- 累计耗时：{total_duration}s | 预计节省人工：{total_saved} 分钟\n"
            f"- 累计 Token 消耗：{total_tokens} | 平均复盘评分：{avg_score if avg_score is not None else 'N/A'}\n"
        )
        return {
            "days": days,
            "total_tasks": total,
            "succeeded_tasks": succeeded,
            "success_rate_pct": round(succeeded * 100 / total, 1) if total else 0.0,
            "total_duration_sec": total_duration,
            "total_saved_minutes": total_saved,
            "total_tokens": total_tokens,
            "avg_review_score": avg_score,
            "records": records,
            "markdown": md,
        }
