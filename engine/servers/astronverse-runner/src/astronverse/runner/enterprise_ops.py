"""Enterprise ops inspired by ShadowBot 6.4.14:
- Work Queue service with priority, deduplication, dead-letter tracking & failed-item reenqueue
- 7x24 Robot Health Telemetry & Crash Diagnostic Bundle exporter
- Global execution log keyword/regex search
- Interactive Android touch/swipe/input passthrough control
- Enhanced Enterprise Word (.docx) PDD generator with executive summary & ROI estimates
"""

from __future__ import annotations

import datetime
import json
import os
import platform
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path
from typing import Any


class WorkQueueService:
    """Persistent enterprise producer-consumer Work Queue with priority, dedupe, retries & reenqueue."""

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
                CREATE TABLE IF NOT EXISTS enterprise_work_queues (
                    item_id TEXT PRIMARY KEY,
                    queue_name TEXT NOT NULL,
                    dedupe_key TEXT DEFAULT '',
                    priority INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'new',
                    payload_json TEXT NOT NULL DEFAULT '{}',
                    output_json TEXT NOT NULL DEFAULT '{}',
                    error TEXT NOT NULL DEFAULT '',
                    retry_count INTEGER NOT NULL DEFAULT 0,
                    max_retries INTEGER NOT NULL DEFAULT 3,
                    worker_id TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_ewq_pop
                ON enterprise_work_queues (queue_name, status, priority DESC, created_at ASC)
                """
            )

    def enqueue(
        self,
        queue_name: str,
        payload: Any,
        priority: int = 0,
        dedupe_key: str = "",
        max_retries: int = 3,
    ) -> dict[str, Any]:
        qname = str(queue_name or "default").strip()
        dkey = str(dedupe_key or "").strip()
        now = time.time()
        with self._connect() as conn:
            if dkey:
                dup = conn.execute(
                    "SELECT item_id, status FROM enterprise_work_queues WHERE queue_name = ? AND dedupe_key = ?",
                    (qname, dkey),
                ).fetchone()
                if dup is not None:
                    return {
                        "enqueued": False,
                        "duplicate": True,
                        "item_id": str(dup["item_id"]),
                        "status": str(dup["status"]),
                    }
            item_id = f"qi_{secrets.token_hex(6)}"
            conn.execute(
                """
                INSERT INTO enterprise_work_queues (
                    item_id, queue_name, dedupe_key, priority, status,
                    payload_json, max_retries, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, 'new', ?, ?, ?, ?)
                """,
                (
                    item_id,
                    qname,
                    dkey,
                    int(priority),
                    json.dumps(payload, ensure_ascii=False, default=str),
                    max(0, int(max_retries)),
                    now,
                    now,
                ),
            )
        return {"enqueued": True, "duplicate": False, "item_id": item_id, "queue_name": qname, "status": "new"}

    def dequeue(self, queue_name: str, worker_id: str = "worker") -> dict[str, Any]:
        qname = str(queue_name or "default").strip()
        now = time.time()
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM enterprise_work_queues
                WHERE queue_name = ? AND status = 'new'
                ORDER BY priority DESC, created_at ASC
                LIMIT 1
                """,
                (qname,),
            ).fetchone()
            if row is None:
                return {"found": False, "item": None}
            conn.execute(
                "UPDATE enterprise_work_queues SET status = 'in_progress', worker_id = ?, updated_at = ? WHERE item_id = ?",
                (str(worker_id or "worker"), now, row["item_id"]),
            )
            item = dict(row)
            item["status"] = "in_progress"
            item["worker_id"] = str(worker_id or "worker")
            item["payload"] = json.loads(item.pop("payload_json") or "{}")
            item["output"] = json.loads(item.pop("output_json") or "{}")
            return {"found": True, "item": item}

    def ack(self, item_id: str, success: bool = True, output: Any = None, error: str = "") -> dict[str, Any]:
        now = time.time()
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM enterprise_work_queues WHERE item_id = ?", (item_id,)).fetchone()
            if row is None:
                raise KeyError(f"Queue item '{item_id}' not found.")
            if success:
                status = "succeeded"
                retry_count = int(row["retry_count"])
            else:
                retry_count = int(row["retry_count"]) + 1
                status = "new" if retry_count <= int(row["max_retries"]) else "dead_letter"
            conn.execute(
                """
                UPDATE enterprise_work_queues
                SET status = ?, output_json = ?, error = ?, retry_count = ?, updated_at = ?
                WHERE item_id = ?
                """,
                (
                    status,
                    json.dumps(output if output is not None else {}, ensure_ascii=False, default=str),
                    str(error or ""),
                    retry_count,
                    now,
                    item_id,
                ),
            )
        return {"ok": True, "item_id": item_id, "status": status, "retry_count": retry_count}

    def reenqueue(self, queue_name: str = "", item_ids: list[str] | None = None) -> dict[str, Any]:
        """Re-queue failed or dead-letter items back to ``new`` status for replay."""
        now = time.time()
        with self._connect() as conn:
            if item_ids:
                placeholders = ",".join("?" for _ in item_ids)
                cur = conn.execute(
                    f"""
                    UPDATE enterprise_work_queues
                    SET status = 'new', retry_count = 0, error = '', updated_at = ?
                    WHERE item_id IN ({placeholders})
                    """,
                    [now, *item_ids],
                )
            elif queue_name.strip():
                cur = conn.execute(
                    """
                    UPDATE enterprise_work_queues
                    SET status = 'new', retry_count = 0, error = '', updated_at = ?
                    WHERE queue_name = ? AND status IN ('failed', 'dead_letter')
                    """,
                    (now, queue_name.strip()),
                )
            else:
                cur = conn.execute(
                    """
                    UPDATE enterprise_work_queues
                    SET status = 'new', retry_count = 0, error = '', updated_at = ?
                    WHERE status IN ('failed', 'dead_letter')
                    """,
                    (now,),
                )
        return {"ok": True, "reenqueued_count": int(cur.rowcount)}

    def list_queues(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT queue_name,
                       COUNT(*) AS total,
                       SUM(CASE WHEN status = 'new' THEN 1 ELSE 0 END) AS pending,
                       SUM(CASE WHEN status = 'in_progress' THEN 1 ELSE 0 END) AS in_progress,
                       SUM(CASE WHEN status = 'succeeded' THEN 1 ELSE 0 END) AS succeeded,
                       SUM(CASE WHEN status IN ('failed', 'dead_letter') THEN 1 ELSE 0 END) AS failed
                FROM enterprise_work_queues
                GROUP BY queue_name
                ORDER BY queue_name ASC
                """
            ).fetchall()
        return [dict(r) for r in rows]


def collect_robot_health_telemetry(warn_mem_mb: float = 1500.0) -> dict[str, Any]:
    """Collect 7x24 unattended robot health metrics (CPU, RSS/RAM, swap/pagefile, threads, disk)."""
    disk = shutil.disk_usage(str(Path.home()))
    rss_mb = 0.0
    cpu_pct = 0.0
    sys_ram_pct = 0.0
    swap_pct = 0.0
    open_files = 0
    try:
        import psutil

        proc = psutil.Process(os.getpid())
        rss_mb = round(proc.memory_info().rss / (1024 * 1024), 2)
        cpu_pct = round(psutil.cpu_percent(interval=0.0), 1)
        sys_ram_pct = round(psutil.virtual_memory().percent, 1)
        swap_pct = round(psutil.swap_memory().percent, 1)
        try:
            open_files = len(proc.open_files())
        except Exception:
            open_files = 0
    except ImportError:
        try:
            import resource

            ru = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            # macOS returns bytes, Linux returns KiB
            rss_mb = round(ru / (1024 * 1024) if sys.platform == "darwin" else ru / 1024, 2)
        except Exception:
            rss_mb = 0.0

    warnings: list[str] = []
    if rss_mb >= float(warn_mem_mb):
        warnings.append(f"Process RSS ({rss_mb} MB) exceeds threshold ({warn_mem_mb} MB)")
    if sys_ram_pct >= 90.0:
        warnings.append(f"Host RAM usage critical ({sys_ram_pct}%)")
    free_gb = round(disk.free / (1024**3), 2)
    if free_gb < 2.0:
        warnings.append(f"Low disk space ({free_gb} GB free)")

    return {
        "healthy": len(warnings) == 0,
        "timestamp": time.time(),
        "pid": os.getpid(),
        "platform": platform.platform(),
        "python_version": platform.python_version(),
        "process_rss_mb": rss_mb,
        "thread_count": threading.active_count(),
        "open_files": open_files,
        "cpu_percent": cpu_pct,
        "system_ram_percent": sys_ram_pct,
        "pagefile_swap_percent": swap_pct,
        "disk_free_gb": free_gb,
        "warnings": warnings,
    }


def create_crash_diagnostic_bundle(
    output_dir: Path | str,
    error_message: str = "",
    traceback_text: str = "",
    log_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Generate a sanitized crash diagnostic ZIP (telemetry, stacktrace, redacted env, recent logs)."""
    out_root = Path(output_dir).expanduser().resolve()
    out_root.mkdir(parents=True, exist_ok=True)
    ts_str = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    zip_path = out_root / f"astron_crash_diag_{ts_str}.zip"

    telemetry = collect_robot_health_telemetry()
    redacted_env = {
        k: ("***" if any(s in k.lower() for s in ("secret", "token", "key", "pass", "auth")) else v)
        for k, v in sorted(os.environ.items())
    }
    report = {
        "generated_at": ts_str,
        "error_message": str(error_message or ""),
        "traceback": str(traceback_text or ""),
        "telemetry": telemetry,
        "env": redacted_env,
    }

    included_logs: list[str] = []
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("diagnostics.json", json.dumps(report, ensure_ascii=False, indent=2))
        if log_dir is not None and Path(log_dir).is_dir():
            log_files = sorted(
                [p for p in Path(log_dir).rglob("*") if p.is_file() and p.suffix.lower() in {".log", ".jsonl", ".txt"}],
                key=lambda x: x.stat().st_mtime,
                reverse=True,
            )[:5]
            for lf in log_files:
                zf.writestr(f"logs/{lf.name}", lf.read_text(encoding="utf-8", errors="replace")[-32000:])
                included_logs.append(lf.name)

    return {
        "ok": True,
        "bundle_path": str(zip_path),
        "size_bytes": zip_path.stat().st_size,
        "included_logs": included_logs,
        "healthy": telemetry["healthy"],
    }


def search_execution_logs(
    log_dir: Path | str,
    query: str,
    max_hits: int = 100,
    use_regex: bool = False,
) -> dict[str, Any]:
    """Search across all local execution logs by substring or regex, returning file + line context."""
    root = Path(log_dir).expanduser().resolve()
    if not root.is_dir():
        return {"query": query, "hit_count": 0, "hits": []}
    q = str(query or "").strip()
    if not q:
        return {"query": query, "hit_count": 0, "hits": []}
    rx = re.compile(q, re.IGNORECASE) if use_regex else None
    cap = max(1, min(int(max_hits), 500))
    hits: list[dict[str, Any]] = []

    files = sorted(
        [p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in {".log", ".jsonl", ".txt", ".json"}],
        key=lambda x: x.stat().st_mtime,
        reverse=True,
    )
    for f in files:
        try:
            for lineno, line in enumerate(f.read_text(encoding="utf-8", errors="replace").splitlines(), start=1):
                matched = bool(rx.search(line)) if rx is not None else (q.lower() in line.lower())
                if matched:
                    hits.append({"file": f.name, "path": str(f), "line": lineno, "text": line[:300]})
                    if len(hits) >= cap:
                        return {"query": query, "hit_count": len(hits), "truncated": True, "hits": hits}
        except OSError:
            continue
    return {"query": query, "hit_count": len(hits), "truncated": False, "hits": hits}


def dispatch_mobile_touch(
    serial: str,
    action: str,
    x: int = 0,
    y: int = 0,
    x2: int = 0,
    y2: int = 0,
    text: str = "",
    duration_ms: int = 300,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Send live touch/swipe/text/keyevent commands to an Android device over ADB for real-time screen control."""
    ser = str(serial or "").strip()
    if not ser:
        raise ValueError("serial is required")
    act = str(action or "tap").strip().lower()
    if act == "tap":
        adb_args = ["shell", "input", "tap", str(int(x)), str(int(y))]
    elif act == "swipe":
        adb_args = ["shell", "input", "swipe", str(int(x)), str(int(y)), str(int(x2)), str(int(y2)), str(int(duration_ms))]
    elif act == "text":
        safe_txt = str(text or "").replace(" ", "%s")
        adb_args = ["shell", "input", "text", safe_txt]
    elif act == "keyevent":
        adb_args = ["shell", "input", "keyevent", str(text or "KEYCODE_BACK")]
    else:
        raise ValueError(f"Unsupported mobile action: {action} (tap|swipe|text|keyevent)")

    cmd = ["adb", "-s", ser, *adb_args]
    if dry_run:
        return {"ok": True, "dry_run": True, "serial": ser, "action": act, "command": cmd}
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=15, check=False)
    return {
        "ok": proc.returncode == 0,
        "dry_run": False,
        "serial": ser,
        "action": act,
        "returncode": proc.returncode,
        "stdout": proc.stdout.strip(),
        "stderr": proc.stderr.strip(),
    }
