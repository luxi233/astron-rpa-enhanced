"""Browser window visibility control atomics (BrowserWindowExt)."""

from __future__ import annotations

import platform
import subprocess
from typing import Any

from astronverse.actionlib.atomic import atomicMg

_DEFAULT_BROWSER_NAMES = ("chrome", "msedge", "edge", "firefox", "chromium", "safari", "360chrome")


def _win_find_browser_hwnds(target: Any) -> list[int]:
    """Resolve one or more Win32 HWNDs from an int handle, title substring, or process/browser name."""
    import ctypes
    from ctypes import wintypes

    if isinstance(target, int) and target > 0:
        return [target]

    user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    query = str(target or "").strip().lower()
    if not query:
        return []

    matched: list[int] = []
    enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _callback(hwnd: int, _lparam: int) -> bool:
        length = user32.GetWindowTextLengthW(hwnd)
        title = ""
        if length > 0:
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.lower()
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        proc_name = ""
        if pid.value:
            hproc = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
            if hproc:
                try:
                    pbuf = ctypes.create_unicode_buffer(512)
                    psize = wintypes.DWORD(512)
                    if kernel32.QueryFullProcessImageNameW(hproc, 0, pbuf, ctypes.byref(psize)):
                        proc_name = pbuf.value.rsplit("\\", 1)[-1].lower()
                finally:
                    kernel32.CloseHandle(hproc)
        if (title and query in title) or (proc_name and query in proc_name):
            matched.append(int(hwnd))
        return True

    user32.EnumWindows(enum_proc(_callback), 0)
    return matched


def _resolve_browser_target(browser_window: Any) -> Any:
    if browser_window is None:
        return ""
    hwnd = getattr(browser_window, "hwnd", None)
    if hwnd:
        return hwnd
    ctrl = getattr(browser_window, "browser_control", None)
    if ctrl is not None:
        ctrl_hwnd = getattr(ctrl, "NativeWindowHandle", None) or getattr(ctrl, "hwnd", None)
        if ctrl_hwnd:
            return int(ctrl_hwnd)
    btype = getattr(browser_window, "browser_type", None)
    if btype is not None:
        bval = str(getattr(btype, "value", btype)).lower()
        if "edge" in bval:
            return "msedge"
        if "firefox" in bval:
            return "firefox"
        if "360" in bval:
            return "360chrome"
        return "chrome"
    return getattr(browser_window, "title", browser_window)


def _os_set_window_visibility(hwnd_or_title: Any, visible: bool) -> bool:
    sys_name = platform.system()
    if sys_name == "Windows":
        import ctypes

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        hwnds = _win_find_browser_hwnds(hwnd_or_title)
        if not hwnds:
            return False
        cmd = 9 if visible else 0  # SW_RESTORE / SW_HIDE
        for hwnd in hwnds:
            user32.ShowWindow(hwnd, cmd)
        return True
    if sys_name == "Darwin":
        app_name = str(hwnd_or_title or "Google Chrome")
        flag = "true" if visible else "false"
        script = f'tell application "System Events" to set visible of process "{app_name}" to {flag}'
        res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, check=False)
        return res.returncode == 0
    # Linux (X11 / 信创 xdotool fallback)
    action = "windowmap" if visible else "windowunmap"
    res = subprocess.run(["xdotool", action, str(hwnd_or_title)], capture_output=True, text=True, check=False)
    return res.returncode == 0


class BrowserWindowExt:
    """Hide and restore browser windows (single target or all browser processes)."""

    @staticmethod
    @atomicMg.atomic(
        "BrowserWindowExt",
        inputList=[
            atomicMg.param("browser_window", types="Any"),
        ],
        outputList=[atomicMg.param("hidden", types="Bool")],
    )
    def hide_browser_window(browser_window: Any, _controller: Any = None) -> bool:
        """Hide a specific browser window by handle, browser object, or title."""
        if _controller is not None:
            return bool(_controller.hide_window(browser_window))
        if hasattr(browser_window, "hide"):
            browser_window.hide()
            return True
        target = _resolve_browser_target(browser_window)
        return _os_set_window_visibility(target, visible=False)

    @staticmethod
    @atomicMg.atomic(
        "BrowserWindowExt",
        inputList=[
            atomicMg.param("browser_window", types="Any"),
        ],
        outputList=[atomicMg.param("shown", types="Bool")],
    )
    def show_browser_window(browser_window: Any, _controller: Any = None) -> bool:
        """Restore and show a previously hidden browser window."""
        if _controller is not None:
            return bool(_controller.show_window(browser_window))
        if hasattr(browser_window, "show"):
            browser_window.show()
            return True
        target = _resolve_browser_target(browser_window)
        return _os_set_window_visibility(target, visible=True)

    @staticmethod
    @atomicMg.atomic(
        "BrowserWindowExt",
        inputList=[
            atomicMg.param("browser_types", types="List", required=False),
        ],
        outputList=[atomicMg.param("hidden_count", types="Int")],
    )
    def hide_all_browsers(
        browser_types: list[str] | None = None,
        _controller: Any = None,
    ) -> int:
        """Hide all open windows matching the specified (or default) browser types."""
        targets = [str(b) for b in (browser_types or list(_DEFAULT_BROWSER_NAMES))]
        if _controller is not None:
            return int(_controller.hide_all(targets))
        count = 0
        for name in targets:
            if _os_set_window_visibility(name, visible=False):
                count += 1
        return count
