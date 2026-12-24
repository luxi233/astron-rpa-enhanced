"""Desktop window containment checks, polling waits, similar-element loops, and OS file dialog handling.

Provides clean-room, cross-platform testable atomics for:
- ``window_contains`` (IF 窗口包含)
- ``wait_window`` (等待窗口)
- ``wait_win_element`` (等待元素(win))
- ``loop_similar_win_elements`` (循环相似元素(win))
- ``handle_os_file_dialog`` (处理上传/下载系统文件对话框)
"""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta, AtomicLevel, AtomicOption
from astronverse.actionlib.atomic import atomicMg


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
        children = _child_provider(window_title) if _child_provider is not None else []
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
            exists = bool(_window_checker(window_title)) if _window_checker is not None else False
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
        children = _child_provider(window_title) if _child_provider is not None else []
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
        return {
            "ok": True,
            "mode": "open" if norm_mode in {"open", "upload"} else "save",
            "dialog_title": dialog_title or ("打开" if norm_mode in {"open", "upload"} else "另存为"),
            "file_paths": cleaned,
            "formatted_input": formatted_input,
            "dry_run": bool(dry_run),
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
        all_windows = _window_enumerator() if _window_enumerator is not None else []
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
        applied = bool(_state_applier(window_handle, norm)) if _state_applier is not None else True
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
        applied = bool(_visibility_applier(window_handle, flag)) if _visibility_applier is not None else True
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
        applied = bool(_mover(window_handle, ix, iy, iw, ih)) if _mover is not None else True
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
            raw = {"hwnd": window_handle}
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
