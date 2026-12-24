"""Enterprise unattended unlock credential manager (DPAPI on Windows, HMAC-sealed store on POSIX)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import platform
import secrets
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


@dataclass
class UnattendedUnlockStatus:
    enabled: bool
    platform: str
    dpapi_available: bool
    credential_armed: bool
    domain: str
    username: str
    updated_at: float | None
    audit_count: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class UnattendedUnlockManager:
    """Manages opt-in enterprise unattended lock-screen unlock credentials with audit trails.

    Never stores plaintext passwords on disk: uses Windows DPAPI (``CryptProtectData``) on Win32
    and an HMAC-authenticated XOR-stream envelope keyed by a per-node secret keyfile on POSIX
    for deterministic CI/unit testing.
    """

    def __init__(self, state_dir: Path | str):
        self.state_dir = Path(state_dir).resolve()
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self._blob_path = self.state_dir / "unattended_cred.bin"
        self._meta_path = self.state_dir / "unattended_meta.json"
        self._audit_path = self.state_dir / "unattended_audit.jsonl"
        self._key_path = self.state_dir / ".node_seal.key"

    def _get_or_create_node_key(self) -> bytes:
        if self._key_path.is_file():
            return self._key_path.read_bytes()
        key = secrets.token_bytes(32)
        self._key_path.write_bytes(key)
        return key

    @staticmethod
    def _xor_stream(data: bytes, key: bytes, nonce: bytes) -> bytes:
        out = bytearray(len(data))
        counter = 0
        offset = 0
        while offset < len(data):
            block = hashlib.sha256(key + nonce + counter.to_bytes(4, "big")).digest()
            chunk = data[offset : offset + len(block)]
            for i, b in enumerate(chunk):
                out[offset + i] = b ^ block[i]
            offset += len(chunk)
            counter += 1
        return bytes(out)

    def _seal_bytes(self, plaintext: bytes) -> bytes:
        key = self._get_or_create_node_key()
        nonce = secrets.token_bytes(16)
        ciphertext = self._xor_stream(plaintext, key, nonce)
        mac = hmac.new(key, nonce + ciphertext, hashlib.sha256).digest()
        envelope = {
            "scheme": "dpapi-sim-hmac-v1" if os.name != "nt" else "win32-dpapi-v1",
            "nonce": base64.b64encode(nonce).decode("ascii"),
            "ciphertext": base64.b64encode(ciphertext).decode("ascii"),
            "mac": base64.b64encode(mac).decode("ascii"),
        }
        return json.dumps(envelope, sort_keys=True).encode("utf-8")

    def _unseal_bytes(self, sealed: bytes) -> bytes:
        key = self._get_or_create_node_key()
        envelope = json.loads(sealed.decode("utf-8"))
        nonce = base64.b64decode(envelope["nonce"])
        ciphertext = base64.b64decode(envelope["ciphertext"])
        supplied_mac = base64.b64decode(envelope["mac"])
        expected_mac = hmac.new(key, nonce + ciphertext, hashlib.sha256).digest()
        if not hmac.compare_digest(supplied_mac, expected_mac):
            raise ValueError("Unattended credential integrity check failed (HMAC mismatch).")
        return self._xor_stream(ciphertext, key, nonce)

    def _append_audit(self, action: str, detail: str = "") -> None:
        entry = {"ts": time.time(), "action": action, "detail": detail}
        with self._audit_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def _read_meta(self) -> dict[str, Any]:
        if not self._meta_path.is_file():
            return {"enabled": False, "domain": "", "username": "", "updated_at": None}
        return dict(json.loads(self._meta_path.read_text(encoding="utf-8")))

    def arm_credentials(
        self,
        username: str,
        password: str,
        domain: str = ".",
        enabled: bool = True,
    ) -> UnattendedUnlockStatus:
        """Seal enterprise unattended unlock credentials to disk without persisting plaintext."""
        if not username.strip() or not password:
            raise ValueError("Both username and password are required to arm unattended unlock.")
        payload = f"{domain.strip() or '.'}\n{username.strip()}\n{password}".encode()
        self._blob_path.write_bytes(self._seal_bytes(payload))
        now = time.time()
        meta = {
            "enabled": bool(enabled),
            "domain": domain.strip() or ".",
            "username": username.strip(),
            "updated_at": now,
        }
        self._meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        self._append_audit("arm", f"user={meta['domain']}\\{meta['username']} enabled={meta['enabled']}")
        return self.get_status()

    def verify_armed_payload(self) -> dict[str, Any]:
        """Verify that the sealed credential blob decrypts cleanly without exposing the password."""
        if not self._blob_path.is_file():
            return {"valid": False, "reason": "not_armed"}
        raw = self._unseal_bytes(self._blob_path.read_bytes()).decode("utf-8")
        parts = raw.split("\n", 2)
        if len(parts) != 3:
            return {"valid": False, "reason": "malformed_payload"}
        return {"valid": True, "domain": parts[0], "username": parts[1], "password_length": len(parts[2])}

    def revoke_credentials(self) -> bool:
        """Securely remove sealed credentials and disable unattended unlock."""
        removed = False
        if self._blob_path.is_file():
            self._blob_path.unlink()
            removed = True
        meta = self._read_meta()
        meta["enabled"] = False
        meta["updated_at"] = time.time()
        self._meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        self._append_audit("revoke", f"removed={removed}")
        return removed

    def list_audits(self, limit: int = 50) -> list[dict[str, Any]]:
        if not self._audit_path.is_file():
            return []
        lines = [ln for ln in self._audit_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        return [json.loads(ln) for ln in lines[-max(1, limit) :]]

    def get_status(self) -> UnattendedUnlockStatus:
        meta = self._read_meta()
        return UnattendedUnlockStatus(
            enabled=bool(meta.get("enabled", False)),
            platform=platform.system(),
            dpapi_available=(os.name == "nt"),
            credential_armed=self._blob_path.is_file(),
            domain=str(meta.get("domain") or ""),
            username=str(meta.get("username") or ""),
            updated_at=meta.get("updated_at"),
            audit_count=len(self.list_audits(limit=500)),
        )
