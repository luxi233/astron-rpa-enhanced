"""Android Unicode / Chinese text input bridge via ADBKeyboard Base64 broadcast."""

from __future__ import annotations

import base64
import re
import subprocess
from collections.abc import Callable
from typing import Any

from astronverse.actionlib.atomic import atomicMg

_SMS_ROW_RE = re.compile(r"address=([^,]*),\s*body=(.*),\s*date=(\d+)")
_CODE_RE = re.compile(r"(?<!\d)(\d{4,8})(?!\d)")


class AdbUnicodeExt:
    """Reliable Chinese/Unicode text input on Android devices using ADBKeyboard ADB_INPUT_B64 broadcast."""

    @staticmethod
    @atomicMg.atomic(
        "AdbUnicodeExt",
        inputList=[
            atomicMg.param("serial", types="Str"),
            atomicMg.param("text", types="Str"),
            atomicMg.param("adb_path", types="Str", required=False),
            atomicMg.param("dry_run", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("input_result", types="Dict")],
    )
    def input_unicode_text(
        serial: str,
        text: str,
        adb_path: str = "adb",
        dry_run: bool = False,
        _run_cmd: Callable[[list[str]], tuple[int, str]] | None = None,
    ) -> dict[str, Any]:
        """Input Chinese/emoji/Unicode text on Android via ADBKeyboard Base64 broadcast (bypasses ASCII-only adb input)."""
        dev = str(serial or "").strip()
        if not dev:
            raise ValueError("serial is required")
        b64 = base64.b64encode(str(text or "").encode("utf-8")).decode("ascii")
        cmd = [
            str(adb_path or "adb"),
            "-s",
            dev,
            "shell",
            "am",
            "broadcast",
            "-a",
            "ADB_INPUT_B64",
            "--es",
            "msg",
            b64,
        ]
        if dry_run:
            return {"ok": True, "dry_run": True, "serial": dev, "msg_b64": b64, "command": cmd}
        if _run_cmd is not None:
            rc, out = _run_cmd(cmd)
        else:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
            rc, out = proc.returncode, (proc.stdout or proc.stderr or "").strip()
        return {"ok": rc == 0, "returncode": rc, "output": out, "serial": dev, "msg_b64": b64}

    @staticmethod
    @atomicMg.atomic(
        "AdbUnicodeExt",
        inputList=[
            atomicMg.param("serial", types="Str"),
            atomicMg.param("sender_contains", types="Str", required=False),
            atomicMg.param("keyword", types="Str", required=False),
            atomicMg.param("limit", types="Int", required=False),
            atomicMg.param("extract_code", types="Bool", required=False),
            atomicMg.param("adb_path", types="Str", required=False),
            atomicMg.param("dry_run", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("sms_result", types="Dict")],
    )
    def read_recent_sms(
        serial: str,
        sender_contains: str = "",
        keyword: str = "",
        limit: int = 5,
        extract_code: bool = True,
        adb_path: str = "adb",
        dry_run: bool = False,
        _run_cmd: Callable[[list[str]], tuple[int, str]] | None = None,
    ) -> dict[str, Any]:
        """Read recent inbox SMS messages from a USB-connected Android device via ADB content provider."""
        dev = str(serial or "").strip()
        if not dev:
            raise ValueError("serial is required")
        cmd = [
            str(adb_path or "adb"),
            "-s",
            dev,
            "shell",
            "content",
            "query",
            "--uri",
            "content://sms/inbox",
            "--projection",
            "address:body:date",
            "--sort",
            "date DESC",
        ]
        if dry_run:
            return {"ok": True, "dry_run": True, "serial": dev, "command": cmd, "messages": [], "latest_code": ""}
        if _run_cmd is not None:
            rc, raw = _run_cmd(cmd)
        else:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
            rc, raw = proc.returncode, (proc.stdout or "")

        sender_kw = str(sender_contains or "").strip().lower()
        body_kw = str(keyword or "").strip().lower()
        messages: list[dict[str, Any]] = []
        for line in raw.splitlines():
            m = _SMS_ROW_RE.search(line)
            if not m:
                continue
            addr, body, date_ms = m.group(1).strip(), m.group(2).strip(), m.group(3).strip()
            if sender_kw and sender_kw not in addr.lower():
                continue
            if body_kw and body_kw not in body.lower():
                continue
            code_m = _CODE_RE.search(body) if extract_code else None
            messages.append({
                "address": addr,
                "body": body,
                "date_ms": int(date_ms),
                "code": code_m.group(1) if code_m else "",
            })
            if len(messages) >= max(1, int(limit)):
                break

        latest_code = next((item["code"] for item in messages if item["code"]), "")
        return {
            "ok": rc == 0,
            "serial": dev,
            "count": len(messages),
            "latest_code": latest_code,
            "messages": messages,
        }
