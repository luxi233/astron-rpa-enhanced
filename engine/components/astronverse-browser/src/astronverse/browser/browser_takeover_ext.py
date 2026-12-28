"""Built-in browser Human-in-the-Loop (HITL) takeover handoff and download completion watcher."""

from __future__ import annotations

import fnmatch
import hashlib
import threading
import time
from pathlib import Path
from typing import Any

from astronverse.actionlib import AtomicLevel
from astronverse.actionlib.atomic import atomicMg

INCOMPLETE_DOWNLOAD_SUFFIXES = frozenset({".crdownload", ".part", ".tmp", ".download", ".opdownload"})

_TAKEOVER_LOCK = threading.Lock()
_TAKEOVER_SESSIONS: dict[str, dict[str, Any]] = {}
_TAKEOVER_EVENTS: dict[str, threading.Event] = {}


def list_takeover_sessions() -> list[dict[str, Any]]:
    with _TAKEOVER_LOCK:
        return [dict(v) for v in _TAKEOVER_SESSIONS.values()]


class BrowserTakeoverExt:
    """Coordinate human-in-the-loop browser control handoff and watch browser download completion."""

    @staticmethod
    @atomicMg.atomic(
        "BrowserTakeoverExt",
        inputList=[
            atomicMg.param("session_id", types="Str"),
            atomicMg.param("reason", types="Str"),
            atomicMg.param("wait_for_resume", types="Bool", required=False, level=AtomicLevel.NORMAL),
            atomicMg.param("timeout_seconds", types="Float", required=False, level=AtomicLevel.ADVANCED),
        ],
        outputList=[atomicMg.param("takeover_state", types="Dict")],
    )
    def request_human_takeover(
        session_id: str,
        reason: str,
        wait_for_resume: bool = False,
        timeout_seconds: float = 300.0,
    ) -> dict[str, Any]:
        """Pause RPA agent control of a browser session and hand control to a human operator."""
        sid = str(session_id or "").strip()
        if not sid:
            raise ValueError("session_id is required")
        now = time.time()
        ev = threading.Event()
        with _TAKEOVER_LOCK:
            _TAKEOVER_EVENTS[sid] = ev
            state = {
                "session_id": sid,
                "status": "human_control",
                "reason": str(reason or "等待人工操作"),
                "requested_at": now,
                "resumed_at": None,
                "resume_note": "",
            }
            _TAKEOVER_SESSIONS[sid] = state

        if wait_for_resume:
            resumed = ev.wait(timeout=max(0.1, float(timeout_seconds)))
            with _TAKEOVER_LOCK:
                cur = dict(_TAKEOVER_SESSIONS.get(sid, state))
            if not resumed:
                cur["status"] = "timeout"
                return cur
            return cur

        return dict(state)

    @staticmethod
    @atomicMg.atomic(
        "BrowserTakeoverExt",
        inputList=[
            atomicMg.param("session_id", types="Str"),
            atomicMg.param("note", types="Str", required=False),
        ],
        outputList=[atomicMg.param("takeover_state", types="Dict")],
    )
    def resume_agent_control(session_id: str, note: str = "") -> dict[str, Any]:
        """Hand browser control back from human operator to RPA agent and wake any waiting flow."""
        sid = str(session_id or "").strip()
        if not sid:
            raise ValueError("session_id is required")
        with _TAKEOVER_LOCK:
            state = _TAKEOVER_SESSIONS.get(sid)
            if state is None:
                state = {"session_id": sid, "reason": "", "requested_at": None}
                _TAKEOVER_SESSIONS[sid] = state
            state["status"] = "agent_control"
            state["resumed_at"] = time.time()
            state["resume_note"] = str(note or "")
            ev = _TAKEOVER_EVENTS.get(sid)
            if ev is not None:
                ev.set()
            return dict(state)

    @staticmethod
    @atomicMg.atomic(
        "BrowserTakeoverExt",
        inputList=[
            atomicMg.param("download_dir", types="Str"),
            atomicMg.param("filename_pattern", types="Str", required=False),
            atomicMg.param("timeout_seconds", types="Float", required=False, level=AtomicLevel.NORMAL),
            atomicMg.param("stable_ms", types="Int", required=False, level=AtomicLevel.ADVANCED),
            atomicMg.param("since_timestamp", types="Float", required=False, level=AtomicLevel.ADVANCED),
        ],
        outputList=[atomicMg.param("download_info", types="Dict")],
    )
    def wait_for_download_complete(
        download_dir: str,
        filename_pattern: str = "*",
        timeout_seconds: float = 60.0,
        stable_ms: int = 400,
        since_timestamp: float = 0.0,
    ) -> dict[str, Any]:
        """Wait until a matching downloaded file finishes writing (ignoring .crdownload/.tmp/.part) and stabilizes."""
        root = Path(download_dir)
        if not root.is_dir():
            raise FileNotFoundError(f"Download directory not found: {download_dir}")

        pattern = (filename_pattern or "*").strip()
        deadline = time.monotonic() + max(0.2, float(timeout_seconds))
        stable_sec = max(0.05, min(int(stable_ms), 10000) / 1000.0)
        observed_sizes: dict[Path, tuple[int, float]] = {}

        while True:
            candidates = sorted(
                (
                    p
                    for p in root.iterdir()
                    if p.is_file()
                    and p.suffix.lower() not in INCOMPLETE_DOWNLOAD_SUFFIXES
                    and not p.name.startswith(".")
                    and fnmatch.fnmatch(p.name, pattern)
                ),
                key=lambda x: x.stat().st_mtime,
                reverse=True,
            )
            now = time.monotonic()
            for cand in candidates:
                st = cand.stat()
                if since_timestamp and st.st_mtime < float(since_timestamp):
                    continue
                if st.st_size <= 0:
                    continue
                prev = observed_sizes.get(cand)
                if prev is None or prev[0] != st.st_size:
                    observed_sizes[cand] = (st.st_size, now)
                elif now - prev[1] >= stable_sec:
                    sha = hashlib.sha256(cand.read_bytes()).hexdigest()
                    return {
                        "completed": True,
                        "file_path": str(cand.resolve()),
                        "file_name": cand.name,
                        "bytes": st.st_size,
                        "sha256": sha,
                    }

            if time.monotonic() >= deadline:
                raise TimeoutError(f"Timed out waiting for download matching '{pattern}' in {download_dir}")
            time.sleep(min(0.1, stable_sec / 2))
