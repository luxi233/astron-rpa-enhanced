"""Multi-source local event triggers (file/directory watch + email arrival rules) for AstronRPA."""

from __future__ import annotations

import email
import email.header
import fnmatch
import imaplib
import pathlib
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any


@dataclass
class FileWatchTrigger:
    trigger_id: str
    flow_id: str
    name: str
    watch_dir: str
    pattern: str = "*"
    events: list[str] = field(default_factory=lambda: ["created", "modified"])
    snapshot: dict[str, tuple[int, int]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "trigger_id": self.trigger_id,
            "type": "file_watch",
            "flow_id": self.flow_id,
            "name": self.name,
            "watch_dir": self.watch_dir,
            "pattern": self.pattern,
            "events": list(self.events),
            "tracked_files": len(self.snapshot),
        }


@dataclass
class EmailArrivalTrigger:
    trigger_id: str
    flow_id: str
    name: str
    sender_contains: str = ""
    subject_contains: str = ""
    require_attachment: bool = False
    imap_host: str = ""
    imap_port: int = 993
    username: str = ""
    password: str = ""
    folder: str = "INBOX"
    use_ssl: bool = True
    seen_uids: set[str] = field(default_factory=set)

    def to_dict(self) -> dict[str, Any]:
        return {
            "trigger_id": self.trigger_id,
            "type": "email_arrival",
            "flow_id": self.flow_id,
            "name": self.name,
            "sender_contains": self.sender_contains,
            "subject_contains": self.subject_contains,
            "require_attachment": self.require_attachment,
            "imap_configured": bool(self.imap_host and self.username),
            "imap_host": self.imap_host,
            "folder": self.folder,
            "seen_count": len(self.seen_uids),
        }


def _scan_dir_snapshot(watch_dir: pathlib.Path, pattern: str) -> dict[str, tuple[int, int]]:
    snap: dict[str, tuple[int, int]] = {}
    if not watch_dir.exists():
        return snap
    for p in sorted(watch_dir.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(watch_dir).as_posix()
        if fnmatch.fnmatch(rel, pattern) or fnmatch.fnmatch(p.name, pattern):
            st = p.stat()
            snap[rel] = (st.st_size, st.st_mtime_ns)
    return snap


class EventTriggerManager:
    """Manage local file-watch and email-arrival triggers and dispatch matching events."""

    def __init__(self, dispatch_fn: Callable[[str, dict[str, Any], str], Any] | None = None) -> None:
        self._file_triggers: dict[str, FileWatchTrigger] = {}
        self._email_triggers: dict[str, EmailArrivalTrigger] = {}
        self._dispatch_fn = dispatch_fn

    def create_file_trigger(
        self,
        flow_id: str,
        name: str,
        watch_dir: str,
        pattern: str = "*",
        events: list[str] | None = None,
    ) -> dict[str, Any]:
        tid = f"ft_{uuid.uuid4().hex[:10]}"
        resolved = pathlib.Path(watch_dir).expanduser().resolve()
        initial = _scan_dir_snapshot(resolved, pattern)
        trig = FileWatchTrigger(
            trigger_id=tid,
            flow_id=flow_id,
            name=name,
            watch_dir=str(resolved),
            pattern=pattern,
            events=list(events or ["created", "modified"]),
            snapshot=initial,
        )
        self._file_triggers[tid] = trig
        return trig.to_dict()

    def poll_file_triggers(self, trigger_id: str | None = None) -> list[dict[str, Any]]:
        targets = (
            [self._file_triggers[trigger_id]]
            if trigger_id and trigger_id in self._file_triggers
            else list(self._file_triggers.values())
        )
        fired: list[dict[str, Any]] = []
        for trig in targets:
            watch_path = pathlib.Path(trig.watch_dir)
            current = _scan_dir_snapshot(watch_path, trig.pattern)
            prev = trig.snapshot

            changes: list[dict[str, Any]] = []
            for rel, meta in current.items():
                if rel not in prev and "created" in trig.events:
                    changes.append({"event": "created", "file": str(watch_path / rel), "rel_path": rel})
                elif rel in prev and prev[rel] != meta and "modified" in trig.events:
                    changes.append({"event": "modified", "file": str(watch_path / rel), "rel_path": rel})
            for rel in prev:
                if rel not in current and "deleted" in trig.events:
                    changes.append({"event": "deleted", "file": str(watch_path / rel), "rel_path": rel})

            trig.snapshot = current
            for ch in changes:
                payload = {"trigger_id": trig.trigger_id, "trigger_name": trig.name, **ch}
                dispatch_res = None
                if self._dispatch_fn is not None:
                    dispatch_res = self._dispatch_fn(trig.flow_id, payload, "file_watch")
                fired.append(
                    {"trigger_id": trig.trigger_id, "flow_id": trig.flow_id, "event": ch, "result": dispatch_res}
                )
        return fired

    def create_email_trigger(
        self,
        flow_id: str,
        name: str,
        sender_contains: str = "",
        subject_contains: str = "",
        require_attachment: bool = False,
        imap_host: str = "",
        imap_port: int = 993,
        username: str = "",
        password: str = "",
        folder: str = "INBOX",
        use_ssl: bool = True,
    ) -> dict[str, Any]:
        tid = f"et_{uuid.uuid4().hex[:10]}"
        trig = EmailArrivalTrigger(
            trigger_id=tid,
            flow_id=flow_id,
            name=name,
            sender_contains=sender_contains,
            subject_contains=subject_contains,
            require_attachment=require_attachment,
            imap_host=str(imap_host or "").strip(),
            imap_port=int(imap_port or 993),
            username=str(username or "").strip(),
            password=str(password or ""),
            folder=str(folder or "INBOX").strip() or "INBOX",
            use_ssl=bool(use_ssl),
        )
        self._email_triggers[tid] = trig
        return trig.to_dict()

    @staticmethod
    def _decode_mime(raw: str) -> str:
        parts = email.header.decode_header(raw or "")
        out: list[str] = []
        for chunk, enc in parts:
            if isinstance(chunk, bytes):
                out.append(chunk.decode(enc or "utf-8", errors="replace"))
            else:
                out.append(str(chunk))
        return "".join(out)

    @classmethod
    def _fetch_unseen_imap_messages(cls, trig: EmailArrivalTrigger) -> list[dict[str, Any]]:
        conn: imaplib.IMAP4 | None = None
        try:
            conn = (
                imaplib.IMAP4_SSL(trig.imap_host, trig.imap_port, timeout=10)
                if trig.use_ssl
                else imaplib.IMAP4(trig.imap_host, trig.imap_port, timeout=10)
            )
            conn.login(trig.username, trig.password)
            conn.select(trig.folder, readonly=True)
            typ, data = conn.uid("search", None, "UNSEEN")
            if typ != "OK" or not data or not data[0]:
                return []
            uids = [u.decode("ascii", errors="ignore") for u in data[0].split() if u]
            messages: list[dict[str, Any]] = []
            for uid in uids[-20:]:
                if uid in trig.seen_uids:
                    continue
                ftyp, fdata = conn.uid("fetch", uid, "(RFC822)")
                if ftyp != "OK" or not fdata or not isinstance(fdata[0], tuple):
                    continue
                msg = email.message_from_bytes(fdata[0][1])
                has_att = any(
                    part.get_content_disposition() == "attachment"
                    for part in msg.walk()
                    if not part.is_multipart()
                )
                messages.append(
                    {
                        "uid": uid,
                        "sender": cls._decode_mime(msg.get("From", "")),
                        "subject": cls._decode_mime(msg.get("Subject", "")),
                        "has_attachment": has_att,
                    }
                )
            return messages
        except Exception:
            return []
        finally:
            if conn is not None:
                try:
                    conn.logout()
                except Exception:
                    pass

    def poll_email_triggers(
        self,
        trigger_id: str | None = None,
        _imap_fetcher: Callable[[EmailArrivalTrigger], list[dict[str, Any]]] | None = None,
    ) -> list[dict[str, Any]]:
        """Poll all IMAP-configured email triggers for unseen messages and dispatch matching flows."""
        targets = (
            [self._email_triggers[trigger_id]]
            if trigger_id and trigger_id in self._email_triggers
            else list(self._email_triggers.values())
        )
        fetcher = _imap_fetcher if _imap_fetcher is not None else self._fetch_unseen_imap_messages
        fired: list[dict[str, Any]] = []
        for trig in targets:
            if not trig.imap_host or not trig.username:
                continue
            for msg in fetcher(trig):
                uid = str(msg.get("uid") or "")
                if uid and uid in trig.seen_uids:
                    continue
                if uid:
                    trig.seen_uids.add(uid)
                sender = str(msg.get("sender", "")).lower()
                subject = str(msg.get("subject", "")).lower()
                has_att = bool(msg.get("has_attachment", False))
                if trig.sender_contains and trig.sender_contains.lower() not in sender:
                    continue
                if trig.subject_contains and trig.subject_contains.lower() not in subject:
                    continue
                if trig.require_attachment and not has_att:
                    continue
                payload = {"trigger_id": trig.trigger_id, "trigger_name": trig.name, "email": dict(msg)}
                dispatch_res = None
                if self._dispatch_fn is not None:
                    dispatch_res = self._dispatch_fn(trig.flow_id, payload, "email_arrival")
                fired.append({"trigger_id": trig.trigger_id, "flow_id": trig.flow_id, "email": msg, "result": dispatch_res})
        return fired

    def evaluate_email_message(self, message: dict[str, Any]) -> list[dict[str, Any]]:
        sender = str(message.get("sender", "")).lower()
        subject = str(message.get("subject", "")).lower()
        has_att = bool(message.get("has_attachment", False))

        matched: list[dict[str, Any]] = []
        for trig in self._email_triggers.values():
            if trig.sender_contains and trig.sender_contains.lower() not in sender:
                continue
            if trig.subject_contains and trig.subject_contains.lower() not in subject:
                continue
            if trig.require_attachment and not has_att:
                continue
            payload = {"trigger_id": trig.trigger_id, "trigger_name": trig.name, "email": dict(message)}
            dispatch_res = None
            if self._dispatch_fn is not None:
                dispatch_res = self._dispatch_fn(trig.flow_id, payload, "email_arrival")
            matched.append({"trigger_id": trig.trigger_id, "flow_id": trig.flow_id, "result": dispatch_res})
        return matched

    def list_triggers(self) -> list[dict[str, Any]]:
        return [t.to_dict() for t in self._file_triggers.values()] + [
            t.to_dict() for t in self._email_triggers.values()
        ]

    def delete_trigger(self, trigger_id: str) -> bool:
        if trigger_id in self._file_triggers:
            del self._file_triggers[trigger_id]
            return True
        if trigger_id in self._email_triggers:
            del self._email_triggers[trigger_id]
            return True
        return False
