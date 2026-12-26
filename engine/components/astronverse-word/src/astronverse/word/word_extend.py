"""Extended cross-platform Word (.docx & COM) automation atomics for AstronRPA."""

from __future__ import annotations

import copy
import html
import re
import zipfile
from pathlib import Path
from typing import Any

from astronverse.actionlib import (
    AtomicFormType,
    AtomicFormTypeMeta,
    AtomicLevel,
    AtomicOption,
)
from astronverse.actionlib.atomic import atomicMg

_INPUT_FORM = AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
_TEXTAREA_FORM = AtomicFormTypeMeta(type=AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value)
_RESULT_FORM = AtomicFormTypeMeta(type=AtomicFormType.RESULT.value)
_SWITCH_FORM = AtomicFormTypeMeta(type=AtomicFormType.SWITCH.value)
_SELECT_FORM = AtomicFormTypeMeta(type=AtomicFormType.SELECT.value)
_DOCX_FILE_FORM = AtomicFormTypeMeta(
    type=AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
    params={"file_type": "file", "filters": [".docx", ".doc"]},
)
_FOLDER_FORM = AtomicFormTypeMeta(
    type=AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
    params={"file_type": "folder"},
)

_ALIGN_OPTIONS = [
    AtomicOption(label="左对齐", value="left"),
    AtomicOption(label="居中对齐", value="center"),
    AtomicOption(label="右对齐", value="right"),
    AtomicOption(label="两端对齐", value="justify"),
]
_OBJECT_TYPE_OPTIONS = [
    AtomicOption(label="段落", value="paragraph"),
    AtomicOption(label="表格", value="table"),
    AtomicOption(label="图片", value="image"),
]
_INSERT_POS_OPTIONS = [
    AtomicOption(label="文档末尾", value="end"),
    AtomicOption(label="文档开头", value="start"),
    AtomicOption(label="指定段落后", value="after_paragraph"),
]


def _unwrap_doc(doc_or_path: Any) -> tuple[Any, Path | None, bool]:
    """Return ``(raw_obj, docx_path, is_com)`` for a ``DocumentObject``, COM object, or path string."""
    raw = getattr(doc_or_path, "document_object", doc_or_path)
    if isinstance(raw, (str, Path)):
        p = Path(raw).expanduser().resolve()
        return None, p, False
    # Live COM object detection (Windows Word / WPS)
    if raw is not None and hasattr(raw, "Application") and hasattr(raw, "Content"):
        full_name = getattr(raw, "FullName", "") or ""
        return raw, (Path(full_name) if full_name else None), True
    raise TypeError("Expected a .docx file path or Word DocumentObject.")


def _open_python_docx(doc_or_path: Any):
    """Load a ``python-docx`` Document and return ``(document, source_path)``."""
    from docx import Document

    _, path, _ = _unwrap_doc(doc_or_path)
    if path is None or not path.is_file():
        raise FileNotFoundError(f"Word document not found: {doc_or_path}")
    return Document(str(path)), path


def _save_python_docx(document: Any, source_path: Path, output_path: str = "") -> str:
    dst = Path(output_path).expanduser().resolve() if str(output_path or "").strip() else source_path
    dst.parent.mkdir(parents=True, exist_ok=True)
    document.save(str(dst))
    return str(dst)


def _target_paragraphs(document: Any, start_paragraph: int = 0, end_paragraph: int = 0) -> list[Any]:
    """Select 1-based inclusive paragraph slice; 0 means all paragraphs."""
    paras = list(document.paragraphs)
    if not paras:
        return []
    if start_paragraph <= 0 and end_paragraph <= 0:
        return paras
    s = max(1, int(start_paragraph or 1))
    e = int(end_paragraph) if end_paragraph and end_paragraph > 0 else s
    if e < s:
        s, e = e, s
    return paras[s - 1 : e]


def _parse_hex_rgb(color_hex: str):
    from docx.shared import RGBColor

    cleaned = str(color_hex or "").strip().lstrip("#")
    if len(cleaned) != 6:
        raise ValueError(f"Invalid hex color '{color_hex}'. Expected 6-digit hex like '#FF0000'.")
    return RGBColor(int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16))


def _set_cell_shading(cell: Any, fill_hex: str) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    tc_pr = cell._tc.get_or_add_tcPr()
    for old in tc_pr.findall(qn("w:shd")):
        tc_pr.remove(old)
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill_hex.lstrip("#").upper())
    tc_pr.append(shd)


def _set_table_borders(table: Any, color_hex: str = "000000", sz: int = 4) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    tbl_pr = table._tbl.tblPr
    for old in tbl_pr.findall(qn("w:tblBorders")):
        tbl_pr.remove(old)
    borders = OxmlElement("w:tblBorders")
    col = color_hex.lstrip("#").upper()
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        el = OxmlElement(f"w:{edge}")
        el.set(qn("w:val"), "single")
        el.set(qn("w:sz"), str(int(sz)))
        el.set(qn("w:space"), "0")
        el.set(qn("w:color"), col)
        borders.append(el)
    tbl_pr.append(borders)


def _enable_update_fields_on_open(document: Any) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    settings = document.settings.element
    existing = settings.find(qn("w:updateFields"))
    if existing is None:
        existing = OxmlElement("w:updateFields")
        settings.append(existing)
    existing.set(qn("w:val"), "true")


def _build_toc_field_paragraph(
    paragraph: Any,
    min_level: int = 1,
    max_level: int = 3,
    show_page_numbers: bool = True,
    use_hyperlinks: bool = True,
) -> str:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    lo = max(1, min(9, int(min_level)))
    hi = max(lo, min(9, int(max_level)))
    switches = [f'TOC \\o "{lo}-{hi}"']
    if use_hyperlinks:
        switches.append("\\h")
    switches.append("\\z")
    if not show_page_numbers:
        switches.append("\\n")
    switches.append("\\u")
    instr = " ".join(switches)

    run = paragraph.add_run()
    fld_begin = OxmlElement("w:fldChar")
    fld_begin.set(qn("w:fldCharType"), "begin")
    instr_el = OxmlElement("w:instrText")
    instr_el.set(qn("xml:space"), "preserve")
    instr_el.text = f" {instr} "
    fld_sep = OxmlElement("w:fldChar")
    fld_sep.set(qn("w:fldCharType"), "separate")
    fld_end = OxmlElement("w:fldChar")
    fld_end.set(qn("w:fldCharType"), "end")

    run._r.append(fld_begin)
    run._r.append(instr_el)
    run._r.append(fld_sep)
    run._r.append(fld_end)
    return instr


class WordExtend:
    """Extended Word document automation atomics (24 Yingdao Word扩展 commands)."""

    @staticmethod
    @atomicMg.atomic(
        "WordExtend",
        inputList=[
            atomicMg.param("file_path", types="Str", formType=_DOCX_FILE_FORM),
            atomicMg.param("source_path", types="Str", formType=_DOCX_FILE_FORM),
            atomicMg.param(
                "position",
                types="Str",
                required=False,
                formType=_SELECT_FORM,
                options=_INSERT_POS_OPTIONS,
            ),
            atomicMg.param("paragraph_index", types="Int", required=False, formType=_INPUT_FORM),
            atomicMg.param("page_break", types="Bool", required=False, formType=_SWITCH_FORM),
            atomicMg.param(
                "output_path",
                types="Str",
                required=False,
                formType=_DOCX_FILE_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def insert_document(
        file_path: str,
        source_path: str,
        position: str = "end",
        paragraph_index: int = 0,
        page_break: bool = False,
        output_path: str = "",
    ) -> dict[str, Any]:
        """Insert body content (paragraphs & tables) from ``source_path`` into ``file_path``."""
        from docx import Document
        from docx.oxml.ns import qn

        doc, src_path = _open_python_docx(file_path)
        src_doc = Document(str(Path(source_path).expanduser().resolve()))
        body = doc.element.body
        elements = [copy.deepcopy(child) for child in src_doc.element.body if child.tag != qn("w:sectPr")]

        if page_break and elements:
            from docx.oxml import OxmlElement

            p_el = OxmlElement("w:p")
            r_el = OxmlElement("w:r")
            br_el = OxmlElement("w:br")
            br_el.set(qn("w:type"), "page")
            r_el.append(br_el)
            p_el.append(r_el)
            elements.insert(0, p_el)

        pos = str(position or "end").strip().lower()
        if pos == "start":
            for offset, el in enumerate(elements):
                body.insert(offset, el)
        elif pos == "after_paragraph" and paragraph_index > 0 and paragraph_index <= len(doc.paragraphs):
            anchor = doc.paragraphs[paragraph_index - 1]._p
            idx = list(body).index(anchor) + 1
            for offset, el in enumerate(elements):
                body.insert(idx + offset, el)
        else:
            sect_pr = body.find(qn("w:sectPr"))
            insert_idx = list(body).index(sect_pr) if sect_pr is not None else len(body)
            for offset, el in enumerate(elements):
                body.insert(insert_idx + offset, el)

        saved = _save_python_docx(doc, src_path, output_path)
        return {"ok": True, "inserted_elements": len(elements), "output_path": saved}

    @staticmethod
    @atomicMg.atomic(
        "WordExtend",
        inputList=[
            atomicMg.param("file_path", types="Str", formType=_DOCX_FILE_FORM),
            atomicMg.param("start_paragraph", types="Int", required=False, formType=_INPUT_FORM),
            atomicMg.param("end_paragraph", types="Int", required=False, formType=_INPUT_FORM),
            atomicMg.param(
                "output_path",
                types="Str",
                required=False,
                formType=_DOCX_FILE_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def clear_paragraph_format(
        file_path: str,
        start_paragraph: int = 0,
        end_paragraph: int = 0,
        output_path: str = "",
    ) -> dict[str, Any]:
        """Clear paragraph and run formatting for the target paragraph range (or all paragraphs)."""
        doc, src_path = _open_python_docx(file_path)
        targets = _target_paragraphs(doc, start_paragraph, end_paragraph)
        for p in targets:
            try:
                p.style = doc.styles["Normal"]
            except KeyError:
                pass
            p.alignment = None
            pf = p.paragraph_format
            pf.left_indent = None
            pf.right_indent = None
            pf.first_line_indent = None
            pf.space_before = None
            pf.space_after = None
            pf.line_spacing = None
            for run in p.runs:
                run.bold = None
                run.italic = None
                run.underline = None
                run.font.name = None
                run.font.size = None
                run.font.color.rgb = None
        saved = _save_python_docx(doc, src_path, output_path)
        return {"ok": True, "cleared_paragraphs": len(targets), "output_path": saved}

    @staticmethod
    @atomicMg.atomic(
        "WordExtend",
        inputList=[
            atomicMg.param("file_path", types="Str", formType=_DOCX_FILE_FORM),
            atomicMg.param(
                "object_type",
                types="Str",
                formType=_SELECT_FORM,
                options=_OBJECT_TYPE_OPTIONS,
            ),
            atomicMg.param("index", types="Int", required=False, formType=_INPUT_FORM),
            atomicMg.param("delete_all", types="Bool", required=False, formType=_SWITCH_FORM),
            atomicMg.param(
                "output_path",
                types="Str",
                required=False,
                formType=_DOCX_FILE_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def delete_content_object(
        file_path: str,
        object_type: str = "paragraph",
        index: int = 1,
        delete_all: bool = False,
        output_path: str = "",
    ) -> dict[str, Any]:
        """Delete paragraph, table, or inline image object(s) by 1-based index."""
        doc, src_path = _open_python_docx(file_path)
        kind = str(object_type or "paragraph").strip().lower()
        removed = 0

        if kind == "paragraph":
            targets = list(doc.paragraphs) if delete_all else (
                [doc.paragraphs[index - 1]] if 1 <= index <= len(doc.paragraphs) else []
            )
            for p in targets:
                p._element.getparent().remove(p._element)
                removed += 1
        elif kind == "table":
            targets = list(doc.tables) if delete_all else (
                [doc.tables[index - 1]] if 1 <= index <= len(doc.tables) else []
            )
            for t in targets:
                t._element.getparent().remove(t._element)
                removed += 1
        elif kind == "image":
            shapes = list(doc.inline_shapes)
            targets = shapes if delete_all else ([shapes[index - 1]] if 1 <= index <= len(shapes) else [])
            for sh in targets:
                drawing = sh._inline.getparent()
                if drawing is not None and drawing.getparent() is not None:
                    drawing.getparent().remove(drawing)
                    removed += 1
        else:
            raise ValueError(f"Unsupported object_type '{object_type}'. Expected paragraph, table, or image.")

        saved = _save_python_docx(doc, src_path, output_path)
        return {"ok": True, "object_type": kind, "removed_count": removed, "output_path": saved}

    @staticmethod
    @atomicMg.atomic(
        "WordExtend",
        inputList=[
            atomicMg.param("file_path", types="Str", formType=_DOCX_FILE_FORM),
            atomicMg.param("paragraph_index", types="Int", formType=_INPUT_FORM),
            atomicMg.param("new_text", types="Str", formType=_TEXTAREA_FORM),
            atomicMg.param("old_text", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param(
                "output_path",
                types="Str",
                required=False,
                formType=_DOCX_FILE_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def replace_paragraph_text(
        file_path: str,
        paragraph_index: int,
        new_text: str,
        old_text: str = "",
        output_path: str = "",
    ) -> dict[str, Any]:
        """Replace text in a specific 1-based paragraph (full replacement or substring replacement)."""
        doc, src_path = _open_python_docx(file_path)
        if paragraph_index < 1 or paragraph_index > len(doc.paragraphs):
            raise IndexError(f"paragraph_index {paragraph_index} out of range (1..{len(doc.paragraphs)}).")
        p = doc.paragraphs[paragraph_index - 1]
        before = p.text
        updated = before.replace(old_text, new_text) if old_text else new_text
        if p.runs:
            p.runs[0].text = updated
            for r in p.runs[1:]:
                r.text = ""
        else:
            p.text = updated
        saved = _save_python_docx(doc, src_path, output_path)
        return {"ok": True, "paragraph_index": paragraph_index, "old_text": before, "new_text": updated, "output_path": saved}

    @staticmethod
    @atomicMg.atomic(
        "WordExtend",
        inputList=[
            atomicMg.param("file_path", types="Str", formType=_DOCX_FILE_FORM),
            atomicMg.param("table_index", types="Int", required=False, formType=_INPUT_FORM),
            atomicMg.param("style_name", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("border_color", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("header_bg_color", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param(
                "alignment",
                types="Str",
                required=False,
                formType=_SELECT_FORM,
                options=_ALIGN_OPTIONS,
            ),
            atomicMg.param(
                "output_path",
                types="Str",
                required=False,
                formType=_DOCX_FILE_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def set_table_style(
        file_path: str,
        table_index: int = 1,
        style_name: str = "Table Grid",
        border_color: str = "",
        header_bg_color: str = "",
        alignment: str = "",
        output_path: str = "",
    ) -> dict[str, Any]:
        """Apply style, borders, header shading, and cell alignment to a Word table."""
        from docx.enum.text import WD_ALIGN_PARAGRAPH

        doc, src_path = _open_python_docx(file_path)
        if table_index < 1 or table_index > len(doc.tables):
            raise IndexError(f"table_index {table_index} out of range (1..{len(doc.tables)}).")
        table = doc.tables[table_index - 1]
        if style_name:
            try:
                table.style = style_name
            except KeyError:
                pass
        if border_color:
            _set_table_borders(table, border_color)
        if header_bg_color and table.rows:
            for cell in table.rows[0].cells:
                _set_cell_shading(cell, header_bg_color)
        align_map = {
            "left": WD_ALIGN_PARAGRAPH.LEFT,
            "center": WD_ALIGN_PARAGRAPH.CENTER,
            "right": WD_ALIGN_PARAGRAPH.RIGHT,
            "justify": WD_ALIGN_PARAGRAPH.JUSTIFY,
        }
        if alignment and alignment.lower() in align_map:
            al = align_map[alignment.lower()]
            for row in table.rows:
                for cell in row.cells:
                    for p in cell.paragraphs:
                        p.alignment = al
        saved = _save_python_docx(doc, src_path, output_path)
        return {"ok": True, "table_index": table_index, "style_name": style_name, "output_path": saved}

    @staticmethod
    @atomicMg.atomic(
        "WordExtend",
        inputList=[
            atomicMg.param("file_path", types="Str", formType=_DOCX_FILE_FORM),
            atomicMg.param("table_index", types="Int", required=False, formType=_INPUT_FORM),
            atomicMg.param("row_index", types="Int", formType=_INPUT_FORM),
            atomicMg.param("end_row_index", types="Int", required=False, formType=_INPUT_FORM),
            atomicMg.param(
                "output_path",
                types="Str",
                required=False,
                formType=_DOCX_FILE_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def table_delete_row(
        file_path: str,
        row_index: int,
        table_index: int = 1,
        end_row_index: int = 0,
        output_path: str = "",
    ) -> dict[str, Any]:
        """Delete one row or a 1-based inclusive range of rows from a Word table."""
        doc, src_path = _open_python_docx(file_path)
        if table_index < 1 or table_index > len(doc.tables):
            raise IndexError(f"table_index {table_index} out of range (1..{len(doc.tables)}).")
        table = doc.tables[table_index - 1]
        s = max(1, int(row_index))
        e = int(end_row_index) if end_row_index and end_row_index > 0 else s
        if e < s:
            s, e = e, s
        if s > len(table.rows) or e > len(table.rows):
            raise IndexError(f"Row range {s}..{e} out of range (1..{len(table.rows)}).")
        removed = 0
        for idx in range(e - 1, s - 2, -1):
            tr = table.rows[idx]._tr
            table._tbl.remove(tr)
            removed += 1
        saved = _save_python_docx(doc, src_path, output_path)
        return {"ok": True, "table_index": table_index, "removed_rows": removed, "output_path": saved}

    @staticmethod
    @atomicMg.atomic(
        "WordExtend",
        inputList=[
            atomicMg.param("file_path", types="Str", formType=_DOCX_FILE_FORM),
            atomicMg.param("table_index", types="Int", required=False, formType=_INPUT_FORM),
            atomicMg.param("row_index", types="Int", formType=_INPUT_FORM),
            atomicMg.param("col_index", types="Int", formType=_INPUT_FORM),
            atomicMg.param("content", types="Any", formType=_INPUT_FORM),
            atomicMg.param(
                "output_path",
                types="Str",
                required=False,
                formType=_DOCX_FILE_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def table_write_cell(
        file_path: str,
        row_index: int,
        col_index: int,
        content: Any,
        table_index: int = 1,
        output_path: str = "",
    ) -> dict[str, Any]:
        """Write a scalar value into a single 1-based cell or a 2D list starting at ``(row_index, col_index)``."""
        doc, src_path = _open_python_docx(file_path)
        if table_index < 1 or table_index > len(doc.tables):
            raise IndexError(f"table_index {table_index} out of range (1..{len(doc.tables)}).")
        table = doc.tables[table_index - 1]
        written = 0
        if isinstance(content, list) and content and isinstance(content[0], list):
            for r_off, row_vals in enumerate(content):
                r = row_index - 1 + r_off
                while r >= len(table.rows):
                    table.add_row()
                for c_off, val in enumerate(row_vals):
                    c = col_index - 1 + c_off
                    if 0 <= c < len(table.rows[r].cells):
                        table.cell(r, c).text = str(val)
                        written += 1
        else:
            r, c = row_index - 1, col_index - 1
            if r < 0 or r >= len(table.rows) or c < 0 or c >= len(table.columns):
                raise IndexError(f"Cell ({row_index}, {col_index}) out of table bounds.")
            table.cell(r, c).text = str(content)
            written = 1
        saved = _save_python_docx(doc, src_path, output_path)
        return {"ok": True, "table_index": table_index, "written_cells": written, "output_path": saved}

    @staticmethod
    @atomicMg.atomic(
        "WordExtend",
        inputList=[
            atomicMg.param("file_path", types="Str", formType=_DOCX_FILE_FORM),
            atomicMg.param("table_index", types="Int", required=False, formType=_INPUT_FORM),
            atomicMg.param("rows_data", types="List", formType=_INPUT_FORM),
            atomicMg.param(
                "output_path",
                types="Str",
                required=False,
                formType=_DOCX_FILE_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def table_append_rows(
        file_path: str,
        rows_data: list[Any],
        table_index: int = 1,
        output_path: str = "",
    ) -> dict[str, Any]:
        """Append one row (1D list) or multiple rows (2D list) to the end of a Word table."""
        doc, src_path = _open_python_docx(file_path)
        if table_index < 1 or table_index > len(doc.tables):
            raise IndexError(f"table_index {table_index} out of range (1..{len(doc.tables)}).")
        table = doc.tables[table_index - 1]
        if not rows_data:
            return {"ok": True, "table_index": table_index, "added_rows": 0, "output_path": str(src_path)}
        matrix = rows_data if isinstance(rows_data[0], list) else [rows_data]
        for row_vals in matrix:
            new_row = table.add_row()
            for idx, val in enumerate(row_vals):
                if idx < len(new_row.cells):
                    new_row.cells[idx].text = str(val)
        saved = _save_python_docx(doc, src_path, output_path)
        return {
            "ok": True,
            "table_index": table_index,
            "added_rows": len(matrix),
            "total_rows": len(table.rows),
            "output_path": saved,
        }

    @staticmethod
    @atomicMg.atomic(
        "WordExtend",
        inputList=[
            atomicMg.param("file_path", types="Str", formType=_DOCX_FILE_FORM),
            atomicMg.param("table_index", types="Int", required=False, formType=_INPUT_FORM),
            atomicMg.param("start_row", types="Int", formType=_INPUT_FORM),
            atomicMg.param("start_col", types="Int", formType=_INPUT_FORM),
            atomicMg.param("end_row", types="Int", formType=_INPUT_FORM),
            atomicMg.param("end_col", types="Int", formType=_INPUT_FORM),
            atomicMg.param(
                "output_path",
                types="Str",
                required=False,
                formType=_DOCX_FILE_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def merge_table_cells(
        file_path: str,
        start_row: int,
        start_col: int,
        end_row: int,
        end_col: int,
        table_index: int = 1,
        output_path: str = "",
    ) -> dict[str, Any]:
        """Merge a rectangular range of cells (1-based inclusive) in a Word table."""
        doc, src_path = _open_python_docx(file_path)
        if table_index < 1 or table_index > len(doc.tables):
            raise IndexError(f"table_index {table_index} out of range (1..{len(doc.tables)}).")
        table = doc.tables[table_index - 1]
        c1 = table.cell(start_row - 1, start_col - 1)
        c2 = table.cell(end_row - 1, end_col - 1)
        c1.merge(c2)
        saved = _save_python_docx(doc, src_path, output_path)
        return {
            "ok": True,
            "table_index": table_index,
            "merged_range": [start_row, start_col, end_row, end_col],
            "output_path": saved,
        }

    @staticmethod
    @atomicMg.atomic(
        "WordExtend",
        inputList=[
            atomicMg.param("file_path", types="Str", formType=_DOCX_FILE_FORM),
            atomicMg.param("output_dir", types="Str", formType=_FOLDER_FORM),
        ],
        outputList=[atomicMg.param("exported_images", types="List", formType=_RESULT_FORM)],
    )
    def export_images(file_path: str, output_dir: str) -> list[str]:
        """Extract all embedded images from a ``.docx`` package into ``output_dir``."""
        _, src_path, _ = _unwrap_doc(file_path)
        if src_path is None or not src_path.is_file():
            raise FileNotFoundError(f"Word document not found: {file_path}")
        out = Path(output_dir).expanduser().resolve()
        out.mkdir(parents=True, exist_ok=True)
        saved_paths: list[str] = []
        with zipfile.ZipFile(src_path, "r") as zf:
            for name in sorted(zf.namelist()):
                if name.startswith("word/media/") and not name.endswith("/"):
                    fname = Path(name).name
                    dst = out / fname
                    dst.write_bytes(zf.read(name))
                    saved_paths.append(str(dst))
        return saved_paths

    @staticmethod
    @atomicMg.atomic(
        "WordExtend",
        inputList=[
            atomicMg.param("file_path", types="Str", formType=_DOCX_FILE_FORM),
            atomicMg.param("output_html_path", types="Str", formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def save_as_html(file_path: str, output_html_path: str) -> dict[str, Any]:
        """Convert a Word ``.docx`` document into a self-contained UTF-8 HTML file."""
        raw, src_path, is_com = _unwrap_doc(file_path)
        dst = Path(output_html_path).expanduser().resolve()
        dst.parent.mkdir(parents=True, exist_ok=True)
        if is_com and raw is not None:
            raw.SaveAs2(str(dst), FileFormat=8)
            return {"ok": True, "output_path": str(dst), "mode": "com"}

        doc, _ = _open_python_docx(src_path)
        parts = [
            "<!DOCTYPE html>",
            '<html lang="zh-CN"><head><meta charset="utf-8">',
            f"<title>{html.escape(src_path.stem if src_path else 'Document')}</title>",
            "<style>body{font-family:sans-serif;line-height:1.6;max-width:860px;margin:24px auto;padding:0 16px;}"
            "table{border-collapse:collapse;width:100%;margin:12px 0;}td,th{border:1px solid #ccc;padding:6px 10px;}</style>",
            "</head><body>",
        ]
        for p in doc.paragraphs:
            style_name = (p.style.name if p.style else "").lower()
            m = re.match(r"heading\s*(\d)", style_name)
            tag = f"h{min(6, int(m.group(1)))}" if m else "p"
            run_html: list[str] = []
            for r in p.runs:
                txt = html.escape(r.text)
                if not txt:
                    continue
                if r.bold:
                    txt = f"<strong>{txt}</strong>"
                if r.italic:
                    txt = f"<em>{txt}</em>"
                if r.underline:
                    txt = f"<u>{txt}</u>"
                if r.font.color and r.font.color.rgb:
                    txt = f'<span style="color:#{r.font.color.rgb}">{txt}</span>'
                run_html.append(txt)
            inner = "".join(run_html) or html.escape(p.text)
            parts.append(f"<{tag}>{inner}</{tag}>")
        for tbl in doc.tables:
            parts.append("<table>")
            for row in tbl.rows:
                parts.append("<tr>" + "".join(f"<td>{html.escape(c.text)}</td>" for c in row.cells) + "</tr>")
            parts.append("</table>")
        parts.append("</body></html>")
        dst.write_text("\n".join(parts), encoding="utf-8")
        return {"ok": True, "output_path": str(dst), "mode": "python-docx"}

    @staticmethod
    @atomicMg.atomic(
        "WordExtend",
        inputList=[
            atomicMg.param("file_path", types="Str", formType=_DOCX_FILE_FORM),
            atomicMg.param("target_color", types="Str", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("colored_runs", types="List", formType=_RESULT_FORM)],
    )
    def get_colored_text(file_path: str, target_color: str = "") -> list[dict[str, Any]]:
        """Extract all text runs with explicit font colors (optionally filtered by hex ``target_color``)."""
        doc, _ = _open_python_docx(file_path)
        want = str(target_color or "").strip().lstrip("#").upper()
        results: list[dict[str, Any]] = []
        for p_idx, p in enumerate(doc.paragraphs, start=1):
            for r_idx, r in enumerate(p.runs, start=1):
                if not r.text:
                    continue
                rgb = r.font.color.rgb if (r.font.color and r.font.color.rgb) else None
                if rgb is None:
                    continue
                hex_val = str(rgb).upper()
                if want and hex_val != want:
                    continue
                if not want and hex_val == "000000":
                    continue
                results.append(
                    {
                        "paragraph_index": p_idx,
                        "run_index": r_idx,
                        "color": f"#{hex_val}",
                        "text": r.text,
                    }
                )
        return results

    @staticmethod
    @atomicMg.atomic(
        "WordExtend",
        inputList=[
            atomicMg.param("file_path", types="Str", formType=_DOCX_FILE_FORM),
            atomicMg.param(
                "output_path",
                types="Str",
                required=False,
                formType=_DOCX_FILE_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def update_toc(file_path: str, output_path: str = "") -> dict[str, Any]:
        """Update Tables of Contents (live COM update or OOXML ``updateFields`` flag + heading summary)."""
        raw, src_path, is_com = _unwrap_doc(file_path)
        if is_com and raw is not None:
            count = raw.TablesOfContents.Count
            for i in range(1, count + 1):
                raw.TablesOfContents(i).Update()
            return {"ok": True, "updated_count": count, "mode": "com"}

        doc, src_path = _open_python_docx(src_path)
        _enable_update_fields_on_open(doc)
        headings: list[dict[str, Any]] = []
        for idx, p in enumerate(doc.paragraphs, start=1):
            sname = p.style.name if p.style else ""
            m = re.match(r"Heading\s*(\d+)", sname, re.IGNORECASE)
            if m and p.text.strip():
                headings.append({"paragraph_index": idx, "level": int(m.group(1)), "text": p.text.strip()})
        saved = _save_python_docx(doc, src_path, output_path)
        return {"ok": True, "headings_count": len(headings), "headings": headings, "output_path": saved}

    @staticmethod
    @atomicMg.atomic(
        "WordExtend",
        inputList=[
            atomicMg.param("file_path", types="Str", formType=_DOCX_FILE_FORM),
            atomicMg.param("image_index", types="Int", required=False, formType=_INPUT_FORM),
            atomicMg.param("width_cm", types="Float", required=False, formType=_INPUT_FORM),
            atomicMg.param("height_cm", types="Float", required=False, formType=_INPUT_FORM),
            atomicMg.param("scale_percent", types="Float", required=False, formType=_INPUT_FORM),
            atomicMg.param(
                "output_path",
                types="Str",
                required=False,
                formType=_DOCX_FILE_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def resize_images(
        file_path: str,
        image_index: int = 0,
        width_cm: float = 0.0,
        height_cm: float = 0.0,
        scale_percent: float = 0.0,
        output_path: str = "",
    ) -> dict[str, Any]:
        """Resize one inline image (1-based ``image_index``) or all images (0) in a Word document."""
        from docx.shared import Cm

        doc, src_path = _open_python_docx(file_path)
        shapes = list(doc.inline_shapes)
        targets = shapes if image_index <= 0 else (
            [shapes[image_index - 1]] if 1 <= image_index <= len(shapes) else []
        )
        for sh in targets:
            orig_w, orig_h = int(sh.width), int(sh.height)
            if scale_percent and scale_percent > 0:
                factor = float(scale_percent) / 100.0
                sh.width = int(orig_w * factor)
                sh.height = int(orig_h * factor)
            else:
                if width_cm and width_cm > 0 and height_cm and height_cm > 0:
                    sh.width = Cm(float(width_cm))
                    sh.height = Cm(float(height_cm))
                elif width_cm and width_cm > 0:
                    new_w = Cm(float(width_cm))
                    ratio = float(new_w) / orig_w if orig_w else 1.0
                    sh.width = new_w
                    sh.height = int(orig_h * ratio)
                elif height_cm and height_cm > 0:
                    new_h = Cm(float(height_cm))
                    ratio = float(new_h) / orig_h if orig_h else 1.0
                    sh.height = new_h
                    sh.width = int(orig_w * ratio)
        saved = _save_python_docx(doc, src_path, output_path)
        return {"ok": True, "resized_count": len(targets), "output_path": saved}

    @staticmethod
    @atomicMg.atomic(
        "WordExtend",
        inputList=[
            atomicMg.param("file_path", types="Str", formType=_DOCX_FILE_FORM),
            atomicMg.param(
                "output_path",
                types="Str",
                required=False,
                formType=_DOCX_FILE_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def delete_blank_pages(file_path: str, output_path: str = "") -> dict[str, Any]:
        """Remove trailing empty paragraphs and empty page-break paragraphs that produce blank pages."""
        from docx.oxml.ns import qn

        doc, src_path = _open_python_docx(file_path)
        removed = 0

        # Remove paragraphs whose only content is a page break (no text and no drawings)
        for p in list(doc.paragraphs):
            has_text = bool(p.text.strip())
            has_drawing = bool(p._p.findall(f".//{qn('w:drawing')}"))
            brs = [br for br in p._p.findall(f".//{qn('w:br')}") if br.get(qn("w:type")) == "page"]
            if not has_text and not has_drawing and brs:
                p._p.getparent().remove(p._p)
                removed += 1

        # Trim trailing empty paragraphs at the end of the document
        while doc.paragraphs:
            last = doc.paragraphs[-1]
            has_drawing = bool(last._p.findall(f".//{qn('w:drawing')}"))
            if not last.text.strip() and not has_drawing:
                last._p.getparent().remove(last._p)
                removed += 1
            else:
                break

        saved = _save_python_docx(doc, src_path, output_path)
        return {"ok": True, "removed_elements": removed, "output_path": saved}

    @staticmethod
    @atomicMg.atomic(
        "WordExtend",
        inputList=[
            atomicMg.param("file_path", types="Str", formType=_DOCX_FILE_FORM),
            atomicMg.param("title", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("min_level", types="Int", required=False, formType=_INPUT_FORM),
            atomicMg.param("max_level", types="Int", required=False, formType=_INPUT_FORM),
            atomicMg.param("show_page_numbers", types="Bool", required=False, formType=_SWITCH_FORM),
            atomicMg.param("use_hyperlinks", types="Bool", required=False, formType=_SWITCH_FORM),
            atomicMg.param(
                "output_path",
                types="Str",
                required=False,
                formType=_DOCX_FILE_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def insert_toc(
        file_path: str,
        title: str = "目录",
        min_level: int = 1,
        max_level: int = 3,
        show_page_numbers: bool = True,
        use_hyperlinks: bool = True,
        output_path: str = "",
    ) -> dict[str, Any]:
        """Insert a Word Table of Contents field at the beginning of the document."""
        doc, src_path = _open_python_docx(file_path)
        if doc.paragraphs:
            toc_p = doc.paragraphs[0].insert_paragraph_before("")
            if title:
                toc_p.insert_paragraph_before(title)
        else:
            if title:
                doc.add_paragraph(title)
            toc_p = doc.add_paragraph("")
        instr = _build_toc_field_paragraph(
            toc_p,
            min_level=min_level,
            max_level=max_level,
            show_page_numbers=show_page_numbers,
            use_hyperlinks=use_hyperlinks,
        )
        _enable_update_fields_on_open(doc)
        saved = _save_python_docx(doc, src_path, output_path)
        return {"ok": True, "instruction": instr, "output_path": saved}

    @staticmethod
    @atomicMg.atomic(
        "WordExtend",
        inputList=[
            atomicMg.param("file_path", types="Str", formType=_DOCX_FILE_FORM),
            atomicMg.param("min_level", types="Int", required=False, formType=_INPUT_FORM),
            atomicMg.param("max_level", types="Int", required=False, formType=_INPUT_FORM),
            atomicMg.param("show_page_numbers", types="Bool", required=False, formType=_SWITCH_FORM),
            atomicMg.param("use_hyperlinks", types="Bool", required=False, formType=_SWITCH_FORM),
            atomicMg.param(
                "output_path",
                types="Str",
                required=False,
                formType=_DOCX_FILE_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def configure_toc(
        file_path: str,
        min_level: int = 1,
        max_level: int = 3,
        show_page_numbers: bool = True,
        use_hyperlinks: bool = True,
        output_path: str = "",
    ) -> dict[str, Any]:
        """Configure heading levels and display flags of an existing TOC field (or insert one if absent)."""
        from docx.oxml.ns import qn

        doc, src_path = _open_python_docx(file_path)
        lo = max(1, min(9, int(min_level)))
        hi = max(lo, min(9, int(max_level)))
        switches = [f'TOC \\o "{lo}-{hi}"']
        if use_hyperlinks:
            switches.append("\\h")
        switches.append("\\z")
        if not show_page_numbers:
            switches.append("\\n")
        switches.append("\\u")
        new_instr = f" {' '.join(switches)} "

        updated = 0
        for instr_el in doc.element.body.findall(f".//{qn('w:instrText')}"):
            if instr_el.text and "TOC" in instr_el.text:
                instr_el.text = new_instr
                updated += 1

        if updated == 0:
            toc_p = doc.paragraphs[0].insert_paragraph_before("") if doc.paragraphs else doc.add_paragraph("")
            _build_toc_field_paragraph(
                toc_p,
                min_level=lo,
                max_level=hi,
                show_page_numbers=show_page_numbers,
                use_hyperlinks=use_hyperlinks,
            )
            updated = 1

        _enable_update_fields_on_open(doc)
        saved = _save_python_docx(doc, src_path, output_path)
        return {"ok": True, "updated_tocs": updated, "instruction": new_instr.strip(), "output_path": saved}

    @staticmethod
    @atomicMg.atomic(
        "WordExtend",
        inputList=[
            atomicMg.param("file_path", types="Str", formType=_DOCX_FILE_FORM),
            atomicMg.param("keyword", types="Str", formType=_INPUT_FORM),
            atomicMg.param("ignore_case", types="Bool", required=False, formType=_SWITCH_FORM),
            atomicMg.param("use_regex", types="Bool", required=False, formType=_SWITCH_FORM),
        ],
        outputList=[atomicMg.param("matches", types="List", formType=_RESULT_FORM)],
    )
    def find_text(
        file_path: str,
        keyword: str,
        ignore_case: bool = False,
        use_regex: bool = False,
    ) -> list[dict[str, Any]]:
        """Search for ``keyword`` (literal or regex) across all paragraphs and tables."""
        if not keyword:
            return []
        doc, _ = _open_python_docx(file_path)
        flags = re.IGNORECASE if ignore_case else 0
        pattern = re.compile(keyword if use_regex else re.escape(keyword), flags)
        matches: list[dict[str, Any]] = []

        for p_idx, p in enumerate(doc.paragraphs, start=1):
            for m in pattern.finditer(p.text):
                matches.append(
                    {
                        "location": "paragraph",
                        "paragraph_index": p_idx,
                        "start": m.start(),
                        "end": m.end(),
                        "matched": m.group(0),
                        "text": p.text,
                    }
                )
        for t_idx, tbl in enumerate(doc.tables, start=1):
            for r_idx, row in enumerate(tbl.rows, start=1):
                for c_idx, cell in enumerate(row.cells, start=1):
                    for m in pattern.finditer(cell.text):
                        matches.append(
                            {
                                "location": "table",
                                "table_index": t_idx,
                                "row_index": r_idx,
                                "col_index": c_idx,
                                "start": m.start(),
                                "end": m.end(),
                                "matched": m.group(0),
                                "text": cell.text,
                            }
                        )
        return matches

    @staticmethod
    @atomicMg.atomic(
        "WordExtend",
        inputList=[
            atomicMg.param("file_path", types="Str", formType=_DOCX_FILE_FORM),
            atomicMg.param("style_name", types="Str", formType=_INPUT_FORM),
            atomicMg.param("start_paragraph", types="Int", required=False, formType=_INPUT_FORM),
            atomicMg.param("end_paragraph", types="Int", required=False, formType=_INPUT_FORM),
            atomicMg.param(
                "output_path",
                types="Str",
                required=False,
                formType=_DOCX_FILE_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def set_style(
        file_path: str,
        style_name: str,
        start_paragraph: int = 0,
        end_paragraph: int = 0,
        output_path: str = "",
    ) -> dict[str, Any]:
        """Apply a named Word paragraph style (e.g. ``Heading 1``, ``Normal``) to target paragraphs."""
        doc, src_path = _open_python_docx(file_path)
        targets = _target_paragraphs(doc, start_paragraph, end_paragraph)
        for p in targets:
            p.style = style_name
        saved = _save_python_docx(doc, src_path, output_path)
        return {"ok": True, "style_name": style_name, "styled_paragraphs": len(targets), "output_path": saved}

    @staticmethod
    @atomicMg.atomic(
        "WordExtend",
        inputList=[
            atomicMg.param("file_path", types="Str", formType=_DOCX_FILE_FORM),
            atomicMg.param("start_paragraph", types="Int", required=False, formType=_INPUT_FORM),
            atomicMg.param("end_paragraph", types="Int", required=False, formType=_INPUT_FORM),
            atomicMg.param(
                "alignment",
                types="Str",
                required=False,
                formType=_SELECT_FORM,
                options=_ALIGN_OPTIONS,
            ),
            atomicMg.param("line_spacing", types="Float", required=False, formType=_INPUT_FORM),
            atomicMg.param("space_before_pt", types="Float", required=False, formType=_INPUT_FORM),
            atomicMg.param("space_after_pt", types="Float", required=False, formType=_INPUT_FORM),
            atomicMg.param("first_line_indent_cm", types="Float", required=False, formType=_INPUT_FORM),
            atomicMg.param("left_indent_cm", types="Float", required=False, formType=_INPUT_FORM),
            atomicMg.param(
                "output_path",
                types="Str",
                required=False,
                formType=_DOCX_FILE_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def set_paragraph_format(
        file_path: str,
        start_paragraph: int = 0,
        end_paragraph: int = 0,
        alignment: str = "",
        line_spacing: float = 0.0,
        space_before_pt: float = -1.0,
        space_after_pt: float = -1.0,
        first_line_indent_cm: float = -1.0,
        left_indent_cm: float = -1.0,
        output_path: str = "",
    ) -> dict[str, Any]:
        """Set alignment, line spacing, spacing before/after, and indentation for target paragraphs."""
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.shared import Cm, Pt

        doc, src_path = _open_python_docx(file_path)
        targets = _target_paragraphs(doc, start_paragraph, end_paragraph)
        align_map = {
            "left": WD_ALIGN_PARAGRAPH.LEFT,
            "center": WD_ALIGN_PARAGRAPH.CENTER,
            "right": WD_ALIGN_PARAGRAPH.RIGHT,
            "justify": WD_ALIGN_PARAGRAPH.JUSTIFY,
        }
        for p in targets:
            if alignment and alignment.lower() in align_map:
                p.alignment = align_map[alignment.lower()]
            pf = p.paragraph_format
            if line_spacing and line_spacing > 0:
                pf.line_spacing = float(line_spacing)
            if space_before_pt is not None and space_before_pt >= 0:
                pf.space_before = Pt(float(space_before_pt))
            if space_after_pt is not None and space_after_pt >= 0:
                pf.space_after = Pt(float(space_after_pt))
            if first_line_indent_cm is not None and first_line_indent_cm >= 0:
                pf.first_line_indent = Cm(float(first_line_indent_cm))
            if left_indent_cm is not None and left_indent_cm >= 0:
                pf.left_indent = Cm(float(left_indent_cm))
        saved = _save_python_docx(doc, src_path, output_path)
        return {"ok": True, "formatted_paragraphs": len(targets), "output_path": saved}

    @staticmethod
    @atomicMg.atomic(
        "WordExtend",
        inputList=[
            atomicMg.param("file_path", types="Str", formType=_DOCX_FILE_FORM),
            atomicMg.param("start_paragraph", types="Int", required=False, formType=_INPUT_FORM),
            atomicMg.param("end_paragraph", types="Int", required=False, formType=_INPUT_FORM),
            atomicMg.param("font_name", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param("font_size_pt", types="Float", required=False, formType=_INPUT_FORM),
            atomicMg.param("bold", types="Bool", required=False, formType=_SWITCH_FORM),
            atomicMg.param("italic", types="Bool", required=False, formType=_SWITCH_FORM),
            atomicMg.param("underline", types="Bool", required=False, formType=_SWITCH_FORM),
            atomicMg.param("color_hex", types="Str", required=False, formType=_INPUT_FORM),
            atomicMg.param(
                "output_path",
                types="Str",
                required=False,
                formType=_DOCX_FILE_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("result", types="Dict", formType=_RESULT_FORM)],
    )
    def set_font(
        file_path: str,
        start_paragraph: int = 0,
        end_paragraph: int = 0,
        font_name: str = "",
        font_size_pt: float = 0.0,
        bold: bool | None = None,
        italic: bool | None = None,
        underline: bool | None = None,
        color_hex: str = "",
        output_path: str = "",
    ) -> dict[str, Any]:
        """Set font family, size, weight, style, underline, and RGB color on target paragraphs."""
        from docx.oxml.ns import qn
        from docx.shared import Pt

        doc, src_path = _open_python_docx(file_path)
        targets = _target_paragraphs(doc, start_paragraph, end_paragraph)
        rgb = _parse_hex_rgb(color_hex) if color_hex else None
        runs_updated = 0
        for p in targets:
            runs = p.runs if p.runs else [p.add_run(p.text)]
            for r in runs:
                if font_name:
                    r.font.name = font_name
                    r._element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), font_name)
                if font_size_pt and font_size_pt > 0:
                    r.font.size = Pt(float(font_size_pt))
                if bold is not None:
                    r.bold = bool(bold)
                if italic is not None:
                    r.italic = bool(italic)
                if underline is not None:
                    r.underline = bool(underline)
                if rgb is not None:
                    r.font.color.rgb = rgb
                runs_updated += 1
        saved = _save_python_docx(doc, src_path, output_path)
        return {"ok": True, "updated_runs": runs_updated, "output_path": saved}

    @staticmethod
    @atomicMg.atomic(
        "WordExtend",
        inputList=[
            atomicMg.param("file_path", types="Str", formType=_DOCX_FILE_FORM),
            atomicMg.param("start_paragraph", types="Int", required=False, formType=_INPUT_FORM),
            atomicMg.param("end_paragraph", types="Int", required=False, formType=_INPUT_FORM),
            atomicMg.param(
                "output_path",
                types="Str",
                required=False,
                formType=_DOCX_FILE_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("cut_result", types="Dict", formType=_RESULT_FORM)],
    )
    def cut_selection(
        file_path: str,
        start_paragraph: int = 1,
        end_paragraph: int = 1,
        output_path: str = "",
    ) -> dict[str, Any]:
        """Cut selected content (COM ``Selection.Cut()`` or remove target paragraph range in ``.docx``)."""
        raw, src_path, is_com = _unwrap_doc(file_path)
        if is_com and raw is not None:
            raw.Activate()
            sel = raw.Application.Selection
            text = sel.Text
            sel.Cut()
            return {"ok": True, "text": text, "mode": "com"}

        doc, src_path = _open_python_docx(src_path)
        targets = _target_paragraphs(doc, start_paragraph, end_paragraph)
        cut_text = "\n".join(p.text for p in targets)
        for p in targets:
            p._element.getparent().remove(p._element)
        saved = _save_python_docx(doc, src_path, output_path)
        return {"ok": True, "text": cut_text, "removed_paragraphs": len(targets), "output_path": saved}

    @staticmethod
    @atomicMg.atomic(
        "WordExtend",
        inputList=[
            atomicMg.param("file_path", types="Str", formType=_DOCX_FILE_FORM),
            atomicMg.param("content", types="Str", required=False, formType=_TEXTAREA_FORM),
            atomicMg.param("paragraph_index", types="Int", required=False, formType=_INPUT_FORM),
            atomicMg.param(
                "output_path",
                types="Str",
                required=False,
                formType=_DOCX_FILE_FORM,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("paste_result", types="Dict", formType=_RESULT_FORM)],
    )
    def paste_content(
        file_path: str,
        content: str = "",
        paragraph_index: int = 0,
        output_path: str = "",
    ) -> dict[str, Any]:
        """Paste content (COM ``Selection.Paste()`` or insert text lines into ``.docx``)."""
        raw, src_path, is_com = _unwrap_doc(file_path)
        if is_com and raw is not None:
            raw.Activate()
            raw.Application.Selection.Paste()
            return {"ok": True, "mode": "com"}

        doc, src_path = _open_python_docx(src_path)
        lines = str(content or "").splitlines() or [""]
        if paragraph_index > 0 and paragraph_index <= len(doc.paragraphs):
            anchor = doc.paragraphs[paragraph_index - 1]
            for line in lines:
                anchor.insert_paragraph_before(line)
        else:
            for line in lines:
                doc.add_paragraph(line)
        saved = _save_python_docx(doc, src_path, output_path)
        return {"ok": True, "pasted_lines": len(lines), "output_path": saved}

    @staticmethod
    @atomicMg.atomic(
        "WordExtend",
        inputList=[
            atomicMg.param("file_path", types="Str", formType=_DOCX_FILE_FORM),
            atomicMg.param("start_paragraph", types="Int", required=False, formType=_INPUT_FORM),
            atomicMg.param("end_paragraph", types="Int", required=False, formType=_INPUT_FORM),
        ],
        outputList=[atomicMg.param("copy_result", types="Dict", formType=_RESULT_FORM)],
    )
    def copy_selection(
        file_path: str,
        start_paragraph: int = 0,
        end_paragraph: int = 0,
    ) -> dict[str, Any]:
        """Copy selected content (COM ``Selection.Copy()`` or read target paragraph range in ``.docx``)."""
        raw, src_path, is_com = _unwrap_doc(file_path)
        if is_com and raw is not None:
            raw.Activate()
            sel = raw.Application.Selection
            text = sel.Text
            sel.Copy()
            return {"ok": True, "text": text, "mode": "com"}

        doc, _ = _open_python_docx(src_path)
        targets = _target_paragraphs(doc, start_paragraph, end_paragraph)
        copied_text = "\n".join(p.text for p in targets)
        return {"ok": True, "text": copied_text, "copied_paragraphs": len(targets)}
