"""SSH 隧道指令集（开启 SSH 隧道 / 关闭 SSH 隧道）.

Clean-room implementation supporting sshtunnel.SSHTunnelForwarder,
native OpenSSH (`ssh -N -L`) subprocess fallback, and injectable backend
for deterministic unit testing.
"""

from __future__ import annotations

import shutil
import socket
import subprocess
import time
import uuid
from typing import Any, Dict, Optional

from astronverse.actionlib.atomic import atomicMg

_ACTIVE_TUNNELS: Dict[str, Dict[str, Any]] = {}


def _pick_free_port(host: str = "127.0.0.1") -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return int(sock.getsockname()[1])


def _wait_for_port(host: str, port: int, timeout: float) -> bool:
    deadline = time.monotonic() + max(0.2, float(timeout))
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((host, port), timeout=0.25):
                return True
        except OSError:
            time.sleep(0.05)
    return False


class SshTunnel:
    """SSH 隧道操作（开启 / 关闭）."""

    @staticmethod
    @atomicMg.atomic(
        "SshTunnel",
        inputList=[],
        outputList=[atomicMg.param("tunnel", types="Dict")],
    )
    def open_ssh_tunnel(
        ssh_host: str,
        remote_bind_host: str,
        remote_bind_port: int,
        username: str,
        password: str = "",
        private_key_path: str = "",
        private_key_passphrase: str = "",
        ssh_port: int = 22,
        local_bind_host: str = "127.0.0.1",
        local_bind_port: int = 0,
        timeout: float = 15.0,
        _backend: Optional[Any] = None,
    ) -> Dict[str, Any]:
        if not ssh_host or not str(ssh_host).strip():
            raise ValueError("ssh_host cannot be empty")
        if not remote_bind_host or not str(remote_bind_host).strip():
            raise ValueError("remote_bind_host cannot be empty")
        if not username or not str(username).strip():
            raise ValueError("username cannot be empty")

        ssh_port = int(ssh_port)
        remote_bind_port = int(remote_bind_port)
        local_bind_port = (
            int(local_bind_port)
            if (local_bind_port or _backend is not None)
            else _pick_free_port(local_bind_host)
        )
        tunnel_id = f"ssh_tunnel_{uuid.uuid4().hex[:12]}"

        # 1) Injectable backend (for testing or custom transport)
        if _backend is not None:
            handle = _backend.start(
                ssh_host=ssh_host,
                ssh_port=ssh_port,
                username=username,
                password=password,
                private_key_path=private_key_path,
                local_bind_host=local_bind_host,
                local_bind_port=local_bind_port,
                remote_bind_host=remote_bind_host,
                remote_bind_port=remote_bind_port,
                timeout=timeout,
            )
            actual_port = int(getattr(handle, "local_bind_port", local_bind_port))
            entry = {
                "tunnel_id": tunnel_id,
                "handle": handle,
                "backend": "custom",
                "local_bind_host": local_bind_host,
                "local_bind_port": actual_port,
                "remote_bind_host": remote_bind_host,
                "remote_bind_port": remote_bind_port,
                "ssh_host": ssh_host,
                "ssh_port": ssh_port,
            }
            _ACTIVE_TUNNELS[tunnel_id] = entry
            return {
                "tunnel_id": tunnel_id,
                "local_bind_host": local_bind_host,
                "local_bind_port": actual_port,
                "remote_bind_host": remote_bind_host,
                "remote_bind_port": remote_bind_port,
                "ssh_host": ssh_host,
                "ssh_port": ssh_port,
                "status": "open",
                "backend": "custom",
            }

        # 2) Prefer sshtunnel.SSHTunnelForwarder if installed
        try:
            from sshtunnel import SSHTunnelForwarder  # type: ignore

            kwargs: Dict[str, Any] = {
                "ssh_address_or_host": (ssh_host, ssh_port),
                "ssh_username": username,
                "remote_bind_address": (remote_bind_host, remote_bind_port),
                "local_bind_address": (local_bind_host, local_bind_port),
                "set_keepalive": 30.0,
            }
            if private_key_path:
                kwargs["ssh_pkey"] = private_key_path
                if private_key_passphrase:
                    kwargs["ssh_private_key_password"] = private_key_passphrase
            elif password:
                kwargs["ssh_password"] = password

            server = SSHTunnelForwarder(**kwargs)
            server.start()
            actual_port = int(server.local_bind_port)
            _ACTIVE_TUNNELS[tunnel_id] = {
                "tunnel_id": tunnel_id,
                "handle": server,
                "backend": "sshtunnel",
                "local_bind_host": local_bind_host,
                "local_bind_port": actual_port,
                "remote_bind_host": remote_bind_host,
                "remote_bind_port": remote_bind_port,
                "ssh_host": ssh_host,
                "ssh_port": ssh_port,
            }
            return {
                "tunnel_id": tunnel_id,
                "local_bind_host": local_bind_host,
                "local_bind_port": actual_port,
                "remote_bind_host": remote_bind_host,
                "remote_bind_port": remote_bind_port,
                "ssh_host": ssh_host,
                "ssh_port": ssh_port,
                "status": "open",
                "backend": "sshtunnel",
            }
        except ImportError:
            pass

        # 3) Fallback to system OpenSSH client (`ssh -N -L`)
        ssh_bin = shutil.which("ssh")
        if not ssh_bin:
            raise RuntimeError(
                "Neither 'sshtunnel' Python package nor system 'ssh' binary is available."
            )
        cmd = [
            ssh_bin,
            "-N",
            "-o",
            "ExitOnForwardFailure=yes",
            "-o",
            "StrictHostKeyChecking=no",
            "-p",
            str(ssh_port),
            "-L",
            f"{local_bind_host}:{local_bind_port}:{remote_bind_host}:{remote_bind_port}",
        ]
        if private_key_path:
            cmd.extend(["-i", private_key_path])
        cmd.append(f"{username}@{ssh_host}")

        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        if not _wait_for_port(local_bind_host, local_bind_port, timeout):
            proc.terminate()
            err = (proc.stderr.read() if proc.stderr else b"").decode("utf-8", errors="replace")
            raise RuntimeError(f"Failed to establish SSH tunnel within {timeout}s: {err.strip()}")

        _ACTIVE_TUNNELS[tunnel_id] = {
            "tunnel_id": tunnel_id,
            "handle": proc,
            "backend": "openssh",
            "local_bind_host": local_bind_host,
            "local_bind_port": local_bind_port,
            "remote_bind_host": remote_bind_host,
            "remote_bind_port": remote_bind_port,
            "ssh_host": ssh_host,
            "ssh_port": ssh_port,
        }
        return {
            "tunnel_id": tunnel_id,
            "local_bind_host": local_bind_host,
            "local_bind_port": local_bind_port,
            "remote_bind_host": remote_bind_host,
            "remote_bind_port": remote_bind_port,
            "ssh_host": ssh_host,
            "ssh_port": ssh_port,
            "status": "open",
            "backend": "openssh",
        }

    @staticmethod
    @atomicMg.atomic(
        "SshTunnel",
        inputList=[],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def close_ssh_tunnel(
        tunnel: Any = "",
        close_all: bool = False,
    ) -> Dict[str, Any]:
        closed_ids = []

        def _stop_entry(tid: str, entry: Dict[str, Any]) -> None:
            handle = entry.get("handle")
            backend = entry.get("backend")
            try:
                if backend in ("sshtunnel", "custom") and hasattr(handle, "stop"):
                    handle.stop()
                elif hasattr(handle, "close"):
                    handle.close()
                elif hasattr(handle, "terminate"):
                    handle.terminate()
                    try:
                        handle.wait(timeout=3)
                    except Exception:
                        if hasattr(handle, "kill"):
                            handle.kill()
            finally:
                _ACTIVE_TUNNELS.pop(tid, None)
                closed_ids.append(tid)

        if close_all:
            for tid, entry in list(_ACTIVE_TUNNELS.items()):
                _stop_entry(tid, entry)
            return {"closed": True, "closed_tunnel_ids": closed_ids, "active_count": len(_ACTIVE_TUNNELS)}

        tunnel_id = tunnel.get("tunnel_id", "") if isinstance(tunnel, dict) else str(tunnel or "").strip()
        if not tunnel_id:
            raise ValueError("Provide tunnel_id (or tunnel dict) or set close_all=True")

        entry = _ACTIVE_TUNNELS.get(tunnel_id)
        if entry is None:
            return {"closed": False, "tunnel_id": tunnel_id, "reason": "not_found", "active_count": len(_ACTIVE_TUNNELS)}

        _stop_entry(tunnel_id, entry)
        return {
            "closed": True,
            "tunnel_id": tunnel_id,
            "closed_tunnel_ids": closed_ids,
            "active_count": len(_ACTIVE_TUNNELS),
        }
