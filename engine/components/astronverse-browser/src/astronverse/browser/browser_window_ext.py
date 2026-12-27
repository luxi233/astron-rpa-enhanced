"""Browser window visibility control atomics (BrowserWindowExt)."""

from __future__ import annotations

import platform
import subprocess
from typing import Any

from astronverse.actionlib.atomic import atomicMg

_DEFAULT_BROWSER_NAMES = ("chrome", "msedge", "edge", "firefox", "chromium", "safari", "360chrome")


def _os_set_window_visibility(hwnd_or_title: Any, visible: bool) -> bool:
    sys_name = platform.system()
    if sys_name == "Windows":
        import ctypes

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        hwnd = int(hwnd_or_title) if isinstance(hwnd_or_title, int) else 0
        if hwnd:
            user32.ShowWindow(hwnd, 9 if visible else 0)
            return True
        return False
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
            atomicMg.param("_controller", types="Any", required=False),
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
        target = getattr(browser_window, "hwnd", None) or getattr(browser_window, "title", browser_window)
        return _os_set_window_visibility(target, visible=False)

    @staticmethod
    @atomicMg.atomic(
        "BrowserWindowExt",
        inputList=[
            atomicMg.param("browser_window", types="Any"),
            atomicMg.param("_controller", types="Any", required=False),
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
        target = getattr(browser_window, "hwnd", None) or getattr(browser_window, "title", browser_window)
        return _os_set_window_visibility(target, visible=True)

    @staticmethod
    @atomicMg.atomic(
        "BrowserWindowExt",
        inputList=[
            atomicMg.param("browser_types", types="List", required=False),
            atomicMg.param("_controller", types="Any", required=False),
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
