"""Extended desktop UI element automation atomics for ``astronverse-winelement``.

Provides clean-room, cross-platform testable atomics for:
- ``drag_element`` (拖拽元素(win))
- ``set_combobox`` (设置下拉框(win))
- ``set_checkbox`` (设置复选框(win))
- ``set_element_value`` (设置元素值(win))
- ``get_element_object`` (获取元素对象(win))
- ``get_relative_element`` (获取关联元素(win))
- ``get_element_info`` (获取元素信息(win))
- ``get_element_rect`` (获取元素位置(win))
- ``get_combobox_options`` (获取下拉框选项(win))
- ``get_selected_text`` (获取选中文本)
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta, AtomicLevel, AtomicOption
from astronverse.actionlib.atomic import atomicMg


def _normalize_rect(raw: dict[str, Any] | None) -> dict[str, int]:
    rect = raw or {}
    left = int(rect.get("left", rect.get("x", 0)))
    top = int(rect.get("top", rect.get("y", 0)))
    right = int(rect.get("right", left + int(rect.get("width", 0))))
    bottom = int(rect.get("bottom", top + int(rect.get("height", 0))))
    width = max(0, right - left)
    height = max(0, bottom - top)
    return {
        "left": left,
        "top": top,
        "right": right,
        "bottom": bottom,
        "width": width,
        "height": height,
        "center_x": left + width // 2,
        "center_y": top + height // 2,
    }


class WinEleOps:
    """Extended desktop UI element operations and data extraction atomics."""

    @staticmethod
    @atomicMg.atomic(
        "WinEleOps",
        inputList=[
            atomicMg.param("source_element", types="Any"),
            atomicMg.param("target_element", types="Any", required=False),
            atomicMg.param("offset_x", types="Int", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("offset_y", types="Int", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("duration_seconds", types="Float", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def drag_element(
        source_element: Any,
        target_element: Any = None,
        offset_x: int = 0,
        offset_y: int = 0,
        duration_seconds: float = 0.3,
        _rect_resolver: Callable[[Any], dict[str, Any]] | None = None,
        _drag_executor: Callable[[int, int, int, int, float], bool] | None = None,
    ) -> dict[str, Any]:
        """Drag a desktop UI element to another element or by ``(offset_x, offset_y)``."""
        src_raw = (
            _rect_resolver(source_element)
            if _rect_resolver
            else (source_element.get("rect") if isinstance(source_element, dict) else {})
        )
        src_rect = _normalize_rect(src_raw)
        start_x, start_y = src_rect["center_x"], src_rect["center_y"]

        if target_element is not None:
            dst_raw = (
                _rect_resolver(target_element)
                if _rect_resolver
                else (target_element.get("rect") if isinstance(target_element, dict) else {})
            )
            dst_rect = _normalize_rect(dst_raw)
            end_x = dst_rect["center_x"] + int(offset_x)
            end_y = dst_rect["center_y"] + int(offset_y)
        else:
            end_x = start_x + int(offset_x)
            end_y = start_y + int(offset_y)

        dur = max(0.0, float(duration_seconds))
        ok = bool(_drag_executor(start_x, start_y, end_x, end_y, dur)) if _drag_executor is not None else True
        return {
            "ok": ok,
            "start": {"x": start_x, "y": start_y},
            "end": {"x": end_x, "y": end_y},
            "duration_seconds": dur,
        }

    @staticmethod
    @atomicMg.atomic(
        "WinEleOps",
        inputList=[
            atomicMg.param("element", types="Any"),
            atomicMg.param("option_text", types="Str", required=False),
            atomicMg.param("option_index", types="Int", required=False),
        ],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def set_combobox(
        element: Any,
        option_text: str = "",
        option_index: int | None = None,
        _selector: Callable[[Any, str, int | None], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Select an item in a desktop ComboBox by text or zero-based index."""
        if not option_text and option_index is None:
            raise ValueError("Either option_text or option_index must be provided")
        if _selector is not None:
            return dict(_selector(element, option_text, option_index))
        options = list(element.get("options", [])) if isinstance(element, dict) else []
        chosen = option_text
        chosen_idx = option_index
        if option_index is not None:
            if not (0 <= option_index < len(options)):
                raise IndexError(f"option_index {option_index} out of range for {len(options)} options")
            chosen = str(options[option_index])
        elif options:
            if option_text not in options:
                raise ValueError(f"Option {option_text!r} not found in combobox options")
            chosen_idx = options.index(option_text)
        if isinstance(element, dict):
            element["selected"] = chosen
        return {"ok": True, "selected_text": chosen, "selected_index": chosen_idx}

    @staticmethod
    @atomicMg.atomic(
        "WinEleOps",
        inputList=[
            atomicMg.param("element", types="Any"),
            atomicMg.param(
                "action",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SELECT.value),
                options=[
                    AtomicOption(label="勾选 (check)", value="check"),
                    AtomicOption(label="取消勾选 (uncheck)", value="uncheck"),
                    AtomicOption(label="切换 (toggle)", value="toggle"),
                ],
            ),
        ],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def set_checkbox(
        element: Any,
        action: str = "check",
        _toggler: Callable[[Any, str], bool] | None = None,
    ) -> dict[str, Any]:
        """Set desktop CheckBox state: ``check``, ``uncheck``, or ``toggle``."""
        norm = action.strip().lower()
        if norm not in {"check", "uncheck", "toggle"}:
            raise ValueError(f"Unsupported checkbox action: {action}. Use 'check', 'uncheck', or 'toggle'.")
        if _toggler is not None:
            new_state = bool(_toggler(element, norm))
        else:
            current = bool(element.get("checked", False)) if isinstance(element, dict) else False
            new_state = (not current) if norm == "toggle" else (norm == "check")
            if isinstance(element, dict):
                element["checked"] = new_state
        return {"ok": True, "action": norm, "checked": new_state}

    @staticmethod
    @atomicMg.atomic(
        "WinEleOps",
        inputList=[
            atomicMg.param("element", types="Any"),
            atomicMg.param("value", types="Str"),
        ],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def set_element_value(
        element: Any,
        value: str,
        _value_setter: Callable[[Any, str], bool] | None = None,
    ) -> dict[str, Any]:
        """Set a desktop UI element's value directly (e.g. via UIA ``ValuePattern``)."""
        if _value_setter is not None:
            ok = bool(_value_setter(element, value))
        else:
            if isinstance(element, dict):
                element["value"] = value
            ok = True
        return {"ok": ok, "value": value}

    @staticmethod
    @atomicMg.atomic(
        "WinEleOps",
        inputList=[
            atomicMg.param("window_title", types="Str", required=False),
            atomicMg.param("name", types="Str", required=False),
            atomicMg.param("automation_id", types="Str", required=False),
            atomicMg.param("control_type", types="Str", required=False),
        ],
        outputList=[atomicMg.param("element", types="Dict")],
    )
    def get_element_object(
        window_title: str = "",
        name: str = "",
        automation_id: str = "",
        control_type: str = "",
        _finder: Callable[[str, str, str, str], dict[str, Any] | None] | None = None,
    ) -> dict[str, Any] | None:
        """Locate and return a desktop UI element object handle matching selector criteria."""
        if _finder is not None:
            found = _finder(window_title, name, automation_id, control_type)
            return dict(found) if found is not None else None
        return None

    @staticmethod
    @atomicMg.atomic(
        "WinEleOps",
        inputList=[
            atomicMg.param("element", types="Any"),
            atomicMg.param(
                "relation",
                types="Str",
                formType=AtomicFormTypeMeta(AtomicFormType.SELECT.value),
                options=[
                    AtomicOption(label="父元素", value="parent"),
                    AtomicOption(label="子元素列表", value="children"),
                    AtomicOption(label="首个子元素", value="first_child"),
                    AtomicOption(label="末尾子元素", value="last_child"),
                    AtomicOption(label="下一个兄弟元素", value="next_sibling"),
                    AtomicOption(label="上一个兄弟元素", value="prev_sibling"),
                ],
            ),
            atomicMg.param("index", types="Int", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("relative", types="Any")],
    )
    def get_relative_element(
        element: Any,
        relation: str,
        index: int = 0,
        _navigator: Callable[[Any, str, int], Any] | None = None,
    ) -> Any:
        """Get a related desktop element (parent, children, first/last child, or sibling)."""
        norm = relation.strip().lower()
        allowed = {"parent", "children", "first_child", "last_child", "next_sibling", "prev_sibling", "child_at"}
        if norm not in allowed:
            raise ValueError(f"Unsupported relation: {relation}. Expected one of {sorted(allowed)}.")
        if _navigator is not None:
            return _navigator(element, norm, int(index))
        if not isinstance(element, dict):
            return None
        if norm == "parent":
            return element.get("parent")
        if norm == "children":
            return list(element.get("children", []))
        if norm == "first_child":
            children = element.get("children") or []
            return children[0] if children else None
        if norm == "last_child":
            children = element.get("children") or []
            return children[-1] if children else None
        if norm == "child_at":
            children = element.get("children") or []
            idx = int(index)
            return children[idx] if 0 <= idx < len(children) else None
        return element.get(norm)

    @staticmethod
    @atomicMg.atomic(
        "WinEleOps",
        inputList=[
            atomicMg.param("element", types="Any"),
            atomicMg.param("attribute", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("info", types="Dict")],
    )
    def get_element_info(
        element: Any,
        attribute: str = "",
        _inspector: Callable[[Any], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Inspect full UIA attributes of a desktop element (name, value, class, id, state, rect)."""
        raw = (
            dict(_inspector(element))
            if _inspector is not None
            else (dict(element) if isinstance(element, dict) else {"name": str(element)})
        )
        info = {
            "name": str(raw.get("name") or ""),
            "value": str(raw.get("value") or ""),
            "control_type": str(raw.get("control_type") or ""),
            "class_name": str(raw.get("class_name") or ""),
            "automation_id": str(raw.get("automation_id") or ""),
            "is_enabled": bool(raw.get("is_enabled", True)),
            "is_visible": bool(raw.get("is_visible", True)),
            "is_checked": raw.get("checked", raw.get("is_checked")),
            "rect": _normalize_rect(raw.get("rect")),
        }
        if attribute.strip():
            key = attribute.strip()
            return {"attribute": key, "value": info.get(key, raw.get(key))}
        return info

    @staticmethod
    @atomicMg.atomic(
        "WinEleOps",
        inputList=[
            atomicMg.param("element", types="Any"),
        ],
        outputList=[atomicMg.param("rect", types="Dict")],
    )
    def get_element_rect(
        element: Any,
        _rect_resolver: Callable[[Any], dict[str, Any]] | None = None,
    ) -> dict[str, int]:
        """Get bounding box and center coordinates of a desktop UI element."""
        raw = (
            _rect_resolver(element)
            if _rect_resolver is not None
            else (element.get("rect") if isinstance(element, dict) else {})
        )
        return _normalize_rect(raw)

    @staticmethod
    @atomicMg.atomic(
        "WinEleOps",
        inputList=[
            atomicMg.param("element", types="Any"),
        ],
        outputList=[atomicMg.param("options_info", types="Dict")],
    )
    def get_combobox_options(
        element: Any,
        _reader: Callable[[Any], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Read all available options and current selection of a desktop ComboBox."""
        if _reader is not None:
            raw = dict(_reader(element))
        elif isinstance(element, dict):
            raw = element
        else:
            raw = {}
        options = [str(o) for o in (raw.get("options") or [])]
        selected = raw.get("selected")
        return {
            "options": options,
            "count": len(options),
            "selected": str(selected) if selected is not None else None,
        }

    @staticmethod
    @atomicMg.atomic(
        "WinEleOps",
        inputList=[
            atomicMg.param(
                "restore_clipboard",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SWITCH.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("selected_text", types="Str")],
    )
    def get_selected_text(
        restore_clipboard: bool = True,
        _uia_text_reader: Callable[[], str | None] | None = None,
        _clipboard_get: Callable[[], str] | None = None,
        _clipboard_set: Callable[[str], None] | None = None,
        _trigger_copy: Callable[[], None] | None = None,
    ) -> str:
        """Read currently highlighted text in the active desktop app while preserving clipboard contents."""
        if _uia_text_reader is not None:
            direct = _uia_text_reader()
            if direct is not None:
                return str(direct)

        previous = _clipboard_get() if (restore_clipboard and _clipboard_get is not None) else None
        try:
            if _trigger_copy is not None:
                _trigger_copy()
            captured = _clipboard_get() if _clipboard_get is not None else ""
            return str(captured)
        finally:
            if restore_clipboard and previous is not None and _clipboard_set is not None:
                _clipboard_set(previous)
