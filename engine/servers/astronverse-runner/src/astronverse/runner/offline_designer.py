"""Zero-Docker SQLite designer compatibility router for offline standalone mode.

Replaces cloud Casdoor + MySQL ``robot-service`` CRUD endpoints when running
AstronRPA in ``offline_standalone_mode: true``, persisting projects, processes,
and canvas node trees inside the single local SQLite database.
"""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any

from astronverse.local_mcp.catalog import AtomicCatalog
from fastapi import APIRouter, HTTPException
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


class OfflineDesignerStore:
    """SQLite persistence for offline designer projects and canvas processes."""

    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path).resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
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
                """
            )
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(offline_projects)").fetchall()}
            if "classification" not in cols:
                conn.execute("ALTER TABLE offline_projects ADD COLUMN classification TEXT NOT NULL DEFAULT '默认分组'")
            if "deleted_at" not in cols:
                conn.execute("ALTER TABLE offline_projects ADD COLUMN deleted_at REAL")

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
        return [
            {
                "robotId": str(r["robot_id"]),
                "robotName": str(r["name"]),
                "name": str(r["name"]),
                "description": str(r["description"]),
                "classification": str(r["classification"] or "默认分组"),
                "version": int(r["version"]),
                "editEnable": 1,
                "publishStatus": "editing",
                "createTime": float(r["created_at"]),
                "updateTime": float(r["updated_at"]),
            }
            for r in rows
        ]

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
                    robot_id, name, description, classification, deleted_at, version, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, NULL, 1, ?, ?)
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
        return {
            "robotId": robot_id,
            "robotName": proj_name,
            "name": proj_name,
            "description": description,
            "classification": cls_name,
            "version": 1,
            "createTime": now,
            "updateTime": now,
        }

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
                conn.execute("DELETE FROM offline_processes WHERE robot_id = ?", (robot_id,))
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
                conn.execute("DELETE FROM offline_processes WHERE robot_id = ?", (rid,))
                conn.execute("DELETE FROM offline_projects WHERE robot_id = ?", (rid,))
        return len(deleted_ids)

    def list_processes(self, robot_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM offline_processes WHERE robot_id = ? ORDER BY process_id ASC",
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
                "UPDATE offline_projects SET version = version + 1, updated_at = ? WHERE robot_id = ?",
                (now, robot_id),
            )
        return {
            "robotId": robot_id,
            "processId": process_id,
            "name": name,
            "nodeCount": len(nodes),
            "updatedAt": now,
        }


def create_offline_designer_router(
    db_path: Path | str,
    catalog: AtomicCatalog | None = None,
) -> APIRouter:
    """Create FastAPI router for zero-Docker offline designer CRUD."""
    store = OfflineDesignerStore(db_path)
    router = APIRouter()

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

    @router.post("/projects/list")
    def list_projects(payload: dict[str, Any] | None = None) -> dict[str, Any]:
        body = payload or {}
        kw = str(body.get("name") or body.get("keyword") or "")
        cls_filter = str(body.get("classification") or "")
        records = store.list_projects(keyword=kw, classification=cls_filter)
        return {"code": "0000", "data": {"records": records, "total": len(records)}}

    @router.post("/projects/create")
    def create_project(req: OfflineProjectCreateRequest) -> dict[str, Any]:
        proj = store.create_project(
            name=req.name or req.robotName,
            description=req.description,
            classification=req.classification,
        )
        return {"code": "0000", "data": proj}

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

    @router.get("/projects/{robot_id}/processes")
    def list_processes(robot_id: str) -> dict[str, Any]:
        return {"code": "0000", "data": store.list_processes(robot_id)}

    @router.post("/projects/{robot_id}/process/save")
    def save_process(robot_id: str, req: OfflineProcessSaveRequest) -> dict[str, Any]:
        try:
            res = store.save_process(robot_id, req.processId, req.name, req.nodes)
            return {"code": "0000", "data": res}
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @router.get("/atoms/index")
    def offline_atoms_index() -> dict[str, Any]:
        if catalog is None:
            return {"code": "0000", "data": {"components": [], "total": 0}}
        return {
            "code": "0000",
            "data": {"components": catalog.list_components(), "total": catalog.total_count},
        }

    return router
