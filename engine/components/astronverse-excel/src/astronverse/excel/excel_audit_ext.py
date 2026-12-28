"""Excel formula error auditing, workbook structural profiling, and cell-level diff extension."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from astronverse.actionlib import AtomicLevel
from astronverse.actionlib.atomic import atomicMg

EXCEL_ERROR_TOKENS = frozenset(
    {
        "#REF!",
        "#DIV/0!",
        "#VALUE!",
        "#N/A",
        "#NAME?",
        "#NUM!",
        "#NULL!",
        "#SPILL!",
        "#CALC!",
    }
)
EXTERNAL_LINK_RE = re.compile(r"\[[^\]]+\.xlsx?\]", re.IGNORECASE)


class ExcelAuditExt:
    """Audit Excel workbooks for formula errors, broken links, and template preservation diffs."""

    @staticmethod
    @atomicMg.atomic(
        "ExcelAuditExt",
        inputList=[atomicMg.param("file_path", types="Str")],
        outputList=[atomicMg.param("audit_report", types="Dict")],
    )
    def audit_workbook_formulas(file_path: str) -> dict[str, Any]:
        """Scan every sheet in an .xlsx workbook for formula errors, external links, and uncached formulas."""
        import openpyxl

        p = Path(file_path)
        if not p.is_file():
            raise FileNotFoundError(f"Excel workbook not found: {file_path}")

        wb_formulas = openpyxl.load_workbook(p, data_only=False)
        wb_values = openpyxl.load_workbook(p, data_only=True)

        formula_errors: list[dict[str, Any]] = []
        external_links: list[dict[str, Any]] = []
        uncached_formulas: list[dict[str, Any]] = []
        total_formulas = 0
        sheet_summaries: list[dict[str, Any]] = []

        try:
            for name in wb_formulas.sheetnames:
                ws_f = wb_formulas[name]
                ws_v = wb_values[name]
                sheet_formulas = 0
                sheet_errors = 0

                for row in ws_f.iter_rows():
                    for cell in row:
                        fval = cell.value
                        vval = ws_v[cell.coordinate].value
                        is_formula = isinstance(fval, str) and fval.startswith("=")
                        if is_formula:
                            total_formulas += 1
                            sheet_formulas += 1
                            if EXTERNAL_LINK_RE.search(fval):
                                external_links.append({"sheet": name, "cell": cell.coordinate, "formula": fval})
                            if vval is None:
                                uncached_formulas.append({"sheet": name, "cell": cell.coordinate, "formula": fval})

                        for candidate in (fval, vval):
                            if isinstance(candidate, str) and candidate.strip().upper() in EXCEL_ERROR_TOKENS:
                                sheet_errors += 1
                                formula_errors.append(
                                    {
                                        "sheet": name,
                                        "cell": cell.coordinate,
                                        "error": candidate.strip().upper(),
                                        "formula": fval if is_formula else None,
                                    }
                                )
                                break

                sheet_summaries.append(
                    {
                        "sheet": name,
                        "rows": ws_f.max_row or 0,
                        "cols": ws_f.max_column or 0,
                        "formulas": sheet_formulas,
                        "errors": sheet_errors,
                        "merged_ranges": len(ws_f.merged_cells.ranges),
                    }
                )
        finally:
            wb_formulas.close()
            wb_values.close()

        return {
            "passed": len(formula_errors) == 0,
            "file_path": str(p),
            "sheet_count": len(sheet_summaries),
            "total_formulas": total_formulas,
            "error_count": len(formula_errors),
            "external_link_count": len(external_links),
            "uncached_formula_count": len(uncached_formulas),
            "formula_errors": formula_errors[:200],
            "external_links": external_links[:100],
            "uncached_formulas": uncached_formulas[:100],
            "sheets": sheet_summaries,
        }

    @staticmethod
    @atomicMg.atomic(
        "ExcelAuditExt",
        inputList=[
            atomicMg.param("before_path", types="Str"),
            atomicMg.param("after_path", types="Str"),
            atomicMg.param("max_diffs", types="Int", required=False, level=AtomicLevel.ADVANCED),
        ],
        outputList=[atomicMg.param("diff_report", types="Dict")],
    )
    def diff_workbooks(before_path: str, after_path: str, max_diffs: int = 500) -> dict[str, Any]:
        """Compare two Excel workbooks cell-by-cell and flag accidental formula overwrites."""
        import openpyxl

        p1, p2 = Path(before_path), Path(after_path)
        if not p1.is_file():
            raise FileNotFoundError(f"Before workbook not found: {before_path}")
        if not p2.is_file():
            raise FileNotFoundError(f"After workbook not found: {after_path}")

        wb1 = openpyxl.load_workbook(p1, data_only=False)
        wb2 = openpyxl.load_workbook(p2, data_only=False)
        limit = max(1, int(max_diffs))

        try:
            s1, s2 = set(wb1.sheetnames), set(wb2.sheetnames)
            added_sheets = sorted(s2 - s1)
            removed_sheets = sorted(s1 - s2)
            common_sheets = [s for s in wb1.sheetnames if s in s2]

            diffs: list[dict[str, Any]] = []
            formula_overwrites: list[dict[str, Any]] = []
            total_diffs = 0

            for sname in common_sheets:
                ws1, ws2 = wb1[sname], wb2[sname]
                max_r = max(ws1.max_row or 0, ws2.max_row or 0)
                max_c = max(ws1.max_column or 0, ws2.max_column or 0)
                for r in range(1, max_r + 1):
                    for c in range(1, max_c + 1):
                        v1 = ws1.cell(r, c).value
                        v2 = ws2.cell(r, c).value
                        if v1 != v2:
                            total_diffs += 1
                            coord = ws1.cell(r, c).coordinate
                            was_formula = isinstance(v1, str) and v1.startswith("=")
                            is_formula = isinstance(v2, str) and v2.startswith("=")
                            entry = {"sheet": sname, "cell": coord, "before": v1, "after": v2}
                            if was_formula and not is_formula:
                                formula_overwrites.append(entry)
                            if len(diffs) < limit:
                                diffs.append(entry)
        finally:
            wb1.close()
            wb2.close()

        return {
            "identical": total_diffs == 0 and not added_sheets and not removed_sheets,
            "added_sheets": added_sheets,
            "removed_sheets": removed_sheets,
            "total_cell_diffs": total_diffs,
            "formula_overwrites": formula_overwrites[:100],
            "diffs": diffs,
            "truncated": total_diffs > limit,
        }

    @staticmethod
    @atomicMg.atomic(
        "ExcelAuditExt",
        inputList=[atomicMg.param("file_path", types="Str")],
        outputList=[atomicMg.param("profile", types="Dict")],
    )
    def workbook_profile(file_path: str) -> dict[str, Any]:
        """Inspect workbook sheet dimensions, header rows, and size without modifying the file."""
        import openpyxl

        p = Path(file_path)
        if not p.is_file():
            raise FileNotFoundError(f"Excel workbook not found: {file_path}")

        wb = openpyxl.load_workbook(p, read_only=True, data_only=True)
        sheets: list[dict[str, Any]] = []
        try:
            for name in wb.sheetnames:
                ws = wb[name]
                first_row: list[Any] = []
                for row in ws.iter_rows(min_row=1, max_row=1, values_only=True):
                    first_row = [str(v) if v is not None else "" for v in row[:30]]
                    break
                sheets.append(
                    {
                        "sheet": name,
                        "rows": ws.max_row or 0,
                        "cols": ws.max_column or 0,
                        "header_preview": first_row,
                    }
                )
        finally:
            wb.close()

        return {
            "file_path": str(p),
            "bytes": p.stat().st_size,
            "sheet_count": len(sheets),
            "sheets": sheets,
        }
