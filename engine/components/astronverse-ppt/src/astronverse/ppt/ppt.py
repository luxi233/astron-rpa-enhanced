"""PowerPoint (.pptx) automation atomic component for AstronRPA.

Supports creating, reading, template mail-merging, table/image insertion,
merging, and Markdown outline export for standard OpenXML ``.pptx`` files.
Uses pure-Python standard-library OOXML (ZIP + ``xml.etree.ElementTree``)
with zero mandatory third-party dependencies so it runs reliably in offline
and minimal environments while producing valid PowerPoint/Keynote/WPS decks.
"""

from __future__ import annotations

import pathlib
import re
import zipfile
from typing import Any
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

from astronverse.actionlib import (
    AtomicFormType,
    AtomicFormTypeMeta,
    AtomicLevel,
)
from astronverse.actionlib.atomic import atomicMg

_PPTX_FILE_FORM = AtomicFormTypeMeta(
    type=AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
    params={"filters": [".pptx"], "file_type": "file"},
)
_IMAGE_FILE_FORM = AtomicFormTypeMeta(
    type=AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
    params={"filters": [".png", ".jpg", ".jpeg", ".bmp", ".webp", ".gif"], "file_type": "file"},
)

NS_P = "http://schemas.openxmlformats.org/presentationml/2006/main"
NS_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
NS_CT = "http://schemas.openxmlformats.org/package/2006/content-types"

SLIDE_WIDTH_16_9 = 12192000  # 13.333 in in EMU
SLIDE_HEIGHT_16_9 = 6858000  # 7.5 in in EMU
SLIDE_WIDTH_4_3 = 9144000  # 10 in in EMU
SLIDE_HEIGHT_4_3 = 6858000  # 7.5 in in EMU

_SLIDE_XML_RE = re.compile(r"^ppt/slides/slide(\d+)\.xml$")


def _slide_index(name: str) -> int:
    match = _SLIDE_XML_RE.match(name)
    return int(match.group(1)) if match else 0


def _build_content_types(slide_count: int, media_exts: set[str], note_indices: set[int]) -> str:
    defaults = [
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
        '<Default Extension="xml" ContentType="application/xml"/>',
    ]
    mime_map = {
        "png": "image/png",
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "gif": "image/gif",
        "bmp": "image/bmp",
        "webp": "image/webp",
    }
    for ext in sorted(media_exts):
        ct = mime_map.get(ext.lower(), "application/octet-stream")
        defaults.append(f'<Default Extension="{escape(ext.lower())}" ContentType="{ct}"/>')

    overrides = [
        '<Override PartName="/ppt/presentation.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>',
    ]
    for i in range(1, slide_count + 1):
        overrides.append(
            f'<Override PartName="/ppt/slides/slide{i}.xml" '
            f'ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
        )
    for i in sorted(note_indices):
        overrides.append(
            f'<Override PartName="/ppt/notesSlides/notesSlide{i}.xml" '
            f'ContentType="application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml"/>'
        )

    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<Types xmlns="{NS_CT}">' + "".join(defaults) + "".join(overrides) + "</Types>"
    )


def _build_root_rels() -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<Relationships xmlns="{NS_REL}">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="ppt/presentation.xml"/>'
        "</Relationships>"
    )


def _build_presentation_xml(slide_count: int, widescreen: bool = True) -> str:
    cx = SLIDE_WIDTH_16_9 if widescreen else SLIDE_WIDTH_4_3
    cy = SLIDE_HEIGHT_16_9 if widescreen else SLIDE_HEIGHT_4_3
    sld_ids = "".join(f'<p:sldId id="{255 + i}" r:id="rId{i}"/>' for i in range(1, slide_count + 1))
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<p:presentation xmlns:a="{NS_A}" xmlns:r="{NS_R}" xmlns:p="{NS_P}">'
        f"<p:sldIdLst>{sld_ids}</p:sldIdLst>"
        f'<p:sldSz cx="{cx}" cy="{cy}"/>'
        '<p:notesSz cx="6858000" cy="9144000"/>'
        "</p:presentation>"
    )


def _build_presentation_rels(slide_count: int) -> str:
    rels = "".join(
        f'<Relationship Id="rId{i}" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" '
        f'Target="slides/slide{i}.xml"/>'
        for i in range(1, slide_count + 1)
    )
    return (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="{NS_REL}">{rels}</Relationships>'
    )


def _make_text_shape(
    shape_id: int,
    name: str,
    x: int,
    y: int,
    cx: int,
    cy: int,
    paragraphs: list[str],
    font_size_pt: int = 18,
    bold: bool = False,
) -> str:
    sz = font_size_pt * 100
    b_attr = ' b="1"' if bold else ""
    para_xml = []
    for text in paragraphs:
        para_xml.append(f'<a:p><a:r><a:rPr lang="zh-CN" sz="{sz}"{b_attr}/><a:t>{escape(text)}</a:t></a:r></a:p>')
    if not para_xml:
        para_xml.append("<a:p/>")
    return (
        "<p:sp>"
        "<p:nvSpPr>"
        f'<p:cNvPr id="{shape_id}" name="{escape(name)}"/>'
        '<p:cNvSpPr txBox="1"/>'
        "<p:nvPr/>"
        "</p:nvSpPr>"
        "<p:spPr>"
        f'<a:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom>'
        "</p:spPr>"
        "<p:txBody>"
        '<a:bodyPr wrap="square"/>'
        "<a:lstStyle/>" + "".join(para_xml) + "</p:txBody>"
        "</p:sp>"
    )


def _build_content_slide_xml(title: str, bullets: list[str], subtitle: str = "") -> str:
    shapes = []
    if title:
        shapes.append(_make_text_shape(2, "Title", 609600, 457200, 10972800, 914400, [title], 32, bold=True))
    body_lines: list[str] = []
    if subtitle:
        body_lines.append(subtitle)
    body_lines.extend(bullets)
    if body_lines:
        shapes.append(_make_text_shape(3, "Body", 609600, 1600200, 10972800, 4572000, body_lines, 18, bold=False))
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<p:sld xmlns:a="{NS_A}" xmlns:r="{NS_R}" xmlns:p="{NS_P}">'
        "<p:cSld><p:spTree>"
        '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        "<p:grpSpPr/>" + "".join(shapes) + "</p:spTree></p:cSld></p:sld>"
    )


def _build_table_slide_xml(title: str, rows: list[list[Any]]) -> str:
    shapes = []
    if title:
        shapes.append(_make_text_shape(2, "Title", 609600, 365760, 10972800, 822960, [title], 28, bold=True))

    col_count = max((len(r) for r in rows), default=1)
    table_width = 10972800
    col_width = max(table_width // max(col_count, 1), 914400)
    grid_cols = "".join(f'<a:gridCol w="{col_width}"/>' for _ in range(col_count))

    tr_xml = []
    for row_idx, row in enumerate(rows):
        cells = []
        for c_idx in range(col_count):
            val = "" if c_idx >= len(row) or row[c_idx] is None else str(row[c_idx])
            b_attr = ' b="1"' if row_idx == 0 else ""
            cells.append(
                "<a:tc>"
                "<a:txBody><a:bodyPr/><a:lstStyle/>"
                f'<a:p><a:r><a:rPr lang="zh-CN" sz="1400"{b_attr}/><a:t>{escape(val)}</a:t></a:r></a:p>'
                "</a:txBody><a:tcPr/>"
                "</a:tc>"
            )
        tr_xml.append(f'<a:tr h="457200">{"".join(cells)}</a:tr>')

    table_frame = (
        "<p:graphicFrame>"
        "<p:nvGraphicFramePr>"
        '<p:cNvPr id="3" name="Table"/>'
        "<p:cNvGraphicFramePr/>"
        "<p:nvPr/>"
        "</p:nvGraphicFramePr>"
        f'<p:xfrm><a:off x="609600" y="1371600"/><a:ext cx="{table_width}" cy="4572000"/></p:xfrm>'
        "<a:graphic>"
        '<a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/table">'
        "<a:tbl>"
        '<a:tblPr firstRow="1" bandRow="1"/>'
        f"<a:tblGrid>{grid_cols}</a:tblGrid>" + "".join(tr_xml) + "</a:tbl></a:graphicData></a:graphic>"
        "</p:graphicFrame>"
    )
    shapes.append(table_frame)
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<p:sld xmlns:a="{NS_A}" xmlns:r="{NS_R}" xmlns:p="{NS_P}">'
        "<p:cSld><p:spTree>"
        '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        "<p:grpSpPr/>" + "".join(shapes) + "</p:spTree></p:cSld></p:sld>"
    )


def _build_image_slide_xml(title: str, rel_id: str, caption: str = "") -> str:
    shapes = []
    if title:
        shapes.append(_make_text_shape(2, "Title", 609600, 365760, 10972800, 822960, [title], 28, bold=True))
    pic = (
        "<p:pic>"
        "<p:nvPicPr>"
        '<p:cNvPr id="3" name="Image"/>'
        "<p:cNvPicPr/>"
        "<p:nvPr/>"
        "</p:nvPicPr>"
        "<p:blipFill>"
        f'<a:blip r:embed="{rel_id}"/>'
        "<a:stretch><a:fillRect/></a:stretch>"
        "</p:blipFill>"
        "<p:spPr>"
        '<a:xfrm><a:off x="1371600" y="1371600"/><a:ext cx="9448800" cy="4572000"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom>'
        "</p:spPr>"
        "</p:pic>"
    )
    shapes.append(pic)
    if caption:
        shapes.append(_make_text_shape(4, "Caption", 609600, 6100000, 10972800, 457200, [caption], 14, bold=False))
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<p:sld xmlns:a="{NS_A}" xmlns:r="{NS_R}" xmlns:p="{NS_P}">'
        "<p:cSld><p:spTree>"
        '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        "<p:grpSpPr/>" + "".join(shapes) + "</p:spTree></p:cSld></p:sld>"
    )


def _build_notes_xml(notes: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<p:notes xmlns:a="{NS_A}" xmlns:r="{NS_R}" xmlns:p="{NS_P}">'
        "<p:cSld><p:spTree>"
        '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        "<p:grpSpPr/>"
        + _make_text_shape(2, "Notes", 685800, 685800, 5486400, 7772400, [notes], 12, bold=False)
        + "</p:spTree></p:cSld></p:notes>"
    )


def _read_package(pptx_path: pathlib.Path) -> dict[str, bytes]:
    with zipfile.ZipFile(pptx_path, "r") as zf:
        return {name: zf.read(name) for name in zf.namelist()}


def _write_package(pptx_path: pathlib.Path, files: dict[str, bytes], widescreen: bool = True) -> int:
    pptx_path.parent.mkdir(parents=True, exist_ok=True)
    slide_names = sorted((n for n in files if _SLIDE_XML_RE.match(n)), key=_slide_index)
    slide_count = len(slide_names)
    media_exts = {
        pathlib.Path(n).suffix.lstrip(".") for n in files if n.startswith("ppt/media/") and pathlib.Path(n).suffix
    }
    note_indices = {int(m.group(1)) for n in files if (m := re.match(r"^ppt/notesSlides/notesSlide(\d+)\.xml$", n))}

    files["[Content_Types].xml"] = _build_content_types(slide_count, media_exts, note_indices).encode("utf-8")
    files["_rels/.rels"] = _build_root_rels().encode("utf-8")
    files["ppt/presentation.xml"] = _build_presentation_xml(slide_count, widescreen=widescreen).encode("utf-8")
    files["ppt/_rels/presentation.xml.rels"] = _build_presentation_rels(slide_count).encode("utf-8")

    with zipfile.ZipFile(pptx_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in sorted(files.items()):
            zf.writestr(name, data)
    return slide_count


def _extract_slide_info(xml_bytes: bytes, notes_bytes: bytes | None = None) -> dict[str, Any]:
    root = ET.fromstring(xml_bytes)
    title = ""
    paragraphs: list[str] = []
    tables: list[list[list[str]]] = []

    for sp in root.findall(f".//{{{NS_P}}}sp"):
        c_nv = sp.find(f"./{{{NS_P}}}nvSpPr/{{{NS_P}}}cNvPr")
        name = c_nv.attrib.get("name", "") if c_nv is not None else ""
        lines: list[str] = []
        for p in sp.findall(f".//{{{NS_A}}}p"):
            text = "".join(t.text or "" for t in p.findall(f".//{{{NS_A}}}t")).strip()
            if text:
                lines.append(text)
        if not lines:
            continue
        if not title and ("title" in name.lower() or len(paragraphs) == 0):
            title = lines[0]
            if len(lines) > 1:
                paragraphs.extend(lines[1:])
        else:
            paragraphs.extend(lines)

    for tbl in root.findall(f".//{{{NS_A}}}tbl"):
        table_rows: list[list[str]] = []
        for tr in tbl.findall(f"./{{{NS_A}}}tr"):
            row_vals: list[str] = []
            for tc in tr.findall(f"./{{{NS_A}}}tc"):
                cell_text = "".join(t.text or "" for t in tc.findall(f".//{{{NS_A}}}t")).strip()
                row_vals.append(cell_text)
            table_rows.append(row_vals)
        if table_rows:
            tables.append(table_rows)

    notes_text = ""
    if notes_bytes:
        n_root = ET.fromstring(notes_bytes)
        notes_text = "\n".join(t.text.strip() for t in n_root.findall(f".//{{{NS_A}}}t") if t.text and t.text.strip())

    return {
        "title": title,
        "paragraphs": paragraphs,
        "tables": tables,
        "notes": notes_text,
    }


class PowerPoint:
    """Atomic PowerPoint (.pptx) operations for AstronRPA."""

    @staticmethod
    @atomicMg.atomic(
        "PowerPoint",
        inputList=[
            atomicMg.param("file_path", types="Str", formType=_PPTX_FILE_FORM),
            atomicMg.param(
                "title",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                required=False,
            ),
            atomicMg.param(
                "subtitle",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                required=False,
            ),
            atomicMg.param(
                "widescreen",
                types="Bool",
                formType=AtomicFormTypeMeta(type=AtomicFormType.SWITCH.value),
                level=AtomicLevel.ADVANCED.value,
                required=False,
            ),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def create_presentation(
        file_path: str,
        title: str = "",
        subtitle: str = "",
        widescreen: bool = True,
    ) -> dict[str, Any]:
        """Create a new .pptx file, optionally with a cover title slide."""
        target = pathlib.Path(file_path).expanduser().resolve()
        files: dict[str, bytes] = {}
        if title or subtitle:
            files["ppt/slides/slide1.xml"] = _build_content_slide_xml(title, [], subtitle).encode("utf-8")
        count = _write_package(target, files, widescreen=widescreen)
        return {"file_path": str(target), "slide_count": count, "widescreen": widescreen}

    @staticmethod
    @atomicMg.atomic(
        "PowerPoint",
        inputList=[
            atomicMg.param("file_path", types="Str", formType=_PPTX_FILE_FORM),
            atomicMg.param(
                "title",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "bullets",
                types="List",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                required=False,
            ),
            atomicMg.param(
                "notes",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
                level=AtomicLevel.ADVANCED.value,
                required=False,
            ),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def add_slide(
        file_path: str,
        title: str,
        bullets: list[str] | None = None,
        notes: str = "",
    ) -> dict[str, Any]:
        """Append a content slide with title, bullet items, and optional speaker notes."""
        target = pathlib.Path(file_path).expanduser().resolve()
        files = _read_package(target) if target.exists() else {}
        next_idx = max((_slide_index(n) for n in files if _SLIDE_XML_RE.match(n)), default=0) + 1
        files[f"ppt/slides/slide{next_idx}.xml"] = _build_content_slide_xml(
            title, [str(b) for b in (bullets or [])]
        ).encode("utf-8")
        if notes:
            files[f"ppt/notesSlides/notesSlide{next_idx}.xml"] = _build_notes_xml(notes).encode("utf-8")
        count = _write_package(target, files)
        return {"file_path": str(target), "slide_index": next_idx, "slide_count": count}

    @staticmethod
    @atomicMg.atomic(
        "PowerPoint",
        inputList=[
            atomicMg.param("file_path", types="Str", formType=_PPTX_FILE_FORM),
            atomicMg.param(
                "title",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "rows",
                types="List",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "notes",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
                level=AtomicLevel.ADVANCED.value,
                required=False,
            ),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def add_table_slide(
        file_path: str,
        title: str,
        rows: list[list[Any]],
        notes: str = "",
    ) -> dict[str, Any]:
        """Append a slide containing a native OpenXML table built from a 2D list."""
        target = pathlib.Path(file_path).expanduser().resolve()
        files = _read_package(target) if target.exists() else {}
        next_idx = max((_slide_index(n) for n in files if _SLIDE_XML_RE.match(n)), default=0) + 1
        files[f"ppt/slides/slide{next_idx}.xml"] = _build_table_slide_xml(title, rows).encode("utf-8")
        if notes:
            files[f"ppt/notesSlides/notesSlide{next_idx}.xml"] = _build_notes_xml(notes).encode("utf-8")
        count = _write_package(target, files)
        return {
            "file_path": str(target),
            "slide_index": next_idx,
            "row_count": len(rows),
            "slide_count": count,
        }

    @staticmethod
    @atomicMg.atomic(
        "PowerPoint",
        inputList=[
            atomicMg.param("file_path", types="Str", formType=_PPTX_FILE_FORM),
            atomicMg.param(
                "title",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param("image_path", types="Str", formType=_IMAGE_FILE_FORM),
            atomicMg.param(
                "caption",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
                required=False,
            ),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def add_image_slide(
        file_path: str,
        title: str,
        image_path: str,
        caption: str = "",
    ) -> dict[str, Any]:
        """Append a slide embedding a local image file."""
        target = pathlib.Path(file_path).expanduser().resolve()
        img = pathlib.Path(image_path).expanduser().resolve()
        if not img.is_file():
            raise FileNotFoundError(f"Image file not found: {img}")

        files = _read_package(target) if target.exists() else {}
        next_idx = max((_slide_index(n) for n in files if _SLIDE_XML_RE.match(n)), default=0) + 1
        ext = img.suffix.lstrip(".").lower() or "png"
        media_name = f"image{next_idx}.{ext}"
        files[f"ppt/media/{media_name}"] = img.read_bytes()
        files[f"ppt/slides/slide{next_idx}.xml"] = _build_image_slide_xml(title, "rId1", caption).encode("utf-8")
        files[f"ppt/slides/_rels/slide{next_idx}.xml.rels"] = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<Relationships xmlns="{NS_REL}">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" '
            f'Target="../media/{media_name}"/>'
            "</Relationships>"
        ).encode()
        count = _write_package(target, files)
        return {
            "file_path": str(target),
            "slide_index": next_idx,
            "media_name": media_name,
            "slide_count": count,
        }

    @staticmethod
    @atomicMg.atomic(
        "PowerPoint",
        inputList=[atomicMg.param("file_path", types="Str", formType=_PPTX_FILE_FORM)],
        outputList=[
            atomicMg.param("slides", types="List", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def read_slides_text(file_path: str) -> list[dict[str, Any]]:
        """Extract titles, body text, tables, and notes from every slide in a .pptx file."""
        target = pathlib.Path(file_path).expanduser().resolve()
        files = _read_package(target)
        slide_names = sorted((n for n in files if _SLIDE_XML_RE.match(n)), key=_slide_index)
        result: list[dict[str, Any]] = []
        for s_name in slide_names:
            idx = _slide_index(s_name)
            notes_bytes = files.get(f"ppt/notesSlides/notesSlide{idx}.xml")
            info = _extract_slide_info(files[s_name], notes_bytes)
            info["slide_index"] = idx
            result.append(info)
        return result

    @staticmethod
    @atomicMg.atomic(
        "PowerPoint",
        inputList=[
            atomicMg.param("file_path", types="Str", formType=_PPTX_FILE_FORM),
            atomicMg.param(
                "replacements",
                types="Dict",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
            ),
            atomicMg.param(
                "output_path",
                types="Str",
                formType=_PPTX_FILE_FORM,
                level=AtomicLevel.ADVANCED.value,
                required=False,
            ),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def replace_placeholders(
        file_path: str,
        replacements: dict[str, Any],
        output_path: str = "",
    ) -> dict[str, Any]:
        """Replace placeholder tokens (e.g. ``{{company}}``) across all slides and notes."""
        src = pathlib.Path(file_path).expanduser().resolve()
        dst = pathlib.Path(output_path).expanduser().resolve() if output_path else src
        files = _read_package(src)
        replaced_count = 0

        for name, raw in list(files.items()):
            if not (name.startswith("ppt/slides/slide") or name.startswith("ppt/notesSlides/notesSlide")):
                continue
            if not name.endswith(".xml"):
                continue
            text = raw.decode("utf-8")
            for key, val in replacements.items():
                token = str(key)
                replacement = escape(str(val))
                if token in text:
                    replaced_count += text.count(token)
                    text = text.replace(token, replacement)
            files[name] = text.encode("utf-8")

        count = _write_package(dst, files)
        return {
            "file_path": str(dst),
            "slide_count": count,
            "replaced_count": replaced_count,
        }

    @staticmethod
    @atomicMg.atomic(
        "PowerPoint",
        inputList=[
            atomicMg.param(
                "source_files",
                types="List",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param("output_path", types="Str", formType=_PPTX_FILE_FORM),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def merge_presentations(
        source_files: list[str],
        output_path: str,
    ) -> dict[str, Any]:
        """Merge slides from multiple .pptx files in order into a single output presentation."""
        merged_files: dict[str, bytes] = {}
        slide_cursor = 0

        for src_str in source_files:
            src_path = pathlib.Path(src_str).expanduser().resolve()
            pkg = _read_package(src_path)
            slide_names = sorted((n for n in pkg if _SLIDE_XML_RE.match(n)), key=_slide_index)
            for s_name in slide_names:
                old_idx = _slide_index(s_name)
                slide_cursor += 1
                merged_files[f"ppt/slides/slide{slide_cursor}.xml"] = pkg[s_name]
                old_notes = f"ppt/notesSlides/notesSlide{old_idx}.xml"
                if old_notes in pkg:
                    merged_files[f"ppt/notesSlides/notesSlide{slide_cursor}.xml"] = pkg[old_notes]

        dst = pathlib.Path(output_path).expanduser().resolve()
        count = _write_package(dst, merged_files)
        return {
            "output_path": str(dst),
            "source_count": len(source_files),
            "slide_count": count,
        }

    @staticmethod
    @atomicMg.atomic(
        "PowerPoint",
        inputList=[atomicMg.param("file_path", types="Str", formType=_PPTX_FILE_FORM)],
        outputList=[
            atomicMg.param("markdown", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def export_outline_markdown(file_path: str) -> str:
        """Export a .pptx presentation's text, tables, and notes as Markdown."""
        slides = PowerPoint.read_slides_text(file_path=file_path)
        lines: list[str] = []
        for s in slides:
            heading = s["title"] or f"Slide {s['slide_index']}"
            lines.append(f"## {s['slide_index']}. {heading}")
            for p in s["paragraphs"]:
                lines.append(f"- {p}")
            for tbl in s["tables"]:
                if not tbl:
                    continue
                header = tbl[0]
                lines.append("")
                lines.append("| " + " | ".join(header) + " |")
                lines.append("| " + " | ".join("---" for _ in header) + " |")
                for row in tbl[1:]:
                    padded = row + [""] * (len(header) - len(row))
                    lines.append("| " + " | ".join(padded[: len(header)]) + " |")
            if s["notes"]:
                lines.append(f"> Notes: {s['notes']}")
            lines.append("")
        return "\n".join(lines).strip()
