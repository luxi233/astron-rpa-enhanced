"""Built-in multi-sheet structured DataBook engine (SQLite-backed, zero Office/WPS dependency)."""

from __future__ import annotations

import csv
import json
import os
import sqlite3
import time
from pathlib import Path
from typing import Any

from astronverse.actionlib.atomic import atomicMg


def _default_databook_db() -> Path:
    env_p = os.environ.get("ASTRON_DATABOOK_DB", "").strip()
    if env_p:
        return Path(env_p).expanduser().resolve()
    return Path.home() / ".astron-rpa" / "databook.sqlite3"


def _col_to_index(col: int | str) -> int:
    """Convert 1-based column index or Excel-style column letter (A, B, ..., AA) to 0-based int."""
    if isinstance(col, int):
        if col < 1:
            raise ValueError("Column index must be >= 1")
        return col - 1
    s = str(col or "").strip().upper()
    if s.isdigit():
        idx = int(s)
        if idx < 1:
            raise ValueError("Column index must be >= 1")
        return idx - 1
    if not s or not s.isalpha():
        raise ValueError(f"Invalid column reference: {col!r}")
    num = 0
    for ch in s:
        num = num * 26 + (ord(ch) - ord("A") + 1)
    return num - 1


class DataBookStore:
    """SQLite-backed multi-sheet structured workbook shared across flows without Excel/WPS."""

    def __init__(self, db_path: Path | str | None = None):
        self.db_path = Path(db_path).resolve() if db_path else _default_databook_db()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS databook_sheets (
                    sheet_name TEXT PRIMARY KEY,
                    headers_json TEXT NOT NULL DEFAULT '[]',
                    rows_json TEXT NOT NULL DEFAULT '[]',
                    updated_at REAL NOT NULL
                )
                """
            )

    def _load_sheet(self, conn: sqlite3.Connection, sheet_name: str, auto_create: bool = False) -> tuple[list[str], list[list[Any]]]:
        name = str(sheet_name or "Sheet1").strip() or "Sheet1"
        row = conn.execute("SELECT headers_json, rows_json FROM databook_sheets WHERE sheet_name = ?", (name,)).fetchone()
        if row is None:
            if not auto_create:
                raise KeyError(f"DataBook sheet not found: {name}")
            now = time.time()
            conn.execute(
                "INSERT INTO databook_sheets (sheet_name, headers_json, rows_json, updated_at) VALUES (?, '[]', '[]', ?)",
                (name, now),
            )
            return [], []
        return json.loads(row["headers_json"] or "[]"), json.loads(row["rows_json"] or "[]")

    def _save_sheet(self, conn: sqlite3.Connection, sheet_name: str, headers: list[str], rows: list[list[Any]]) -> None:
        conn.execute(
            """
            INSERT INTO databook_sheets (sheet_name, headers_json, rows_json, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(sheet_name) DO UPDATE SET
                headers_json = excluded.headers_json,
                rows_json = excluded.rows_json,
                updated_at = excluded.updated_at
            """,
            (sheet_name, json.dumps(headers, ensure_ascii=False), json.dumps(rows, ensure_ascii=False), time.time()),
        )

    def create_sheet(self, sheet_name: str = "Sheet1", headers: list[str] | None = None, overwrite: bool = False) -> dict[str, Any]:
        name = str(sheet_name or "Sheet1").strip() or "Sheet1"
        hdrs = [str(h) for h in (headers or [])]
        with self._connect() as conn:
            existing = conn.execute("SELECT sheet_name FROM databook_sheets WHERE sheet_name = ?", (name,)).fetchone()
            if existing and not overwrite:
                cur_h, cur_r = self._load_sheet(conn, name)
                return {"ok": True, "sheet_name": name, "created": False, "headers": cur_h, "row_count": len(cur_r)}
            self._save_sheet(conn, name, hdrs, [])
        return {"ok": True, "sheet_name": name, "created": True, "headers": hdrs, "row_count": 0}

    def list_sheets(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT sheet_name, headers_json, rows_json, updated_at FROM databook_sheets ORDER BY sheet_name ASC").fetchall()
        out = []
        for r in rows:
            hdrs = json.loads(r["headers_json"] or "[]")
            data = json.loads(r["rows_json"] or "[]")
            out.append({
                "sheet_name": str(r["sheet_name"]),
                "headers": hdrs,
                "row_count": len(data),
                "updated_at": float(r["updated_at"]),
            })
        return out

    def append_row(self, sheet_name: str, values: list[Any] | dict[str, Any]) -> dict[str, Any]:
        name = str(sheet_name or "Sheet1").strip() or "Sheet1"
        with self._connect() as conn:
            headers, rows = self._load_sheet(conn, name, auto_create=True)
            if isinstance(values, dict):
                for k in values:
                    if str(k) not in headers:
                        headers.append(str(k))
                row_list = [values.get(h, "") for h in headers]
            else:
                row_list = list(values)
            rows.append(row_list)
            self._save_sheet(conn, name, headers, rows)
        return {"ok": True, "sheet_name": name, "row_index": len(rows), "row_count": len(rows)}

    def set_cell(self, sheet_name: str, row_num: int, col_ref: int | str, value: Any) -> dict[str, Any]:
        name = str(sheet_name or "Sheet1").strip() or "Sheet1"
        r_idx = int(row_num) - 1
        if r_idx < 0:
            raise ValueError("row_num must be >= 1")
        with self._connect() as conn:
            headers, rows = self._load_sheet(conn, name, auto_create=True)
            if isinstance(col_ref, str) and col_ref in headers:
                c_idx = headers.index(col_ref)
            else:
                c_idx = _col_to_index(col_ref)
            while len(rows) <= r_idx:
                rows.append([])
            while len(rows[r_idx]) <= c_idx:
                rows[r_idx].append("")
            rows[r_idx][c_idx] = value
            self._save_sheet(conn, name, headers, rows)
        return {"ok": True, "sheet_name": name, "row_num": row_num, "col_index": c_idx + 1, "value": value}

    def get_cell(self, sheet_name: str, row_num: int, col_ref: int | str, default: Any = None) -> Any:
        name = str(sheet_name or "Sheet1").strip() or "Sheet1"
        r_idx = int(row_num) - 1
        if r_idx < 0:
            return default
        with self._connect() as conn:
            headers, rows = self._load_sheet(conn, name, auto_create=False)
        if r_idx >= len(rows):
            return default
        if isinstance(col_ref, str) and col_ref in headers:
            c_idx = headers.index(col_ref)
        else:
            c_idx = _col_to_index(col_ref)
        row = rows[r_idx]
        return row[c_idx] if c_idx < len(row) else default

    def read_sheet(self, sheet_name: str = "Sheet1", limit: int = 500, offset: int = 0) -> dict[str, Any]:
        name = str(sheet_name or "Sheet1").strip() or "Sheet1"
        with self._connect() as conn:
            headers, rows = self._load_sheet(conn, name, auto_create=True)
        sliced = rows[max(0, int(offset)) : max(0, int(offset)) + max(1, int(limit))]
        return {
            "ok": True,
            "sheet_name": name,
            "headers": headers,
            "total_rows": len(rows),
            "rows": sliced,
        }

    def remove_row(self, sheet_name: str, row_num: int) -> dict[str, Any]:
        name = str(sheet_name or "Sheet1").strip() or "Sheet1"
        r_idx = int(row_num) - 1
        with self._connect() as conn:
            headers, rows = self._load_sheet(conn, name, auto_create=False)
            if r_idx < 0 or r_idx >= len(rows):
                return {"ok": False, "sheet_name": name, "removed": False, "row_count": len(rows)}
            rows.pop(r_idx)
            self._save_sheet(conn, name, headers, rows)
        return {"ok": True, "sheet_name": name, "removed": True, "row_count": len(rows)}

    def export_sheet(self, sheet_name: str, output_path: Path | str, fmt: str = "auto") -> dict[str, Any]:
        name = str(sheet_name or "Sheet1").strip() or "Sheet1"
        out = Path(output_path).expanduser().resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            headers, rows = self._load_sheet(conn, name, auto_create=False)
        actual_fmt = out.suffix.lstrip(".").lower() if fmt == "auto" else str(fmt).lower()
        if actual_fmt == "json":
            if headers:
                records = [{headers[i]: (r[i] if i < len(r) else "") for i in range(len(headers))} for r in rows]
            else:
                records = rows
            out.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
        elif actual_fmt == "xlsx":
            import openpyxl

            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = name[:31]
            if headers:
                ws.append(headers)
            for r in rows:
                ws.append(r)
            wb.save(str(out))
        else:
            with out.open("w", encoding="utf-8-sig", newline="") as fh:
                writer = csv.writer(fh)
                if headers:
                    writer.writerow(headers)
                writer.writerows(rows)
        return {"ok": True, "sheet_name": name, "output_path": str(out), "format": actual_fmt, "row_count": len(rows)}


class DataBookExt:
    """Atomic instructions for built-in multi-sheet DataBook operations."""

    @staticmethod
    @atomicMg.atomic(
        "DataBookExt",
        inputList=[
            atomicMg.param("sheet_name", types="Str", required=False),
            atomicMg.param("headers", types="List", required=False),
            atomicMg.param("overwrite", types="Bool", required=False),
            atomicMg.param("db_path", types="Str", required=False),
        ],
        outputList=[atomicMg.param("sheet_info", types="Dict")],
    )
    def create_sheet(
        sheet_name: str = "Sheet1",
        headers: list[str] | None = None,
        overwrite: bool = False,
        db_path: str = "",
    ) -> dict[str, Any]:
        """Create or initialize a sheet in the built-in DataBook."""
        return DataBookStore(db_path=db_path or None).create_sheet(sheet_name=sheet_name, headers=headers, overwrite=overwrite)

    @staticmethod
    @atomicMg.atomic(
        "DataBookExt",
        inputList=[atomicMg.param("db_path", types="Str", required=False)],
        outputList=[atomicMg.param("sheets", types="List")],
    )
    def list_sheets(db_path: str = "") -> list[dict[str, Any]]:
        """List all sheets in the built-in DataBook."""
        return DataBookStore(db_path=db_path or None).list_sheets()

    @staticmethod
    @atomicMg.atomic(
        "DataBookExt",
        inputList=[
            atomicMg.param("sheet_name", types="Str"),
            atomicMg.param("values", types="Any"),
            atomicMg.param("db_path", types="Str", required=False),
        ],
        outputList=[atomicMg.param("append_result", types="Dict")],
    )
    def append_row(sheet_name: str, values: list[Any] | dict[str, Any], db_path: str = "") -> dict[str, Any]:
        """Append a list or header-mapped dict row to a DataBook sheet."""
        return DataBookStore(db_path=db_path or None).append_row(sheet_name=sheet_name, values=values)

    @staticmethod
    @atomicMg.atomic(
        "DataBookExt",
        inputList=[
            atomicMg.param("sheet_name", types="Str"),
            atomicMg.param("row_num", types="Int"),
            atomicMg.param("col_ref", types="Any"),
            atomicMg.param("value", types="Any"),
            atomicMg.param("db_path", types="Str", required=False),
        ],
        outputList=[atomicMg.param("cell_result", types="Dict")],
    )
    def set_cell(sheet_name: str, row_num: int, col_ref: int | str, value: Any, db_path: str = "") -> dict[str, Any]:
        """Write a value to a DataBook cell by 1-based row and column letter/index/header name."""
        return DataBookStore(db_path=db_path or None).set_cell(sheet_name=sheet_name, row_num=row_num, col_ref=col_ref, value=value)

    @staticmethod
    @atomicMg.atomic(
        "DataBookExt",
        inputList=[
            atomicMg.param("sheet_name", types="Str"),
            atomicMg.param("row_num", types="Int"),
            atomicMg.param("col_ref", types="Any"),
            atomicMg.param("default", types="Any", required=False),
            atomicMg.param("db_path", types="Str", required=False),
        ],
        outputList=[atomicMg.param("cell_value", types="Any")],
    )
    def get_cell(sheet_name: str, row_num: int, col_ref: int | str, default: Any = None, db_path: str = "") -> Any:
        """Read a single cell from a DataBook sheet."""
        return DataBookStore(db_path=db_path or None).get_cell(sheet_name=sheet_name, row_num=row_num, col_ref=col_ref, default=default)

    @staticmethod
    @atomicMg.atomic(
        "DataBookExt",
        inputList=[
            atomicMg.param("sheet_name", types="Str", required=False),
            atomicMg.param("limit", types="Int", required=False),
            atomicMg.param("offset", types="Int", required=False),
            atomicMg.param("db_path", types="Str", required=False),
        ],
        outputList=[atomicMg.param("sheet_data", types="Dict")],
    )
    def read_sheet(sheet_name: str = "Sheet1", limit: int = 500, offset: int = 0, db_path: str = "") -> dict[str, Any]:
        """Read headers and rows from a built-in DataBook sheet."""
        return DataBookStore(db_path=db_path or None).read_sheet(sheet_name=sheet_name, limit=limit, offset=offset)

    @staticmethod
    @atomicMg.atomic(
        "DataBookExt",
        inputList=[
            atomicMg.param("sheet_name", types="Str"),
            atomicMg.param("output_path", types="Str"),
            atomicMg.param("fmt", types="Str", required=False),
            atomicMg.param("db_path", types="Str", required=False),
        ],
        outputList=[atomicMg.param("export_result", types="Dict")],
    )
    def export_sheet(sheet_name: str, output_path: str, fmt: str = "auto", db_path: str = "") -> dict[str, Any]:
        """Export a built-in DataBook sheet to CSV, JSON, or Excel (.xlsx)."""
        return DataBookStore(db_path=db_path or None).export_sheet(sheet_name=sheet_name, output_path=output_path, fmt=fmt)
