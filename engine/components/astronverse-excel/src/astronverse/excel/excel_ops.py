"""Cross-platform and COM-capable Excel/WPS enhanced operations (Wave 15).

Covers Yingdao parity gaps across Excel/WPS表格, 读写操作, Sheet页操作, and 高级指令:
- export_to_pdf
- get_first_available_row_in_col
- get_first_available_col_in_row
- delete_duplicate_rows
- select_range
- get_selected_range
- set_row_col_hidden
- activate_worksheet
- run_macro
- refresh_all_data
- create_pivot_table
- refresh_pivot_table
- filter_pivot_table
- add_data_validation
- sort_range
"""

from __future__ import annotations

import re
import shutil
import subprocess
from collections import defaultdict
from pathlib import Path
from typing import Any

from astronverse.actionlib.atomic import atomicMg

_SELECTION_REGISTRY: dict[str, dict[str, Any]] = {}
_PIVOT_REGISTRY: dict[str, dict[str, Any]] = {}


def _col_to_index(col: str | int) -> int:
    if isinstance(col, int):
        if col < 1:
            raise ValueError("Column index must be >= 1")
        return col
    text = str(col).strip().upper()
    if text.isdigit():
        idx = int(text)
        if idx < 1:
            raise ValueError("Column index must be >= 1")
        return idx
    result = 0
    for ch in text:
        if not ("A" <= ch <= "Z"):
            raise ValueError(f"Invalid column identifier: {col}")
        result = result * 26 + (ord(ch) - ord("A") + 1)
    return result


def _index_to_col(index: int) -> str:
    if index < 1:
        raise ValueError("Column index must be >= 1")
    chars: list[str] = []
    n = index
    while n > 0:
        n, rem = divmod(n - 1, 26)
        chars.append(chr(ord("A") + rem))
    return "".join(reversed(chars))


def _parse_cell_ref(ref: str) -> tuple[int, int]:
    m = re.match(r"^\$?([A-Za-z]+)\$?(\d+)$", ref.strip())
    if not m:
        raise ValueError(f"Invalid cell reference: {ref}")
    return int(m.group(2)), _col_to_index(m.group(1))


def _parse_range_ref(cell_range: str) -> tuple[int, int, int, int]:
    clean = cell_range.strip().replace("$", "")
    if ":" in clean:
        start_ref, end_ref = clean.split(":", 1)
        r1, c1 = _parse_cell_ref(start_ref)
        r2, c2 = _parse_cell_ref(end_ref)
        return min(r1, r2), min(c1, c2), max(r1, r2), max(c1, c2)
    r1, c1 = _parse_cell_ref(clean)
    return r1, c1, r1, c1


def _is_com_excel(target: Any) -> bool:
    return not isinstance(target, (str, Path)) and (
        hasattr(target, "obj") or hasattr(target, "Worksheets") or hasattr(target, "ActiveSheet")
    )


def _get_com_wb(target: Any) -> Any:
    return target.obj if hasattr(target, "obj") else target


def _get_com_ws(wb: Any, sheet_name: str = "") -> Any:
    if sheet_name:
        return wb.Worksheets(sheet_name)
    return wb.ActiveSheet


def _load_openpyxl():
    try:
        import openpyxl  # type: ignore
    except ImportError as exc:
        raise RuntimeError("openpyxl is required for file-path ExcelOps operations") from exc
    return openpyxl


def _workbook_key(target: Any) -> str:
    if isinstance(target, (str, Path)):
        return str(Path(target).resolve())
    wb = _get_com_wb(target)
    return str(getattr(wb, "FullName", getattr(wb, "Name", id(wb))))


def _aggregate_values(values: list[Any], agg_func: str) -> Any:
    fn = agg_func.strip().lower()
    if fn == "count":
        return len(values)
    nums: list[float] = []
    for v in values:
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            nums.append(float(v))
        elif isinstance(v, str):
            try:
                nums.append(float(v.strip().replace(",", "")))
            except ValueError:
                pass
    if not nums:
        return 0
    if fn == "sum":
        return round(sum(nums), 6)
    if fn in {"avg", "average", "mean"}:
        return round(sum(nums) / len(nums), 6)
    if fn == "min":
        return min(nums)
    if fn == "max":
        return max(nums)
    raise ValueError(f"Unsupported aggregation function: {agg_func}")


class ExcelOps:
    """Enhanced Excel/WPS operations supporting both Windows COM ExcelObj and cross-platform .xlsx paths."""

    @staticmethod
    @atomicMg.atomic("ExcelOps", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def export_to_pdf(
        excel: Any,
        output_pdf_path: str,
        sheet_name: str = "",
        from_page: int | None = None,
        to_page: int | None = None,
        _converter: Any = None,
    ) -> dict[str, Any]:
        """Export an Excel workbook or specific worksheet to a PDF file."""
        out_path = Path(output_pdf_path).expanduser().resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)

        if _converter is not None:
            _converter(excel, str(out_path), sheet_name, from_page, to_page)
            return {"ok": True, "output_pdf_path": str(out_path), "mode": "custom_converter"}

        if _is_com_excel(excel):
            wb = _get_com_wb(excel)
            target_obj = _get_com_ws(wb, sheet_name) if sheet_name else wb
            kwargs: dict[str, Any] = {"Type": 0, "Filename": str(out_path)}
            if from_page is not None:
                kwargs["From"] = int(from_page)
            if to_page is not None:
                kwargs["To"] = int(to_page)
            target_obj.ExportAsFixedFormat(**kwargs)
            return {"ok": True, "output_pdf_path": str(out_path), "mode": "com"}

        src_path = Path(str(excel)).expanduser().resolve()
        if not src_path.is_file():
            raise FileNotFoundError(f"Excel file not found: {src_path}")

        soffice = shutil.which("soffice") or shutil.which("libreoffice")
        if soffice:
            cmd = [soffice, "--headless", "--convert-to", "pdf", "--outdir", str(out_path.parent), str(src_path)]
            subprocess.run(cmd, check=True, capture_output=True, text=True)
            generated = out_path.parent / f"{src_path.stem}.pdf"
            if generated != out_path and generated.is_file():
                generated.replace(out_path)
            return {"ok": True, "output_pdf_path": str(out_path), "mode": "libreoffice"}

        raise RuntimeError("No COM Excel instance or LibreOffice (soffice) found for PDF export")

    @staticmethod
    @atomicMg.atomic("ExcelOps", inputList=[], outputList=[atomicMg.param("row_index", types="Int")])
    def get_first_available_row_in_col(
        excel: Any,
        col: str | int = "A",
        sheet_name: str = "",
        start_row: int = 1,
    ) -> int:
        """Return the 1-based row index of the first empty cell in a specific column."""
        col_idx = _col_to_index(col)
        start = max(1, int(start_row))

        if _is_com_excel(excel):
            ws = _get_com_ws(_get_com_wb(excel), sheet_name)
            max_row = int(ws.UsedRange.Row + ws.UsedRange.Rows.Count - 1)
            for r in range(start, max_row + 1):
                val = ws.Cells(r, col_idx).Value
                if val in (None, ""):
                    return r
            return max(start, max_row + 1)

        openpyxl = _load_openpyxl()
        wb = openpyxl.load_workbook(str(excel), data_only=True)
        try:
            ws = wb[sheet_name] if sheet_name else wb.active
            max_row = ws.max_row or 0
            for r in range(start, max_row + 1):
                val = ws.cell(row=r, column=col_idx).value
                if val in (None, ""):
                    return r
            return max(start, max_row + 1)
        finally:
            wb.close()

    @staticmethod
    @atomicMg.atomic("ExcelOps", inputList=[], outputList=[atomicMg.param("col_result", types="Any")])
    def get_first_available_col_in_row(
        excel: Any,
        row: int = 1,
        sheet_name: str = "",
        start_col: str | int = "A",
        output_letter: bool = True,
    ) -> str | int:
        """Return the first empty column (letter or 1-based index) in a specific row."""
        row_idx = max(1, int(row))
        start_c = _col_to_index(start_col)

        if _is_com_excel(excel):
            ws = _get_com_ws(_get_com_wb(excel), sheet_name)
            max_col = int(ws.UsedRange.Column + ws.UsedRange.Columns.Count - 1)
            found_col = max(start_c, max_col + 1)
            for c in range(start_c, max_col + 1):
                val = ws.Cells(row_idx, c).Value
                if val in (None, ""):
                    found_col = c
                    break
            return _index_to_col(found_col) if output_letter else found_col

        openpyxl = _load_openpyxl()
        wb = openpyxl.load_workbook(str(excel), data_only=True)
        try:
            ws = wb[sheet_name] if sheet_name else wb.active
            max_col = ws.max_column or 0
            found_col = max(start_c, max_col + 1)
            for c in range(start_c, max_col + 1):
                val = ws.cell(row=row_idx, column=c).value
                if val in (None, ""):
                    found_col = c
                    break
            return _index_to_col(found_col) if output_letter else found_col
        finally:
            wb.close()

    @staticmethod
    @atomicMg.atomic("ExcelOps", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def delete_duplicate_rows(
        excel: Any,
        sheet_name: str = "",
        columns: list[str | int] | None = None,
        has_header: bool = True,
        cell_range: str = "",
    ) -> dict[str, Any]:
        """Remove duplicate rows from an Excel worksheet by all or selected columns."""
        if _is_com_excel(excel):
            ws = _get_com_ws(_get_com_wb(excel), sheet_name)
            rng = ws.Range(cell_range) if cell_range else ws.UsedRange
            before_rows = int(rng.Rows.Count)
            col_indices = (
                tuple(_col_to_index(c) for c in columns) if columns else tuple(range(1, rng.Columns.Count + 1))
            )
            header_flag = 1 if has_header else 2  # xlYes=1, xlNo=2
            rng.RemoveDuplicates(Columns=col_indices, Header=header_flag)
            after_rows = int(ws.UsedRange.Rows.Count)
            return {
                "ok": True,
                "removed_count": max(0, before_rows - after_rows),
                "remaining_rows": after_rows,
            }

        openpyxl = _load_openpyxl()
        wb = openpyxl.load_workbook(str(excel))
        try:
            ws = wb[sheet_name] if sheet_name else wb.active
            all_rows = [list(r) for r in ws.iter_rows(values_only=True)]
            if not all_rows:
                return {"ok": True, "removed_count": 0, "remaining_rows": 0}

            header_rows = [all_rows[0]] if has_header else []
            data_rows = all_rows[1:] if has_header else all_rows
            max_cols = max(len(r) for r in all_rows)
            key_indices = [_col_to_index(c) - 1 for c in columns] if columns else list(range(max_cols))

            seen: set[tuple[Any, ...]] = set()
            kept: list[list[Any]] = []
            removed = 0
            for row in data_rows:
                key = tuple(row[i] if i < len(row) else None for i in key_indices)
                if key in seen:
                    removed += 1
                else:
                    seen.add(key)
                    kept.append(row)

            final_rows = header_rows + kept
            if ws.max_row:
                ws.delete_rows(1, ws.max_row)
            for row in final_rows:
                ws.append(row)
            wb.save(str(excel))
            return {"ok": True, "removed_count": removed, "remaining_rows": len(final_rows)}
        finally:
            wb.close()

    @staticmethod
    @atomicMg.atomic("ExcelOps", inputList=[], outputList=[atomicMg.param("selection", types="Dict")])
    def select_range(
        excel: Any,
        cell_range: str,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """Select a cell or range in a worksheet and record the active selection."""
        r1, c1, r2, c2 = _parse_range_ref(cell_range)
        norm_addr = (
            f"{_index_to_col(c1)}{r1}"
            if (r1 == r2 and c1 == c2)
            else f"{_index_to_col(c1)}{r1}:{_index_to_col(c2)}{r2}"
        )
        active_sheet = sheet_name

        if _is_com_excel(excel):
            ws = _get_com_ws(_get_com_wb(excel), sheet_name)
            ws.Activate()
            ws.Range(norm_addr).Select()
            active_sheet = str(getattr(ws, "Name", sheet_name))
        else:
            openpyxl = _load_openpyxl()
            wb = openpyxl.load_workbook(str(excel))
            try:
                ws = wb[sheet_name] if sheet_name else wb.active
                active_sheet = ws.title
                ws.views.sheetView[0].selection[0].activeCell = f"{_index_to_col(c1)}{r1}"
                ws.views.sheetView[0].selection[0].sqref = norm_addr
                wb.save(str(excel))
            finally:
                wb.close()

        info = {
            "ok": True,
            "sheet_name": active_sheet,
            "address": norm_addr,
            "start_row": r1,
            "end_row": r2,
            "start_col": _index_to_col(c1),
            "end_col": _index_to_col(c2),
        }
        _SELECTION_REGISTRY[_workbook_key(excel)] = info
        return info

    @staticmethod
    @atomicMg.atomic("ExcelOps", inputList=[], outputList=[atomicMg.param("selection", types="Dict")])
    def get_selected_range(
        excel: Any,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """Get the currently selected range address and bounds in the workbook."""
        if _is_com_excel(excel):
            wb = _get_com_wb(excel)
            app = getattr(wb, "Application", None)
            sel = getattr(app, "Selection", None) if app is not None else None
            if sel is not None and getattr(sel, "Address", None):
                addr = str(sel.Address).replace("$", "")
                r1, c1, r2, c2 = _parse_range_ref(addr)
                ws = getattr(sel, "Worksheet", None)
                return {
                    "ok": True,
                    "sheet_name": str(getattr(ws, "Name", sheet_name)),
                    "address": addr,
                    "start_row": r1,
                    "end_row": r2,
                    "start_col": _index_to_col(c1),
                    "end_col": _index_to_col(c2),
                }

        key = _workbook_key(excel)
        if key in _SELECTION_REGISTRY:
            return dict(_SELECTION_REGISTRY[key])

        if not _is_com_excel(excel):
            openpyxl = _load_openpyxl()
            wb = openpyxl.load_workbook(str(excel), data_only=True)
            try:
                ws = wb[sheet_name] if sheet_name else wb.active
                sel_obj = ws.views.sheetView[0].selection[0]
                sqref = str(sel_obj.sqref or sel_obj.activeCell or "A1").split()[0]
                r1, c1, r2, c2 = _parse_range_ref(sqref)
                return {
                    "ok": True,
                    "sheet_name": ws.title,
                    "address": sqref,
                    "start_row": r1,
                    "end_row": r2,
                    "start_col": _index_to_col(c1),
                    "end_col": _index_to_col(c2),
                }
            finally:
                wb.close()

        return {"ok": False, "sheet_name": sheet_name, "address": ""}

    @staticmethod
    @atomicMg.atomic("ExcelOps", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def set_row_col_hidden(
        excel: Any,
        axis: str = "row",
        targets: list[str | int] | str | int = 1,
        hidden: bool = True,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """Hide or unhide specified rows or columns in an Excel worksheet."""
        axis_norm = axis.strip().lower()
        if axis_norm not in {"row", "column", "col"}:
            raise ValueError("axis must be 'row' or 'column'")
        target_list = targets if isinstance(targets, list) else [targets]
        if not target_list:
            raise ValueError("targets must not be empty")

        if _is_com_excel(excel):
            ws = _get_com_ws(_get_com_wb(excel), sheet_name)
            applied: list[str | int] = []
            for item in target_list:
                if axis_norm == "row":
                    r = int(item)
                    ws.Rows(r).Hidden = bool(hidden)
                    applied.append(r)
                else:
                    col_letter = _index_to_col(_col_to_index(item))
                    ws.Columns(col_letter).Hidden = bool(hidden)
                    applied.append(col_letter)
            return {"ok": True, "axis": axis_norm, "targets": applied, "hidden": bool(hidden)}

        openpyxl = _load_openpyxl()
        wb = openpyxl.load_workbook(str(excel))
        try:
            ws = wb[sheet_name] if sheet_name else wb.active
            applied_items: list[str | int] = []
            for item in target_list:
                if axis_norm == "row":
                    r = int(item)
                    ws.row_dimensions[r].hidden = bool(hidden)
                    applied_items.append(r)
                else:
                    col_letter = _index_to_col(_col_to_index(item))
                    ws.column_dimensions[col_letter].hidden = bool(hidden)
                    applied_items.append(col_letter)
            wb.save(str(excel))
            return {"ok": True, "axis": axis_norm, "targets": applied_items, "hidden": bool(hidden)}
        finally:
            wb.close()

    @staticmethod
    @atomicMg.atomic("ExcelOps", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def activate_worksheet(
        excel: Any,
        sheet_name: str = "",
        sheet_index: int | None = None,
    ) -> dict[str, Any]:
        """Activate a worksheet by name or 1-based index."""
        if not sheet_name and sheet_index is None:
            raise ValueError("Either sheet_name or sheet_index must be provided")

        if _is_com_excel(excel):
            wb = _get_com_wb(excel)
            ws = wb.Worksheets(sheet_name) if sheet_name else wb.Worksheets(int(sheet_index))  # type: ignore[arg-type]
            ws.Activate()
            return {"ok": True, "active_sheet": str(getattr(ws, "Name", sheet_name))}

        openpyxl = _load_openpyxl()
        wb = openpyxl.load_workbook(str(excel))
        try:
            if sheet_name:
                if sheet_name not in wb.sheetnames:
                    raise ValueError(f"Worksheet not found: {sheet_name}")
                idx = wb.sheetnames.index(sheet_name)
            else:
                idx = int(sheet_index) - 1  # type: ignore[arg-type]
                if idx < 0 or idx >= len(wb.sheetnames):
                    raise IndexError(f"sheet_index out of range: {sheet_index}")
            wb.active = idx
            wb.save(str(excel))
            return {"ok": True, "active_sheet": wb.sheetnames[idx], "sheet_index": idx + 1}
        finally:
            wb.close()

    @staticmethod
    @atomicMg.atomic("ExcelOps", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def run_macro(
        excel: Any,
        macro_name: str,
        args: list[Any] | None = None,
    ) -> dict[str, Any]:
        """Execute a VBA macro in an open Excel/WPS COM workbook."""
        if not macro_name.strip():
            raise ValueError("macro_name must not be empty")
        if not _is_com_excel(excel):
            raise RuntimeError("run_macro requires an active Windows Excel/WPS COM workbook object")
        wb = _get_com_wb(excel)
        app = getattr(wb, "Application", None)
        if app is None:
            raise RuntimeError("Excel COM Application handle not available on workbook")
        call_args = list(args or [])
        ret = app.Run(macro_name, *call_args)
        return {"ok": True, "macro_name": macro_name, "return_value": ret}

    @staticmethod
    @atomicMg.atomic("ExcelOps", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def refresh_all_data(
        excel: Any,
        recalculate_formulas: bool = True,
    ) -> dict[str, Any]:
        """Refresh all external data connections, pivot caches, and formulas in a workbook."""
        if _is_com_excel(excel):
            wb = _get_com_wb(excel)
            wb.RefreshAll()
            app = getattr(wb, "Application", None)
            if recalculate_formulas and app is not None and hasattr(app, "CalculateFull"):
                app.CalculateFull()
            return {"ok": True, "mode": "com", "recalculated": recalculate_formulas}

        src_path = Path(str(excel)).expanduser().resolve()
        if not src_path.is_file():
            raise FileNotFoundError(f"Excel file not found: {src_path}")
        return {"ok": True, "mode": "file_noop", "file_path": str(src_path), "recalculated": False}

    @staticmethod
    @atomicMg.atomic("ExcelOps", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def create_pivot_table(
        excel: Any,
        source_sheet: str,
        source_range: str,
        dest_sheet: str,
        dest_cell: str = "A1",
        row_field: str = "",
        col_field: str = "",
        value_field: str = "",
        agg_func: str = "sum",
        table_name: str = "PivotTable1",
    ) -> dict[str, Any]:
        """Create a pivot table (COM PivotTable on Windows or computed summary sheet via openpyxl)."""
        if _is_com_excel(excel):
            wb = _get_com_wb(excel)
            src_ws = wb.Worksheets(source_sheet)
            dst_ws = wb.Worksheets(dest_sheet)
            cache = wb.PivotCaches().Create(SourceType=1, SourceData=src_ws.Range(source_range))
            pt = cache.CreatePivotTable(TableDestination=dst_ws.Range(dest_cell), TableName=table_name)
            if row_field:
                pt.PivotFields(row_field).Orientation = 1  # xlRowField
            if col_field:
                pt.PivotFields(col_field).Orientation = 2  # xlColumnField
            if value_field:
                pt.AddDataField(pt.PivotFields(value_field))
            return {"ok": True, "mode": "com", "table_name": table_name, "dest_sheet": dest_sheet}

        openpyxl = _load_openpyxl()
        wb = openpyxl.load_workbook(str(excel))
        try:
            src_ws = wb[source_sheet]
            r1, c1, r2, c2 = _parse_range_ref(source_range)
            headers = [str(src_ws.cell(row=r1, column=c).value or "") for c in range(c1, c2 + 1)]
            if row_field not in headers or value_field not in headers:
                raise ValueError("row_field and value_field must exist in source_range headers")
            row_idx_h = headers.index(row_field)
            val_idx_h = headers.index(value_field)
            col_idx_h = headers.index(col_field) if (col_field and col_field in headers) else None

            grouped: dict[tuple[Any, Any], list[Any]] = defaultdict(list)
            row_keys: list[Any] = []
            col_keys: list[Any] = []
            for r in range(r1 + 1, r2 + 1):
                vals = [src_ws.cell(row=r, column=c).value for c in range(c1, c2 + 1)]
                rk = vals[row_idx_h]
                ck = vals[col_idx_h] if col_idx_h is not None else f"{agg_func}({value_field})"
                if rk not in row_keys:
                    row_keys.append(rk)
                if ck not in col_keys:
                    col_keys.append(ck)
                grouped[(rk, ck)].append(vals[val_idx_h])

            dst_ws = wb[dest_sheet] if dest_sheet in wb.sheetnames else wb.create_sheet(title=dest_sheet)
            dr, dc = _parse_cell_ref(dest_cell)
            out_headers = [row_field, *[str(c) for c in col_keys]]
            for offset, h in enumerate(out_headers):
                dst_ws.cell(row=dr, column=dc + offset, value=h)
            for r_off, rk in enumerate(row_keys, start=1):
                dst_ws.cell(row=dr + r_off, column=dc, value=rk)
                for c_off, ck in enumerate(col_keys, start=1):
                    dst_ws.cell(
                        row=dr + r_off,
                        column=dc + c_off,
                        value=_aggregate_values(grouped.get((rk, ck), []), agg_func),
                    )

            wb.save(str(excel))
            meta = {
                "table_name": table_name,
                "source_sheet": source_sheet,
                "source_range": source_range,
                "dest_sheet": dest_sheet,
                "dest_cell": dest_cell,
                "row_field": row_field,
                "col_field": col_field,
                "value_field": value_field,
                "agg_func": agg_func,
                "row_count": len(row_keys),
                "col_count": len(col_keys),
            }
            _PIVOT_REGISTRY[f"{_workbook_key(excel)}::{table_name}"] = meta
            return {"ok": True, "mode": "openpyxl", **meta}
        finally:
            wb.close()

    @staticmethod
    @atomicMg.atomic("ExcelOps", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def refresh_pivot_table(
        excel: Any,
        sheet_name: str = "",
        table_name: str = "",
    ) -> dict[str, Any]:
        """Refresh a specific pivot table or all pivot tables in the worksheet/workbook."""
        if _is_com_excel(excel):
            ws = _get_com_ws(_get_com_wb(excel), sheet_name)
            refreshed: list[str] = []
            if table_name:
                pt = ws.PivotTables(table_name)
                pt.PivotCache().Refresh()
                refreshed.append(table_name)
            else:
                for pt in ws.PivotTables():
                    pt.PivotCache().Refresh()
                    refreshed.append(str(getattr(pt, "Name", "")))
            return {"ok": True, "mode": "com", "refreshed": refreshed}

        wb_key = _workbook_key(excel)
        refreshed_names: list[str] = []
        for reg_key, meta in list(_PIVOT_REGISTRY.items()):
            if not reg_key.startswith(f"{wb_key}::"):
                continue
            if table_name and meta["table_name"] != table_name:
                continue
            if sheet_name and meta["dest_sheet"] != sheet_name:
                continue
            ExcelOps.create_pivot_table(
                excel=excel,
                source_sheet=meta["source_sheet"],
                source_range=meta["source_range"],
                dest_sheet=meta["dest_sheet"],
                dest_cell=meta["dest_cell"],
                row_field=meta["row_field"],
                col_field=meta["col_field"],
                value_field=meta["value_field"],
                agg_func=meta["agg_func"],
                table_name=meta["table_name"],
            )
            refreshed_names.append(meta["table_name"])
        return {"ok": True, "mode": "openpyxl", "refreshed": refreshed_names}

    @staticmethod
    @atomicMg.atomic("ExcelOps", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def filter_pivot_table(
        excel: Any,
        field_name: str,
        include_values: list[Any],
        sheet_name: str = "",
        table_name: str = "PivotTable1",
    ) -> dict[str, Any]:
        """Filter a pivot table field to keep only the specified values visible."""
        allowed = {str(v) for v in include_values}

        if _is_com_excel(excel):
            ws = _get_com_ws(_get_com_wb(excel), sheet_name)
            pt = ws.PivotTables(table_name)
            pf = pt.PivotFields(field_name)
            visible_items: list[str] = []
            for item in pf.PivotItems():
                name = str(item.Name)
                is_vis = name in allowed
                item.Visible = is_vis
                if is_vis:
                    visible_items.append(name)
            return {"ok": True, "mode": "com", "field_name": field_name, "visible_items": visible_items}

        openpyxl = _load_openpyxl()
        wb = openpyxl.load_workbook(str(excel))
        try:
            ws = wb[sheet_name] if sheet_name else wb.active
            hidden_count = 0
            visible_rows: list[str] = []
            for r in range(2, (ws.max_row or 1) + 1):
                val = str(ws.cell(row=r, column=1).value or "")
                if val in allowed:
                    ws.row_dimensions[r].hidden = False
                    visible_rows.append(val)
                else:
                    ws.row_dimensions[r].hidden = True
                    hidden_count += 1
            wb.save(str(excel))
            return {
                "ok": True,
                "mode": "openpyxl",
                "field_name": field_name,
                "visible_items": visible_rows,
                "hidden_rows": hidden_count,
            }
        finally:
            wb.close()

    @staticmethod
    @atomicMg.atomic("ExcelOps", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def add_data_validation(
        excel: Any,
        cell_range: str,
        validation_type: str = "list",
        formula1: str = "",
        formula2: str = "",
        operator: str = "between",
        allow_blank: bool = True,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """Add Excel data validation rules (list, whole, decimal, date, textLength, custom)."""
        vtype = validation_type.strip()
        if _is_com_excel(excel):
            ws = _get_com_ws(_get_com_wb(excel), sheet_name)
            rng = ws.Range(cell_range)
            rng.Validation.Delete()
            type_map = {"whole": 1, "decimal": 2, "list": 3, "date": 4, "textLength": 6, "custom": 7}
            op_map = {"between": 1, "notBetween": 2, "equal": 3, "notEqual": 4, "greaterThan": 5, "lessThan": 6}
            rng.Validation.Add(
                Type=type_map.get(vtype, 3),
                AlertStyle=1,
                Operator=op_map.get(operator, 1),
                Formula1=formula1,
                Formula2=formula2 or None,
            )
            rng.Validation.IgnoreBlank = bool(allow_blank)
            return {"ok": True, "mode": "com", "cell_range": cell_range, "validation_type": vtype}

        openpyxl = _load_openpyxl()
        from openpyxl.worksheet.datavalidation import DataValidation  # type: ignore

        wb = openpyxl.load_workbook(str(excel))
        try:
            ws = wb[sheet_name] if sheet_name else wb.active
            dv_kwargs: dict[str, Any] = {"type": vtype, "formula1": formula1, "allow_blank": allow_blank}
            if vtype != "list":
                dv_kwargs["operator"] = operator
                if formula2:
                    dv_kwargs["formula2"] = formula2
            dv = DataValidation(**dv_kwargs)
            ws.add_data_validation(dv)
            dv.add(cell_range)
            wb.save(str(excel))
            return {"ok": True, "mode": "openpyxl", "cell_range": cell_range, "validation_type": vtype}
        finally:
            wb.close()

    @staticmethod
    @atomicMg.atomic("ExcelOps", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def sort_range(
        excel: Any,
        cell_range: str = "",
        sort_by: str | int = "A",
        descending: bool = False,
        has_header: bool = True,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """Sort an Excel range or used table by a target column (ascending or descending)."""
        if _is_com_excel(excel):
            ws = _get_com_ws(_get_com_wb(excel), sheet_name)
            rng = ws.Range(cell_range) if cell_range else ws.UsedRange
            col_letter = _index_to_col(_col_to_index(sort_by))
            key_cell = ws.Range(f"{col_letter}{rng.Row}")
            rng.Sort(Key1=key_cell, Order1=2 if descending else 1, Header=1 if has_header else 2)
            return {"ok": True, "mode": "com", "sort_by": col_letter, "descending": descending}

        openpyxl = _load_openpyxl()
        wb = openpyxl.load_workbook(str(excel))
        try:
            ws = wb[sheet_name] if sheet_name else wb.active
            if cell_range:
                r1, c1, r2, c2 = _parse_range_ref(cell_range)
            else:
                r1, c1, r2, c2 = 1, 1, ws.max_row or 1, ws.max_column or 1

            col_abs = _col_to_index(sort_by)
            rel_idx = col_abs - c1
            if rel_idx < 0 or rel_idx > (c2 - c1):
                raise ValueError(f"sort_by column {sort_by} is outside range {r1}:{r2}, {c1}:{c2}")

            rows = [[ws.cell(row=r, column=c).value for c in range(c1, c2 + 1)] for r in range(r1, r2 + 1)]
            header_rows = [rows[0]] if (has_header and rows) else []
            data_rows = rows[1:] if (has_header and rows) else rows

            def _sort_key(row_vals: list[Any]) -> tuple[int, float, str]:
                v = row_vals[rel_idx]
                if v is None or v == "":
                    return (2, 0.0, "")
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    return (0, float(v), "")
                try:
                    return (0, float(str(v).strip()), "")
                except ValueError:
                    return (1, 0.0, str(v).lower())

            data_rows.sort(key=_sort_key, reverse=descending)
            sorted_all = header_rows + data_rows
            for r_off, row_vals in enumerate(sorted_all):
                for c_off, val in enumerate(row_vals):
                    ws.cell(row=r1 + r_off, column=c1 + c_off, value=val)
            wb.save(str(excel))
            return {
                "ok": True,
                "mode": "openpyxl",
                "sort_by": _index_to_col(col_abs),
                "descending": descending,
                "sorted_rows": len(data_rows),
            }
        finally:
            wb.close()

    @staticmethod
    def _sanitize_sheet_name(name: str, fallback: str = "Sheet") -> str:
        cleaned = re.sub(r"[:\\/?*\[\]]+", "_", str(name or "").strip()).strip("'")
        if not cleaned:
            cleaned = fallback
        return cleaned[:31]

    @staticmethod
    def _unique_sheet_name(base_name: str, existing: set[str], fallback: str = "Sheet") -> str:
        candidate = ExcelOps._sanitize_sheet_name(base_name, fallback=fallback)
        if candidate not in existing:
            existing.add(candidate)
            return candidate
        idx = 2
        while True:
            suffix = f"_{idx}"
            trimmed = candidate[: 31 - len(suffix)] + suffix
            if trimmed not in existing:
                existing.add(trimmed)
                return trimmed
            idx += 1

    @staticmethod
    def _resolve_workbook_path(excel: Any) -> Path:
        if _is_com_excel(excel):
            wb = _get_com_wb(excel)
            full_name = getattr(wb, "FullName", "")
            if not full_name:
                raise ValueError("COM workbook must be saved to disk before merge/split operations")
            path = Path(str(full_name)).expanduser().resolve()
        else:
            path = Path(str(excel)).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f"Excel file not found: {path}")
        return path

    @staticmethod
    def _resolve_source_excel_files(source_paths: str | Path | list[str | Path]) -> list[Path]:
        candidates: list[Path] = []
        if isinstance(source_paths, (list, tuple)):
            raw_items = [str(p).strip() for p in source_paths if str(p).strip()]
        else:
            raw_text = str(source_paths or "").strip()
            if not raw_text:
                raise ValueError("source_paths must not be empty")
            single = Path(raw_text).expanduser()
            if single.is_dir():
                files = sorted(
                    p
                    for p in single.iterdir()
                    if p.is_file()
                    and p.suffix.lower() in {".xlsx", ".xlsm"}
                    and not p.name.startswith("~$")
                )
                if not files:
                    raise FileNotFoundError(f"No .xlsx/.xlsm files found in directory: {single}")
                return [p.resolve() for p in files]
            raw_items = [part.strip() for part in re.split(r"[\r\n,;]+", raw_text) if part.strip()]

        for item in raw_items:
            p = Path(item).expanduser()
            if p.is_dir():
                for child in sorted(p.iterdir()):
                    if (
                        child.is_file()
                        and child.suffix.lower() in {".xlsx", ".xlsm"}
                        and not child.name.startswith("~$")
                    ):
                        candidates.append(child.resolve())
            elif p.is_file():
                candidates.append(p.resolve())
            else:
                raise FileNotFoundError(f"Excel file or directory not found: {item}")

        if not candidates:
            raise ValueError("No valid Excel files resolved from source_paths")
        return candidates

    @staticmethod
    def _parse_sheet_names(sheet_names: str | list[str] | None) -> list[str]:
        if sheet_names is None:
            return []
        if isinstance(sheet_names, (list, tuple)):
            return [str(s).strip() for s in sheet_names if str(s).strip()]
        text = str(sheet_names).strip()
        if not text:
            return []
        return [part.strip() for part in re.split(r"[\r\n,，;；]+", text) if part.strip()]

    @staticmethod
    @atomicMg.atomic("ExcelOps", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def merge_excel_files(
        source_paths: str | list[str],
        output_path: str,
        merge_mode: str = "append_rows",
        sheet_name: str = "",
        target_sheet_name: str = "Merged",
        has_header: bool = True,
        add_source_column: bool = False,
        include_all_sheets: bool = False,
    ) -> dict[str, Any]:
        """合并多个 Excel 文件（支持按行纵向追加到单表，或按独立工作表合并到同一工作簿）。"""
        mode = str(merge_mode or "append_rows").strip().lower()
        if mode not in {"append_rows", "separate_sheets"}:
            raise ValueError("merge_mode must be 'append_rows' or 'separate_sheets'")

        files = ExcelOps._resolve_source_excel_files(source_paths)
        out_path = Path(str(output_path)).expanduser().resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)

        openpyxl = _load_openpyxl()
        out_wb = openpyxl.Workbook()
        default_ws = out_wb.active

        if mode == "append_rows":
            ws_title = ExcelOps._sanitize_sheet_name(target_sheet_name or "Merged", fallback="Merged")
            default_ws.title = ws_title
            header_written = False
            total_data_rows = 0
            merged_sources: list[str] = []

            for fpath in files:
                src_wb = openpyxl.load_workbook(str(fpath), data_only=True)
                try:
                    if include_all_sheets:
                        target_sheets = [src_wb[name] for name in src_wb.sheetnames]
                    elif sheet_name:
                        if sheet_name not in src_wb.sheetnames:
                            continue
                        target_sheets = [src_wb[sheet_name]]
                    else:
                        target_sheets = [src_wb.active]

                    for ws in target_sheets:
                        rows = [list(r) for r in ws.iter_rows(values_only=True)]
                        rows = [r for r in rows if any(cell is not None and cell != "" for cell in r)]
                        if not rows:
                            continue
                        if has_header:
                            hdr = rows[0]
                            data_rows = rows[1:]
                            if not header_written:
                                out_hdr = hdr + (["来源文件"] if add_source_column else [])
                                default_ws.append(out_hdr)
                                header_written = True
                        else:
                            data_rows = rows
                        for row in data_rows:
                            out_row = row + ([fpath.name] if add_source_column else [])
                            default_ws.append(out_row)
                            total_data_rows += 1
                    merged_sources.append(str(fpath))
                finally:
                    src_wb.close()

            out_wb.save(str(out_path))
            out_wb.close()
            return {
                "ok": True,
                "merge_mode": mode,
                "output_path": str(out_path),
                "target_sheet_name": ws_title,
                "file_count": len(merged_sources),
                "total_rows": total_data_rows,
                "header_written": header_written,
                "source_files": merged_sources,
            }

        # separate_sheets mode
        out_wb.remove(default_ws)
        used_names: set[str] = set()
        created_sheets: list[str] = []
        total_rows = 0

        for fpath in files:
            src_wb = openpyxl.load_workbook(str(fpath), data_only=True)
            try:
                if include_all_sheets:
                    sheet_objs = [src_wb[name] for name in src_wb.sheetnames]
                elif sheet_name:
                    if sheet_name not in src_wb.sheetnames:
                        continue
                    sheet_objs = [src_wb[sheet_name]]
                else:
                    sheet_objs = [src_wb.active]

                for ws in sheet_objs:
                    base = f"{fpath.stem}_{ws.title}" if include_all_sheets and len(sheet_objs) > 1 else fpath.stem
                    new_title = ExcelOps._unique_sheet_name(base, used_names, fallback="Sheet")
                    dst_ws = out_wb.create_sheet(title=new_title)
                    for row in ws.iter_rows(values_only=True):
                        dst_ws.append(list(row))
                        total_rows += 1
                    created_sheets.append(new_title)
            finally:
                src_wb.close()

        if not created_sheets:
            out_wb.create_sheet(title="Merged")

        out_wb.save(str(out_path))
        out_wb.close()
        return {
            "ok": True,
            "merge_mode": mode,
            "output_path": str(out_path),
            "file_count": len(files),
            "created_sheets": created_sheets,
            "total_rows": total_rows,
        }

    @staticmethod
    @atomicMg.atomic("ExcelOps", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def merge_sheets(
        excel: Any,
        sheet_names: str | list[str] = "",
        target_sheet_name: str = "合并结果",
        output_path: str = "",
        has_header: bool = True,
        add_source_sheet_column: bool = False,
    ) -> dict[str, Any]:
        """将同一个 Excel 工作簿中的多个工作表纵向合并到一个目标工作表。"""
        src_path = ExcelOps._resolve_workbook_path(excel)
        save_path = Path(output_path).expanduser().resolve() if str(output_path or "").strip() else src_path
        save_path.parent.mkdir(parents=True, exist_ok=True)

        openpyxl = _load_openpyxl()
        wb = openpyxl.load_workbook(str(src_path))
        try:
            target_title = ExcelOps._sanitize_sheet_name(target_sheet_name or "合并结果", fallback="合并结果")
            requested = ExcelOps._parse_sheet_names(sheet_names)
            if requested:
                missing = [name for name in requested if name not in wb.sheetnames]
                if missing:
                    raise ValueError(f"Worksheets not found: {missing}")
                source_names = [name for name in requested if name != target_title]
            else:
                source_names = [name for name in wb.sheetnames if name != target_title]

            if not source_names:
                raise ValueError("No source worksheets available to merge")

            merged_rows: list[list[Any]] = []
            header_written = False
            data_row_count = 0

            for sname in source_names:
                ws = wb[sname]
                rows = [list(r) for r in ws.iter_rows(values_only=True)]
                rows = [r for r in rows if any(cell is not None and cell != "" for cell in r)]
                if not rows:
                    continue
                if has_header:
                    hdr = rows[0]
                    data_rows = rows[1:]
                    if not header_written:
                        merged_rows.append(hdr + (["来源工作表"] if add_source_sheet_column else []))
                        header_written = True
                else:
                    data_rows = rows
                for row in data_rows:
                    merged_rows.append(row + ([sname] if add_source_sheet_column else []))
                    data_row_count += 1

            if target_title in wb.sheetnames:
                del wb[target_title]
            dst_ws = wb.create_sheet(title=target_title)
            for row in merged_rows:
                dst_ws.append(row)

            wb.save(str(save_path))
            return {
                "ok": True,
                "output_path": str(save_path),
                "target_sheet_name": target_title,
                "merged_sheets": source_names,
                "sheet_count": len(source_names),
                "total_rows": data_row_count,
                "header_written": header_written,
            }
        finally:
            wb.close()

    @staticmethod
    @atomicMg.atomic("ExcelOps", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def split_sheet(
        excel: Any,
        sheet_name: str = "",
        split_mode: str = "by_column",
        split_column: str | int = "A",
        rows_per_chunk: int = 100,
        output_mode: str = "sheets",
        output_dir: str = "",
        has_header: bool = True,
        output_path: str = "",
    ) -> dict[str, Any]:
        """按指定列的值或按固定行数将工作表拆分为多个工作表或多个独立 Excel 文件。"""
        mode = str(split_mode or "by_column").strip().lower()
        if mode not in {"by_column", "by_rows"}:
            raise ValueError("split_mode must be 'by_column' or 'by_rows'")
        out_mode = str(output_mode or "sheets").strip().lower()
        if out_mode not in {"sheets", "files"}:
            raise ValueError("output_mode must be 'sheets' or 'files'")

        src_path = ExcelOps._resolve_workbook_path(excel)
        openpyxl = _load_openpyxl()
        wb = openpyxl.load_workbook(str(src_path))
        try:
            if sheet_name:
                if sheet_name not in wb.sheetnames:
                    raise ValueError(f"Worksheet not found: {sheet_name}")
                ws = wb[sheet_name]
            else:
                ws = wb.active

            all_rows = [list(r) for r in ws.iter_rows(values_only=True)]
            all_rows = [r for r in all_rows if any(cell is not None and cell != "" for cell in r)]
            if not all_rows:
                return {
                    "ok": True,
                    "split_mode": mode,
                    "output_mode": out_mode,
                    "group_count": 0,
                    "outputs": [],
                }

            header_row = all_rows[0] if has_header else None
            data_rows = all_rows[1:] if has_header else all_rows

            groups: list[tuple[str, list[list[Any]]]] = []
            if mode == "by_column":
                col_idx: int | None = None
                if has_header and header_row is not None and isinstance(split_column, str):
                    stripped = split_column.strip()
                    for idx, h in enumerate(header_row):
                        if str(h or "").strip() == stripped:
                            col_idx = idx
                            break
                if col_idx is None:
                    col_idx = _col_to_index(split_column) - 1

                grouped: dict[str, list[list[Any]]] = {}
                for row in data_rows:
                    raw_val = row[col_idx] if col_idx < len(row) else None
                    key = str(raw_val).strip() if raw_val not in (None, "") else "空值"
                    grouped.setdefault(key, []).append(row)
                groups = list(grouped.items())
            else:
                chunk_size = int(rows_per_chunk)
                if chunk_size < 1:
                    raise ValueError("rows_per_chunk must be >= 1")
                for part_idx, start in enumerate(range(0, len(data_rows), chunk_size), start=1):
                    groups.append((f"Part{part_idx}", data_rows[start : start + chunk_size]))

            if out_mode == "sheets":
                save_path = Path(output_path).expanduser().resolve() if str(output_path or "").strip() else src_path
                save_path.parent.mkdir(parents=True, exist_ok=True)
                existing_names = set(wb.sheetnames)
                created_sheets: list[str] = []
                for gname, grows in groups:
                    new_title = ExcelOps._unique_sheet_name(gname, existing_names, fallback="Split")
                    dst_ws = wb.create_sheet(title=new_title)
                    if header_row is not None:
                        dst_ws.append(header_row)
                    for row in grows:
                        dst_ws.append(row)
                    created_sheets.append(new_title)
                wb.save(str(save_path))
                return {
                    "ok": True,
                    "split_mode": mode,
                    "output_mode": out_mode,
                    "output_path": str(save_path),
                    "group_count": len(created_sheets),
                    "outputs": created_sheets,
                }

            # output_mode == "files"
            out_folder = Path(output_dir).expanduser().resolve() if str(output_dir or "").strip() else src_path.parent
            out_folder.mkdir(parents=True, exist_ok=True)
            created_files: list[str] = []
            used_stems: set[str] = set()
            for gname, grows in groups:
                safe_group = re.sub(r'[<>:"/\\|?*]+', "_", gname).strip(" .") or "Split"
                stem = f"{src_path.stem}_{safe_group}"
                final_stem = stem
                suffix_idx = 2
                while final_stem.lower() in used_stems:
                    final_stem = f"{stem}_{suffix_idx}"
                    suffix_idx += 1
                used_stems.add(final_stem.lower())

                out_file = out_folder / f"{final_stem}.xlsx"
                new_wb = openpyxl.Workbook()
                new_ws = new_wb.active
                new_ws.title = ExcelOps._sanitize_sheet_name(gname, fallback="Sheet1")
                if header_row is not None:
                    new_ws.append(header_row)
                for row in grows:
                    new_ws.append(row)
                new_wb.save(str(out_file))
                new_wb.close()
                created_files.append(str(out_file))

            return {
                "ok": True,
                "split_mode": mode,
                "output_mode": out_mode,
                "output_dir": str(out_folder),
                "group_count": len(created_files),
                "outputs": created_files,
            }
        finally:
            wb.close()
