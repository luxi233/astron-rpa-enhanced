"""Native PPTX template placeholder renderer (master/style preserving), speaker notes & structure extractor."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from astronverse.actionlib import AtomicLevel
from astronverse.actionlib.atomic import atomicMg

PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_.\-]+)\s*\}\}")


def _replace_in_text_frame(text_frame: Any, mapping: dict[str, Any]) -> int:
    replaced = 0
    for para in text_frame.paragraphs:
        full_text = "".join(run.text for run in para.runs) if para.runs else para.text
        if "{{" not in full_text:
            continue

        def _sub(match: re.Match[str]) -> str:
            nonlocal replaced
            key = match.group(1)
            if key in mapping:
                replaced += 1
                return str(mapping[key])
            return match.group(0)

        new_text = PLACEHOLDER_RE.sub(_sub, full_text)
        if new_text != full_text:
            if para.runs:
                # Preserve first run's font/color/size styling when replacing split placeholder runs
                para.runs[0].text = new_text
                for extra_run in para.runs[1:]:
                    extra_run.text = ""
            else:
                para.text = new_text
    return replaced


def _walk_shapes(shapes: Any):
    for shape in shapes:
        yield shape
        if getattr(shape, "shape_type", None) == 6 and hasattr(shape, "shapes"):
            yield from _walk_shapes(shape.shapes)


class PptTemplateExt:
    """Preserve native PPTX master layouts while filling {{var}} templates, editing notes, or extracting structure."""

    @staticmethod
    @atomicMg.atomic(
        "PptTemplateExt",
        inputList=[
            atomicMg.param("template_path", types="Str"),
            atomicMg.param("output_path", types="Str"),
            atomicMg.param("variables", types="Any"),
        ],
        outputList=[atomicMg.param("render_report", types="Dict")],
    )
    def render_pptx_template(
        template_path: str,
        output_path: str,
        variables: dict[str, Any] | str,
    ) -> dict[str, Any]:
        """Render a native .pptx template by replacing {{key}} placeholders across slides, tables, and notes."""
        from pptx import Presentation

        src = Path(template_path)
        if not src.is_file():
            raise FileNotFoundError(f"PPTX template not found: {template_path}")
        mapping = json.loads(variables) if isinstance(variables, str) else dict(variables or {})

        prs = Presentation(str(src))
        total_replacements = 0
        slides_touched = 0

        for slide in prs.slides:
            slide_reps = 0
            for shape in _walk_shapes(slide.shapes):
                if getattr(shape, "has_text_frame", False):
                    slide_reps += _replace_in_text_frame(shape.text_frame, mapping)
                if getattr(shape, "has_table", False):
                    for row in shape.table.rows:
                        for cell in row.cells:
                            slide_reps += _replace_in_text_frame(cell.text_frame, mapping)
            if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
                slide_reps += _replace_in_text_frame(slide.notes_slide.notes_text_frame, mapping)
            if slide_reps > 0:
                slides_touched += 1
                total_replacements += slide_reps

        dst = Path(output_path)
        dst.parent.mkdir(parents=True, exist_ok=True)
        prs.save(str(dst))
        return {
            "output_path": str(dst),
            "slide_count": len(prs.slides),
            "slides_touched": slides_touched,
            "replacements": total_replacements,
        }

    @staticmethod
    @atomicMg.atomic(
        "PptTemplateExt",
        inputList=[atomicMg.param("file_path", types="Str")],
        outputList=[atomicMg.param("notes_list", types="List")],
    )
    def get_slide_notes(file_path: str) -> list[dict[str, Any]]:
        """Read speaker notes from every slide in a .pptx deck (1-indexed)."""
        from pptx import Presentation

        p = Path(file_path)
        if not p.is_file():
            raise FileNotFoundError(f"PPTX file not found: {file_path}")
        prs = Presentation(str(p))
        result: list[dict[str, Any]] = []
        for idx, slide in enumerate(prs.slides, 1):
            notes_text = ""
            if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
                notes_text = slide.notes_slide.notes_text_frame.text or ""
            result.append({"slide_index": idx, "notes": notes_text.strip()})
        return result

    @staticmethod
    @atomicMg.atomic(
        "PptTemplateExt",
        inputList=[
            atomicMg.param("file_path", types="Str"),
            atomicMg.param("slide_index", types="Int"),
            atomicMg.param("notes_text", types="Str"),
            atomicMg.param("output_path", types="Str", required=False, level=AtomicLevel.NORMAL),
        ],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def set_slide_notes(
        file_path: str,
        slide_index: int,
        notes_text: str,
        output_path: str = "",
    ) -> dict[str, Any]:
        """Set speaker notes on a 1-indexed slide and save to output_path (or in-place if omitted)."""
        from pptx import Presentation

        src = Path(file_path)
        if not src.is_file():
            raise FileNotFoundError(f"PPTX file not found: {file_path}")
        prs = Presentation(str(src))
        idx = int(slide_index)
        if idx < 1 or idx > len(prs.slides):
            raise IndexError(f"slide_index {idx} out of range (1..{len(prs.slides)})")
        slide = prs.slides[idx - 1]
        notes_slide = slide.notes_slide
        notes_slide.notes_text_frame.text = str(notes_text or "")

        dst = Path(output_path) if output_path else src
        dst.parent.mkdir(parents=True, exist_ok=True)
        prs.save(str(dst))
        return {"output_path": str(dst), "slide_index": idx, "notes_length": len(str(notes_text or ""))}

    @staticmethod
    @atomicMg.atomic(
        "PptTemplateExt",
        inputList=[atomicMg.param("file_path", types="Str")],
        outputList=[atomicMg.param("structure", types="Dict")],
    )
    def extract_pptx_structure(file_path: str) -> dict[str, Any]:
        """Extract all slides' titles, text blocks, tables, and speaker notes into structured JSON."""
        from pptx import Presentation

        p = Path(file_path)
        if not p.is_file():
            raise FileNotFoundError(f"PPTX file not found: {file_path}")
        prs = Presentation(str(p))
        slides_data: list[dict[str, Any]] = []

        for idx, slide in enumerate(prs.slides, 1):
            title = ""
            if slide.shapes.title is not None and slide.shapes.title.has_text_frame:
                title = slide.shapes.title.text_frame.text.strip()
            texts: list[str] = []
            tables: list[list[list[str]]] = []
            for shape in _walk_shapes(slide.shapes):
                if getattr(shape, "has_text_frame", False):
                    t = shape.text_frame.text.strip()
                    if t and t != title:
                        texts.append(t)
                if getattr(shape, "has_table", False):
                    tbl = [[c.text.strip() for c in r.cells] for r in shape.table.rows]
                    tables.append(tbl)
            notes = ""
            if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
                notes = (slide.notes_slide.notes_text_frame.text or "").strip()
            slides_data.append(
                {
                    "slide_index": idx,
                    "title": title,
                    "texts": texts,
                    "tables": tables,
                    "notes": notes,
                    "shape_count": len(slide.shapes),
                }
            )

        return {"file_path": str(p), "slide_count": len(slides_data), "slides": slides_data}
