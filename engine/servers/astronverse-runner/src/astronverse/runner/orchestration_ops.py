"""Phase 7 orchestration primitives:
- Cross-process SQLite named resource mutex locks (acquire / renew / unlock / resource_busy)
- Missed-schedule catch-up engine (must_run policy after sleep/power-off)
- Cross-flow sub-workflow caller (workflow_call with cycle detection & depth guard)
- Structured real-time AI/bot thinking & progress stream (setThinkingLog)
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any


class ResourceMutexManager:
    """SQLite-backed named resource mutex lock manager with TTL auto-expiry against deadlocks."""

    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path).resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS resource_locks (
                    resource_key TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    acquired_at REAL NOT NULL,
                    expires_at REAL NOT NULL,
                    metadata_json TEXT NOT NULL DEFAULT '{}'
                )
                """
            )

    def acquire(
        self,
        resource_key: str,
        owner_id: str,
        ttl_seconds: float = 60.0,
        metadata: dict[str, Any] | None = None,
        now: float | None = None,
    ) -> dict[str, Any]:
        key = str(resource_key or "").strip()
        owner = str(owner_id or "").strip()
        if not key or not owner:
            raise ValueError("resource_key and owner_id are required")
        ts = float(now) if now is not None else time.time()
        exp = ts + max(1.0, float(ttl_seconds))
        meta = json.dumps(dict(metadata or {}), ensure_ascii=False)

        with self._connect() as conn:
            conn.execute("DELETE FROM resource_locks WHERE expires_at <= ?", (ts,))
            row = conn.execute("SELECT * FROM resource_locks WHERE resource_key = ?", (key,)).fetchone()
            if row is not None and str(row["owner_id"]) != owner:
                return {
                    "acquired": False,
                    "code": "resource_busy",
                    "resource_key": key,
                    "holder": str(row["owner_id"]),
                    "expires_at": float(row["expires_at"]),
                    "remaining_seconds": round(max(0.0, float(row["expires_at"]) - ts), 2),
                }
            conn.execute(
                """
                INSERT INTO resource_locks (resource_key, owner_id, acquired_at, expires_at, metadata_json)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(resource_key) DO UPDATE SET
                    owner_id = excluded.owner_id,
                    expires_at = excluded.expires_at,
                    metadata_json = excluded.metadata_json
                """,
                (key, owner, ts, exp, meta),
            )
        return {
            "acquired": True,
            "code": "ok",
            "resource_key": key,
            "owner_id": owner,
            "expires_at": exp,
        }

    def unlock(self, resource_key: str, owner_id: str = "", force: bool = False) -> dict[str, Any]:
        key = str(resource_key or "").strip()
        owner = str(owner_id or "").strip()
        with self._connect() as conn:
            row = conn.execute("SELECT owner_id FROM resource_locks WHERE resource_key = ?", (key,)).fetchone()
            if row is None:
                return {"unlocked": False, "resource_key": key, "reason": "not_found"}
            if not force and owner and str(row["owner_id"]) != owner:
                return {
                    "unlocked": False,
                    "resource_key": key,
                    "reason": "owner_mismatch",
                    "holder": str(row["owner_id"]),
                }
            conn.execute("DELETE FROM resource_locks WHERE resource_key = ?", (key,))
        return {"unlocked": True, "resource_key": key}

    def list_locks(self, now: float | None = None) -> list[dict[str, Any]]:
        ts = float(now) if now is not None else time.time()
        with self._connect() as conn:
            conn.execute("DELETE FROM resource_locks WHERE expires_at <= ?", (ts,))
            rows = conn.execute("SELECT * FROM resource_locks ORDER BY acquired_at DESC").fetchall()
        return [
            {
                "resource_key": str(r["resource_key"]),
                "owner_id": str(r["owner_id"]),
                "acquired_at": float(r["acquired_at"]),
                "expires_at": float(r["expires_at"]),
                "remaining_seconds": round(max(0.0, float(r["expires_at"]) - ts), 2),
                "metadata": json.loads(r["metadata_json"] or "{}"),
            }
            for r in rows
        ]


class MissedScheduleCatchupEngine:
    """Persist ``must_run`` schedule policies and detect missed runs after sleep or power-off."""

    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path).resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS must_run_schedules (
                    schedule_id TEXT PRIMARY KEY,
                    flow_id TEXT NOT NULL,
                    name TEXT NOT NULL DEFAULT '',
                    interval_minutes INTEGER NOT NULL DEFAULT 60,
                    must_run INTEGER NOT NULL DEFAULT 1,
                    catchup_window_minutes INTEGER NOT NULL DEFAULT 720,
                    next_due_at REAL NOT NULL,
                    last_run_at REAL,
                    enabled INTEGER NOT NULL DEFAULT 1
                )
                """
            )

    def upsert_schedule(
        self,
        schedule_id: str,
        flow_id: str,
        next_due_at: float,
        interval_minutes: int = 60,
        must_run: bool = True,
        catchup_window_minutes: int = 720,
        name: str = "",
        enabled: bool = True,
    ) -> dict[str, Any]:
        sid = str(schedule_id or "").strip()
        fid = str(flow_id or "").strip()
        if not sid or not fid:
            raise ValueError("schedule_id and flow_id are required")
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO must_run_schedules (
                    schedule_id, flow_id, name, interval_minutes, must_run,
                    catchup_window_minutes, next_due_at, enabled
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(schedule_id) DO UPDATE SET
                    flow_id = excluded.flow_id,
                    name = excluded.name,
                    interval_minutes = excluded.interval_minutes,
                    must_run = excluded.must_run,
                    catchup_window_minutes = excluded.catchup_window_minutes,
                    next_due_at = excluded.next_due_at,
                    enabled = excluded.enabled
                """,
                (
                    sid,
                    fid,
                    str(name or sid),
                    max(1, int(interval_minutes)),
                    1 if must_run else 0,
                    max(1, int(catchup_window_minutes)),
                    float(next_due_at),
                    1 if enabled else 0,
                ),
            )
            row = conn.execute("SELECT * FROM must_run_schedules WHERE schedule_id = ?", (sid,)).fetchone()
        return dict(row)

    def evaluate_missed_runs(self, now: float | None = None, mark_dispatched: bool = True) -> dict[str, Any]:
        """Find enabled schedules whose ``next_due_at <= now`` and decide catch-up vs skip."""
        ts = float(now) if now is not None else time.time()
        to_catchup: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []

        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM must_run_schedules WHERE enabled = 1 AND next_due_at <= ?", (ts,)).fetchall()
            for r in rows:
                overdue_min = round((ts - float(r["next_due_at"])) / 60.0, 2)
                window_min = int(r["catchup_window_minutes"])
                must_run = bool(r["must_run"])
                interval_sec = max(60, int(r["interval_minutes"]) * 60)
                next_future = float(r["next_due_at"])
                while next_future <= ts:
                    next_future += interval_sec

                entry = {
                    "schedule_id": str(r["schedule_id"]),
                    "flow_id": str(r["flow_id"]),
                    "name": str(r["name"]),
                    "overdue_minutes": overdue_min,
                    "must_run": must_run,
                    "next_due_at": next_future,
                }
                if must_run and overdue_min <= window_min:
                    to_catchup.append(entry)
                    if mark_dispatched:
                        conn.execute(
                            "UPDATE must_run_schedules SET last_run_at = ?, next_due_at = ? WHERE schedule_id = ?",
                            (ts, next_future, r["schedule_id"]),
                        )
                else:
                    entry["skip_reason"] = "must_run_disabled" if not must_run else "outside_catchup_window"
                    skipped.append(entry)
                    if mark_dispatched:
                        conn.execute(
                            "UPDATE must_run_schedules SET next_due_at = ? WHERE schedule_id = ?",
                            (next_future, r["schedule_id"]),
                        )

        return {
            "evaluated_at": ts,
            "catchup_count": len(to_catchup),
            "catchup_tasks": to_catchup,
            "skipped_count": len(skipped),
            "skipped_tasks": skipped,
        }


class SubWorkflowCaller:
    """Invoke nested sub-workflows by ``flow_id`` with cycle detection, depth guard, and return-param filtering."""

    def __init__(self, executor_fn: Callable[[str, dict[str, Any]], dict[str, Any]], max_depth: int = 8):
        self.executor_fn = executor_fn
        self.max_depth = max(1, int(max_depth))

    def call(
        self,
        flow_id: str,
        init_params: dict[str, Any] | None = None,
        return_params: list[str] | None = None,
        call_stack: list[str] | None = None,
    ) -> dict[str, Any]:
        fid = str(flow_id or "").strip()
        if not fid:
            raise ValueError("flow_id is required for workflow_call")
        stack = list(call_stack or [])
        if fid in stack:
            raise ValueError(f"Circular workflow_call detected: {' -> '.join(stack + [fid])}")
        if len(stack) >= self.max_depth:
            raise ValueError(f"Max sub-workflow call depth ({self.max_depth}) exceeded: {' -> '.join(stack + [fid])}")

        next_stack = stack + [fid]
        params = dict(init_params or {})
        params["_workflow_call_stack"] = next_stack
        raw_result = self.executor_fn(fid, params) or {}
        filtered = (
            {k: raw_result.get(k) for k in return_params}
            if return_params
            else dict(raw_result)
        )
        return {
            "ok": True,
            "flow_id": fid,
            "depth": len(next_stack),
            "call_stack": next_stack,
            "outputs": filtered,
        }


class ThinkingLogStream:
    """Thread-safe structured live thinking/progress event feed decoupled from raw stdout logs."""

    def __init__(self, max_events_per_exec: int = 200):
        self._lock = threading.Lock()
        self._max_events = max(10, int(max_events_per_exec))
        self._streams: dict[str, list[dict[str, Any]]] = {}

    def push(
        self,
        execution_id: str,
        stage: str,
        message: str,
        progress_pct: float | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        eid = str(execution_id or "default").strip()
        with self._lock:
            buf = self._streams.setdefault(eid, [])
            seq = (buf[-1]["seq"] + 1) if buf else 1
            ev = {
                "seq": seq,
                "execution_id": eid,
                "stage": str(stage or "step").strip(),
                "message": str(message or "").strip(),
                "progress_pct": None if progress_pct is None else max(0.0, min(100.0, float(progress_pct))),
                "metadata": dict(metadata or {}),
                "timestamp": time.time(),
            }
            buf.append(ev)
            if len(buf) > self._max_events:
                del buf[: len(buf) - self._max_events]
            return ev

    def read(self, execution_id: str, since_seq: int = 0) -> dict[str, Any]:
        eid = str(execution_id or "default").strip()
        with self._lock:
            buf = list(self._streams.get(eid, []))
        events = [e for e in buf if int(e["seq"]) > int(since_seq)]
        latest = buf[-1] if buf else None
        return {
            "execution_id": eid,
            "count": len(events),
            "latest_seq": latest["seq"] if latest else 0,
            "latest_stage": latest["stage"] if latest else "",
            "events": events,
        }
