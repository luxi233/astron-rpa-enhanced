"""Windows 凭据管理指令集（获取 / 添加 / 删除 Windows 凭据）.

Clean-room implementation supporting:
- Windows native Credential Manager via win32cred / advapi32 ctypes / cmdkey
- Cross-platform fallback via keyring or injectable store for testing
"""

from __future__ import annotations

import platform
import subprocess
from typing import Any, Dict, Optional

from astronverse.actionlib.atomic import atomicMg

_PERSIST_MAP = {
    "session": 1,        # CRED_PERSIST_SESSION
    "local_machine": 2,  # CRED_PERSIST_LOCAL_MACHINE
    "enterprise": 3,     # CRED_PERSIST_ENTERPRISE
}


class CredentialExt:
    """Windows 凭据管理指令集（3 条）."""

    @staticmethod
    @atomicMg.atomic(
        "CredentialExt",
        inputList=[],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def add_windows_credential(
        target_name: str,
        username: str,
        password: str,
        comment: str = "",
        persist: str = "local_machine",
        _store: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        if not target_name or not str(target_name).strip():
            raise ValueError("target_name cannot be empty")
        if not username or not str(username).strip():
            raise ValueError("username cannot be empty")

        persist_key = str(persist or "local_machine").strip().lower()
        persist_code = _PERSIST_MAP.get(persist_key, 2)

        if _store is not None:
            _store[target_name] = {
                "target_name": target_name,
                "username": username,
                "password": password,
                "comment": comment,
                "persist": persist_key,
            }
            return {
                "added": True,
                "target_name": target_name,
                "username": username,
                "persist": persist_key,
                "backend": "memory_store",
            }

        if platform.system() == "Windows":
            try:
                import win32cred  # type: ignore

                cred = {
                    "Type": win32cred.CRED_TYPE_GENERIC,
                    "TargetName": target_name,
                    "UserName": username,
                    "CredentialBlob": password,
                    "Comment": comment,
                    "Persist": persist_code,
                }
                win32cred.CredWrite(cred, 0)
                return {
                    "added": True,
                    "target_name": target_name,
                    "username": username,
                    "persist": persist_key,
                    "backend": "win32cred",
                }
            except ImportError:
                proc = subprocess.run(
                    [
                        "cmdkey",
                        f"/generic:{target_name}",
                        f"/user:{username}",
                        f"/pass:{password}",
                    ],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if proc.returncode != 0:
                    raise RuntimeError(f"cmdkey add failed: {proc.stderr or proc.stdout}")
                return {
                    "added": True,
                    "target_name": target_name,
                    "username": username,
                    "persist": persist_key,
                    "backend": "cmdkey",
                }

        # Non-Windows fallback: keyring
        try:
            import keyring  # type: ignore

            keyring.set_password(target_name, username, password)
            return {
                "added": True,
                "target_name": target_name,
                "username": username,
                "persist": persist_key,
                "backend": "keyring",
            }
        except Exception as exc:
            raise RuntimeError(
                f"Unable to store credential '{target_name}' on {platform.system()}: {exc}"
            ) from exc

    @staticmethod
    @atomicMg.atomic(
        "CredentialExt",
        inputList=[],
        outputList=[atomicMg.param("credential", types="Dict")],
    )
    def get_windows_credential(
        target_name: str,
        username: str = "",
        _store: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        if not target_name or not str(target_name).strip():
            raise ValueError("target_name cannot be empty")

        if _store is not None:
            rec = _store.get(target_name)
            if not rec:
                return {
                    "found": False,
                    "target_name": target_name,
                    "username": "",
                    "password": "",
                    "comment": "",
                    "backend": "memory_store",
                }
            return {
                "found": True,
                "target_name": target_name,
                "username": rec.get("username", ""),
                "password": rec.get("password", ""),
                "comment": rec.get("comment", ""),
                "backend": "memory_store",
            }

        if platform.system() == "Windows":
            try:
                import win32cred  # type: ignore

                cred = win32cred.CredRead(target_name, win32cred.CRED_TYPE_GENERIC, 0)
                blob = cred.get("CredentialBlob", b"")
                pwd = blob.decode("utf-16-le") if isinstance(blob, (bytes, bytearray)) else str(blob)
                return {
                    "found": True,
                    "target_name": target_name,
                    "username": cred.get("UserName", ""),
                    "password": pwd,
                    "comment": cred.get("Comment", "") or "",
                    "backend": "win32cred",
                }
            except ImportError as exc:
                raise RuntimeError(
                    "pywin32 (win32cred) is required to read Windows Credential blobs."
                ) from exc
            except Exception:
                return {
                    "found": False,
                    "target_name": target_name,
                    "username": "",
                    "password": "",
                    "comment": "",
                    "backend": "win32cred",
                }

        # Non-Windows fallback: keyring
        try:
            import keyring  # type: ignore

            pwd = keyring.get_password(target_name, username)
            return {
                "found": pwd is not None,
                "target_name": target_name,
                "username": username,
                "password": pwd or "",
                "comment": "",
                "backend": "keyring",
            }
        except Exception as exc:
            raise RuntimeError(
                f"Unable to read credential '{target_name}' on {platform.system()}: {exc}"
            ) from exc

    @staticmethod
    @atomicMg.atomic(
        "CredentialExt",
        inputList=[],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def delete_windows_credential(
        target_name: str,
        username: str = "",
        _store: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        if not target_name or not str(target_name).strip():
            raise ValueError("target_name cannot be empty")

        if _store is not None:
            existed = target_name in _store
            _store.pop(target_name, None)
            return {
                "deleted": existed,
                "target_name": target_name,
                "backend": "memory_store",
            }

        if platform.system() == "Windows":
            try:
                import win32cred  # type: ignore

                win32cred.CredDelete(target_name, win32cred.CRED_TYPE_GENERIC, 0)
                return {"deleted": True, "target_name": target_name, "backend": "win32cred"}
            except ImportError:
                proc = subprocess.run(
                    ["cmdkey", f"/delete:{target_name}"],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                return {
                    "deleted": proc.returncode == 0,
                    "target_name": target_name,
                    "backend": "cmdkey",
                }
            except Exception:
                return {"deleted": False, "target_name": target_name, "backend": "win32cred"}

        # Non-Windows fallback: keyring
        try:
            import keyring  # type: ignore

            keyring.delete_password(target_name, username)
            return {"deleted": True, "target_name": target_name, "backend": "keyring"}
        except Exception:
            return {"deleted": False, "target_name": target_name, "backend": "keyring"}
