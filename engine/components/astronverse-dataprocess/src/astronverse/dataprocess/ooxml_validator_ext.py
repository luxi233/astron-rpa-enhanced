"""Zero-dependency OOXML (.docx / .pptx / .xlsx) structural validator & archive repairer."""

from __future__ import annotations

import posixpath
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

from astronverse.actionlib.atomic import atomicMg

REQUIRED_MAIN_PARTS = {
    ".docx": "word/document.xml",
    ".xlsx": "xl/workbook.xml",
    ".pptx": "ppt/presentation.xml",
}


def _resolve_rel_target(rels_member: str, target: str) -> str:
    if target.startswith("/"):
        return target.lstrip("/")
    rels_dir = posixpath.dirname(rels_member)
    base_dir = posixpath.dirname(rels_dir) if posixpath.basename(rels_dir) == "_rels" else rels_dir
    return posixpath.normpath(posixpath.join(base_dir, target))


class OoxmlValidatorExt:
    """Validate and repair Office Open XML (.docx/.xlsx/.pptx) archives using Python stdlib."""

    @staticmethod
    @atomicMg.atomic(
        "OoxmlValidatorExt",
        inputList=[atomicMg.param("file_path", types="Str")],
        outputList=[atomicMg.param("report", types="Dict")],
    )
    def validate_ooxml_file(file_path: str) -> dict[str, Any]:
        """Validate ZIP integrity, required OOXML parts, XML well-formedness, and internal relationships."""
        p = Path(file_path)
        if not p.is_file():
            raise FileNotFoundError(f"OOXML file not found: {file_path}")

        ext = p.suffix.lower()
        errors: list[dict[str, Any]] = []
        warnings: list[str] = []
        xml_count = 0
        rel_count = 0

        if not zipfile.is_zipfile(p):
            return {
                "valid": False,
                "file_path": str(p),
                "format": ext,
                "xml_count": 0,
                "rel_count": 0,
                "errors": [{"code": "invalid_zip", "message": "File is not a valid ZIP/OOXML container"}],
                "warnings": [],
            }

        with zipfile.ZipFile(p, "r") as zf:
            corrupt = zf.testzip()
            if corrupt is not None:
                errors.append({"code": "corrupt_zip_member", "member": corrupt, "message": f"CRC failure on {corrupt}"})

            names = set(zf.namelist())
            for req in ("[Content_Types].xml", "_rels/.rels"):
                if req not in names:
                    errors.append({"code": "missing_required_part", "member": req, "message": f"Missing required OOXML part: {req}"})

            expected_main = REQUIRED_MAIN_PARTS.get(ext)
            if expected_main and expected_main not in names:
                errors.append(
                    {
                        "code": "missing_main_part",
                        "member": expected_main,
                        "message": f"Missing expected {ext} main part: {expected_main}",
                    }
                )

            for member in sorted(names):
                lower = member.lower()
                if not (lower.endswith(".xml") or lower.endswith(".rels")):
                    continue
                xml_count += 1
                try:
                    raw = zf.read(member)
                    root = ET.fromstring(raw)
                except Exception as exc:
                    errors.append({"code": "malformed_xml", "member": member, "message": str(exc)})
                    continue

                if lower.endswith(".rels"):
                    for child in root:
                        if child.tag.endswith("Relationship"):
                            rel_count += 1
                            target_mode = (child.attrib.get("TargetMode") or "").strip().lower()
                            target = (child.attrib.get("Target") or "").strip()
                            if target_mode == "external" or not target or target.startswith(("http://", "https://", "mailto:", "#")):
                                continue
                            resolved = _resolve_rel_target(member, target)
                            if resolved not in names:
                                errors.append(
                                    {
                                        "code": "dangling_relationship",
                                        "member": member,
                                        "target": resolved,
                                        "rel_id": child.attrib.get("Id", ""),
                                        "message": f"Relationship {child.attrib.get('Id', '')} points to missing part '{resolved}'",
                                    }
                                )

        return {
            "valid": len(errors) == 0,
            "file_path": str(p),
            "format": ext,
            "xml_count": xml_count,
            "rel_count": rel_count,
            "errors": errors,
            "warnings": warnings,
        }

    @staticmethod
    @atomicMg.atomic(
        "OoxmlValidatorExt",
        inputList=[
            atomicMg.param("input_path", types="Str"),
            atomicMg.param("output_path", types="Str"),
        ],
        outputList=[atomicMg.param("repair_report", types="Dict")],
    )
    def repair_ooxml_archive(input_path: str, output_path: str) -> dict[str, Any]:
        """Strip dangling internal relationship entries and repack a clean OOXML archive."""
        src = Path(input_path)
        dst = Path(output_path)
        if not src.is_file() or not zipfile.is_zipfile(src):
            raise ValueError(f"Input is not a readable ZIP/OOXML file: {input_path}")

        dst.parent.mkdir(parents=True, exist_ok=True)
        removed_rels = 0

        with zipfile.ZipFile(src, "r") as zin:
            names = set(zin.namelist())
            with zipfile.ZipFile(dst, "w", compression=zipfile.ZIP_DEFLATED) as zout:
                for info in zin.infolist():
                    data = zin.read(info.filename)
                    if info.filename.lower().endswith(".rels"):
                        try:
                            root = ET.fromstring(data)
                            keep_children = []
                            for child in list(root):
                                if child.tag.endswith("Relationship"):
                                    target_mode = (child.attrib.get("TargetMode") or "").strip().lower()
                                    target = (child.attrib.get("Target") or "").strip()
                                    if target_mode != "external" and target and not target.startswith(("http://", "https://", "mailto:", "#")):
                                        resolved = _resolve_rel_target(info.filename, target)
                                        if resolved not in names:
                                            root.remove(child)
                                            removed_rels += 1
                                            continue
                                keep_children.append(child)
                            data = ET.tostring(root, encoding="utf-8", xml_declaration=True)
                        except Exception:
                            pass
                    zout.writestr(info, data)

        post = OoxmlValidatorExt.validate_ooxml_file(file_path=str(dst))
        return {
            "output_path": str(dst),
            "removed_dangling_rels": removed_rels,
            "post_valid": post["valid"],
            "remaining_errors": post["errors"],
        }
