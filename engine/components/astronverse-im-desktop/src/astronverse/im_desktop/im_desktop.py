"""Clean-room desktop IM orchestration via standard UIA/accessibility adapters.

Never hooks private process memory or undocumented binaries. All desktop
interactions route through standard OS window/accessibility interfaces with
explicit rate-limiting and dry-run preview support.
"""

from __future__ import annotations

import pathlib
import re
from collections.abc import Callable
from typing import Any

from astronverse.actionlib import (
    AtomicFormType,
    AtomicFormTypeMeta,
    AtomicLevel,
    AtomicOption,
)
from astronverse.actionlib.atomic import atomicMg

_IM_APP_OPTIONS = [
    AtomicOption(label="微信 (WeChat)", value="wechat"),
    AtomicOption(label="企业微信 (WeCom)", value="wecom"),
    AtomicOption(label="钉钉 (DingTalk)", value="dingtalk"),
    AtomicOption(label="飞书 (Feishu)", value="feishu"),
    AtomicOption(label="QQ", value="qq"),
]
_CHAT_LOG_FILE_FORM = AtomicFormTypeMeta(
    type=AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
    params={"filters": [".txt", ".log"], "file_type": "file"},
)

_IM_TITLE_HINTS: dict[str, tuple[str, ...]] = {
    "wechat": ("微信", "wechat"),
    "wecom": ("企业微信", "wecom", "wxwork"),
    "dingtalk": ("钉钉", "dingtalk"),
    "feishu": ("飞书", "feishu", "lark"),
    "qq": ("qq",),
}

_CHAT_LINE_RE = re.compile(
    r"^(?P<timestamp>\d{4}[-/]\d{1,2}[-/]\d{1,2}\s+\d{1,2}:\d{2}(?::\d{2})?)\s+(?P<sender>[^:：\n]+)[：:]\s*(?P<content>.*)$"
)


class DesktopIM:
    """Standard accessibility-based desktop IM orchestration atomics."""

    @staticmethod
    @atomicMg.atomic(
        "DesktopIM",
        inputList=[
            atomicMg.param(
                "template",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
            ),
            atomicMg.param(
                "variables", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
        ],
        outputList=[
            atomicMg.param("message", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def render_message_template(template: str, variables: dict[str, Any]) -> str:
        """Render ``{{key}}`` placeholders inside a message template."""
        rendered = template
        for key, val in variables.items():
            rendered = rendered.replace(f"{{{{{key}}}}}", str(val))
        return rendered

    @staticmethod
    @atomicMg.atomic(
        "DesktopIM",
        inputList=[
            atomicMg.param(
                "recipients", types="List", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "template",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
            ),
            atomicMg.param(
                "interval_seconds",
                types="Float",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
                required=False,
            ),
            atomicMg.param(
                "max_recipients",
                types="Int",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
                required=False,
            ),
        ],
        outputList=[
            atomicMg.param("plan", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def build_broadcast_plan(
        recipients: list[dict[str, Any]],
        template: str,
        interval_seconds: float = 2.0,
        max_recipients: int = 100,
    ) -> dict[str, Any]:
        """Deduplicate recipients and build a rate-limited, capped broadcast plan."""
        cap = max(1, int(max_recipients))
        delay = max(0.5, float(interval_seconds))
        seen: set[str] = set()
        items: list[dict[str, Any]] = []
        skipped_duplicates = 0

        for rec in recipients:
            target = str(rec.get("target") or rec.get("name") or "").strip()
            if not target:
                continue
            if target in seen:
                skipped_duplicates += 1
                continue
            if len(items) >= cap:
                break
            seen.add(target)
            msg = DesktopIM.render_message_template(template=template, variables=rec)
            items.append(
                {
                    "index": len(items) + 1,
                    "target": target,
                    "message": msg,
                    "delay_seconds": delay,
                }
            )

        return {
            "count": len(items),
            "skipped_duplicates": skipped_duplicates,
            "estimated_duration_seconds": round(len(items) * delay, 2),
            "items": items,
        }

    @staticmethod
    @atomicMg.atomic(
        "DesktopIM",
        inputList=[
            atomicMg.param(
                "app_name",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.SELECT.value),
                options=_IM_APP_OPTIONS,
            )
        ],
        outputList=[
            atomicMg.param("window", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def detect_im_window(
        app_name: str,
        _window_enumerator: Callable[[], list[dict[str, Any]]] | None = None,
    ) -> dict[str, Any]:
        """Locate a desktop IM client window by app key (wechat/wecom/dingtalk/feishu/qq)."""
        key = app_name.strip().lower()
        hints = _IM_TITLE_HINTS.get(key, (key,))
        if _window_enumerator is not None:
            windows = _window_enumerator()
        else:
            try:
                from astronverse.window.window_ops import WindowOps

                windows = WindowOps.list_window_objects(only_visible=True)
            except Exception:
                windows = []
        for win in windows:
            title = str(win.get("title", "")).lower()
            proc = str(win.get("process_name", "")).lower()
            if any(h in title or h in proc for h in hints):
                return {"found": True, "app_name": key, "window": dict(win)}
        return {"found": False, "app_name": key, "window": None}

    @staticmethod
    @atomicMg.atomic(
        "DesktopIM",
        inputList=[
            atomicMg.param(
                "app_name",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.SELECT.value),
                options=_IM_APP_OPTIONS,
            ),
            atomicMg.param(
                "recipient", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "message",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
            ),
            atomicMg.param(
                "dry_run",
                types="Bool",
                formType=AtomicFormTypeMeta(type=AtomicFormType.SWITCH.value),
                level=AtomicLevel.ADVANCED.value,
                required=False,
            ),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def send_via_uia_adapter(
        app_name: str,
        recipient: str,
        message: str,
        dry_run: bool = True,
        _uia_sender: Callable[[str, str, str], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Send a desktop IM message through a standard UIA driver (defaults to safe ``dry_run=True``)."""
        if dry_run:
            return {
                "ok": True,
                "dry_run": True,
                "app_name": app_name,
                "recipient": recipient,
                "message_preview": message[:120],
            }
        if _uia_sender is None:
            import sys
            import time

            if sys.platform != "win32":
                raise RuntimeError(
                    "Live UIA desktop IM sending requires Windows (pass dry_run=True for cross-platform preview)."
                )
            win_res = DesktopIM.detect_im_window(app_name=app_name)
            if not win_res.get("found") or not win_res.get("window"):
                raise RuntimeError(f"未检测到正在运行的桌面 IM 窗口: {app_name}")
            hwnd = int(win_res["window"].get("hwnd") or 0)
            import ctypes
            import pyautogui  # type: ignore[import-not-found]
            import pyperclip  # type: ignore[import-not-found]

            if hwnd:
                ctypes.windll.user32.ShowWindow(hwnd, 9)
                ctypes.windll.user32.SetForegroundWindow(hwnd)
                time.sleep(0.25)
            pyperclip.copy(recipient)
            pyautogui.hotkey("ctrl", "f")
            time.sleep(0.2)
            pyautogui.hotkey("ctrl", "v")
            time.sleep(0.4)
            pyautogui.press("enter")
            time.sleep(0.3)
            pyperclip.copy(message)
            pyautogui.hotkey("ctrl", "v")
            time.sleep(0.15)
            pyautogui.press("enter")
            return {
                "ok": True,
                "dry_run": False,
                "app_name": app_name,
                "recipient": recipient,
                "driver": {"mode": "win32_uia_hotkey", "hwnd": hwnd},
            }
        driver_res = _uia_sender(app_name, recipient, message)
        return {"ok": True, "dry_run": False, "app_name": app_name, "recipient": recipient, "driver": driver_res}

    @staticmethod
    @atomicMg.atomic(
        "DesktopIM",
        inputList=[
            atomicMg.param("log_path", types="Str", formType=_CHAT_LOG_FILE_FORM),
            atomicMg.param(
                "keyword",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
                required=False,
            ),
            atomicMg.param(
                "sender",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
                required=False,
            ),
        ],
        outputList=[
            atomicMg.param("messages", types="List", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def parse_chat_export(
        log_path: str,
        keyword: str = "",
        sender: str = "",
    ) -> list[dict[str, str]]:
        """Parse exported plain-text chat logs into structured records with optional filtering."""
        src = pathlib.Path(log_path).expanduser().resolve()
        if not src.is_file():
            raise FileNotFoundError(f"Chat log file not found: {src}")

        records: list[dict[str, str]] = []
        kw_low = keyword.strip().lower()
        sender_low = sender.strip().lower()

        for line in src.read_text(encoding="utf-8").splitlines():
            m = _CHAT_LINE_RE.match(line.strip())
            if not m:
                continue
            rec = {
                "timestamp": m.group("timestamp").strip(),
                "sender": m.group("sender").strip(),
                "content": m.group("content").strip(),
            }
            if sender_low and sender_low not in rec["sender"].lower():
                continue
            if kw_low and kw_low not in rec["content"].lower():
                continue
            records.append(rec)
        return records
