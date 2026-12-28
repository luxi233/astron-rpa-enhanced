"""Compliant runtime screen keep-alive (anti-sleep/anti-screen-off) and read-only lock-state detection."""

from __future__ import annotations

import platform
import shutil
import subprocess
import threading
from typing import Any

from astronverse.actionlib import AtomicLevel
from astronverse.actionlib.atomic import atomicMg

_KEEPALIVE_LOCK = threading.Lock()
_KEEPALIVE_STATE: dict[str, Any] = {"active": False, "proc": None, "method": "none"}

# Windows SetThreadExecutionState flags
_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 0x00000001
_ES_DISPLAY_REQUIRED = 0x00000002


class ScreenKeepAliveExt:
    """Prevent OS sleep/screen-off during active RPA execution and detect whether the workstation is locked."""

    @staticmethod
    @atomicMg.atomic(
        "ScreenKeepAliveExt",
        inputList=[
            atomicMg.param("keep_display", types="Bool", required=False, level=AtomicLevel.NORMAL),
        ],
        outputList=[atomicMg.param("keepalive_state", types="Dict")],
    )
    def enable_screen_keep_alive(keep_display: bool = True) -> dict[str, Any]:
        """Enable compliant OS power keep-alive so long RPA runs are not interrupted by display sleep."""
        sys_name = platform.system().lower()
        with _KEEPALIVE_LOCK:
            if sys_name == "windows":
                import ctypes

                flags = _ES_CONTINUOUS | _ES_SYSTEM_REQUIRED | (_ES_DISPLAY_REQUIRED if keep_display else 0)
                prev = ctypes.windll.kernel32.SetThreadExecutionState(flags)
                _KEEPALIVE_STATE.update({"active": bool(prev), "proc": None, "method": "win32_SetThreadExecutionState"})
            elif sys_name == "darwin" and shutil.which("caffeinate"):
                old_proc = _KEEPALIVE_STATE.get("proc")
                if old_proc is None or old_proc.poll() is not None:
                    args = ["caffeinate", "-di" if keep_display else "-i", "-t", "3600"]
                    proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    _KEEPALIVE_STATE.update({"active": True, "proc": proc, "method": "macos_caffeinate"})
                else:
                    _KEEPALIVE_STATE["active"] = True
            else:
                _KEEPALIVE_STATE.update({"active": True, "proc": None, "method": "noop_unsupported_os"})

            return {
                "active": bool(_KEEPALIVE_STATE["active"]),
                "platform": sys_name,
                "keep_display": bool(keep_display),
                "method": _KEEPALIVE_STATE["method"],
            }

    @staticmethod
    @atomicMg.atomic(
        "ScreenKeepAliveExt",
        inputList=[],
        outputList=[atomicMg.param("keepalive_state", types="Dict")],
    )
    def disable_screen_keep_alive() -> dict[str, Any]:
        """Restore normal OS sleep and display power management policy."""
        sys_name = platform.system().lower()
        with _KEEPALIVE_LOCK:
            if sys_name == "windows":
                import ctypes

                ctypes.windll.kernel32.SetThreadExecutionState(_ES_CONTINUOUS)
            proc = _KEEPALIVE_STATE.get("proc")
            if proc is not None and proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=2)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
            _KEEPALIVE_STATE.update({"active": False, "proc": None, "method": "none"})
            return {"active": False, "platform": sys_name, "restored": True}

    @staticmethod
    @atomicMg.atomic(
        "ScreenKeepAliveExt",
        inputList=[],
        outputList=[atomicMg.param("lock_state", types="Dict")],
    )
    def detect_screen_lock_state() -> dict[str, Any]:
        """Read-only check whether the current desktop session is locked or display is asleep."""
        sys_name = platform.system().lower()
        if sys_name == "windows":
            try:
                import ctypes

                user32 = ctypes.windll.user32
                hdesk = user32.OpenInputDesktop(0, False, 0x0001)
                if not hdesk:
                    return {"locked": True, "platform": "windows", "detail": "OpenInputDesktop returned NULL (locked or UAC desktop)"}
                user32.CloseDesktop(hdesk)
                return {"locked": False, "platform": "windows", "detail": "Interactive input desktop accessible"}
            except Exception as exc:
                return {"locked": False, "platform": "windows", "detail": f"probe_error: {exc}"}

        if sys_name == "darwin":
            try:
                proc = subprocess.run(
                    ["ioreg", "-n", "Root", "-d1", "-a"],
                    capture_output=True,
                    text=True,
                    timeout=3,
                )
                locked = "CGSSessionScreenIsLocked" in proc.stdout and "<true/>" in proc.stdout.split("CGSSessionScreenIsLocked")[-1][:40]
                return {"locked": locked, "platform": "darwin", "detail": "ioreg CGSSessionScreenIsLocked probe"}
            except Exception as exc:
                return {"locked": False, "platform": "darwin", "detail": f"probe_error: {exc}"}

        return {"locked": False, "platform": sys_name, "detail": "lock-state probe not supported on this OS"}
