"""Final precision polish ops:
- Transactional resource snapshot & rollback manager (ResourceTransactionManager)
- Workspace preferences & data-path migration preflight (WorkspaceSettingsStore)
- Bilingual LLM token estimator, model connectivity latency tester & AI session manager
"""

from __future__ import annotations

import json
import math
import re
import secrets
import shutil
import sqlite3
import time
from pathlib import Path
from typing import Any

import requests


class ResourceTransactionManager:
    """Transactional file/resource editor with ``.mcp_backup_<txid>`` snapshots and atomic rollback."""

    def __init__(self, root_dir: Path | str):
        self.root_dir = Path(root_dir).resolve()
        self.root_dir.mkdir(parents=True, exist_ok=True)
        self._txs: dict[str, dict[str, Any]] = {}

    def _safe_resolve(self, relative_path: str) -> Path:
        rel = str(relative_path or "").strip().lstrip("/\\")
        if not rel or ".." in Path(rel).parts:
            raise ValueError(f"Invalid relative resource path: {relative_path!r}")
        target = (self.root_dir / rel).resolve()
        if self.root_dir != target and self.root_dir not in target.parents:
            raise ValueError(f"Path escapes workspace root: {relative_path!r}")
        return target

    def begin(self, label: str = "") -> dict[str, Any]:
        tx_id = f"tx_{secrets.token_hex(6)}"
        backup_dir = self.root_dir / f".mcp_backup_{tx_id}"
        backup_dir.mkdir(parents=True, exist_ok=True)
        tx = {
            "transaction_id": tx_id,
            "label": str(label or tx_id),
            "status": "READY",
            "backup_dir": str(backup_dir),
            "changes": [],
            "created_at": time.time(),
        }
        self._txs[tx_id] = tx
        return dict(tx)

    def stage_write(self, transaction_id: str, relative_path: str, content: str) -> dict[str, Any]:
        tx = self._txs.get(transaction_id)
        if tx is None or tx["status"] != "READY":
            raise KeyError(f"Active transaction '{transaction_id}' not found.")
        target = self._safe_resolve(relative_path)
        existed = target.is_file()
        backup_file = ""
        if existed:
            bdir = Path(tx["backup_dir"])
            bfile = bdir / f"{len(tx['changes'])}_{target.name}.bak"
            shutil.copy2(target, bfile)
            backup_file = str(bfile)

        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        entry = {
            "relative_path": relative_path,
            "target_path": str(target),
            "existed": existed,
            "backup_file": backup_file,
        }
        tx["changes"].append(entry)
        return {"ok": True, "transaction_id": transaction_id, "status": "APPLIED", "change": entry}

    def commit(self, transaction_id: str) -> dict[str, Any]:
        tx = self._txs.get(transaction_id)
        if tx is None or tx["status"] != "READY":
            raise KeyError(f"Active transaction '{transaction_id}' not found.")
        shutil.rmtree(tx["backup_dir"], ignore_errors=True)
        tx["status"] = "COMMITTED"
        tx["finished_at"] = time.time()
        return {"ok": True, "transaction_id": transaction_id, "status": "COMMITTED", "change_count": len(tx["changes"])}

    def rollback(self, transaction_id: str) -> dict[str, Any]:
        tx = self._txs.get(transaction_id)
        if tx is None or tx["status"] != "READY":
            raise KeyError(f"Active transaction '{transaction_id}' not found.")
        restored = 0
        for ch in reversed(tx["changes"]):
            target = Path(ch["target_path"])
            if ch["existed"] and ch["backup_file"] and Path(ch["backup_file"]).is_file():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ch["backup_file"], target)
            elif not ch["existed"] and target.is_file():
                target.unlink()
            restored += 1
        shutil.rmtree(tx["backup_dir"], ignore_errors=True)
        tx["status"] = "ROLLED_BACK"
        tx["finished_at"] = time.time()
        return {"ok": True, "transaction_id": transaction_id, "status": "ROLLED_BACK", "restored_count": restored}


class WorkspaceSettingsStore:
    """Persist Studio preferences: auto-save interval, debug minimize main window, and app data path."""

    DEFAULTS: dict[str, Any] = {
        "auto_save_enabled": True,
        "auto_save_interval_sec": 60,
        "debug_minimize_window": True,
        "drag_flow_use_ctrl": False,
        "app_data_path": "",
    }

    def __init__(self, settings_file: Path | str):
        self.settings_file = Path(settings_file).resolve()
        self.settings_file.parent.mkdir(parents=True, exist_ok=True)

    def get(self) -> dict[str, Any]:
        data = dict(self.DEFAULTS)
        if not data["app_data_path"]:
            data["app_data_path"] = str(self.settings_file.parent)
        if self.settings_file.is_file():
            try:
                saved = json.loads(self.settings_file.read_text(encoding="utf-8"))
                if isinstance(saved, dict):
                    data.update(saved)
            except Exception:
                pass
        return data

    def update(self, patch: dict[str, Any]) -> dict[str, Any]:
        cur = self.get()
        if "auto_save_enabled" in patch:
            cur["auto_save_enabled"] = bool(patch["auto_save_enabled"])
        if "auto_save_interval_sec" in patch:
            cur["auto_save_interval_sec"] = max(10, min(int(patch["auto_save_interval_sec"]), 3600))
        if "debug_minimize_window" in patch:
            cur["debug_minimize_window"] = bool(patch["debug_minimize_window"])
        if "drag_flow_use_ctrl" in patch:
            cur["drag_flow_use_ctrl"] = bool(patch["drag_flow_use_ctrl"])
        if "app_data_path" in patch and str(patch["app_data_path"]).strip():
            cur["app_data_path"] = str(Path(str(patch["app_data_path"])).expanduser().resolve())
        cur["updated_at"] = time.time()
        self.settings_file.write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")
        return cur

    @staticmethod
    def preflight_data_path(target_path: str) -> dict[str, Any]:
        p = Path(str(target_path or "")).expanduser().resolve()
        exists = p.exists()
        is_dir = p.is_dir()
        non_empty = is_dir and any(p.iterdir())
        parent_writable = p.parent.exists() and (p.parent.stat().st_mode & 0o200 != 0)
        return {
            "target_path": str(p),
            "exists": exists,
            "is_dir": is_dir,
            "non_empty": non_empty,
            "writable": parent_writable,
            "safe_to_migrate": (not exists or is_dir) and parent_writable,
        }


class AIChatSessionStore:
    """SQLite-backed AI Copilot chat session list / rename / delete store."""

    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path).resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS ai_chat_sessions (
                    session_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    model TEXT NOT NULL DEFAULT '',
                    message_count INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def create(self, title: str = "新对话", model: str = "", session_id: str = "") -> dict[str, Any]:
        sid = str(session_id or f"sess_{secrets.token_hex(6)}").strip()
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO ai_chat_sessions (session_id, title, model, message_count, created_at, updated_at)
                VALUES (?, ?, ?, 0, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    title = excluded.title,
                    model = excluded.model,
                    updated_at = excluded.updated_at
                """,
                (sid, str(title or "新对话").strip(), str(model or "").strip(), now, now),
            )
            row = conn.execute("SELECT * FROM ai_chat_sessions WHERE session_id = ?", (sid,)).fetchone()
        return dict(row)

    def list_sessions(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM ai_chat_sessions ORDER BY updated_at DESC LIMIT ?", (max(1, int(limit)),)
            ).fetchall()
        return [dict(r) for r in rows]

    def rename(self, session_id: str, new_title: str) -> dict[str, Any]:
        sid = str(session_id or "").strip()
        title = str(new_title or "").strip()
        if not sid or not title:
            raise ValueError("session_id and title are required")
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE ai_chat_sessions SET title = ?, updated_at = ? WHERE session_id = ?",
                (title, time.time(), sid),
            )
            if cur.rowcount == 0:
                raise KeyError(f"Session '{sid}' not found.")
            row = conn.execute("SELECT * FROM ai_chat_sessions WHERE session_id = ?", (sid,)).fetchone()
        return dict(row)

    def delete(self, session_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM ai_chat_sessions WHERE session_id = ?", (str(session_id or "").strip(),))
        return cur.rowcount > 0


def estimate_text_tokens(text: str, model: str = "gpt-4o") -> dict[str, Any]:
    """Fast, offline CJK + Latin + code token count estimator."""
    s = str(text or "")
    cjk_chars = len(re.findall(r"[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]", s))
    non_cjk = len(s) - cjk_chars
    # CJK averages ~1.5 chars/token (or ~0.67-1.2 tokens/char depending on tokenizer); Latin ~4 chars/token
    est_tokens = int(math.ceil(cjk_chars * 0.85 + non_cjk / 3.8)) if s else 0
    return {
        "model": model,
        "char_count": len(s),
        "cjk_chars": cjk_chars,
        "byte_length": len(s.encode("utf-8")),
        "estimated_tokens": est_tokens,
    }


def test_llm_model_connectivity(
    base_url: str,
    api_key: str = "",
    model: str = "",
    timeout_seconds: float = 5.0,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Ping an OpenAI-compatible LLM endpoint ``/models`` and measure reachability and latency."""
    url = str(base_url or "").strip().rstrip("/")
    if not url or not url.startswith(("http://", "https://")):
        raise ValueError("base_url must start with http:// or https://")
    probe_url = url if url.endswith("/models") else f"{url}/models"
    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "probe_url": probe_url,
            "model": model,
            "latency_ms": 0.0,
            "status_code": 200,
        }
    headers = {"Accept": "application/json"}
    if api_key.strip():
        headers["Authorization"] = f"Bearer {api_key.strip()}"
    t0 = time.perf_counter()
    try:
        resp = requests.get(probe_url, headers=headers, timeout=max(1.0, float(timeout_seconds)))
        elapsed = round((time.perf_counter() - t0) * 1000.0, 2)
        ok = 200 <= resp.status_code < 400
        return {
            "ok": ok,
            "dry_run": False,
            "probe_url": probe_url,
            "model": model,
            "status_code": resp.status_code,
            "latency_ms": elapsed,
            "detail": resp.text[:240] if not ok else "reachable",
        }
    except Exception as exc:
        elapsed = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "ok": False,
            "dry_run": False,
            "probe_url": probe_url,
            "model": model,
            "status_code": 0,
            "latency_ms": elapsed,
            "detail": str(exc),
        }


test_llm_model_connectivity.__test__ = False  # type: ignore[attr-defined]
