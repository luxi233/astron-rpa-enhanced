"""Open-source Virtual Desktop Execution Daemon compatible with WindowVirtualDeskSubprocessAdapter.

Implements the exact loopback HTTP protocol consumed by
``astronverse.scheduler.core.executor.virtual_desk.WindowVirtualDeskSubprocessAdapter``:
- ``GET  /is_alive`` -> ``{"code": "0000", "data": {"current_process": {"has_running_process": bool, "pid": int}}}``
- ``POST /run``      -> Launches the requested executor script inside the virtual session
- ``POST /kill``     -> Terminates the active child process cleanly
"""

from __future__ import annotations

import argparse
import ctypes
import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any


def _current_windows_session_id() -> int | None:
    if sys.platform != "win32":
        return None
    try:
        sid = ctypes.c_ulong(0)
        if ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(sid)):
            return int(sid.value)
    except Exception:
        return None
    return None


import uvicorn
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field


class VirtualRunRequest(BaseModel):
    exec_python: str = ""
    args: list[str] = Field(default_factory=list)
    cwd: str | None = None
    env: dict[str, str] = Field(default_factory=dict)


class VirtualEngineController:
    """Manages a single isolated RPA worker process inside a virtual/child desktop session."""

    def __init__(self, allowed_python: str | None = None) -> None:
        self.allowed_python = str(Path(allowed_python).resolve()) if allowed_python else sys.executable
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[Any] | None = None

    def _is_running_unlocked(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def is_alive(self) -> dict[str, Any]:
        with self._lock:
            running = self._is_running_unlocked()
            pid = self._proc.pid if running and self._proc is not None else None
            return {
                "code": "0000",
                "data": {
                    "session_id": _current_windows_session_id(),
                    "current_process": {
                        "has_running_process": running,
                        "pid": pid,
                    },
                },
            }

    def run(self, req: VirtualRunRequest) -> dict[str, Any]:
        with self._lock:
            if self._is_running_unlocked():
                raise RuntimeError("A virtual desktop process is already running.")

            python_bin = req.exec_python or self.allowed_python
            resolved_bin = str(Path(python_bin).resolve())
            if self.allowed_python and os.path.normcase(resolved_bin) != os.path.normcase(self.allowed_python):
                raise PermissionError("Requested exec_python does not match configured python_path.")

            cmd = [resolved_bin, *req.args]
            proc_env = os.environ.copy()
            proc_env.update(req.env)
            self._proc = subprocess.Popen(
                cmd,
                cwd=req.cwd or None,
                env=proc_env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return {"code": "0000", "data": {"pid": self._proc.pid, "started": True}}

    def kill(self) -> dict[str, Any]:
        with self._lock:
            if not self._is_running_unlocked() or self._proc is None:
                return {"code": "0000", "data": {"killed": False}}
            proc = self._proc
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                proc.kill()
            finally:
                self._proc = None
            return {"code": "0000", "data": {"killed": True}}


def create_virtual_engine_app(allowed_python: str | None = None) -> FastAPI:
    controller = VirtualEngineController(allowed_python=allowed_python)
    app = FastAPI(title="AstronRPA Open Virtual Desktop Engine", version="1.0.0")

    @app.get("/is_alive")
    def is_alive() -> dict[str, Any]:
        return controller.is_alive()

    @app.post("/run")
    def run_task(req: VirtualRunRequest) -> dict[str, Any]:
        try:
            return controller.run(req)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc))
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc))

    @app.post("/kill")
    def kill_task() -> dict[str, Any]:
        return controller.kill()

    return app


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="AstronRPA Virtual Desktop Engine Daemon")
    parser.add_argument("--python-path", default=sys.executable)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=13199)
    args = parser.parse_args(argv)

    app = create_virtual_engine_app(allowed_python=args.python_path)
    uvicorn.run(app, host=args.host, port=args.port, workers=1)


if __name__ == "__main__":
    main()
