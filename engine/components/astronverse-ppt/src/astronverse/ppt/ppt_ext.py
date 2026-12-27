"""PPT 扩展指令集（12 条指令）.

Clean-room session-oriented PowerPoint automation built on python-pptx:
launch_ppt, close_ppt, add_slide, delete_slide, set_slide_title,
replace_slide_text, add_text_to_slide, add_image_to_slide, paste_to_slide,
replace_slide_table_text, add_text_to_slide_table_create,
add_text_to_slide_table_existing.
"""

from __future__ import annotations

import os
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN
from pptx.util import Cm, Pt

from astronverse.actionlib.atomic import atomicMg

_OPEN_PPTS: Dict[str, Dict[str, Any]] = {}


def _resolve_ppt(ppt: Any) -> Tuple[Presentation, Optional[str], Optional[str], bool]:
    """Return (Presentation, ppt_id, file_path, auto_save_file).

    Accepts a session dict/ppt_id from launch_ppt, a Presentation object, or a .pptx file path.
    """
    if isinstance(ppt, dict) and "ppt_id" in ppt:
        ppt_id = str(ppt["ppt_id"])
        entry = _OPEN_PPTS.get(ppt_id)
        if entry is None:
            raise KeyError(f"PPT session not found or already closed: {ppt_id}")
        return entry["prs"], ppt_id, entry["file_path"], False

    if isinstance(ppt, str):
        if ppt in _OPEN_PPTS:
            entry = _OPEN_PPTS[ppt]
            return entry["prs"], ppt, entry["file_path"], False
        if os.path.exists(ppt):
            return Presentation(ppt), None, ppt, True
        raise FileNotFoundError(f"PPT session or file not found: {ppt}")

    if isinstance(ppt, Presentation):
        return ppt, None, None, False

    raise TypeError(f"Unsupported PPT handle type: {type(ppt).__name__}")


def _maybe_save(prs: Presentation, file_path: Optional[str], auto_save: bool) -> None:
    if auto_save and file_path:
        prs.save(file_path)


def _get_slide(prs: Presentation, slide_index: int):
    total = len(prs.slides)
    if total == 0:
        raise IndexError("Presentation has no slides.")
    idx = int(slide_index)
    if idx < 0:
        zero_idx = total + idx
    else:
        zero_idx = idx - 1
    if zero_idx < 0 or zero_idx >= total:
        raise IndexError(f"slide_index {slide_index} out of range (1..{total})")
    return prs.slides[zero_idx], zero_idx + 1


def _parse_rgb(color_hex: str) -> Optional[RGBColor]:
    if not color_hex:
        return None
    s = str(color_hex).strip().lstrip("#")
    if len(s) == 6:
        return RGBColor(int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
    return None


def _replace_in_text_frame(tf: Any, old_text: str, new_text: str) -> int:
    count = 0
    for para in tf.paragraphs:
        if old_text in para.text:
            replaced_in_runs = 0
            for run in para.runs:
                if old_text in run.text:
                    c = run.text.count(old_text)
                    run.text = run.text.replace(old_text, new_text)
                    replaced_in_runs += c
            if replaced_in_runs > 0:
                count += replaced_in_runs
            else:
                # Span across multiple runs: preserve first run's style
                c = para.text.count(old_text)
                full = para.text.replace(old_text, new_text)
                if para.runs:
                    para.runs[0].text = full
                    for r in para.runs[1:]:
                        r.text = ""
                else:
                    para.text = full
                count += c
    return count


def _read_system_clipboard_text() -> str:
    try:
        if sys.platform == "darwin":
            p = subprocess.run(["pbpaste"], capture_output=True, text=True, check=False)
            return p.stdout or ""
        if sys.platform == "win32":
            p = subprocess.run(
                ["powershell", "-NoProfile", "-Command", "Get-Clipboard"],
                capture_output=True,
                text=True,
                check=False,
            )
            return (p.stdout or "").rstrip("\r\n")
        p = subprocess.run(
            ["xclip", "-selection", "clipboard", "-o"],
            capture_output=True,
            text=True,
            check=False,
        )
        return p.stdout or ""
    except Exception:
        return ""


class PptExt:
    """PPT 扩展指令集（12 条指令）."""

    # 1. 启动 PPT
    @staticmethod
    @atomicMg.atomic(
        "PptExt",
        inputList=[],
        outputList=[atomicMg.param("ppt", types="Dict")],
    )
    def launch_ppt(
        file_path: str = "",
        create_if_missing: bool = True,
    ) -> Dict[str, Any]:
        target_path = str(file_path or "").strip()
        if target_path and os.path.exists(target_path):
            prs = Presentation(target_path)
        elif target_path and not create_if_missing:
            raise FileNotFoundError(f"PPT file not found: {target_path}")
        else:
            prs = Presentation()
            if target_path:
                Path(target_path).parent.mkdir(parents=True, exist_ok=True)

        ppt_id = f"ppt_{uuid.uuid4().hex[:12]}"
        _OPEN_PPTS[ppt_id] = {"prs": prs, "file_path": target_path or None}
        return {
            "ppt_id": ppt_id,
            "file_path": target_path,
            "slide_count": len(prs.slides),
            "status": "open",
        }

    # 2. 关闭 PPT
    @staticmethod
    @atomicMg.atomic(
        "PptExt",
        inputList=[],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def close_ppt(
        ppt: Any,
        save: bool = True,
        save_as_path: str = "",
    ) -> Dict[str, Any]:
        prs, ppt_id, orig_path, _ = _resolve_ppt(ppt)
        out_path = str(save_as_path or orig_path or "").strip()
        saved = False
        if save and out_path:
            Path(out_path).parent.mkdir(parents=True, exist_ok=True)
            prs.save(out_path)
            saved = True
        if ppt_id:
            _OPEN_PPTS.pop(ppt_id, None)
        return {
            "closed": True,
            "saved": saved,
            "file_path": out_path,
            "slide_count": len(prs.slides),
        }

    # 3. 添加幻灯片
    @staticmethod
    @atomicMg.atomic(
        "PptExt",
        inputList=[],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def add_slide(
        ppt: Any,
        layout_index: int = 6,
        insert_index: Optional[int] = None,
    ) -> Dict[str, Any]:
        prs, _, file_path, auto_save = _resolve_ppt(ppt)
        layouts = prs.slide_layouts
        l_idx = int(layout_index)
        if l_idx < 0 or l_idx >= len(layouts):
            l_idx = len(layouts) - 1
        prs.slides.add_slide(layouts[l_idx])

        slide_pos = len(prs.slides)
        if insert_index is not None:
            target = max(1, min(int(insert_index), len(prs.slides)))
            if target < len(prs.slides):
                sldIdLst = prs.slides._sldIdLst
                new_el = sldIdLst[-1]
                sldIdLst.remove(new_el)
                sldIdLst.insert(target - 1, new_el)
                slide_pos = target

        _maybe_save(prs, file_path, auto_save)
        return {"slide_index": slide_pos, "slide_count": len(prs.slides)}

    # 4. 删除幻灯片
    @staticmethod
    @atomicMg.atomic(
        "PptExt",
        inputList=[],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def delete_slide(
        ppt: Any,
        slide_index: int,
    ) -> Dict[str, Any]:
        prs, _, file_path, auto_save = _resolve_ppt(ppt)
        _, one_based = _get_slide(prs, slide_index)
        sldIdLst = prs.slides._sldIdLst
        sld_id = sldIdLst[one_based - 1]
        r_id = sld_id.rId
        prs.part.drop_rel(r_id)
        sldIdLst.remove(sld_id)
        _maybe_save(prs, file_path, auto_save)
        return {"deleted_index": one_based, "slide_count": len(prs.slides)}

    # 5. 设置幻灯片标题
    @staticmethod
    @atomicMg.atomic(
        "PptExt",
        inputList=[],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def set_slide_title(
        ppt: Any,
        slide_index: int,
        title: str,
        font_name: str = "",
        font_size: Optional[float] = None,
        bold: bool = True,
        color_hex: str = "",
    ) -> Dict[str, Any]:
        prs, _, file_path, auto_save = _resolve_ppt(ppt)
        slide, one_based = _get_slide(prs, slide_index)
        title_shape = slide.shapes.title
        if title_shape is None:
            title_shape = slide.shapes.add_textbox(Cm(1.5), Cm(0.8), Cm(22.0), Cm(2.0))
        tf = title_shape.text_frame
        tf.clear()
        p = tf.paragraphs[0]
        run = p.add_run()
        run.text = str(title)
        if font_name:
            run.font.name = font_name
        if font_size:
            run.font.size = Pt(float(font_size))
        run.font.bold = bool(bold)
        rgb = _parse_rgb(color_hex)
        if rgb is not None:
            run.font.color.rgb = rgb
        _maybe_save(prs, file_path, auto_save)
        return {"slide_index": one_based, "title": str(title)}

    # 6. 替换幻灯片文本
    @staticmethod
    @atomicMg.atomic(
        "PptExt",
        inputList=[],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def replace_slide_text(
        ppt: Any,
        old_text: str,
        new_text: str,
        slide_index: int = 0,
        include_tables: bool = True,
    ) -> Dict[str, Any]:
        if not old_text:
            raise ValueError("old_text cannot be empty")
        prs, _, file_path, auto_save = _resolve_ppt(ppt)
        targets = [_get_slide(prs, slide_index)[0]] if int(slide_index) != 0 else list(prs.slides)
        total_repl = 0
        slides_affected = 0
        for slide in targets:
            slide_repl = 0
            for shape in slide.shapes:
                if shape.has_text_frame:
                    slide_repl += _replace_in_text_frame(shape.text_frame, old_text, new_text)
                if include_tables and shape.has_table:
                    for row in shape.table.rows:
                        for cell in row.cells:
                            slide_repl += _replace_in_text_frame(cell.text_frame, old_text, new_text)
            if slide_repl > 0:
                slides_affected += 1
                total_repl += slide_repl
        _maybe_save(prs, file_path, auto_save)
        return {"replacements": total_repl, "slides_affected": slides_affected}

    # 7. 添加文本至幻灯片
    @staticmethod
    @atomicMg.atomic(
        "PptExt",
        inputList=[],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def add_text_to_slide(
        ppt: Any,
        slide_index: int,
        text: str,
        left_cm: float = 2.0,
        top_cm: float = 4.0,
        width_cm: float = 18.0,
        height_cm: float = 3.0,
        font_name: str = "",
        font_size: float = 18.0,
        bold: bool = False,
        color_hex: str = "",
        align: str = "left",
    ) -> Dict[str, Any]:
        prs, _, file_path, auto_save = _resolve_ppt(ppt)
        slide, one_based = _get_slide(prs, slide_index)
        tb = slide.shapes.add_textbox(
            Cm(float(left_cm)), Cm(float(top_cm)), Cm(float(width_cm)), Cm(float(height_cm))
        )
        tf = tb.text_frame
        tf.word_wrap = True
        tf.clear()
        align_map = {
            "left": PP_ALIGN.LEFT,
            "center": PP_ALIGN.CENTER,
            "right": PP_ALIGN.RIGHT,
            "justify": PP_ALIGN.JUSTIFY,
        }
        pp_align = align_map.get(str(align or "left").strip().lower(), PP_ALIGN.LEFT)
        rgb = _parse_rgb(color_hex)
        for idx, line in enumerate(str(text).splitlines() or [""]):
            p = tf.paragraphs[0] if idx == 0 else tf.add_paragraph()
            p.alignment = pp_align
            run = p.add_run()
            run.text = line
            if font_name:
                run.font.name = font_name
            if font_size:
                run.font.size = Pt(float(font_size))
            run.font.bold = bool(bold)
            if rgb is not None:
                run.font.color.rgb = rgb
        _maybe_save(prs, file_path, auto_save)
        return {"slide_index": one_based, "text": str(text)}

    # 8. 添加图片至幻灯片
    @staticmethod
    @atomicMg.atomic(
        "PptExt",
        inputList=[],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def add_image_to_slide(
        ppt: Any,
        slide_index: int,
        image_path: str,
        left_cm: float = 2.0,
        top_cm: float = 4.0,
        width_cm: Optional[float] = None,
        height_cm: Optional[float] = None,
    ) -> Dict[str, Any]:
        if not image_path or not os.path.exists(image_path):
            raise FileNotFoundError(f"Image file not found: {image_path}")
        prs, _, file_path, auto_save = _resolve_ppt(ppt)
        slide, one_based = _get_slide(prs, slide_index)
        kwargs: Dict[str, Any] = {}
        if width_cm is not None and float(width_cm) > 0:
            kwargs["width"] = Cm(float(width_cm))
        if height_cm is not None and float(height_cm) > 0:
            kwargs["height"] = Cm(float(height_cm))
        slide.shapes.add_picture(image_path, Cm(float(left_cm)), Cm(float(top_cm)), **kwargs)
        _maybe_save(prs, file_path, auto_save)
        return {"slide_index": one_based, "image_path": image_path}

    # 9. 粘贴至幻灯片
    @staticmethod
    @atomicMg.atomic(
        "PptExt",
        inputList=[],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def paste_to_slide(
        ppt: Any,
        slide_index: int,
        left_cm: float = 2.0,
        top_cm: float = 4.0,
        width_cm: float = 16.0,
        height_cm: float = 6.0,
        _clipboard_content: Optional[Any] = None,
    ) -> Dict[str, Any]:
        prs, _, file_path, auto_save = _resolve_ppt(ppt)
        slide, one_based = _get_slide(prs, slide_index)

        content = _clipboard_content
        if content is None:
            content = _read_system_clipboard_text()

        if isinstance(content, str) and os.path.exists(content) and content.lower().endswith(
            (".png", ".jpg", ".jpeg", ".bmp", ".gif")
        ):
            slide.shapes.add_picture(
                content, Cm(float(left_cm)), Cm(float(top_cm)), width=Cm(float(width_cm))
            )
            pasted_type = "image"
        else:
            tb = slide.shapes.add_textbox(
                Cm(float(left_cm)), Cm(float(top_cm)), Cm(float(width_cm)), Cm(float(height_cm))
            )
            tb.text_frame.word_wrap = True
            tb.text_frame.text = str(content or "")
            pasted_type = "text"

        _maybe_save(prs, file_path, auto_save)
        return {"slide_index": one_based, "pasted_type": pasted_type}

    # 10. 替换幻灯片表格文本
    @staticmethod
    @atomicMg.atomic(
        "PptExt",
        inputList=[],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def replace_slide_table_text(
        ppt: Any,
        old_text: str,
        new_text: str,
        slide_index: int = 0,
        table_index: int = 0,
    ) -> Dict[str, Any]:
        if not old_text:
            raise ValueError("old_text cannot be empty")
        prs, _, file_path, auto_save = _resolve_ppt(ppt)
        targets = [_get_slide(prs, slide_index)[0]] if int(slide_index) != 0 else list(prs.slides)
        total_repl = 0
        tables_affected = 0
        for slide in targets:
            table_shapes = [s for s in slide.shapes if s.has_table]
            if int(table_index) > 0:
                idx = int(table_index) - 1
                table_shapes = [table_shapes[idx]] if 0 <= idx < len(table_shapes) else []
            for shape in table_shapes:
                tbl_repl = 0
                for row in shape.table.rows:
                    for cell in row.cells:
                        tbl_repl += _replace_in_text_frame(cell.text_frame, old_text, new_text)
                if tbl_repl > 0:
                    tables_affected += 1
                    total_repl += tbl_repl
        _maybe_save(prs, file_path, auto_save)
        return {"replacements": total_repl, "tables_affected": tables_affected}

    # 11. 添加文本至幻灯片表格(创建表格)
    @staticmethod
    @atomicMg.atomic(
        "PptExt",
        inputList=[],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def add_text_to_slide_table_create(
        ppt: Any,
        slide_index: int,
        table_data: List[List[Any]],
        headers: Optional[List[str]] = None,
        left_cm: float = 1.5,
        top_cm: float = 3.5,
        width_cm: float = 22.0,
        height_cm: float = 8.0,
        font_size: float = 12.0,
    ) -> Dict[str, Any]:
        prs, _, file_path, auto_save = _resolve_ppt(ppt)
        slide, one_based = _get_slide(prs, slide_index)
        rows_data: List[List[Any]] = []
        if headers:
            rows_data.append(list(headers))
        rows_data.extend([list(r) for r in (table_data or [])])
        if not rows_data:
            raise ValueError("table_data (or headers) cannot be empty")
        n_rows = len(rows_data)
        n_cols = max(len(r) for r in rows_data)
        tbl_shape = slide.shapes.add_table(
            n_rows,
            n_cols,
            Cm(float(left_cm)),
            Cm(float(top_cm)),
            Cm(float(width_cm)),
            Cm(float(height_cm)),
        )
        tbl = tbl_shape.table
        for r_idx, row_vals in enumerate(rows_data):
            for c_idx in range(n_cols):
                val = row_vals[c_idx] if c_idx < len(row_vals) else ""
                cell = tbl.cell(r_idx, c_idx)
                cell.text = "" if val is None else str(val)
                for p in cell.text_frame.paragraphs:
                    for run in p.runs:
                        run.font.size = Pt(float(font_size))
                        if headers and r_idx == 0:
                            run.font.bold = True
        table_count = sum(1 for s in slide.shapes if s.has_table)
        _maybe_save(prs, file_path, auto_save)
        return {
            "slide_index": one_based,
            "rows": n_rows,
            "cols": n_cols,
            "table_index": table_count,
        }

    # 12. 添加文本至幻灯片表格(不创建表格)
    @staticmethod
    @atomicMg.atomic(
        "PptExt",
        inputList=[],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def add_text_to_slide_table_existing(
        ppt: Any,
        slide_index: int,
        table_data: Any,
        table_index: int = 1,
        start_row: int = 1,
        start_col: int = 1,
        font_size: Optional[float] = None,
    ) -> Dict[str, Any]:
        prs, _, file_path, auto_save = _resolve_ppt(ppt)
        slide, one_based = _get_slide(prs, slide_index)
        table_shapes = [s for s in slide.shapes if s.has_table]
        t_idx = int(table_index) - 1
        if t_idx < 0 or t_idx >= len(table_shapes):
            raise IndexError(
                f"table_index {table_index} out of range (slide has {len(table_shapes)} table(s))"
            )
        tbl = table_shapes[t_idx].table
        r0 = max(0, int(start_row) - 1)
        c0 = max(0, int(start_col) - 1)

        if isinstance(table_data, list) and table_data and isinstance(table_data[0], (list, tuple)):
            matrix = table_data
        elif isinstance(table_data, list):
            matrix = [table_data]
        else:
            matrix = [[table_data]]

        cells_written = 0
        for dr, row_vals in enumerate(matrix):
            rr = r0 + dr
            if rr >= len(tbl.rows):
                break
            for dc, val in enumerate(row_vals):
                cc = c0 + dc
                if cc >= len(tbl.columns):
                    break
                cell = tbl.cell(rr, cc)
                cell.text = "" if val is None else str(val)
                if font_size:
                    for p in cell.text_frame.paragraphs:
                        for run in p.runs:
                            run.font.size = Pt(float(font_size))
                cells_written += 1

        _maybe_save(prs, file_path, auto_save)
        return {
            "slide_index": one_based,
            "table_index": int(table_index),
            "cells_written": cells_written,
        }
