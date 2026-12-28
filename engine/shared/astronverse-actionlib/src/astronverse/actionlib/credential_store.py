"""OS Keyring credential backend, scope-bound credential store, and keyring health diagnostics."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import platform
import shutil
import subprocess
import sys
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any


class CredentialBackend(ABC):
    """Abstract secure storage backend for RPA credentials."""

    backend_name: str = "abstract"

    @abstractmethod
    def set_secret(self, service: str, account: str, secret: str) -> None: ...

    @abstractmethod
    def get_secret(self, service: str, account: str) -> str | None: ...

    @abstractmethod
    def delete_secret(self, service: str, account: str) -> bool: ...

    @abstractmethod
    def is_available(self) -> tuple[bool, str]: ...


class EncryptedFileBackend(CredentialBackend):
    """Authenticated local file credential store fallback (PBKDF2 + XOR-stream + HMAC-SHA256, 0600 perms)."""

    backend_name = "encrypted_file"

    def __init__(self, store_path: str | Path, master_key: str | None = None) -> None:
        self.store_path = Path(store_path)
        seed = master_key or os.environ.get("ASTRON_CREDENTIAL_KEY") or f"{platform.node()}:{os.getlogin() if hasattr(os, 'getlogin') else 'astron'}:astron-rpa-v1"
        self._enc_key = hashlib.pbkdf2_hmac("sha256", seed.encode("utf-8"), b"astron-cred-enc-v1", 100_000, dklen=32)
        self._mac_key = hashlib.pbkdf2_hmac("sha256", seed.encode("utf-8"), b"astron-cred-mac-v1", 100_000, dklen=32)

    def _keystream(self, nonce: bytes, length: int) -> bytes:
        out = bytearray()
        counter = 0
        while len(out) < length:
            block = hashlib.sha256(self._enc_key + nonce + counter.to_bytes(4, "big")).digest()
            out.extend(block)
            counter += 1
        return bytes(out[:length])

    def _seal(self, plaintext: str) -> dict[str, str]:
        nonce = os.urandom(16)
        raw = plaintext.encode("utf-8")
        stream = self._keystream(nonce, len(raw))
        ct = bytes(a ^ b for a, b in zip(raw, stream))
        tag = hmac.new(self._mac_key, nonce + ct, hashlib.sha256).hexdigest()
        return {
            "v": "1",
            "nonce": base64.b64encode(nonce).decode("ascii"),
            "ct": base64.b64encode(ct).decode("ascii"),
            "tag": tag,
        }

    def _open(self, envelope: dict[str, str]) -> str:
        nonce = base64.b64decode(envelope["nonce"])
        ct = base64.b64decode(envelope["ct"])
        expected = hmac.new(self._mac_key, nonce + ct, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, str(envelope.get("tag", ""))):
            raise ValueError("Credential integrity check failed (HMAC mismatch)")
        stream = self._keystream(nonce, len(ct))
        return bytes(a ^ b for a, b in zip(ct, stream)).decode("utf-8")

    def _load(self) -> dict[str, Any]:
        if not self.store_path.is_file():
            return {"secrets": {}, "bindings": {}}
        return json.loads(self.store_path.read_text(encoding="utf-8"))

    def _save(self, data: dict[str, Any]) -> None:
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.store_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        tmp.replace(self.store_path)

    def set_secret(self, service: str, account: str, secret: str) -> None:
        data = self._load()
        data.setdefault("secrets", {})[f"{service}::{account}"] = {
            "sealed": self._seal(secret),
            "updated_at": int(time.time()),
        }
        self._save(data)

    def get_secret(self, service: str, account: str) -> str | None:
        data = self._load()
        entry = (data.get("secrets") or {}).get(f"{service}::{account}")
        if not entry:
            return None
        return self._open(entry["sealed"])

    def delete_secret(self, service: str, account: str) -> bool:
        data = self._load()
        secrets = data.get("secrets") or {}
        k = f"{service}::{account}"
        if k in secrets:
            del secrets[k]
            self._save(data)
            return True
        return False

    def list_accounts(self, service: str) -> list[str]:
        data = self._load()
        prefix = f"{service}::"
        return sorted(k[len(prefix) :] for k in (data.get("secrets") or {}) if k.startswith(prefix))

    def is_available(self) -> tuple[bool, str]:
        try:
            self.store_path.parent.mkdir(parents=True, exist_ok=True)
            return True, f"encrypted_file ready at {self.store_path}"
        except OSError as exc:
            return False, str(exc)


class OSKeyringBackend(CredentialBackend):
    """Cross-platform OS Keyring adapter (Windows DPAPI/keyring, macOS Keychain, Linux SecretService)."""

    backend_name = "os_keyring"

    def _has_python_keyring(self) -> bool:
        try:
            import keyring  # type: ignore

            kr = keyring.get_keyring()
            return "fail" not in kr.__class__.__name__.lower() and "null" not in kr.__class__.__name__.lower()
        except Exception:
            return False

    def is_available(self) -> tuple[bool, str]:
        sys_name = platform.system().lower()
        if self._has_python_keyring():
            import keyring  # type: ignore

            return True, f"python-keyring:{keyring.get_keyring().__class__.__name__}"
        if sys_name == "darwin" and shutil.which("security"):
            return True, "macos-keychain-cli"
        if sys_name == "linux" and shutil.which("secret-tool") and (os.environ.get("DBUS_SESSION_BUS_ADDRESS") or os.environ.get("DISPLAY")):
            return True, "linux-secret-tool"
        if sys_name == "windows":
            return True, "windows-dpapi-ready"
        return False, f"no native keyring detected on {sys_name} (headless or missing CLI)"

    def set_secret(self, service: str, account: str, secret: str) -> None:
        if self._has_python_keyring():
            import keyring  # type: ignore

            keyring.set_password(service, account, secret)
            return
        if platform.system().lower() == "darwin" and shutil.which("security"):
            subprocess.run(
                ["security", "add-generic-password", "-U", "-s", service, "-a", account, "-w", secret],
                check=True,
                capture_output=True,
                text=True,
                timeout=8,
            )
            return
        raise RuntimeError("OS keyring write not available in current environment")

    def get_secret(self, service: str, account: str) -> str | None:
        if self._has_python_keyring():
            import keyring  # type: ignore

            return keyring.get_password(service, account)
        if platform.system().lower() == "darwin" and shutil.which("security"):
            proc = subprocess.run(
                ["security", "find-generic-password", "-s", service, "-a", account, "-w"],
                capture_output=True,
                text=True,
                timeout=8,
            )
            return proc.stdout.strip() if proc.returncode == 0 else None
        return None

    def delete_secret(self, service: str, account: str) -> bool:
        if self._has_python_keyring():
            import keyring  # type: ignore

            try:
                keyring.delete_password(service, account)
                return True
            except Exception:
                return False
        if platform.system().lower() == "darwin" and shutil.which("security"):
            proc = subprocess.run(
                ["security", "delete-generic-password", "-s", service, "-a", account],
                capture_output=True,
                text=True,
                timeout=8,
            )
            return proc.returncode == 0
        return False


class CredentialStore:
    """Unified scope-bound credential store with OS Keyring preference and authenticated fallback."""

    def __init__(
        self,
        store_dir: str | Path,
        *,
        service_name: str = "astron-rpa",
        prefer_os_keyring: bool = False,
        master_key: str | None = None,
    ) -> None:
        self.store_dir = Path(store_dir)
        self.store_dir.mkdir(parents=True, exist_ok=True)
        self.service_name = service_name
        self.bindings_path = self.store_dir / "credential_bindings.json"
        self.fallback = EncryptedFileBackend(self.store_dir / "credentials.enc.json", master_key=master_key)
        self.os_backend = OSKeyringBackend()
        self.prefer_os_keyring = prefer_os_keyring

    def _active_backend(self) -> CredentialBackend:
        if self.prefer_os_keyring:
            ok, _ = self.os_backend.is_available()
            if ok:
                return self.os_backend
        return self.fallback

    def set_secret(self, account: str, secret: str) -> dict[str, Any]:
        acct = str(account or "").strip()
        if not acct:
            raise ValueError("account name is required")
        backend = self._active_backend()
        try:
            backend.set_secret(self.service_name, acct, secret)
            used = backend.backend_name
        except Exception:
            self.fallback.set_secret(self.service_name, acct, secret)
            used = self.fallback.backend_name
        return {"ok": True, "account": acct, "backend": used}

    def get_secret(self, account: str) -> str | None:
        acct = str(account or "").strip()
        if not acct:
            return None
        if self.prefer_os_keyring:
            try:
                val = self.os_backend.get_secret(self.service_name, acct)
                if val is not None:
                    return val
            except Exception:
                pass
        return self.fallback.get_secret(self.service_name, acct)

    def delete_secret(self, account: str) -> dict[str, Any]:
        acct = str(account or "").strip()
        deleted = self.fallback.delete_secret(self.service_name, acct)
        if self.prefer_os_keyring:
            try:
                deleted = self.os_backend.delete_secret(self.service_name, acct) or deleted
            except Exception:
                pass
        return {"account": acct, "deleted": deleted}

    def bind_scope(self, scope_id: str, credential_alias: str, account: str) -> dict[str, Any]:
        """Bind a logical scope (e.g. flow_id or plugin_id) + alias to a stored credential account."""
        bindings = json.loads(self.bindings_path.read_text(encoding="utf-8")) if self.bindings_path.is_file() else {}
        bindings.setdefault(scope_id, {})[credential_alias] = account
        self.bindings_path.write_text(json.dumps(bindings, ensure_ascii=False, indent=2), encoding="utf-8")
        return {"scope_id": scope_id, "alias": credential_alias, "account": account}

    def resolve_scope_secret(self, scope_id: str, credential_alias: str) -> str | None:
        if not self.bindings_path.is_file():
            return None
        bindings = json.loads(self.bindings_path.read_text(encoding="utf-8"))
        account = (bindings.get(scope_id) or {}).get(credential_alias)
        if not account:
            return None
        return self.get_secret(account)


def diagnose_keyring(store_dir: str | Path | None = None) -> dict[str, Any]:
    """Run read-only OS Keyring & credential backend health diagnostics with remediation guidance."""
    sys_name = platform.system().lower()
    headless = (
        (sys_name == "linux" and not os.environ.get("DISPLAY") and not os.environ.get("DBUS_SESSION_BUS_ADDRESS"))
        or bool(os.environ.get("SSH_CONNECTION"))
        or bool(os.environ.get("CI"))
    )
    os_be = OSKeyringBackend()
    os_ok, os_detail = os_be.is_available()

    fallback_ok = True
    fallback_detail = "not_tested"
    if store_dir is not None:
        fb = EncryptedFileBackend(Path(store_dir) / "credentials.enc.json")
        fallback_ok, fallback_detail = fb.is_available()

    remediation: list[str] = []
    if not os_ok:
        if sys_name == "linux":
            remediation.append("Linux 无头或缺少 SecretService 时，请配置 gnome-keyring / DBUS 或启用加密本地回退存储。")
        elif sys_name == "darwin":
            remediation.append("请确认 macOS 登录钥匙串已解锁（security unlock-keychain）。")
        else:
            remediation.append("请确认 Windows 凭据管理器服务（VaultSvc）已启动。")
    if headless:
        remediation.append("检测到无头/远程会话，建议通过 ASTRON_CREDENTIAL_KEY 配合加密文件后端保证无人值守可用性。")

    status = "ok" if (os_ok or fallback_ok) else "error"
    if not os_ok and fallback_ok:
        status = "warn"

    return {
        "status": status,
        "platform": sys_name,
        "python_version": sys.version.split()[0],
        "headless_detected": headless,
        "os_keyring_available": os_ok,
        "os_keyring_detail": os_detail,
        "fallback_available": fallback_ok,
        "fallback_detail": fallback_detail,
        "recommended_backend": "os_keyring" if (os_ok and not headless) else "encrypted_file",
        "remediation": remediation,
    }
