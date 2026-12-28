"""Clean-room RPA Applet Runtime — declarative lightweight interactive app host with KV, DB & Bucket.

Inspired by Cowork's declarative Applet contract: each applet declares its persistent resources
(``kv``, ``db``, ``bucket``) and access modes (``read``, ``write``) in its manifest instead of relying
on ephemeral browser ``localStorage``.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any

APPLET_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")
RESOURCE_TYPES = frozenset({"kv", "db", "bucket"})
ACCESS_MODES = frozenset({"read", "write"})


class AppletRuntimeService:
    """SQLite + sandboxed filesystem host for lightweight RPA interactive Applets."""

    def __init__(self, root_dir: str | Path) -> None:
        self.root_dir = Path(root_dir)
        self.root_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.root_dir / "applets.sqlite3"
        self.apps_dir = self.root_dir / "apps"
        self.apps_dir.mkdir(parents=True, exist_ok=True)
        self.buckets_dir = self.root_dir / "buckets"
        self.buckets_dir.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS applets (
                    applet_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    entry TEXT NOT NULL,
                    manifest_json TEXT NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS applet_kv (
                    applet_id TEXT NOT NULL,
                    binding TEXT NOT NULL,
                    k TEXT NOT NULL,
                    v_json TEXT NOT NULL,
                    updated_at INTEGER NOT NULL,
                    PRIMARY KEY (applet_id, binding, k)
                );
                CREATE TABLE IF NOT EXISTS applet_docs (
                    doc_id TEXT PRIMARY KEY,
                    applet_id TEXT NOT NULL,
                    binding TEXT NOT NULL,
                    doc_json TEXT NOT NULL,
                    created_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_applet_docs_ab ON applet_docs(applet_id, binding);
                """
            )

    @staticmethod
    def validate_manifest(manifest: dict[str, Any]) -> dict[str, Any]:
        errors: list[str] = []
        if not isinstance(manifest, dict):
            return {"valid": False, "errors": ["manifest must be a JSON object"]}

        aid = str(manifest.get("appletId") or "").strip()
        if not APPLET_ID_RE.match(aid):
            errors.append("appletId must match ^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")
        if not str(manifest.get("name") or "").strip():
            errors.append("name is required")
        entry = str(manifest.get("entry") or "index.html").strip()
        if ".." in entry or entry.startswith(("/", "\\")):
            errors.append("entry must be a safe relative path")

        resources = manifest.get("resources")
        if resources is None or not isinstance(resources, dict):
            errors.append("resources must be an object (use {} if no storage is needed)")
        else:
            for rname, rcfg in resources.items():
                if not APPLET_ID_RE.match(str(rname)):
                    errors.append(f"invalid resource binding name: {rname}")
                    continue
                if not isinstance(rcfg, dict):
                    errors.append(f"resource '{rname}' must be an object")
                    continue
                if rcfg.get("type") not in RESOURCE_TYPES:
                    errors.append(f"resource '{rname}' type must be one of {sorted(RESOURCE_TYPES)}")
                acc = rcfg.get("access") or []
                if not isinstance(acc, list) or not acc or any(a not in ACCESS_MODES for a in acc):
                    errors.append(f"resource '{rname}' access must be a non-empty subset of ['read', 'write']")

        return {"valid": len(errors) == 0, "errors": errors}

    def register_applet(self, manifest: dict[str, Any]) -> dict[str, Any]:
        check = self.validate_manifest(manifest)
        if not check["valid"]:
            raise ValueError(f"Invalid applet manifest: {check['errors']}")
        aid = str(manifest["appletId"]).strip()
        name = str(manifest["name"]).strip()
        entry = str(manifest.get("entry") or "index.html").strip()
        app_dir = (self.apps_dir / aid).resolve()
        app_dir.mkdir(parents=True, exist_ok=True)
        entry_file = (app_dir / entry).resolve()
        if not str(entry_file).startswith(str(app_dir) + os.sep) and entry_file != app_dir:
            raise ValueError("Invalid applet entry path outside applet directory")
        entry_file.parent.mkdir(parents=True, exist_ok=True)
        if not entry_file.is_file():
            entry_file.write_text(
                f"""<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8" /><title>{name}</title>
<style>body{{font-family:-apple-system,BlinkMacSystemFont,sans-serif;padding:20px;background:#f8fafc;color:#0f172a;}}
.card{{background:#fff;border:1px solid #e2e8f0;border-radius:10px;padding:16px;max-width:680px;margin:0 auto;}}
button{{background:#2563eb;color:#fff;border:none;border-radius:6px;padding:6px 12px;cursor:pointer;margin-right:8px;}}
pre{{background:#0f172a;color:#e2e8f0;padding:12px;border-radius:8px;overflow:auto;font-size:12px;}}</style>
</head>
<body>
  <div class="card">
    <h2>{name} ({aid})</h2>
    <p>运行在 AstronRPA 隔离沙箱容器中，通过 <code>window.applet</code> SDK 安全访问 KV / DB / Bucket。</p>
    <div style="margin:12px 0;">
      <button onclick="testKv()">测试 KV 读写</button>
      <button onclick="testDb()">测试 DB 查询</button>
    </div>
    <pre id="out">就绪</pre>
  </div>
  <script>
    async function testKv() {{
      const out = document.getElementById('out');
      if (!window.applet) {{ out.textContent = '请在 Electron 沙箱容器中打开'; return; }}
      await window.applet.kv.set('items', 'last_ping', new Date().toISOString());
      const res = await window.applet.kv.list('items');
      out.textContent = JSON.stringify(res, null, 2);
    }}
    async function testDb() {{
      const out = document.getElementById('out');
      if (!window.applet) {{ out.textContent = '请在 Electron 沙箱容器中打开'; return; }}
      const res = await window.applet.db.query('records', {{}});
      out.textContent = JSON.stringify(res, null, 2);
    }}
  </script>
</body>
</html>
""",
                encoding="utf-8",
            )
        now = int(time.time())
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO applets(applet_id, name, entry, manifest_json, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(applet_id) DO UPDATE SET
                    name=excluded.name,
                    entry=excluded.entry,
                    manifest_json=excluded.manifest_json,
                    updated_at=excluded.updated_at
                """,
                (aid, name, entry, json.dumps(manifest, ensure_ascii=False), now),
            )
        return {
            "appletId": aid,
            "name": name,
            "entry": entry,
            "app_dir": str(app_dir),
            "entry_path": str(entry_file),
            "resources": manifest.get("resources", {}),
            "updated_at": now,
        }

    def list_applets(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT applet_id, name, entry, manifest_json, updated_at FROM applets ORDER BY applet_id").fetchall()
        return [
            {
                "appletId": r["applet_id"],
                "name": r["name"],
                "entry": r["entry"],
                "app_dir": str((self.apps_dir / r["applet_id"]).resolve()),
                "entry_path": str((self.apps_dir / r["applet_id"] / r["entry"]).resolve()),
                "manifest": json.loads(r["manifest_json"]),
                "updated_at": r["updated_at"],
            }
            for r in rows
        ]

    def delete_applet(self, applet_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM applets WHERE applet_id = ?", (applet_id,))
            conn.execute("DELETE FROM applet_kv WHERE applet_id = ?", (applet_id,))
            conn.execute("DELETE FROM applet_docs WHERE applet_id = ?", (applet_id,))
        bdir = self.buckets_dir / applet_id
        if bdir.is_dir():
            shutil.rmtree(bdir, ignore_errors=True)
        return {"appletId": applet_id, "deleted": cur.rowcount > 0}

    def _authorize_resource(self, applet_id: str, binding: str, expected_type: str, mode: str) -> None:
        with self._connect() as conn:
            row = conn.execute("SELECT manifest_json FROM applets WHERE applet_id = ?", (applet_id,)).fetchone()
        if not row:
            raise KeyError(f"Applet not registered: {applet_id}")
        manifest = json.loads(row["manifest_json"])
        rcfg = (manifest.get("resources") or {}).get(binding)
        if not rcfg:
            raise PermissionError(f"Resource binding '{binding}' is not declared in applet '{applet_id}'")
        if rcfg.get("type") != expected_type:
            raise PermissionError(f"Resource '{binding}' has type '{rcfg.get('type')}', expected '{expected_type}'")
        if mode not in (rcfg.get("access") or []):
            raise PermissionError(f"Resource '{binding}' does not permit '{mode}' access")

    # ---- KV Operations ----
    def kv_set(self, applet_id: str, binding: str, key: str, value: Any) -> dict[str, Any]:
        self._authorize_resource(applet_id, binding, "kv", "write")
        now = int(time.time())
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO applet_kv(applet_id, binding, k, v_json, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(applet_id, binding, k) DO UPDATE SET v_json=excluded.v_json, updated_at=excluded.updated_at
                """,
                (applet_id, binding, key, json.dumps(value, ensure_ascii=False), now),
            )
        return {"ok": True, "key": key, "updated_at": now}

    def kv_get(self, applet_id: str, binding: str, key: str) -> dict[str, Any]:
        self._authorize_resource(applet_id, binding, "kv", "read")
        with self._connect() as conn:
            row = conn.execute(
                "SELECT v_json, updated_at FROM applet_kv WHERE applet_id=? AND binding=? AND k=?",
                (applet_id, binding, key),
            ).fetchone()
        if not row:
            return {"found": False, "key": key, "value": None}
        return {"found": True, "key": key, "value": json.loads(row["v_json"]), "updated_at": row["updated_at"]}

    def kv_list(self, applet_id: str, binding: str, prefix: str = "") -> dict[str, Any]:
        self._authorize_resource(applet_id, binding, "kv", "read")
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT k, v_json, updated_at FROM applet_kv WHERE applet_id=? AND binding=? AND k LIKE ? ORDER BY k",
                (applet_id, binding, f"{prefix}%"),
            ).fetchall()
        items = [{"key": r["k"], "value": json.loads(r["v_json"]), "updated_at": r["updated_at"]} for r in rows]
        return {"count": len(items), "items": items}

    def kv_delete(self, applet_id: str, binding: str, key: str) -> dict[str, Any]:
        self._authorize_resource(applet_id, binding, "kv", "write")
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM applet_kv WHERE applet_id=? AND binding=? AND k=?",
                (applet_id, binding, key),
            )
        return {"deleted": cur.rowcount > 0, "key": key}

    # ---- Structured Collection DB Operations ----
    def db_insert(self, applet_id: str, binding: str, doc: dict[str, Any]) -> dict[str, Any]:
        self._authorize_resource(applet_id, binding, "db", "write")
        doc_id = str(doc.get("_id") or uuid.uuid4().hex[:16])
        stored = {**doc, "_id": doc_id}
        now = int(time.time())
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO applet_docs(doc_id, applet_id, binding, doc_json, created_at) VALUES (?, ?, ?, ?, ?)",
                (doc_id, applet_id, binding, json.dumps(stored, ensure_ascii=False), now),
            )
        return {"doc_id": doc_id, "doc": stored}

    def db_query(self, applet_id: str, binding: str, equals_filter: dict[str, Any] | None = None, limit: int = 100) -> dict[str, Any]:
        self._authorize_resource(applet_id, binding, "db", "read")
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT doc_json FROM applet_docs WHERE applet_id=? AND binding=? ORDER BY created_at DESC",
                (applet_id, binding),
            ).fetchall()
        flt = equals_filter or {}
        docs: list[dict[str, Any]] = []
        for r in rows:
            d = json.loads(r["doc_json"])
            if all(d.get(k) == v for k, v in flt.items()):
                docs.append(d)
                if len(docs) >= max(1, int(limit)):
                    break
        return {"count": len(docs), "docs": docs}

    def db_delete(self, applet_id: str, binding: str, doc_id: str) -> dict[str, Any]:
        self._authorize_resource(applet_id, binding, "db", "write")
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM applet_docs WHERE applet_id=? AND binding=? AND doc_id=?",
                (applet_id, binding, doc_id),
            )
        return {"deleted": cur.rowcount > 0, "doc_id": doc_id}

    # ---- Sandboxed Attachment Bucket Operations ----
    def _bucket_file(self, applet_id: str, binding: str, key: str) -> Path:
        base = (self.buckets_dir / applet_id / binding).resolve()
        base.mkdir(parents=True, exist_ok=True)
        resolved = (base / key.lstrip("/")).resolve()
        if not str(resolved).startswith(str(base) + os.sep):
            raise ValueError(f"Blocked bucket path traversal: {key}")
        return resolved

    def bucket_put(self, applet_id: str, binding: str, key: str, content: bytes) -> dict[str, Any]:
        self._authorize_resource(applet_id, binding, "bucket", "write")
        target = self._bucket_file(applet_id, binding, key)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        return {"key": key, "bytes": len(content)}

    def bucket_get(self, applet_id: str, binding: str, key: str) -> bytes:
        self._authorize_resource(applet_id, binding, "bucket", "read")
        target = self._bucket_file(applet_id, binding, key)
        if not target.is_file():
            raise FileNotFoundError(f"Bucket object not found: {key}")
        return target.read_bytes()

    # ---- Snapshot Payload Archive Export / Restore ----
    def export_applet_snapshot(self, applet_id: str, output_zip: str | Path) -> dict[str, Any]:
        """Export an applet's manifest, KV entries, collection docs, and bucket blobs into a zip snapshot."""
        import zipfile

        with self._connect() as conn:
            row = conn.execute("SELECT manifest_json FROM applets WHERE applet_id=?", (applet_id,)).fetchone()
            if not row:
                raise KeyError(f"Applet not registered: {applet_id}")
            kv_rows = conn.execute("SELECT binding, k, v_json, updated_at FROM applet_kv WHERE applet_id=?", (applet_id,)).fetchall()
            doc_rows = conn.execute("SELECT doc_id, binding, doc_json, created_at FROM applet_docs WHERE applet_id=?", (applet_id,)).fetchall()

        dst = Path(output_zip).expanduser().resolve()
        dst.parent.mkdir(parents=True, exist_ok=True)
        bucket_count = 0
        with zipfile.ZipFile(dst, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("manifest.json", row["manifest_json"])
            zf.writestr("kv.json", json.dumps([dict(r) for r in kv_rows], ensure_ascii=False, indent=2))
            zf.writestr("docs.json", json.dumps([dict(r) for r in doc_rows], ensure_ascii=False, indent=2))
            broot = self.buckets_dir / applet_id
            if broot.is_dir():
                for fp in sorted(p for p in broot.rglob("*") if p.is_file()):
                    rel = fp.relative_to(broot).as_posix()
                    zf.write(fp, f"buckets/{rel}")
                    bucket_count += 1
        return {
            "appletId": applet_id,
            "snapshot_path": str(dst),
            "bytes": dst.stat().st_size,
            "kv_count": len(kv_rows),
            "doc_count": len(doc_rows),
            "bucket_files": bucket_count,
        }

    def restore_applet_snapshot(self, snapshot_zip: str | Path) -> dict[str, Any]:
        """Restore an applet manifest, KV, docs, and sandboxed bucket files from a zip snapshot."""
        import zipfile

        src = Path(snapshot_zip).expanduser().resolve()
        if not src.is_file():
            raise FileNotFoundError(f"Snapshot archive not found: {snapshot_zip}")
        with zipfile.ZipFile(src, "r") as zf:
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            kv_list = json.loads(zf.read("kv.json").decode("utf-8")) if "kv.json" in zf.namelist() else []
            doc_list = json.loads(zf.read("docs.json").decode("utf-8")) if "docs.json" in zf.namelist() else []
            reg = self.register_applet(manifest)
            aid = reg["appletId"]
            with self._connect() as conn:
                for kv in kv_list:
                    conn.execute(
                        """
                        INSERT INTO applet_kv(applet_id, binding, k, v_json, updated_at)
                        VALUES (?, ?, ?, ?, ?)
                        ON CONFLICT(applet_id, binding, k) DO UPDATE SET v_json=excluded.v_json, updated_at=excluded.updated_at
                        """,
                        (aid, kv["binding"], kv["k"], kv["v_json"], int(kv.get("updated_at") or time.time())),
                    )
                for doc in doc_list:
                    conn.execute(
                        "INSERT OR REPLACE INTO applet_docs(doc_id, applet_id, binding, doc_json, created_at) VALUES (?, ?, ?, ?, ?)",
                        (doc["doc_id"], aid, doc["binding"], doc["doc_json"], int(doc.get("created_at") or time.time())),
                    )
            restored_files = 0
            broot = (self.buckets_dir / aid).resolve()
            for member in zf.infolist():
                if member.filename.startswith("buckets/") and not member.is_dir():
                    rel = member.filename[len("buckets/") :]
                    target = (broot / rel).resolve()
                    if not str(target).startswith(str(broot) + os.sep):
                        raise ValueError(f"Blocked snapshot zip-slip path: {member.filename}")
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(zf.read(member.filename))
                    restored_files += 1
        return {
            "restored": True,
            "appletId": aid,
            "kv_restored": len(kv_list),
            "docs_restored": len(doc_list),
            "bucket_files_restored": restored_files,
        }
