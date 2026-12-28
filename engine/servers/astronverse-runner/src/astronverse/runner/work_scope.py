"""WorkScope filesystem isolation, HttpScope SSRF/domain guard, ContextBudget circuit breaker, and DaemonLauncherState."""

from __future__ import annotations

import fnmatch
import ipaddress
import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

SENSITIVE_PATH_SEGMENTS = (".ssh", ".gnupg", ".aws", ".kube", "etc/shadow", "etc/passwd", "windows/system32/config")


class WorkScope:
    """Enforces declarative workspace directory boundaries (anti-traversal, anti-symlink escape)."""

    def __init__(self, allowed_roots: list[str | Path], *, deny_sensitive: bool = True) -> None:
        self.allowed_roots = [Path(r).expanduser().resolve() for r in allowed_roots if str(r).strip()]
        self.deny_sensitive = deny_sensitive

    def check_path(self, target_path: str | Path, *, mode: str = "read") -> dict[str, Any]:
        resolved = Path(target_path).expanduser().resolve()
        norm_lower = resolved.as_posix().lower()

        if self.deny_sensitive:
            for seg in SENSITIVE_PATH_SEGMENTS:
                if f"/{seg}" in norm_lower or norm_lower.endswith(seg):
                    return {
                        "allowed": False,
                        "mode": mode,
                        "resolved_path": str(resolved),
                        "reason": f"Blocked access to sensitive path segment '{seg}'",
                    }

        for root in self.allowed_roots:
            try:
                resolved.relative_to(root)
                return {"allowed": True, "mode": mode, "resolved_path": str(resolved), "matched_root": str(root)}
            except ValueError:
                continue

        return {
            "allowed": False,
            "mode": mode,
            "resolved_path": str(resolved),
            "reason": "Path is outside declared WorkScope roots",
        }


class HttpScope:
    """Enforces URL scheme, allowed domain patterns, and SSRF private/loopback IP blocking."""

    def __init__(
        self,
        *,
        allowed_domains: list[str] | None = None,
        allow_private_ips: bool = False,
        allowed_schemes: tuple[str, ...] = ("http", "https"),
    ) -> None:
        self.allowed_domains = [d.strip().lower() for d in (allowed_domains or []) if d.strip()]
        self.allow_private_ips = allow_private_ips
        self.allowed_schemes = tuple(s.lower() for s in allowed_schemes)

    @staticmethod
    def _is_blocked_ip(host: str) -> bool:
        try:
            ip = ipaddress.ip_address(host.strip("[]"))
            return bool(ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved)
        except ValueError:
            return host.lower() in ("localhost", "localhost.localdomain", "metadata.google.internal")

    def check_url(self, url: str) -> dict[str, Any]:
        parsed = urlparse(str(url or "").strip())
        scheme = (parsed.scheme or "").lower()
        host = (parsed.hostname or "").lower()

        if scheme not in self.allowed_schemes:
            return {"allowed": False, "url": url, "reason": f"Disallowed URL scheme: {scheme!r}"}
        if not host:
            return {"allowed": False, "url": url, "reason": "Missing hostname"}

        if not self.allow_private_ips and self._is_blocked_ip(host):
            return {"allowed": False, "url": url, "host": host, "reason": f"Blocked private/loopback SSRF host: {host}"}

        if self.allowed_domains:
            matched = any(host == pat or fnmatch.fnmatch(host, pat) or host.endswith(f".{pat.lstrip('*.')}") for pat in self.allowed_domains)
            if not matched:
                return {"allowed": False, "url": url, "host": host, "reason": f"Host '{host}' not in HttpScope allowlist"}

        return {"allowed": True, "url": url, "host": host, "scheme": scheme}


class ContextBudgetTracker:
    """Deterministic Token, tool-call, and wall-clock budget tracker with circuit-breaker states."""

    def __init__(
        self,
        *,
        max_tokens: int = 128_000,
        max_tool_calls: int = 80,
        max_wall_seconds: float = 600.0,
        warn_ratio: float = 0.8,
    ) -> None:
        self.max_tokens = max(1, int(max_tokens))
        self.max_tool_calls = max(1, int(max_tool_calls))
        self.max_wall_seconds = max(1.0, float(max_wall_seconds))
        self.warn_ratio = float(warn_ratio)
        self.tokens_used = 0
        self.tool_calls_used = 0
        self.started_at = time.monotonic()

    def record_usage(self, *, tokens: int = 0, tool_calls: int = 0) -> dict[str, Any]:
        self.tokens_used += max(0, int(tokens))
        self.tool_calls_used += max(0, int(tool_calls))
        return self.snapshot()

    def snapshot(self) -> dict[str, Any]:
        elapsed = round(time.monotonic() - self.started_at, 3)
        tok_ratio = self.tokens_used / self.max_tokens
        call_ratio = self.tool_calls_used / self.max_tool_calls
        time_ratio = elapsed / self.max_wall_seconds

        exceeded_reasons: list[str] = []
        if self.tokens_used > self.max_tokens:
            exceeded_reasons.append("max_tokens")
        if self.tool_calls_used > self.max_tool_calls:
            exceeded_reasons.append("max_tool_calls")
        if elapsed > self.max_wall_seconds:
            exceeded_reasons.append("max_wall_seconds")

        if exceeded_reasons:
            state = "exceeded"
        elif max(tok_ratio, call_ratio, time_ratio) >= self.warn_ratio:
            state = "warning"
        else:
            state = "ok"

        return {
            "state": state,
            "circuit_open": bool(exceeded_reasons),
            "exceeded_reasons": exceeded_reasons,
            "tokens_used": self.tokens_used,
            "max_tokens": self.max_tokens,
            "tool_calls_used": self.tool_calls_used,
            "max_tool_calls": self.max_tool_calls,
            "elapsed_seconds": elapsed,
            "max_wall_seconds": self.max_wall_seconds,
        }


class DaemonLauncherState:
    """Headless daemon launcher state & loopback /health discovery (init / status / stop)."""

    def __init__(self, workspace_dir: str | Path) -> None:
        self.workspace_dir = Path(workspace_dir)
        self.state_path = self.workspace_dir / "astron-launcher-state.json"

    @staticmethod
    def _is_pid_alive(pid: int) -> bool:
        if pid <= 0:
            return False
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False

    @staticmethod
    def _probe_port(port: int, timeout: float = 0.15) -> bool:
        try:
            with socket.create_connection(("127.0.0.1", int(port)), timeout=timeout):
                return True
        except OSError:
            return False

    def init_state(self, *, route_port: int = 18080, supervisor_pid: int | None = None) -> dict[str, Any]:
        self.workspace_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "route_port": int(route_port),
            "supervisor_pid": int(supervisor_pid if supervisor_pid is not None else os.getpid()),
            "started_at": int(time.time()),
            "workspace_dir": str(self.workspace_dir),
            "status": "initialized",
        }
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.state_path)
        return payload

    def start_daemon(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 18080,
        python_executable: str = "",
        extra_args: list[str] | None = None,
    ) -> dict[str, Any]:
        """Spawn a real detached background AstronRPA Local Runner daemon process and record its PID."""
        self.workspace_dir.mkdir(parents=True, exist_ok=True)
        py = python_executable or sys.executable
        log_path = self.workspace_dir / "astron-daemon.log"
        cmd = [
            py,
            "-m",
            "astronverse.runner.cli",
            "serve",
            "--workspace",
            str(self.workspace_dir),
            "--host",
            str(host),
            "--port",
            str(int(port)),
            *(extra_args or []),
        ]
        log_f = log_path.open("ab")
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=log_f,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                start_new_session=(sys.platform != "win32"),
                creationflags=(getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "DETACHED_PROCESS", 0))
                if sys.platform == "win32"
                else 0,
            )
        finally:
            log_f.close()
        state = self.init_state(route_port=int(port), supervisor_pid=proc.pid)
        state["status"] = "spawned"
        state["log_path"] = str(log_path)
        state["command"] = cmd
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.state_path)
        return state

    def status(self) -> dict[str, Any]:
        if not self.state_path.is_file():
            return {"initialized": False, "running": False, "port_healthy": False, "state_path": str(self.state_path)}
        data = json.loads(self.state_path.read_text(encoding="utf-8"))
        pid = int(data.get("supervisor_pid") or 0)
        port = int(data.get("route_port") or 0)
        alive = self._is_pid_alive(pid)
        port_ok = self._probe_port(port) if port > 0 else False
        return {
            "initialized": True,
            "running": alive,
            "port_healthy": port_ok,
            "route_port": port,
            "supervisor_pid": pid,
            "started_at": data.get("started_at"),
            "state_path": str(self.state_path),
        }

    def stop(self, *, terminate_process: bool = False) -> dict[str, Any]:
        if not self.state_path.is_file():
            return {"stopped": False, "reason": "not_initialized"}
        data = json.loads(self.state_path.read_text(encoding="utf-8"))
        pid = int(data.get("supervisor_pid") or 0)
        signaled = False
        if terminate_process and pid > 0 and pid != os.getpid() and self._is_pid_alive(pid):
            try:
                os.kill(pid, signal.SIGTERM)
                signaled = True
            except OSError:
                pass
        self.state_path.unlink(missing_ok=True)
        return {"stopped": True, "signaled_pid": pid if signaled else None}
