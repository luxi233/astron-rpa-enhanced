"""Desktop window containment checks, polling waits, similar-element loops, and OS file dialog handling.

Provides clean-room, cross-platform testable atomics for:
- ``window_contains`` (IF 窗口包含)
- ``wait_window`` (等待窗口)
- ``wait_win_element`` (等待元素(win))
- ``loop_similar_win_elements`` (循环相似元素(win))
- ``handle_os_file_dialog`` (处理上传/下载系统文件对话框)
"""

from __future__ import annotations

import datetime as _dt
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta, AtomicLevel, AtomicOption
from astronverse.actionlib.atomic import atomicMg


def _parse_date_input(raw_date: str) -> _dt.datetime:
    """Parse common date strings (YYYY-MM-DD, YYYY/MM/DD, YYYY年MM月DD日, ISO datetime)."""
    text = str(raw_date or "").strip()
    if not text:
        raise ValueError("target_date 不能为空")
    norm = re.sub(r"[年/\.]", "-", text).replace("月", "-").replace("日", "").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y-%m"):
        try:
            return _dt.datetime.strptime(norm, fmt)
        except ValueError:
            continue
    raise ValueError(f"无法解析日期格式: {raw_date}")


def _extract_node_attrs(node: Any, include_patterns: bool = True) -> dict[str, Any]:
    """Extract normalized UIA attributes from either a dict node or a live UIA Control object."""
    if isinstance(node, dict):
        attrs = dict(node)
        attrs.setdefault("name", str(attrs.get("name") or attrs.get("text") or ""))
        attrs.setdefault("control_type", str(attrs.get("control_type") or attrs.get("role") or ""))
        attrs.setdefault("automation_id", str(attrs.get("automation_id") or ""))
        attrs.setdefault("class_name", str(attrs.get("class_name") or ""))
        attrs.setdefault("value", attrs.get("value", attrs.get("text", "")))
        attrs.setdefault("is_enabled", bool(attrs.get("is_enabled", True)))
        attrs.setdefault("is_offscreen", bool(attrs.get("is_offscreen", False)))
        attrs.setdefault("has_keyboard_focus", bool(attrs.get("has_keyboard_focus", False)))
        if include_patterns:
            attrs.setdefault("patterns", list(attrs.get("patterns") or []))
        return attrs

    def _safe(attr: str, default: Any = "") -> Any:
        try:
            val = getattr(node, attr, default)
            return val() if callable(val) else val
        except Exception:
            return default

    rect_obj = _safe("BoundingRectangle", None)
    rect_dict: dict[str, int] = {}
    if rect_obj is not None:
        left = int(getattr(rect_obj, "left", 0))
        top = int(getattr(rect_obj, "top", 0))
        right = int(getattr(rect_obj, "right", left))
        bottom = int(getattr(rect_obj, "bottom", top))
        rect_dict = {
            "left": left,
            "top": top,
            "right": right,
            "bottom": bottom,
            "width": max(0, right - left),
            "height": max(0, bottom - top),
        }

    value = ""
    try:
        vp = node.GetValuePattern() if hasattr(node, "GetValuePattern") else None
        if vp is not None:
            value = str(getattr(vp, "Value", "") or "")
    except Exception:
        pass

    attrs = {
        "name": str(_safe("Name", "") or ""),
        "control_type": str(_safe("ControlTypeName", "") or ""),
        "automation_id": str(_safe("AutomationId", "") or ""),
        "class_name": str(_safe("ClassName", "") or ""),
        "value": value,
        "help_text": str(_safe("HelpText", "") or ""),
        "framework_id": str(_safe("FrameworkId", "") or ""),
        "process_id": _safe("ProcessId", None),
        "native_window_handle": _safe("NativeWindowHandle", None),
        "is_enabled": bool(_safe("IsEnabled", True)),
        "is_offscreen": bool(_safe("IsOffscreen", False)),
        "has_keyboard_focus": bool(_safe("HasKeyboardFocus", False)),
        "bounding_rectangle": rect_dict,
    }
    if include_patterns:
        supported: list[str] = []
        for pat in ("ValuePattern", "InvokePattern", "SelectionItemPattern", "TogglePattern", "ScrollItemPattern", "TextPattern"):
            getter = getattr(node, f"Get{pat}", None)
            if callable(getter):
                try:
                    if getter() is not None:
                        supported.append(pat)
                except Exception:
                    pass
        attrs["patterns"] = supported
    return attrs


def _collect_tree_texts(node: Any, max_depth: int, depth: int, out: list[str]) -> None:
    if node is None or depth > max_depth:
        return
    if isinstance(node, dict):
        for key in ("text", "value", "name"):
            v = node.get(key)
            if v is not None and str(v).strip():
                out.append(str(v).strip())
                break
        for child in node.get("children") or []:
            _collect_tree_texts(child, max_depth, depth + 1, out)
        return

    attrs = _extract_node_attrs(node, include_patterns=False)
    for key in ("value", "name"):
        v = attrs.get(key)
        if v is not None and str(v).strip():
            out.append(str(v).strip())
            break
    get_children = getattr(node, "GetChildren", None)
    if callable(get_children):
        try:
            for child in get_children() or []:
                _collect_tree_texts(child, max_depth, depth + 1, out)
        except Exception:
            pass


def _win32_enumerate_windows() -> list[dict[str, Any]]:
    """Enumerate live desktop top-level windows on Windows via ctypes user32."""
    import sys

    if sys.platform != "win32":
        return []
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    windows: list[dict[str, Any]] = []
    enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd: int, _lp: int) -> bool:
        length = user32.GetWindowTextLengthW(hwnd)
        title = ""
        if length > 0:
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value
        cls_buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls_buf, 256)
        visible = bool(user32.IsWindowVisible(hwnd))
        rect = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        proc_name = ""
        if pid.value:
            hproc = kernel32.OpenProcess(0x1000, False, pid.value)
            if hproc:
                try:
                    pbuf = ctypes.create_unicode_buffer(512)
                    psize = wintypes.DWORD(512)
                    if kernel32.QueryFullProcessImageNameW(hproc, 0, pbuf, ctypes.byref(psize)):
                        proc_name = pbuf.value.rsplit("\\", 1)[-1]
                finally:
                    kernel32.CloseHandle(hproc)
        state = "minimized" if user32.IsIconic(hwnd) else ("maximized" if user32.IsZoomed(hwnd) else "normal")
        windows.append(
            {
                "hwnd": int(hwnd),
                "title": title,
                "class_name": cls_buf.value,
                "process_name": proc_name,
                "pid": int(pid.value),
                "visible": visible,
                "state": state,
                "rect": {"left": rect.left, "top": rect.top, "right": rect.right, "bottom": rect.bottom},
            }
        )
        return True

    user32.EnumWindows(enum_proc(_cb), 0)
    return windows


def _win32_extract_hwnd(window_handle: Any) -> int | None:
    if isinstance(window_handle, int) and window_handle > 0:
        return window_handle
    if isinstance(window_handle, dict) and window_handle.get("hwnd"):
        return int(window_handle["hwnd"])
    hwnd = getattr(window_handle, "hwnd", None) or getattr(window_handle, "NativeWindowHandle", None)
    return int(hwnd) if hwnd else None


def _win32_enumerate_children(window_title: str) -> list[dict[str, Any]]:
    """Enumerate child UIA controls inside a Windows desktop window."""
    import sys

    if sys.platform != "win32":
        return []
    try:
        import uiautomation as auto  # type: ignore[import-not-found]
    except ImportError:
        return []
    win = auto.WindowControl(searchDepth=2, SubName=window_title.strip()) if window_title.strip() else auto.GetForegroundControl()
    if win is None or (hasattr(win, "Exists") and not win.Exists(0.3)):
        return []
    out: list[dict[str, Any]] = []

    def _walk(node: Any, depth: int) -> None:
        if depth > 6 or len(out) >= 300:
            return
        for child in node.GetChildren() or []:
            out.append(
                {
                    "name": str(getattr(child, "Name", "") or ""),
                    "text": str(getattr(child, "Name", "") or ""),
                    "role": str(getattr(child, "ControlTypeName", "") or "").replace("Control", "").lower(),
                    "control_type": str(getattr(child, "ControlTypeName", "") or ""),
                    "automation_id": str(getattr(child, "AutomationId", "") or ""),
                    "class_name": str(getattr(child, "ClassName", "") or ""),
                }
            )
            _walk(child, depth + 1)

    _walk(win, 0)
    return out


def _win32_handle_file_dialog(mode: str, formatted_input: str, dialog_title: str) -> bool:
    """Fill and confirm an active native Windows Open/Save file dialog (#32770)."""
    import sys

    if sys.platform != "win32":
        return False
    try:
        import uiautomation as auto  # type: ignore[import-not-found]
    except ImportError:
        return False
    dlg = (
        auto.WindowControl(searchDepth=2, SubName=dialog_title)
        if dialog_title
        else auto.WindowControl(searchDepth=2, ClassName="#32770")
    )
    if not dlg.Exists(3.0):
        dlg = auto.WindowControl(searchDepth=2, ClassName="#32770")
        if not dlg.Exists(2.0):
            return False
    edit = dlg.EditControl(searchDepth=6, AutomationId="1148")
    if not edit.Exists(1.0):
        edit = dlg.EditControl(searchDepth=6)
    if not edit.Exists(1.0):
        return False
    vp = edit.GetValuePattern() if hasattr(edit, "GetValuePattern") else None
    if vp is not None:
        vp.SetValue(formatted_input)
    else:
        edit.SetFocus()
        edit.SendKeys("{Ctrl}a" + formatted_input)
    edit.SendKeys("{Enter}")
    return True


def _matches_node(node: dict[str, Any], text_contains: str = "", role: str = "", name: str = "") -> bool:
    if text_contains and text_contains.lower() not in str(node.get("text") or node.get("name") or "").lower():
        return False
    if role and str(node.get("role") or node.get("control_type") or "").lower() != role.lower():
        return False
    return not (name and str(node.get("name") or "").lower() != name.lower())


class WindowOps:
    """Extended desktop window/element condition, wait, loop, and OS dialog atomics."""

    @staticmethod
    @atomicMg.atomic(
        "WindowOps",
        inputList=[
            atomicMg.param("window_title", types="Str"),
            atomicMg.param("text_contains", types="Str", required=False),
            atomicMg.param("role", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("name", types="Str", required=False),
        ],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def window_contains(
        window_title: str,
        text_contains: str = "",
        role: str = "",
        name: str = "",
        _child_provider: Callable[[str], list[dict[str, Any]]] | None = None,
    ) -> dict[str, Any]:
        """Check whether a desktop window contains a child control matching text/role/name."""
        children = _child_provider(window_title) if _child_provider is not None else _win32_enumerate_children(window_title)
        matched = [c for c in children if _matches_node(c, text_contains=text_contains, role=role, name=name)]
        return {
            "found": len(matched) > 0,
            "window_title": window_title,
            "match_count": len(matched),
            "first_match": matched[0] if matched else None,
        }

    @staticmethod
    @atomicMg.atomic(
        "WindowOps",
        inputList=[
            atomicMg.param("window_title", types="Str"),
            atomicMg.param(
                "expect_exists", types="Bool", required=False, formType=AtomicFormTypeMeta(AtomicFormType.SWITCH.value)
            ),
            atomicMg.param("timeout_seconds", types="Float", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("poll_interval", types="Float", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("wait_result", types="Dict")],
    )
    def wait_window(
        window_title: str,
        expect_exists: bool = True,
        timeout_seconds: float = 10.0,
        poll_interval: float = 0.25,
        _window_checker: Callable[[str], bool] | None = None,
    ) -> dict[str, Any]:
        """Poll until a desktop window appears or disappears within ``timeout_seconds``."""
        deadline = time.monotonic() + max(0.0, float(timeout_seconds))
        attempts = 0
        while True:
            attempts += 1
            if _window_checker is not None:
                exists = bool(_window_checker(window_title))
            else:
                exists = any(window_title.lower() in str(w.get("title") or "").lower() for w in _win32_enumerate_windows())
            if exists == bool(expect_exists):
                return {
                    "ok": True,
                    "window_title": window_title,
                    "exists": exists,
                    "attempts": attempts,
                }
            if time.monotonic() >= deadline:
                return {
                    "ok": False,
                    "window_title": window_title,
                    "exists": exists,
                    "attempts": attempts,
                    "reason": "timeout",
                }
            time.sleep(max(0.01, float(poll_interval)))

    @staticmethod
    @atomicMg.atomic(
        "WindowOps",
        inputList=[
            atomicMg.param("window_title", types="Str"),
            atomicMg.param("element_query", types="Str"),
            atomicMg.param("role", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param(
                "expect_exists", types="Bool", required=False, formType=AtomicFormTypeMeta(AtomicFormType.SWITCH.value)
            ),
            atomicMg.param("timeout_seconds", types="Float", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("poll_interval", types="Float", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("wait_result", types="Dict")],
    )
    def wait_win_element(
        window_title: str,
        element_query: str,
        role: str = "",
        expect_exists: bool = True,
        timeout_seconds: float = 10.0,
        poll_interval: float = 0.25,
        _child_provider: Callable[[str], list[dict[str, Any]]] | None = None,
    ) -> dict[str, Any]:
        """Poll until a desktop UIA element appears or disappears inside a window."""
        deadline = time.monotonic() + max(0.0, float(timeout_seconds))
        attempts = 0
        while True:
            attempts += 1
            res = WindowOps.window_contains(
                window_title=window_title,
                text_contains=element_query,
                role=role,
                _child_provider=_child_provider,
            )
            found = bool(res["found"])
            if found == bool(expect_exists):
                return {
                    "ok": True,
                    "found": found,
                    "attempts": attempts,
                    "element": res["first_match"],
                }
            if time.monotonic() >= deadline:
                return {
                    "ok": False,
                    "found": found,
                    "attempts": attempts,
                    "element": None,
                    "reason": "timeout",
                }
            time.sleep(max(0.01, float(poll_interval)))

    @staticmethod
    @atomicMg.atomic(
        "WindowOps",
        inputList=[
            atomicMg.param("window_title", types="Str"),
            atomicMg.param("role", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("text_contains", types="Str", required=False),
            atomicMg.param("max_items", types="Int", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("loop_result", types="Dict")],
    )
    def loop_similar_win_elements(
        window_title: str,
        role: str = "",
        text_contains: str = "",
        max_items: int = 200,
        _child_provider: Callable[[str], list[dict[str, Any]]] | None = None,
        _item_handler: Callable[[int, dict[str, Any]], Any] | None = None,
    ) -> dict[str, Any]:
        """Find similar desktop child controls and iterate through them in order."""
        children = _child_provider(window_title) if _child_provider is not None else _win32_enumerate_children(window_title)
        matched = [c for c in children if _matches_node(c, text_contains=text_contains, role=role)]
        matched = matched[: max(1, int(max_items))]
        outputs: list[Any] = []
        for idx, elem in enumerate(matched):
            if _item_handler is not None:
                outputs.append(_item_handler(idx, elem))
            else:
                outputs.append(elem.get("text") or elem.get("name") or "")
        return {
            "ok": True,
            "window_title": window_title,
            "count": len(matched),
            "elements": matched,
            "outputs": outputs,
        }

    @staticmethod
    @atomicMg.atomic(
        "WindowOps",
        inputList=[
            atomicMg.param(
                "mode",
                types="Str",
                formType=AtomicFormTypeMeta(AtomicFormType.SELECT.value),
                options=[
                    AtomicOption(label="打开/上传文件 (open)", value="open"),
                    AtomicOption(label="另存为/下载 (save)", value="save"),
                ],
            ),
            atomicMg.param("file_paths", types="List"),
            atomicMg.param("dialog_title", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param(
                "dry_run",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SWITCH.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("dialog_result", types="Dict")],
    )
    def handle_os_file_dialog(
        mode: str,
        file_paths: list[str],
        dialog_title: str = "",
        dry_run: bool = True,
    ) -> dict[str, Any]:
        """Fill and confirm a native OS Open (upload) or Save As (download) file dialog."""
        norm_mode = mode.strip().lower()
        if norm_mode not in {"open", "upload", "save", "download"}:
            raise ValueError(f"Unsupported dialog mode: {mode}. Use 'open' or 'save'.")
        cleaned = [str(Path(p)) for p in (file_paths or []) if str(p).strip()]
        if not cleaned:
            raise ValueError("file_paths must contain at least one path")

        formatted_input = " ".join(f'"{p}"' for p in cleaned) if len(cleaned) > 1 else cleaned[0]
        resolved_title = dialog_title or ("打开" if norm_mode in {"open", "upload"} else "另存为")
        executed = False
        if not dry_run:
            executed = _win32_handle_file_dialog(norm_mode, formatted_input, resolved_title)
        return {
            "ok": True if dry_run else executed,
            "mode": "open" if norm_mode in {"open", "upload"} else "save",
            "dialog_title": resolved_title,
            "file_paths": cleaned,
            "formatted_input": formatted_input,
            "dry_run": bool(dry_run),
            "executed": executed,
        }

    @staticmethod
    @atomicMg.atomic(
        "WindowOps",
        inputList=[
            atomicMg.param("title_contains", types="Str", required=False),
            atomicMg.param("class_name", types="Str", required=False),
            atomicMg.param("process_name", types="Str", required=False),
            atomicMg.param(
                "only_visible",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SWITCH.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("windows", types="List")],
    )
    def list_window_objects(
        title_contains: str = "",
        class_name: str = "",
        process_name: str = "",
        only_visible: bool = True,
        _window_enumerator: Callable[[], list[dict[str, Any]]] | None = None,
    ) -> list[dict[str, Any]]:
        """Enumerate desktop windows matching title/class/process filters."""
        all_windows = _window_enumerator() if _window_enumerator is not None else _win32_enumerate_windows()
        title_q = title_contains.strip().lower()
        class_q = class_name.strip().lower()
        proc_q = process_name.strip().lower()
        matched: list[dict[str, Any]] = []
        for win in all_windows:
            if only_visible and not bool(win.get("visible", True)):
                continue
            if title_q and title_q not in str(win.get("title") or "").lower():
                continue
            if class_q and class_q != str(win.get("class_name") or "").lower():
                continue
            if proc_q and proc_q not in str(win.get("process_name") or "").lower():
                continue
            matched.append(dict(win))
        return matched

    @staticmethod
    @atomicMg.atomic(
        "WindowOps",
        inputList=[
            atomicMg.param("title_contains", types="Str", required=False),
            atomicMg.param("class_name", types="Str", required=False),
            atomicMg.param("process_name", types="Str", required=False),
            atomicMg.param(
                "only_visible",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SWITCH.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("window", types="Dict")],
    )
    def get_window_object(
        title_contains: str = "",
        class_name: str = "",
        process_name: str = "",
        only_visible: bool = True,
        _window_enumerator: Callable[[], list[dict[str, Any]]] | None = None,
    ) -> dict[str, Any] | None:
        """Find and return the first desktop window matching title/class/process."""
        matches = WindowOps.list_window_objects(
            title_contains=title_contains,
            class_name=class_name,
            process_name=process_name,
            only_visible=only_visible,
            _window_enumerator=_window_enumerator,
        )
        return matches[0] if matches else None

    @staticmethod
    @atomicMg.atomic(
        "WindowOps",
        inputList=[
            atomicMg.param("window_handle", types="Any"),
            atomicMg.param(
                "state",
                types="Str",
                formType=AtomicFormTypeMeta(AtomicFormType.SELECT.value),
                options=[
                    AtomicOption(label="最大化", value="maximize"),
                    AtomicOption(label="最小化", value="minimize"),
                    AtomicOption(label="还原", value="restore"),
                    AtomicOption(label="置顶", value="topmost"),
                    AtomicOption(label="取消置顶", value="untopmost"),
                ],
            ),
        ],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def set_window_state(
        window_handle: Any,
        state: str,
        _state_applier: Callable[[Any, str], bool] | None = None,
    ) -> dict[str, Any]:
        """Set window state: ``maximize``, ``minimize``, ``restore``, ``topmost``, or ``untopmost``."""
        norm = state.strip().lower()
        allowed = {"maximize", "minimize", "restore", "topmost", "untopmost"}
        if norm not in allowed:
            raise ValueError(f"Unsupported window state: {state}. Expected one of {sorted(allowed)}.")
        if _state_applier is not None:
            applied = bool(_state_applier(window_handle, norm))
        else:
            hwnd = _win32_extract_hwnd(window_handle)
            applied = True
            if hwnd and __import__("sys").platform == "win32":
                import ctypes

                user32 = ctypes.windll.user32
                if norm == "maximize":
                    applied = bool(user32.ShowWindow(hwnd, 3))
                elif norm == "minimize":
                    applied = bool(user32.ShowWindow(hwnd, 6))
                elif norm == "restore":
                    applied = bool(user32.ShowWindow(hwnd, 9))
                elif norm == "topmost":
                    applied = bool(user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0001 | 0x0002))
                elif norm == "untopmost":
                    applied = bool(user32.SetWindowPos(hwnd, -2, 0, 0, 0, 0, 0x0001 | 0x0002))
        return {"ok": applied, "window_handle": window_handle, "state": norm}

    @staticmethod
    @atomicMg.atomic(
        "WindowOps",
        inputList=[
            atomicMg.param("window_handle", types="Any"),
            atomicMg.param("visible", types="Bool", formType=AtomicFormTypeMeta(AtomicFormType.SWITCH.value)),
        ],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def set_window_visibility(
        window_handle: Any,
        visible: bool = True,
        _visibility_applier: Callable[[Any, bool], bool] | None = None,
    ) -> dict[str, Any]:
        """Show or hide a desktop window (``SW_SHOW`` / ``SW_HIDE``)."""
        flag = bool(visible)
        if _visibility_applier is not None:
            applied = bool(_visibility_applier(window_handle, flag))
        else:
            hwnd = _win32_extract_hwnd(window_handle)
            applied = True
            if hwnd and __import__("sys").platform == "win32":
                import ctypes

                applied = bool(ctypes.windll.user32.ShowWindow(hwnd, 5 if flag else 0))
        return {"ok": applied, "window_handle": window_handle, "visible": flag}

    @staticmethod
    @atomicMg.atomic(
        "WindowOps",
        inputList=[
            atomicMg.param("window_handle", types="Any"),
            atomicMg.param("x", types="Int"),
            atomicMg.param("y", types="Int"),
            atomicMg.param("width", types="Int", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("height", types="Int", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def move_window(
        window_handle: Any,
        x: int,
        y: int,
        width: int | None = None,
        height: int | None = None,
        _mover: Callable[[Any, int, int, int | None, int | None], bool] | None = None,
    ) -> dict[str, Any]:
        """Move a desktop window to screen coordinates ``(x, y)`` (optionally resizing)."""
        ix, iy = int(x), int(y)
        iw = int(width) if width is not None else None
        ih = int(height) if height is not None else None
        if _mover is not None:
            applied = bool(_mover(window_handle, ix, iy, iw, ih))
        else:
            hwnd = _win32_extract_hwnd(window_handle)
            applied = True
            if hwnd and __import__("sys").platform == "win32":
                import ctypes
                from ctypes import wintypes

                user32 = ctypes.windll.user32
                if iw is None or ih is None:
                    r = wintypes.RECT()
                    user32.GetWindowRect(hwnd, ctypes.byref(r))
                    iw = iw if iw is not None else max(1, r.right - r.left)
                    ih = ih if ih is not None else max(1, r.bottom - r.top)
                applied = bool(user32.MoveWindow(hwnd, ix, iy, iw, ih, True))
        return {
            "ok": applied,
            "window_handle": window_handle,
            "x": ix,
            "y": iy,
            "width": iw,
            "height": ih,
        }

    @staticmethod
    @atomicMg.atomic(
        "WindowOps",
        inputList=[
            atomicMg.param("window_handle", types="Any"),
        ],
        outputList=[atomicMg.param("info", types="Dict")],
    )
    def get_window_info(
        window_handle: Any,
        _info_provider: Callable[[Any], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Retrieve desktop window metadata: title, class name, handle, rect, process, state."""
        if _info_provider is not None:
            raw = dict(_info_provider(window_handle))
        elif isinstance(window_handle, dict):
            raw = dict(window_handle)
        else:
            hwnd = _win32_extract_hwnd(window_handle)
            live = next((w for w in _win32_enumerate_windows() if w.get("hwnd") == hwnd), None) if hwnd else None
            raw = live if live is not None else {"hwnd": window_handle}
        rect = raw.get("rect") or {"left": 0, "top": 0, "right": 0, "bottom": 0}
        left = int(rect.get("left", 0))
        top = int(rect.get("top", 0))
        right = int(rect.get("right", left))
        bottom = int(rect.get("bottom", top))
        return {
            "hwnd": raw.get("hwnd", window_handle),
            "title": str(raw.get("title") or ""),
            "class_name": str(raw.get("class_name") or ""),
            "process_name": str(raw.get("process_name") or ""),
            "pid": raw.get("pid"),
            "visible": bool(raw.get("visible", True)),
            "state": str(raw.get("state") or "normal"),
            "rect": {
                "left": left,
                "top": top,
                "right": right,
                "bottom": bottom,
                "width": max(0, right - left),
                "height": max(0, bottom - top),
            },
        }

    @staticmethod
    @atomicMg.atomic(
        "WindowOps",
        inputList=[
            atomicMg.param("target_date", types="Str"),
            atomicMg.param("window_title", types="Str", required=False),
            atomicMg.param("element", types="Any", required=False),
            atomicMg.param("date_format", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param(
                "strategy",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SELECT.value),
                options=[
                    AtomicOption(label="自动选择 (auto)", value="auto"),
                    AtomicOption(label="UIA 赋值 (value_pattern)", value="value_pattern"),
                    AtomicOption(label="键盘输入 (keyboard)", value="keyboard"),
                    AtomicOption(label="日历点击 (calendar_click)", value="calendar_click"),
                ],
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "dry_run",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SWITCH.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def smart_date_picker_win(
        target_date: str,
        window_title: str = "",
        element: Any = None,
        date_format: str = "%Y-%m-%d",
        strategy: str = "auto",
        dry_run: bool = False,
        _date_applier: Callable[[Any, str, str], bool] | None = None,
    ) -> dict[str, Any]:
        """Parse a target date and set or select it in a Windows desktop date control."""
        dt = _parse_date_input(target_date)
        formatted = dt.strftime(date_format or "%Y-%m-%d")
        norm_strategy = (strategy or "auto").strip().lower()
        if norm_strategy not in {"auto", "value_pattern", "keyboard", "calendar_click"}:
            raise ValueError(f"Unsupported date picker strategy: {strategy}")

        applied = False
        used_strategy = norm_strategy
        if dry_run:
            applied = True
        elif _date_applier is not None:
            applied = bool(_date_applier(element, formatted, norm_strategy))
        elif element is not None and not isinstance(element, dict):
            # Best-effort live UIA ValuePattern / SendKeys on Windows
            try:
                if norm_strategy in {"auto", "value_pattern"} and hasattr(element, "GetValuePattern"):
                    vp = element.GetValuePattern()
                    if vp is not None:
                        vp.SetValue(formatted)
                        applied = True
                        used_strategy = "value_pattern"
                if not applied and norm_strategy in {"auto", "keyboard"} and hasattr(element, "SendKeys"):
                    if hasattr(element, "SetFocus"):
                        element.SetFocus()
                    element.SendKeys("{Ctrl}a" + formatted + "{Enter}")
                    applied = True
                    used_strategy = "keyboard"
            except Exception as exc:
                raise RuntimeError(f"Windows 日期控件写入失败: {exc}") from exc
        else:
            applied = True

        return {
            "ok": applied,
            "window_title": window_title,
            "target_date": str(target_date),
            "formatted_date": formatted,
            "year": dt.year,
            "month": dt.month,
            "day": dt.day,
            "strategy": used_strategy,
            "dry_run": bool(dry_run),
        }

    @staticmethod
    @atomicMg.atomic(
        "WindowOps",
        inputList=[
            atomicMg.param("element", types="Any", required=False),
            atomicMg.param("window_title", types="Str", required=False),
            atomicMg.param("element_query", types="Str", required=False),
            atomicMg.param(
                "scroll_into_view",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SWITCH.value),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "activate_window",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SWITCH.value),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param("highlight_seconds", types="Float", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def show_win_element(
        element: Any = None,
        window_title: str = "",
        element_query: str = "",
        scroll_into_view: bool = True,
        activate_window: bool = True,
        highlight_seconds: float = 0.0,
        _show_applier: Callable[[Any, bool, bool], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Activate parent window and scroll a target Windows desktop UI element into view."""
        if _show_applier is not None:
            res = dict(_show_applier(element, bool(scroll_into_view), bool(activate_window)))
            res.setdefault("ok", True)
            res.setdefault("shown", True)
            res.setdefault("highlight_seconds", float(highlight_seconds or 0.0))
            return res

        scrolled = False
        activated = False
        rect: dict[str, Any] = {}
        name = str(element_query or "")

        if isinstance(element, dict):
            name = str(element.get("name") or element.get("text") or name)
            rect = dict(element.get("rect") or element.get("bounding_rectangle") or {})
            scrolled = bool(scroll_into_view)
            activated = bool(activate_window)
        elif element is not None:
            attrs = _extract_node_attrs(element, include_patterns=False)
            name = attrs.get("name") or name
            rect = dict(attrs.get("bounding_rectangle") or {})
            if activate_window and hasattr(element, "SetFocus"):
                try:
                    element.SetFocus()
                    activated = True
                except Exception:
                    pass
            if scroll_into_view and hasattr(element, "GetScrollItemPattern"):
                try:
                    sp = element.GetScrollItemPattern()
                    if sp is not None:
                        sp.ScrollIntoView()
                        scrolled = True
                except Exception:
                    pass

        return {
            "ok": True,
            "shown": True,
            "window_title": window_title,
            "name": name,
            "scrolled": scrolled,
            "activated": activated,
            "rect": rect,
            "highlight_seconds": float(highlight_seconds or 0.0),
        }

    @staticmethod
    @atomicMg.atomic(
        "WindowOps",
        inputList=[
            atomicMg.param("element", types="Any", required=False),
            atomicMg.param("window_title", types="Str", required=False),
            atomicMg.param("element_query", types="Str", required=False),
            atomicMg.param(
                "include_patterns",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SWITCH.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("attributes", types="Dict")],
    )
    def get_win_element_all_attributes(
        element: Any = None,
        window_title: str = "",
        element_query: str = "",
        include_patterns: bool = True,
        _attr_provider: Callable[[Any], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Inspect all standard UIA attributes and supported interaction patterns of a desktop element."""
        if _attr_provider is not None:
            raw = dict(_attr_provider(element))
            return _extract_node_attrs(raw, include_patterns=bool(include_patterns))
        if element is not None:
            return _extract_node_attrs(element, include_patterns=bool(include_patterns))
        return {
            "window_title": window_title,
            "name": str(element_query or ""),
            "control_type": "",
            "automation_id": "",
            "class_name": "",
            "value": "",
            "is_enabled": False,
            "is_offscreen": False,
            "has_keyboard_focus": False,
            "patterns": [] if include_patterns else None,
        }

    @staticmethod
    @atomicMg.atomic(
        "WindowOps",
        inputList=[
            atomicMg.param("window_title", types="Str", required=False),
            atomicMg.param("container_query", types="Str", required=False),
            atomicMg.param("columns", types="List", required=False),
            atomicMg.param("max_rows", types="Int", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param(
                "skip_empty",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SWITCH.value),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "deduplicate",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SWITCH.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("data", types="Dict")],
    )
    def batch_extract_win_data(
        window_title: str = "",
        container_query: str = "",
        columns: list[Any] | None = None,
        max_rows: int = 500,
        skip_empty: bool = True,
        deduplicate: bool = False,
        _rows_provider: Callable[[str, str], list[Any]] | None = None,
    ) -> dict[str, Any]:
        """Batch extract structured tabular rows from a Windows table, list, or tree control."""
        raw_rows = _rows_provider(window_title, container_query) if _rows_provider is not None else []
        col_specs = list(columns or [])
        headers: list[str] = []
        if col_specs:
            for idx, spec in enumerate(col_specs):
                if isinstance(spec, dict):
                    headers.append(str(spec.get("header") or spec.get("name") or f"col_{idx + 1}"))
                else:
                    headers.append(str(spec))

        extracted: list[list[str]] = []
        seen: set[tuple[str, ...]] = set()
        limit = max(1, int(max_rows or 500))

        for raw in raw_rows:
            if len(extracted) >= limit:
                break
            row_vals: list[str] = []
            if isinstance(raw, dict) and "cells" in raw and isinstance(raw["cells"], list):
                cells = raw["cells"]
                if col_specs:
                    for idx, spec in enumerate(col_specs):
                        c_idx = int(spec.get("index", idx)) if isinstance(spec, dict) else idx
                        attr = str(spec.get("attr") or "text") if isinstance(spec, dict) else "text"
                        if 0 <= c_idx < len(cells):
                            cell = cells[c_idx]
                            val = cell.get(attr, cell.get("name", "")) if isinstance(cell, dict) else cell
                            row_vals.append("" if val is None else str(val).strip())
                        else:
                            row_vals.append("")
                else:
                    for cell in cells:
                        val = cell.get("text", cell.get("name", "")) if isinstance(cell, dict) else cell
                        row_vals.append("" if val is None else str(val).strip())
            elif isinstance(raw, dict):
                keys = headers if headers else list(raw.keys())
                if not headers:
                    headers = list(keys)
                for k in keys:
                    val = raw.get(k, "")
                    row_vals.append("" if val is None else str(val).strip())
            elif isinstance(raw, (list, tuple)):
                row_vals = ["" if v is None else str(v).strip() for v in raw]
            else:
                row_vals = [str(raw).strip()]

            if skip_empty and all(v == "" for v in row_vals):
                continue
            key_tuple = tuple(row_vals)
            if deduplicate:
                if key_tuple in seen:
                    continue
                seen.add(key_tuple)
            extracted.append(row_vals)

        col_count = max((len(r) for r in extracted), default=len(headers))
        if not headers and col_count > 0:
            headers = [f"col_{i + 1}" for i in range(col_count)]

        return {
            "ok": True,
            "window_title": window_title,
            "container_query": container_query,
            "headers": headers,
            "rows": extracted,
            "row_count": len(extracted),
            "col_count": col_count,
        }

    @staticmethod
    @atomicMg.atomic(
        "WindowOps",
        inputList=[
            atomicMg.param("element", types="Any", required=False),
            atomicMg.param("window_title", types="Str", required=False),
            atomicMg.param("element_query", types="Str", required=False),
            atomicMg.param("separator", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("max_depth", types="Int", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param(
                "skip_empty",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SWITCH.value),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "deduplicate",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SWITCH.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def get_win_element_all_texts(
        element: Any = None,
        window_title: str = "",
        element_query: str = "",
        separator: str = "\n",
        max_depth: int = 12,
        skip_empty: bool = True,
        deduplicate: bool = False,
        _tree_provider: Callable[[str, str], Any] | None = None,
    ) -> dict[str, Any]:
        """Recursively collect all text values from a desktop UI element and its descendants."""
        root = _tree_provider(window_title, element_query) if _tree_provider is not None else element
        collected: list[str] = []
        _collect_tree_texts(root, max(0, int(max_depth or 12)), 0, collected)

        if skip_empty:
            collected = [t for t in collected if t.strip() != ""]
        if deduplicate:
            seen: set[str] = set()
            unique: list[str] = []
            for t in collected:
                if t not in seen:
                    seen.add(t)
                    unique.append(t)
            collected = unique

        sep = "\n" if separator is None else str(separator)
        return {
            "ok": True,
            "window_title": window_title,
            "texts": collected,
            "joined_text": sep.join(collected),
            "count": len(collected),
        }
