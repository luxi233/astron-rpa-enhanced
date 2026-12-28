"""Cross-platform Office document (.docx/.xlsx/.pptx/.doc/.xls/.ppt) to PDF converter."""

from __future__ import annotations

import platform
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

from astronverse.actionlib.atomic import atomicMg

_SUPPORTED_OFFICE_EXTS = {".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".odt", ".ods", ".odp", ".rtf"}


def _find_soffice() -> str | None:
    for candidate in (
        "soffice",
        "libreoffice",
        "/Applications/LibreOffice.app/Contents/MacOS/soffice",
        r"C:\Program Files\LibreOffice\program\soffice.exe",
        r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
    ):
        found = shutil.which(candidate)
        if found:
            return found
        if Path(candidate).is_file():
            return candidate
    return None


class OfficeConvertExt:
    """Unified Office-to-PDF conversion routing across LibreOffice headless and Windows Office/WPS COM."""

    @staticmethod
    @atomicMg.atomic(
        "OfficeConvertExt",
        inputList=[
            atomicMg.param("input_path", types="Str"),
            atomicMg.param("output_dir", types="Str", required=False),
            atomicMg.param("backend", types="Str", required=False),
            atomicMg.param("dry_run", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("convert_result", types="Dict")],
    )
    def office_to_pdf(
        input_path: str,
        output_dir: str = "",
        backend: str = "auto",
        dry_run: bool = False,
        _run_cmd: Callable[[list[str]], tuple[int, str]] | None = None,
    ) -> dict[str, Any]:
        """Convert Word/Excel/PowerPoint files to PDF via LibreOffice headless (or Windows COM when requested)."""
        src = Path(input_path).expanduser().resolve()
        if not src.is_file():
            raise FileNotFoundError(f"Office document not found: {src}")
        ext = src.suffix.lower()
        if ext not in _SUPPORTED_OFFICE_EXTS:
            raise ValueError(f"Unsupported Office extension: {ext}")

        out_dir = Path(output_dir).expanduser().resolve() if str(output_dir or "").strip() else src.parent
        out_dir.mkdir(parents=True, exist_ok=True)
        expected_pdf = out_dir / f"{src.stem}.pdf"

        chosen = str(backend or "auto").strip().lower()
        soffice = _find_soffice()
        if chosen == "auto":
            chosen = "libreoffice" if soffice else ("win32_com" if platform.system() == "Windows" else "libreoffice")

        cmd = [soffice or "soffice", "--headless", "--convert-to", "pdf", "--outdir", str(out_dir), str(src)]
        if dry_run:
            return {
                "ok": True,
                "dry_run": True,
                "backend": chosen,
                "input_path": str(src),
                "output_pdf": str(expected_pdf),
                "command": cmd,
            }

        if chosen == "libreoffice":
            if _run_cmd is not None:
                rc, out = _run_cmd(cmd)
            else:
                if not soffice:
                    raise RuntimeError("LibreOffice (soffice) is not installed on this machine")
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
                rc, out = proc.returncode, (proc.stdout or proc.stderr or "").strip()
            return {
                "ok": rc == 0,
                "backend": "libreoffice",
                "returncode": rc,
                "output_pdf": str(expected_pdf),
                "message": out,
            }

        if chosen == "win32_com" and platform.system() == "Windows":
            import win32com.client  # type: ignore[import-not-found]

            if ext in {".doc", ".docx", ".rtf"}:
                app = win32com.client.Dispatch("Word.Application")
                doc = app.Documents.Open(str(src))
                doc.SaveAs(str(expected_pdf), FileFormat=17)
                doc.Close()
                app.Quit()
            elif ext in {".xls", ".xlsx"}:
                app = win32com.client.Dispatch("Excel.Application")
                wb = app.Workbooks.Open(str(src))
                wb.ExportAsFixedFormat(0, str(expected_pdf))
                wb.Close(False)
                app.Quit()
            else:
                app = win32com.client.Dispatch("PowerPoint.Application")
                pres = app.Presentations.Open(str(src), WithWindow=False)
                pres.SaveAs(str(expected_pdf), 32)
                pres.Close()
                app.Quit()
            return {"ok": expected_pdf.is_file(), "backend": "win32_com", "output_pdf": str(expected_pdf)}

        raise RuntimeError(f"Unsupported backend '{chosen}' on {platform.system()}")
