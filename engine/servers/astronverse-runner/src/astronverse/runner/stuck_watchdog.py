"""Execution Stuck/Hung Watchdog and all-thread Python Stack Recorder for 7x24 unattended RPA."""

from __future__ import annotations

import json
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Any


def capture_all_thread_stacks(max_frames: int = 40) -> list[dict[str, Any]]:
    """Capture a non-blocking snapshot of all active Python thread call stacks."""
    name_map = {t.ident: t.name for t in threading.enumerate()}
    snapshots: list[dict[str, Any]] = []
    for tid, frame in sys._current_frames().items():
        lines = traceback.format_stack(frame, limit=max(5, int(max_frames)))
        snapshots.append({
            "thread_id": int(tid),
            "thread_name": name_map.get(tid, f"Thread-{tid}"),
            "frames": [ln.rstrip() for ln in lines],
        })
    return snapshots


class ExecutionStuckWatchdog:
    """Monitor per-execution step heartbeats, detect hung steps, and record stack dumps."""

    def __init__(self, dump_dir: Path | str, default_threshold_sec: float = 120.0):
        self.dump_dir = Path(dump_dir).expanduser().resolve()
        self.dump_dir.mkdir(parents=True, exist_ok=True)
        self.default_threshold_sec = max(1.0, float(default_threshold_sec))
        self._lock = threading.Lock()
        self._heartbeats: dict[str, dict[str, Any]] = {}
        self._incidents: list[dict[str, Any]] = []

    def heartbeat(
        self,
        execution_id: str,
        step_name: str = "",
        threshold_sec: float | None = None,
        now: float | None = None,
    ) -> dict[str, Any]:
        eid = str(execution_id or "").strip()
        if not eid:
            raise ValueError("execution_id is required")
        ts = float(now) if now is not None else time.time()
        entry = {
            "execution_id": eid,
            "step_name": str(step_name or ""),
            "last_beat": ts,
            "threshold_sec": float(threshold_sec) if threshold_sec is not None else self.default_threshold_sec,
        }
        with self._lock:
            self._heartbeats[eid] = entry
        return {"ok": True, **entry}

    def finish(self, execution_id: str) -> bool:
        with self._lock:
            return self._heartbeats.pop(str(execution_id or "").strip(), None) is not None

    def scan_stuck(self, now: float | None = None, save_dump: bool = True) -> dict[str, Any]:
        cur = float(now) if now is not None else time.time()
        stuck_list: list[dict[str, Any]] = []
        with self._lock:
            items = list(self._heartbeats.values())
        for item in items:
            idle_sec = round(cur - float(item["last_beat"]), 2)
            if idle_sec >= float(item["threshold_sec"]):
                dump_path = ""
                stacks = capture_all_thread_stacks()
                if save_dump:
                    fname = f"stuck_{item['execution_id']}_{int(cur)}.json"
                    out = self.dump_dir / fname
                    payload = {
                        "execution_id": item["execution_id"],
                        "step_name": item["step_name"],
                        "idle_sec": idle_sec,
                        "threshold_sec": item["threshold_sec"],
                        "captured_at": cur,
                        "threads": stacks,
                    }
                    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
                    dump_path = str(out)
                incident = {
                    "execution_id": item["execution_id"],
                    "step_name": item["step_name"],
                    "idle_sec": idle_sec,
                    "threshold_sec": item["threshold_sec"],
                    "thread_count": len(stacks),
                    "dump_path": dump_path,
                    "detected_at": cur,
                }
                stuck_list.append(incident)
                with self._lock:
                    self._incidents.append(incident)
                    if len(self._incidents) > 100:
                        self._incidents = self._incidents[-100:]
        return {
            "ok": True,
            "tracked_count": len(items),
            "stuck_count": len(stuck_list),
            "stuck": stuck_list,
        }

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "ok": True,
                "default_threshold_sec": self.default_threshold_sec,
                "tracked": list(self._heartbeats.values()),
                "recent_incidents": list(self._incidents[-20:]),
            }
