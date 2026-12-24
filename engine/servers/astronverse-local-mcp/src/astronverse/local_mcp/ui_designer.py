"""AI-driven Custom Dialog / Form UI Designer and Desktop UIA Inspector for Local MCP."""

from __future__ import annotations

import copy
import sys
import uuid
from collections.abc import Callable
from typing import Any

UI_CONTROL_CATALOG: list[dict[str, Any]] = [
    {"type": "input", "label": "单行文本输入", "props": ["label", "bind", "placeholder", "default", "required"]},
    {"type": "password", "label": "密码输入框", "props": ["label", "bind", "placeholder", "required"]},
    {"type": "textarea", "label": "多行文本框", "props": ["label", "bind", "rows", "placeholder"]},
    {"type": "select", "label": "下拉选择框", "props": ["label", "bind", "options", "default", "multiple"]},
    {"type": "checkbox", "label": "多选框组", "props": ["label", "bind", "options", "default"]},
    {"type": "radio", "label": "单选框组", "props": ["label", "bind", "options", "default"]},
    {"type": "date", "label": "日期选择器", "props": ["label", "bind", "format", "default"]},
    {"type": "file_picker", "label": "文件选择器", "props": ["label", "bind", "filters", "multiple"]},
    {"type": "folder_picker", "label": "文件夹选择器", "props": ["label", "bind"]},
    {"type": "label", "label": "说明文本", "props": ["text", "color", "font_size"]},
    {"type": "table", "label": "数据表格", "props": ["label", "bind", "columns", "editable"]},
    {"type": "button", "label": "操作按钮", "props": ["text", "action", "primary"]},
]

_VALID_CONTROL_TYPES = {item["type"] for item in UI_CONTROL_CATALOG}


class DialogUIDesigner:
    """Builds, inspects, aligns, and patches custom RPA dialog specs atomically."""

    @staticmethod
    def catalog() -> dict[str, Any]:
        return {"count": len(UI_CONTROL_CATALOG), "controls": UI_CONTROL_CATALOG}

    @staticmethod
    def _normalize_spec(spec: dict[str, Any] | None) -> dict[str, Any]:
        base = copy.deepcopy(spec) if spec else {}
        window = dict(base.get("window") or {})
        window.setdefault("title", "自定义对话框")
        window.setdefault("width", 520)
        window.setdefault("height", 420)
        window.setdefault("ok_text", "确定")
        window.setdefault("cancel_text", "取消")
        components = list(base.get("components") or [])
        return {"window": window, "components": components}

    @classmethod
    def snapshot(cls, spec: dict[str, Any] | None, query: str = "", control_type: str = "") -> dict[str, Any]:
        norm = cls._normalize_spec(spec)
        q = query.lower().strip()
        ct = control_type.lower().strip()
        matched: list[dict[str, Any]] = []
        for idx, comp in enumerate(norm["components"]):
            ctype = str(comp.get("type", "")).lower()
            label = str(comp.get("label") or comp.get("text") or comp.get("bind") or "")
            if ct and ctype != ct:
                continue
            if q and q not in label.lower() and q not in str(comp.get("id", "")).lower():
                continue
            matched.append(
                {
                    "index": idx,
                    "id": str(comp.get("id", f"ctrl_{idx}")),
                    "type": ctype,
                    "label": label,
                    "bind": comp.get("bind"),
                    "rect": {
                        "x": comp.get("x", 20),
                        "y": comp.get("y", 20 + idx * 48),
                        "w": comp.get("w", 460),
                        "h": comp.get("h", 36),
                    },
                }
            )
        return {
            "window": norm["window"],
            "total_components": len(norm["components"]),
            "matched_count": len(matched),
            "components": matched,
        }

    @classmethod
    def apply_patch(cls, spec: dict[str, Any] | None, ops: list[dict[str, Any]]) -> dict[str, Any]:
        norm = cls._normalize_spec(spec)
        applied: list[dict[str, Any]] = []

        for op in ops:
            action = str(op.get("action") or "").lower().strip()
            if action == "set_window":
                for k in ("title", "width", "height", "ok_text", "cancel_text"):
                    if k in op and op[k] is not None:
                        norm["window"][k] = op[k]
                applied.append({"action": "set_window", "window": dict(norm["window"])})

            elif action == "create":
                ctype = str(op.get("type") or "").lower().strip()
                if ctype not in _VALID_CONTROL_TYPES:
                    raise ValueError(f"Unsupported dialog control type: '{ctype}'.")
                cid = str(op.get("id") or f"ctrl_{uuid.uuid4().hex[:8]}")
                idx = len(norm["components"])
                comp: dict[str, Any] = {
                    "id": cid,
                    "type": ctype,
                    "label": op.get("label", ctype),
                    "bind": op.get("bind", cid),
                    "x": int(op.get("x", 20)),
                    "y": int(op.get("y", 20 + idx * 48)),
                    "w": int(op.get("w", 460)),
                    "h": int(op.get("h", 36)),
                }
                if isinstance(op.get("props"), dict):
                    comp.update(op["props"])
                norm["components"].append(comp)
                applied.append({"action": "create", "id": cid, "type": ctype})

            elif action == "update":
                cid = str(op.get("id") or "")
                target = cls._find_component(norm["components"], cid)
                for k, v in op.items():
                    if k not in {"action", "id", "props"} and v is not None:
                        target[k] = v
                if isinstance(op.get("props"), dict):
                    target.update(op["props"])
                applied.append({"action": "update", "id": cid})

            elif action == "delete":
                cid = str(op.get("id") or "")
                before = len(norm["components"])
                norm["components"] = [c for c in norm["components"] if str(c.get("id")) != cid]
                if len(norm["components"]) == before:
                    raise KeyError(f"Dialog component '{cid}' not found.")
                applied.append({"action": "delete", "id": cid})

            elif action == "align":
                mode = str(op.get("mode") or "stack_vertical").lower().strip()
                ids = set(op.get("ids") or [])
                targets = [c for c in norm["components"] if not ids or str(c.get("id")) in ids]
                if not targets:
                    continue
                if mode == "left":
                    min_x = min(int(c.get("x", 20)) for c in targets)
                    for c in targets:
                        c["x"] = min_x
                elif mode == "center":
                    win_w = int(norm["window"].get("width", 520))
                    for c in targets:
                        cw = int(c.get("w", 460))
                        c["x"] = max(0, (win_w - cw) // 2)
                elif mode == "stack_vertical":
                    gap = int(op.get("gap", 12))
                    cursor_y = int(op.get("start_y", 20))
                    for c in targets:
                        c["y"] = cursor_y
                        cursor_y += int(c.get("h", 36)) + gap
                else:
                    raise ValueError(f"Unsupported align mode: '{mode}'.")
                applied.append({"action": "align", "mode": mode, "count": len(targets)})

            else:
                raise ValueError(f"Unsupported dialog UI patch action: '{action}'.")

        return {
            "applied_count": len(applied),
            "applied_ops": applied,
            "spec": norm,
            "snapshot": cls.snapshot(norm),
        }

    @staticmethod
    def _find_component(components: list[dict[str, Any]], cid: str) -> dict[str, Any]:
        for comp in components:
            if str(comp.get("id")) == cid:
                return comp
        raise KeyError(f"Dialog component '{cid}' not found.")


def inspect_desktop_windows(
    title_contains: str = "",
    class_name: str = "",
    backend_provider: Callable[[], list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Enumerate and filter live desktop windows (Windows Win32/UIA, macOS, or custom provider)."""
    windows: list[dict[str, Any]] = []
    platform_name = sys.platform

    if backend_provider is not None:
        windows = list(backend_provider())
    elif sys.platform == "win32":
        try:
            import win32gui

            def _enum_cb(hwnd: int, acc: list[dict[str, Any]]) -> None:
                if not win32gui.IsWindowVisible(hwnd):
                    return
                title = win32gui.GetWindowText(hwnd)
                cls = win32gui.GetClassName(hwnd)
                rect = win32gui.GetWindowRect(hwnd)
                acc.append(
                    {
                        "handle": hwnd,
                        "title": title,
                        "class_name": cls,
                        "rect": {
                            "x": rect[0],
                            "y": rect[1],
                            "width": rect[2] - rect[0],
                            "height": rect[3] - rect[1],
                        },
                    }
                )

            win32gui.EnumWindows(_enum_cb, windows)
        except Exception as exc:
            return {"platform": platform_name, "count": 0, "windows": [], "warning": str(exc)}

    kw = title_contains.lower().strip()
    cls_kw = class_name.lower().strip()
    filtered = [
        w
        for w in windows
        if (not kw or kw in str(w.get("title", "")).lower())
        and (not cls_kw or cls_kw in str(w.get("class_name", "")).lower())
    ]
    return {"platform": platform_name, "count": len(filtered), "windows": filtered}
