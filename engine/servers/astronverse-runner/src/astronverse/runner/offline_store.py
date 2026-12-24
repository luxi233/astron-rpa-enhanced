"""Zero-Docker local SQLite workspace store for offline schedules, execution logs, and settings.

Supports interval, weekday/hour window filtering, missed-run catch-up (``must_run``),
Picture-in-Picture virtual desktop flag, and webhook failure/completion alert notifications.
"""

from __future__ import annotations

import datetime
import hashlib
import hmac
import json
import logging
import secrets
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import requests

logger = logging.getLogger(__name__)


@dataclass
class WebhookTrigger:
    trigger_id: str
    flow_id: str
    name: str
    secret: str
    param_mapping: dict[str, str] = field(default_factory=dict)
    enabled: bool = True
    created_at: float = 0.0
    last_triggered_at: float | None = None
    trigger_count: int = 0

    def to_dict(self, include_secret: bool = False) -> dict[str, Any]:
        data = asdict(self)
        if not include_secret:
            data["secret"] = "***" if self.secret else ""
        return data


def compute_webhook_signature(secret: str, payload_bytes: bytes) -> str:
    """Compute ``sha256=<hex>`` HMAC-SHA256 signature for inbound webhook verification."""
    digest = hmac.new(secret.encode("utf-8"), payload_bytes, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_webhook_signature(secret: str, payload_bytes: bytes, signature_header: str) -> bool:
    """Verify an inbound ``X-Astron-Signature`` header against the webhook secret."""
    if not secret:
        return True
    supplied = (signature_header or "").strip()
    if not supplied:
        return False
    expected = compute_webhook_signature(secret, payload_bytes)
    raw_hex = expected.split("=", 1)[1]
    return secrets.compare_digest(supplied, expected) or secrets.compare_digest(supplied, raw_hex)


def extract_mapped_params(payload: dict[str, Any], param_mapping: dict[str, str] | None = None) -> dict[str, Any]:
    """Extract flow input variables from a nested JSON payload using dotted paths (e.g. ``data.order.id``)."""
    if not param_mapping:
        return dict(payload) if isinstance(payload, dict) else {"payload": payload}
    out: dict[str, Any] = {}
    for var_name, dotted_path in param_mapping.items():
        cur: Any = payload
        for part in str(dotted_path).split("."):
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            else:
                cur = None
                break
        out[var_name] = cur
    return out


@dataclass
class LocalSchedule:
    schedule_id: str
    flow_id: str
    name: str
    interval_seconds: int
    init_params: dict[str, Any]
    enabled: bool
    last_run_at: float | None
    next_run_at: float
    weekdays: list[int] = field(default_factory=list)
    run_hours: list[int] = field(default_factory=list)
    must_run: bool = False
    use_virtual_desktop: bool = False
    notify_webhook_url: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def dispatch_alert_notification(
    webhook_url: str,
    title: str,
    message_text: str,
    http_post: Callable[..., Any] | None = None,
    timeout: int = 10,
) -> dict[str, Any]:
    """Send an execution alert to a Feishu, DingTalk, or generic JSON webhook."""
    url = webhook_url.strip()
    if not url:
        return {"sent": False, "reason": "empty_webhook_url"}
    post_fn = http_post if http_post is not None else requests.post
    lower = url.lower()
    if "feishu" in lower or "larksuite" in lower:
        body: dict[str, Any] = {"msg_type": "text", "content": {"text": f"[{title}] {message_text}"}}
    elif "dingtalk" in lower or "qyapi.weixin.qq.com" in lower:
        body = {"msgtype": "text", "text": {"content": f"[{title}] {message_text}"}}
    else:
        body = {"title": title, "message": message_text, "timestamp": time.time()}
    resp = post_fn(url, json=body, timeout=timeout)
    status = getattr(resp, "status_code", 200)
    return {"sent": 200 <= int(status) < 300, "status_code": int(status)}


class OfflineWorkspaceStore:
    """Single-file SQLite store replacing cloud MySQL/Casdoor in offline standalone mode."""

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
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS local_schedules (
                    schedule_id TEXT PRIMARY KEY,
                    flow_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    interval_seconds INTEGER NOT NULL,
                    init_params_json TEXT NOT NULL DEFAULT '{}',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    last_run_at REAL,
                    next_run_at REAL NOT NULL,
                    weekdays_json TEXT NOT NULL DEFAULT '[]',
                    run_hours_json TEXT NOT NULL DEFAULT '[]',
                    must_run INTEGER NOT NULL DEFAULT 0,
                    use_virtual_desktop INTEGER NOT NULL DEFAULT 0,
                    notify_webhook_url TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS local_settings (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS execution_history (
                    execution_id TEXT PRIMARY KEY,
                    flow_id TEXT NOT NULL,
                    state TEXT NOT NULL,
                    started_at REAL NOT NULL,
                    finished_at REAL,
                    payload_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS local_hotkeys (
                    hotkey TEXT PRIMARY KEY,
                    flow_id TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS webhook_triggers (
                    trigger_id TEXT PRIMARY KEY,
                    flow_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    secret TEXT NOT NULL DEFAULT '',
                    param_mapping_json TEXT NOT NULL DEFAULT '{}',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    created_at REAL NOT NULL,
                    last_triggered_at REAL,
                    trigger_count INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS webhook_audit_logs (
                    audit_id TEXT PRIMARY KEY,
                    trigger_id TEXT NOT NULL,
                    flow_id TEXT NOT NULL,
                    execution_id TEXT,
                    status TEXT NOT NULL,
                    detail TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL
                );
                """
            )
            existing_cols = {row["name"] for row in conn.execute("PRAGMA table_info(local_schedules)").fetchall()}
            migrations = [
                ("weekdays_json", "TEXT NOT NULL DEFAULT '[]'"),
                ("run_hours_json", "TEXT NOT NULL DEFAULT '[]'"),
                ("must_run", "INTEGER NOT NULL DEFAULT 0"),
                ("use_virtual_desktop", "INTEGER NOT NULL DEFAULT 0"),
                ("notify_webhook_url", "TEXT NOT NULL DEFAULT ''"),
            ]
            for col_name, col_def in migrations:
                if col_name not in existing_cols:
                    conn.execute(f"ALTER TABLE local_schedules ADD COLUMN {col_name} {col_def}")

    @staticmethod
    def _row_to_schedule(r: sqlite3.Row) -> LocalSchedule:
        return LocalSchedule(
            schedule_id=str(r["schedule_id"]),
            flow_id=str(r["flow_id"]),
            name=str(r["name"]),
            interval_seconds=int(r["interval_seconds"]),
            init_params=json.loads(r["init_params_json"]),
            enabled=bool(r["enabled"]),
            last_run_at=r["last_run_at"],
            next_run_at=float(r["next_run_at"]),
            weekdays=list(json.loads(r["weekdays_json"] or "[]")),
            run_hours=list(json.loads(r["run_hours_json"] or "[]")),
            must_run=bool(r["must_run"]),
            use_virtual_desktop=bool(r["use_virtual_desktop"]),
            notify_webhook_url=str(r["notify_webhook_url"] or ""),
        )

    def create_schedule(
        self,
        flow_id: str,
        name: str,
        interval_seconds: int,
        init_params: dict[str, Any] | None = None,
        enabled: bool = True,
        weekdays: list[int] | None = None,
        run_hours: list[int] | None = None,
        must_run: bool = False,
        use_virtual_desktop: bool = False,
        notify_webhook_url: str = "",
    ) -> LocalSchedule:
        if interval_seconds < 5:
            raise ValueError("interval_seconds must be at least 5 seconds.")
        sid = uuid.uuid4().hex[:12]
        now = time.time()
        next_run = now + interval_seconds
        params = init_params or {}
        wd = [int(d) for d in (weekdays or []) if 1 <= int(d) <= 7]
        hrs = [int(h) for h in (run_hours or []) if 0 <= int(h) <= 23]
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO local_schedules (
                    schedule_id, flow_id, name, interval_seconds, init_params_json,
                    enabled, last_run_at, next_run_at, weekdays_json, run_hours_json,
                    must_run, use_virtual_desktop, notify_webhook_url
                )
                VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sid,
                    flow_id,
                    name,
                    interval_seconds,
                    json.dumps(params, ensure_ascii=False),
                    int(enabled),
                    next_run,
                    json.dumps(wd),
                    json.dumps(hrs),
                    int(must_run),
                    int(use_virtual_desktop),
                    notify_webhook_url.strip(),
                ),
            )
        return LocalSchedule(
            schedule_id=sid,
            flow_id=flow_id,
            name=name,
            interval_seconds=interval_seconds,
            init_params=params,
            enabled=enabled,
            last_run_at=None,
            next_run_at=next_run,
            weekdays=wd,
            run_hours=hrs,
            must_run=must_run,
            use_virtual_desktop=use_virtual_desktop,
            notify_webhook_url=notify_webhook_url.strip(),
        )

    def list_schedules(self) -> list[LocalSchedule]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM local_schedules ORDER BY next_run_at ASC").fetchall()
        return [self._row_to_schedule(r) for r in rows]

    def delete_schedule(self, schedule_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM local_schedules WHERE schedule_id = ?", (schedule_id,))
        return cur.rowcount > 0

    def pop_due_schedules(self, now: float | None = None) -> list[LocalSchedule]:
        ts = now if now is not None else time.time()
        dt = datetime.datetime.fromtimestamp(ts)
        iso_weekday = dt.isoweekday()  # 1=Mon .. 7=Sun
        hour = dt.hour

        due: list[LocalSchedule] = []
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM local_schedules WHERE enabled = 1 AND next_run_at <= ?",
                (ts,),
            ).fetchall()
            for r in rows:
                sched = self._row_to_schedule(r)
                window_ok = (not sched.weekdays or iso_weekday in sched.weekdays) and (
                    not sched.run_hours or hour in sched.run_hours
                )
                overdue_catchup = sched.must_run and (ts - sched.next_run_at) >= sched.interval_seconds
                next_ts = ts + sched.interval_seconds
                if window_ok or overdue_catchup:
                    conn.execute(
                        "UPDATE local_schedules SET last_run_at = ?, next_run_at = ? WHERE schedule_id = ?",
                        (ts, next_ts, sched.schedule_id),
                    )
                    sched.last_run_at = ts
                    sched.next_run_at = next_ts
                    due.append(sched)
                else:
                    conn.execute(
                        "UPDATE local_schedules SET next_run_at = ? WHERE schedule_id = ?",
                        (next_ts, sched.schedule_id),
                    )
        return due

    def set_setting(self, key: str, value: Any) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO local_settings (key, value_json) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json",
                (key, json.dumps(value, ensure_ascii=False)),
            )

    def get_setting(self, key: str, default: Any = None) -> Any:
        with self._connect() as conn:
            row = conn.execute("SELECT value_json FROM local_settings WHERE key = ?", (key,)).fetchone()
        return json.loads(row["value_json"]) if row else default

    def record_execution(self, execution_dict: dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO execution_history (execution_id, flow_id, state, started_at, finished_at, payload_json)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(execution_id) DO UPDATE SET
                    state = excluded.state,
                    finished_at = excluded.finished_at,
                    payload_json = excluded.payload_json
                """,
                (
                    str(execution_dict["execution_id"]),
                    str(execution_dict["flow_id"]),
                    str(execution_dict["state"]),
                    float(execution_dict.get("started_at", 0.0)),
                    execution_dict.get("finished_at"),
                    json.dumps(execution_dict, ensure_ascii=False, default=str),
                ),
            )

    def list_execution_history(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT payload_json FROM execution_history ORDER BY started_at DESC LIMIT ?",
                (max(1, min(limit, 500)),),
            ).fetchall()
        return [json.loads(r["payload_json"]) for r in rows]

    def bind_hotkey(self, hotkey: str, flow_id: str, description: str = "", enabled: bool = True) -> dict[str, Any]:
        norm = hotkey.strip().upper()
        if not norm:
            raise ValueError("hotkey must not be empty.")
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO local_hotkeys (hotkey, flow_id, description, enabled, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(hotkey) DO UPDATE SET
                    flow_id = excluded.flow_id,
                    description = excluded.description,
                    enabled = excluded.enabled,
                    updated_at = excluded.updated_at
                """,
                (norm, flow_id, description, int(enabled), now),
            )
        return {"hotkey": norm, "flow_id": flow_id, "description": description, "enabled": enabled, "updated_at": now}

    def list_hotkeys(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM local_hotkeys ORDER BY hotkey ASC").fetchall()
        return [
            {
                "hotkey": str(r["hotkey"]),
                "flow_id": str(r["flow_id"]),
                "description": str(r["description"]),
                "enabled": bool(r["enabled"]),
                "updated_at": float(r["updated_at"]),
            }
            for r in rows
        ]

    def delete_hotkey(self, hotkey: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM local_hotkeys WHERE hotkey = ?", (hotkey.strip().upper(),))
        return cur.rowcount > 0

    @staticmethod
    def _row_to_webhook(r: sqlite3.Row) -> WebhookTrigger:
        return WebhookTrigger(
            trigger_id=str(r["trigger_id"]),
            flow_id=str(r["flow_id"]),
            name=str(r["name"]),
            secret=str(r["secret"] or ""),
            param_mapping=dict(json.loads(r["param_mapping_json"] or "{}")),
            enabled=bool(r["enabled"]),
            created_at=float(r["created_at"]),
            last_triggered_at=r["last_triggered_at"],
            trigger_count=int(r["trigger_count"] or 0),
        )

    def create_webhook_trigger(
        self,
        flow_id: str,
        name: str,
        secret: str | None = None,
        param_mapping: dict[str, str] | None = None,
        enabled: bool = True,
    ) -> WebhookTrigger:
        tid = f"wh_{uuid.uuid4().hex[:12]}"
        actual_secret = secrets.token_urlsafe(24) if secret is None else secret
        mapping = {str(k): str(v) for k, v in (param_mapping or {}).items()}
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO webhook_triggers (
                    trigger_id, flow_id, name, secret, param_mapping_json, enabled, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (tid, flow_id, name, actual_secret, json.dumps(mapping, ensure_ascii=False), int(enabled), now),
            )
        return WebhookTrigger(
            trigger_id=tid,
            flow_id=flow_id,
            name=name,
            secret=actual_secret,
            param_mapping=mapping,
            enabled=enabled,
            created_at=now,
        )

    def list_webhook_triggers(self) -> list[WebhookTrigger]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM webhook_triggers ORDER BY created_at DESC").fetchall()
        return [self._row_to_webhook(r) for r in rows]

    def get_webhook_trigger(self, trigger_id: str) -> WebhookTrigger | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM webhook_triggers WHERE trigger_id = ?", (trigger_id,)).fetchone()
        return self._row_to_webhook(row) if row else None

    def delete_webhook_trigger(self, trigger_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM webhook_triggers WHERE trigger_id = ?", (trigger_id,))
        return cur.rowcount > 0

    def record_webhook_audit(
        self,
        trigger_id: str,
        flow_id: str,
        status: str,
        execution_id: str | None = None,
        detail: str = "",
    ) -> dict[str, Any]:
        aid = uuid.uuid4().hex[:12]
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO webhook_audit_logs (audit_id, trigger_id, flow_id, execution_id, status, detail, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (aid, trigger_id, flow_id, execution_id, status, detail, now),
            )
            if status == "triggered":
                conn.execute(
                    """
                    UPDATE webhook_triggers
                    SET last_triggered_at = ?, trigger_count = trigger_count + 1
                    WHERE trigger_id = ?
                    """,
                    (now, trigger_id),
                )
        return {
            "audit_id": aid,
            "trigger_id": trigger_id,
            "flow_id": flow_id,
            "execution_id": execution_id,
            "status": status,
            "detail": detail,
            "created_at": now,
        }

    def list_webhook_audits(self, trigger_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        lim = max(1, min(int(limit), 200))
        with self._connect() as conn:
            if trigger_id:
                rows = conn.execute(
                    "SELECT * FROM webhook_audit_logs WHERE trigger_id = ? ORDER BY created_at DESC LIMIT ?",
                    (trigger_id, lim),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM webhook_audit_logs ORDER BY created_at DESC LIMIT ?",
                    (lim,),
                ).fetchall()
        return [dict(r) for r in rows]


class LocalScheduleTicker:
    """Lightweight daemon thread dispatching due schedules with optional webhook failure alerts."""

    def __init__(
        self,
        store: OfflineWorkspaceStore,
        trigger_fn: Callable[[LocalSchedule], Any],
        poll_seconds: float = 1.0,
        http_post: Callable[..., Any] | None = None,
    ):
        self.store = store
        self.trigger_fn = trigger_fn
        self.poll_seconds = poll_seconds
        self._http_post = http_post
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def tick_once(self, now: float | None = None) -> int:
        due = self.store.pop_due_schedules(now=now)
        for sched in due:
            try:
                self.trigger_fn(sched)
            except Exception as exc:
                logger.exception("Scheduled flow '%s' failed", sched.flow_id)
                if sched.notify_webhook_url:
                    try:
                        dispatch_alert_notification(
                            webhook_url=sched.notify_webhook_url,
                            title=f"AstronRPA 定时任务失败: {sched.name}",
                            message_text=f"flow_id={sched.flow_id}, error={exc}",
                            http_post=self._http_post,
                        )
                    except Exception:
                        logger.warning("Failed to dispatch schedule alert webhook for %s", sched.schedule_id)
        return len(due)

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="astron-local-scheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def _loop(self) -> None:
        while not self._stop.is_set():
            self.tick_once()
            self._stop.wait(self.poll_seconds)
