"""Email safety gate (draft pre-flight risk scan + confirmation token) and local .eml archive search."""

from __future__ import annotations

import email
import hashlib
import json
import re
from email.header import decode_header
from pathlib import Path
from typing import Any

from astronverse.actionlib import AtomicLevel
from astronverse.actionlib.atomic import atomicMg

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
SECRET_LEAK_RE = re.compile(
    r"(Bearer\s+[A-Za-z0-9._\-]{8,}|\b(?:sk|ghp|xoxb)-[A-Za-z0-9_\-]{12,}\b|(?:password|passwd|secret)\s*[:=]\s*\S{4,})",
    re.IGNORECASE,
)
ATTACHMENT_MENTION_RE = re.compile(r"(附件|见附|附带|attached|attachment|enclosed)", re.IGNORECASE)


def _split_addrs(raw: str | list[str]) -> list[str]:
    if isinstance(raw, list):
        items = [str(x).strip() for x in raw]
    else:
        items = [x.strip() for x in re.split(r"[,;\n]+", str(raw or ""))]
    return [x for x in items if x]


def _decode_mime_header(val: str | None) -> str:
    if not val:
        return ""
    parts = decode_header(val)
    out: list[str] = []
    for chunk, enc in parts:
        if isinstance(chunk, bytes):
            out.append(chunk.decode(enc or "utf-8", errors="replace"))
        else:
            out.append(str(chunk))
    return "".join(out)


def _compute_draft_token(draft_core: dict[str, Any]) -> str:
    canonical = json.dumps(draft_core, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return "eml_confirm_" + hashlib.sha256(canonical).hexdigest()[:24]


class EmailSafetyExt:
    """Pre-send email risk analysis, HITL confirmation tokens, and local .eml search/archival."""

    @staticmethod
    @atomicMg.atomic(
        "EmailSafetyExt",
        inputList=[
            atomicMg.param("to_list", types="Any"),
            atomicMg.param("subject", types="Str"),
            atomicMg.param("body", types="Str"),
            atomicMg.param("internal_domains", types="Str", required=False),
            atomicMg.param("cc_list", types="Any", required=False),
            atomicMg.param("attachment_paths", types="Any", required=False),
            atomicMg.param("max_attachment_mb", types="Float", required=False, level=AtomicLevel.ADVANCED),
        ],
        outputList=[atomicMg.param("draft_report", types="Dict")],
    )
    def prepare_safe_email_draft(
        to_list: str | list[str],
        subject: str,
        body: str,
        internal_domains: str = "",
        cc_list: str | list[str] = "",
        attachment_paths: str | list[str] = "",
        max_attachment_mb: float = 25.0,
    ) -> dict[str, Any]:
        """Pre-flight check an email draft for external recipients, leaked secrets, and missing attachments."""
        tos = _split_addrs(to_list)
        ccs = _split_addrs(cc_list)
        atts = _split_addrs(attachment_paths)
        allowed_internal = {d.strip().lower().lstrip("@") for d in _split_addrs(internal_domains)}

        warnings: list[dict[str, Any]] = []
        blocking_errors: list[dict[str, Any]] = []

        if not tos:
            blocking_errors.append({"code": "missing_recipients", "message": "At least one recipient in to_list is required"})

        external_recipients: list[str] = []
        for addr in tos + ccs:
            if not EMAIL_RE.match(addr):
                blocking_errors.append({"code": "invalid_email", "recipient": addr, "message": f"Invalid email syntax: {addr}"})
                continue
            domain = addr.rsplit("@", 1)[-1].lower()
            if allowed_internal and domain not in allowed_internal:
                external_recipients.append(addr)

        if external_recipients:
            warnings.append(
                {
                    "code": "external_recipients",
                    "recipients": external_recipients,
                    "message": f"Draft sends to {len(external_recipients)} external recipient(s)",
                }
            )

        if SECRET_LEAK_RE.search(f"{subject}\n{body}"):
            warnings.append(
                {
                    "code": "potential_secret_in_body",
                    "message": "Subject or body appears to contain a token, API key, or plaintext password",
                }
            )

        total_att_bytes = 0
        for ap in atts:
            p = Path(ap)
            if not p.is_file():
                blocking_errors.append({"code": "missing_attachment_file", "path": ap, "message": f"Attachment not found: {ap}"})
            else:
                total_att_bytes += p.stat().st_size

        max_bytes = int(max(1.0, float(max_attachment_mb)) * 1024 * 1024)
        if total_att_bytes > max_bytes:
            blocking_errors.append(
                {
                    "code": "attachment_too_large",
                    "bytes": total_att_bytes,
                    "limit_bytes": max_bytes,
                    "message": f"Total attachment size {total_att_bytes / 1024 / 1024:.2f} MB exceeds {max_attachment_mb} MB",
                }
            )

        if not atts and ATTACHMENT_MENTION_RE.search(f"{subject}\n{body}"):
            warnings.append(
                {
                    "code": "forgotten_attachment",
                    "message": "Email mentions an attachment, but no attachment files are attached",
                }
            )

        draft_core = {
            "to": tos,
            "cc": ccs,
            "subject": subject,
            "body_sha256": hashlib.sha256((body or "").encode("utf-8")).hexdigest(),
            "attachments": sorted(atts),
        }
        confirm_token = _compute_draft_token(draft_core)

        return {
            "ready_for_confirmation": len(blocking_errors) == 0,
            "requires_human_confirmation": True,
            "risk_level": "high" if (blocking_errors or any(w["code"] == "potential_secret_in_body" for w in warnings)) else ("medium" if warnings else "low"),
            "confirm_token": confirm_token,
            "draft_core": draft_core,
            "external_recipients": external_recipients,
            "attachment_total_bytes": total_att_bytes,
            "blocking_errors": blocking_errors,
            "warnings": warnings,
        }

    @staticmethod
    @atomicMg.atomic(
        "EmailSafetyExt",
        inputList=[
            atomicMg.param("draft_core", types="Dict"),
            atomicMg.param("confirm_token", types="Str"),
        ],
        outputList=[atomicMg.param("verified", types="Bool")],
    )
    def verify_email_send_token(draft_core: dict[str, Any], confirm_token: str) -> bool:
        """Verify that an explicit HITL confirm_token matches the exact unmodified email draft."""
        if not isinstance(draft_core, dict) or not confirm_token:
            return False
        expected = _compute_draft_token(draft_core)
        return expected == str(confirm_token).strip()

    @staticmethod
    @atomicMg.atomic(
        "EmailSafetyExt",
        inputList=[
            atomicMg.param("folder_path", types="Str"),
            atomicMg.param("query", types="Str", required=False),
            atomicMg.param("sender", types="Str", required=False),
            atomicMg.param("extract_attachments_dir", types="Str", required=False, level=AtomicLevel.ADVANCED),
        ],
        outputList=[atomicMg.param("search_result", types="Dict")],
    )
    def search_local_eml_archive(
        folder_path: str,
        query: str = "",
        sender: str = "",
        extract_attachments_dir: str = "",
    ) -> dict[str, Any]:
        """Search local .eml files recursively by keyword/sender and optionally extract attachments."""
        root = Path(folder_path)
        if not root.is_dir():
            raise FileNotFoundError(f"Email archive directory not found: {folder_path}")

        q = (query or "").strip().lower()
        snd = (sender or "").strip().lower()
        out_dir = Path(extract_attachments_dir) if extract_attachments_dir else None
        if out_dir:
            out_dir.mkdir(parents=True, exist_ok=True)

        matches: list[dict[str, Any]] = []
        extracted_files: list[str] = []

        for eml_path in sorted(root.rglob("*.eml")):
            msg = email.message_from_bytes(eml_path.read_bytes())
            subj = _decode_mime_header(msg.get("Subject"))
            frm = _decode_mime_header(msg.get("From"))
            date_val = str(msg.get("Date") or "")

            body_chunks: list[str] = []
            att_names: list[str] = []
            for part in msg.walk():
                disp = str(part.get_content_disposition() or "").lower()
                fname = _decode_mime_header(part.get_filename()) if part.get_filename() else ""
                if disp == "attachment" or fname:
                    safe_name = Path(fname or "attachment.bin").name
                    att_names.append(safe_name)
                    if out_dir:
                        payload = part.get_payload(decode=True) or b""
                        dest = out_dir / safe_name
                        dest.write_bytes(payload)
                        extracted_files.append(str(dest))
                elif part.get_content_type() == "text/plain":
                    payload = part.get_payload(decode=True)
                    if payload:
                        body_chunks.append(payload.decode(part.get_content_charset() or "utf-8", errors="replace"))

            full_body = "\n".join(body_chunks)
            if snd and snd not in frm.lower():
                continue
            if q and q not in f"{subj}\n{full_body}".lower():
                continue

            matches.append(
                {
                    "file": str(eml_path),
                    "subject": subj,
                    "from": frm,
                    "date": date_val,
                    "snippet": full_body.strip()[:240],
                    "attachments": att_names,
                }
            )

        return {
            "total_matches": len(matches),
            "matches": matches,
            "extracted_attachments": extracted_files,
        }
