"""Extended desktop IM automation atomics for WeChat, WeCom, DingTalk, and Qianniu."""

from __future__ import annotations

import ctypes
import random
import re
import struct
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from astronverse.actionlib.atomic import atomicMg
from astronverse.im_desktop.im_desktop import DesktopIM

_UNREAD_RE = re.compile(r"(\d+)\s*条未读|未读\s*(\d+)|\[(\d+)\]")


def _copy_files_to_win_clipboard(file_paths: list[str]) -> None:
    """Place file paths onto the Windows clipboard as ``CF_HDROP`` for Ctrl+V file paste."""
    if sys.platform != "win32":
        raise RuntimeError("桌面 IM 文件粘贴发送仅支持 Windows 系统。")
    resolved = [str(Path(p).expanduser().resolve()) for p in file_paths]
    for p in resolved:
        if not Path(p).is_file():
            raise FileNotFoundError(f"File not found: {p}")

    # DROPFILES struct: 20 bytes header (pFiles=20, pt=(0,0), fNC=0, fWide=1) + UTF-16LE double-null list
    joined = ("\0".join(resolved) + "\0\0").encode("utf-16le")
    header = struct.pack("<IiiII", 20, 0, 0, 0, 1)
    blob = header + joined

    kernel32 = ctypes.windll.kernel32
    user32 = ctypes.windll.user32
    gmem_moveable = 0x0002
    cf_hdrop = 15

    hglobal = kernel32.GlobalAlloc(gmem_moveable, len(blob))
    if not hglobal:
        raise OSError("GlobalAlloc failed")
    ptr = kernel32.GlobalLock(hglobal)
    ctypes.memmove(ptr, blob, len(blob))
    kernel32.GlobalUnlock(hglobal)

    if not user32.OpenClipboard(0):
        kernel32.GlobalFree(hglobal)
        raise OSError("OpenClipboard failed")
    try:
        user32.EmptyClipboard()
        user32.SetClipboardData(cf_hdrop, hglobal)
    finally:
        user32.CloseClipboard()


class DesktopIMExt:
    """Deep desktop IM operations for WeChat, WeCom, DingTalk, and Qianniu PC clients."""

    @staticmethod
    @atomicMg.atomic(
        "DesktopIMExt",
        inputList=[
            atomicMg.param("app_name", types="Str", required=False),
        ],
        outputList=[atomicMg.param("unread_chats", types="List")],
    )
    def detect_unread_chats(
        app_name: str = "wechat",
        _ui_items: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        """Scan desktop IM session list items and return chats with unread badges."""
        items: list[dict[str, Any]] = []
        if _ui_items is not None:
            items = list(_ui_items)
        elif sys.platform == "win32":
            try:
                import uiautomation as auto

                win_info = DesktopIM.detect_im_window(app_name=app_name)
                if win_info.get("found") and win_info.get("hwnd"):
                    ctrl = auto.ControlFromHandle(int(win_info["hwnd"]))
                    for child, _depth in auto.WalkControl(ctrl, maxDepth=6):
                        if child.ControlTypeName in {"ListItemControl", "TextControl"} and child.Name:
                            items.append({"name": child.Name, "control_type": child.ControlTypeName})
            except Exception:
                items = []

        unread: list[dict[str, Any]] = []
        for it in items:
            name = str(it.get("name") or "").strip()
            m = _UNREAD_RE.search(name)
            if m:
                cnt = int(next(g for g in m.groups() if g is not None))
                chat_name = _UNREAD_RE.sub("", name).strip(" -|[]()")
                unread.append({"chat_name": chat_name or name, "unread_count": cnt, "raw_name": name})
            elif int(it.get("unread_count", 0) or 0) > 0:
                unread.append(
                    {
                        "chat_name": name,
                        "unread_count": int(it["unread_count"]),
                        "raw_name": name,
                    }
                )
        return unread

    @staticmethod
    @atomicMg.atomic(
        "DesktopIMExt",
        inputList=[
            atomicMg.param("app_name", types="Str", required=False),
            atomicMg.param("limit", types="Int", required=False),
        ],
        outputList=[atomicMg.param("messages", types="List")],
    )
    def read_recent_messages(
        app_name: str = "wechat",
        limit: int = 20,
        _raw_lines: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Read the latest N chat messages from the active desktop IM conversation."""
        lines: list[str] = []
        if _raw_lines is not None:
            lines = [str(x).strip() for x in _raw_lines if str(x).strip()]
        elif sys.platform == "win32":
            try:
                import uiautomation as auto

                win_info = DesktopIM.detect_im_window(app_name=app_name)
                if win_info.get("found") and win_info.get("hwnd"):
                    ctrl = auto.ControlFromHandle(int(win_info["hwnd"]))
                    msg_list = ctrl.ListControl(Name="消息")
                    if msg_list.Exists(1, 0.2):
                        for item in msg_list.GetChildren():
                            if item.Name:
                                lines.append(str(item.Name).strip())
            except Exception:
                lines = []

        sliced = lines[-max(1, int(limit)) :]
        result: list[dict[str, Any]] = []
        for idx, line in enumerate(sliced, start=1):
            if ":" in line and len(line.split(":", 1)[0]) <= 24:
                sender, content = line.split(":", 1)
                result.append({"index": idx, "sender": sender.strip(), "content": content.strip()})
            else:
                result.append({"index": idx, "sender": "", "content": line})
        return result

    @staticmethod
    @atomicMg.atomic(
        "DesktopIMExt",
        inputList=[
            atomicMg.param("app_name", types="Str"),
            atomicMg.param("contact", types="Str"),
            atomicMg.param("file_path", types="Str"),
            atomicMg.param("dry_run", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def send_file_to_chat(
        app_name: str,
        contact: str,
        file_path: str,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Send a local file to a desktop IM contact via clipboard CF_HDROP paste."""
        src = Path(file_path).expanduser().resolve()
        if not src.is_file():
            raise FileNotFoundError(f"File to send not found: {src}")
        if dry_run:
            return {"ok": True, "dry_run": True, "app": app_name, "contact": contact, "file": str(src)}

        _copy_files_to_win_clipboard([str(src)])
        DesktopIM.send_via_uia_adapter(app_name=app_name, recipient=contact, message="", dry_run=False)
        import pyautogui

        pyautogui.hotkey("ctrl", "v")
        time.sleep(0.3)
        pyautogui.press("enter")
        return {"ok": True, "app": app_name, "contact": contact, "file": str(src)}

    @staticmethod
    @atomicMg.atomic(
        "DesktopIMExt",
        inputList=[
            atomicMg.param("app_name", types="Str"),
            atomicMg.param("contact", types="Str"),
            atomicMg.param("image_path", types="Str"),
            atomicMg.param("dry_run", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def send_image_to_chat(
        app_name: str,
        contact: str,
        image_path: str,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Send a local image to a desktop IM contact via clipboard file/image paste."""
        return DesktopIMExt.send_file_to_chat(
            app_name=app_name,
            contact=contact,
            file_path=image_path,
            dry_run=dry_run,
        )

    @staticmethod
    @atomicMg.atomic(
        "DesktopIMExt",
        inputList=[
            atomicMg.param("app_name", types="Str"),
            atomicMg.param("group_name", types="Str"),
            atomicMg.param("at_members", types="List"),
            atomicMg.param("message", types="Str"),
            atomicMg.param("dry_run", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def send_group_at_message(
        app_name: str,
        group_name: str,
        at_members: list[str],
        message: str,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Send a group chat message mentioning specified members (``@member``)."""
        mentions = [f"@{str(m).lstrip('@').strip()}" for m in (at_members or []) if str(m).strip()]
        full_text = (" ".join(mentions) + " " + message).strip()
        if dry_run:
            return {"ok": True, "dry_run": True, "app": app_name, "group": group_name, "mentions": mentions, "text": full_text}
        return DesktopIM.send_via_uia_adapter(app_name=app_name, recipient=group_name, message=full_text, dry_run=False)

    @staticmethod
    @atomicMg.atomic(
        "DesktopIMExt",
        inputList=[
            atomicMg.param("app_name", types="Str"),
            atomicMg.param("recipients", types="List"),
            atomicMg.param("message_template", types="Str"),
            atomicMg.param("min_delay_sec", types="Float", required=False),
            atomicMg.param("max_delay_sec", types="Float", required=False),
            atomicMg.param("dry_run", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("batch_report", types="Dict")],
    )
    def batch_send_messages(
        app_name: str,
        recipients: list[dict[str, Any] | str],
        message_template: str,
        min_delay_sec: float = 0.8,
        max_delay_sec: float = 2.0,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Send personalized messages to multiple contacts with human-like random jitter."""
        sent: list[dict[str, Any]] = []
        failed: list[dict[str, Any]] = []
        for idx, rec in enumerate(recipients or []):
            if isinstance(rec, dict):
                name = str(rec.get("name") or rec.get("recipient") or "")
                rendered = DesktopIM.render_message_template(template=message_template, variables=rec)
            else:
                name = str(rec)
                rendered = DesktopIM.render_message_template(template=message_template, variables={"name": name})
            if not name:
                continue
            try:
                res = DesktopIM.send_via_uia_adapter(
                    app_name=app_name,
                    recipient=name,
                    message=rendered,
                    dry_run=dry_run,
                )
                sent.append({"recipient": name, "message": rendered, "result": res})
            except Exception as exc:
                failed.append({"recipient": name, "error": str(exc)})
            if not dry_run and idx + 1 < len(recipients) and max_delay_sec > 0:
                time.sleep(random.uniform(max(0.0, float(min_delay_sec)), max(float(min_delay_sec), float(max_delay_sec))))
        return {"total": len(sent) + len(failed), "sent_count": len(sent), "failed_count": len(failed), "sent": sent, "failed": failed}

    @staticmethod
    @atomicMg.atomic(
        "DesktopIMExt",
        inputList=[
            atomicMg.param("app_name", types="Str"),
            atomicMg.param("keyword", types="Str"),
            atomicMg.param("timeout_seconds", types="Int", required=False),
            atomicMg.param("poll_interval", types="Float", required=False),
        ],
        outputList=[atomicMg.param("match_result", types="Dict")],
    )
    def watch_new_message(
        app_name: str = "wechat",
        keyword: str = "",
        timeout_seconds: int = 30,
        poll_interval: float = 1.0,
        _reader: Callable[[], list[dict[str, Any]]] | None = None,
    ) -> dict[str, Any]:
        """Poll desktop IM messages until a message matching ``keyword`` arrives or timeout expires."""
        deadline = time.monotonic() + max(0.1, float(timeout_seconds))
        needle = keyword.strip().lower()
        while time.monotonic() < deadline:
            msgs = _reader() if _reader is not None else DesktopIMExt.read_recent_messages(app_name=app_name, limit=10)
            for msg in reversed(msgs):
                content = str(msg.get("content") or "")
                if not needle or needle in content.lower():
                    return {"matched": True, "message": msg}
            time.sleep(max(0.05, float(poll_interval)))
        return {"matched": False, "message": None}

    @staticmethod
    @atomicMg.atomic(
        "DesktopIMExt",
        inputList=[
            atomicMg.param("incoming_text", types="Str"),
            atomicMg.param("rules", types="List"),
            atomicMg.param("default_reply", types="Str", required=False),
        ],
        outputList=[atomicMg.param("reply_plan", types="Dict")],
    )
    def auto_reply_by_rules(
        incoming_text: str,
        rules: list[dict[str, Any]],
        default_reply: str = "",
    ) -> dict[str, Any]:
        """Match incoming customer-service message against keyword/regex rules (WeChat / Qianniu)."""
        text = str(incoming_text or "").strip()
        for rule in rules or []:
            if not isinstance(rule, dict):
                continue
            reply = str(rule.get("reply") or "")
            pattern = str(rule.get("regex") or "").strip()
            keywords = rule.get("keywords") or ([rule["keyword"]] if rule.get("keyword") else [])
            if pattern and re.search(pattern, text, re.IGNORECASE):
                return {"matched": True, "rule_name": str(rule.get("name") or pattern), "reply": reply}
            for kw in keywords:
                if str(kw).strip() and str(kw).strip().lower() in text.lower():
                    return {"matched": True, "rule_name": str(rule.get("name") or kw), "reply": reply}
        return {"matched": False, "rule_name": "default", "reply": default_reply}
