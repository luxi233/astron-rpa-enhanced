"""Stateful streaming large-workbook session engine (range windows, formulas, row outlines, search, media, cancel)."""

from __future__ import annotations

import threading
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any

from astronverse.actionlib import AtomicLevel
from astronverse.actionlib.atomic import atomicMg

_SESSION_LOCK = threading.Lock()
_SESSIONS: dict[str, dict[str, Any]] = {}
_CANCELLED_REQUESTS: set[str] = set()


def list_workbook_sessions() -> list[dict[str, Any]]:
    with _SESSION_LOCK:
        return [
            {
                "session_id": sid,
                "file_path": s["file_path"],
                "sheets": list(s["sheets"]),
                "read_only": s["read_only"],
                "opened_at": s["opened_at"],
            }
            for sid, s in _SESSIONS.items()
        ]


def cancel_workbook_request(request_id: str) -> dict[str, Any]:
    rid = str(request_id or "").strip()
    if rid:
        with _SESSION_LOCK:
            _CANCELLED_REQUESTS.add(rid)
    return {"request_id": rid, "cancelled": bool(rid)}


def _get_session(session_id: str) -> dict[str, Any]:
    with _SESSION_LOCK:
        s = _SESSIONS.get(session_id)
    if s is None:
        raise KeyError(f"Workbook session not found: {session_id}")
    return s


class ExcelSessionExt:
    """Session-based streaming XLSX engine avoiding repeated full-file reloads on large workbooks."""

    @staticmethod
    @atomicMg.atomic(
        "ExcelSessionExt",
        inputList=[
            atomicMg.param("file_path", types="Str"),
            atomicMg.param("read_only", types="Bool", required=False, level=AtomicLevel.NORMAL),
            atomicMg.param("data_only", types="Bool", required=False, level=AtomicLevel.ADVANCED),
        ],
        outputList=[atomicMg.param("session_info", types="Dict")],
    )
    def open_workbook_session(
        file_path: str,
        read_only: bool = True,
        data_only: bool = False,
    ) -> dict[str, Any]:
        """Open a persistent workbook session and return its sheet metadata and session_id."""
        import openpyxl

        src = Path(file_path).expanduser().resolve()
        if not src.is_file():
            raise FileNotFoundError(f"Workbook not found: {file_path}")

        wb = openpyxl.load_workbook(str(src), read_only=bool(read_only), data_only=bool(data_only))
        sheets_meta = []
        for name in wb.sheetnames:
            ws = wb[name]
            sheets_meta.append(
                {
                    "name": name,
                    "max_row": int(ws.max_row or 0),
                    "max_column": int(ws.max_column or 0),
                }
            )
        sid = f"xlsx_{uuid.uuid4().hex[:12]}"
        with _SESSION_LOCK:
            _SESSIONS[sid] = {
                "file_path": str(src),
                "wb": wb,
                "sheets": wb.sheetnames,
                "read_only": bool(read_only),
                "data_only": bool(data_only),
                "opened_at": int(time.time()),
            }
        return {"session_id": sid, "file_path": str(src), "sheet_count": len(sheets_meta), "sheets": sheets_meta}

    @staticmethod
    @atomicMg.atomic(
        "ExcelSessionExt",
        inputList=[
            atomicMg.param("session_id", types="Str"),
            atomicMg.param("sheet_name", types="Str", required=False),
            atomicMg.param("start_row", types="Int", required=False),
            atomicMg.param("end_row", types="Int", required=False),
            atomicMg.param("start_col", types="Int", required=False),
            atomicMg.param("end_col", types="Int", required=False),
        ],
        outputList=[atomicMg.param("range_data", types="Dict")],
    )
    def read_range_window(
        session_id: str,
        sheet_name: str = "",
        start_row: int = 1,
        end_row: int = 100,
        start_col: int = 1,
        end_col: int = 20,
    ) -> dict[str, Any]:
        """Stream a rectangular window of cells from an open workbook session without loading the full sheet."""
        sess = _get_session(session_id)
        wb = sess["wb"]
        sname = sheet_name or wb.sheetnames[0]
        ws = wb[sname]
        r1 = max(1, int(start_row))
        r2 = max(r1, int(end_row))
        c1 = max(1, int(start_col))
        c2 = max(c1, int(end_col))

        rows: list[list[Any]] = []
        for row in ws.iter_rows(min_row=r1, max_row=r2, min_col=c1, max_col=c2, values_only=True):
            rows.append(["" if v is None else (v.isoformat() if hasattr(v, "isoformat") else v) for v in row])

        return {
            "session_id": session_id,
            "sheet_name": sname,
            "start_row": r1,
            "end_row": r1 + len(rows) - 1 if rows else r1,
            "start_col": c1,
            "end_col": c2,
            "row_count": len(rows),
            "rows": rows,
        }

    @staticmethod
    @atomicMg.atomic(
        "ExcelSessionExt",
        inputList=[
            atomicMg.param("session_id", types="Str"),
            atomicMg.param("sheet_name", types="Str", required=False),
            atomicMg.param("max_items", types="Int", required=False, level=AtomicLevel.ADVANCED),
        ],
        outputList=[atomicMg.param("formula_cells", types="Dict")],
    )
    def read_formula_cells(
        session_id: str,
        sheet_name: str = "",
        max_items: int = 500,
    ) -> dict[str, Any]:
        """Extract all formula cells (coordinate + formula expression) in a sheet."""
        sess = _get_session(session_id)
        wb = sess["wb"]
        sname = sheet_name or wb.sheetnames[0]
        ws = wb[sname]
        items: list[dict[str, Any]] = []
        cap = max(1, int(max_items))
        for r_idx, row in enumerate(ws.iter_rows(values_only=False), 1):
            for c_idx, cell in enumerate(row, 1):
                val = cell.value
                if isinstance(val, str) and val.startswith("="):
                    items.append({"row": r_idx, "col": c_idx, "coordinate": cell.coordinate, "formula": val})
                    if len(items) >= cap:
                        return {"session_id": session_id, "sheet_name": sname, "count": len(items), "truncated": True, "formulas": items}
        return {"session_id": session_id, "sheet_name": sname, "count": len(items), "truncated": False, "formulas": items}

    @staticmethod
    @atomicMg.atomic(
        "ExcelSessionExt",
        inputList=[
            atomicMg.param("file_path", types="Str"),
            atomicMg.param("sheet_name", types="Str", required=False),
        ],
        outputList=[atomicMg.param("outline_info", types="Dict")],
    )
    def read_row_outline(
        file_path: str,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """Inspect row grouping outline levels and hidden row states in an Excel sheet."""
        import openpyxl

        src = Path(file_path).expanduser().resolve()
        if not src.is_file():
            raise FileNotFoundError(f"Workbook not found: {file_path}")
        wb = openpyxl.load_workbook(str(src), read_only=False, data_only=False)
        try:
            sname = sheet_name or wb.sheetnames[0]
            ws = wb[sname]
            outlines: list[dict[str, Any]] = []
            max_level = 0
            for row_idx, dim in sorted(ws.row_dimensions.items()):
                lvl = int(getattr(dim, "outlineLevel", 0) or 0)
                hidden = bool(getattr(dim, "hidden", False))
                if lvl > 0 or hidden:
                    max_level = max(max_level, lvl)
                    outlines.append({"row": int(row_idx), "outline_level": lvl, "hidden": hidden})
            return {
                "file_path": str(src),
                "sheet_name": sname,
                "max_outline_level": max_level,
                "outlined_row_count": len(outlines),
                "rows": outlines,
            }
        finally:
            wb.close()

    @staticmethod
    @atomicMg.atomic(
        "ExcelSessionExt",
        inputList=[
            atomicMg.param("session_id", types="Str"),
            atomicMg.param("query", types="Str"),
            atomicMg.param("sheet_name", types="Str", required=False),
            atomicMg.param("match_case", types="Bool", required=False),
            atomicMg.param("match_entire_cell", types="Bool", required=False),
            atomicMg.param("max_hits", types="Int", required=False, level=AtomicLevel.ADVANCED),
            atomicMg.param("request_id", types="Str", required=False, level=AtomicLevel.ADVANCED),
        ],
        outputList=[atomicMg.param("search_result", types="Dict")],
    )
    def search_workbook_cells(
        session_id: str,
        query: str,
        sheet_name: str = "",
        match_case: bool = False,
        match_entire_cell: bool = False,
        max_hits: int = 200,
        request_id: str = "",
    ) -> dict[str, Any]:
        """Search cells across one or all sheets in a streaming session with optional cancellation token."""
        sess = _get_session(session_id)
        wb = sess["wb"]
        needle = str(query or "")
        if not needle:
            raise ValueError("query is required")
        cmp_needle = needle if match_case else needle.lower()
        targets = [sheet_name] if sheet_name else list(wb.sheetnames)
        cap = max(1, int(max_hits))
        hits: list[dict[str, Any]] = []
        cancelled = False

        for sname in targets:
            ws = wb[sname]
            for r_idx, row in enumerate(ws.iter_rows(values_only=True), 1):
                if request_id and request_id in _CANCELLED_REQUESTS:
                    cancelled = True
                    break
                for c_idx, val in enumerate(row, 1):
                    if val is None:
                        continue
                    sval = str(val)
                    hay = sval if match_case else sval.lower()
                    matched = (hay == cmp_needle) if match_entire_cell else (cmp_needle in hay)
                    if matched:
                        hits.append({"sheet": sname, "row": r_idx, "col": c_idx, "value": sval})
                        if len(hits) >= cap:
                            return {"session_id": session_id, "query": needle, "count": len(hits), "truncated": True, "cancelled": False, "hits": hits}
            if cancelled:
                break

        return {"session_id": session_id, "query": needle, "count": len(hits), "truncated": False, "cancelled": cancelled, "hits": hits}

    @staticmethod
    @atomicMg.atomic(
        "ExcelSessionExt",
        inputList=[
            atomicMg.param("file_path", types="Str"),
            atomicMg.param("output_dir", types="Str"),
        ],
        outputList=[atomicMg.param("media_report", types="Dict")],
    )
    def extract_workbook_media(
        file_path: str,
        output_dir: str,
    ) -> dict[str, Any]:
        """Extract embedded images and media assets (xl/media/*) directly from an .xlsx workbook."""
        src = Path(file_path).expanduser().resolve()
        if not src.is_file():
            raise FileNotFoundError(f"Workbook not found: {file_path}")
        out = Path(output_dir).expanduser().resolve()
        out.mkdir(parents=True, exist_ok=True)
        extracted: list[dict[str, Any]] = []
        with zipfile.ZipFile(src, "r") as zf:
            for member in zf.infolist():
                if member.filename.startswith("xl/media/") and not member.is_dir():
                    fname = Path(member.filename).name
                    dst = out / fname
                    data = zf.read(member.filename)
                    dst.write_bytes(data)
                    extracted.append({"name": fname, "path": str(dst), "bytes": len(data)})
        return {"file_path": str(src), "output_dir": str(out), "count": len(extracted), "files": extracted}

    @staticmethod
    @atomicMg.atomic(
        "ExcelSessionExt",
        inputList=[atomicMg.param("session_id", types="Str")],
        outputList=[atomicMg.param("close_result", types="Dict")],
    )
    def close_workbook_session(session_id: str) -> dict[str, Any]:
        """Close an open streaming workbook session and release file handles."""
        with _SESSION_LOCK:
            sess = _SESSIONS.pop(session_id, None)
        if sess is None:
            return {"session_id": session_id, "closed": False}
        try:
            sess["wb"].close()
        except Exception:
            pass
        return {"session_id": session_id, "closed": True}
