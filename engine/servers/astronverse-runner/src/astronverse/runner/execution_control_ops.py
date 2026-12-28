"""Cooperative Execution Pause/Resume Controller and Window Lifecycle Event Trigger Registry."""

from __future__ import annotations

import threading
import time
import uuid
from typing import Any


class ExecutionPauseController:
    """Thread-safe cooperative pause/resume controller so human operators can temporarily take over a running flow."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._events: dict[str, threading.Event] = {}
        self._meta: dict[str, dict[str, Any]] = {}

    def pause(self, execution_id: str, reason: str = "manual_pause") -> dict[str, Any]:
        eid = str(execution_id or "").strip()
        if not eid:
            raise ValueError("execution_id is required")
        with self._lock:
            ev = self._events.setdefault(eid, threading.Event())
            ev.clear()
            self._meta[eid] = {"execution_id": eid, "paused": True, "reason": str(reason), "updated_at": time.time()}
            return {"ok": True, **self._meta[eid]}

    def resume(self, execution_id: str) -> dict[str, Any]:
        eid = str(execution_id or "").strip()
        if not eid:
            raise ValueError("execution_id is required")
        with self._lock:
            ev = self._events.setdefault(eid, threading.Event())
            ev.set()
            self._meta[eid] = {"execution_id": eid, "paused": False, "reason": "resumed", "updated_at": time.time()}
            return {"ok": True, **self._meta[eid]}

    def is_paused(self, execution_id: str) -> bool:
        with self._lock:
            ev = self._events.get(str(execution_id or "").strip())
            return (ev is not None) and (not ev.is_set())

    def wait_if_paused(self, execution_id: str, timeout: float | None = None) -> bool:
        with self._lock:
            ev = self._events.get(str(execution_id or "").strip())
        if ev is None:
            return True
        return ev.wait(timeout=timeout)

    def list_states(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._meta.values())


class WindowEventTriggerRegistry:
    """Register and evaluate window lifecycle event triggers (window_created / title_changed / foreground_changed)."""

    VALID_EVENTS = {"window_created", "window_closed", "title_changed", "foreground_changed"}

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._triggers: dict[str, dict[str, Any]] = {}
        self._monitor: Any = None
        self._dispatched_history: list[dict[str, Any]] = []

    def start_native_monitor(
        self,
        dispatch_fn: Any = None,
        poll_interval_seconds: float = 0.8,
        window_probe: Any = None,
    ) -> dict[str, Any]:
        """Start a live OS window lifecycle monitor that automatically dispatches matching triggers."""
        from astronverse.runner.os_hooks import NativeWindowEventMonitor

        if self._monitor is not None and self._monitor.running:
            return self._monitor.status()

        def _handle(ev_type: str, title: str, proc: str) -> None:
            res = self.evaluate_event(ev_type, window_title=title, process_name=proc)
            for trig in res.get("matched", []):
                entry = {
                    "trigger_id": trig["trigger_id"],
                    "flow_id": trig["flow_id"],
                    "event_type": ev_type,
                    "window_title": title,
                    "process_name": proc,
                    "fired_at": time.time(),
                }
                with self._lock:
                    self._dispatched_history.append(entry)
                    if len(self._dispatched_history) > 100:
                        self._dispatched_history = self._dispatched_history[-100:]
                if callable(dispatch_fn):
                    try:
                        dispatch_fn(trig["flow_id"], entry, f"window:{ev_type}")
                    except Exception:
                        pass

        self._monitor = NativeWindowEventMonitor(
            on_window_event=_handle,
            poll_interval_seconds=poll_interval_seconds,
            window_probe=window_probe,
        )
        return self._monitor.start()

    def stop_native_monitor(self) -> dict[str, Any]:
        if self._monitor is None:
            return {"running": False}
        return self._monitor.stop()

    def monitor_status(self) -> dict[str, Any]:
        base = self._monitor.status() if self._monitor is not None else {"running": False, "events_emitted": 0}
        with self._lock:
            base["recent_dispatches"] = list(self._dispatched_history[-20:])
        return base

    def register(
        self,
        flow_id: str,
        event_type: str = "window_created",
        title_contains: str = "",
        process_name: str = "",
        name: str = "",
    ) -> dict[str, Any]:
        fid = str(flow_id or "").strip()
        et = str(event_type or "window_created").strip().lower()
        if not fid:
            raise ValueError("flow_id is required")
        if et not in self.VALID_EVENTS:
            raise ValueError(f"Unsupported event_type: {event_type}")
        tid = f"win_{uuid.uuid4().hex[:10]}"
        rec = {
            "trigger_id": tid,
            "flow_id": fid,
            "name": str(name or f"{fid}_{et}"),
            "event_type": et,
            "title_contains": str(title_contains or "").strip(),
            "process_name": str(process_name or "").strip().lower(),
            "created_at": time.time(),
        }
        with self._lock:
            self._triggers[tid] = rec
        return {"ok": True, "trigger": rec}

    def list_triggers(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._triggers.values())

    def delete_trigger(self, trigger_id: str) -> bool:
        with self._lock:
            return self._triggers.pop(str(trigger_id or "").strip(), None) is not None

    def evaluate_event(self, event_type: str, window_title: str = "", process_name: str = "") -> dict[str, Any]:
        et = str(event_type or "").strip().lower()
        title_low = str(window_title or "").lower()
        proc_low = str(process_name or "").lower()
        matched: list[dict[str, Any]] = []
        with self._lock:
            items = list(self._triggers.values())
        for trig in items:
            if trig["event_type"] != et:
                continue
            if trig["title_contains"] and trig["title_contains"].lower() not in title_low:
                continue
            if trig["process_name"] and trig["process_name"] not in proc_low:
                continue
            matched.append(trig)
        return {"ok": True, "event_type": et, "matched_count": len(matched), "matched": matched}
