"""Enterprise Email extension atomics (IMAP filtering, HTML+CID send, attachments, EML, Outlook COM)."""

from __future__ import annotations

import email
import email.header
import email.policy
import fnmatch
import imaplib
import mimetypes
import smtplib
import sys
import time
from email.message import EmailMessage
from email.utils import make_msgid
from pathlib import Path
from typing import Any

from astronverse.actionlib.atomic import atomicMg


def _decode_mime_header(raw: str | None) -> str:
    if not raw:
        return ""
    parts: list[str] = []
    for chunk, charset in email.header.decode_header(raw):
        if isinstance(chunk, bytes):
            parts.append(chunk.decode(charset or "utf-8", errors="replace"))
        else:
            parts.append(str(chunk))
    return "".join(parts).strip()


def _parse_email_message(msg: email.message.Message) -> dict[str, Any]:
    text_parts: list[str] = []
    html_parts: list[str] = []
    attachments: list[dict[str, Any]] = []

    if msg.is_multipart():
        for part in msg.walk():
            cdisp = str(part.get("Content-Disposition") or "")
            ctype = part.get_content_type()
            fname = _decode_mime_header(part.get_filename())
            if fname or "attachment" in cdisp.lower():
                payload = part.get_payload(decode=True) or b""
                attachments.append(
                    {
                        "filename": fname or "attachment.bin",
                        "content_type": ctype,
                        "size": len(payload),
                    }
                )
            elif ctype == "text/plain" and "attachment" not in cdisp.lower():
                payload = part.get_payload(decode=True)
                if payload is not None:
                    charset = part.get_content_charset() or "utf-8"
                    text_parts.append(payload.decode(charset, errors="replace"))
            elif ctype == "text/html" and "attachment" not in cdisp.lower():
                payload = part.get_payload(decode=True)
                if payload is not None:
                    charset = part.get_content_charset() or "utf-8"
                    html_parts.append(payload.decode(charset, errors="replace"))
    else:
        payload = msg.get_payload(decode=True)
        if payload is not None:
            charset = msg.get_content_charset() or "utf-8"
            decoded = payload.decode(charset, errors="replace")
            if msg.get_content_type() == "text/html":
                html_parts.append(decoded)
            else:
                text_parts.append(decoded)

    return {
        "subject": _decode_mime_header(msg.get("Subject")),
        "sender": _decode_mime_header(msg.get("From")),
        "to": _decode_mime_header(msg.get("To")),
        "cc": _decode_mime_header(msg.get("Cc")),
        "date": str(msg.get("Date") or ""),
        "message_id": str(msg.get("Message-ID") or ""),
        "text": "\n".join(text_parts).strip(),
        "html": "\n".join(html_parts).strip(),
        "attachments": attachments,
    }


def _open_imap(host: str, port: int, username: str, password: str, use_ssl: bool = True) -> imaplib.IMAP4:
    client = imaplib.IMAP4_SSL(host, int(port)) if use_ssl else imaplib.IMAP4(host, int(port))
    client.login(username, password)
    return client


def _safe_filename(name: str) -> str:
    cleaned = Path(name).name.replace("\x00", "").strip()
    return cleaned or "attachment.bin"


class EmailExt:
    """Enterprise Email atomics: HTML+CID send, IMAP filtering/management, EML parsing, Outlook COM."""

    @staticmethod
    @atomicMg.atomic(
        "EmailExt",
        inputList=[
            atomicMg.param("smtp_host", types="Str"),
            atomicMg.param("smtp_port", types="Int"),
            atomicMg.param("username", types="Str"),
            atomicMg.param("password", types="Str"),
            atomicMg.param("to_addrs", types="Any"),
            atomicMg.param("subject", types="Str"),
            atomicMg.param("html_body", types="Str"),
            atomicMg.param("cc_addrs", types="Any", required=False),
            atomicMg.param("bcc_addrs", types="Any", required=False),
            atomicMg.param("attachments", types="List", required=False),
            atomicMg.param("inline_images", types="Dict", required=False),
            atomicMg.param("use_ssl", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("send_result", types="Dict")],
    )
    def send_html_email(
        smtp_host: str,
        smtp_port: int,
        username: str,
        password: str,
        to_addrs: str | list[str],
        subject: str,
        html_body: str,
        cc_addrs: str | list[str] | None = None,
        bcc_addrs: str | list[str] | None = None,
        attachments: list[str] | None = None,
        inline_images: dict[str, str] | None = None,
        use_ssl: bool = True,
        _dry_run_eml_path: str = "",
    ) -> dict[str, Any]:
        """Send an HTML email supporting inline CID images, multiple attachments, and CC/BCC."""
        to_list = [x.strip() for x in (to_addrs.split(",") if isinstance(to_addrs, str) else to_addrs) if str(x).strip()]
        cc_list = [x.strip() for x in (cc_addrs.split(",") if isinstance(cc_addrs, str) else (cc_addrs or [])) if str(x).strip()]
        bcc_list = [x.strip() for x in (bcc_addrs.split(",") if isinstance(bcc_addrs, str) else (bcc_addrs or [])) if str(x).strip()]

        msg = EmailMessage()
        msg["From"] = username
        msg["To"] = ", ".join(to_list)
        if cc_list:
            msg["Cc"] = ", ".join(cc_list)
        msg["Subject"] = subject
        msg.set_content("请使用支持 HTML 的邮件客户端查看正文。")

        rendered_html = str(html_body)
        cid_map: dict[str, tuple[str, Path]] = {}
        for placeholder, img_path_str in (inline_images or {}).items():
            p = Path(img_path_str).expanduser().resolve()
            if not p.is_file():
                raise FileNotFoundError(f"Inline image not found: {p}")
            cid = make_msgid(domain="astron.local")
            rendered_html = rendered_html.replace(f"cid:{placeholder}", f"cid:{cid[1:-1]}")
            cid_map[placeholder] = (cid, p)

        msg.add_alternative(rendered_html, subtype="html")
        html_part = msg.get_payload()[-1]
        for _key, (cid, p) in cid_map.items():
            ctype, _ = mimetypes.guess_type(str(p))
            maintype, subtype = (ctype or "image/png").split("/", 1)
            html_part.add_related(p.read_bytes(), maintype=maintype, subtype=subtype, cid=cid)

        attached_names: list[str] = []
        for att in attachments or []:
            ap = Path(att).expanduser().resolve()
            if not ap.is_file():
                raise FileNotFoundError(f"Attachment not found: {ap}")
            ctype, _ = mimetypes.guess_type(str(ap))
            maintype, subtype = (ctype or "application/octet-stream").split("/", 1)
            msg.add_attachment(ap.read_bytes(), maintype=maintype, subtype=subtype, filename=ap.name)
            attached_names.append(ap.name)

        if _dry_run_eml_path:
            out_eml = Path(_dry_run_eml_path).expanduser().resolve()
            out_eml.parent.mkdir(parents=True, exist_ok=True)
            out_eml.write_bytes(msg.as_bytes())
            return {
                "ok": True,
                "dry_run": True,
                "eml_path": str(out_eml),
                "recipients": to_list + cc_list + bcc_list,
                "attachments": attached_names,
            }

        all_rcpts = to_list + cc_list + bcc_list
        if use_ssl:
            with smtplib.SMTP_SSL(smtp_host, int(smtp_port), timeout=30) as srv:
                srv.login(username, password)
                srv.send_message(msg, from_addr=username, to_addrs=all_rcpts)
        else:
            with smtplib.SMTP(smtp_host, int(smtp_port), timeout=30) as srv:
                srv.ehlo()
                try:
                    srv.starttls()
                except Exception:
                    pass
                srv.login(username, password)
                srv.send_message(msg, from_addr=username, to_addrs=all_rcpts)

        return {"ok": True, "recipients": all_rcpts, "attachments": attached_names, "subject": subject}

    @staticmethod
    @atomicMg.atomic(
        "EmailExt",
        inputList=[
            atomicMg.param("imap_host", types="Str"),
            atomicMg.param("imap_port", types="Int"),
            atomicMg.param("username", types="Str"),
            atomicMg.param("password", types="Str"),
            atomicMg.param("folder", types="Str", required=False),
            atomicMg.param("unread_only", types="Bool", required=False),
            atomicMg.param("sender_contains", types="Str", required=False),
            atomicMg.param("subject_contains", types="Str", required=False),
            atomicMg.param("since_date", types="Str", required=False),
            atomicMg.param("limit", types="Int", required=False),
            atomicMg.param("use_ssl", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("emails", types="List")],
    )
    def fetch_emails_filtered(
        imap_host: str,
        imap_port: int,
        username: str,
        password: str,
        folder: str = "INBOX",
        unread_only: bool = False,
        sender_contains: str = "",
        subject_contains: str = "",
        since_date: str = "",
        limit: int = 20,
        use_ssl: bool = True,
    ) -> list[dict[str, Any]]:
        """Fetch IMAP emails filtered by unread flag, sender, subject, and date."""
        criteria: list[str] = []
        if unread_only:
            criteria.append("UNSEEN")
        if since_date.strip():
            criteria.extend(["SINCE", since_date.strip()])
        search_expr = " ".join(criteria) if criteria else "ALL"

        imap = _open_imap(imap_host, imap_port, username, password, use_ssl=use_ssl)
        try:
            imap.select(folder, readonly=True)
            typ, data = imap.uid("search", None, search_expr)
            if typ != "OK" or not data or not data[0]:
                return []
            uids = data[0].split()[::-1]  # newest first
            results: list[dict[str, Any]] = []
            max_n = max(1, int(limit))
            for uid in uids:
                if len(results) >= max_n:
                    break
                ftyp, fdata = imap.uid("fetch", uid, "(RFC822)")
                if ftyp != "OK" or not fdata or not isinstance(fdata[0], tuple):
                    continue
                parsed = _parse_email_message(email.message_from_bytes(fdata[0][1]))
                if sender_contains and sender_contains.lower() not in parsed["sender"].lower():
                    continue
                if subject_contains and subject_contains.lower() not in parsed["subject"].lower():
                    continue
                parsed["uid"] = uid.decode("ascii", errors="ignore")
                results.append(parsed)
            return results
        finally:
            try:
                imap.logout()
            except Exception:
                pass

    @staticmethod
    @atomicMg.atomic(
        "EmailExt",
        inputList=[
            atomicMg.param("imap_host", types="Str"),
            atomicMg.param("imap_port", types="Int"),
            atomicMg.param("username", types="Str"),
            atomicMg.param("password", types="Str"),
            atomicMg.param("uid", types="Str"),
            atomicMg.param("output_dir", types="Str"),
            atomicMg.param("folder", types="Str", required=False),
            atomicMg.param("filename_pattern", types="Str", required=False),
            atomicMg.param("use_ssl", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("saved_files", types="List")],
    )
    def download_attachments(
        imap_host: str,
        imap_port: int,
        username: str,
        password: str,
        uid: str,
        output_dir: str,
        folder: str = "INBOX",
        filename_pattern: str = "*",
        use_ssl: bool = True,
    ) -> list[str]:
        """Download matching attachments from a specific IMAP email UID."""
        out_root = Path(output_dir).expanduser().resolve()
        out_root.mkdir(parents=True, exist_ok=True)
        imap = _open_imap(imap_host, imap_port, username, password, use_ssl=use_ssl)
        try:
            imap.select(folder, readonly=True)
            typ, fdata = imap.uid("fetch", str(uid).encode("ascii"), "(RFC822)")
            if typ != "OK" or not fdata or not isinstance(fdata[0], tuple):
                return []
            msg = email.message_from_bytes(fdata[0][1])
            saved: list[str] = []
            for part in msg.walk():
                fname = _decode_mime_header(part.get_filename())
                if not fname:
                    continue
                safe = _safe_filename(fname)
                if filename_pattern and not fnmatch.fnmatch(safe, filename_pattern):
                    continue
                payload = part.get_payload(decode=True) or b""
                dst = out_root / safe
                dst.write_bytes(payload)
                saved.append(str(dst))
            return saved
        finally:
            try:
                imap.logout()
            except Exception:
                pass

    @staticmethod
    @atomicMg.atomic(
        "EmailExt",
        inputList=[
            atomicMg.param("imap_host", types="Str"),
            atomicMg.param("imap_port", types="Int"),
            atomicMg.param("username", types="Str"),
            atomicMg.param("password", types="Str"),
            atomicMg.param("uids", types="List"),
            atomicMg.param("action", types="Str"),
            atomicMg.param("folder", types="Str", required=False),
            atomicMg.param("use_ssl", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("updated_count", types="Int")],
    )
    def mark_emails(
        imap_host: str,
        imap_port: int,
        username: str,
        password: str,
        uids: list[str],
        action: str = "seen",
        folder: str = "INBOX",
        use_ssl: bool = True,
    ) -> int:
        """Mark IMAP emails as ``seen``, ``unseen``, ``flagged``, or ``unflagged``."""
        act = action.strip().lower()
        flag_map = {
            "seen": ("+FLAGS", r"(\Seen)"),
            "unseen": ("-FLAGS", r"(\Seen)"),
            "flagged": ("+FLAGS", r"(\Flagged)"),
            "unflagged": ("-FLAGS", r"(\Flagged)"),
        }
        if act not in flag_map:
            raise ValueError(f"Unsupported action '{action}'; choose from {sorted(flag_map)}")
        op, flag = flag_map[act]
        imap = _open_imap(imap_host, imap_port, username, password, use_ssl=use_ssl)
        try:
            imap.select(folder)
            count = 0
            for uid in uids:
                typ, _ = imap.uid("store", str(uid).encode("ascii"), op, flag)
                if typ == "OK":
                    count += 1
            return count
        finally:
            try:
                imap.logout()
            except Exception:
                pass

    @staticmethod
    @atomicMg.atomic(
        "EmailExt",
        inputList=[
            atomicMg.param("imap_host", types="Str"),
            atomicMg.param("imap_port", types="Int"),
            atomicMg.param("username", types="Str"),
            atomicMg.param("password", types="Str"),
            atomicMg.param("uids", types="List"),
            atomicMg.param("mode", types="Str"),
            atomicMg.param("source_folder", types="Str", required=False),
            atomicMg.param("target_folder", types="Str", required=False),
            atomicMg.param("use_ssl", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("processed_count", types="Int")],
    )
    def move_or_delete_emails(
        imap_host: str,
        imap_port: int,
        username: str,
        password: str,
        uids: list[str],
        mode: str = "move",
        source_folder: str = "INBOX",
        target_folder: str = "Archive",
        use_ssl: bool = True,
    ) -> int:
        """Move IMAP emails to another folder or permanently delete them."""
        m = mode.strip().lower()
        if m not in {"move", "delete"}:
            raise ValueError("mode must be 'move' or 'delete'")
        imap = _open_imap(imap_host, imap_port, username, password, use_ssl=use_ssl)
        try:
            imap.select(source_folder)
            count = 0
            for uid in uids:
                uid_b = str(uid).encode("ascii")
                if m == "move":
                    typ, _ = imap.uid("copy", uid_b, target_folder)
                    if typ != "OK":
                        continue
                imap.uid("store", uid_b, "+FLAGS", r"(\Deleted)")
                count += 1
            imap.expunge()
            return count
        finally:
            try:
                imap.logout()
            except Exception:
                pass

    @staticmethod
    @atomicMg.atomic(
        "EmailExt",
        inputList=[
            atomicMg.param("imap_host", types="Str"),
            atomicMg.param("imap_port", types="Int"),
            atomicMg.param("username", types="Str"),
            atomicMg.param("password", types="Str"),
            atomicMg.param("use_ssl", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("mailboxes", types="List")],
    )
    def list_mailboxes(
        imap_host: str,
        imap_port: int,
        username: str,
        password: str,
        use_ssl: bool = True,
    ) -> list[str]:
        """List all mailbox folders on an IMAP server."""
        imap = _open_imap(imap_host, imap_port, username, password, use_ssl=use_ssl)
        try:
            typ, data = imap.list()
            if typ != "OK" or not data:
                return []
            return [line.decode("utf-8", errors="replace") if isinstance(line, bytes) else str(line) for line in data]
        finally:
            try:
                imap.logout()
            except Exception:
                pass

    @staticmethod
    @atomicMg.atomic(
        "EmailExt",
        inputList=[
            atomicMg.param("imap_host", types="Str"),
            atomicMg.param("imap_port", types="Int"),
            atomicMg.param("username", types="Str"),
            atomicMg.param("password", types="Str"),
            atomicMg.param("subject_contains", types="Str", required=False),
            atomicMg.param("sender_contains", types="Str", required=False),
            atomicMg.param("timeout_seconds", types="Int", required=False),
            atomicMg.param("poll_interval", types="Int", required=False),
            atomicMg.param("folder", types="Str", required=False),
        ],
        outputList=[atomicMg.param("matched_email", types="Dict")],
    )
    def watch_new_emails(
        imap_host: str,
        imap_port: int,
        username: str,
        password: str,
        subject_contains: str = "",
        sender_contains: str = "",
        timeout_seconds: int = 60,
        poll_interval: int = 5,
        folder: str = "INBOX",
    ) -> dict[str, Any]:
        """Wait until a new matching unread email arrives or timeout expires."""
        deadline = time.monotonic() + max(1, int(timeout_seconds))
        while time.monotonic() < deadline:
            hits = EmailExt.fetch_emails_filtered(
                imap_host=imap_host,
                imap_port=imap_port,
                username=username,
                password=password,
                folder=folder,
                unread_only=True,
                sender_contains=sender_contains,
                subject_contains=subject_contains,
                limit=5,
            )
            if hits:
                return {"found": True, "email": hits[0]}
            time.sleep(max(1, int(poll_interval)))
        return {"found": False, "email": None}

    @staticmethod
    @atomicMg.atomic(
        "EmailExt",
        inputList=[
            atomicMg.param("eml_path", types="Str"),
            atomicMg.param("extract_attachments_dir", types="Str", required=False),
        ],
        outputList=[atomicMg.param("parsed_email", types="Dict")],
    )
    def parse_eml_file(eml_path: str, extract_attachments_dir: str = "") -> dict[str, Any]:
        """Parse a local ``.eml`` file into structured headers, body, and optional extracted attachments."""
        src = Path(eml_path).expanduser().resolve()
        if not src.is_file():
            raise FileNotFoundError(f"EML file not found: {src}")
        msg = email.message_from_bytes(src.read_bytes())
        parsed = _parse_email_message(msg)
        extracted: list[str] = []
        if extract_attachments_dir.strip():
            out_dir = Path(extract_attachments_dir).expanduser().resolve()
            out_dir.mkdir(parents=True, exist_ok=True)
            for part in msg.walk():
                fname = _decode_mime_header(part.get_filename())
                if not fname:
                    continue
                dst = out_dir / _safe_filename(fname)
                dst.write_bytes(part.get_payload(decode=True) or b"")
                extracted.append(str(dst))
        parsed["extracted_files"] = extracted
        return parsed

    @staticmethod
    @atomicMg.atomic(
        "EmailExt",
        inputList=[
            atomicMg.param("to_addrs", types="Str"),
            atomicMg.param("subject", types="Str"),
            atomicMg.param("body", types="Str"),
            atomicMg.param("html", types="Bool", required=False),
            atomicMg.param("attachments", types="List", required=False),
            atomicMg.param("cc_addrs", types="Str", required=False),
        ],
        outputList=[atomicMg.param("sent", types="Bool")],
    )
    def outlook_send_mail(
        to_addrs: str,
        subject: str,
        body: str,
        html: bool = False,
        attachments: list[str] | None = None,
        cc_addrs: str = "",
    ) -> bool:
        """Send an email directly via Windows desktop Outlook COM automation."""
        if sys.platform != "win32":
            raise RuntimeError("Outlook 桌面直连仅支持 Windows 系统。")
        import win32com.client

        outlook = win32com.client.Dispatch("Outlook.Application")
        mail = outlook.CreateItem(0)
        mail.To = to_addrs
        if cc_addrs:
            mail.CC = cc_addrs
        mail.Subject = subject
        if html:
            mail.HTMLBody = body
        else:
            mail.Body = body
        for att in attachments or []:
            mail.Attachments.Add(str(Path(att).expanduser().resolve()))
        mail.Send()
        return True

    @staticmethod
    @atomicMg.atomic(
        "EmailExt",
        inputList=[
            atomicMg.param("limit", types="Int", required=False),
            atomicMg.param("unread_only", types="Bool", required=False),
            atomicMg.param("subject_contains", types="Str", required=False),
        ],
        outputList=[atomicMg.param("emails", types="List")],
    )
    def outlook_read_inbox(
        limit: int = 20,
        unread_only: bool = False,
        subject_contains: str = "",
    ) -> list[dict[str, Any]]:
        """Read inbox messages directly from Windows desktop Outlook via COM."""
        if sys.platform != "win32":
            raise RuntimeError("Outlook 桌面直连仅支持 Windows 系统。")
        import win32com.client

        outlook = win32com.client.Dispatch("Outlook.Application").GetNamespace("MAPI")
        inbox = outlook.GetDefaultFolder(6)  # olFolderInbox
        items = inbox.Items
        items.Sort("[ReceivedTime]", True)
        out: list[dict[str, Any]] = []
        for item in items:
            if len(out) >= max(1, int(limit)):
                break
            if unread_only and not bool(getattr(item, "UnRead", False)):
                continue
            subj = str(getattr(item, "Subject", "") or "")
            if subject_contains and subject_contains.lower() not in subj.lower():
                continue
            out.append(
                {
                    "subject": subj,
                    "sender": str(getattr(item, "SenderEmailAddress", "") or ""),
                    "received_time": str(getattr(item, "ReceivedTime", "") or ""),
                    "unread": bool(getattr(item, "UnRead", False)),
                    "body": str(getattr(item, "Body", "") or ""),
                    "attachment_count": int(getattr(getattr(item, "Attachments", None), "Count", 0)),
                }
            )
        return out
