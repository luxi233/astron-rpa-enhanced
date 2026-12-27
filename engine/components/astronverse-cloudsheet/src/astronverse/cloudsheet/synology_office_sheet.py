"""Synology Office Spreadsheet (群晖文档扩展) automation atomics for AstronRPA."""

from __future__ import annotations

import copy
import re
import uuid
from typing import Any

from astronverse.actionlib import (
    AtomicFormType,
    AtomicFormTypeMeta,
    AtomicLevel,
)
from astronverse.actionlib.atomic import atomicMg

_INPUT_FORM = AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
_RESULT_FORM = AtomicFormTypeMeta(type=AtomicFormType.RESULT.value)
_SWITCH_FORM = AtomicFormTypeMeta(type=AtomicFormType.SWITCH.value)

_CELL_RE = re.compile(r"^([A-Za-z]+)(\d+)$")
_SYNOLOGY_SESSIONS: dict[str, dict[str, Any]] = {}


def _col_letter_to_index(col_str: str) -> int:
    """Convert Excel column letter(s) (e.g. 'A' -> 1, 'AA' -> 27) to 1-based index."""
    idx = 0
    for ch in col_str.strip().upper():
        if not ("A" <= ch <= "Z"):
            raise ValueError(f"Invalid column reference: {col_str}")
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return idx


def _index_to_col_letter(col_idx: int) -> str:
    """Convert 1-based column index to Excel column letter(s)."""
    if col_idx < 1:
        raise ValueError(f"Column index must be >= 1, got {col_idx}")
    chars: list[str] = []
    n = col_idx
    while n > 0:
        n, rem = divmod(n - 1, 26)
        chars.append(chr(ord("A") + rem))
    return "".join(reversed(chars))


def _parse_cell_ref(cell_ref: str) -> tuple[int, int]:
    """Parse an A1 cell reference into 1-based ``(row, col)``."""
    m = _CELL_RE.match(str(cell_ref or "").strip())
    if not m:
        raise ValueError(f"Invalid cell reference '{cell_ref}'. Expected A1 notation like 'A1' or 'C5'.")
    return int(m.group(2)), _col_letter_to_index(m.group(1))


def _parse_range_ref(range_ref: str) -> tuple[int, int, int, int]:
    """Parse ``A1`` or ``A1:C5`` into 1-based inclusive ``(r1, c1, r2, c2)``."""
    text = str(range_ref or "").strip()
    if ":" in text:
        left, right = text.split(":", 1)
        r1, c1 = _parse_cell_ref(left)
        r2, c2 = _parse_cell_ref(right)
        return min(r1, r2), min(c1, c2), max(r1, r2), max(c1, c2)
    r, c = _parse_cell_ref(text)
    return r, c, r, c


def _resolve_session(session: Any) -> dict[str, Any]:
    """Resolve a Synology Office session dict or session_id string."""
    if isinstance(session, dict):
        sid = session.get("session_id")
        if sid and sid in _SYNOLOGY_SESSIONS:
            return _SYNOLOGY_SESSIONS[sid]
        if "sheets" in session:
            return session
    if isinstance(session, str) and session in _SYNOLOGY_SESSIONS:
        return _SYNOLOGY_SESSIONS[session]
    raise ValueError("Invalid Synology Office session. Call SynologyOfficeSheet.init_office first.")


def _get_sheet_grid(state: dict[str, Any], sheet_name: str = "") -> tuple[str, dict[tuple[int, int], Any]]:
    name = str(sheet_name or "").strip() or state["active_sheet"]
    if name not in state["sheets"]:
        raise KeyError(f"Sheet '{name}' does not exist in Synology Office workbook.")
    return name, state["sheets"][name]


def _grid_dimensions(grid: dict[tuple[int, int], Any]) -> tuple[int, int]:
    if not grid:
        return 0, 0
    max_r = max(r for r, _ in grid.keys())
    max_c = max(c for _, c in grid.keys())
    return max_r, max_c


class SynologyOfficeSheet:
    """Synology Office Spreadsheet (群晖文档扩展) atomics."""

    @staticmethod
    @atomicMg.atomic(
        "SynologyOfficeSheet",
        inputList=[
            atomicMg.param("url", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param(
                "browser_obj",
                types="Any",
                required=False,
                formType=_INPUT_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "initial_data",
                types="List",
                required=False,
                formType=_INPUT_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("office_session", types="Dict", formType=_RESULT_FORM)],
    )
    def init_office(
        url: str = "",
        sheet_name: str = "Sheet1",
        browser_obj: Any = None,
        initial_data: list[list[Any]] | None = None,
    ) -> dict[str, Any]:
        """Initialize a Synology Office Spreadsheet session."""
        sid = f"syno_{uuid.uuid4().hex[:12]}"
        active = str(sheet_name or "Sheet1").strip() or "Sheet1"
        grid: dict[tuple[int, int], Any] = {}
        if initial_data:
            for r_idx, row in enumerate(initial_data, start=1):
                if isinstance(row, list):
                    for c_idx, val in enumerate(row, start=1):
                        if val is not None and val != "":
                            grid[(r_idx, c_idx)] = val
        state: dict[str, Any] = {
            "session_id": sid,
            "url": str(url or "").strip(),
            "browser_obj": browser_obj,
            "active_sheet": active,
            "sheet_order": [active],
            "sheets": {active: grid},
            "clipboard": [],
        }
        _SYNOLOGY_SESSIONS[sid] = state
        return {
            "ok": True,
            "session_id": sid,
            "url": state["url"],
            "active_sheet": active,
            "sheets": list(state["sheet_order"]),
        }

    @staticmethod
    @atomicMg.atomic(
        "SynologyOfficeSheet",
        inputList=[
            atomicMg.param("office_session", types="Any", formType=_INPUT_FORM),
            atomicMg.param("cell", types="Str", formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("value", types="Any", formType=_RESULT_FORM)],
    )
    def read_cell(office_session: Any, cell: str, sheet_name: str = "") -> Any:
        """Read a single cell value (e.g. ``A1``) from a Synology Office sheet."""
        state = _resolve_session(office_session)
        _, grid = _get_sheet_grid(state, sheet_name)
        r, c = _parse_cell_ref(cell)
        return grid.get((r, c), "")

    @staticmethod
    @atomicMg.atomic(
        "SynologyOfficeSheet",
        inputList=[
            atomicMg.param("office_session", types="Any", formType=_INPUT_FORM),
            atomicMg.param("cell", types="Str", formType=_INPUT_FORM),
            atomicMg.param("value", types="Any", formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def write_cell(office_session: Any, cell: str, value: Any, sheet_name: str = "") -> dict[str, Any]:
        """Write a value to a single cell (e.g. ``B2``) in a Synology Office sheet."""
        state = _resolve_session(office_session)
        sname, grid = _get_sheet_grid(state, sheet_name)
        r, c = _parse_cell_ref(cell)
        if value is None or value == "":
            grid.pop((r, c), None)
        else:
            grid[(r, c)] = value
        return {"ok": True, "sheet_name": sname, "cell": cell.upper(), "value": value}

    @staticmethod
    @atomicMg.atomic(
        "SynologyOfficeSheet",
        inputList=[
            atomicMg.param("office_session", types="Any", formType=_INPUT_FORM),
            atomicMg.param("cell_range", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def clear_cells(office_session: Any, cell_range: str = "", sheet_name: str = "") -> dict[str, Any]:
        """Clear a single cell, A1 range (e.g. ``A1:C5``), or entire sheet when ``cell_range`` is empty."""
        state = _resolve_session(office_session)
        sname, grid = _get_sheet_grid(state, sheet_name)
        cleared = 0
        if not str(cell_range or "").strip():
            cleared = len(grid)
            grid.clear()
        else:
            r1, c1, r2, c2 = _parse_range_ref(cell_range)
            for key in [k for k in grid.keys() if r1 <= k[0] <= r2 and c1 <= k[1] <= c2]:
                del grid[key]
                cleared += 1
        return {"ok": True, "sheet_name": sname, "cleared_cells": cleared}

    @staticmethod
    @atomicMg.atomic(
        "SynologyOfficeSheet",
        inputList=[
            atomicMg.param("office_session", types="Any", formType=_INPUT_FORM),
            atomicMg.param("cell_range", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("data", types="List", formType=_RESULT_FORM)],
    )
    def get_sheet_data(office_session: Any, cell_range: str = "", sheet_name: str = "") -> list[list[Any]]:
        """Read a 2D matrix from ``cell_range`` or the entire used range of a Synology Office sheet."""
        state = _resolve_session(office_session)
        _, grid = _get_sheet_grid(state, sheet_name)
        if str(cell_range or "").strip():
            r1, c1, r2, c2 = _parse_range_ref(cell_range)
        else:
            max_r, max_c = _grid_dimensions(grid)
            if max_r == 0 or max_c == 0:
                return []
            r1, c1, r2, c2 = 1, 1, max_r, max_c
        return [[grid.get((r, c), "") for c in range(c1, c2 + 1)] for r in range(r1, r2 + 1)]

    @staticmethod
    @atomicMg.atomic(
        "SynologyOfficeSheet",
        inputList=[
            atomicMg.param("office_session", types="Any", formType=_INPUT_FORM),
            atomicMg.param("data", types="List", formType=_INPUT_FORM),
            atomicMg.param("start_cell", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("clear_existing", types="Bool", required=False, formType=_SWITCH_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def set_sheet_data(
        office_session: Any,
        data: list[Any],
        start_cell: str = "A1",
        clear_existing: bool = False,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """Write a 2D table matrix starting at ``start_cell`` (optionally clearing existing data first)."""
        state = _resolve_session(office_session)
        sname, grid = _get_sheet_grid(state, sheet_name)
        if clear_existing:
            grid.clear()
        sr, sc = _parse_cell_ref(start_cell or "A1")
        matrix = data if (data and isinstance(data[0], list)) else ([data] if data else [])
        written = 0
        for r_off, row in enumerate(matrix):
            for c_off, val in enumerate(row):
                pos = (sr + r_off, sc + c_off)
                if val is None or val == "":
                    grid.pop(pos, None)
                else:
                    grid[pos] = val
                written += 1
        return {"ok": True, "sheet_name": sname, "rows": len(matrix), "written_cells": written}

    @staticmethod
    @atomicMg.atomic(
        "SynologyOfficeSheet",
        inputList=[
            atomicMg.param("office_session", types="Any", formType=_INPUT_FORM),
            atomicMg.param("cell_values", types="Any", formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def batch_write_cells(
        office_session: Any,
        cell_values: dict[str, Any] | list[dict[str, Any]],
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """Batch write multiple cells given a ``{"A1": val, ...}`` dict or ``[{"cell": "A1", "value": val}]`` list."""
        state = _resolve_session(office_session)
        sname, grid = _get_sheet_grid(state, sheet_name)
        pairs: list[tuple[str, Any]] = []
        if isinstance(cell_values, dict):
            pairs = list(cell_values.items())
        elif isinstance(cell_values, list):
            for item in cell_values:
                if isinstance(item, dict) and "cell" in item:
                    pairs.append((str(item["cell"]), item.get("value", "")))
        for ref, val in pairs:
            r, c = _parse_cell_ref(ref)
            if val is None or val == "":
                grid.pop((r, c), None)
            else:
                grid[(r, c)] = val
        return {"ok": True, "sheet_name": sname, "updated_cells": len(pairs)}

    @staticmethod
    @atomicMg.atomic(
        "SynologyOfficeSheet",
        inputList=[
            atomicMg.param("office_session", types="Any", formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("dimensions", types="Dict", formType=_RESULT_FORM)],
    )
    def get_row_col_count(office_session: Any, sheet_name: str = "") -> dict[str, Any]:
        """Return total used rows and columns of the active or specified Synology Office sheet."""
        state = _resolve_session(office_session)
        sname, grid = _get_sheet_grid(state, sheet_name)
        rows, cols = _grid_dimensions(grid)
        return {"ok": True, "sheet_name": sname, "row_count": rows, "col_count": cols}

    @staticmethod
    @atomicMg.atomic(
        "SynologyOfficeSheet",
        inputList=[atomicMg.param("office_session", types="Any", formType=_INPUT_FORM)],
        outputList=[atomicMg.param("sheets_info", types="List", formType=_RESULT_FORM)],
    )
    def list_sheets(office_session: Any) -> list[dict[str, Any]]:
        """List metadata (index, name, active flag, row_count, col_count) for all sheets."""
        state = _resolve_session(office_session)
        out: list[dict[str, Any]] = []
        for idx, name in enumerate(state["sheet_order"]):
            rows, cols = _grid_dimensions(state["sheets"][name])
            out.append(
                {
                    "index": idx,
                    "name": name,
                    "active": name == state["active_sheet"],
                    "row_count": rows,
                    "col_count": cols,
                }
            )
        return out

    @staticmethod
    @atomicMg.atomic(
        "SynologyOfficeSheet",
        inputList=[
            atomicMg.param("office_session", types="Any", formType=_INPUT_FORM),
            atomicMg.param("rows_data", types="List", formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def append_rows(office_session: Any, rows_data: list[Any], sheet_name: str = "") -> dict[str, Any]:
        """Append one row (1D list) or multiple rows (2D list) after the last used row."""
        state = _resolve_session(office_session)
        sname, grid = _get_sheet_grid(state, sheet_name)
        max_r, _ = _grid_dimensions(grid)
        start_row = max_r + 1
        matrix = rows_data if (rows_data and isinstance(rows_data[0], list)) else ([rows_data] if rows_data else [])
        for r_off, row in enumerate(matrix):
            for c_idx, val in enumerate(row, start=1):
                if val is not None and val != "":
                    grid[(start_row + r_off, c_idx)] = val
        return {
            "ok": True,
            "sheet_name": sname,
            "start_row": start_row,
            "appended_rows": len(matrix),
        }

    @staticmethod
    @atomicMg.atomic(
        "SynologyOfficeSheet",
        inputList=[
            atomicMg.param("office_session", types="Any", formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("activate", types="Bool", required=False, formType=_SWITCH_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def add_sheet(
        office_session: Any,
        sheet_name: str = "",
        activate: bool = True,
    ) -> dict[str, Any]:
        """Add a new worksheet to the Synology Office workbook."""
        state = _resolve_session(office_session)
        name = str(sheet_name or "").strip()
        if not name:
            n = len(state["sheet_order"]) + 1
            while f"Sheet{n}" in state["sheets"]:
                n += 1
            name = f"Sheet{n}"
        if name in state["sheets"]:
            raise ValueError(f"Sheet '{name}' already exists.")
        state["sheets"][name] = {}
        state["sheet_order"].append(name)
        if activate:
            state["active_sheet"] = name
        return {"ok": True, "sheet_name": name, "active_sheet": state["active_sheet"], "sheets": list(state["sheet_order"])}

    @staticmethod
    @atomicMg.atomic(
        "SynologyOfficeSheet",
        inputList=[
            atomicMg.param("office_session", types="Any", formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def switch_sheet(office_session: Any, sheet_name: str) -> dict[str, Any]:
        """Switch the active worksheet to ``sheet_name``."""
        state = _resolve_session(office_session)
        name = str(sheet_name or "").strip()
        if name not in state["sheets"]:
            raise KeyError(f"Sheet '{name}' does not exist.")
        state["active_sheet"] = name
        return {"ok": True, "active_sheet": name}

    @staticmethod
    @atomicMg.atomic(
        "SynologyOfficeSheet",
        inputList=[
            atomicMg.param("office_session", types="Any", formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def delete_sheet(office_session: Any, sheet_name: str) -> dict[str, Any]:
        """Delete a worksheet by name (cannot delete the last remaining sheet)."""
        state = _resolve_session(office_session)
        name = str(sheet_name or "").strip()
        if name not in state["sheets"]:
            raise KeyError(f"Sheet '{name}' does not exist.")
        if len(state["sheet_order"]) <= 1:
            raise ValueError("Cannot delete the last remaining sheet in a workbook.")
        del state["sheets"][name]
        state["sheet_order"].remove(name)
        if state["active_sheet"] == name:
            state["active_sheet"] = state["sheet_order"][0]
        return {"ok": True, "deleted_sheet": name, "active_sheet": state["active_sheet"], "sheets": list(state["sheet_order"])}

    @staticmethod
    @atomicMg.atomic(
        "SynologyOfficeSheet",
        inputList=[
            atomicMg.param("office_session", types="Any", formType=_INPUT_FORM),
            atomicMg.param("new_name", types="Str", formType=_INPUT_FORM),
            atomicMg.param("old_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def rename_sheet(office_session: Any, new_name: str, old_name: str = "") -> dict[str, Any]:
        """Rename the active or specified worksheet to ``new_name``."""
        state = _resolve_session(office_session)
        src = str(old_name or "").strip() or state["active_sheet"]
        dst = str(new_name or "").strip()
        if not dst:
            raise ValueError("new_name must not be empty.")
        if src not in state["sheets"]:
            raise KeyError(f"Sheet '{src}' does not exist.")
        if dst in state["sheets"] and dst != src:
            raise ValueError(f"Sheet '{dst}' already exists.")
        if dst != src:
            state["sheets"][dst] = state["sheets"].pop(src)
            idx = state["sheet_order"].index(src)
            state["sheet_order"][idx] = dst
            if state["active_sheet"] == src:
                state["active_sheet"] = dst
        return {"ok": True, "old_name": src, "new_name": dst, "active_sheet": state["active_sheet"]}

    @staticmethod
    @atomicMg.atomic(
        "SynologyOfficeSheet",
        inputList=[
            atomicMg.param("office_session", types="Any", formType=_INPUT_FORM),
            atomicMg.param("source_sheet", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("new_sheet_name", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("activate", types="Bool", required=False, formType=_SWITCH_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def duplicate_sheet(
        office_session: Any,
        source_sheet: str = "",
        new_sheet_name: str = "",
        activate: bool = True,
    ) -> dict[str, Any]:
        """Duplicate an existing worksheet into a new sheet."""
        state = _resolve_session(office_session)
        src_name, src_grid = _get_sheet_grid(state, source_sheet)
        dst_name = str(new_sheet_name or "").strip()
        if not dst_name:
            base = f"{src_name}_copy"
            dst_name = base
            i = 2
            while dst_name in state["sheets"]:
                dst_name = f"{base}_{i}"
                i += 1
        if dst_name in state["sheets"]:
            raise ValueError(f"Sheet '{dst_name}' already exists.")
        state["sheets"][dst_name] = copy.deepcopy(src_grid)
        state["sheet_order"].append(dst_name)
        if activate:
            state["active_sheet"] = dst_name
        return {
            "ok": True,
            "source_sheet": src_name,
            "new_sheet_name": dst_name,
            "active_sheet": state["active_sheet"],
        }

    @staticmethod
    @atomicMg.atomic(
        "SynologyOfficeSheet",
        inputList=[
            atomicMg.param("office_session", types="Any", formType=_INPUT_FORM),
            atomicMg.param("cell_range", types="Str", formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def copy_cells(office_session: Any, cell_range: str, sheet_name: str = "") -> dict[str, Any]:
        """Copy cell range values into the Synology Office session clipboard buffer."""
        state = _resolve_session(office_session)
        sname, _ = _get_sheet_grid(state, sheet_name)
        data = SynologyOfficeSheet.get_sheet_data(state, cell_range=cell_range, sheet_name=sname)
        state["clipboard"] = copy.deepcopy(data)
        return {"ok": True, "sheet_name": sname, "cell_range": cell_range, "data": data}

    @staticmethod
    @atomicMg.atomic(
        "SynologyOfficeSheet",
        inputList=[
            atomicMg.param("office_session", types="Any", formType=_INPUT_FORM),
            atomicMg.param("target_cell", types="Str", formType=_INPUT_FORM),
            atomicMg.param("sheet_name", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def paste_cells(office_session: Any, target_cell: str, sheet_name: str = "") -> dict[str, Any]:
        """Paste previously copied cell range data starting at ``target_cell``."""
        state = _resolve_session(office_session)
        sname, _ = _get_sheet_grid(state, sheet_name)
        clip = state.get("clipboard") or []
        if not clip:
            return {"ok": True, "sheet_name": sname, "target_cell": target_cell, "pasted_cells": 0}
        res = SynologyOfficeSheet.set_sheet_data(
            state,
            data=clip,
            start_cell=target_cell,
            clear_existing=False,
            sheet_name=sname,
        )
        return {"ok": True, "sheet_name": sname, "target_cell": target_cell, "pasted_cells": res["written_cells"]}

    @staticmethod
    @atomicMg.atomic(
        "SynologyOfficeSheet",
        inputList=[
            atomicMg.param("office_session", types="Any", formType=_INPUT_FORM),
            atomicMg.param("source_range", types="Str", formType=_INPUT_FORM),
            atomicMg.param("target_cell", types="Str", formType=_INPUT_FORM),
            atomicMg.param("source_sheet", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("target_sheet", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def copy_and_paste_cells(
        office_session: Any,
        source_range: str,
        target_cell: str,
        source_sheet: str = "",
        target_sheet: str = "",
    ) -> dict[str, Any]:
        """Copy ``source_range`` and paste directly into ``target_cell`` (supports cross-sheet copy/paste)."""
        state = _resolve_session(office_session)
        SynologyOfficeSheet.copy_cells(state, cell_range=source_range, sheet_name=source_sheet)
        pasted = SynologyOfficeSheet.paste_cells(state, target_cell=target_cell, sheet_name=target_sheet or source_sheet)
        return {
            "ok": True,
            "source_range": source_range,
            "target_cell": target_cell,
            "pasted_cells": pasted["pasted_cells"],
        }
