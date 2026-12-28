"""Production-grade RPA reliability atomics: Checkpoint resume, Failure Black-Box snapshots, and Global Popup Watcher."""

from __future__ import annotations

import datetime
import json
import platform
import re
import sqlite3
import threading
import uuid
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from astronverse.actionlib.atomic import atomicMg

_SENSITIVE_KEY_RE = re.compile(r"(password|passwd|secret|token|api_key|cookie|credential|private_key)", re.IGNORECASE)


def _default_checkpoint_db() -> Path:
    db = Path.home() / ".astron-rpa" / "checkpoints.sqlite3"
    db.parent.mkdir(parents=True, exist_ok=True)
    return db


def _open_cp_db(db_path: str = "") -> sqlite3.Connection:
    path = Path(db_path).expanduser().resolve() if db_path.strip() else _default_checkpoint_db()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS checkpoint_jobs (
            job_id TEXT PRIMARY KEY,
            total_items INTEGER DEFAULT 0,
            created_at TEXT,
            updated_at TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS checkpoint_items (
            job_id TEXT NOT NULL,
            item_key TEXT NOT NULL,
            status TEXT NOT NULL,
            meta_json TEXT,
            updated_at TEXT,
            PRIMARY KEY (job_id, item_key)
        )
        """
    )
    conn.commit()
    return conn


def _sanitize_value(obj: Any, key_hint: str = "") -> Any:
    if key_hint and _SENSITIVE_KEY_RE.search(key_hint):
        return "***REDACTED***"
    if isinstance(obj, dict):
        return {str(k): _sanitize_value(v, str(k)) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_sanitize_value(v) for v in obj[:200]]
    if isinstance(obj, (type(None), bool, int, float, str)):
        return obj
    return str(obj)


class _PopupWatcherHandle:
    def __init__(
        self,
        watcher_id: str,
        rules: list[dict[str, Any]],
        poll_interval: float,
        window_enumerator: Callable[[], list[dict[str, Any]]] | None = None,
        action_executor: Callable[[dict[str, Any], dict[str, Any]], bool] | None = None,
    ) -> None:
        self.watcher_id = watcher_id
        self.rules = rules
        self.poll_interval = max(0.05, float(poll_interval))
        self._window_enumerator = window_enumerator
        self._action_executor = action_executor
        self.stop_event = threading.Event()
        self.handled_events: list[dict[str, Any]] = []
        self.scans = 0
        self.thread: threading.Thread | None = None

    def scan_once(self) -> list[dict[str, Any]]:
        self.scans += 1
        windows = self._window_enumerator() if self._window_enumerator is not None else _list_visible_windows()
        fired: list[dict[str, Any]] = []
        for win in windows:
            title = str(win.get("title") or "")
            cls_name = str(win.get("class_name") or "")
            for rule in self.rules:
                t_pat = str(rule.get("title_regex") or "").strip()
                c_pat = str(rule.get("class_regex") or "").strip()
                if t_pat and not re.search(t_pat, title, re.IGNORECASE):
                    continue
                if c_pat and not re.search(c_pat, cls_name, re.IGNORECASE):
                    continue
                if not t_pat and not c_pat:
                    continue
                ok = True
                if self._action_executor is not None:
                    ok = bool(self._action_executor(win, rule))
                else:
                    ok = _execute_popup_dismiss(win, rule)
                rec = {
                    "timestamp": datetime.datetime.now().isoformat(timespec="seconds"),
                    "rule_name": str(rule.get("name") or t_pat or c_pat),
                    "window_title": title,
                    "action": str(rule.get("action") or "close"),
                    "ok": ok,
                }
                self.handled_events.append(rec)
                fired.append(rec)
                break
        return fired

    def start(self) -> None:
        def _loop() -> None:
            while not self.stop_event.is_set():
                try:
                    self.scan_once()
                except Exception:
                    pass
                self.stop_event.wait(self.poll_interval)

        self.thread = threading.Thread(target=_loop, name=f"popup-watcher-{self.watcher_id}", daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.stop_event.set()
        if self.thread is not None and self.thread.is_alive():
            self.thread.join(timeout=2.0)


def _list_visible_windows() -> list[dict[str, Any]]:
    import sys

    if sys.platform != "win32":
        return []
    try:
        import ctypes

        user32 = ctypes.windll.user32
        results: list[dict[str, Any]] = []

        @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        def _cb(hwnd: int, _lparam: int) -> bool:
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            cbuf = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, cbuf, 256)
            results.append({"hwnd": hwnd, "title": buf.value, "class_name": cbuf.value})
            return True

        user32.EnumWindows(_cb, 0)
        return results
    except Exception:
        return []


def _execute_popup_dismiss(win: dict[str, Any], rule: dict[str, Any]) -> bool:
    import sys

    if sys.platform != "win32":
        return False
    action = str(rule.get("action") or "close").strip().lower()
    hwnd = win.get("hwnd")
    try:
        import ctypes

        user32 = ctypes.windll.user32
        if action == "close" and hwnd:
            wm_close = 0x0010
            user32.PostMessageW(int(hwnd), wm_close, 0, 0)
            return True
        if action == "press_esc":
            import pyautogui

            pyautogui.press("esc")
            return True
    except Exception:
        return False
    return False


_WATCHERS: dict[str, _PopupWatcherHandle] = {}


class ReliabilityOps:
    """Production reliability atomics: Checkpoint resume, Failure Black-Box, and Global Popup Watcher."""

    @staticmethod
    @atomicMg.atomic(
        "ReliabilityOps",
        inputList=[
            atomicMg.param("job_id", types="Str"),
            atomicMg.param("total_items", types="Int", required=False),
            atomicMg.param("db_path", types="Str", required=False),
        ],
        outputList=[atomicMg.param("job_state", types="Dict")],
    )
    def checkpoint_init(job_id: str, total_items: int = 0, db_path: str = "") -> dict[str, Any]:
        """Initialize or resume a persistent SQLite checkpoint job for crash-safe batch execution."""
        now = datetime.datetime.now().isoformat(timespec="seconds")
        conn = _open_cp_db(db_path)
        try:
            conn.execute(
                """
                INSERT INTO checkpoint_jobs (job_id, total_items, created_at, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(job_id) DO UPDATE SET total_items=excluded.total_items, updated_at=excluded.updated_at
                """,
                (job_id, int(total_items), now, now),
            )
            conn.commit()
            done_cnt = conn.execute(
                "SELECT COUNT(*) FROM checkpoint_items WHERE job_id=? AND status='done'",
                (job_id,),
            ).fetchone()[0]
            return {"job_id": job_id, "total_items": int(total_items), "done_count": int(done_cnt)}
        finally:
            conn.close()

    @staticmethod
    @atomicMg.atomic(
        "ReliabilityOps",
        inputList=[
            atomicMg.param("job_id", types="Str"),
            atomicMg.param("item_key", types="Str"),
            atomicMg.param("status", types="Str", required=False),
            atomicMg.param("result_meta", types="Dict", required=False),
            atomicMg.param("db_path", types="Str", required=False),
        ],
        outputList=[atomicMg.param("recorded", types="Bool")],
    )
    def checkpoint_mark_done(
        job_id: str,
        item_key: str,
        status: str = "done",
        result_meta: dict[str, Any] | None = None,
        db_path: str = "",
    ) -> bool:
        """Record an item as processed in the persistent checkpoint database."""
        now = datetime.datetime.now().isoformat(timespec="seconds")
        conn = _open_cp_db(db_path)
        try:
            conn.execute(
                """
                INSERT INTO checkpoint_items (job_id, item_key, status, meta_json, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(job_id, item_key) DO UPDATE SET
                  status=excluded.status, meta_json=excluded.meta_json, updated_at=excluded.updated_at
                """,
                (job_id, str(item_key), status, json.dumps(result_meta or {}, ensure_ascii=False), now),
            )
            conn.commit()
            return True
        finally:
            conn.close()

    @staticmethod
    @atomicMg.atomic(
        "ReliabilityOps",
        inputList=[
            atomicMg.param("job_id", types="Str"),
            atomicMg.param("items", types="List"),
            atomicMg.param("key_field", types="Str", required=False),
            atomicMg.param("db_path", types="Str", required=False),
        ],
        outputList=[atomicMg.param("pending_info", types="Dict")],
    )
    def checkpoint_filter_pending(
        job_id: str,
        items: list[Any],
        key_field: str = "",
        db_path: str = "",
    ) -> dict[str, Any]:
        """Filter out items already marked ``done`` so a batch flow resumes right where it stopped."""
        conn = _open_cp_db(db_path)
        try:
            done_keys = {
                row[0]
                for row in conn.execute(
                    "SELECT item_key FROM checkpoint_items WHERE job_id=? AND status='done'",
                    (job_id,),
                ).fetchall()
            }
        finally:
            conn.close()

        pending: list[Any] = []
        skipped = 0
        for idx, it in enumerate(items or []):
            if key_field and isinstance(it, dict):
                k = str(it.get(key_field, idx))
            else:
                k = str(it)
            if k in done_keys:
                skipped += 1
            else:
                pending.append(it)
        return {
            "job_id": job_id,
            "total": len(items or []),
            "skipped_done": skipped,
            "pending_count": len(pending),
            "pending_items": pending,
        }

    @staticmethod
    @atomicMg.atomic(
        "ReliabilityOps",
        inputList=[
            atomicMg.param("job_id", types="Str"),
            atomicMg.param("db_path", types="Str", required=False),
        ],
        outputList=[atomicMg.param("progress", types="Dict")],
    )
    def checkpoint_get_progress(job_id: str, db_path: str = "") -> dict[str, Any]:
        """Return completion statistics for a checkpoint job."""
        conn = _open_cp_db(db_path)
        try:
            row = conn.execute("SELECT total_items, updated_at FROM checkpoint_jobs WHERE job_id=?", (job_id,)).fetchone()
            total = int(row[0]) if row else 0
            done = conn.execute(
                "SELECT COUNT(*) FROM checkpoint_items WHERE job_id=? AND status='done'",
                (job_id,),
            ).fetchone()[0]
            failed = conn.execute(
                "SELECT COUNT(*) FROM checkpoint_items WHERE job_id=? AND status='failed'",
                (job_id,),
            ).fetchone()[0]
            pct = round((done / total) * 100.0, 2) if total > 0 else 0.0
            return {"job_id": job_id, "total_items": total, "done_count": int(done), "failed_count": int(failed), "progress_pct": pct}
        finally:
            conn.close()

    @staticmethod
    @atomicMg.atomic(
        "ReliabilityOps",
        inputList=[
            atomicMg.param("job_id", types="Str"),
            atomicMg.param("db_path", types="Str", required=False),
        ],
        outputList=[atomicMg.param("cleared", types="Bool")],
    )
    def checkpoint_reset(job_id: str, db_path: str = "") -> bool:
        """Clear all saved checkpoint progress for a job ID."""
        conn = _open_cp_db(db_path)
        try:
            conn.execute("DELETE FROM checkpoint_items WHERE job_id=?", (job_id,))
            conn.execute("DELETE FROM checkpoint_jobs WHERE job_id=?", (job_id,))
            conn.commit()
            return True
        finally:
            conn.close()

    @staticmethod
    @atomicMg.atomic(
        "ReliabilityOps",
        inputList=[
            atomicMg.param("flow_id", types="Str"),
            atomicMg.param("error_message", types="Str"),
            atomicMg.param("variables", types="Dict", required=False),
            atomicMg.param("output_dir", types="Str", required=False),
            atomicMg.param("capture_screen", types="Bool", required=False),
            atomicMg.param("extra_logs", types="List", required=False),
        ],
        outputList=[atomicMg.param("blackbox_bundle", types="Dict")],
    )
    def capture_failure_blackbox(
        flow_id: str,
        error_message: str,
        variables: dict[str, Any] | None = None,
        output_dir: str = "",
        capture_screen: bool = False,
        extra_logs: list[str] | None = None,
    ) -> dict[str, Any]:
        """Package a sanitized failure black-box ZIP (error, masked variables, system metrics, screenshot, logs)."""
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        root = Path(output_dir).expanduser().resolve() if output_dir.strip() else (Path.home() / ".astron-rpa" / "blackbox")
        root.mkdir(parents=True, exist_ok=True)
        zip_path = root / f"blackbox_{flow_id}_{stamp}_{uuid.uuid4().hex[:6]}.zip"

        sys_metrics: dict[str, Any] = {"platform": platform.platform(), "python": platform.python_version()}
        try:
            import psutil

            sys_metrics["cpu_percent"] = psutil.cpu_percent(interval=None)
            sys_metrics["memory_percent"] = psutil.virtual_memory().percent
        except Exception:
            pass

        snapshot = {
            "flow_id": flow_id,
            "captured_at": datetime.datetime.now().isoformat(timespec="seconds"),
            "error_message": str(error_message),
            "variables": _sanitize_value(variables or {}),
            "system": sys_metrics,
            "logs": list(extra_logs or []),
        }

        has_screenshot = False
        shot_bytes = b""
        if capture_screen:
            try:
                import io

                from PIL import ImageGrab

                buf = io.BytesIO()
                ImageGrab.grab().save(buf, format="PNG")
                shot_bytes = buf.getvalue()
                has_screenshot = True
            except Exception:
                has_screenshot = False

        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("snapshot.json", json.dumps(snapshot, ensure_ascii=False, indent=2))
            if extra_logs:
                zf.writestr("execution.log", "\n".join(str(x) for x in extra_logs))
            if has_screenshot and shot_bytes:
                zf.writestr("failure_screen.png", shot_bytes)

        return {
            "zip_path": str(zip_path),
            "flow_id": flow_id,
            "has_screenshot": has_screenshot,
            "sanitized_var_count": len(snapshot["variables"]),
        }

    @staticmethod
    @atomicMg.atomic(
        "ReliabilityOps",
        inputList=[
            atomicMg.param("rules", types="List"),
            atomicMg.param("poll_interval", types="Float", required=False),
        ],
        outputList=[atomicMg.param("watcher_info", types="Dict")],
    )
    def start_popup_watcher(
        rules: list[dict[str, Any]],
        poll_interval: float = 1.5,
        _window_enumerator: Callable[[], list[dict[str, Any]]] | None = None,
        _action_executor: Callable[[dict[str, Any], dict[str, Any]], bool] | None = None,
    ) -> dict[str, Any]:
        """Start a background Global Popup Watcher thread that automatically dismisses unexpected dialog windows."""
        wid = f"pw_{uuid.uuid4().hex[:8]}"
        handle = _PopupWatcherHandle(
            watcher_id=wid,
            rules=list(rules or []),
            poll_interval=poll_interval,
            window_enumerator=_window_enumerator,
            action_executor=_action_executor,
        )
        _WATCHERS[wid] = handle
        handle.start()
        return {"watcher_id": wid, "rule_count": len(handle.rules), "running": True}

    @staticmethod
    @atomicMg.atomic(
        "ReliabilityOps",
        inputList=[atomicMg.param("watcher_id", types="Str")],
        outputList=[atomicMg.param("stats", types="Dict")],
    )
    def stop_popup_watcher(watcher_id: str) -> dict[str, Any]:
        """Stop a running Global Popup Watcher and return all intercepted popup events."""
        handle = _WATCHERS.pop(watcher_id, None)
        if handle is None:
            return {"watcher_id": watcher_id, "stopped": False, "handled_count": 0, "events": []}
        handle.stop()
        return {
            "watcher_id": watcher_id,
            "stopped": True,
            "scans": handle.scans,
            "handled_count": len(handle.handled_events),
            "events": list(handle.handled_events),
        }
