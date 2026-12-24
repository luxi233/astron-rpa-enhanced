"""Cross-platform Office/WPS template rendering and COM ProgID auto-detection."""

from __future__ import annotations

import zipfile
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from astronverse.actionlib.atomic import atomicMg

WORD_PROGIDS = ("Word.Application", "KWPS.Application", "WPS.Application")
EXCEL_PROGIDS = ("Excel.Application", "KET.Application", "ET.Application")


def detect_office_progid(kind: str = "word", prefer_wps: bool = False) -> str | None:
    """Detect the first registered Windows COM ProgID for Word/Excel or WPS."""
    candidates = WORD_PROGIDS if kind.lower() == "word" else EXCEL_PROGIDS
    if prefer_wps:
        candidates = tuple(reversed(candidates))
    try:
        import winreg
    except ImportError:
        return None
    for progid in candidates:
        try:
            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, progid):
                return progid
        except OSError:
            continue
    return None


class WordTemplate:
    """Cross-platform DOCX template rendering without requiring Microsoft Word or WPS COM."""

    @staticmethod
    @atomicMg.atomic(
        "WordTemplate",
        inputList=[
            atomicMg.param("template_path", types="Str"),
            atomicMg.param("output_path", types="Str"),
            atomicMg.param("replacements", types="Dict"),
        ],
        outputList=[atomicMg.param("rendered_path", types="Str")],
    )
    def render_docx_template(
        template_path: str,
        output_path: str,
        replacements: dict[str, Any],
    ) -> str:
        """Replace ``{{key}}`` placeholders across DOCX document/header/footer XML parts."""
        src = Path(template_path)
        dst = Path(output_path)
        if not src.is_file():
            raise FileNotFoundError(f"DOCX template not found: {template_path}")
        dst.parent.mkdir(parents=True, exist_ok=True)

        with zipfile.ZipFile(src, "r") as zin, zipfile.ZipFile(dst, "w", compression=zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                raw = zin.read(item.filename)
                if item.filename.startswith("word/") and item.filename.endswith(".xml"):
                    text = raw.decode("utf-8", errors="ignore")
                    for key, val in replacements.items():
                        placeholder = "{{" + str(key) + "}}"
                        text = text.replace(placeholder, escape(str(val)))
                    raw = text.encode("utf-8")
                zout.writestr(item, raw)
        return str(dst)
