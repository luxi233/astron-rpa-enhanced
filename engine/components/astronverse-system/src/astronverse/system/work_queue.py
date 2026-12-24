"""Local SQLite-backed RPA Work Queue atomics for AstronRPA.

Provides Yingdao-parity work queue orchestration:
- WorkQueue.add_queue_item (新增队列项)
- WorkQueue.fetch_queue_items (循环获取队列项)
- WorkQueue.update_queue_item (更新队列项)
- WorkQueue.requeue_item (队列项重新排队)
"""

from __future__ import annotations

import json
import sqlite3
import tempfile
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from astronverse.actionlib import (
    AtomicFormType,
    AtomicFormTypeMeta,
    AtomicLevel,
    AtomicOption,
    DynamicsItem,
)
from astronverse.actionlib.atomic import atomicMg

_DEFAULT_DB_PATH = str(Path(tempfile.gettempdir()) / "astron_rpa_work_queue.db")
_VALID_STATUSES = {"pending", "in_progress", "completed", "failed", "abandoned"}

_QUEUE_STATUS_OPTIONS = [
    AtomicOption(label="待处理", value="pending"),
    AtomicOption(label="处理中", value="in_progress"),
    AtomicOption(label="处理完成", value="completed"),
    AtomicOption(label="异常报错", value="failed"),
    AtomicOption(label="已放弃", value="abandoned"),
]

_UPDATE_STATUS_OPTIONS = [
    AtomicOption(label="处理完成", value="completed"),
    AtomicOption(label="异常报错", value="failed"),
    AtomicOption(label="已放弃", value="abandoned"),
    AtomicOption(label="处理中", value="in_progress"),
    AtomicOption(label="待处理", value="pending"),
]

_DB_PATH_FORM = AtomicFormTypeMeta(
    type=AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
    params={"filters": [".db", ".sqlite"], "file_type": "file"},
)


def _utc_now_iso(offset_seconds: float = 0.0) -> str:
    return datetime.fromtimestamp(time.time() + offset_seconds, tz=UTC).isoformat()


def _connect(db_path: str) -> sqlite3.Connection:
    resolved = Path(db_path or _DEFAULT_DB_PATH).expanduser().resolve()
    resolved.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(resolved))
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS work_queue_items (
            item_id TEXT PRIMARY KEY,
            queue_name TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            priority INTEGER NOT NULL DEFAULT 0,
            dedup_key TEXT DEFAULT '',
            retry_count INTEGER NOT NULL DEFAULT 0,
            max_retries INTEGER NOT NULL DEFAULT 3,
            available_at TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            output_json TEXT DEFAULT '',
            error_message TEXT DEFAULT ''
        )
        """
    )
    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_wq_queue_status_prio
        ON work_queue_items (queue_name, status, priority DESC, created_at ASC)
        """
    )
    conn.commit()
    return conn


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    payload_raw = row["payload_json"]
    try:
        payload = json.loads(payload_raw)
    except (TypeError, json.JSONDecodeError):
        payload = payload_raw
    output_raw = row["output_json"]
    if output_raw:
        try:
            output_data: Any = json.loads(output_raw)
        except (TypeError, json.JSONDecodeError):
            output_data = output_raw
    else:
        output_data = None
    return {
        "item_id": row["item_id"],
        "queue_name": row["queue_name"],
        "payload": payload,
        "status": row["status"],
        "priority": row["priority"],
        "dedup_key": row["dedup_key"],
        "retry_count": row["retry_count"],
        "max_retries": row["max_retries"],
        "available_at": row["available_at"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "output_data": output_data,
        "error_message": row["error_message"],
    }


class WorkQueue:
    """SQLite-backed work queue atomics for transactional RPA job processing."""

    @staticmethod
    @atomicMg.atomic(
        "WorkQueue",
        inputList=[
            atomicMg.param(
                "queue_name",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                required=True,
            ),
            atomicMg.param(
                "payload",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
                required=True,
            ),
            atomicMg.param(
                "priority",
                types="Int",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                required=False,
            ),
            atomicMg.param(
                "dedup_key",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
                required=False,
            ),
            atomicMg.param(
                "delay_seconds",
                types="Int",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
                required=False,
            ),
            atomicMg.param(
                "max_retries",
                types="Int",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
                required=False,
            ),
            atomicMg.param(
                "db_path",
                types="Str",
                formType=_DB_PATH_FORM,
                level=AtomicLevel.ADVANCED.value,
                required=False,
            ),
        ],
        outputList=[
            atomicMg.param(
                "queue_item",
                types="Dict",
                formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value),
            )
        ],
    )
    def add_queue_item(
        queue_name: str,
        payload: Any,
        priority: int = 0,
        dedup_key: str = "",
        delay_seconds: int = 0,
        max_retries: int = 3,
        db_path: str = "",
    ) -> dict[str, Any]:
        """Enqueue a single item (or batch if ``payload`` is a list of dicts when ``dedup_key`` is empty)."""
        qname = str(queue_name).strip()
        if not qname:
            raise ValueError("queue_name must not be empty.")
        now_iso = _utc_now_iso()
        avail_iso = _utc_now_iso(max(0, int(delay_seconds)))
        conn = _connect(db_path)
        try:
            if dedup_key:
                existing = conn.execute(
                    """
                    SELECT * FROM work_queue_items
                    WHERE queue_name = ? AND dedup_key = ? AND status IN ('pending', 'in_progress')
                    LIMIT 1
                    """,
                    (qname, dedup_key),
                ).fetchone()
                if existing is not None:
                    res = _row_to_dict(existing)
                    res["duplicated"] = True
                    return res

            item_id = f"wq_{uuid.uuid4().hex[:16]}"
            payload_json = json.dumps(payload, ensure_ascii=False, default=str)
            conn.execute(
                """
                INSERT INTO work_queue_items (
                    item_id, queue_name, payload_json, status, priority, dedup_key,
                    retry_count, max_retries, available_at, created_at, updated_at
                ) VALUES (?, ?, ?, 'pending', ?, ?, 0, ?, ?, ?, ?)
                """,
                (
                    item_id,
                    qname,
                    payload_json,
                    int(priority),
                    str(dedup_key or ""),
                    max(0, int(max_retries)),
                    avail_iso,
                    now_iso,
                    now_iso,
                ),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM work_queue_items WHERE item_id = ?", (item_id,)).fetchone()
            res = _row_to_dict(row)
            res["duplicated"] = False
            return res
        finally:
            conn.close()

    @staticmethod
    @atomicMg.atomic(
        "WorkQueue",
        inputList=[
            atomicMg.param(
                "queue_name",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                required=True,
            ),
            atomicMg.param(
                "max_items",
                types="Int",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                required=False,
            ),
            atomicMg.param(
                "status_filter",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.SELECT.value),
                options=_QUEUE_STATUS_OPTIONS,
                required=False,
            ),
            atomicMg.param(
                "lock_items",
                types="Bool",
                formType=AtomicFormTypeMeta(type=AtomicFormType.SWITCH.value),
                level=AtomicLevel.ADVANCED.value,
                dynamics=[
                    DynamicsItem(
                        key="$this.lock_items.show",
                        expression="return $this.status_filter.value == 'pending'",
                    )
                ],
                required=False,
            ),
            atomicMg.param(
                "db_path",
                types="Str",
                formType=_DB_PATH_FORM,
                level=AtomicLevel.ADVANCED.value,
                required=False,
            ),
        ],
        outputList=[
            atomicMg.param(
                "items",
                types="List",
                formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value),
            )
        ],
    )
    def fetch_queue_items(
        queue_name: str,
        max_items: int = 10,
        status_filter: str = "pending",
        lock_items: bool = True,
        db_path: str = "",
    ) -> list[dict[str, Any]]:
        """Fetch ready work queue items ordered by priority DESC, created_at ASC and optionally lock them."""
        qname = str(queue_name).strip()
        if not qname:
            raise ValueError("queue_name must not be empty.")
        limit = max(1, int(max_items))
        now_iso = _utc_now_iso()
        conn = _connect(db_path)
        try:
            if status_filter == "pending":
                rows = conn.execute(
                    """
                    SELECT * FROM work_queue_items
                    WHERE queue_name = ? AND status = 'pending' AND available_at <= ?
                    ORDER BY priority DESC, created_at ASC
                    LIMIT ?
                    """,
                    (qname, now_iso, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM work_queue_items
                    WHERE queue_name = ? AND status = ?
                    ORDER BY priority DESC, created_at ASC
                    LIMIT ?
                    """,
                    (qname, status_filter, limit),
                ).fetchall()

            results: list[dict[str, Any]] = []
            for row in rows:
                item = _row_to_dict(row)
                if lock_items and row["status"] == "pending":
                    conn.execute(
                        "UPDATE work_queue_items SET status = 'in_progress', updated_at = ? WHERE item_id = ?",
                        (now_iso, row["item_id"]),
                    )
                    item["status"] = "in_progress"
                    item["updated_at"] = now_iso
                results.append(item)
            if lock_items and results:
                conn.commit()
            return results
        finally:
            conn.close()

    @staticmethod
    @atomicMg.atomic(
        "WorkQueue",
        inputList=[
            atomicMg.param(
                "item_id",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                required=True,
            ),
            atomicMg.param(
                "status",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.SELECT.value),
                options=_UPDATE_STATUS_OPTIONS,
                required=True,
            ),
            atomicMg.param(
                "output_data",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
                required=False,
            ),
            atomicMg.param(
                "error_message",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
                dynamics=[
                    DynamicsItem(
                        key="$this.error_message.show",
                        expression="return ['failed', 'abandoned'].includes($this.status.value)",
                    )
                ],
                required=False,
            ),
            atomicMg.param(
                "db_path",
                types="Str",
                formType=_DB_PATH_FORM,
                level=AtomicLevel.ADVANCED.value,
                required=False,
            ),
        ],
        outputList=[
            atomicMg.param(
                "queue_item",
                types="Dict",
                formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value),
            )
        ],
    )
    def update_queue_item(
        item_id: str,
        status: str,
        output_data: Any = None,
        error_message: str = "",
        db_path: str = "",
    ) -> dict[str, Any]:
        """Update a work queue item's status, output payload, and/or error message."""
        norm_status = str(status).strip().lower()
        if norm_status not in _VALID_STATUSES:
            raise ValueError(f"Unsupported status '{status}'. Expected one of: {sorted(_VALID_STATUSES)}")
        now_iso = _utc_now_iso()
        output_json = "" if output_data is None else json.dumps(output_data, ensure_ascii=False, default=str)
        conn = _connect(db_path)
        try:
            cur = conn.execute(
                """
                UPDATE work_queue_items
                SET status = ?, output_json = ?, error_message = ?, updated_at = ?
                WHERE item_id = ?
                """,
                (norm_status, output_json, str(error_message or ""), now_iso, item_id),
            )
            if cur.rowcount == 0:
                raise KeyError(f"Work queue item '{item_id}' not found.")
            conn.commit()
            row = conn.execute("SELECT * FROM work_queue_items WHERE item_id = ?", (item_id,)).fetchone()
            return _row_to_dict(row)
        finally:
            conn.close()

    @staticmethod
    @atomicMg.atomic(
        "WorkQueue",
        inputList=[
            atomicMg.param(
                "item_id",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                required=True,
            ),
            atomicMg.param(
                "delay_seconds",
                types="Int",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                required=False,
            ),
            atomicMg.param(
                "error_message",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
                required=False,
            ),
            atomicMg.param(
                "priority",
                types="Int",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
                required=False,
            ),
            atomicMg.param(
                "db_path",
                types="Str",
                formType=_DB_PATH_FORM,
                level=AtomicLevel.ADVANCED.value,
                required=False,
            ),
        ],
        outputList=[
            atomicMg.param(
                "requeue_result",
                types="Dict",
                formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value),
            )
        ],
    )
    def requeue_item(
        item_id: str,
        delay_seconds: int = 0,
        error_message: str = "",
        priority: int | None = None,
        db_path: str = "",
    ) -> dict[str, Any]:
        """Return a work queue item to ``pending`` with incremented retry_count, or mark ``failed`` if exhausted."""
        now_iso = _utc_now_iso()
        avail_iso = _utc_now_iso(max(0, int(delay_seconds)))
        conn = _connect(db_path)
        try:
            row = conn.execute("SELECT * FROM work_queue_items WHERE item_id = ?", (item_id,)).fetchone()
            if row is None:
                raise KeyError(f"Work queue item '{item_id}' not found.")
            new_retry = int(row["retry_count"]) + 1
            max_retries = int(row["max_retries"])
            new_prio = int(row["priority"]) if priority is None else int(priority)
            if new_retry > max_retries:
                conn.execute(
                    """
                    UPDATE work_queue_items
                    SET status = 'failed', retry_count = ?, error_message = ?, updated_at = ?
                    WHERE item_id = ?
                    """,
                    (new_retry, str(error_message or "max retries exceeded"), now_iso, item_id),
                )
                conn.commit()
                updated = conn.execute("SELECT * FROM work_queue_items WHERE item_id = ?", (item_id,)).fetchone()
                res = _row_to_dict(updated)
                res["requeued"] = False
                return res

            conn.execute(
                """
                UPDATE work_queue_items
                SET status = 'pending', retry_count = ?, priority = ?, available_at = ?,
                    error_message = ?, updated_at = ?
                WHERE item_id = ?
                """,
                (new_retry, new_prio, avail_iso, str(error_message or ""), now_iso, item_id),
            )
            conn.commit()
            updated = conn.execute("SELECT * FROM work_queue_items WHERE item_id = ?", (item_id,)).fetchone()
            res = _row_to_dict(updated)
            res["requeued"] = True
            return res
        finally:
            conn.close()
