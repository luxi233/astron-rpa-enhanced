"""Zero-Docker SQLite designer & runtime compatibility router for offline standalone mode.

Replaces cloud Casdoor + MySQL ``robot-service`` and ``resource-service`` CRUD endpoints
when running AstronRPA in ``offline_standalone_mode: true``, persisting all local
designer and execution state inside a single local SQLite database:

- Projects, folders/classifications, copy, recycle bin
- Project versions (publish, list, enable, recover snapshot)
- Processes & sub-processes (CRUD, copy, all-data)
- Python code modules (CRUD, open, save, copy)
- UI Element & CV Image groups + elements (CRUD, move, copy)
- Local resource file uploads (images/videos) persisted on disk & served over HTTP
- Global variables (CRUD)
- Config parameters (CRUD + user param overrides)
- Python package requirements (CRUD)
- Atomic capability favorites (list, create, cancel)
- Custom components & component versions + robot-component usages
- Execution records & logs (save, list, log detail, overview, delete)
- Local trigger tasks (CRUD, enable, name check)
- One-click standalone EXE export bridge for offline designer projects
"""

from __future__ import annotations

import datetime
import imaplib
import json
import os
import mimetypes
import poplib
import re
import sqlite3
import threading
import time
import urllib.request
import uuid
from pathlib import Path
from typing import Any

from astronverse.local_mcp.catalog import AtomicCatalog
from astronverse.runner.packager import build_standalone_exe_bundle
from fastapi import APIRouter, Body, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

OFFLINE_USER_PROFILE: dict[str, Any] = {
    "id": "offline-local-user",
    "name": "本地单机用户",
    "loginName": "local",
    "phone": "",
    "email": "",
    "tenantId": "offline-local-tenant",
    "tenantName": "单机离线工作空间",
    "offlineMode": True,
}

_TRIGGER_DAEMON_LOCK = threading.Lock()
_STARTED_TRIGGER_DBS: set[str] = set()


def _fmt_ts(ts: float | None) -> str:
    if not ts:
        return ""
    return datetime.datetime.fromtimestamp(float(ts)).strftime("%Y-%m-%d %H:%M:%S")


class OfflineProjectCreateRequest(BaseModel):
    name: str | None = None
    robotName: str | None = None
    description: str = ""
    classification: str = "默认分组"


class OfflineProjectDeleteRequest(BaseModel):
    robotId: str
    permanent: bool = False


class OfflineProjectClassifyRequest(BaseModel):
    robotId: str
    classification: str


class OfflineProjectRenameRequest(BaseModel):
    robotId: str
    newName: str


class OfflineProcessSaveRequest(BaseModel):
    processId: str = "main"
    name: str = "主流程"
    nodes: list[dict[str, Any]] = Field(default_factory=list)


class OfflinePackageExeRequest(BaseModel):
    appName: str | None = None
    outputDir: str | None = None
    port: int = Field(default=18080, ge=1024, le=65535)
    compileExe: bool = True
    runAsAdmin: bool = False
    autoRun: bool = False
    delaySeconds: int = Field(default=0, ge=0, le=3600)
    finishExit: bool = False
    closeAsk: bool = False
    updateUrl: str = ""
    includeBrowser: bool | None = None
    bundleRuntime: bool = False
    singleFile: bool = True
    hideSource: bool = False


class OfflineDesignerStore:
    """Full-featured SQLite persistence for Zero-Docker offline standalone mode."""

    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path).resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.resources_dir = self.db_path.parent / "local_resources"
        self.resources_dir.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS offline_projects (
                    robot_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    classification TEXT NOT NULL DEFAULT '默认分组',
                    icon TEXT NOT NULL DEFAULT '',
                    publish_status TEXT NOT NULL DEFAULT 'editing',
                    deleted_at REAL,
                    version INTEGER NOT NULL DEFAULT 1,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS offline_processes (
                    robot_id TEXT NOT NULL,
                    process_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    nodes_json TEXT NOT NULL DEFAULT '[]',
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (robot_id, process_id)
                );
                CREATE TABLE IF NOT EXISTS offline_modules (
                    robot_id TEXT NOT NULL,
                    module_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    content TEXT NOT NULL DEFAULT '',
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (robot_id, module_id)
                );
                CREATE TABLE IF NOT EXISTS offline_groups (
                    group_id TEXT PRIMARY KEY,
                    robot_id TEXT NOT NULL,
                    element_type TEXT NOT NULL DEFAULT 'common',
                    name TEXT NOT NULL,
                    icon TEXT NOT NULL DEFAULT '',
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS offline_elements (
                    element_id TEXT PRIMARY KEY,
                    robot_id TEXT NOT NULL,
                    group_id TEXT NOT NULL,
                    element_type TEXT NOT NULL DEFAULT 'common',
                    common_sub_type TEXT NOT NULL DEFAULT 'single',
                    name TEXT NOT NULL,
                    icon TEXT NOT NULL DEFAULT '',
                    image_id TEXT NOT NULL DEFAULT '',
                    parent_image_id TEXT NOT NULL DEFAULT '',
                    element_data TEXT NOT NULL DEFAULT '{}',
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS offline_files (
                    file_id TEXT PRIMARY KEY,
                    filename TEXT NOT NULL,
                    content_type TEXT NOT NULL DEFAULT 'application/octet-stream',
                    rel_path TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS offline_globals (
                    global_id TEXT PRIMARY KEY,
                    robot_id TEXT NOT NULL,
                    var_name TEXT NOT NULL,
                    var_type TEXT NOT NULL DEFAULT 'Any',
                    var_value TEXT NOT NULL DEFAULT '',
                    var_describe TEXT NOT NULL DEFAULT '',
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS offline_params (
                    param_id TEXT PRIMARY KEY,
                    robot_id TEXT NOT NULL,
                    process_id TEXT NOT NULL DEFAULT '',
                    module_id TEXT NOT NULL DEFAULT '',
                    var_name TEXT NOT NULL,
                    var_type TEXT NOT NULL DEFAULT 'Str',
                    var_value TEXT NOT NULL DEFAULT '',
                    var_direction INTEGER NOT NULL DEFAULT 0,
                    var_describe TEXT NOT NULL DEFAULT '',
                    extra_json TEXT NOT NULL DEFAULT '{}',
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS offline_requires (
                    req_id TEXT PRIMARY KEY,
                    robot_id TEXT NOT NULL,
                    package_name TEXT NOT NULL,
                    package_version TEXT NOT NULL DEFAULT '',
                    mirror TEXT NOT NULL DEFAULT '',
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS offline_atom_likes (
                    like_id TEXT PRIMARY KEY,
                    atom_key TEXT NOT NULL UNIQUE,
                    created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS offline_versions (
                    version_id TEXT PRIMARY KEY,
                    robot_id TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    online INTEGER NOT NULL DEFAULT 1,
                    introduction TEXT NOT NULL DEFAULT '',
                    update_log TEXT NOT NULL DEFAULT '',
                    use_description TEXT NOT NULL DEFAULT '',
                    icon TEXT NOT NULL DEFAULT '',
                    snapshot_json TEXT NOT NULL DEFAULT '{}',
                    created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS offline_components (
                    component_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    icon TEXT NOT NULL DEFAULT '',
                    latest_version INTEGER NOT NULL DEFAULT 0,
                    is_shown INTEGER NOT NULL DEFAULT 1,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS offline_component_versions (
                    version_id TEXT PRIMARY KEY,
                    component_id TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    introduction TEXT NOT NULL DEFAULT '',
                    update_log TEXT NOT NULL DEFAULT '',
                    snapshot_json TEXT NOT NULL DEFAULT '{}',
                    created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS offline_component_uses (
                    robot_id TEXT NOT NULL,
                    component_id TEXT NOT NULL,
                    component_version INTEGER NOT NULL DEFAULT 1,
                    blocked INTEGER NOT NULL DEFAULT 0,
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (robot_id, component_id)
                );
                CREATE TABLE IF NOT EXISTS offline_records (
                    execute_id TEXT PRIMARY KEY,
                    robot_id TEXT NOT NULL,
                    robot_name TEXT NOT NULL DEFAULT '',
                    robot_version INTEGER NOT NULL DEFAULT 1,
                    task_execute_id TEXT NOT NULL DEFAULT '',
                    mode TEXT NOT NULL DEFAULT 'EDIT_PAGE',
                    result TEXT NOT NULL DEFAULT 'robotExecute',
                    error_reason TEXT NOT NULL DEFAULT '',
                    execute_log TEXT NOT NULL DEFAULT '[]',
                    video_local_path TEXT NOT NULL DEFAULT '',
                    data_table_path TEXT NOT NULL DEFAULT '',
                    param_json TEXT NOT NULL DEFAULT '',
                    start_time REAL NOT NULL,
                    end_time REAL
                );
                CREATE TABLE IF NOT EXISTS offline_triggers (
                    task_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    task_type TEXT NOT NULL DEFAULT 'schedule',
                    enable INTEGER NOT NULL DEFAULT 1,
                    payload_json TEXT NOT NULL DEFAULT '{}',
                    last_fired_at REAL NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS offline_smart_components (
                    smart_id TEXT PRIMARY KEY,
                    robot_id TEXT NOT NULL,
                    name TEXT NOT NULL DEFAULT '',
                    smart_type TEXT NOT NULL DEFAULT 'code',
                    latest_version INTEGER NOT NULL DEFAULT 1,
                    detail_json TEXT NOT NULL DEFAULT '{}',
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS offline_task_mails (
                    resource_id TEXT PRIMARY KEY,
                    email_service TEXT NOT NULL DEFAULT '',
                    email_protocol TEXT NOT NULL DEFAULT 'IMAP',
                    email_service_address TEXT NOT NULL DEFAULT '',
                    port TEXT NOT NULL DEFAULT '993',
                    enable_ssl INTEGER NOT NULL DEFAULT 1,
                    email_account TEXT NOT NULL DEFAULT '',
                    authorization_code TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS offline_shared_vars (
                    var_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    shared_var_name TEXT NOT NULL UNIQUE,
                    shared_var_type TEXT NOT NULL DEFAULT 'Str',
                    shared_var_value TEXT NOT NULL DEFAULT '',
                    sub_var_json TEXT NOT NULL DEFAULT '[]',
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS offline_shared_files (
                    file_id TEXT PRIMARY KEY,
                    file_name TEXT NOT NULL,
                    file_path TEXT NOT NULL DEFAULT '',
                    size_bytes INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL
                );
                """
            )
            tcols = {r["name"] for r in conn.execute("PRAGMA table_info(offline_triggers)").fetchall()}
            if "last_fired_at" not in tcols:
                conn.execute("ALTER TABLE offline_triggers ADD COLUMN last_fired_at REAL NOT NULL DEFAULT 0")
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(offline_projects)").fetchall()}
            if "classification" not in cols:
                conn.execute("ALTER TABLE offline_projects ADD COLUMN classification TEXT NOT NULL DEFAULT '默认分组'")
            if "deleted_at" not in cols:
                conn.execute("ALTER TABLE offline_projects ADD COLUMN deleted_at REAL")
            if "icon" not in cols:
                conn.execute("ALTER TABLE offline_projects ADD COLUMN icon TEXT NOT NULL DEFAULT ''")
            if "publish_status" not in cols:
                conn.execute("ALTER TABLE offline_projects ADD COLUMN publish_status TEXT NOT NULL DEFAULT 'editing'")

    # ------------------------------------------------------------------
    # 1. Projects CRUD & Recycle Bin
    # ------------------------------------------------------------------

    def _project_row_to_dict(self, r: sqlite3.Row) -> dict[str, Any]:
        return {
            "robotId": str(r["robot_id"]),
            "robotName": str(r["name"]),
            "name": str(r["name"]),
            "description": str(r["description"]),
            "classification": str(r["classification"] or "默认分组"),
            "icon": str(r["icon"] or ""),
            "version": int(r["version"]),
            "latestVersion": int(r["version"]),
            "editEnable": 1,
            "publishStatus": str(r["publish_status"] or "editing"),
            "creatorName": OFFLINE_USER_PROFILE["name"],
            "createTime": _fmt_ts(r["created_at"]),
            "updateTime": _fmt_ts(r["updated_at"]),
            "createdAt": float(r["created_at"]),
            "updatedAt": float(r["updated_at"]),
        }

    def list_projects(self, keyword: str = "", classification: str = "") -> list[dict[str, Any]]:
        kw = keyword.strip()
        cls_filter = classification.strip()
        sql = "SELECT * FROM offline_projects WHERE deleted_at IS NULL"
        params: list[Any] = []
        if kw:
            sql += " AND name LIKE ?"
            params.append(f"%{kw}%")
        if cls_filter:
            sql += " AND classification = ?"
            params.append(cls_filter)
        sql += " ORDER BY updated_at DESC"
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._project_row_to_dict(r) for r in rows]

    def get_project(self, robot_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM offline_projects WHERE robot_id = ? AND deleted_at IS NULL",
                (robot_id,),
            ).fetchone()
        if not row:
            return None
        base = self._project_row_to_dict(row)
        versions = self.list_versions(robot_id)
        if not versions:
            versions = [
                {
                    "id": f"v_{robot_id}_1",
                    "robotId": robot_id,
                    "version": base["version"],
                    "versionNum": base["version"],
                    "online": 1,
                    "introduction": base["description"],
                    "updateLog": "",
                    "useDescription": "",
                    "icon": base["icon"],
                    "createTime": base["createTime"],
                }
            ]
        latest = versions[0]
        base.update(
            {
                "versionNum": latest["versionNum"],
                "introduction": latest.get("introduction") or base["description"],
                "useDescription": latest.get("useDescription") or "",
                "sourceName": "本地单机",
                "fileName": "",
                "filePath": "",
                "versionInfoList": versions,
                "versionList": versions,
            }
        )
        return base

    def check_project_name_dup(self, name: str, robot_id: str = "") -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM offline_projects WHERE name = ? AND robot_id != ? AND deleted_at IS NULL",
                (name.strip(), robot_id),
            ).fetchone()
        return row is not None

    def create_project(
        self,
        name: str | None = None,
        description: str = "",
        classification: str = "默认分组",
    ) -> dict[str, Any]:
        robot_id = f"local_{uuid.uuid4().hex[:12]}"
        now = time.time()
        proj_name = (name or "").strip() or f"离线应用_{robot_id[-4:]}"
        cls_name = classification.strip() or "默认分组"
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO offline_projects (
                    robot_id, name, description, classification, icon, publish_status,
                    deleted_at, version, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, '', 'editing', NULL, 1, ?, ?)
                """,
                (robot_id, proj_name, description, cls_name, now, now),
            )
            conn.execute(
                """
                INSERT INTO offline_processes (robot_id, process_id, name, nodes_json, updated_at)
                VALUES (?, 'main', '主流程', '[]', ?)
                """,
                (robot_id, now),
            )
        return self.get_project(robot_id) or {"robotId": robot_id, "name": proj_name}

    def copy_project(self, robot_id: str, new_name: str | None = None) -> dict[str, Any]:
        src = self.get_project(robot_id)
        if not src:
            raise FileNotFoundError(f"Project '{robot_id}' not found.")
        copy_name = (new_name or "").strip() or f"{src['name']}_副本"
        dst = self.create_project(
            name=copy_name,
            description=src.get("description", ""),
            classification=src.get("classification", "默认分组"),
        )
        dst_id = dst["robotId"]
        now = time.time()
        with self._connect() as conn:
            conn.execute("DELETE FROM offline_processes WHERE robot_id = ?", (dst_id,))
            for r in conn.execute("SELECT * FROM offline_processes WHERE robot_id = ?", (robot_id,)).fetchall():
                conn.execute(
                    "INSERT INTO offline_processes (robot_id, process_id, name, nodes_json, updated_at) VALUES (?, ?, ?, ?, ?)",
                    (dst_id, r["process_id"], r["name"], r["nodes_json"], now),
                )
            for r in conn.execute("SELECT * FROM offline_modules WHERE robot_id = ?", (robot_id,)).fetchall():
                conn.execute(
                    "INSERT INTO offline_modules (robot_id, module_id, name, content, updated_at) VALUES (?, ?, ?, ?, ?)",
                    (dst_id, r["module_id"], r["name"], r["content"], now),
                )
            group_map: dict[str, str] = {}
            for r in conn.execute("SELECT * FROM offline_groups WHERE robot_id = ?", (robot_id,)).fetchall():
                new_gid = f"grp_{uuid.uuid4().hex[:10]}"
                group_map[str(r["group_id"])] = new_gid
                conn.execute(
                    "INSERT INTO offline_groups (group_id, robot_id, element_type, name, icon, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (new_gid, dst_id, r["element_type"], r["name"], r["icon"], now),
                )
            for r in conn.execute("SELECT * FROM offline_elements WHERE robot_id = ?", (robot_id,)).fetchall():
                new_eid = f"ele_{uuid.uuid4().hex[:10]}"
                conn.execute(
                    """
                    INSERT INTO offline_elements (
                        element_id, robot_id, group_id, element_type, common_sub_type,
                        name, icon, image_id, parent_image_id, element_data, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        new_eid,
                        dst_id,
                        group_map.get(str(r["group_id"]), str(r["group_id"])),
                        r["element_type"],
                        r["common_sub_type"],
                        r["name"],
                        r["icon"],
                        r["image_id"],
                        r["parent_image_id"],
                        r["element_data"],
                        now,
                    ),
                )
            for r in conn.execute("SELECT * FROM offline_globals WHERE robot_id = ?", (robot_id,)).fetchall():
                conn.execute(
                    "INSERT INTO offline_globals (global_id, robot_id, var_name, var_type, var_value, var_describe, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (f"glb_{uuid.uuid4().hex[:10]}", dst_id, r["var_name"], r["var_type"], r["var_value"], r["var_describe"], now),
                )
            for r in conn.execute("SELECT * FROM offline_params WHERE robot_id = ?", (robot_id,)).fetchall():
                conn.execute(
                    """
                    INSERT INTO offline_params (
                        param_id, robot_id, process_id, module_id, var_name, var_type,
                        var_value, var_direction, var_describe, extra_json, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        f"prm_{uuid.uuid4().hex[:10]}",
                        dst_id,
                        r["process_id"],
                        r["module_id"],
                        r["var_name"],
                        r["var_type"],
                        r["var_value"],
                        r["var_direction"],
                        r["var_describe"],
                        r["extra_json"],
                        now,
                    ),
                )
            for r in conn.execute("SELECT * FROM offline_requires WHERE robot_id = ?", (robot_id,)).fetchall():
                conn.execute(
                    "INSERT INTO offline_requires (req_id, robot_id, package_name, package_version, mirror, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (f"req_{uuid.uuid4().hex[:10]}", dst_id, r["package_name"], r["package_version"], r["mirror"], now),
                )
        return dst

    def set_classification(self, robot_id: str, classification: str) -> bool:
        now = time.time()
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE offline_projects SET classification = ?, updated_at = ? "
                "WHERE robot_id = ? AND deleted_at IS NULL",
                (classification.strip() or "默认分组", now, robot_id),
            )
        return cur.rowcount > 0

    def rename_project(self, robot_id: str, new_name: str) -> bool:
        now = time.time()
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE offline_projects SET name = ?, updated_at = ? WHERE robot_id = ? AND deleted_at IS NULL",
                (new_name.strip(), now, robot_id),
            )
        return cur.rowcount > 0

    def delete_project(self, robot_id: str, permanent: bool = False) -> bool:
        now = time.time()
        with self._connect() as conn:
            if permanent:
                for tbl in (
                    "offline_processes",
                    "offline_modules",
                    "offline_groups",
                    "offline_elements",
                    "offline_globals",
                    "offline_params",
                    "offline_requires",
                    "offline_versions",
                    "offline_component_uses",
                ):
                    conn.execute(f"DELETE FROM {tbl} WHERE robot_id = ?", (robot_id,))
                cur = conn.execute("DELETE FROM offline_projects WHERE robot_id = ?", (robot_id,))
            else:
                cur = conn.execute(
                    "UPDATE offline_projects SET deleted_at = ?, updated_at = ? "
                    "WHERE robot_id = ? AND deleted_at IS NULL",
                    (now, now, robot_id),
                )
        return cur.rowcount > 0

    def list_recycle_bin(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM offline_projects WHERE deleted_at IS NOT NULL ORDER BY deleted_at DESC"
            ).fetchall()
        return [
            {
                "robotId": str(r["robot_id"]),
                "name": str(r["name"]),
                "classification": str(r["classification"] or "默认分组"),
                "deletedAt": float(r["deleted_at"]),
            }
            for r in rows
        ]

    def restore_project(self, robot_id: str) -> bool:
        now = time.time()
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE offline_projects SET deleted_at = NULL, updated_at = ? "
                "WHERE robot_id = ? AND deleted_at IS NOT NULL",
                (now, robot_id),
            )
        return cur.rowcount > 0

    def empty_recycle_bin(self) -> int:
        with self._connect() as conn:
            deleted_ids = [
                str(r["robot_id"])
                for r in conn.execute("SELECT robot_id FROM offline_projects WHERE deleted_at IS NOT NULL").fetchall()
            ]
        for rid in deleted_ids:
            self.delete_project(rid, permanent=True)
        return len(deleted_ids)

    # ------------------------------------------------------------------
    # 2. Processes & Sub-processes
    # ------------------------------------------------------------------

    def list_processes(self, robot_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM offline_processes WHERE robot_id = ? ORDER BY (process_id != 'main'), updated_at ASC",
                (robot_id,),
            ).fetchall()
        return [
            {
                "robotId": str(r["robot_id"]),
                "processId": str(r["process_id"]),
                "name": str(r["name"]),
                "nodes": json.loads(r["nodes_json"]),
                "updatedAt": float(r["updated_at"]),
            }
            for r in rows
        ]

    def save_process(
        self,
        robot_id: str,
        process_id: str,
        name: str,
        nodes: list[dict[str, Any]],
    ) -> dict[str, Any]:
        now = time.time()
        with self._connect() as conn:
            exists = conn.execute("SELECT 1 FROM offline_projects WHERE robot_id = ?", (robot_id,)).fetchone()
            if not exists:
                # Auto-create project stub for custom component canvases
                comp = conn.execute(
                    "SELECT name FROM offline_components WHERE component_id = ?",
                    (robot_id,),
                ).fetchone()
                if not comp:
                    raise FileNotFoundError(f"Offline project '{robot_id}' not found.")
            conn.execute(
                """
                INSERT INTO offline_processes (robot_id, process_id, name, nodes_json, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(robot_id, process_id)
                DO UPDATE SET name = excluded.name, nodes_json = excluded.nodes_json, updated_at = excluded.updated_at
                """,
                (robot_id, process_id, name, json.dumps(nodes, ensure_ascii=False), now),
            )
            conn.execute(
                "UPDATE offline_projects SET updated_at = ? WHERE robot_id = ?",
                (now, robot_id),
            )
        return {
            "robotId": robot_id,
            "processId": process_id,
            "name": name,
            "nodeCount": len(nodes),
            "updatedAt": now,
        }

    def delete_process(self, robot_id: str, process_id: str) -> bool:
        if process_id == "main":
            return False
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM offline_processes WHERE robot_id = ? AND process_id = ?",
                (robot_id, process_id),
            )
        return cur.rowcount > 0

    def copy_process(self, robot_id: str, process_id: str) -> dict[str, Any]:
        procs = self.list_processes(robot_id)
        src = next((p for p in procs if p["processId"] == process_id), None)
        if not src:
            raise FileNotFoundError(f"Process '{process_id}' not found.")
        new_pid = f"proc_{uuid.uuid4().hex[:8]}"
        new_name = f"{src['name']}_副本"
        self.save_process(robot_id, new_pid, new_name, src["nodes"])
        return {"processId": new_pid, "name": new_name}

    # ------------------------------------------------------------------
    # 3. Python Code Modules
    # ------------------------------------------------------------------

    def list_modules(self, robot_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM offline_modules WHERE robot_id = ? ORDER BY updated_at ASC",
                (robot_id,),
            ).fetchall()
        return [
            {
                "robotId": str(r["robot_id"]),
                "moduleId": str(r["module_id"]),
                "name": str(r["name"]),
                "moduleName": str(r["name"]),
                "moduleContent": str(r["content"]),
                "updatedAt": float(r["updated_at"]),
            }
            for r in rows
        ]

    def open_module(self, robot_id: str, module_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            r = conn.execute(
                "SELECT * FROM offline_modules WHERE robot_id = ? AND module_id = ?",
                (robot_id, module_id),
            ).fetchone()
        if not r:
            return {"moduleId": module_id, "moduleName": "", "moduleContent": ""}
        return {
            "moduleId": str(r["module_id"]),
            "moduleName": str(r["name"]),
            "moduleContent": str(r["content"]),
        }

    def create_module(self, robot_id: str, module_name: str, content: str = "") -> dict[str, Any]:
        module_id = f"mod_{uuid.uuid4().hex[:8]}"
        now = time.time()
        default_code = content or (
            "# -*- coding: utf-8 -*-\n"
            "# 本地 Python 模块\n\n"
            "def main(args=None):\n"
            "    return args\n"
        )
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO offline_modules (robot_id, module_id, name, content, updated_at) VALUES (?, ?, ?, ?, ?)",
                (robot_id, module_id, module_name.strip() or f"module_{module_id[-4:]}", default_code, now),
            )
        return {"moduleId": module_id, "name": module_name}

    def save_module(self, robot_id: str, module_id: str, content: str) -> bool:
        now = time.time()
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE offline_modules SET content = ?, updated_at = ? WHERE robot_id = ? AND module_id = ?",
                (content, now, robot_id, module_id),
            )
        return cur.rowcount > 0

    def rename_module(self, robot_id: str, module_id: str, new_name: str) -> bool:
        now = time.time()
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE offline_modules SET name = ?, updated_at = ? WHERE robot_id = ? AND module_id = ?",
                (new_name.strip(), now, robot_id, module_id),
            )
        return cur.rowcount > 0

    def delete_module(self, module_id: str, robot_id: str = "") -> bool:
        with self._connect() as conn:
            if robot_id:
                cur = conn.execute(
                    "DELETE FROM offline_modules WHERE robot_id = ? AND module_id = ?",
                    (robot_id, module_id),
                )
            else:
                cur = conn.execute("DELETE FROM offline_modules WHERE module_id = ?", (module_id,))
        return cur.rowcount > 0

    def copy_module(self, robot_id: str, module_id: str) -> dict[str, Any]:
        src = self.open_module(robot_id, module_id)
        new_name = f"{src.get('moduleName') or 'module'}_copy"
        return self.create_module(robot_id, new_name, src.get("moduleContent", ""))

    def list_process_and_modules(self, robot_id: str) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for p in self.list_processes(robot_id):
            result.append(
                {
                    "resourceCategory": "process",
                    "name": p["name"] or "主流程",
                    "resourceId": p["processId"] or "main",
                    "isMain": (p["processId"] or "main") == "main",
                }
            )
        for m in self.list_modules(robot_id):
            result.append(
                {
                    "resourceCategory": "module",
                    "name": m["name"],
                    "resourceId": m["moduleId"],
                    "isMain": False,
                }
            )
        return result

    # ------------------------------------------------------------------
    # 4. Element / CV Image Groups & Elements + Local File Storage
    # ------------------------------------------------------------------

    def save_uploaded_file(self, filename: str, content: bytes, content_type: str = "") -> str:
        file_id = f"f_{uuid.uuid4().hex[:12]}"
        safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", filename or "file.bin")[:64]
        rel_name = f"{file_id}_{safe_name}"
        dest = self.resources_dir / rel_name
        dest.write_bytes(content)
        ctype = content_type or mimetypes.guess_type(safe_name)[0] or "application/octet-stream"
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO offline_files (file_id, filename, content_type, rel_path, size_bytes, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (file_id, safe_name, ctype, rel_name, len(content), time.time()),
            )
        return file_id

    def get_uploaded_file(self, file_id: str) -> tuple[Path, str, str] | None:
        with self._connect() as conn:
            r = conn.execute("SELECT * FROM offline_files WHERE file_id = ?", (file_id,)).fetchone()
        if not r:
            return None
        path = self.resources_dir / str(r["rel_path"])
        if not path.exists():
            return None
        return path, str(r["content_type"]), str(r["filename"])

    def _file_url(self, file_id: str) -> str:
        if not file_id:
            return ""
        if file_id.startswith(("http://", "https://", "data:", "/")):
            return file_id
        return f"/scheduler/local-api/v1/offline/files/{file_id}"

    def create_group(self, robot_id: str, group_name: str, element_type: str = "common") -> dict[str, Any]:
        et = element_type or "common"
        gname = (group_name or "默认分组").strip()
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT * FROM offline_groups WHERE robot_id = ? AND element_type = ? AND name = ?",
                (robot_id, et, gname),
            ).fetchone()
            if existing:
                return {"id": str(existing["group_id"]), "name": str(existing["name"])}
            gid = f"grp_{uuid.uuid4().hex[:10]}"
            conn.execute(
                "INSERT INTO offline_groups (group_id, robot_id, element_type, name, icon, updated_at) VALUES (?, ?, ?, ?, '', ?)",
                (gid, robot_id, et, gname, time.time()),
            )
        return {"id": gid, "name": gname}

    def rename_group(self, robot_id: str, group_id: str, group_name: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE offline_groups SET name = ?, updated_at = ? WHERE robot_id = ? AND group_id = ?",
                (group_name.strip(), time.time(), robot_id, group_id),
            )
        return cur.rowcount > 0

    def delete_group(self, robot_id: str, group_id: str) -> bool:
        with self._connect() as conn:
            conn.execute("DELETE FROM offline_elements WHERE robot_id = ? AND group_id = ?", (robot_id, group_id))
            cur = conn.execute("DELETE FROM offline_groups WHERE robot_id = ? AND group_id = ?", (robot_id, group_id))
        return cur.rowcount > 0

    def _element_row_to_dict(self, r: sqlite3.Row, group_name: str = "") -> dict[str, Any]:
        return {
            "id": str(r["element_id"]),
            "elementId": str(r["element_id"]),
            "groupId": str(r["group_id"]),
            "groupName": group_name,
            "name": str(r["name"]),
            "icon": str(r["icon"] or ""),
            "commonSubType": str(r["common_sub_type"] or "single"),
            "imageId": str(r["image_id"] or ""),
            "parentImageId": str(r["parent_image_id"] or ""),
            "imageUrl": self._file_url(str(r["image_id"] or "")),
            "parentImageUrl": self._file_url(str(r["parent_image_id"] or "")),
            "elementData": str(r["element_data"] or "{}"),
        }

    def list_elements_tree(self, robot_id: str, element_type: str = "common") -> list[dict[str, Any]]:
        et = element_type or "common"
        with self._connect() as conn:
            groups = conn.execute(
                "SELECT * FROM offline_groups WHERE robot_id = ? AND element_type = ? ORDER BY updated_at ASC",
                (robot_id, et),
            ).fetchall()
            elements = conn.execute(
                "SELECT * FROM offline_elements WHERE robot_id = ? AND element_type = ? ORDER BY updated_at ASC",
                (robot_id, et),
            ).fetchall()
        by_group: dict[str, list[dict[str, Any]]] = {}
        group_names = {str(g["group_id"]): str(g["name"]) for g in groups}
        for e in elements:
            gid = str(e["group_id"])
            by_group.setdefault(gid, []).append(self._element_row_to_dict(e, group_names.get(gid, "")))
        return [
            {
                "id": str(g["group_id"]),
                "name": str(g["name"]),
                "icon": str(g["icon"] or ""),
                "elements": by_group.get(str(g["group_id"]), []),
            }
            for g in groups
        ]

    def get_element_detail(self, robot_id: str, element_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            r = conn.execute(
                "SELECT * FROM offline_elements WHERE robot_id = ? AND element_id = ?",
                (robot_id, element_id),
            ).fetchone()
            if not r:
                return None
            g = conn.execute("SELECT name FROM offline_groups WHERE group_id = ?", (r["group_id"],)).fetchone()
        return self._element_row_to_dict(r, str(g["name"]) if g else "")

    def create_element(self, payload: dict[str, Any]) -> dict[str, Any]:
        robot_id = str(payload.get("robotId") or "")
        element_type = str(payload.get("type") or payload.get("elementType") or "common")
        ele = payload.get("element") if isinstance(payload.get("element"), dict) else payload
        group_id = str(payload.get("groupId") or ele.get("groupId") or "")
        group_name = str(payload.get("groupName") or ele.get("groupName") or "默认分组")
        if not group_id:
            grp = self.create_group(robot_id, group_name, element_type)
            group_id = grp["id"]
        eid = f"ele_{uuid.uuid4().hex[:10]}"
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO offline_elements (
                    element_id, robot_id, group_id, element_type, common_sub_type,
                    name, icon, image_id, parent_image_id, element_data, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    eid,
                    robot_id,
                    group_id,
                    element_type,
                    str(ele.get("commonSubType") or "single"),
                    str(ele.get("name") or f"元素_{eid[-4:]}"),
                    str(ele.get("icon") or ""),
                    str(ele.get("imageId") or ""),
                    str(ele.get("parentImageId") or ""),
                    str(ele.get("elementData") or "{}"),
                    now,
                ),
            )
        return {"elementId": eid, "groupId": group_id}

    def update_element(self, payload: dict[str, Any]) -> bool:
        robot_id = str(payload.get("robotId") or "")
        ele = payload.get("element") if isinstance(payload.get("element"), dict) else payload
        eid = str(ele.get("id") or ele.get("elementId") or payload.get("elementId") or "")
        if not eid:
            return False
        updates: list[str] = ["updated_at = ?"]
        vals: list[Any] = [time.time()]
        mapping = {
            "name": "name",
            "icon": "icon",
            "imageId": "image_id",
            "parentImageId": "parent_image_id",
            "elementData": "element_data",
            "commonSubType": "common_sub_type",
            "groupId": "group_id",
        }
        for k, col in mapping.items():
            if k in ele and ele[k] is not None:
                updates.append(f"{col} = ?")
                vals.append(str(ele[k]))
        vals.extend([robot_id, eid])
        with self._connect() as conn:
            cur = conn.execute(
                f"UPDATE offline_elements SET {', '.join(updates)} WHERE robot_id = ? AND element_id = ?",
                vals,
            )
        return cur.rowcount > 0

    def move_element(self, robot_id: str, element_id: str, group_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE offline_elements SET group_id = ?, updated_at = ? WHERE robot_id = ? AND element_id = ?",
                (group_id, time.time(), robot_id, element_id),
            )
        return cur.rowcount > 0

    def delete_element(self, robot_id: str, element_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM offline_elements WHERE robot_id = ? AND element_id = ?",
                (robot_id, element_id),
            )
        return cur.rowcount > 0

    def copy_element(self, robot_id: str, element_id: str) -> dict[str, Any]:
        src = self.get_element_detail(robot_id, element_id)
        if not src:
            raise FileNotFoundError(f"Element '{element_id}' not found.")
        return self.create_element(
            {
                "robotId": robot_id,
                "groupId": src["groupId"],
                "element": {
                    "name": f"{src['name']}_副本",
                    "icon": src["icon"],
                    "commonSubType": src["commonSubType"],
                    "imageId": src["imageId"],
                    "parentImageId": src["parentImageId"],
                    "elementData": src["elementData"],
                },
            }
        )

    # ------------------------------------------------------------------
    # 5. Global Variables
    # ------------------------------------------------------------------

    def list_globals(self, robot_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM offline_globals WHERE robot_id = ? ORDER BY updated_at ASC",
                (robot_id,),
            ).fetchall()
        return [
            {
                "globalId": str(r["global_id"]),
                "robotId": str(r["robot_id"]),
                "varName": str(r["var_name"]),
                "varType": str(r["var_type"]),
                "varValue": str(r["var_value"]),
                "varDescribe": str(r["var_describe"]),
            }
            for r in rows
        ]

    def save_global(self, payload: dict[str, Any]) -> dict[str, Any]:
        robot_id = str(payload.get("robotId") or "")
        gid = str(payload.get("globalId") or "") or f"glb_{uuid.uuid4().hex[:10]}"
        now = time.time()
        var_name = str(payload.get("varName") or f"var_{gid[-4:]}")
        var_type = str(payload.get("varType") or "Any")
        var_value = str(payload.get("varValue") if payload.get("varValue") is not None else "")
        var_describe = str(payload.get("varDescribe") or "")
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO offline_globals (global_id, robot_id, var_name, var_type, var_value, var_describe, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(global_id) DO UPDATE SET
                    var_name = excluded.var_name,
                    var_type = excluded.var_type,
                    var_value = excluded.var_value,
                    var_describe = excluded.var_describe,
                    updated_at = excluded.updated_at
                """,
                (gid, robot_id, var_name, var_type, var_value, var_describe, now),
            )
        return {
            "globalId": gid,
            "robotId": robot_id,
            "varName": var_name,
            "varType": var_type,
            "varValue": var_value,
            "varDescribe": var_describe,
        }

    def delete_global(self, robot_id: str, global_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM offline_globals WHERE robot_id = ? AND global_id = ?",
                (robot_id, global_id),
            )
        return cur.rowcount > 0

    # ------------------------------------------------------------------
    # 6. Config Parameters
    # ------------------------------------------------------------------

    def list_params(self, robot_id: str, process_id: str = "", module_id: str = "") -> list[dict[str, Any]]:
        sql = "SELECT * FROM offline_params WHERE robot_id = ?"
        vals: list[Any] = [robot_id]
        if process_id:
            sql += " AND (process_id = ? OR process_id = '')"
            vals.append(process_id)
        if module_id:
            sql += " AND (module_id = ? OR module_id = '')"
            vals.append(module_id)
        sql += " ORDER BY updated_at ASC"
        with self._connect() as conn:
            rows = conn.execute(sql, vals).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            extra = json.loads(r["extra_json"] or "{}")
            item = {
                **extra,
                "id": str(r["param_id"]),
                "robotId": str(r["robot_id"]),
                "processId": str(r["process_id"]),
                "moduleId": str(r["module_id"]),
                "varName": str(r["var_name"]),
                "varType": str(r["var_type"]),
                "varValue": str(r["var_value"]),
                "varDirection": int(r["var_direction"]),
                "varDescribe": str(r["var_describe"]),
            }
            out.append(item)
        return out

    def add_param(self, payload: dict[str, Any]) -> str:
        pid = str(payload.get("id") or "") or f"prm_{uuid.uuid4().hex[:10]}"
        known = {"id", "robotId", "processId", "moduleId", "varName", "varType", "varValue", "varDirection", "varDescribe"}
        extra = {k: v for k, v in payload.items() if k not in known}
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO offline_params (
                    param_id, robot_id, process_id, module_id, var_name, var_type,
                    var_value, var_direction, var_describe, extra_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(param_id) DO UPDATE SET
                    var_name = excluded.var_name,
                    var_type = excluded.var_type,
                    var_value = excluded.var_value,
                    var_direction = excluded.var_direction,
                    var_describe = excluded.var_describe,
                    extra_json = excluded.extra_json,
                    updated_at = excluded.updated_at
                """,
                (
                    pid,
                    str(payload.get("robotId") or ""),
                    str(payload.get("processId") or ""),
                    str(payload.get("moduleId") or ""),
                    str(payload.get("varName") or f"param_{pid[-4:]}"),
                    str(payload.get("varType") or "Str"),
                    str(payload.get("varValue") if payload.get("varValue") is not None else ""),
                    int(payload.get("varDirection") or 0),
                    str(payload.get("varDescribe") or ""),
                    json.dumps(extra, ensure_ascii=False),
                    time.time(),
                ),
            )
        return pid

    def delete_param(self, param_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM offline_params WHERE param_id = ?", (param_id,))
        return cur.rowcount > 0

    # ------------------------------------------------------------------
    # 7. Python Package Requirements
    # ------------------------------------------------------------------

    def list_requires(self, robot_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM offline_requires WHERE robot_id = ? ORDER BY updated_at ASC",
                (robot_id,),
            ).fetchall()
        return [
            {
                "id": str(r["req_id"]),
                "robotId": str(r["robot_id"]),
                "packageName": str(r["package_name"]),
                "packageVersion": str(r["package_version"]),
                "mirror": str(r["mirror"]),
            }
            for r in rows
        ]

    def upsert_require(self, robot_id: str, package_name: str, package_version: str = "", mirror: str = "") -> dict[str, Any]:
        now = time.time()
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT req_id FROM offline_requires WHERE robot_id = ? AND package_name = ?",
                (robot_id, package_name),
            ).fetchone()
            if existing:
                rid = str(existing["req_id"])
                conn.execute(
                    "UPDATE offline_requires SET package_version = ?, mirror = ?, updated_at = ? WHERE req_id = ?",
                    (package_version, mirror, now, rid),
                )
            else:
                rid = f"req_{uuid.uuid4().hex[:10]}"
                conn.execute(
                    "INSERT INTO offline_requires (req_id, robot_id, package_name, package_version, mirror, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (rid, robot_id, package_name, package_version, mirror, now),
                )
        return {
            "id": rid,
            "robotId": robot_id,
            "packageName": package_name,
            "packageVersion": package_version,
            "mirror": mirror,
        }

    def delete_requires(self, robot_id: str, id_list: list[str]) -> int:
        if not id_list:
            return 0
        with self._connect() as conn:
            placeholders = ",".join("?" for _ in id_list)
            cur = conn.execute(
                f"DELETE FROM offline_requires WHERE robot_id = ? AND req_id IN ({placeholders})",
                [robot_id, *id_list],
            )
        return cur.rowcount

    # ------------------------------------------------------------------
    # 8. Atom Favorites
    # ------------------------------------------------------------------

    def list_atom_likes(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM offline_atom_likes ORDER BY created_at DESC").fetchall()
        return [{"likeId": str(r["like_id"]), "atomKey": str(r["atom_key"]), "key": str(r["atom_key"])} for r in rows]

    def create_atom_like(self, atom_key: str) -> dict[str, Any]:
        with self._connect() as conn:
            existing = conn.execute("SELECT * FROM offline_atom_likes WHERE atom_key = ?", (atom_key,)).fetchone()
            if existing:
                return {"likeId": str(existing["like_id"]), "atomKey": atom_key}
            lid = f"like_{uuid.uuid4().hex[:10]}"
            conn.execute(
                "INSERT INTO offline_atom_likes (like_id, atom_key, created_at) VALUES (?, ?, ?)",
                (lid, atom_key, time.time()),
            )
        return {"likeId": lid, "atomKey": atom_key}

    def cancel_atom_like(self, like_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM offline_atom_likes WHERE like_id = ? OR atom_key = ?",
                (like_id, like_id),
            )
        return cur.rowcount > 0

    # ------------------------------------------------------------------
    # 9. Versions (Publish / List / Enable / Recover)
    # ------------------------------------------------------------------

    def publish_version(self, payload: dict[str, Any]) -> dict[str, Any]:
        robot_id = str(payload.get("robotId") or "")
        proj = self.get_project(robot_id)
        if not proj:
            raise FileNotFoundError(f"Project '{robot_id}' not found.")
        now = time.time()
        snapshot = {
            "processes": self.list_processes(robot_id),
            "modules": self.list_modules(robot_id),
            "globals": self.list_globals(robot_id),
            "params": self.list_params(robot_id),
            "requires": self.list_requires(robot_id),
        }
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COALESCE(MAX(version), 0) AS max_v FROM offline_versions WHERE robot_id = ?",
                (robot_id,),
            ).fetchone()
            next_v = int(row["max_v"]) + 1
            conn.execute("UPDATE offline_versions SET online = 0 WHERE robot_id = ?", (robot_id,))
            vid = f"ver_{uuid.uuid4().hex[:10]}"
            conn.execute(
                """
                INSERT INTO offline_versions (
                    version_id, robot_id, version, online, introduction,
                    update_log, use_description, icon, snapshot_json, created_at
                ) VALUES (?, ?, ?, 1, ?, ?, ?, ?, ?, ?)
                """,
                (
                    vid,
                    robot_id,
                    next_v,
                    str(payload.get("introduction") or ""),
                    str(payload.get("updateLog") or ""),
                    str(payload.get("useDescription") or ""),
                    str(payload.get("icon") or proj.get("icon") or ""),
                    json.dumps(snapshot, ensure_ascii=False),
                    now,
                ),
            )
            new_name = str(payload.get("name") or "").strip() or proj["name"]
            conn.execute(
                "UPDATE offline_projects SET name = ?, version = ?, publish_status = 'published', updated_at = ? WHERE robot_id = ?",
                (new_name, next_v, now, robot_id),
            )
        return {"robotId": robot_id, "version": next_v, "versionId": vid}

    def list_versions(self, robot_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM offline_versions WHERE robot_id = ? ORDER BY version DESC",
                (robot_id,),
            ).fetchall()
        return [
            {
                "id": str(r["version_id"]),
                "robotId": str(r["robot_id"]),
                "version": int(r["version"]),
                "versionNum": int(r["version"]),
                "online": int(r["online"]),
                "introduction": str(r["introduction"]),
                "updateLog": str(r["update_log"]),
                "useDescription": str(r["use_description"]),
                "icon": str(r["icon"]),
                "createTime": _fmt_ts(r["created_at"]),
            }
            for r in rows
        ]

    def enable_version(self, robot_id: str, version: int) -> bool:
        with self._connect() as conn:
            conn.execute("UPDATE offline_versions SET online = 0 WHERE robot_id = ?", (robot_id,))
            cur = conn.execute(
                "UPDATE offline_versions SET online = 1 WHERE robot_id = ? AND version = ?",
                (robot_id, int(version)),
            )
        return cur.rowcount > 0

    def recover_version(self, robot_id: str, version: int) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT snapshot_json FROM offline_versions WHERE robot_id = ? AND version = ?",
                (robot_id, int(version)),
            ).fetchone()
            if not row:
                return False
            snap = json.loads(row["snapshot_json"] or "{}")
            now = time.time()
            conn.execute("DELETE FROM offline_processes WHERE robot_id = ?", (robot_id,))
            for p in snap.get("processes", []):
                conn.execute(
                    "INSERT INTO offline_processes (robot_id, process_id, name, nodes_json, updated_at) VALUES (?, ?, ?, ?, ?)",
                    (robot_id, p["processId"], p["name"], json.dumps(p.get("nodes", []), ensure_ascii=False), now),
                )
            conn.execute("DELETE FROM offline_modules WHERE robot_id = ?", (robot_id,))
            for m in snap.get("modules", []):
                conn.execute(
                    "INSERT INTO offline_modules (robot_id, module_id, name, content, updated_at) VALUES (?, ?, ?, ?, ?)",
                    (robot_id, m["moduleId"], m["name"], m.get("moduleContent", ""), now),
                )
        return True

    # ------------------------------------------------------------------
    # 10. Custom Components & Component Versions
    # ------------------------------------------------------------------

    def list_components(self, keyword: str = "", robot_id: str = "") -> list[dict[str, Any]]:
        kw = keyword.strip()
        sql = "SELECT c.*, u.blocked AS use_blocked FROM offline_components c LEFT JOIN offline_component_uses u ON c.component_id = u.component_id AND u.robot_id = ?"
        vals: list[Any] = [robot_id]
        if kw:
            sql += " WHERE c.name LIKE ?"
            vals.append(f"%{kw}%")
        sql += " ORDER BY c.updated_at DESC"
        with self._connect() as conn:
            rows = conn.execute(sql, vals).fetchall()
        return [
            {
                "componentId": str(r["component_id"]),
                "name": str(r["name"]),
                "description": str(r["description"]),
                "icon": str(r["icon"]),
                "latestVersion": int(r["latest_version"]),
                "version": int(r["latest_version"]),
                "isShown": int(r["is_shown"]),
                "blocked": int(r["use_blocked"]) if r["use_blocked"] is not None else 0,
                "createTime": _fmt_ts(r["created_at"]),
                "updateTime": _fmt_ts(r["updated_at"]),
            }
            for r in rows
        ]

    def create_component(self, name: str) -> dict[str, Any]:
        cid = f"local_comp_{uuid.uuid4().hex[:10]}"
        now = time.time()
        cname = name.strip() or f"离线组件_{cid[-4:]}"
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO offline_components (component_id, name, description, icon, latest_version, is_shown, created_at, updated_at) VALUES (?, ?, '', '', 0, 1, ?, ?)",
                (cid, cname, now, now),
            )
            conn.execute(
                "INSERT INTO offline_processes (robot_id, process_id, name, nodes_json, updated_at) VALUES (?, 'main', '主流程', '[]', ?)",
                (cid, now),
            )
        return {"componentId": cid, "name": cname}

    def get_component(self, component_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            r = conn.execute("SELECT * FROM offline_components WHERE component_id = ?", (component_id,)).fetchone()
        if not r:
            return None
        return {
            "componentId": str(r["component_id"]),
            "name": str(r["name"]),
            "description": str(r["description"]),
            "icon": str(r["icon"]),
            "latestVersion": int(r["latest_version"]),
            "createTime": _fmt_ts(r["created_at"]),
            "updateTime": _fmt_ts(r["updated_at"]),
        }

    def rename_component(self, component_id: str, new_name: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE offline_components SET name = ?, updated_at = ? WHERE component_id = ?",
                (new_name.strip(), time.time(), component_id),
            )
        return cur.rowcount > 0

    def delete_component(self, component_id: str) -> bool:
        with self._connect() as conn:
            conn.execute("DELETE FROM offline_processes WHERE robot_id = ?", (component_id,))
            conn.execute("DELETE FROM offline_component_versions WHERE component_id = ?", (component_id,))
            conn.execute("DELETE FROM offline_component_uses WHERE component_id = ?", (component_id,))
            cur = conn.execute("DELETE FROM offline_components WHERE component_id = ?", (component_id,))
        return cur.rowcount > 0

    def publish_component_version(self, payload: dict[str, Any]) -> int:
        cid = str(payload.get("componentId") or "")
        comp = self.get_component(cid)
        if not comp:
            raise FileNotFoundError(f"Component '{cid}' not found.")
        next_v = int(comp["latestVersion"]) + 1
        snap = {"processes": self.list_processes(cid), "params": self.list_params(cid)}
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO offline_component_versions (version_id, component_id, version, introduction, update_log, snapshot_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    f"cv_{uuid.uuid4().hex[:10]}",
                    cid,
                    next_v,
                    str(payload.get("introduction") or ""),
                    str(payload.get("updateLog") or ""),
                    json.dumps(snap, ensure_ascii=False),
                    now,
                ),
            )
            conn.execute(
                "UPDATE offline_components SET latest_version = ?, updated_at = ? WHERE component_id = ?",
                (next_v, now, cid),
            )
        return next_v

    def upsert_component_use(self, robot_id: str, component_id: str, version: int = 1, blocked: int = 0) -> bool:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO offline_component_uses (robot_id, component_id, component_version, blocked, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(robot_id, component_id) DO UPDATE SET
                    component_version = excluded.component_version,
                    blocked = excluded.blocked,
                    updated_at = excluded.updated_at
                """,
                (robot_id, component_id, int(version), int(blocked), time.time()),
            )
        return True

    def delete_component_use(self, robot_id: str, component_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM offline_component_uses WHERE robot_id = ? AND component_id = ?",
                (robot_id, component_id),
            )
        return cur.rowcount > 0

    def list_component_uses(self, robot_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT u.*, c.name, c.icon, c.latest_version
                FROM offline_component_uses u
                JOIN offline_components c ON u.component_id = c.component_id
                WHERE u.robot_id = ? AND u.blocked = 0
                """,
                (robot_id,),
            ).fetchall()
        return [
            {
                "componentId": str(r["component_id"]),
                "name": str(r["name"]),
                "icon": str(r["icon"]),
                "version": int(r["component_version"]),
                "latestVersion": int(r["latest_version"]),
            }
            for r in rows
        ]

    # ------------------------------------------------------------------
    # 11. Execution Records & Logs
    # ------------------------------------------------------------------

    def save_record(self, payload: dict[str, Any]) -> str:
        eid = str(payload.get("executeId") or "") or f"exec_{uuid.uuid4().hex[:12]}"
        robot_id = str(payload.get("robotId") or "")
        proj = self.get_project(robot_id)
        robot_name = str(payload.get("robotName") or (proj["name"] if proj else robot_id))
        result = str(payload.get("result") or "robotExecute")
        now = time.time()
        end_time = None if result == "robotExecute" else now
        with self._connect() as conn:
            existing = conn.execute("SELECT start_time FROM offline_records WHERE execute_id = ?", (eid,)).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE offline_records SET
                        result = ?, error_reason = ?, execute_log = ?,
                        video_local_path = ?, data_table_path = ?, end_time = ?
                    WHERE execute_id = ?
                    """,
                    (
                        result,
                        str(payload.get("errorReason") or ""),
                        str(payload.get("executeLog") or "[]"),
                        str(payload.get("videoLocalPath") or ""),
                        str(payload.get("dataTablePath") or ""),
                        end_time,
                        eid,
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO offline_records (
                        execute_id, robot_id, robot_name, robot_version, task_execute_id,
                        mode, result, error_reason, execute_log, video_local_path,
                        data_table_path, param_json, start_time, end_time
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        eid,
                        robot_id,
                        robot_name,
                        int(payload.get("robotVersion") or 1),
                        str(payload.get("taskExecuteId") or ""),
                        str(payload.get("mode") or "EDIT_PAGE"),
                        result,
                        str(payload.get("errorReason") or ""),
                        str(payload.get("executeLog") or "[]"),
                        str(payload.get("videoLocalPath") or ""),
                        str(payload.get("dataTablePath") or ""),
                        str(payload.get("paramJson") or ""),
                        now,
                        end_time,
                    ),
                )
        return eid

    def list_records(self, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        body = payload or {}
        sql = "SELECT * FROM offline_records WHERE 1=1"
        vals: list[Any] = []
        if body.get("robotId"):
            sql += " AND robot_id = ?"
            vals.append(str(body["robotId"]))
        if body.get("robotName"):
            sql += " AND robot_name LIKE ?"
            vals.append(f"%{body['robotName']}%")
        if body.get("result"):
            sql += " AND result = ?"
            vals.append(str(body["result"]))
        sql += " ORDER BY start_time DESC"
        with self._connect() as conn:
            rows = conn.execute(sql, vals).fetchall()
        records = []
        for r in rows:
            st = float(r["start_time"])
            et = float(r["end_time"]) if r["end_time"] else st
            records.append(
                {
                    "executeId": str(r["execute_id"]),
                    "robotId": str(r["robot_id"]),
                    "robotName": str(r["robot_name"]),
                    "robotVersion": int(r["robot_version"]),
                    "mode": str(r["mode"]),
                    "result": str(r["result"]),
                    "errorReason": str(r["error_reason"]),
                    "videoLocalPath": str(r["video_local_path"]),
                    "dataTablePath": str(r["data_table_path"]),
                    "startTime": _fmt_ts(st),
                    "endTime": _fmt_ts(r["end_time"]),
                    "executeTime": max(0, int(et - st)),
                }
            )
        return {"records": records, "total": len(records)}

    def get_record_log(self, execute_id: str) -> str:
        with self._connect() as conn:
            r = conn.execute("SELECT execute_log FROM offline_records WHERE execute_id = ?", (execute_id,)).fetchone()
        return str(r["execute_log"]) if r else "[]"

    def delete_records(self, record_ids: list[str]) -> int:
        if not record_ids:
            return 0
        with self._connect() as conn:
            placeholders = ",".join("?" for _ in record_ids)
            cur = conn.execute(f"DELETE FROM offline_records WHERE execute_id IN ({placeholders})", record_ids)
        return cur.rowcount

    # ------------------------------------------------------------------
    # 12. Local Trigger Tasks
    # ------------------------------------------------------------------

    def list_triggers(self, keyword: str = "") -> dict[str, Any]:
        sql = "SELECT * FROM offline_triggers"
        vals: list[Any] = []
        if keyword.strip():
            sql += " WHERE name LIKE ?"
            vals.append(f"%{keyword.strip()}%")
        sql += " ORDER BY updated_at DESC"
        with self._connect() as conn:
            rows = conn.execute(sql, vals).fetchall()
        records = []
        for r in rows:
            data = json.loads(r["payload_json"] or "{}")
            data.update(
                {
                    "taskId": str(r["task_id"]),
                    "name": str(r["name"]),
                    "taskType": str(r["task_type"]),
                    "enable": int(r["enable"]),
                    "createTime": _fmt_ts(r["created_at"]),
                    "updateTime": _fmt_ts(r["updated_at"]),
                }
            )
            records.append(data)
        return {"records": records, "total": len(records)}

    def get_trigger(self, task_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            r = conn.execute("SELECT * FROM offline_triggers WHERE task_id = ?", (task_id,)).fetchone()
        if not r:
            return None
        data = json.loads(r["payload_json"] or "{}")
        data.update({"taskId": str(r["task_id"]), "name": str(r["name"]), "enable": int(r["enable"])})
        return data

    def upsert_trigger(self, payload: dict[str, Any]) -> dict[str, Any]:
        tid = str(payload.get("taskId") or "") or f"trig_{uuid.uuid4().hex[:10]}"
        name = str(payload.get("name") or f"本地计划任务_{tid[-4:]}")
        task_type = str(payload.get("taskType") or "schedule")
        enable = int(payload.get("enable") if payload.get("enable") is not None else 1)
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO offline_triggers (task_id, name, task_type, enable, payload_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(task_id) DO UPDATE SET
                    name = excluded.name,
                    task_type = excluded.task_type,
                    enable = excluded.enable,
                    payload_json = excluded.payload_json,
                    updated_at = excluded.updated_at
                """,
                (tid, name, task_type, enable, json.dumps(payload, ensure_ascii=False), now, now),
            )
        return {"taskId": tid, "name": name, "enable": enable}

    def delete_trigger(self, task_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM offline_triggers WHERE task_id = ?", (task_id,))
        return cur.rowcount > 0

    def enable_trigger(self, task_id: str, enable: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE offline_triggers SET enable = ?, updated_at = ? WHERE task_id = ?",
                (int(enable), time.time(), task_id),
            )
        return cur.rowcount > 0

    def is_trigger_name_copy(self, name: str) -> bool:
        with self._connect() as conn:
            r = conn.execute("SELECT 1 FROM offline_triggers WHERE name = ?", (name.strip(),)).fetchone()
        return r is not None

    # ------------------------------------------------------------------
    # 13A. Execution Record Overview Stats (robot-record/detail/overview)
    # ------------------------------------------------------------------

    def get_record_overview(self, robot_id: str, version: int | None = None, deadline: str = "") -> list[dict[str, Any]]:
        sql = "SELECT result, start_time, end_time FROM offline_records WHERE robot_id = ?"
        vals: list[Any] = [robot_id]
        if version:
            sql += " AND robot_version = ?"
            vals.append(int(version))
        if deadline:
            try:
                dt = datetime.datetime.strptime(deadline[:10], "%Y-%m-%d") + datetime.timedelta(days=1)
                sql += " AND start_time < ?"
                vals.append(dt.timestamp())
            except ValueError:
                pass
        with self._connect() as conn:
            rows = conn.execute(sql, vals).fetchall()
        total = len(rows)
        success = sum(1 for r in rows if str(r["result"]) == "robotSuccess")
        total_secs = sum(
            max(0, int((float(r["end_time"]) if r["end_time"] else float(r["start_time"])) - float(r["start_time"])))
            for r in rows
        )
        rate = round((success / total) * 100, 1) if total > 0 else 0.0
        return [
            {"name": "累计执行次数", "num": total, "unit": "次"},
            {"name": "执行成功次数", "num": success, "unit": "次"},
            {"name": "执行成功率", "num": rate, "unit": "%"},
            {"name": "累计执行时长", "num": total_secs, "unit": "秒"},
        ]

    # ------------------------------------------------------------------
    # 13B. Component Block / Edit Detail
    # ------------------------------------------------------------------

    def set_component_block(self, robot_id: str, component_id: str, blocked: bool) -> bool:
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT component_version FROM offline_component_uses WHERE robot_id = ? AND component_id = ?",
                (robot_id, component_id),
            ).fetchone()
            ver = int(existing["component_version"]) if existing else 1
            conn.execute(
                """
                INSERT INTO offline_component_uses (robot_id, component_id, component_version, blocked, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(robot_id, component_id) DO UPDATE SET blocked = excluded.blocked, updated_at = excluded.updated_at
                """,
                (robot_id, component_id, ver, 1 if blocked else 0, time.time()),
            )
        return True

    def get_edit_component_detail(self, robot_id: str, component_id: str) -> dict[str, Any]:
        comp = self.get_component(component_id) or {"componentId": component_id, "name": component_id, "latestVersion": 1}
        params = self.list_params(component_id)
        return {
            **comp,
            "robotId": robot_id,
            "inputList": [p for p in params if int(p.get("varDirection", 0)) == 0],
            "outputList": [p for p in params if int(p.get("varDirection", 0)) == 1],
        }

    # ------------------------------------------------------------------
    # 13C. AI Smart Components (local SQLite persistence)
    # ------------------------------------------------------------------

    def save_smart_component(self, payload: dict[str, Any]) -> dict[str, Any]:
        robot_id = str(payload.get("robotId") or "")
        smart_id = str(payload.get("smartId") or "") or f"smart_{uuid.uuid4().hex[:10]}"
        name = str(payload.get("name") or payload.get("title") or f"智能组件_{smart_id[-4:]}")
        smart_type = str(payload.get("smartType") or "code")
        now = time.time()
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT latest_version, detail_json FROM offline_smart_components WHERE smart_id = ?",
                (smart_id,),
            ).fetchone()
            if existing:
                old_detail = json.loads(existing["detail_json"] or "{}")
                next_v = int(existing["latest_version"]) + 1
                vlist = list(old_detail.get("versionList") or [])
            else:
                old_detail = {}
                next_v = 1
                vlist = []
            vlist.append(
                {
                    "version": next_v,
                    "smartCode": str(payload.get("smartCode") or payload.get("code") or ""),
                    "smartType": smart_type,
                    "updateTime": _fmt_ts(now),
                }
            )
            detail = {
                **old_detail,
                **payload,
                "smartId": smart_id,
                "robotId": robot_id,
                "name": name,
                "version": next_v,
                "versionList": vlist,
            }
            conn.execute(
                """
                INSERT INTO offline_smart_components (smart_id, robot_id, name, smart_type, latest_version, detail_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(smart_id) DO UPDATE SET
                    name = excluded.name,
                    smart_type = excluded.smart_type,
                    latest_version = excluded.latest_version,
                    detail_json = excluded.detail_json,
                    updated_at = excluded.updated_at
                """,
                (smart_id, robot_id, name, smart_type, next_v, json.dumps(detail, ensure_ascii=False), now),
            )
        return {"smartId": smart_id, "version": next_v}

    def get_smart_component(self, robot_id: str, smart_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            r = conn.execute(
                "SELECT detail_json FROM offline_smart_components WHERE smart_id = ?",
                (smart_id,),
            ).fetchone()
        if not r:
            return {"smartId": smart_id, "robotId": robot_id, "detail": {"versionList": []}}
        detail = json.loads(r["detail_json"] or "{}")
        return {**detail, "detail": detail}

    # ------------------------------------------------------------------
    # 13D. Local Task Mail Accounts (IMAP / POP3)
    # ------------------------------------------------------------------

    def list_task_mails(self) -> dict[str, Any]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM offline_task_mails ORDER BY created_at DESC").fetchall()
        records = [
            {
                "resourceId": str(r["resource_id"]),
                "emailService": str(r["email_service"]),
                "emailProtocol": str(r["email_protocol"]),
                "emailServiceAddress": str(r["email_service_address"]),
                "port": str(r["port"]),
                "enableSSL": bool(r["enable_ssl"]),
                "emailAccount": str(r["email_account"]),
                "authorizationCode": str(r["authorization_code"]),
                "createTime": _fmt_ts(r["created_at"]),
            }
            for r in rows
        ]
        return {"records": records, "total": len(records)}

    def save_task_mail(self, payload: dict[str, Any]) -> dict[str, Any]:
        rid = str(payload.get("resourceId") or "") or f"mail_{uuid.uuid4().hex[:10]}"
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO offline_task_mails (
                    resource_id, email_service, email_protocol, email_service_address,
                    port, enable_ssl, email_account, authorization_code, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(resource_id) DO UPDATE SET
                    email_service = excluded.email_service,
                    email_protocol = excluded.email_protocol,
                    email_service_address = excluded.email_service_address,
                    port = excluded.port,
                    enable_ssl = excluded.enable_ssl,
                    email_account = excluded.email_account,
                    authorization_code = excluded.authorization_code
                """,
                (
                    rid,
                    str(payload.get("emailService") or ""),
                    str(payload.get("emailProtocol") or "IMAP").upper(),
                    str(payload.get("emailServiceAddress") or ""),
                    str(payload.get("port") or "993"),
                    1 if payload.get("enableSSL", True) else 0,
                    str(payload.get("emailAccount") or ""),
                    str(payload.get("authorizationCode") or ""),
                    now,
                ),
            )
        return {"resourceId": rid}

    def delete_task_mail(self, resource_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM offline_task_mails WHERE resource_id = ?", (resource_id,))
        return cur.rowcount > 0

    @staticmethod
    def test_task_mail_connection(payload: dict[str, Any]) -> dict[str, Any]:
        host = str(payload.get("emailServiceAddress") or "").strip()
        port = int(payload.get("port") or 993)
        proto = str(payload.get("emailProtocol") or "IMAP").upper()
        use_ssl = bool(payload.get("enableSSL", True))
        account = str(payload.get("emailAccount") or "").strip()
        auth = str(payload.get("authorizationCode") or "")
        if not host or not account:
            return {"connected": False, "message": "缺少邮箱服务器地址或账号"}
        try:
            if proto == "POP3":
                client = poplib.POP3_SSL(host, port, timeout=10) if use_ssl else poplib.POP3(host, port, timeout=10)
                client.user(account)
                client.pass_(auth)
                client.quit()
            else:
                client = imaplib.IMAP4_SSL(host, port, timeout=10) if use_ssl else imaplib.IMAP4(host, port, timeout=10)
                client.login(account, auth)
                client.logout()
            return {"connected": True, "message": "邮箱连接测试成功"}
        except Exception as exc:
            return {"connected": False, "message": f"连接失败: {exc}"}

    # ------------------------------------------------------------------
    # 13E. Local Cross-Project Shared Variables & Shared Files
    # ------------------------------------------------------------------

    def list_shared_vars(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM offline_shared_vars ORDER BY var_id ASC").fetchall()
        return [
            {
                "id": int(r["var_id"]),
                "sharedVarName": str(r["shared_var_name"]),
                "sharedVarType": str(r["shared_var_type"]),
                "sharedVarValue": str(r["shared_var_value"]),
                "subVarList": json.loads(r["sub_var_json"] or "[]"),
            }
            for r in rows
        ]

    def upsert_shared_var(self, payload: dict[str, Any]) -> dict[str, Any]:
        name = str(payload.get("sharedVarName") or "").strip()
        if not name:
            raise ValueError("sharedVarName is required")
        vtype = str(payload.get("sharedVarType") or "Str")
        vval = str(payload.get("sharedVarValue") or "")
        sub = json.dumps(payload.get("subVarList") or [], ensure_ascii=False)
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO offline_shared_vars (shared_var_name, shared_var_type, shared_var_value, sub_var_json, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(shared_var_name) DO UPDATE SET
                    shared_var_type = excluded.shared_var_type,
                    shared_var_value = excluded.shared_var_value,
                    sub_var_json = excluded.sub_var_json,
                    updated_at = excluded.updated_at
                """,
                (name, vtype, vval, sub, now),
            )
            r = conn.execute("SELECT var_id FROM offline_shared_vars WHERE shared_var_name = ?", (name,)).fetchone()
        return {"id": int(r["var_id"]), "sharedVarName": name}

    def delete_shared_var(self, var_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM offline_shared_vars WHERE var_id = ?", (int(var_id),))
        return cur.rowcount > 0

    def list_shared_files(self, keyword: str = "") -> dict[str, Any]:
        sql = "SELECT * FROM offline_shared_files"
        vals: list[Any] = []
        if keyword.strip():
            sql += " WHERE file_name LIKE ?"
            vals.append(f"%{keyword.strip()}%")
        sql += " ORDER BY created_at DESC"
        with self._connect() as conn:
            rows = conn.execute(sql, vals).fetchall()
        records = [
            {
                "fileId": str(r["file_id"]),
                "fileName": str(r["file_name"]),
                "filePath": str(r["file_path"]),
                "size": int(r["size_bytes"]),
                "createTime": _fmt_ts(r["created_at"]),
            }
            for r in rows
        ]
        return {"records": records, "total": len(records)}

    def register_shared_file(self, file_id: str, file_name: str, file_path: str, size_bytes: int = 0) -> dict[str, Any]:
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO offline_shared_files (file_id, file_name, file_path, size_bytes, created_at) VALUES (?, ?, ?, ?, ?)",
                (file_id, file_name, file_path, int(size_bytes), time.time()),
            )
        return {"fileId": file_id, "fileName": file_name, "filePath": file_path}

    def delete_shared_file(self, file_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM offline_shared_files WHERE file_id = ?", (file_id,))
        return cur.rowcount > 0

    # ------------------------------------------------------------------
    # 13F. Trigger Helper: Cron Matcher & Future Execution Times
    # ------------------------------------------------------------------

    @staticmethod
    def _match_cron_field(expr: str, value: int) -> bool:
        expr = expr.strip()
        if expr in ("*", "?"):
            return True
        for part in expr.split(","):
            if "/" in part:
                base, step_s = part.split("/", 1)
                step = max(1, int(step_s))
                if base in ("*", "?"):
                    if value % step == 0:
                        return True
                elif "-" in base:
                    lo, hi = (int(x) for x in base.split("-", 1))
                    if lo <= value <= hi and (value - lo) % step == 0:
                        return True
                elif value >= int(base) and (value - int(base)) % step == 0:
                    return True
            elif "-" in part:
                lo, hi = (int(x) for x in part.split("-", 1))
                if lo <= value <= hi:
                    return True
            else:
                if int(part) == value:
                    return True
        return False

    @classmethod
    def match_cron_expression(cls, cron_expr: str, dt: datetime.datetime) -> bool:
        parts = cron_expr.strip().split()
        if len(parts) == 6:
            # sec min hour day month dow -> ignore sec for minute-level match
            _, m, h, dom, mon, dow = parts
        elif len(parts) == 5:
            m, h, dom, mon, dow = parts
        else:
            return False
        # Python weekday: Mon=0..Sun=6; cron: Sun=0/7, Mon=1..Sat=6
        cron_dow = (dt.weekday() + 1) % 7
        try:
            return (
                cls._match_cron_field(m, dt.minute)
                and cls._match_cron_field(h, dt.hour)
                and cls._match_cron_field(dom, dt.day)
                and cls._match_cron_field(mon, dt.month)
                and (cls._match_cron_field(dow, cron_dow) or (cron_dow == 0 and cls._match_cron_field(dow, 7)))
            )
        except ValueError:
            return False

    @classmethod
    def compute_future_cron_times(cls, cron_expr: str, count: int = 5) -> list[str]:
        results: list[str] = []
        now = datetime.datetime.now().replace(second=0, microsecond=0) + datetime.timedelta(minutes=1)
        # Scan up to 14 days (20160 minutes)
        for offset in range(20160):
            cand = now + datetime.timedelta(minutes=offset)
            if cls.match_cron_expression(cron_expr, cand):
                results.append(cand.strftime("%Y-%m-%d %H:%M:%S"))
                if len(results) >= count:
                    break
        return results

    def mark_trigger_fired(self, task_id: str, fired_at: float) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE offline_triggers SET last_fired_at = ? WHERE task_id = ?", (fired_at, task_id))

    def list_enabled_triggers_raw(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM offline_triggers WHERE enable = 1").fetchall()
        out = []
        for r in rows:
            data = json.loads(r["payload_json"] or "{}")
            data.update(
                {
                    "taskId": str(r["task_id"]),
                    "name": str(r["name"]),
                    "taskType": str(r["task_type"]),
                    "lastFiredAt": float(r["last_fired_at"] or 0),
                }
            )
            out.append(data)
        return out

    # ------------------------------------------------------------------
    # 13. Export Offline Designer Project as Runnable Flow Dir (for EXE Packager)
    # ------------------------------------------------------------------

    def materialize_flow_dir(self, robot_id: str, target_dir: Path) -> Path:
        proj = self.get_project(robot_id)
        if not proj:
            raise FileNotFoundError(f"Offline project '{robot_id}' not found.")
        target_dir.mkdir(parents=True, exist_ok=True)
        processes = self.list_processes(robot_id)
        modules = self.list_modules(robot_id)
        globals_list = self.list_globals(robot_id)
        params_list = self.list_params(robot_id)
        requires_list = self.list_requires(robot_id)

        meta = {
            "flow_id": robot_id,
            "name": proj["name"],
            "description": proj.get("description", ""),
            "version": proj.get("version", 1),
            "source": "offline_designer",
            "processes": [
                {"processId": p["processId"], "name": p["name"], "nodeCount": len(p.get("nodes", []))}
                for p in processes
            ],
            "globals": globals_list,
            "params": params_list,
            "requires": requires_list,
        }
        (target_dir / "project_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        (target_dir / "processes.json").write_text(json.dumps(processes, ensure_ascii=False, indent=2), encoding="utf-8")

        # Export picked UI/Web elements so standalone EXEs can resolve type='element' params
        elements_map: dict[str, Any] = {}
        try:
            with self._connect() as conn:
                erows = conn.execute(
                    "SELECT element_id, name, element_type, element_data FROM offline_elements WHERE robot_id = ?",
                    (robot_id,),
                ).fetchall()
            for er in erows:
                raw_ed = str(er["element_data"] or "{}")
                try:
                    parsed_ed = json.loads(raw_ed)
                except Exception:
                    parsed_ed = raw_ed
                elements_map[str(er["element_id"])] = {
                    "id": str(er["element_id"]),
                    "name": str(er["name"] or ""),
                    "type": str(er["element_type"] or "common"),
                    "elementData": parsed_ed,
                }
        except Exception:
            pass
        (target_dir / "elements.json").write_text(
            json.dumps(elements_map, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        # Pre-resolve every atomic_key referenced in processes so standalone EXEs
        # execute immediately without needing engine/components source directories
        atomic_map: dict[str, dict[str, str]] = {}
        try:
            from astronverse.local_mcp.catalog import AtomicCatalogBuilder

            export_catalog = AtomicCatalogBuilder().build()
            for proc in processes:
                for node in proc.get("nodes") or []:
                    if not isinstance(node, dict):
                        continue
                    akey = str(node.get("key") or node.get("atomic_id") or "").strip()
                    if not akey or akey in atomic_map:
                        continue
                    spec = export_catalog.get(akey)
                    if spec is not None:
                        atomic_map[akey] = {
                            "module_path": spec.module_path,
                            "class_name": spec.class_name,
                            "method": spec.method,
                            "title": spec.title,
                        }
        except Exception:
            pass
        (target_dir / "atomic_map.json").write_text(
            json.dumps(atomic_map, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        if modules:
            mod_dir = target_dir / "modules"
            mod_dir.mkdir(exist_ok=True)
            for m in modules:
                safe_mod = re.sub(r"[^A-Za-z0-9_]+", "_", m["name"]) or m["moduleId"]
                (mod_dir / f"{safe_mod}.py").write_text(m.get("moduleContent", ""), encoding="utf-8")

        main_py = (
            '"""Auto-exported AstronRPA Offline Standalone Flow (real node executor)."""\n'
            "import enum\n"
            "import importlib\n"
            "import inspect\n"
            "import json\n"
            "import sys\n"
            "import time\n"
            "import typing\n"
            "from pathlib import Path\n\n"
            "def _extract_input_value(param, variables, elements=None):\n"
            "    elements = elements or {}\n"
            "    val = param.get('value')\n"
            "    if isinstance(val, list) and val:\n"
            "        if len(val) == 1 and isinstance(val[0], dict):\n"
            "            item = val[0]\n"
            "            itype = str(item.get('type') or '').lower()\n"
            "            raw = item.get('data') if 'data' in item else item.get('value')\n"
            "            if itype in {'var', 'p_var', 'g_var'} and isinstance(raw, str) and raw in variables:\n"
            "                return variables[raw]\n"
            "            if itype == 'element' and isinstance(raw, str) and raw in elements:\n"
            "                return elements[raw].get('elementData', elements[raw])\n"
            "            if itype == 'python' and isinstance(raw, str):\n"
            "                try:\n"
            "                    return eval(raw, {'__builtins__': {'int': int, 'float': float, 'str': str, 'bool': bool, 'len': len, 'list': list, 'dict': dict, 'range': range}}, dict(variables))\n"
            "                except Exception:\n"
            "                    return raw\n"
            "            return raw\n"
            "        parts = []\n"
            "        for item in val:\n"
            "            if isinstance(item, dict):\n"
            "                itype = str(item.get('type') or '').lower()\n"
            "                raw = item.get('data') if 'data' in item else item.get('value', '')\n"
            "                if itype in {'var', 'p_var', 'g_var'} and isinstance(raw, str) and raw in variables:\n"
            "                    parts.append(str(variables[raw]))\n"
            "                elif itype == 'element' and isinstance(raw, str) and raw in elements:\n"
            "                    parts.append(str(elements[raw].get('elementData', elements[raw])))\n"
            "                else:\n"
            "                    parts.append(str(raw))\n"
            "            else:\n"
            "                parts.append(str(item))\n"
            "        return ''.join(parts)\n"
            "    return val\n\n"
            "def _coerce_kwargs_for_callable(fn, kwargs):\n"
            "    try:\n"
            "        target = inspect.unwrap(fn)\n"
            "        sig = inspect.signature(target)\n"
            "        try:\n"
            "            hints = typing.get_type_hints(target)\n"
            "        except Exception:\n"
            "            hints = {}\n"
            "    except Exception:\n"
            "        return kwargs\n"
            "    coerced = {}\n"
            "    accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())\n"
            "    for k, v in kwargs.items():\n"
            "        if not accepts_var_kw and k not in sig.parameters:\n"
            "            continue\n"
            "        ann = hints.get(k)\n"
            "        if ann is not None and v is not None:\n"
            "            try:\n"
            "                if isinstance(ann, type) and issubclass(ann, enum.Enum) and not isinstance(v, ann):\n"
            "                    try:\n"
            "                        v = ann(v)\n"
            "                    except Exception:\n"
            "                        for member in ann:\n"
            "                            if str(member.value).lower() == str(v).lower() or member.name.lower() == str(v).lower():\n"
            "                                v = member\n"
            "                                break\n"
            "                elif ann is bool and isinstance(v, str):\n"
            "                    v = v.strip().lower() in {'1', 'true', 'yes', 'on'}\n"
            "                elif ann is int and isinstance(v, str) and v.strip():\n"
            "                    v = int(float(v.strip()))\n"
            "                elif ann is float and isinstance(v, str) and v.strip():\n"
            "                    v = float(v.strip())\n"
            "            except Exception:\n"
            "                pass\n"
            "        coerced[k] = v\n"
            "    return coerced\n\n"
            "_CATALOG_CACHE = None\n"
            "_ATOMIC_MAP_CACHE = None\n\n"
            "def _load_atomic_map(root):\n"
            "    global _ATOMIC_MAP_CACHE\n"
            "    if _ATOMIC_MAP_CACHE is not None:\n"
            "        return _ATOMIC_MAP_CACHE\n"
            "    am_file = root / 'atomic_map.json'\n"
            "    if am_file.is_file():\n"
            "        try:\n"
            "            _ATOMIC_MAP_CACHE = json.loads(am_file.read_text(encoding='utf-8'))\n"
            "            return _ATOMIC_MAP_CACHE\n"
            "        except Exception:\n"
            "            pass\n"
            "    _ATOMIC_MAP_CACHE = {}\n"
            "    return _ATOMIC_MAP_CACHE\n\n"
            "def _resolve_atomic_callable(atomic_key, root=None):\n"
            "    global _CATALOG_CACHE\n"
            "    if root is not None:\n"
            "        amap = _load_atomic_map(root)\n"
            "        entry = amap.get(atomic_key)\n"
            "        if isinstance(entry, dict) and entry.get('module_path'):\n"
            "            mod = importlib.import_module(entry['module_path'])\n"
            "            cls = getattr(mod, entry['class_name'])\n"
            "            return getattr(cls, entry['method'])\n"
            "    from astronverse.local_mcp.catalog import AtomicCatalogBuilder\n"
            "    if _CATALOG_CACHE is None:\n"
            "        _CATALOG_CACHE = AtomicCatalogBuilder().build()\n"
            "    spec = _CATALOG_CACHE.get(atomic_key)\n"
            "    if spec is None:\n"
            "        return None\n"
            "    mod = importlib.import_module(spec.module_path)\n"
            "    cls = getattr(mod, spec.class_name)\n"
            "    return getattr(cls, spec.method)\n\n"
            "def _emit_log(level, msg, step=None, atomic=None):\n"
            "    hook = globals().get('_astron_log_hook')\n"
            "    if callable(hook):\n"
            "        try:\n"
            "            hook(level, msg, step=step, atomic=atomic)\n"
            "            return\n"
            "        except Exception:\n"
            "            pass\n"
            "    print(f'[{level}] {msg}', flush=True)\n\n"
            "def run_flow(init_params=None, step_hook=None):\n"
            "    root = Path(__file__).resolve().parent\n"
            "    mod_dir = root / 'modules'\n"
            "    if mod_dir.is_dir() and str(mod_dir) not in sys.path:\n"
            "        sys.path.insert(0, str(mod_dir))\n"
            "    meta_file = root / 'project_meta.json'\n"
            "    meta = json.loads(meta_file.read_text(encoding='utf-8')) if meta_file.is_file() else {}\n"
            "    procs_file = root / 'processes.json'\n"
            "    procs = json.loads(procs_file.read_text(encoding='utf-8')) if procs_file.is_file() else []\n"
            "    elems_file = root / 'elements.json'\n"
            "    elements = json.loads(elems_file.read_text(encoding='utf-8')) if elems_file.is_file() else {}\n"
            "    stop_ev = globals().get('_astron_stop_event')\n"
            "    pause_ev = globals().get('_astron_pause_event')\n"
            "    variables = {}\n"
            "    for g in meta.get('globals') or []:\n"
            "        gname = g.get('varName') or g.get('name')\n"
            "        if gname:\n"
            "            variables[gname] = g.get('varValue', g.get('value'))\n"
            "    for p in meta.get('params') or []:\n"
            "        pname = p.get('varName') or p.get('name')\n"
            "        if pname:\n"
            "            variables[pname] = p.get('varValue', p.get('defaultValue'))\n"
            "    if isinstance(init_params, dict):\n"
            "        variables.update(init_params)\n"
            "    active_nodes = []\n"
            "    for proc in procs:\n"
            "        for node in proc.get('nodes') or []:\n"
            "            if isinstance(node, dict) and not node.get('disabled'):\n"
            "                active_nodes.append((proc.get('name', '主流程'), node))\n"
            "    total_steps = len(active_nodes)\n"
            "    _emit_log('INFO', f\"开始执行流程「{meta.get('name', root.name)}」，共 {total_steps} 个步骤\")\n"
            "    executed_steps = []\n"
            "    for idx, (proc_name, node) in enumerate(active_nodes, start=1):\n"
            "        if stop_ev is not None and stop_ev.is_set():\n"
            "            _emit_log('WARN', '收到停止指令，已终止执行')\n"
            "            break\n"
            "        if pause_ev is not None and not pause_ev.is_set():\n"
            "            _emit_log('INFO', '流程已暂停，等待继续...')\n"
            "            while not pause_ev.is_set():\n"
            "                if stop_ev is not None and stop_ev.is_set():\n"
            "                    break\n"
            "                time.sleep(0.2)\n"
            "            if stop_ev is not None and stop_ev.is_set():\n"
            "                _emit_log('WARN', '收到停止指令，已终止执行')\n"
            "                break\n"
            "        atomic_key = str(node.get('key') or node.get('atomic_id') or '').strip()\n"
            "        step_title = str(node.get('alias') or node.get('title') or atomic_key or f'步骤 {idx}')\n"
            "        if callable(step_hook):\n"
            "            try:\n"
            "                step_hook(f'step_{idx}', step_title, idx, total_steps)\n"
            "            except TypeError:\n"
            "                step_hook(f'step_{idx}', atomic_key)\n"
            "        if not atomic_key:\n"
            "            continue\n"
            "        kwargs = {}\n"
            "        if isinstance(node.get('inputs'), dict):\n"
            "            kwargs.update(node['inputs'])\n"
            "        for list_key in ('inputList', 'advanced', 'exception'):\n"
            "            for param in node.get(list_key) or []:\n"
            "                if not isinstance(param, dict) or not param.get('show', True):\n"
            "                    continue\n"
            "                pkey = str(param.get('name') or param.get('key') or '').strip()\n"
            "                if pkey and not pkey.startswith('__'):\n"
            "                    kwargs[pkey] = _extract_input_value(param, variables, elements)\n"
            "        _emit_log('INFO', f'[{idx}/{total_steps}] 正在执行: {step_title} ({atomic_key})', step=f'step_{idx}', atomic=atomic_key)\n"
            "        # Built-in lightweight handling for Code.* / Script.* nodes\n"
            "        if atomic_key.startswith('Code.'):\n"
            "            code_op = atomic_key.split('.', 1)[1].lower()\n"
            "            if code_op in {'comment', 'group', 'groupend', 'ifend', 'forend', 'tryend'}:\n"
            "                continue\n"
            "            if code_op in {'sleep', 'wait'}:\n"
            "                sec = float(kwargs.get('seconds') or kwargs.get('time') or kwargs.get('delay') or 1)\n"
            "                time.sleep(max(0.0, sec))\n"
            "                executed_steps.append({'process': proc_name, 'atomic': atomic_key, 'title': step_title, 'ok': True})\n"
            "                continue\n"
            "            if code_op in {'print', 'log', 'message'}:\n"
            "                _emit_log('INFO', str(kwargs.get('msg') or kwargs.get('content') or kwargs.get('text') or ''), step=f'step_{idx}', atomic=atomic_key)\n"
            "                executed_steps.append({'process': proc_name, 'atomic': atomic_key, 'title': step_title, 'ok': True})\n"
            "                continue\n"
            "            if code_op in {'setvariable', 'assign', 'set_var'}:\n"
            "                vname = kwargs.get('var_name') or kwargs.get('name')\n"
            "                if vname:\n"
            "                    variables[str(vname)] = kwargs.get('value')\n"
            "                executed_steps.append({'process': proc_name, 'atomic': atomic_key, 'title': step_title, 'ok': True})\n"
            "                continue\n"
            "            if code_op in {'python', 'script', 'exec', 'module'}:\n"
            "                code_str = str(kwargs.get('code') or kwargs.get('script') or '')\n"
            "                if code_str:\n"
            "                    exec(code_str, {'__builtins__': __builtins__, 'variables': variables}, variables)\n"
            "                executed_steps.append({'process': proc_name, 'atomic': atomic_key, 'title': step_title, 'ok': True})\n"
            "                continue\n"
            "            continue\n"
            "        if atomic_key == 'Script.module':\n"
            "            mod_name = str(kwargs.get('content') or kwargs.get('module') or '').strip()\n"
            "            if mod_name:\n"
            "                mod_obj = importlib.import_module(mod_name)\n"
            "                if callable(getattr(mod_obj, 'main', None)):\n"
            "                    mod_obj.main(variables)\n"
            "            executed_steps.append({'process': proc_name, 'atomic': atomic_key, 'title': step_title, 'ok': True})\n"
            "            continue\n"
            "        if '.' not in atomic_key:\n"
            "            continue\n"
            "        fn = _resolve_atomic_callable(atomic_key, root=root)\n"
            "        if fn is None:\n"
            "            err_msg = f'未找到原子能力实现: {atomic_key}（请确认运行环境已安装对应组件）'\n"
            "            _emit_log('ERROR', err_msg, step=f'step_{idx}', atomic=atomic_key)\n"
            "            raise RuntimeError(err_msg)\n"
            "        call_kwargs = _coerce_kwargs_for_callable(fn, kwargs)\n"
            "        out = fn(**call_kwargs)\n"
            "        outputs = node.get('outputList') or []\n"
            "        if isinstance(outputs, list) and outputs:\n"
            "            if len(outputs) == 1 and isinstance(outputs[0], dict):\n"
            "                vname = outputs[0].get('value') or outputs[0].get('key')\n"
            "                if isinstance(vname, list) and vname and isinstance(vname[0], dict):\n"
            "                    vname = vname[0].get('value')\n"
            "                if vname:\n"
            "                    variables[str(vname)] = out\n"
            "        elif node.get('output'):\n"
            "            variables[str(node['output'])] = out\n"
            "        executed_steps.append({'process': proc_name, 'atomic': atomic_key, 'title': step_title, 'ok': True})\n"
            "        _emit_log('SUCCESS', f'[{idx}/{total_steps}] 执行完成: {step_title}', step=f'step_{idx}', atomic=atomic_key)\n"
            "    _emit_log('SUCCESS', f'流程执行结束，共完成 {len(executed_steps)}/{total_steps} 个步骤')\n"
            "    return {\n"
            "        'ok': True,\n"
            "        'flow_id': meta.get('flow_id', root.name),\n"
            "        'name': meta.get('name', root.name),\n"
            "        'process_count': len(procs),\n"
            "        'executed_steps': executed_steps,\n"
            "        'variables': variables,\n"
            "        'init_params': init_params or {},\n"
            "    }\n\n"
            "def main(init_params=None):\n"
            "    return run_flow(init_params=init_params)\n\n"
            "if __name__ == '__main__':\n"
            "    print(json.dumps(main(), ensure_ascii=False, default=str))\n"
        )
        (target_dir / "main.py").write_text(main_py, encoding="utf-8")
        return target_dir


def create_offline_designer_router(
    db_path: Path | str,
    catalog: AtomicCatalog | None = None,
    bundle_root: Path | None = None,
) -> APIRouter:
    """Create FastAPI router providing full offline parity with online robot-service."""
    store = OfflineDesignerStore(db_path)
    router = APIRouter()

    # ---- Config & Atoms ----
    @router.get("/config")
    def offline_config() -> dict[str, Any]:
        return {
            "code": "0000",
            "data": {
                "offline_standalone_mode": True,
                "user": OFFLINE_USER_PROFILE,
                "atomic_count": catalog.total_count if catalog is not None else 0,
            },
        }

    @router.get("/atoms/index")
    def offline_atoms_index() -> dict[str, Any]:
        if catalog is None:
            return {"code": "0000", "data": {"components": [], "total": 0}}
        return {
            "code": "0000",
            "data": {"components": catalog.list_components(), "total": catalog.total_count},
        }

    # ---- 1. Projects ----
    @router.post("/projects/list")
    def list_projects(payload: dict[str, Any] | None = None) -> dict[str, Any]:
        body = payload or {}
        kw = str(body.get("name") or body.get("keyword") or "")
        cls_filter = str(body.get("classification") or "")
        records = store.list_projects(keyword=kw, classification=cls_filter)
        return {"code": "0000", "data": {"records": records, "total": len(records)}}

    @router.get("/projects/{robot_id}/detail")
    def project_detail(robot_id: str) -> dict[str, Any]:
        proj = store.get_project(robot_id)
        if not proj:
            raise HTTPException(status_code=404, detail=f"Project '{robot_id}' not found.")
        return {"code": "0000", "data": proj}

    @router.post("/projects/create")
    def create_project(req: OfflineProjectCreateRequest) -> dict[str, Any]:
        proj = store.create_project(
            name=req.name or req.robotName,
            description=req.description,
            classification=req.classification,
        )
        return {"code": "0000", "data": proj}

    @router.post("/projects/copy")
    def copy_project(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            proj = store.copy_project(str(payload.get("robotId") or ""), payload.get("name"))
            return {"code": "0000", "data": proj}
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @router.get("/projects/name-dup")
    def check_project_name_dup(name: str = "", robotId: str = "") -> dict[str, Any]:
        return {"code": "0000", "data": store.check_project_name_dup(name, robotId)}

    @router.post("/projects/classify")
    def classify_project(req: OfflineProjectClassifyRequest) -> dict[str, Any]:
        if not store.set_classification(req.robotId, req.classification):
            raise HTTPException(status_code=404, detail=f"Project '{req.robotId}' not found.")
        return {"code": "0000", "data": True}

    @router.post("/projects/rename")
    def rename_project(req: OfflineProjectRenameRequest) -> dict[str, Any]:
        if not store.rename_project(req.robotId, req.newName):
            raise HTTPException(status_code=404, detail=f"Project '{req.robotId}' not found.")
        return {"code": "0000", "data": True}

    @router.post("/projects/delete")
    def delete_project(req: OfflineProjectDeleteRequest) -> dict[str, Any]:
        if not store.delete_project(req.robotId, permanent=req.permanent):
            raise HTTPException(status_code=404, detail=f"Project '{req.robotId}' not found.")
        return {"code": "0000", "data": True}

    @router.get("/projects/recycle/list")
    def list_recycle() -> dict[str, Any]:
        items = store.list_recycle_bin()
        return {"code": "0000", "data": {"records": items, "total": len(items)}}

    @router.post("/projects/recycle/restore")
    def restore_recycle(req: OfflineProjectDeleteRequest) -> dict[str, Any]:
        if not store.restore_project(req.robotId):
            raise HTTPException(status_code=404, detail=f"Recycled project '{req.robotId}' not found.")
        return {"code": "0000", "data": True}

    @router.post("/projects/recycle/empty")
    def empty_recycle() -> dict[str, Any]:
        removed = store.empty_recycle_bin()
        return {"code": "0000", "data": {"purged": removed}}

    # ---- 2. Processes ----
    @router.get("/projects/{robot_id}/processes")
    def list_processes(robot_id: str) -> dict[str, Any]:
        return {"code": "0000", "data": store.list_processes(robot_id)}

    @router.get("/projects/{robot_id}/process-modules")
    def list_process_modules(robot_id: str) -> dict[str, Any]:
        return {"code": "0000", "data": store.list_process_and_modules(robot_id)}

    @router.post("/projects/{robot_id}/process/save")
    def save_process(robot_id: str, req: OfflineProcessSaveRequest) -> dict[str, Any]:
        try:
            res = store.save_process(robot_id, req.processId, req.name, req.nodes)
            return {"code": "0000", "data": res}
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @router.post("/projects/{robot_id}/process/delete")
    def delete_process(robot_id: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        pid = str(payload.get("processId") or payload.get("resourceId") or "")
        return {"code": "0000", "data": store.delete_process(robot_id, pid)}

    @router.post("/projects/{robot_id}/process/copy")
    def copy_process(robot_id: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        pid = str(payload.get("processId") or "")
        kind = str(payload.get("type") or "process")
        try:
            if kind == "module":
                return {"code": "0000", "data": store.copy_module(robot_id, pid)}
            return {"code": "0000", "data": store.copy_process(robot_id, pid)}
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    # ---- 3. Python Code Modules ----
    @router.post("/modules/list")
    def list_modules(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {"code": "0000", "data": store.list_modules(str(payload.get("robotId") or ""))}

    @router.post("/modules/open")
    def open_module(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {
            "code": "0000",
            "data": store.open_module(str(payload.get("robotId") or ""), str(payload.get("moduleId") or "")),
        }

    @router.post("/modules/create")
    def create_module(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        res = store.create_module(
            str(payload.get("robotId") or ""),
            str(payload.get("moduleName") or payload.get("name") or ""),
            str(payload.get("moduleContent") or ""),
        )
        return {"code": "0000", "data": res}

    @router.post("/modules/save")
    def save_module(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        ok = store.save_module(
            str(payload.get("robotId") or ""),
            str(payload.get("moduleId") or ""),
            str(payload.get("moduleContent") or ""),
        )
        return {"code": "0000", "data": ok}

    @router.post("/modules/rename")
    def rename_module(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        ok = store.rename_module(
            str(payload.get("robotId") or ""),
            str(payload.get("moduleId") or ""),
            str(payload.get("moduleName") or payload.get("name") or ""),
        )
        return {"code": "0000", "data": ok}

    @router.post("/modules/delete")
    def delete_module(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        ok = store.delete_module(str(payload.get("moduleId") or ""), str(payload.get("robotId") or ""))
        return {"code": "0000", "data": ok}

    # ---- 4. Element / CV Groups & Elements + Local Files ----
    @router.post("/groups/create")
    def create_group(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {
            "code": "0000",
            "data": store.create_group(
                str(payload.get("robotId") or ""),
                str(payload.get("groupName") or "默认分组"),
                str(payload.get("elementType") or "common"),
            ),
        }

    @router.post("/groups/rename")
    def rename_group(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {
            "code": "0000",
            "data": store.rename_group(
                str(payload.get("robotId") or ""),
                str(payload.get("groupId") or ""),
                str(payload.get("groupName") or ""),
            ),
        }

    @router.post("/groups/delete")
    def delete_group(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {
            "code": "0000",
            "data": store.delete_group(str(payload.get("robotId") or ""), str(payload.get("groupId") or "")),
        }

    @router.post("/elements/all")
    def list_elements(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {
            "code": "0000",
            "data": store.list_elements_tree(
                str(payload.get("robotId") or ""),
                str(payload.get("elementType") or "common"),
            ),
        }

    @router.post("/elements/detail")
    def element_detail(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {
            "code": "0000",
            "data": store.get_element_detail(str(payload.get("robotId") or ""), str(payload.get("elementId") or "")),
        }

    @router.post("/elements/create")
    def create_element(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {"code": "0000", "data": store.create_element(payload)}

    @router.post("/elements/update")
    def update_element(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {"code": "0000", "data": store.update_element(payload)}

    @router.post("/elements/move")
    def move_element(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {
            "code": "0000",
            "data": store.move_element(
                str(payload.get("robotId") or ""),
                str(payload.get("elementId") or ""),
                str(payload.get("groupId") or ""),
            ),
        }

    @router.post("/elements/delete")
    def delete_element(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {
            "code": "0000",
            "data": store.delete_element(str(payload.get("robotId") or ""), str(payload.get("elementId") or "")),
        }

    @router.post("/elements/copy")
    def copy_element(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            return {
                "code": "0000",
                "data": store.copy_element(str(payload.get("robotId") or ""), str(payload.get("elementId") or "")),
            }
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @router.post("/files/upload")
    async def upload_resource_file(file: UploadFile = File(...)) -> dict[str, Any]:
        content = await file.read()
        file_id = store.save_uploaded_file(file.filename or "upload.bin", content, file.content_type or "")
        return {"code": "0000", "data": file_id}

    @router.get("/files/{file_id}")
    def get_resource_file(file_id: str) -> FileResponse:
        found = store.get_uploaded_file(file_id)
        if not found:
            raise HTTPException(status_code=404, detail=f"File '{file_id}' not found.")
        path, ctype, fname = found
        return FileResponse(path=str(path), media_type=ctype, filename=fname)

    # ---- 5. Global Variables ----
    @router.post("/globals/all")
    def list_globals(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {"code": "0000", "data": store.list_globals(str(payload.get("robotId") or ""))}

    @router.post("/globals/save")
    def save_global(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {"code": "0000", "data": store.save_global(payload)}

    @router.post("/globals/delete")
    def delete_global(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {
            "code": "0000",
            "data": store.delete_global(str(payload.get("robotId") or ""), str(payload.get("globalId") or "")),
        }

    # ---- 6. Config Parameters ----
    @router.post("/params/all")
    def list_params(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {
            "code": "0000",
            "data": store.list_params(
                str(payload.get("robotId") or ""),
                str(payload.get("processId") or ""),
                str(payload.get("moduleId") or ""),
            ),
        }

    @router.post("/params/save")
    def save_param(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {"code": "0000", "data": store.add_param(payload)}

    @router.post("/params/save-user")
    def save_user_params(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        robot_id = str(payload.get("robotId") or "")
        for p in payload.get("paramList") or []:
            if isinstance(p, dict):
                store.add_param({**p, "robotId": robot_id})
        return {"code": "0000", "data": True}

    @router.post("/params/delete")
    def delete_param(id: str = Query(default=""), payload: dict[str, Any] | None = None) -> dict[str, Any]:
        pid = id or str((payload or {}).get("id") or "")
        return {"code": "0000", "data": store.delete_param(pid)}

    # ---- 7. Python Package Requirements ----
    @router.post("/requires/list")
    def list_requires(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {"code": "0000", "data": store.list_requires(str(payload.get("robotId") or ""))}

    @router.post("/requires/upsert")
    def upsert_require(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {
            "code": "0000",
            "data": store.upsert_require(
                str(payload.get("robotId") or ""),
                str(payload.get("packageName") or ""),
                str(payload.get("packageVersion") or ""),
                str(payload.get("mirror") or ""),
            ),
        }

    @router.post("/requires/delete")
    def delete_requires(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {
            "code": "0000",
            "data": store.delete_requires(
                str(payload.get("robotId") or ""),
                [str(x) for x in (payload.get("idList") or [])],
            ),
        }

    # ---- 8. Atom Favorites ----
    @router.get("/atom-likes/list")
    def list_atom_likes() -> dict[str, Any]:
        items = store.list_atom_likes()
        if catalog is not None:
            for item in items:
                meta = catalog.get(item["atomKey"]) if hasattr(catalog, "get") else None
                if isinstance(meta, dict):
                    item["title"] = meta.get("title") or item["atomKey"]
                    item["icon"] = meta.get("icon") or ""
                else:
                    item.setdefault("title", item["atomKey"])
                    item.setdefault("icon", "")
        else:
            for item in items:
                item.setdefault("title", item["atomKey"])
                item.setdefault("icon", "")
        return {"code": "0000", "data": items}

    @router.post("/atom-likes/create")
    def create_atom_like(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {"code": "0000", "data": store.create_atom_like(str(payload.get("atomKey") or ""))}

    @router.post("/atom-likes/cancel")
    def cancel_atom_like(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {"code": "0000", "data": store.cancel_atom_like(str(payload.get("likeId") or ""))}

    # ---- 9. Versions ----
    @router.post("/versions/publish")
    def publish_version(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            return {"code": "0000", "data": store.publish_version(payload)}
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @router.get("/versions/list")
    def list_versions(robotId: str = "") -> dict[str, Any]:
        return {"code": "0000", "data": store.list_versions(robotId)}

    @router.post("/versions/latest")
    def latest_version(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        vers = store.list_versions(str(payload.get("robotId") or ""))
        return {"code": "0000", "data": vers[0] if vers else {}}

    @router.post("/versions/enable")
    def enable_version(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {
            "code": "0000",
            "data": store.enable_version(str(payload.get("robotId") or ""), int(payload.get("version") or 1)),
        }

    @router.post("/versions/recover")
    def recover_version(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {
            "code": "0000",
            "data": store.recover_version(str(payload.get("robotId") or ""), int(payload.get("version") or 1)),
        }

    # ---- 10. Custom Components ----
    @router.post("/components/list")
    def list_components(payload: dict[str, Any] | None = None) -> dict[str, Any]:
        body = payload or {}
        kw = str(body.get("name") or "")
        rid = str(body.get("robotId") or "")
        items = store.list_components(keyword=kw, robot_id=rid)
        return {"code": "0000", "data": {"records": items, "total": len(items)}}

    @router.post("/components/create")
    def create_component(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {
            "code": "0000",
            "data": store.create_component(str(payload.get("componentName") or payload.get("name") or "")),
        }

    @router.get("/components/info")
    def component_info(componentId: str = "") -> dict[str, Any]:
        return {"code": "0000", "data": store.get_component(componentId)}

    @router.post("/components/rename")
    def rename_component(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {
            "code": "0000",
            "data": store.rename_component(
                str(payload.get("componentId") or ""),
                str(payload.get("newName") or payload.get("name") or ""),
            ),
        }

    @router.post("/components/delete")
    def delete_component(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {"code": "0000", "data": store.delete_component(str(payload.get("componentId") or ""))}

    @router.post("/components/version/create")
    def create_component_version(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            return {"code": "0000", "data": store.publish_component_version(payload)}
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @router.post("/components/use/list")
    def list_component_uses(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {"code": "0000", "data": store.list_component_uses(str(payload.get("robotId") or ""))}

    @router.post("/components/use/upsert")
    def upsert_component_use(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {
            "code": "0000",
            "data": store.upsert_component_use(
                str(payload.get("robotId") or ""),
                str(payload.get("componentId") or ""),
                int(payload.get("componentVersion") or 1),
                int(payload.get("blocked") or 0),
            ),
        }

    @router.post("/components/use/delete")
    def delete_component_use(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {
            "code": "0000",
            "data": store.delete_component_use(
                str(payload.get("robotId") or ""),
                str(payload.get("componentId") or ""),
            ),
        }

    # ---- 11. Execution Records & Logs ----
    @router.post("/records/save")
    def save_record(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        eid = store.save_record(payload)
        return {"code": "0000", "data": eid}

    @router.post("/records/list")
    def list_records(payload: dict[str, Any] | None = None) -> dict[str, Any]:
        return {"code": "0000", "data": store.list_records(payload)}

    @router.post("/records/log")
    def record_log(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {"code": "0000", "data": store.get_record_log(str(payload.get("executeId") or ""))}

    @router.post("/records/delete")
    def delete_records(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        ids = [str(x) for x in (payload.get("recordIds") or payload.get("taskExecuteIdList") or [])]
        return {"code": "0000", "data": store.delete_records(ids)}

    # ---- 12. Local Trigger Tasks ----
    @router.post("/triggers/list")
    def list_triggers(payload: dict[str, Any] | None = None) -> dict[str, Any]:
        kw = str((payload or {}).get("name") or "")
        return {"code": "0000", "data": store.list_triggers(keyword=kw)}

    @router.get("/triggers/get")
    def get_trigger(taskId: str = "") -> dict[str, Any]:
        return {"code": "0000", "data": store.get_trigger(taskId)}

    @router.post("/triggers/save")
    def save_trigger(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {"code": "0000", "data": store.upsert_trigger(payload)}

    @router.post("/triggers/delete")
    def delete_trigger(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {"code": "0000", "data": store.delete_trigger(str(payload.get("taskId") or ""))}

    @router.post("/triggers/enable")
    def enable_trigger(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {
            "code": "0000",
            "data": store.enable_trigger(str(payload.get("taskId") or ""), int(payload.get("enable") or 0)),
        }

    @router.get("/triggers/name-dup")
    def trigger_name_dup(name: str = "") -> dict[str, Any]:
        return {"code": "0000", "data": store.is_trigger_name_copy(name)}

    # ---- 13. Export Offline Project to Standalone EXE ----
    @router.post("/projects/{robot_id}/package-exe")
    def package_offline_project_exe(robot_id: str, req: OfflinePackageExeRequest) -> dict[str, Any]:
        proj = store.get_project(robot_id)
        if not proj:
            raise HTTPException(status_code=404, detail=f"Offline project '{robot_id}' not found.")
        root_dir = bundle_root or store.db_path.parent
        staging_dir = root_dir / "exported_flows" / robot_id
        flow_dir = store.materialize_flow_dir(robot_id, staging_dir)
        safe_name = re.sub(r"[\\/:*?\"<>|]+", "_", (req.appName or proj["name"] or robot_id).strip()) or robot_id
        if req.outputDir and req.outputDir.strip():
            base_out = Path(req.outputDir.strip()).expanduser().resolve()
            if req.singleFile:
                out_dir = base_out
            else:
                out_dir = base_out if base_out.name == safe_name else (base_out / safe_name)
        else:
            out_dir = (root_dir / "packages") if req.singleFile else (root_dir / "packages" / safe_name)
        try:
            result = build_standalone_exe_bundle(
                flow_dir=flow_dir,
                output_dir=out_dir,
                app_name=safe_name,
                port=req.port,
                compile_exe=req.compileExe,
                run_as_admin=req.runAsAdmin,
                auto_run=req.autoRun,
                delay_seconds=req.delaySeconds,
                finish_exit=req.finishExit,
                close_ask=req.closeAsk,
                update_url=req.updateUrl,
                include_browser=req.includeBrowser,
                bundle_runtime=req.bundleRuntime,
                single_file=req.singleFile,
                hide_source=req.hideSource,
            )
            return {"code": "0000", "ok": True, "data": result, "package": result}
        except (RuntimeError, ValueError, FileNotFoundError, PermissionError, OSError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"导出失败（{type(exc).__name__}）: {exc}")

    # ---- 14. Execution Record Overview Stats ----
    @router.post("/records/overview")
    def records_overview(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {
            "code": "0000",
            "data": store.get_record_overview(
                str(payload.get("robotId") or ""),
                int(payload["version"]) if payload.get("version") else None,
                str(payload.get("deadline") or ""),
            ),
        }

    # ---- 15. Component Block & Edit Detail ----
    @router.post("/components/block")
    def component_block(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        ok = store.set_component_block(
            str(payload.get("robotId") or ""),
            str(payload.get("componentId") or ""),
            bool(payload.get("blocked", True)),
        )
        return {"code": "0000", "data": ok}

    @router.post("/components/use/edit")
    def component_use_edit(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {
            "code": "0000",
            "data": store.get_edit_component_detail(
                str(payload.get("robotId") or ""),
                str(payload.get("componentId") or ""),
            ),
        }

    # ---- 16. AI Smart Components ----
    @router.post("/smart/save")
    def smart_save(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {"code": "0000", "data": store.save_smart_component(payload)}

    @router.post("/smart/detail/all")
    @router.post("/smart/detail/version")
    def smart_detail(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {
            "code": "0000",
            "data": store.get_smart_component(
                str(payload.get("robotId") or ""),
                str(payload.get("smartId") or ""),
            ),
        }

    # ---- 17. Local Task Mail Accounts (IMAP / POP3) ----
    @router.get("/task-mails/list")
    @router.post("/task-mails/list")
    def task_mails_list() -> dict[str, Any]:
        return {"code": "0000", "data": store.list_task_mails()}

    @router.post("/task-mails/save")
    def task_mails_save(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {"code": "0000", "data": store.save_task_mail(payload)}

    @router.post("/task-mails/delete")
    def task_mails_delete(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {"code": "0000", "data": store.delete_task_mail(str(payload.get("resourceId") or ""))}

    @router.post("/task-mails/connect")
    def task_mails_connect(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        res = store.test_task_mail_connection(payload)
        return {"code": "0000" if res["connected"] else "5001", "message": res["message"], "data": res["connected"]}

    # ---- 18. Local Cross-Project Shared Variables & Shared Files ----
    @router.get("/shared-vars/list")
    def shared_vars_list() -> dict[str, Any]:
        return {"code": "0000", "data": store.list_shared_vars()}

    @router.post("/shared-vars/save")
    def shared_vars_save(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {"code": "0000", "data": store.upsert_shared_var(payload)}

    @router.post("/shared-vars/delete")
    def shared_vars_delete(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {"code": "0000", "data": store.delete_shared_var(int(payload.get("id") or 0))}

    @router.post("/shared-files/list")
    def shared_files_list(payload: dict[str, Any] | None = None) -> dict[str, Any]:
        kw = str((payload or {}).get("fileName") or "")
        return {"code": "0000", "data": store.list_shared_files(keyword=kw)}

    @router.post("/shared-files/upload")
    async def shared_files_upload(file: UploadFile = File(...)) -> dict[str, Any]:
        content = await file.read()
        fid = store.save_uploaded_file(file.filename or "shared.bin", content, file.content_type or "")
        found = store.get_uploaded_file(fid)
        fpath = str(found[0]) if found else ""
        rec = store.register_shared_file(fid, file.filename or "shared.bin", fpath, len(content))
        return {"code": "0000", "data": rec}

    @router.post("/shared-files/delete")
    def shared_files_delete(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {"code": "0000", "data": store.delete_shared_file(str(payload.get("fileId") or ""))}

    # ---- 19. Local Trigger Daemon (Real Background Cron + Manual Run + Future Preview) ----
    def _dispatch_trigger_task(task: dict[str, Any], gateway_port: int | None = None) -> dict[str, Any]:
        port = gateway_port or int(os.environ.get("ASTRON_GATEWAY_PORT") or os.environ.get("RPA_ROUTE_PORT") or "13159")
        robot_id = ""
        robots = task.get("robotInfoList") or task.get("robotList") or []
        if isinstance(robots, list) and robots:
            first = robots[0]
            robot_id = str(first.get("robotId") or "") if isinstance(first, dict) else str(first)
        robot_id = robot_id or str(task.get("robotId") or "")
        if not robot_id:
            return {"dispatched": False, "reason": "no_robot_id"}
        payload_bytes = json.dumps(
            {"project_id": robot_id, "exec_position": "CRONTAB", "hide_log_window": True},
            ensure_ascii=False,
        ).encode("utf-8")
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/scheduler/executor/run",
            data=payload_bytes,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return {"dispatched": True, "status": resp.status, "robotId": robot_id}
        except Exception as exc:
            return {"dispatched": False, "reason": str(exc), "robotId": robot_id}

    @router.post("/triggers/future")
    def triggers_future(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        cron = str(payload.get("cronExpression") or payload.get("frequency_flag") or "")
        if not cron and payload.get("task_id"):
            t = store.get_trigger(str(payload["task_id"]))
            if t:
                cron = str(t.get("cronExpression") or t.get("taskJson", {}).get("cron_expression") or "")
        times = int(payload.get("times") or 5)
        if not cron:
            return {"code": "0000", "data": []}
        return {"code": "0000", "data": store.compute_future_cron_times(cron, count=min(max(times, 1), 20))}

    @router.post("/triggers/run-now")
    def triggers_run_now(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        tid = str(payload.get("task_id") or payload.get("taskId") or "")
        task = store.get_trigger(tid)
        if not task:
            raise HTTPException(status_code=404, detail=f"Trigger '{tid}' not found.")
        res = _dispatch_trigger_task(task)
        store.mark_trigger_fired(tid, time.time())
        return {"code": "0000", "data": res}

    def _trigger_poll_loop() -> None:
        while True:
            time.sleep(15)
            try:
                now_ts = time.time()
                now_dt = datetime.datetime.now().replace(second=0, microsecond=0)
                for task in store.list_enabled_triggers_raw():
                    # Avoid firing twice within the same minute
                    if now_ts - float(task.get("lastFiredAt") or 0) < 55:
                        continue
                    cron = str(
                        task.get("cronExpression")
                        or (task.get("taskJson") or {}).get("cron_expression")
                        or ""
                    ).strip()
                    if cron and store.match_cron_expression(cron, now_dt):
                        store.mark_trigger_fired(task["taskId"], now_ts)
                        _dispatch_trigger_task(task)
            except Exception:
                pass

    db_key = str(store.db_path)
    with _TRIGGER_DAEMON_LOCK:
        if db_key not in _STARTED_TRIGGER_DBS:
            _STARTED_TRIGGER_DBS.add(db_key)
            threading.Thread(target=_trigger_poll_loop, name="astron-offline-trigger-daemon", daemon=True).start()

    return router
