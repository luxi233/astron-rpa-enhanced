"""Unified iPaaS OAuth/Token credential vault and exponential-backoff HTTP retry helper.

Centralizes SaaS connector credentials (Feishu, DingTalk, WeCom, WPS, Google,
custom REST APIs) in local SQLite with automatic token expiry caching and
rate-limit-aware retry handling.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import platform
import sqlite3
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import requests
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_ENC_PREFIX = "enc:v1:"
_PBKDF2_SALT = b"astron-rpa-ipaas-vault-v1-salt"


def _derive_vault_key(master_key: str | None = None) -> bytes:
    """Derive a 256-bit AES-GCM key via PBKDF2-HMAC-SHA256 from env/explicit master key or machine fingerprint."""
    raw = (master_key if master_key is not None else os.environ.get("ASTRON_VAULT_MASTER_KEY", "")).strip()
    if not raw:
        raw = f"astron-local::{platform.node()}::{uuid.getnode()}::{os.environ.get('USER', os.environ.get('USERNAME', 'user'))}"
    return hashlib.pbkdf2_hmac("sha256", raw.encode("utf-8"), _PBKDF2_SALT, 100_000, dklen=32)


def encrypt_vault_text(plaintext: str, key: bytes) -> str:
    """Encrypt UTF-8 plaintext with AES-256-GCM returning ``enc:v1:<base64(nonce+ct)>``."""
    if not plaintext:
        return ""
    nonce = os.urandom(12)
    ct = AESGCM(key).encrypt(nonce, plaintext.encode("utf-8"), None)
    return _ENC_PREFIX + base64.b64encode(nonce + ct).decode("ascii")


def decrypt_vault_text(stored: str, key: bytes) -> str:
    """Decrypt ``enc:v1:`` ciphertext or pass through legacy plaintext rows transparently."""
    if not stored:
        return ""
    if not stored.startswith(_ENC_PREFIX):
        return stored
    raw = base64.b64decode(stored[len(_ENC_PREFIX) :])
    if len(raw) < 28:
        raise ValueError("Corrupted encrypted vault entry.")
    nonce, ct = raw[:12], raw[12:]
    return AESGCM(key).decrypt(nonce, ct, None).decode("utf-8")


@dataclass
class ConnectorProfile:
    connector_id: str
    provider: str
    name: str
    config: dict[str, Any]
    has_cached_token: bool
    token_expires_at: float | None
    updated_at: float

    def to_dict(self, mask_secrets: bool = True) -> dict[str, Any]:
        data = asdict(self)
        if mask_secrets:
            masked: dict[str, Any] = {}
            for k, v in self.config.items():
                low = k.lower()
                if any(tok in low for tok in ("secret", "password", "token", "key")):
                    masked[k] = "***" if v else ""
                else:
                    masked[k] = v
            data["config"] = masked
        return data


def request_with_retry(
    request_fn: Callable[..., Any],
    *args: Any,
    max_retries: int = 3,
    base_delay: float = 0.2,
    retry_statuses: tuple[int, ...] = (429, 500, 502, 503, 504),
    sleep_fn: Callable[[float], None] = time.sleep,
    **kwargs: Any,
) -> Any:
    """Execute an HTTP call with exponential backoff on rate-limit (429) or transient 5xx/network errors."""
    attempts = max(1, int(max_retries) + 1)
    last_exc: Exception | None = None
    for idx in range(attempts):
        try:
            resp = request_fn(*args, **kwargs)
            status = int(getattr(resp, "status_code", 200))
            if status in retry_statuses and idx < attempts - 1:
                delay = base_delay * (2**idx)
                sleep_fn(delay)
                continue
            return resp
        except (requests.RequestException, TimeoutError, ConnectionError) as exc:
            last_exc = exc
            if idx < attempts - 1:
                sleep_fn(base_delay * (2**idx))
                continue
            raise
    if last_exc is not None:
        raise last_exc
    raise RuntimeError("request_with_retry exhausted attempts unexpectedly.")


class IPaaSCredentialVault:
    """SQLite-backed connector configuration and cached OAuth token manager with AES-256-GCM at-rest encryption."""

    def __init__(self, db_path: Path | str, master_key: str | None = None):
        self.db_path = Path(db_path).resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._key = _derive_vault_key(master_key)
        self._init_schema()

    def _enc(self, plaintext: str) -> str:
        return encrypt_vault_text(plaintext, self._key)

    def _dec(self, stored: str) -> str:
        return decrypt_vault_text(stored, self._key)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS ipaas_connectors (
                    connector_id TEXT PRIMARY KEY,
                    provider TEXT NOT NULL,
                    name TEXT NOT NULL,
                    config_json TEXT NOT NULL DEFAULT '{}',
                    cached_token TEXT NOT NULL DEFAULT '',
                    token_expires_at REAL,
                    updated_at REAL NOT NULL
                )
                """
            )

    def upsert_connector(
        self,
        connector_id: str,
        provider: str,
        name: str,
        config: dict[str, Any],
    ) -> ConnectorProfile:
        now = time.time()
        enc_cfg = self._enc(json.dumps(config, ensure_ascii=False))
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO ipaas_connectors (connector_id, provider, name, config_json, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(connector_id) DO UPDATE SET
                    provider = excluded.provider,
                    name = excluded.name,
                    config_json = excluded.config_json,
                    cached_token = '',
                    token_expires_at = NULL,
                    updated_at = excluded.updated_at
                """,
                (connector_id, provider.lower().strip(), name.strip(), enc_cfg, now),
            )
        return self.get_connector(connector_id)

    def get_connector(self, connector_id: str) -> ConnectorProfile:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM ipaas_connectors WHERE connector_id = ?", (connector_id,)).fetchone()
        if row is None:
            raise KeyError(f"iPaaS connector '{connector_id}' not found.")
        cfg_text = self._dec(str(row["config_json"] or ""))
        return ConnectorProfile(
            connector_id=str(row["connector_id"]),
            provider=str(row["provider"]),
            name=str(row["name"]),
            config=dict(json.loads(cfg_text or "{}")),
            has_cached_token=bool(row["cached_token"]),
            token_expires_at=row["token_expires_at"],
            updated_at=float(row["updated_at"]),
        )

    def list_connectors(self, provider: str | None = None) -> list[ConnectorProfile]:
        with self._connect() as conn:
            if provider:
                rows = conn.execute(
                    "SELECT * FROM ipaas_connectors WHERE provider = ? ORDER BY updated_at DESC",
                    (provider.lower().strip(),),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM ipaas_connectors ORDER BY updated_at DESC").fetchall()
        return [
            ConnectorProfile(
                connector_id=str(r["connector_id"]),
                provider=str(r["provider"]),
                name=str(r["name"]),
                config=dict(json.loads(self._dec(str(r["config_json"] or "")) or "{}")),
                has_cached_token=bool(r["cached_token"]),
                token_expires_at=r["token_expires_at"],
                updated_at=float(r["updated_at"]),
            )
            for r in rows
        ]

    def delete_connector(self, connector_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM ipaas_connectors WHERE connector_id = ?", (connector_id,))
        return cur.rowcount > 0

    def get_valid_token(
        self,
        connector_id: str,
        refresh_fn: Callable[[dict[str, Any]], tuple[str, float]],
        leeway_seconds: float = 60.0,
        now: float | None = None,
    ) -> dict[str, Any]:
        """Return cached token if unexpired, otherwise invoke ``refresh_fn(config) -> (token, ttl_seconds)``."""
        ts = now if now is not None else time.time()
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM ipaas_connectors WHERE connector_id = ?", (connector_id,)).fetchone()
            if row is None:
                raise KeyError(f"iPaaS connector '{connector_id}' not found.")
            cached_raw = str(row["cached_token"] or "")
            cached = self._dec(cached_raw) if cached_raw else ""
            expires_at = row["token_expires_at"]
            if cached and expires_at is not None and float(expires_at) - leeway_seconds > ts:
                return {"token": cached, "cached": True, "expires_at": float(expires_at)}

            cfg = dict(json.loads(self._dec(str(row["config_json"] or "")) or "{}"))
            new_token, ttl = refresh_fn(cfg)
            new_exp = ts + max(1.0, float(ttl))
            conn.execute(
                "UPDATE ipaas_connectors SET cached_token = ?, token_expires_at = ?, updated_at = ? "
                "WHERE connector_id = ?",
                (self._enc(str(new_token)), new_exp, ts, connector_id),
            )
        return {"token": new_token, "cached": False, "expires_at": new_exp}
