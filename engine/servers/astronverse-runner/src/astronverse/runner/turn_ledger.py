"""Canonical Turn Ledger, explicit turn cancellation registry, and standardized ErrorEnvelope classifier."""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any


class ErrorEnvelope:
    """Standardized error envelope with stable error code, retryability flag, and remediation advice."""

    @staticmethod
    def build(
        *,
        error_code: str,
        category: str,
        message: str,
        retryable: bool = False,
        remediation: str = "",
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return {
            "error_code": error_code,
            "category": category,
            "retryable": bool(retryable),
            "message": str(message),
            "remediation": str(remediation),
            "details": dict(details or {}),
            "timestamp": int(time.time()),
        }

    @classmethod
    def from_exception(cls, exc: Exception) -> dict[str, Any]:
        name = exc.__class__.__name__
        msg = str(exc)
        if isinstance(exc, TimeoutError):
            return cls.build(
                error_code="E_TIMEOUT",
                category="timeout",
                message=msg,
                retryable=True,
                remediation="增大超时阈值或检查目标应用/网络响应速度后重试。",
                details={"exception_type": name},
            )
        if isinstance(exc, FileNotFoundError):
            return cls.build(
                error_code="E_NOT_FOUND",
                category="not_found",
                message=msg,
                retryable=False,
                remediation="确认目标文件路径存在且未被移动或删除。",
                details={"exception_type": name},
            )
        if isinstance(exc, PermissionError):
            return cls.build(
                error_code="E_PERMISSION",
                category="permission",
                message=msg,
                retryable=False,
                remediation="检查文件/作用域权限声明或以合适权限运行。",
                details={"exception_type": name},
            )
        if isinstance(exc, ValueError):
            return cls.build(
                error_code="E_VALIDATION",
                category="validation",
                message=msg,
                retryable=False,
                remediation="修正输入参数格式或必填字段后重新提交。",
                details={"exception_type": name},
            )
        if isinstance(exc, ConnectionError):
            return cls.build(
                error_code="E_NETWORK",
                category="network",
                message=msg,
                retryable=True,
                remediation="检查网络连通性、代理配置或目标服务健康状态后重试。",
                details={"exception_type": name},
            )
        return cls.build(
            error_code="E_RUNTIME",
            category="runtime",
            message=msg or name,
            retryable=False,
            remediation="查看执行时间线与错误详情排查根因。",
            details={"exception_type": name},
        )

    @classmethod
    def from_exception_friendly(cls, exc: Exception, *, lang: str = "zh_CN") -> dict[str, Any]:
        """Build an ErrorEnvelope enriched with plain-language diagnosis via ErrorTranslator."""
        from astronverse.runner.error_translator import ErrorTranslator

        base = cls.from_exception(exc)
        tr = ErrorTranslator.translate(f"{exc.__class__.__name__}: {exc}", lang=lang)
        base["friendly_message"] = tr["friendly_message"]
        if tr["matched"]:
            base["remediation"] = tr["remediation"]
            base["retryable"] = bool(base["retryable"] or tr["retryable"])
        return base


class CanonicalTurnLedger:
    """Immutable SQLite-backed Agent/Flow turn ledger supporting reasoning timelines and cancellation."""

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
                CREATE TABLE IF NOT EXISTS canonical_turns (
                    turn_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    prompt TEXT NOT NULL,
                    status TEXT NOT NULL,
                    cancelled INTEGER NOT NULL DEFAULT 0,
                    cancel_reason TEXT NOT NULL DEFAULT '',
                    error_json TEXT,
                    started_at REAL NOT NULL,
                    finished_at REAL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS turn_events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    turn_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    title TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    duration_ms REAL NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_turn_events_tid ON turn_events(turn_id)")

    def start_turn(self, *, session_id: str, prompt: str, turn_id: str = "") -> dict[str, Any]:
        tid = turn_id or f"turn_{uuid.uuid4().hex[:12]}"
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO canonical_turns(turn_id, session_id, prompt, status, started_at) VALUES (?, ?, ?, 'running', ?)",
                (tid, str(session_id or "default"), str(prompt or ""), now),
            )
        return {"turn_id": tid, "session_id": str(session_id or "default"), "status": "running", "started_at": now}

    def append_event(
        self,
        turn_id: str,
        *,
        event_type: str,
        title: str,
        payload: dict[str, Any] | None = None,
        duration_ms: float = 0.0,
    ) -> dict[str, Any]:
        now = time.time()
        with self._connect() as conn:
            row = conn.execute("SELECT turn_id FROM canonical_turns WHERE turn_id=?", (turn_id,)).fetchone()
            if not row:
                raise KeyError(f"Turn not found: {turn_id}")
            cur = conn.execute(
                "INSERT INTO turn_events(turn_id, event_type, title, payload_json, duration_ms, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (turn_id, event_type, title, json.dumps(payload or {}, ensure_ascii=False), float(duration_ms), now),
            )
        return {"event_id": cur.lastrowid, "turn_id": turn_id, "event_type": event_type, "title": title}

    def cancel_turn(self, turn_id: str, *, reason: str = "user_cancelled") -> dict[str, Any]:
        now = time.time()
        env = ErrorEnvelope.build(
            error_code="E_CANCELLED",
            category="cancelled",
            message=reason,
            retryable=True,
            remediation="可按需重新发起该轮任务。",
        )
        with self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE canonical_turns
                SET cancelled=1, cancel_reason=?, status='cancelled', error_json=?, finished_at=?
                WHERE turn_id=?
                """,
                (reason, json.dumps(env, ensure_ascii=False), now, turn_id),
            )
            if cur.rowcount == 0:
                raise KeyError(f"Turn not found: {turn_id}")
        return {"turn_id": turn_id, "cancelled": True, "status": "cancelled", "error": env}

    def is_cancelled(self, turn_id: str) -> bool:
        with self._connect() as conn:
            row = conn.execute("SELECT cancelled FROM canonical_turns WHERE turn_id=?", (turn_id,)).fetchone()
        return bool(row and row["cancelled"])

    def finish_turn(
        self,
        turn_id: str,
        *,
        status: str = "completed",
        error_envelope: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        now = time.time()
        with self._connect() as conn:
            row = conn.execute("SELECT cancelled FROM canonical_turns WHERE turn_id=?", (turn_id,)).fetchone()
            if not row:
                raise KeyError(f"Turn not found: {turn_id}")
            final_status = "cancelled" if row["cancelled"] else status
            conn.execute(
                "UPDATE canonical_turns SET status=?, error_json=?, finished_at=? WHERE turn_id=?",
                (final_status, json.dumps(error_envelope, ensure_ascii=False) if error_envelope else None, now, turn_id),
            )
        return self.get_turn(turn_id)

    def get_turn(self, turn_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM canonical_turns WHERE turn_id=?", (turn_id,)).fetchone()
            if not row:
                raise KeyError(f"Turn not found: {turn_id}")
            ev_rows = conn.execute(
                "SELECT * FROM turn_events WHERE turn_id=? ORDER BY event_id ASC",
                (turn_id,),
            ).fetchall()
        events = [
            {
                "event_id": e["event_id"],
                "event_type": e["event_type"],
                "title": e["title"],
                "payload": json.loads(e["payload_json"]),
                "duration_ms": e["duration_ms"],
                "created_at": e["created_at"],
            }
            for e in ev_rows
        ]
        elapsed_ms = round(((row["finished_at"] or time.time()) - row["started_at"]) * 1000.0, 2)
        return {
            "turn_id": row["turn_id"],
            "session_id": row["session_id"],
            "prompt": row["prompt"],
            "status": row["status"],
            "cancelled": bool(row["cancelled"]),
            "cancel_reason": row["cancel_reason"],
            "error": json.loads(row["error_json"]) if row["error_json"] else None,
            "started_at": row["started_at"],
            "finished_at": row["finished_at"],
            "elapsed_ms": elapsed_ms,
            "timeline": events,
        }

    def list_turns(self, *, session_id: str = "", limit: int = 30) -> dict[str, Any]:
        with self._connect() as conn:
            if session_id:
                rows = conn.execute(
                    "SELECT turn_id, session_id, prompt, status, cancelled, started_at, finished_at FROM canonical_turns WHERE session_id=? ORDER BY started_at DESC LIMIT ?",
                    (session_id, max(1, int(limit))),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT turn_id, session_id, prompt, status, cancelled, started_at, finished_at FROM canonical_turns ORDER BY started_at DESC LIMIT ?",
                    (max(1, int(limit)),),
                ).fetchall()
        items = [dict(r) for r in rows]
        return {"count": len(items), "turns": items}
