"""True physical PDF redaction & pre-flight sensitive-text auditor backed by PyMuPDF (fitz)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from astronverse.actionlib import AtomicLevel
from astronverse.actionlib.atomic import atomicMg

PRESET_REDACTION_PATTERNS: dict[str, re.Pattern[str]] = {
    "cn_id": re.compile(r"\b[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx]\b"),
    "cn_phone": re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"),
    "email": re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b"),
    "bank_card": re.compile(r"(?<!\d)\d{16,19}(?!\d)"),
}

FILL_COLORS: dict[str, tuple[float, float, float]] = {
    "black": (0.0, 0.0, 0.0),
    "white": (1.0, 1.0, 1.0),
    "gray": (0.35, 0.35, 0.35),
    "red": (0.75, 0.1, 0.1),
}


def _parse_str_list(val: Any) -> list[str]:
    if not val:
        return []
    if isinstance(val, str):
        return [s.strip() for s in re.split(r"[,;\n]+", val) if s.strip()]
    return [str(s).strip() for s in val if str(s).strip()]


def _mask_preview(s: str) -> str:
    if len(s) <= 4:
        return "*" * len(s)
    return f"{s[:2]}{'*' * max(2, len(s) - 4)}{s[-2:]}"


def _collect_page_matches(
    page_text: str,
    *,
    preset_rules: list[str],
    keywords: list[str],
    regex_patterns: list[str],
) -> list[tuple[str, str]]:
    """Return deduplicated list of (rule_name, matched_literal) found on a page."""
    found: list[tuple[str, str]] = []
    seen: set[str] = set()
    for rname in preset_rules:
        pat = PRESET_REDACTION_PATTERNS.get(rname)
        if not pat:
            continue
        for m in pat.finditer(page_text):
            lit = m.group(0)
            if lit and lit not in seen:
                seen.add(lit)
                found.append((rname, lit))
    for idx, rx in enumerate(regex_patterns):
        compiled = re.compile(rx)
        for m in compiled.finditer(page_text):
            lit = m.group(0)
            if lit and lit not in seen:
                seen.add(lit)
                found.append((f"regex_{idx}", lit))
    for kw in keywords:
        if kw and kw in page_text and kw not in seen:
            seen.add(kw)
            found.append(("keyword", kw))
    return found


class PdfRedactionExt:
    """Physically scrub sensitive PII/keywords from PDF text layers using PyMuPDF redaction annotations."""

    @staticmethod
    @atomicMg.atomic(
        "PdfRedactionExt",
        inputList=[
            atomicMg.param("pdf_path", types="Str"),
            atomicMg.param("output_path", types="Str"),
            atomicMg.param("keywords", types="Any", required=False),
            atomicMg.param("preset_rules", types="Any", required=False, level=AtomicLevel.NORMAL),
            atomicMg.param("regex_patterns", types="Any", required=False, level=AtomicLevel.ADVANCED),
            atomicMg.param("fill_color", types="Str", required=False, level=AtomicLevel.ADVANCED),
        ],
        outputList=[atomicMg.param("redaction_report", types="Dict")],
    )
    def redact_pdf_patterns(
        pdf_path: str,
        output_path: str,
        keywords: list[str] | str = "",
        preset_rules: list[str] | str = "cn_id,cn_phone,email,bank_card",
        regex_patterns: list[str] | str = "",
        fill_color: str = "black",
    ) -> dict[str, Any]:
        """Permanently remove matched sensitive strings from the PDF content stream and paint redaction boxes."""
        import fitz

        src = Path(pdf_path).expanduser().resolve()
        if not src.is_file():
            raise FileNotFoundError(f"PDF not found: {pdf_path}")

        presets = _parse_str_list(preset_rules)
        kws = _parse_str_list(keywords)
        rxs = _parse_str_list(regex_patterns)
        rgb = FILL_COLORS.get(str(fill_color or "black").strip().lower(), (0.0, 0.0, 0.0))

        doc = fitz.open(str(src))
        total_boxes = 0
        pages_redacted = 0
        rule_counts: dict[str, int] = {}

        try:
            for page in doc:
                text = page.get_text("text") or ""
                matches = _collect_page_matches(text, preset_rules=presets, keywords=kws, regex_patterns=rxs)
                page_boxes = 0
                for rule_name, literal in matches:
                    rects = page.search_for(literal)
                    for rect in rects:
                        page.add_redact_annot(rect, fill=rgb)
                        page_boxes += 1
                        rule_counts[rule_name] = rule_counts.get(rule_name, 0) + 1
                if page_boxes > 0:
                    page.apply_redactions()
                    pages_redacted += 1
                    total_boxes += page_boxes

            dst = Path(output_path).expanduser().resolve()
            dst.parent.mkdir(parents=True, exist_ok=True)
            doc.save(str(dst), garbage=4, deflate=True)
            page_count = len(doc)
        finally:
            doc.close()

        return {
            "output_path": str(dst),
            "page_count": page_count,
            "pages_redacted": pages_redacted,
            "total_redactions": total_boxes,
            "rule_counts": rule_counts,
        }

    @staticmethod
    @atomicMg.atomic(
        "PdfRedactionExt",
        inputList=[
            atomicMg.param("pdf_path", types="Str"),
            atomicMg.param("preset_rules", types="Any", required=False),
            atomicMg.param("keywords", types="Any", required=False),
        ],
        outputList=[atomicMg.param("audit_report", types="Dict")],
    )
    def audit_pdf_sensitive_text(
        pdf_path: str,
        preset_rules: list[str] | str = "cn_id,cn_phone,email,bank_card",
        keywords: list[str] | str = "",
    ) -> dict[str, Any]:
        """Read-only scan of a PDF reporting masked previews and locations of sensitive text hits."""
        import fitz

        src = Path(pdf_path).expanduser().resolve()
        if not src.is_file():
            raise FileNotFoundError(f"PDF not found: {pdf_path}")

        presets = _parse_str_list(preset_rules)
        kws = _parse_str_list(keywords)
        findings: list[dict[str, Any]] = []

        doc = fitz.open(str(src))
        try:
            page_count = len(doc)
            for p_idx, page in enumerate(doc, 1):
                text = page.get_text("text") or ""
                for rule_name, literal in _collect_page_matches(text, preset_rules=presets, keywords=kws, regex_patterns=[]):
                    findings.append({"page": p_idx, "rule": rule_name, "masked_preview": _mask_preview(literal)})
        finally:
            doc.close()

        return {
            "pdf_path": str(src),
            "page_count": page_count,
            "total_findings": len(findings),
            "clean": len(findings) == 0,
            "findings": findings[:200],
        }
