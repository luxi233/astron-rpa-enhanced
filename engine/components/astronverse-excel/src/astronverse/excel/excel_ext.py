"""Excel 扩展指令集（41 条指令）.

Clean-room openpyxl-based implementation (with optional Windows COM hooks
for VBA macro execution, PivotTable live refresh, and Slicer control)
covering all 41 Excel 扩展 instructions.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union

import openpyxl
from openpyxl.comments import Comment
from openpyxl.drawing.image import Image as XLImage
from openpyxl.formula.translate import Translator
from openpyxl.styles import Alignment, Font
from openpyxl.utils import column_index_from_string, get_column_letter, range_boundaries

from astronverse.actionlib.atomic import atomicMg


def _resolve_excel_path(excel: Any) -> str:
    if isinstance(excel, (str, Path)):
        return str(excel)
    for attr in ("file_path", "path", "FullName"):
        val = getattr(excel, attr, None)
        if isinstance(val, str) and val:
            return val
    if isinstance(excel, dict) and excel.get("file_path"):
        return str(excel["file_path"])
    raise TypeError(f"Unsupported excel handle: {type(excel).__name__}")


def _load_wb_ws(
    excel: Any,
    sheet_name: str = "",
    data_only: bool = False,
) -> Tuple[openpyxl.Workbook, Any, str]:
    path = _resolve_excel_path(excel)
    if not os.path.exists(path):
        raise FileNotFoundError(f"Excel file not found: {path}")
    wb = openpyxl.load_workbook(path, data_only=data_only)
    if sheet_name:
        if sheet_name not in wb.sheetnames:
            raise KeyError(f"Sheet not found: {sheet_name}")
        ws = wb[sheet_name]
    else:
        ws = wb.active
    return wb, ws, path


def _save_wb(wb: openpyxl.Workbook, src_path: str, output_path: str = "") -> str:
    out = str(output_path or src_path)
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    wb.save(out)
    return out


def _parse_range_bounds(ws: Any, cell_range: str = "") -> Tuple[int, int, int, int]:
    """Return (min_col, min_row, max_col, max_row)."""
    if not cell_range or not str(cell_range).strip():
        return 1, 1, max(1, ws.max_column), max(1, ws.max_row)
    rng = str(cell_range).strip()
    if ":" not in rng:
        rng = f"{rng}:{rng}"
    return range_boundaries(rng)


def _col_to_idx(col: Union[int, str]) -> int:
    if isinstance(col, int):
        return col
    s = str(col).strip()
    if s.isdigit():
        return int(s)
    return column_index_from_string(s.upper())


def _normalize_hex(color: str) -> str:
    s = str(color or "").strip().lstrip("#").upper()
    if len(s) == 8:
        s = s[2:]
    return s


def _cell_fill_hex(cell: Any) -> str:
    fill = getattr(cell, "fill", None)
    if not fill or getattr(fill, "fill_type", None) in (None, "none"):
        return ""
    fg = getattr(fill, "fgColor", None) or getattr(fill, "start_color", None)
    if fg is None:
        return ""
    rgb = getattr(fg, "rgb", None)
    if isinstance(rgb, str) and rgb and rgb != "00000000":
        return "#" + _normalize_hex(rgb)
    return ""


def _image_anchor_cell(img: Any) -> Tuple[Optional[int], Optional[int]]:
    """Return 1-based (row, col) of an openpyxl image anchor if available."""
    anchor = getattr(img, "anchor", None)
    if isinstance(anchor, str):
        m = re.match(r"^([A-Za-z]+)(\d+)$", anchor.strip())
        if m:
            return int(m.group(2)), column_index_from_string(m.group(1).upper())
    frm = getattr(anchor, "_from", None)
    if frm is not None:
        return int(frm.row) + 1, int(frm.col) + 1
    return None, None


def _match_filter(cell_val: Any, operator: str, value: Any) -> bool:
    op = str(operator or "==").strip().lower()
    if op in ("==", "=", "eq", "等于"):
        return cell_val == value or str(cell_val) == str(value)
    if op in ("!=", "<>", "ne", "不等于"):
        return not (cell_val == value or str(cell_val) == str(value))
    if op in (">", "gt", "大于"):
        return cell_val is not None and float(cell_val) > float(value)
    if op in (">=", "ge", "gte", "大于等于"):
        return cell_val is not None and float(cell_val) >= float(value)
    if op in ("<", "lt", "小于"):
        return cell_val is not None and float(cell_val) < float(value)
    if op in ("<=", "le", "lte", "小于等于"):
        return cell_val is not None and float(cell_val) <= float(value)
    if op in ("contains", "包含"):
        return cell_val is not None and str(value) in str(cell_val)
    if op in ("not_contains", "不包含"):
        return cell_val is None or str(value) not in str(cell_val)
    if op in ("in", "在列表中"):
        vals = value if isinstance(value, (list, tuple, set)) else [v.strip() for v in str(value).split(",")]
        return cell_val in vals or str(cell_val) in [str(v) for v in vals]
    if op in ("isnull", "为空"):
        return cell_val is None or str(cell_val) == ""
    if op in ("notnull", "不为空"):
        return cell_val is not None and str(cell_val) != ""
    raise ValueError(f"Unsupported filter operator: {operator}")


class ExcelExt:
    """Excel 扩展指令集（41 条指令）."""

    # 1. 读取单元格注释
    @staticmethod
    @atomicMg.atomic("ExcelExt", inputList=[], outputList=[atomicMg.param("comment", types="Dict")])
    def read_cell_comment(excel: Any, cell: str, sheet_name: str = "") -> Dict[str, Any]:
        _, ws, _ = _load_wb_ws(excel, sheet_name)
        c = ws[cell.upper()]
        if c.comment is None:
            return {"cell": cell.upper(), "has_comment": False, "text": "", "author": ""}
        return {
            "cell": cell.upper(),
            "has_comment": True,
            "text": c.comment.text or "",
            "author": c.comment.author or "",
        }

    # 2. 新建注释
    @staticmethod
    @atomicMg.atomic("ExcelExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def new_comment(
        excel: Any,
        cell: str,
        text: str,
        author: str = "AstronRPA",
        sheet_name: str = "",
        output_path: str = "",
    ) -> Dict[str, Any]:
        wb, ws, src_path = _load_wb_ws(excel, sheet_name)
        ws[cell.upper()].comment = Comment(str(text), str(author))
        out = _save_wb(wb, src_path, output_path)
        return {"cell": cell.upper(), "text": str(text), "author": str(author), "output_path": out}

    # 3. 执行文本宏
    @staticmethod
    @atomicMg.atomic("ExcelExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def execute_text_macro(
        excel: Any,
        vba_code: str,
        macro_name: str,
        args: Optional[List[Any]] = None,
        _macro_runner: Optional[Callable[[str, str, str, List[Any]], Any]] = None,
    ) -> Dict[str, Any]:
        src_path = _resolve_excel_path(excel)
        call_args = list(args or [])
        if _macro_runner is not None:
            ret = _macro_runner(src_path, vba_code, macro_name, call_args)
            return {"ok": True, "macro_name": macro_name, "return_value": ret, "engine": "custom"}
        try:
            import win32com.client  # type: ignore

            app = win32com.client.Dispatch("Excel.Application")
            app.Visible = False
            wb = app.Workbooks.Open(os.path.abspath(src_path))
            try:
                comp = wb.VBProject.VBComponents.Add(1)
                comp.CodeModule.AddFromString(vba_code)
                ret = app.Run(macro_name, *call_args)
                wb.Save()
                return {"ok": True, "macro_name": macro_name, "return_value": ret, "engine": "excel_com"}
            finally:
                wb.Close(SaveChanges=False)
                app.Quit()
        except ImportError as exc:
            raise RuntimeError(
                "Executing VBA text macros requires Windows Excel COM (pywin32) or a custom _macro_runner."
            ) from exc

    # 4. 刷新透视表
    @staticmethod
    @atomicMg.atomic("ExcelExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def refresh_pivot_table(
        excel: Any,
        sheet_name: str = "",
        pivot_name: str = "",
        output_path: str = "",
    ) -> Dict[str, Any]:
        wb, ws, src_path = _load_wb_ws(excel, sheet_name)
        sheets = [ws] if sheet_name else [wb[s] for s in wb.sheetnames]
        refreshed = 0
        for s in sheets:
            for pv in getattr(s, "_pivots", []) or []:
                if pivot_name and getattr(pv, "name", "") != pivot_name:
                    continue
                if getattr(pv, "cache", None) is not None:
                    pv.cache.refreshOnLoad = True
                    refreshed += 1
        out = _save_wb(wb, src_path, output_path)
        return {"refreshed_count": refreshed, "output_path": out, "refresh_on_load": True}

    # 5. 单元格填充图片
    @staticmethod
    @atomicMg.atomic("ExcelExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def fill_cell_image(
        excel: Any,
        cell: str,
        image_path: str,
        sheet_name: str = "",
        col_width: Optional[float] = None,
        row_height: Optional[float] = None,
        output_path: str = "",
    ) -> Dict[str, Any]:
        if not os.path.exists(image_path):
            raise FileNotFoundError(f"Image not found: {image_path}")
        wb, ws, src_path = _load_wb_ws(excel, sheet_name)
        coord = cell.upper()
        m = re.match(r"^([A-Z]+)(\d+)$", coord)
        if not m:
            raise ValueError(f"Invalid cell coordinate: {cell}")
        col_letter, row_idx = m.group(1), int(m.group(2))
        if col_width is not None:
            ws.column_dimensions[col_letter].width = float(col_width)
        if row_height is not None:
            ws.row_dimensions[row_idx].height = float(row_height)
        cw = ws.column_dimensions[col_letter].width or 14.0
        rh = ws.row_dimensions[row_idx].height or 20.0
        img = XLImage(image_path)
        img.width = max(12, int(cw * 7.2))
        img.height = max(12, int(rh * 1.33))
        ws.add_image(img, coord)
        out = _save_wb(wb, src_path, output_path)
        return {"cell": coord, "image_path": image_path, "output_path": out}

    # 6. 筛选
    @staticmethod
    @atomicMg.atomic("ExcelExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def filter_range(
        excel: Any,
        column: Union[int, str],
        operator: str = "==",
        value: Any = None,
        cell_range: str = "",
        has_header: bool = True,
        sheet_name: str = "",
        output_path: str = "",
    ) -> Dict[str, Any]:
        wb, ws, src_path = _load_wb_ws(excel, sheet_name)
        c1, r1, c2, r2 = _parse_range_bounds(ws, cell_range)
        col_idx = _col_to_idx(column)
        ws.auto_filter.ref = f"{get_column_letter(c1)}{r1}:{get_column_letter(c2)}{r2}"
        start_row = r1 + 1 if has_header else r1
        matched_rows: List[int] = []
        hidden_rows = 0
        for r in range(start_row, r2 + 1):
            val = ws.cell(row=r, column=col_idx).value
            if _match_filter(val, operator, value):
                ws.row_dimensions[r].hidden = False
                matched_rows.append(r)
            else:
                ws.row_dimensions[r].hidden = True
                hidden_rows += 1
        out = _save_wb(wb, src_path, output_path)
        return {
            "matched_rows": matched_rows,
            "matched_count": len(matched_rows),
            "hidden_count": hidden_rows,
            "output_path": out,
        }

    # 7. 清除筛选
    @staticmethod
    @atomicMg.atomic("ExcelExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def clear_filter(excel: Any, sheet_name: str = "", output_path: str = "") -> Dict[str, Any]:
        wb, ws, src_path = _load_wb_ws(excel, sheet_name)
        ws.auto_filter.ref = None
        unhidden = 0
        for r in range(1, ws.max_row + 1):
            if ws.row_dimensions[r].hidden:
                ws.row_dimensions[r].hidden = False
                unhidden += 1
        out = _save_wb(wb, src_path, output_path)
        return {"cleared": True, "unhidden_rows": unhidden, "output_path": out}

    # 8. 批量向下填充(公式)
    @staticmethod
    @atomicMg.atomic("ExcelExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def batch_fill_down_formula(
        excel: Any,
        source_cell: str,
        end_row: int,
        sheet_name: str = "",
        output_path: str = "",
    ) -> Dict[str, Any]:
        wb, ws, src_path = _load_wb_ws(excel, sheet_name)
        coord = source_cell.upper()
        c_idx, r_start, _, _ = range_boundaries(f"{coord}:{coord}")
        col_letter = get_column_letter(c_idx)
        formula = ws[coord].value
        filled = 0
        for r in range(r_start + 1, int(end_row) + 1):
            dst = f"{col_letter}{r}"
            if isinstance(formula, str) and formula.startswith("="):
                ws[dst].value = Translator(formula, origin=coord).translate_formula(dst)
            else:
                ws[dst].value = formula
            filled += 1
        out = _save_wb(wb, src_path, output_path)
        return {"source_cell": coord, "filled_cells": filled, "output_path": out}

    # 9. 批量向右填充(公式)
    @staticmethod
    @atomicMg.atomic("ExcelExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def batch_fill_right_formula(
        excel: Any,
        source_cell: str,
        end_column: Union[int, str],
        sheet_name: str = "",
        output_path: str = "",
    ) -> Dict[str, Any]:
        wb, ws, src_path = _load_wb_ws(excel, sheet_name)
        coord = source_cell.upper()
        c_start, r_idx, _, _ = range_boundaries(f"{coord}:{coord}")
        c_end = _col_to_idx(end_column)
        formula = ws[coord].value
        filled = 0
        for c in range(c_start + 1, c_end + 1):
            dst = f"{get_column_letter(c)}{r_idx}"
            if isinstance(formula, str) and formula.startswith("="):
                ws[dst].value = Translator(formula, origin=coord).translate_formula(dst)
            else:
                ws[dst].value = formula
            filled += 1
        out = _save_wb(wb, src_path, output_path)
        return {"source_cell": coord, "filled_cells": filled, "output_path": out}

    # 10. 自动向下填充
    @staticmethod
    @atomicMg.atomic("ExcelExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def auto_fill_down(
        excel: Any,
        source_cell: str,
        reference_column: Union[int, str] = "",
        sheet_name: str = "",
        output_path: str = "",
    ) -> Dict[str, Any]:
        wb, ws, src_path = _load_wb_ws(excel, sheet_name)
        coord = source_cell.upper()
        c_idx, r_start, _, _ = range_boundaries(f"{coord}:{coord}")
        ref_col = _col_to_idx(reference_column) if reference_column else max(1, c_idx - 1)
        last_row = r_start
        for r in range(ws.max_row, r_start, -1):
            if ws.cell(row=r, column=ref_col).value is not None:
                last_row = r
                break
        col_letter = get_column_letter(c_idx)
        val = ws[coord].value
        filled = 0
        for r in range(r_start + 1, last_row + 1):
            dst = f"{col_letter}{r}"
            if isinstance(val, str) and val.startswith("="):
                ws[dst].value = Translator(val, origin=coord).translate_formula(dst)
            else:
                ws[dst].value = val
            filled += 1
        out = _save_wb(wb, src_path, output_path)
        return {"source_cell": coord, "end_row": last_row, "filled_cells": filled, "output_path": out}

    # 11. 区域数字转文本
    @staticmethod
    @atomicMg.atomic("ExcelExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def range_number_to_text(
        excel: Any, cell_range: str = "", sheet_name: str = "", output_path: str = ""
    ) -> Dict[str, Any]:
        wb, ws, src_path = _load_wb_ws(excel, sheet_name)
        c1, r1, c2, r2 = _parse_range_bounds(ws, cell_range)
        converted = 0
        for r in range(r1, r2 + 1):
            for c in range(c1, c2 + 1):
                cell = ws.cell(row=r, column=c)
                if isinstance(cell.value, (int, float)) and not isinstance(cell.value, bool):
                    cell.value = str(cell.value)
                    cell.number_format = "@"
                    converted += 1
        out = _save_wb(wb, src_path, output_path)
        return {"converted_cells": converted, "output_path": out}

    # 12. 区域文本转数字
    @staticmethod
    @atomicMg.atomic("ExcelExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def range_text_to_number(
        excel: Any, cell_range: str = "", sheet_name: str = "", output_path: str = ""
    ) -> Dict[str, Any]:
        wb, ws, src_path = _load_wb_ws(excel, sheet_name)
        c1, r1, c2, r2 = _parse_range_bounds(ws, cell_range)
        converted = 0
        for r in range(r1, r2 + 1):
            for c in range(c1, c2 + 1):
                cell = ws.cell(row=r, column=c)
                if isinstance(cell.value, str):
                    s = cell.value.strip().replace(",", "")
                    if re.fullmatch(r"[+-]?\d+", s):
                        cell.value = int(s)
                        cell.number_format = "General"
                        converted += 1
                    elif re.fullmatch(r"[+-]?\d+\.\d+", s):
                        cell.value = float(s)
                        cell.number_format = "General"
                        converted += 1
        out = _save_wb(wb, src_path, output_path)
        return {"converted_cells": converted, "output_path": out}

    # 13. 读取筛选内容
    @staticmethod
    @atomicMg.atomic("ExcelExt", inputList=[], outputList=[atomicMg.param("rows", types="List")])
    def read_filtered_content(
        excel: Any,
        cell_range: str = "",
        include_header: bool = True,
        sheet_name: str = "",
    ) -> List[List[Any]]:
        _, ws, _ = _load_wb_ws(excel, sheet_name, data_only=True)
        c1, r1, c2, r2 = _parse_range_bounds(ws, cell_range)
        rows: List[List[Any]] = []
        for r in range(r1, r2 + 1):
            if r == r1 and not include_header:
                continue
            if ws.row_dimensions[r].hidden:
                continue
            rows.append([ws.cell(row=r, column=c).value for c in range(c1, c2 + 1)])
        return rows

    # 14. 删除筛选内容
    @staticmethod
    @atomicMg.atomic("ExcelExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def delete_filtered_content(
        excel: Any,
        has_header: bool = True,
        sheet_name: str = "",
        output_path: str = "",
    ) -> Dict[str, Any]:
        wb, ws, src_path = _load_wb_ws(excel, sheet_name)
        start_row = 2 if has_header else 1
        rows_to_delete = [
            r for r in range(start_row, ws.max_row + 1) if not ws.row_dimensions[r].hidden
        ]
        for r in reversed(rows_to_delete):
            ws.delete_rows(r, 1)
        out = _save_wb(wb, src_path, output_path)
        return {"deleted_rows": len(rows_to_delete), "output_path": out}

    # 15. 分列
    @staticmethod
    @atomicMg.atomic("ExcelExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def text_to_columns(
        excel: Any,
        column: Union[int, str],
        delimiter: str = ",",
        start_row: int = 1,
        dest_start_column: Optional[Union[int, str]] = None,
        sheet_name: str = "",
        output_path: str = "",
    ) -> Dict[str, Any]:
        wb, ws, src_path = _load_wb_ws(excel, sheet_name)
        src_col = _col_to_idx(column)
        dst_col = _col_to_idx(dest_start_column) if dest_start_column else src_col
        rows_processed = 0
        max_parts = 0
        for r in range(int(start_row), ws.max_row + 1):
            val = ws.cell(row=r, column=src_col).value
            if val is None:
                continue
            parts = str(val).split(delimiter)
            max_parts = max(max_parts, len(parts))
            for idx, part in enumerate(parts):
                ws.cell(row=r, column=dst_col + idx).value = part.strip()
            rows_processed += 1
        out = _save_wb(wb, src_path, output_path)
        return {"rows_processed": rows_processed, "max_columns": max_parts, "output_path": out}

    # 16. 生成字典(列表拼接)
    @staticmethod
    @atomicMg.atomic("ExcelExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def build_dict_list_concat(
        excel: Any,
        key_column: Union[int, str],
        value_column: Union[int, str],
        has_header: bool = True,
        sheet_name: str = "",
    ) -> Dict[str, List[Any]]:
        _, ws, _ = _load_wb_ws(excel, sheet_name, data_only=True)
        k_col = _col_to_idx(key_column)
        v_col = _col_to_idx(value_column)
        out: Dict[str, List[Any]] = {}
        for r in range(2 if has_header else 1, ws.max_row + 1):
            k = ws.cell(row=r, column=k_col).value
            v = ws.cell(row=r, column=v_col).value
            if k is None:
                continue
            out.setdefault(str(k), []).append(v)
        return out

    # 17. 生成字典(数值累加)
    @staticmethod
    @atomicMg.atomic("ExcelExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def build_dict_sum(
        excel: Any,
        key_column: Union[int, str],
        value_column: Union[int, str],
        has_header: bool = True,
        sheet_name: str = "",
    ) -> Dict[str, float]:
        _, ws, _ = _load_wb_ws(excel, sheet_name, data_only=True)
        k_col = _col_to_idx(key_column)
        v_col = _col_to_idx(value_column)
        out: Dict[str, float] = {}
        for r in range(2 if has_header else 1, ws.max_row + 1):
            k = ws.cell(row=r, column=k_col).value
            v = ws.cell(row=r, column=v_col).value
            if k is None or v is None:
                continue
            try:
                num = float(str(v).replace(",", ""))
            except ValueError:
                continue
            key_str = str(k)
            out[key_str] = round(out.get(key_str, 0.0) + num, 6)
        return out

    # 18. 区域截图
    @staticmethod
    @atomicMg.atomic("ExcelExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def screenshot_range(
        excel: Any,
        output_image_path: str,
        cell_range: str = "",
        sheet_name: str = "",
        cell_width_px: int = 120,
        cell_height_px: int = 32,
    ) -> Dict[str, Any]:
        from PIL import Image, ImageDraw  # type: ignore

        _, ws, _ = _load_wb_ws(excel, sheet_name, data_only=True)
        c1, r1, c2, r2 = _parse_range_bounds(ws, cell_range)
        n_cols = c2 - c1 + 1
        n_rows = r2 - r1 + 1
        width = n_cols * int(cell_width_px) + 2
        height = n_rows * int(cell_height_px) + 2
        img = Image.new("RGB", (width, height), color=(255, 255, 255))
        draw = ImageDraw.Draw(img)

        for ri, r in enumerate(range(r1, r2 + 1)):
            for ci, c in enumerate(range(c1, c2 + 1)):
                x0 = ci * int(cell_width_px)
                y0 = ri * int(cell_height_px)
                x1 = x0 + int(cell_width_px)
                y1 = y0 + int(cell_height_px)
                cell = ws.cell(row=r, column=c)
                bg = _cell_fill_hex(cell)
                if bg:
                    fill_rgb = tuple(int(bg[i : i + 2], 16) for i in (1, 3, 5))
                    draw.rectangle([x0, y0, x1, y1], fill=fill_rgb)
                draw.rectangle([x0, y0, x1, y1], outline=(210, 210, 210))
                txt = "" if cell.value is None else str(cell.value)
                draw.text((x0 + 6, y0 + 8), txt[:24], fill=(20, 20, 20))

        out = Path(output_image_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        img.save(str(out))
        return {"output_image_path": str(out), "width": width, "height": height, "rows": n_rows, "cols": n_cols}

    # 19. 查找数据所在列
    @staticmethod
    @atomicMg.atomic("ExcelExt", inputList=[], outputList=[atomicMg.param("columns", types="List")])
    def find_data_column(
        excel: Any,
        target_value: Any,
        exact_match: bool = True,
        sheet_name: str = "",
    ) -> List[Dict[str, Any]]:
        _, ws, _ = _load_wb_ws(excel, sheet_name, data_only=True)
        seen = set()
        matches: List[Dict[str, Any]] = []
        for r in range(1, ws.max_row + 1):
            for c in range(1, ws.max_column + 1):
                val = ws.cell(row=r, column=c).value
                hit = (
                    (val == target_value or str(val) == str(target_value))
                    if exact_match
                    else (val is not None and str(target_value) in str(val))
                )
                if hit and c not in seen:
                    seen.add(c)
                    matches.append({"column_index": c, "column_letter": get_column_letter(c), "first_row": r})
        return matches

    # 20. 查找数据所在行
    @staticmethod
    @atomicMg.atomic("ExcelExt", inputList=[], outputList=[atomicMg.param("rows", types="List")])
    def find_data_row(
        excel: Any,
        target_value: Any,
        column: Optional[Union[int, str]] = None,
        exact_match: bool = True,
        sheet_name: str = "",
    ) -> List[int]:
        _, ws, _ = _load_wb_ws(excel, sheet_name, data_only=True)
        cols = [_col_to_idx(column)] if column else list(range(1, ws.max_column + 1))
        matched_rows: List[int] = []
        for r in range(1, ws.max_row + 1):
            for c in cols:
                val = ws.cell(row=r, column=c).value
                hit = (
                    (val == target_value or str(val) == str(target_value))
                    if exact_match
                    else (val is not None and str(target_value) in str(val))
                )
                if hit:
                    matched_rows.append(r)
                    break
        return matched_rows

    # 21. 数字列名转换
    @staticmethod
    @atomicMg.atomic("ExcelExt", inputList=[], outputList=[atomicMg.param("converted", types="Any")])
    def convert_column_index_letter(value: Union[int, str]) -> Union[str, int]:
        if isinstance(value, int):
            return get_column_letter(value)
        s = str(value).strip()
        if s.isdigit():
            return get_column_letter(int(s))
        return int(column_index_from_string(s.upper()))

    # 22. 内容替换
    @staticmethod
    @atomicMg.atomic("ExcelExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def replace_content(
        excel: Any,
        old_text: str,
        new_text: str,
        cell_range: str = "",
        exact_match: bool = False,
        sheet_name: str = "",
        output_path: str = "",
    ) -> Dict[str, Any]:
        wb, ws, src_path = _load_wb_ws(excel, sheet_name)
        c1, r1, c2, r2 = _parse_range_bounds(ws, cell_range)
        replaced = 0
        for r in range(r1, r2 + 1):
            for c in range(c1, c2 + 1):
                cell = ws.cell(row=r, column=c)
                if cell.value is None:
                    continue
                s = str(cell.value)
                if exact_match:
                    if s == old_text:
                        cell.value = new_text
                        replaced += 1
                elif old_text in s:
                    cell.value = s.replace(old_text, new_text)
                    replaced += 1
        out = _save_wb(wb, src_path, output_path)
        return {"replaced_cells": replaced, "output_path": out}

    # 23. 获取单元格超链接
    @staticmethod
    @atomicMg.atomic("ExcelExt", inputList=[], outputList=[atomicMg.param("hyperlink", types="Dict")])
    def get_cell_hyperlink(excel: Any, cell: str, sheet_name: str = "") -> Dict[str, Any]:
        _, ws, _ = _load_wb_ws(excel, sheet_name)
        c = ws[cell.upper()]
        hl = c.hyperlink
        if hl is None:
            return {"cell": cell.upper(), "has_hyperlink": False, "target": "", "display": str(c.value or "")}
        return {
            "cell": cell.upper(),
            "has_hyperlink": True,
            "target": hl.target or "",
            "display": hl.display or str(c.value or ""),
            "tooltip": hl.tooltip or "",
        }

    # 24. 设置单元格超链接
    @staticmethod
    @atomicMg.atomic("ExcelExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def set_cell_hyperlink(
        excel: Any,
        cell: str,
        url: str,
        display_text: str = "",
        sheet_name: str = "",
        output_path: str = "",
    ) -> Dict[str, Any]:
        wb, ws, src_path = _load_wb_ws(excel, sheet_name)
        c = ws[cell.upper()]
        c.hyperlink = str(url)
        if display_text:
            c.value = display_text
        elif c.value is None:
            c.value = str(url)
        c.font = Font(color="0563C1", underline="single")
        out = _save_wb(wb, src_path, output_path)
        return {"cell": cell.upper(), "url": str(url), "output_path": out}

    # 25. 合并单元格
    @staticmethod
    @atomicMg.atomic("ExcelExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def merge_cells_range(
        excel: Any,
        cell_range: str,
        unmerge: bool = False,
        center_align: bool = True,
        sheet_name: str = "",
        output_path: str = "",
    ) -> Dict[str, Any]:
        wb, ws, src_path = _load_wb_ws(excel, sheet_name)
        rng = cell_range.upper()
        if unmerge:
            ws.unmerge_cells(rng)
        else:
            ws.merge_cells(rng)
            if center_align:
                c1, r1, _, _ = range_boundaries(rng)
                ws.cell(row=r1, column=c1).alignment = Alignment(horizontal="center", vertical="center")
        out = _save_wb(wb, src_path, output_path)
        return {"cell_range": rng, "merged": not unmerge, "output_path": out}

    # 26. 隐藏单元格
    @staticmethod
    @atomicMg.atomic("ExcelExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def hide_cells(
        excel: Any,
        cell_range: str,
        mode: str = "format",
        unhide: bool = False,
        sheet_name: str = "",
        output_path: str = "",
    ) -> Dict[str, Any]:
        wb, ws, src_path = _load_wb_ws(excel, sheet_name)
        c1, r1, c2, r2 = _parse_range_bounds(ws, cell_range)
        m = str(mode or "format").strip().lower()
        if m == "row":
            for r in range(r1, r2 + 1):
                ws.row_dimensions[r].hidden = not unhide
        elif m == "column":
            for c in range(c1, c2 + 1):
                ws.column_dimensions[get_column_letter(c)].hidden = not unhide
        else:
            for r in range(r1, r2 + 1):
                for c in range(c1, c2 + 1):
                    ws.cell(row=r, column=c).number_format = "General" if unhide else ";;;"
        out = _save_wb(wb, src_path, output_path)
        return {"cell_range": cell_range, "mode": m, "hidden": not unhide, "output_path": out}

    # 27. 空白单元格填充
    @staticmethod
    @atomicMg.atomic("ExcelExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def fill_blank_cells(
        excel: Any,
        fill_value: Any = "",
        cell_range: str = "",
        direction: str = "value",
        sheet_name: str = "",
        output_path: str = "",
    ) -> Dict[str, Any]:
        wb, ws, src_path = _load_wb_ws(excel, sheet_name)
        c1, r1, c2, r2 = _parse_range_bounds(ws, cell_range)
        d = str(direction or "value").strip().lower()
        filled = 0
        for r in range(r1, r2 + 1):
            for c in range(c1, c2 + 1):
                cell = ws.cell(row=r, column=c)
                if cell.value is None or cell.value == "":
                    if d == "down" and r > r1:
                        cell.value = ws.cell(row=r - 1, column=c).value
                    elif d == "right" and c > c1:
                        cell.value = ws.cell(row=r, column=c - 1).value
                    else:
                        cell.value = fill_value
                    filled += 1
        out = _save_wb(wb, src_path, output_path)
        return {"filled_cells": filled, "output_path": out}

    # 28. 筛选颜色
    @staticmethod
    @atomicMg.atomic("ExcelExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def filter_by_color(
        excel: Any,
        column: Union[int, str],
        color_hex: str,
        has_header: bool = True,
        sheet_name: str = "",
        output_path: str = "",
    ) -> Dict[str, Any]:
        wb, ws, src_path = _load_wb_ws(excel, sheet_name)
        col_idx = _col_to_idx(column)
        target_hex = "#" + _normalize_hex(color_hex)
        matched_rows: List[int] = []
        for r in range(2 if has_header else 1, ws.max_row + 1):
            bg = _cell_fill_hex(ws.cell(row=r, column=col_idx))
            if bg == target_hex:
                ws.row_dimensions[r].hidden = False
                matched_rows.append(r)
            else:
                ws.row_dimensions[r].hidden = True
        out = _save_wb(wb, src_path, output_path)
        return {"matched_rows": matched_rows, "matched_count": len(matched_rows), "output_path": out}

    # 29. 删除所有图片
    @staticmethod
    @atomicMg.atomic("ExcelExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def delete_all_images(excel: Any, sheet_name: str = "", output_path: str = "") -> Dict[str, Any]:
        wb, ws, src_path = _load_wb_ws(excel, sheet_name)
        removed = len(getattr(ws, "_images", []))
        ws._images = []
        out = _save_wb(wb, src_path, output_path)
        return {"removed_images": removed, "output_path": out}

    # 30. 导出单元格的图片
    @staticmethod
    @atomicMg.atomic("ExcelExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def export_cell_image(
        excel: Any,
        cell: str,
        output_dir: str,
        sheet_name: str = "",
    ) -> Dict[str, Any]:
        _, ws, _ = _load_wb_ws(excel, sheet_name)
        c_idx, r_idx, _, _ = range_boundaries(f"{cell.upper()}:{cell.upper()}")
        out_dir = Path(output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        exported: List[str] = []
        for idx, img in enumerate(getattr(ws, "_images", []), 1):
            ir, ic = _image_anchor_cell(img)
            if ir == r_idx and ic == c_idx:
                ext = getattr(img, "format", "png") or "png"
                dst = out_dir / f"{cell.upper()}_{idx}.{ext.lower()}"
                dst.write_bytes(img._data())
                exported.append(str(dst))
        return {"cell": cell.upper(), "exported_files": exported, "count": len(exported)}

    # 31. 删除单元格的图片
    @staticmethod
    @atomicMg.atomic("ExcelExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def delete_cell_image(
        excel: Any, cell: str, sheet_name: str = "", output_path: str = ""
    ) -> Dict[str, Any]:
        wb, ws, src_path = _load_wb_ws(excel, sheet_name)
        c_idx, r_idx, _, _ = range_boundaries(f"{cell.upper()}:{cell.upper()}")
        kept = []
        removed = 0
        for img in getattr(ws, "_images", []):
            ir, ic = _image_anchor_cell(img)
            if ir == r_idx and ic == c_idx:
                removed += 1
            else:
                kept.append(img)
        ws._images = kept
        out = _save_wb(wb, src_path, output_path)
        return {"cell": cell.upper(), "removed_images": removed, "output_path": out}

    # 32. 隐藏 / 取消隐藏 Sheet 页
    @staticmethod
    @atomicMg.atomic("ExcelExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def toggle_sheet_visibility(
        excel: Any,
        sheet_name: str,
        hidden: bool = True,
        very_hidden: bool = False,
        output_path: str = "",
    ) -> Dict[str, Any]:
        wb, ws, src_path = _load_wb_ws(excel, sheet_name)
        state = ("veryHidden" if very_hidden else "hidden") if hidden else "visible"
        ws.sheet_state = state
        out = _save_wb(wb, src_path, output_path)
        return {"sheet_name": sheet_name, "sheet_state": state, "output_path": out}

    # 33. 获取隐藏的 Sheet 页
    @staticmethod
    @atomicMg.atomic("ExcelExt", inputList=[], outputList=[atomicMg.param("hidden_sheets", types="List")])
    def get_hidden_sheets(excel: Any) -> List[str]:
        wb, _, _ = _load_wb_ws(excel)
        return [name for name in wb.sheetnames if wb[name].sheet_state != "visible"]

    # 34. 合并计算
    @staticmethod
    @atomicMg.atomic("ExcelExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def consolidate_data(
        excel: Any,
        source_sheets: List[str],
        key_column: Union[int, str],
        value_column: Union[int, str],
        agg_func: str = "sum",
        target_sheet: str = "Consolidated",
        has_header: bool = True,
        output_path: str = "",
    ) -> Dict[str, Any]:
        wb, _, src_path = _load_wb_ws(excel)
        k_col = _col_to_idx(key_column)
        v_col = _col_to_idx(value_column)
        buckets: Dict[str, List[float]] = {}
        for sname in source_sheets:
            if sname not in wb.sheetnames:
                continue
            ws = wb[sname]
            for r in range(2 if has_header else 1, ws.max_row + 1):
                k = ws.cell(row=r, column=k_col).value
                v = ws.cell(row=r, column=v_col).value
                if k is None or v is None:
                    continue
                try:
                    buckets.setdefault(str(k), []).append(float(v))
                except (TypeError, ValueError):
                    continue

        fn = str(agg_func or "sum").strip().lower()
        summary: Dict[str, float] = {}
        for k, vals in buckets.items():
            if fn == "sum":
                summary[k] = round(sum(vals), 6)
            elif fn in ("avg", "mean"):
                summary[k] = round(sum(vals) / len(vals), 6)
            elif fn == "count":
                summary[k] = float(len(vals))
            elif fn == "max":
                summary[k] = max(vals)
            elif fn == "min":
                summary[k] = min(vals)
            else:
                raise ValueError(f"Unsupported agg_func: {agg_func}")

        if target_sheet in wb.sheetnames:
            del wb[target_sheet]
        out_ws = wb.create_sheet(title=target_sheet)
        out_ws.append(["Key", f"Value ({fn})"])
        for k, v in summary.items():
            out_ws.append([k, v])
        out = _save_wb(wb, src_path, output_path)
        return {"target_sheet": target_sheet, "agg_func": fn, "summary": summary, "output_path": out}

    # 35. 设置密码
    @staticmethod
    @atomicMg.atomic("ExcelExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def set_password(
        excel: Any,
        password: str,
        scope: str = "sheet",
        sheet_name: str = "",
        output_path: str = "",
    ) -> Dict[str, Any]:
        wb, ws, src_path = _load_wb_ws(excel, sheet_name)
        sc = str(scope or "sheet").strip().lower()
        if sc in ("sheet", "both"):
            ws.protection.sheet = True
            ws.protection.set_password(str(password))
        if sc in ("workbook", "both"):
            wb.security.workbookPassword = str(password)
            wb.security.lockStructure = True
        out = _save_wb(wb, src_path, output_path)
        return {"protected": True, "scope": sc, "output_path": out}

    # 36. 自动换行
    @staticmethod
    @atomicMg.atomic("ExcelExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def set_wrap_text(
        excel: Any,
        cell_range: str = "",
        enabled: bool = True,
        sheet_name: str = "",
        output_path: str = "",
    ) -> Dict[str, Any]:
        wb, ws, src_path = _load_wb_ws(excel, sheet_name)
        c1, r1, c2, r2 = _parse_range_bounds(ws, cell_range)
        count = 0
        for r in range(r1, r2 + 1):
            for c in range(c1, c2 + 1):
                cell = ws.cell(row=r, column=c)
                cur = cell.alignment
                cell.alignment = Alignment(
                    horizontal=cur.horizontal,
                    vertical=cur.vertical,
                    wrap_text=bool(enabled),
                )
                count += 1
        out = _save_wb(wb, src_path, output_path)
        return {"updated_cells": count, "wrap_text": bool(enabled), "output_path": out}

    # 37. 公式转换成值
    @staticmethod
    @atomicMg.atomic("ExcelExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def formulas_to_values(
        excel: Any,
        cell_range: str = "",
        sheet_name: str = "",
        output_path: str = "",
    ) -> Dict[str, Any]:
        wb_f, ws_f, src_path = _load_wb_ws(excel, sheet_name, data_only=False)
        wb_v, ws_v, _ = _load_wb_ws(excel, sheet_name, data_only=True)
        c1, r1, c2, r2 = _parse_range_bounds(ws_f, cell_range)
        converted = 0
        skipped_uncached = 0
        for r in range(r1, r2 + 1):
            for c in range(c1, c2 + 1):
                f_cell = ws_f.cell(row=r, column=c)
                if isinstance(f_cell.value, str) and f_cell.value.startswith("="):
                    cached = ws_v.cell(row=r, column=c).value
                    if cached is not None:
                        f_cell.value = cached
                        converted += 1
                    else:
                        # Lightweight fallback evaluator for common aggregate formulas without Excel cache
                        expr = f_cell.value[1:].strip()
                        m_agg = re.fullmatch(
                            r"(SUM|AVERAGE|AVG|MIN|MAX|COUNT)\(([A-Z]+\d+:[A-Z]+\d+)\)",
                            expr,
                            re.IGNORECASE,
                        )
                        if m_agg:
                            fn_name = m_agg.group(1).upper()
                            sc1, sr1, sc2, sr2 = range_boundaries(m_agg.group(2).upper())
                            nums: list[float] = []
                            for sr in range(sr1, sr2 + 1):
                                for sc in range(sc1, sc2 + 1):
                                    vv = ws_v.cell(row=sr, column=sc).value
                                    if isinstance(vv, (int, float)):
                                        nums.append(float(vv))
                            if fn_name == "SUM":
                                f_cell.value = sum(nums)
                            elif fn_name in ("AVERAGE", "AVG"):
                                f_cell.value = (sum(nums) / len(nums)) if nums else 0.0
                            elif fn_name == "MIN":
                                f_cell.value = min(nums) if nums else 0.0
                            elif fn_name == "MAX":
                                f_cell.value = max(nums) if nums else 0.0
                            elif fn_name == "COUNT":
                                f_cell.value = len(nums)
                            converted += 1
                        else:
                            # Preserve original formula rather than wiping the cell to None
                            skipped_uncached += 1
        out = _save_wb(wb_f, src_path, output_path)
        return {
            "converted_formulas": converted,
            "skipped_uncached": skipped_uncached,
            "output_path": out,
        }

    # 38. 获取背景色
    @staticmethod
    @atomicMg.atomic("ExcelExt", inputList=[], outputList=[atomicMg.param("color", types="Dict")])
    def get_background_color(excel: Any, cell: str, sheet_name: str = "") -> Dict[str, Any]:
        _, ws, _ = _load_wb_ws(excel, sheet_name)
        c = ws[cell.upper()]
        hex_color = _cell_fill_hex(c)
        return {
            "cell": cell.upper(),
            "color_hex": hex_color,
            "fill_type": getattr(c.fill, "fill_type", None) or "",
        }

    # 39. 获取合并单元格区域
    @staticmethod
    @atomicMg.atomic("ExcelExt", inputList=[], outputList=[atomicMg.param("merged_ranges", types="List")])
    def get_merged_cell_ranges(
        excel: Any, cell: str = "", sheet_name: str = ""
    ) -> List[str]:
        _, ws, _ = _load_wb_ws(excel, sheet_name)
        all_ranges = [str(rng) for rng in ws.merged_cells.ranges]
        if not cell:
            return all_ranges
        c_idx, r_idx, _, _ = range_boundaries(f"{cell.upper()}:{cell.upper()}")
        matched: List[str] = []
        for rng in ws.merged_cells.ranges:
            if rng.min_col <= c_idx <= rng.max_col and rng.min_row <= r_idx <= rng.max_row:
                matched.append(str(rng))
        return matched

    # 40. 冻结首行
    @staticmethod
    @atomicMg.atomic("ExcelExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def freeze_top_row(
        excel: Any,
        rows: int = 1,
        cols: int = 0,
        unfreeze: bool = False,
        sheet_name: str = "",
        output_path: str = "",
    ) -> Dict[str, Any]:
        wb, ws, src_path = _load_wb_ws(excel, sheet_name)
        if unfreeze:
            ws.freeze_panes = None
            pane = ""
        else:
            pane = f"{get_column_letter(int(cols) + 1)}{int(rows) + 1}"
            ws.freeze_panes = pane
        out = _save_wb(wb, src_path, output_path)
        return {"freeze_panes": pane, "output_path": out}

    # 41. 设置切片器
    @staticmethod
    @atomicMg.atomic("ExcelExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def set_slicer(
        excel: Any,
        slicer_name: str,
        selected_items: List[str],
        column: Union[int, str] = "",
        sheet_name: str = "",
        output_path: str = "",
        _slicer_driver: Optional[Callable[[str, str, List[str]], Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        src_path = _resolve_excel_path(excel)
        if _slicer_driver is not None:
            return _slicer_driver(src_path, slicer_name, list(selected_items))

        # Live Windows Excel COM SlicerCache support when excel is a COM workbook or pywin32 is available
        if hasattr(excel, "SlicerCaches") or (hasattr(excel, "obj") and hasattr(excel.obj, "SlicerCaches")):
            wb_com = excel.obj if hasattr(excel, "obj") else excel
            target_set = {str(x) for x in selected_items}
            cache = wb_com.SlicerCaches(slicer_name)
            applied = 0
            for item in cache.SlicerItems:
                item.Selected = str(item.Name) in target_set
                if item.Selected:
                    applied += 1
            return {
                "slicer_name": slicer_name,
                "selected_items": list(selected_items),
                "matched_items": applied,
                "engine": "excel_com_slicer",
                "output_path": src_path,
            }

        # Cross-platform openpyxl fallback: filter matching column when provided
        if column:
            res = ExcelExt.filter_range(
                excel=src_path,
                column=column,
                operator="in",
                value=list(selected_items),
                has_header=True,
                sheet_name=sheet_name,
                output_path=output_path,
            )
            res["slicer_name"] = slicer_name
            res["selected_items"] = list(selected_items)
            res["engine"] = "openpyxl_filter"
            return res

        return {
            "slicer_name": slicer_name,
            "selected_items": list(selected_items),
            "engine": "noop_no_column_or_com",
            "output_path": src_path,
        }
