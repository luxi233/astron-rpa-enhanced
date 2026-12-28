"""Extended dialog & desktop notification operations (Wave 16 Yingdao parity)."""

from __future__ import annotations

import copy
import platform
import shutil
import subprocess
from collections.abc import Callable
from typing import Any

from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta, AtomicLevel, AtomicOption
from astronverse.actionlib.atomic import atomicMg

_VALID_LEVELS = {"info", "warning", "error", "success"}
_VALID_POSITIONS = {"top_right", "bottom_right", "top_left", "bottom_left", "center"}


def _normalize_table_data(
    data: Any,
    columns: list[str] | None = None,
) -> tuple[list[str], list[list[Any]]]:
    """Normalize 2D lists, list-of-dicts, or table dicts into (columns, rows)."""
    if isinstance(data, dict) and "rows" in data:
        cols = list(columns or data.get("columns") or [])
        rows = [list(r) for r in data.get("rows", [])]
        if not cols and rows:
            cols = [f"col_{i + 1}" for i in range(len(rows[0]))]
        return cols, rows

    if isinstance(data, list) and data and isinstance(data[0], dict):
        if columns:
            cols = list(columns)
        else:
            seen: list[str] = []
            for item in data:
                for key in item:
                    key_s = str(key)
                    if key_s not in seen:
                        seen.append(key_s)
            cols = seen
        rows = [[item.get(col) for col in cols] for item in data]
        return cols, rows

    if isinstance(data, list):
        rows = [list(r) if isinstance(r, (list, tuple)) else [r] for r in data]
        if columns:
            cols = list(columns)
        elif rows:
            cols = [f"col_{i + 1}" for i in range(len(rows[0]))]
        else:
            cols = []
        return cols, rows

    return list(columns or []), []


def _send_native_os_notification(title: str, message: str) -> tuple[bool, str]:
    """Best-effort native desktop notification without external Python dependencies."""
    system = platform.system().lower()
    try:
        if system == "darwin" and shutil.which("osascript"):
            safe_title = title.replace("\\", "\\\\").replace('"', '\\"')
            safe_msg = message.replace("\\", "\\\\").replace('"', '\\"')
            script = f'display notification "{safe_msg}" with title "{safe_title}"'
            subprocess.run(["osascript", "-e", script], check=False, capture_output=True, timeout=5)
            return True, "macos_osascript"
        if system == "linux" and shutil.which("notify-send"):
            subprocess.run(["notify-send", title, message], check=False, capture_output=True, timeout=5)
            return True, "linux_notify_send"
        if system == "windows" and shutil.which("powershell"):
            safe_title = title.replace("'", "''")
            safe_msg = message.replace("'", "''")
            ps_script = (
                "Add-Type -AssemblyName System.Windows.Forms;"
                "$n = New-Object System.Windows.Forms.NotifyIcon;"
                "$n.Icon = [System.Drawing.SystemIcons]::Information;"
                "$n.Visible = $true;"
                f"$n.ShowBalloonTip(3000, '{safe_title}', '{safe_msg}', "
                "[System.Windows.Forms.ToolTipIcon]::Info);"
            )
            subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
                check=False,
                capture_output=True,
                timeout=8,
            )
            return True, "windows_balloon"
    except Exception:
        return False, "native_failed"
    return False, "headless"


class DialogOps:
    """Extended dialog atomic operations for table inspection/editing and toast notifications."""

    @staticmethod
    @atomicMg.atomic(
        "DialogOps",
        inputList=[
            atomicMg.param("title", types="Str", required=False),
            atomicMg.param("data", types="Any", required=True),
            atomicMg.param("columns", types="List", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param(
                "editable", types="Bool", required=False, formType=AtomicFormTypeMeta(AtomicFormType.SWITCH.value)
            ),
            atomicMg.param(
                "allow_row_selection",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SWITCH.value),
            ),
            atomicMg.param("buttons", types="List", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("default_button", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("timeout_seconds", types="Float", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("table_dialog_result", types="Dict")],
    )
    def data_table_box(
        data: Any,
        title: str = "数据表格",
        columns: list[str] | None = None,
        editable: bool = False,
        allow_row_selection: bool = False,
        buttons: list[str] | None = None,
        default_button: str = "confirm",
        timeout_seconds: float = 0.0,
        _ui_handler: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Display an interactive or headless 2D data table dialog and return edited/selected rows."""
        norm_cols, norm_rows = _normalize_table_data(data, columns=columns)
        btn_list = list(buttons) if buttons else ["confirm", "cancel"]
        payload = {
            "dialog_type": "data_table",
            "title": title,
            "columns": norm_cols,
            "rows": copy.deepcopy(norm_rows),
            "editable": bool(editable),
            "allow_row_selection": bool(allow_row_selection),
            "buttons": btn_list,
            "default_button": default_button,
            "timeout_seconds": float(timeout_seconds),
        }

        if _ui_handler is not None:
            reply = _ui_handler(payload) or {}
            out_cols = list(reply.get("columns", norm_cols))
            out_rows = list(reply.get("rows", norm_rows)) if editable else copy.deepcopy(norm_rows)
            selected_indices = list(reply.get("selected_indices", [])) if allow_row_selection else []
            selected_rows = (
                [out_rows[i] for i in selected_indices if 0 <= i < len(out_rows)]
                if selected_indices
                else list(reply.get("selected_rows", []))
                if allow_row_selection
                else []
            )
            return {
                "ok": True,
                "mode": "ui_handler",
                "title": title,
                "button": str(reply.get("button", default_button)),
                "columns": out_cols,
                "rows": out_rows,
                "row_count": len(out_rows),
                "selected_indices": selected_indices,
                "selected_rows": selected_rows,
                "edited": bool(editable and out_rows != norm_rows),
            }

        return {
            "ok": True,
            "mode": "headless",
            "title": title,
            "button": default_button,
            "columns": norm_cols,
            "rows": norm_rows,
            "row_count": len(norm_rows),
            "selected_indices": [],
            "selected_rows": [],
            "edited": False,
        }

    @staticmethod
    @atomicMg.atomic(
        "DialogOps",
        inputList=[
            atomicMg.param("title", types="Str", required=True),
            atomicMg.param(
                "message",
                types="Str",
                required=True,
                formType=AtomicFormTypeMeta(AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
            ),
            atomicMg.param(
                "level",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SELECT.value),
                options=[
                    AtomicOption(label="信息 (info)", value="info"),
                    AtomicOption(label="成功 (success)", value="success"),
                    AtomicOption(label="警告 (warning)", value="warning"),
                    AtomicOption(label="错误 (error)", value="error"),
                ],
            ),
            atomicMg.param(
                "position",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SELECT.value),
                options=[
                    AtomicOption(label="右下角", value="bottom_right"),
                    AtomicOption(label="右上角", value="top_right"),
                    AtomicOption(label="左下角", value="bottom_left"),
                    AtomicOption(label="左上角", value="top_left"),
                    AtomicOption(label="居中", value="center"),
                ],
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param("duration_seconds", types="Float", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param(
                "use_native_os",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SWITCH.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("notify_result", types="Dict")],
    )
    def notify(
        title: str,
        message: str,
        level: str = "info",
        position: str = "bottom_right",
        duration_seconds: float = 3.0,
        use_native_os: bool = False,
        _notifier: Callable[[dict[str, Any]], bool] | None = None,
    ) -> dict[str, Any]:
        """Send a non-blocking desktop toast or system notification."""
        norm_level = level.lower().strip()
        if norm_level not in _VALID_LEVELS:
            raise ValueError(f"Unsupported notification level: {level}")
        norm_pos = position.lower().strip()
        if norm_pos not in _VALID_POSITIONS:
            raise ValueError(f"Unsupported notification position: {position}")

        payload = {
            "title": title,
            "message": message,
            "level": norm_level,
            "position": norm_pos,
            "duration_seconds": max(0.0, float(duration_seconds)),
        }

        if _notifier is not None:
            delivered = bool(_notifier(payload))
            channel = "custom_notifier"
        elif use_native_os:
            delivered, channel = _send_native_os_notification(title, message)
        else:
            delivered = True
            channel = "headless"

        return {
            "ok": True,
            "delivered": delivered,
            "channel": channel,
            **payload,
        }
