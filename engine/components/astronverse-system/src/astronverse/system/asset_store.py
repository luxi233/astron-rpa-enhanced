"""Enterprise typed Global Asset Center (Assets) with multi-environment profiles (dev/staging/prod)
and AES-256-GCM at-rest encryption for ``secret`` assets.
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
from pathlib import Path
from typing import Any

from astronverse.actionlib.atomic import atomicMg
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_ENC_PREFIX = "enc:v1:"
_ASSET_SALT = b"astron-rpa-global-asset-v1-salt"
_VALID_TYPES = {"str", "int", "float", "bool", "json", "secret"}


def _derive_key(master_key: str | None = None) -> bytes:
    raw = (master_key if master_key is not None else os.environ.get("ASTRON_ASSET_MASTER_KEY", "")).strip()
    if not raw:
        raw = f"astron-asset::{platform.node()}::{uuid.getnode()}::{os.environ.get('USER', os.environ.get('USERNAME', 'user'))}"
    return hashlib.pbkdf2_hmac("sha256", raw.encode("utf-8"), _ASSET_SALT, 100_000, dklen=32)


def _default_asset_db() -> Path:
    env_p = os.environ.get("ASTRON_ASSET_DB", "").strip()
    if env_p:
        return Path(env_p).expanduser().resolve()
    return Path.home() / ".astron-rpa" / "global_assets.sqlite3"


class EnterpriseAssetStore:
    """SQLite-backed multi-environment typed asset store."""

    def __init__(self, db_path: Path | str | None = None, master_key: str | None = None):
        self.db_path = Path(db_path).resolve() if db_path else _default_asset_db()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._key = _derive_key(master_key)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS global_assets (
                    env TEXT NOT NULL DEFAULT 'prod',
                    name TEXT NOT NULL,
                    value_type TEXT NOT NULL DEFAULT 'str',
                    raw_value TEXT NOT NULL DEFAULT '',
                    description TEXT NOT NULL DEFAULT '',
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (env, name)
                )
                """
            )

    def _enc(self, plaintext: str) -> str:
        nonce = os.urandom(12)
        ct = AESGCM(self._key).encrypt(nonce, plaintext.encode("utf-8"), None)
        return _ENC_PREFIX + base64.b64encode(nonce + ct).decode("ascii")

    def _dec(self, stored: str) -> str:
        if not stored.startswith(_ENC_PREFIX):
            return stored
        raw = base64.b64decode(stored[len(_ENC_PREFIX) :])
        return AESGCM(self._key).decrypt(raw[:12], raw[12:], None).decode("utf-8")

    def set_asset(
        self,
        name: str,
        value: Any,
        value_type: str = "str",
        env: str = "prod",
        description: str = "",
    ) -> dict[str, Any]:
        k = str(name or "").strip()
        e = str(env or "prod").strip().lower()
        vt = str(value_type or "str").strip().lower()
        if not k:
            raise ValueError("asset name is required")
        if vt not in _VALID_TYPES:
            raise ValueError(f"Unsupported asset type: {value_type} (expected: {sorted(_VALID_TYPES)})")

        if vt == "json":
            serialized = json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value
        elif vt == "bool":
            serialized = "true" if bool(value) else "false"
        elif vt == "secret":
            serialized = self._enc(str(value))
        else:
            serialized = str(value)

        now = time.time()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO global_assets (env, name, value_type, raw_value, description, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(env, name) DO UPDATE SET
                    value_type = excluded.value_type,
                    raw_value = excluded.raw_value,
                    description = excluded.description,
                    updated_at = excluded.updated_at
                """,
                (e, k, vt, serialized, str(description or ""), now),
            )
        return self.get_asset(name=k, env=e, mask_secret=True)

    def _deserialize(self, value_type: str, raw_value: str, mask_secret: bool = False) -> Any:
        if value_type == "secret":
            return "***" if mask_secret else self._dec(raw_value)
        if value_type == "int":
            return int(float(raw_value))
        if value_type == "float":
            return float(raw_value)
        if value_type == "bool":
            return raw_value.strip().lower() in {"1", "true", "yes", "on"}
        if value_type == "json":
            return json.loads(raw_value or "null")
        return raw_value

    def get_asset(
        self,
        name: str,
        env: str = "prod",
        fallback_default: Any = None,
        mask_secret: bool = False,
    ) -> dict[str, Any]:
        k = str(name or "").strip()
        e = str(env or "prod").strip().lower()
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM global_assets WHERE env = ? AND name = ?", (e, k)).fetchone()
            if row is None and e != "default":
                row = conn.execute("SELECT * FROM global_assets WHERE env = 'default' AND name = ?", (k,)).fetchone()
        if row is None:
            return {"found": False, "env": e, "name": k, "value": fallback_default, "value_type": "default"}
        vt = str(row["value_type"])
        return {
            "found": True,
            "env": str(row["env"]),
            "name": str(row["name"]),
            "value_type": vt,
            "value": self._deserialize(vt, str(row["raw_value"]), mask_secret=mask_secret),
            "description": str(row["description"]),
            "updated_at": float(row["updated_at"]),
        }

    def list_assets(self, env: str = "", mask_secrets: bool = True) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if env.strip():
                rows = conn.execute(
                    "SELECT * FROM global_assets WHERE env = ? ORDER BY name ASC", (env.strip().lower(),)
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM global_assets ORDER BY env ASC, name ASC").fetchall()
        return [
            {
                "env": str(r["env"]),
                "name": str(r["name"]),
                "value_type": str(r["value_type"]),
                "value": self._deserialize(str(r["value_type"]), str(r["raw_value"]), mask_secret=mask_secrets),
                "description": str(r["description"]),
                "updated_at": float(r["updated_at"]),
            }
            for r in rows
        ]

    def delete_asset(self, name: str, env: str = "prod") -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM global_assets WHERE env = ? AND name = ?",
                (str(env or "prod").strip().lower(), str(name or "").strip()),
            )
        return cur.rowcount > 0


class AssetCenter:
    """Atomic instructions for reading/writing enterprise typed global assets across flows."""

    @staticmethod
    @atomicMg.atomic(
        "AssetCenter",
        inputList=[
            atomicMg.param("name", types="Str"),
            atomicMg.param("env", types="Str", required=False),
            atomicMg.param("default_value", types="Any", required=False),
            atomicMg.param("db_path", types="Str", required=False),
        ],
        outputList=[atomicMg.param("asset_value", types="Any")],
    )
    def get_asset(
        name: str,
        env: str = "prod",
        default_value: Any = None,
        db_path: str = "",
    ) -> Any:
        """Read a typed global asset (str/int/float/bool/json/decrypted secret) for the active environment."""
        store = EnterpriseAssetStore(db_path=db_path or None)
        res = store.get_asset(name=name, env=env, fallback_default=default_value, mask_secret=False)
        return res["value"]

    @staticmethod
    @atomicMg.atomic(
        "AssetCenter",
        inputList=[
            atomicMg.param("name", types="Str"),
            atomicMg.param("value", types="Any"),
            atomicMg.param("value_type", types="Str", required=False),
            atomicMg.param("env", types="Str", required=False),
            atomicMg.param("description", types="Str", required=False),
            atomicMg.param("db_path", types="Str", required=False),
        ],
        outputList=[atomicMg.param("asset_record", types="Dict")],
    )
    def set_asset(
        name: str,
        value: Any,
        value_type: str = "str",
        env: str = "prod",
        description: str = "",
        db_path: str = "",
    ) -> dict[str, Any]:
        """Create or update a typed global asset (encrypts ``secret`` assets with AES-256-GCM at rest)."""
        store = EnterpriseAssetStore(db_path=db_path or None)
        return store.set_asset(name=name, value=value, value_type=value_type, env=env, description=description)
