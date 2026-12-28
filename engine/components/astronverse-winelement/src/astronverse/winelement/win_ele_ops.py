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


def _extract_uia_rect(element: Any) -> dict[str, Any]:
    if isinstance(element, dict):
        return element.get("rect") or element.get("bounding_rectangle") or {}
    br = getattr(element, "BoundingRectangle", None)
    if br is not None:
        return {
            "left": int(getattr(br, "left", 0)),
            "top": int(getattr(br, "top", 0)),
            "right": int(getattr(br, "right", 0)),
            "bottom": int(getattr(br, "bottom", 0)),
        }
    return {}


def _uia_control_to_dict(ctrl: Any) -> dict[str, Any]:
    val = ""
    if hasattr(ctrl, "GetValuePattern"):
        try:
            vp = ctrl.GetValuePattern()
            if vp is not None:
                val = str(vp.Value or "")
        except Exception:
            pass
    checked = None
    if hasattr(ctrl, "GetTogglePattern"):
        try:
            tp = ctrl.GetTogglePattern()
            if tp is not None:
                checked = bool(tp.ToggleState)
        except Exception:
            pass
    return {
        "name": str(getattr(ctrl, "Name", "") or ""),
        "value": val,
        "control_type": str(getattr(ctrl, "ControlTypeName", "") or ""),
        "class_name": str(getattr(ctrl, "ClassName", "") or ""),
        "automation_id": str(getattr(ctrl, "AutomationId", "") or ""),
        "is_enabled": bool(getattr(ctrl, "IsEnabled", True)),
        "is_visible": not bool(getattr(ctrl, "IsOffscreen", False)),
        "checked": checked,
        "rect": _extract_uia_rect(ctrl),
        "_control": ctrl,
    }


def _find_live_uia_control(
    window_title: str = "",
    name: str = "",
    automation_id: str = "",
    control_type: str = "",
    timeout: float = 1.0,
) -> Any | None:
    import sys

    if sys.platform != "win32":
        return None
    try:
        import uiautomation as auto  # type: ignore[import-not-found]
    except ImportError:
        return None

    root = auto.GetRootControl()
    if window_title.strip():
        win = auto.WindowControl(searchDepth=2, SubName=window_title.strip())
        if not win.Exists(maxSearchSeconds=max(0.1, float(timeout))):
            return None
        root = win

    kwargs: dict[str, Any] = {"searchDepth": 8}
    if name.strip():
        kwargs["Name"] = name.strip()
    if automation_id.strip():
        kwargs["AutomationId"] = automation_id.strip()
    if control_type.strip():
        ct = control_type.strip()
        if not ct.endswith("Control"):
            ct = ct + "Control"
        kwargs["ControlTypeName"] = ct

    ctrl = root.Control(**kwargs)
    if ctrl.Exists(maxSearchSeconds=max(0.1, float(timeout))):
        return ctrl
    return None


def _unwrap_uia_control(element: Any) -> Any | None:
    if element is None:
        return None
    if isinstance(element, dict):
        return element.get("_control")
    if hasattr(element, "BoundingRectangle") or hasattr(element, "GetPattern") or hasattr(element, "ControlTypeName"):
        return element
    return None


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
        src_raw = _rect_resolver(source_element) if _rect_resolver else _extract_uia_rect(source_element)
        src_rect = _normalize_rect(src_raw)
        start_x, start_y = src_rect["center_x"], src_rect["center_y"]

        if target_element is not None:
            dst_raw = _rect_resolver(target_element) if _rect_resolver else _extract_uia_rect(target_element)
            dst_rect = _normalize_rect(dst_raw)
            end_x = dst_rect["center_x"] + int(offset_x)
            end_y = dst_rect["center_y"] + int(offset_y)
        else:
            end_x = start_x + int(offset_x)
            end_y = start_y + int(offset_y)

        dur = max(0.0, float(duration_seconds))
        if _drag_executor is not None:
            ok = bool(_drag_executor(start_x, start_y, end_x, end_y, dur))
        elif _unwrap_uia_control(source_element) is not None or not isinstance(source_element, dict):
            import pyautogui  # type: ignore[import-not-found]

            pyautogui.moveTo(start_x, start_y)
            pyautogui.dragTo(end_x, end_y, duration=dur, button="left")
            ok = True
        else:
            ok = True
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
        ctrl = _unwrap_uia_control(element)
        if ctrl is not None:
            if hasattr(ctrl, "GetExpandCollapsePattern"):
                try:
                    ctrl.GetExpandCollapsePattern().Expand()
                except Exception:
                    pass
            items = [c for c in (ctrl.GetChildren() or []) if "ListItem" in str(getattr(c, "ControlTypeName", ""))]
            if not items and hasattr(ctrl, "ListControl"):
                lc = ctrl.ListControl()
                if lc.Exists(0.5):
                    items = list(lc.GetChildren() or [])
            chosen_ctrl = None
            chosen_idx = option_index
            if option_index is not None:
                if not (0 <= option_index < len(items)):
                    raise IndexError(f"option_index {option_index} out of range for {len(items)} options")
                chosen_ctrl = items[option_index]
            else:
                for idx, it in enumerate(items):
                    if str(getattr(it, "Name", "")).strip() == option_text.strip():
                        chosen_ctrl = it
                        chosen_idx = idx
                        break
                if chosen_ctrl is None:
                    raise ValueError(f"Option {option_text!r} not found in combobox options")
            if hasattr(chosen_ctrl, "GetSelectionItemPattern"):
                chosen_ctrl.GetSelectionItemPattern().Select()
            elif hasattr(chosen_ctrl, "Click"):
                chosen_ctrl.Click()
            return {
                "ok": True,
                "selected_text": str(getattr(chosen_ctrl, "Name", option_text)),
                "selected_index": chosen_idx,
            }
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
        ctrl = _unwrap_uia_control(element)
        if _toggler is not None:
            new_state = bool(_toggler(element, norm))
        elif ctrl is not None and hasattr(ctrl, "GetTogglePattern"):
            tp = ctrl.GetTogglePattern()
            cur = bool(tp.ToggleState)
            want = (not cur) if norm == "toggle" else (norm == "check")
            if cur != want:
                tp.Toggle()
            new_state = bool(tp.ToggleState)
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
        ctrl = _unwrap_uia_control(element)
        if _value_setter is not None:
            ok = bool(_value_setter(element, value))
        elif ctrl is not None:
            ok = False
            if hasattr(ctrl, "GetValuePattern"):
                vp = ctrl.GetValuePattern()
                if vp is not None:
                    vp.SetValue(str(value))
                    ok = True
            if not ok and hasattr(ctrl, "SendKeys"):
                if hasattr(ctrl, "SetFocus"):
                    ctrl.SetFocus()
                ctrl.SendKeys("{Ctrl}a" + str(value))
                ok = True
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
        ctrl = _find_live_uia_control(
            window_title=window_title,
            name=name,
            automation_id=automation_id,
            control_type=control_type,
        )
        return _uia_control_to_dict(ctrl) if ctrl is not None else None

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
        ctrl = _unwrap_uia_control(element)
        if ctrl is not None:
            if norm == "parent":
                p = ctrl.GetParentControl()
                return _uia_control_to_dict(p) if p is not None else None
            if norm == "children":
                return [_uia_control_to_dict(c) for c in (ctrl.GetChildren() or [])]
            if norm == "first_child":
                c = ctrl.GetFirstChildControl()
                return _uia_control_to_dict(c) if c is not None else None
            if norm == "last_child":
                c = ctrl.GetLastChildControl()
                return _uia_control_to_dict(c) if c is not None else None
            if norm == "child_at":
                children = ctrl.GetChildren() or []
                idx = int(index)
                return _uia_control_to_dict(children[idx]) if 0 <= idx < len(children) else None
            if norm == "next_sibling":
                s = ctrl.GetNextSiblingControl()
                return _uia_control_to_dict(s) if s is not None else None
            if norm == "prev_sibling":
                s = ctrl.GetPreviousSiblingControl()
                return _uia_control_to_dict(s) if s is not None else None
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
        ctrl = _unwrap_uia_control(element)
        if _inspector is not None:
            raw = dict(_inspector(element))
        elif ctrl is not None and not isinstance(element, dict):
            raw = _uia_control_to_dict(ctrl)
        elif isinstance(element, dict):
            raw = dict(element)
        else:
            raw = {"name": str(element)}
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
        raw = _rect_resolver(element) if _rect_resolver is not None else _extract_uia_rect(element)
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
        ctrl = _unwrap_uia_control(element)
        if _reader is not None:
            raw = dict(_reader(element))
        elif ctrl is not None:
            opts = [str(getattr(c, "Name", "")) for c in (ctrl.GetChildren() or []) if getattr(c, "Name", "")]
            sel = None
            if hasattr(ctrl, "GetValuePattern"):
                try:
                    sel = ctrl.GetValuePattern().Value
                except Exception:
                    pass
            raw = {"options": opts, "selected": sel}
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
        import sys
        import time

        if _uia_text_reader is not None:
            direct = _uia_text_reader()
            if direct is not None:
                return str(direct)
        elif _clipboard_get is None and _trigger_copy is None and sys.platform == "win32":
            try:
                import uiautomation as auto  # type: ignore[import-not-found]

                focused = auto.GetFocusedControl()
                if focused is not None and hasattr(focused, "GetTextPattern"):
                    tp = focused.GetTextPattern()
                    if tp is not None:
                        sels = tp.GetSelection() or []
                        if sels:
                            txt = "".join(str(r.GetText(-1) or "") for r in sels)
                            if txt:
                                return txt
            except Exception:
                pass

        clip_get = _clipboard_get
        clip_set = _clipboard_set
        trig_copy = _trigger_copy
        if clip_get is None and clip_set is None and trig_copy is None:
            try:
                import pyautogui  # type: ignore[import-not-found]
                import pyperclip  # type: ignore[import-not-found]

                clip_get = pyperclip.paste
                clip_set = pyperclip.copy
                mod_key = "command" if sys.platform == "darwin" else "ctrl"

                def _do_copy() -> None:
                    pyautogui.hotkey(mod_key, "c")
                    time.sleep(0.08)

                trig_copy = _do_copy
            except Exception:
                pass

        previous = clip_get() if (restore_clipboard and clip_get is not None) else None
        try:
            if trig_copy is not None:
                trig_copy()
            captured = clip_get() if clip_get is not None else ""
            return str(captured)
        finally:
            if restore_clipboard and previous is not None and clip_set is not None:
                clip_set(previous)
