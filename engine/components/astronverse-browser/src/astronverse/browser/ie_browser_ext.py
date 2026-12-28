"""Enterprise legacy IE / Edge IE Mode COM automation extension (clean-room)."""

from __future__ import annotations

import sys
import time
from typing import Any

from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta, AtomicLevel
from astronverse.actionlib.atomic import atomicMg

_IE_SESSIONS: dict[str, Any] = {}


def _require_win32_com():
    if sys.platform != "win32":
        raise RuntimeError("IE / Edge IE Mode COM automation requires Windows (win32com.client)")
    import win32com.client  # type: ignore[import-not-found]

    return win32com.client


def _resolve_ie_element(doc: Any, selector: str, by: str = "css") -> Any:
    mode = (by or "css").lower()
    if mode == "id":
        return doc.getElementById(selector)
    if mode == "name":
        nodes = doc.getElementsByName(selector)
        return nodes[0] if nodes and len(nodes) > 0 else None
    if mode == "tag":
        nodes = doc.getElementsByTagName(selector)
        return nodes[0] if nodes and len(nodes) > 0 else None
    if hasattr(doc, "querySelector"):
        return doc.querySelector(selector)
    return doc.getElementById(selector)


class IeBrowserExt:
    """Enterprise legacy Internet Explorer & Edge IE Mode automation via Windows COM."""

    @staticmethod
    @atomicMg.atomic(
        "IeBrowserExt",
        inputList=[
            atomicMg.param("url", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)),
            atomicMg.param("visible", types="Bool", required=False, level=AtomicLevel.NORMAL),
            atomicMg.param("timeout_seconds", types="Int", required=False, level=AtomicLevel.ADVANCED),
        ],
        outputList=[atomicMg.param("ie_session", types="Dict")],
    )
    def ie_open_url(url: str, visible: bool = True, timeout_seconds: int = 30) -> dict[str, Any]:
        """Launch Internet Explorer via COM and navigate to the target URL."""
        if not url or not str(url).strip():
            raise ValueError("url must not be empty")
        win32com_client = _require_win32_com()
        ie = win32com_client.Dispatch("InternetExplorer.Application")
        ie.Visible = bool(visible)
        ie.Navigate(url.strip())
        deadline = time.monotonic() + max(1, int(timeout_seconds))
        while (getattr(ie, "Busy", False) or getattr(ie, "ReadyState", 4) != 4) and time.monotonic() < deadline:
            time.sleep(0.15)
        sid = f"ie_{int(time.time() * 1000)}_{len(_IE_SESSIONS) + 1}"
        _IE_SESSIONS[sid] = ie
        return {
            "session_id": sid,
            "url": str(getattr(ie, "LocationURL", url)),
            "title": str(getattr(ie, "LocationName", "")),
            "hwnd": int(getattr(ie, "HWND", 0)),
        }

    @staticmethod
    @atomicMg.atomic(
        "IeBrowserExt",
        inputList=[
            atomicMg.param("title_or_url_contains", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)),
        ],
        outputList=[atomicMg.param("ie_session", types="Dict")],
    )
    def ie_attach_window(title_or_url_contains: str) -> dict[str, Any]:
        """Attach to an existing IE / Edge IE Mode window by title or URL substring."""
        needle = (title_or_url_contains or "").strip().lower()
        win32com_client = _require_win32_com()
        shell = win32com_client.Dispatch("Shell.Application")
        for win in shell.Windows():
            name = str(getattr(win, "Name", ""))
            if "internet explorer" not in name.lower():
                continue
            loc_url = str(getattr(win, "LocationURL", ""))
            loc_name = str(getattr(win, "LocationName", ""))
            if not needle or needle in loc_url.lower() or needle in loc_name.lower():
                sid = f"ie_{int(time.time() * 1000)}_{len(_IE_SESSIONS) + 1}"
                _IE_SESSIONS[sid] = win
                return {
                    "session_id": sid,
                    "url": loc_url,
                    "title": loc_name,
                    "hwnd": int(getattr(win, "HWND", 0)),
                }
        raise LookupError(f"No IE window matching '{title_or_url_contains}' found")

    @staticmethod
    @atomicMg.atomic(
        "IeBrowserExt",
        inputList=[
            atomicMg.param("session_id", types="Str"),
            atomicMg.param("selector", types="Str"),
            atomicMg.param("by", types="Str", required=False),
        ],
        outputList=[atomicMg.param("clicked", types="Bool")],
    )
    def ie_click_element(session_id: str, selector: str, by: str = "css") -> bool:
        """Click an element in an attached IE document by CSS/ID/name/tag."""
        ie = _IE_SESSIONS.get(session_id)
        if ie is None:
            raise KeyError(f"IE session not found: {session_id}")
        el = _resolve_ie_element(ie.Document, selector, by=by)
        if el is None:
            raise LookupError(f"IE element not found: {by}={selector}")
        el.click()
        return True

    @staticmethod
    @atomicMg.atomic(
        "IeBrowserExt",
        inputList=[
            atomicMg.param("session_id", types="Str"),
            atomicMg.param("selector", types="Str"),
            atomicMg.param("text", types="Str"),
            atomicMg.param("by", types="Str", required=False),
        ],
        outputList=[atomicMg.param("updated", types="Bool")],
    )
    def ie_input_text(session_id: str, selector: str, text: str, by: str = "css") -> bool:
        """Set text value on an IE input/textarea element and trigger change event."""
        ie = _IE_SESSIONS.get(session_id)
        if ie is None:
            raise KeyError(f"IE session not found: {session_id}")
        el = _resolve_ie_element(ie.Document, selector, by=by)
        if el is None:
            raise LookupError(f"IE element not found: {by}={selector}")
        el.value = str(text)
        try:
            el.fireEvent("onchange")
        except Exception:
            pass
        return True

    @staticmethod
    @atomicMg.atomic(
        "IeBrowserExt",
        inputList=[
            atomicMg.param("session_id", types="Str"),
            atomicMg.param("selector", types="Str"),
            atomicMg.param("by", types="Str", required=False),
        ],
        outputList=[atomicMg.param("text", types="Str")],
    )
    def ie_get_element_text(session_id: str, selector: str, by: str = "css") -> str:
        """Read innerText/value from an element in an attached IE document."""
        ie = _IE_SESSIONS.get(session_id)
        if ie is None:
            raise KeyError(f"IE session not found: {session_id}")
        el = _resolve_ie_element(ie.Document, selector, by=by)
        if el is None:
            raise LookupError(f"IE element not found: {by}={selector}")
        return str(getattr(el, "innerText", None) or getattr(el, "value", "") or "")

    @staticmethod
    @atomicMg.atomic(
        "IeBrowserExt",
        inputList=[
            atomicMg.param("session_id", types="Str"),
            atomicMg.param("script", types="Str"),
        ],
        outputList=[atomicMg.param("result", types="Any")],
    )
    def ie_execute_script(session_id: str, script: str) -> Any:
        """Execute JavaScript inside an attached IE document via parentWindow.execScript/eval."""
        ie = _IE_SESSIONS.get(session_id)
        if ie is None:
            raise KeyError(f"IE session not found: {session_id}")
        win = ie.Document.parentWindow
        if hasattr(win, "eval"):
            return win.eval(script)
        win.execScript(script, "JavaScript")
        return True

    @staticmethod
    @atomicMg.atomic(
        "IeBrowserExt",
        inputList=[atomicMg.param("session_id", types="Str")],
        outputList=[atomicMg.param("closed", types="Bool")],
    )
    def ie_close_window(session_id: str) -> bool:
        """Close and release an attached IE COM window."""
        ie = _IE_SESSIONS.pop(session_id, None)
        if ie is None:
            return False
        try:
            ie.Quit()
        except Exception:
            pass
        return True
