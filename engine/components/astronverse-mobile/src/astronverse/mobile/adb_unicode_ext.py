"""Android Unicode / Chinese text input bridge via ADBKeyboard Base64 broadcast."""

from __future__ import annotations

import base64
import subprocess
from collections.abc import Callable
from typing import Any

from astronverse.actionlib.atomic import atomicMg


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
