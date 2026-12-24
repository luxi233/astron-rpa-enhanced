"""SQLite-backed runtime experience ledger for AI-assisted troubleshooting.

Records recurring execution failures, locator patterns, and verified remedies so
MCP clients can avoid repeating known mistakes across sessions.
"""

from __future__ import annotations

import sqlite3
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


@dataclass
class ExperienceEntry:
    id: int
    component: str
    atomic_id: str
    symptom: str
    remedy: str
    tags: str
    hits: int
    updated_at: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ExperienceStore:
    """Lightweight persistent store of RPA execution experiences."""

    def __init__(self, db_path: Path | str | None = None):
        if db_path is None:
            default_dir = Path.home() / ".astron-rpa"
            default_dir.mkdir(parents=True, exist_ok=True)
            db_path = default_dir / "runtime_experience.sqlite3"
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS experiences (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    component TEXT NOT NULL,
                    atomic_id TEXT NOT NULL,
                    symptom TEXT NOT NULL,
                    remedy TEXT NOT NULL,
                    tags TEXT NOT NULL DEFAULT '',
                    hits INTEGER NOT NULL DEFAULT 1,
                    updated_at REAL NOT NULL,
                    UNIQUE(component, atomic_id, symptom)
                )
                """
            )

    def record(
        self,
        component: str,
        atomic_id: str,
        symptom: str,
        remedy: str,
        tags: list[str] | None = None,
    ) -> ExperienceEntry:
        now = time.time()
        tags_str = ",".join(sorted({t.strip() for t in (tags or []) if t.strip()}))
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO experiences (component, atomic_id, symptom, remedy, tags, hits, updated_at)
                VALUES (?, ?, ?, ?, ?, 1, ?)
                ON CONFLICT(component, atomic_id, symptom) DO UPDATE SET
                    remedy = excluded.remedy,
                    tags = excluded.tags,
                    hits = experiences.hits + 1,
                    updated_at = excluded.updated_at
                """,
                (component, atomic_id, symptom, remedy, tags_str, now),
            )
            row = conn.execute(
                "SELECT * FROM experiences WHERE component = ? AND atomic_id = ? AND symptom = ?",
                (component, atomic_id, symptom),
            ).fetchone()
        return ExperienceEntry(
            id=int(row["id"]),
            component=str(row["component"]),
            atomic_id=str(row["atomic_id"]),
            symptom=str(row["symptom"]),
            remedy=str(row["remedy"]),
            tags=str(row["tags"]),
            hits=int(row["hits"]),
            updated_at=float(row["updated_at"]),
        )

    def query(
        self,
        keyword: str = "",
        component: str | None = None,
        atomic_id: str | None = None,
        limit: int = 10,
    ) -> list[ExperienceEntry]:
        clauses: list[str] = []
        params: list[Any] = []
        if component:
            clauses.append("component = ?")
            params.append(component)
        if atomic_id:
            clauses.append("atomic_id = ?")
            params.append(atomic_id)
        if keyword.strip():
            like = f"%{keyword.strip()}%"
            clauses.append("(symptom LIKE ? OR remedy LIKE ? OR tags LIKE ? OR atomic_id LIKE ?)")
            params.extend([like, like, like, like])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM experiences {where_sql} ORDER BY hits DESC, updated_at DESC LIMIT ?"
        params.append(max(1, min(limit, 100)))

        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [
            ExperienceEntry(
                id=int(r["id"]),
                component=str(r["component"]),
                atomic_id=str(r["atomic_id"]),
                symptom=str(r["symptom"]),
                remedy=str(r["remedy"]),
                tags=str(r["tags"]),
                hits=int(r["hits"]),
                updated_at=float(r["updated_at"]),
            )
            for r in rows
        ]
