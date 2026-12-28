"""Native OS-level input recording hooks and window lifecycle event monitor.

- Windows: pure ctypes Win32 SetWindowsHookExW (WH_MOUSE_LL / WH_KEYBOARD_LL) and
  SetWinEventHook (EVENT_SYSTEM_FOREGROUND / EVENT_OBJECT_NAMECHANGE).
- macOS: Quartz CGEventTapCreate (input) and AppKit/osascript frontmost window observer.
- Linux: xdotool/xprop active window observer.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)


def _query_active_window_info() -> tuple[str, str]:
    """Return ``(window_title, process_name)`` for the current OS foreground window."""
    if sys.platform == "win32":
        try:
            import ctypes
            import ctypes.wintypes as wt

            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            hwnd = user32.GetForegroundWindow()
            if not hwnd:
                return "", ""
            tbuf = ctypes.create_unicode_buffer(512)
            user32.GetWindowTextW(hwnd, tbuf, 512)
            pid = wt.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            proc_name = ""
            if pid.value:
                PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
                hproc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
                if hproc:
                    try:
                        pbuf = ctypes.create_unicode_buffer(512)
                        size = wt.DWORD(512)
                        if kernel32.QueryFullProcessImageNameW(hproc, 0, pbuf, ctypes.byref(size)):
                            proc_name = pbuf.value.rsplit("\\", 1)[-1]
                    finally:
                        kernel32.CloseHandle(hproc)
            return tbuf.value, proc_name
        except Exception:
            return "", ""

    if sys.platform == "darwin":
        try:
            script = (
                'tell application "System Events"\n'
                "  set frontApp to first application process whose frontmost is true\n"
                "  set appName to name of frontApp\n"
                "  set winTitle to \"\"\n"
                "  try\n"
                "    set winTitle to name of front window of frontApp\n"
                "  end try\n"
                '  return appName & "\t" & winTitle\n'
                "end tell"
            )
            proc = subprocess.run(
                ["osascript", "-e", script],
                capture_output=True,
                text=True,
                timeout=1.5,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                parts = proc.stdout.strip().split("\t", 1)
                app_name = parts[0].strip()
                win_title = parts[1].strip() if len(parts) > 1 else app_name
                return win_title, app_name
        except Exception:
            pass
        return "", ""

    # Linux X11 fallback via xdotool
    xdotool = shutil.which("xdotool")
    if xdotool:
        try:
            wid = subprocess.run([xdotool, "getactivewindow"], capture_output=True, text=True, timeout=1.0, check=False).stdout.strip()
            if wid:
                title = subprocess.run([xdotool, "getwindowname", wid], capture_output=True, text=True, timeout=1.0, check=False).stdout.strip()
                cls = subprocess.run([xdotool, "getwindowclassname", wid], capture_output=True, text=True, timeout=1.0, check=False).stdout.strip()
                return title, cls
        except Exception:
            pass
    return "", ""


class NativeInputHookListener:
    """Native OS low-level mouse/keyboard capture hook feeding recorded desktop events."""

    def __init__(self, on_event: Callable[[dict[str, Any]], Any]) -> None:
        self._on_event = on_event
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._win_thread_id: int = 0
        self._backend: str = "inactive"
        self._error: str = ""

    @property
    def active(self) -> bool:
        return bool(self._thread is not None and self._thread.is_alive())

    def status(self) -> dict[str, Any]:
        return {
            "active": self.active,
            "platform": sys.platform,
            "backend": self._backend,
            "error": self._error,
        }

    def start(self) -> dict[str, Any]:
        if self.active:
            return self.status()
        self._stop_event.clear()
        self._error = ""

        if sys.platform == "win32":
            self._backend = "win32_setwindowshookex"
            self._thread = threading.Thread(target=self._run_win32_hooks, name="astron-win32-input-hook", daemon=True)
            self._thread.start()
            return self.status()

        if sys.platform == "darwin":
            try:
                import Quartz  # type: ignore[import-not-found]  # noqa: F401

                self._backend = "macos_quartz_event_tap"
                self._thread = threading.Thread(target=self._run_macos_quartz_tap, name="astron-macos-input-hook", daemon=True)
                self._thread.start()
                return self.status()
            except ImportError:
                self._backend = "unavailable"
                self._error = "macOS Quartz (pyobjc-framework-Quartz) is not installed; use CDP web recorder or install pyobjc-framework-Quartz."
                return self.status()

        self._backend = "unavailable"
        self._error = f"Native global input hooks are not available on platform '{sys.platform}'."
        return self.status()

    def stop(self) -> dict[str, Any]:
        self._stop_event.set()
        if sys.platform == "win32" and self._win_thread_id:
            try:
                import ctypes

                WM_QUIT = 0x0012
                ctypes.windll.user32.PostThreadMessageW(self._win_thread_id, WM_QUIT, 0, 0)
            except Exception:
                pass
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        return self.status()

    def _run_win32_hooks(self) -> None:
        import ctypes
        import ctypes.wintypes as wt

        WH_KEYBOARD_LL = 13
        WH_MOUSE_LL = 14
        WM_LBUTTONDOWN = 0x0201
        WM_RBUTTONDOWN = 0x0204
        WM_KEYDOWN = 0x0100

        class MSLLHOOKSTRUCT(ctypes.Structure):
            _fields_ = [
                ("pt", wt.POINT),
                ("mouseData", wt.DWORD),
                ("flags", wt.DWORD),
                ("time", wt.DWORD),
                ("dwExtraInfo", ctypes.c_void_p),
            ]

        class KBDLLHOOKSTRUCT(ctypes.Structure):
            _fields_ = [
                ("vkCode", wt.DWORD),
                ("scanCode", wt.DWORD),
                ("flags", wt.DWORD),
                ("time", wt.DWORD),
                ("dwExtraInfo", ctypes.c_void_p),
            ]

        HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_int, wt.WPARAM, wt.LPARAM)
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._win_thread_id = kernel32.GetCurrentThreadId()

        def _mouse_proc(n_code: int, w_param: int, l_param: int) -> int:
            if n_code >= 0 and w_param in (WM_LBUTTONDOWN, WM_RBUTTONDOWN):
                info = ctypes.cast(l_param, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                title, _proc = _query_active_window_info()
                try:
                    self._on_event(
                        {
                            "target": "desktop",
                            "action": "click" if w_param == WM_LBUTTONDOWN else "right_click",
                            "x": int(info.pt.x),
                            "y": int(info.pt.y),
                            "window_title": title,
                        }
                    )
                except Exception:
                    pass
            return user32.CallNextHookEx(0, n_code, w_param, l_param)

        def _kbd_proc(n_code: int, w_param: int, l_param: int) -> int:
            if n_code >= 0 and w_param == WM_KEYDOWN:
                info = ctypes.cast(l_param, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                title, _proc = _query_active_window_info()
                try:
                    self._on_event(
                        {
                            "target": "desktop",
                            "action": "hotkey",
                            "value": f"VK_{int(info.vkCode)}",
                            "window_title": title,
                        }
                    )
                except Exception:
                    pass
            return user32.CallNextHookEx(0, n_code, w_param, l_param)

        m_cb = HOOKPROC(_mouse_proc)
        k_cb = HOOKPROC(_kbd_proc)
        h_mod = kernel32.GetModuleHandleW(None)
        h_mouse = user32.SetWindowsHookExW(WH_MOUSE_LL, m_cb, h_mod, 0)
        h_kbd = user32.SetWindowsHookExW(WH_KEYBOARD_LL, k_cb, h_mod, 0)
        if not h_mouse and not h_kbd:
            self._error = "SetWindowsHookExW failed (insufficient privilege or desktop isolation)"
            return
        try:
            msg = wt.MSG()
            while not self._stop_event.is_set():
                ret = user32.GetMessageW(ctypes.byref(msg), 0, 0, 0)
                if ret <= 0:
                    break
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            if h_mouse:
                user32.UnhookWindowsHookEx(h_mouse)
            if h_kbd:
                user32.UnhookWindowsHookEx(h_kbd)

    def _run_macos_quartz_tap(self) -> None:
        try:
            import Quartz  # type: ignore[import-not-found]

            mask = (1 << Quartz.kCGEventLeftMouseDown) | (1 << Quartz.kCGEventKeyDown)

            def _tap_cb(_proxy: Any, etype: int, event: Any, _refcon: Any) -> Any:
                try:
                    title, _proc = _query_active_window_info()
                    if etype == Quartz.kCGEventLeftMouseDown:
                        loc = Quartz.CGEventGetLocation(event)
                        self._on_event(
                            {
                                "target": "desktop",
                                "action": "click",
                                "x": int(loc.x),
                                "y": int(loc.y),
                                "window_title": title,
                            }
                        )
                    elif etype == Quartz.kCGEventKeyDown:
                        kc = int(Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode))
                        self._on_event(
                            {
                                "target": "desktop",
                                "action": "hotkey",
                                "value": f"KC_{kc}",
                                "window_title": title,
                            }
                        )
                except Exception:
                    pass
                return event

            tap = Quartz.CGEventTapCreate(
                Quartz.kCGSessionEventTap,
                Quartz.kCGHeadInsertEventTap,
                Quartz.kCGEventTapOptionListenOnly,
                mask,
                _tap_cb,
                None,
            )
            if not tap:
                self._error = "CGEventTapCreate returned None (grant Accessibility permission in macOS System Settings)"
                return
            source = Quartz.CFMachPortCreateRunLoopSource(None, tap, 0)
            loop = Quartz.CFRunLoopGetCurrent()
            Quartz.CFRunLoopAddSource(loop, source, Quartz.kCFRunLoopCommonModes)
            Quartz.CGEventTapEnable(tap, True)
            while not self._stop_event.is_set():
                Quartz.CFRunLoopRunInMode(Quartz.kCFRunLoopDefaultMode, 0.2, False)
            Quartz.CGEventTapEnable(tap, False)
        except Exception as exc:
            self._error = str(exc)


class NativeWindowEventMonitor:
    """Background OS window lifecycle monitor (foreground_changed / title_changed / window_created)."""

    def __init__(
        self,
        on_window_event: Callable[[str, str, str], Any],
        poll_interval_seconds: float = 0.8,
        window_probe: Callable[[], tuple[str, str]] | None = None,
    ) -> None:
        self._on_window_event = on_window_event
        self.poll_interval_seconds = max(0.1, float(poll_interval_seconds))
        self._window_probe = window_probe if window_probe is not None else _query_active_window_info
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._win_thread_id: int = 0
        self._last_title = ""
        self._last_proc = ""
        self._events_emitted = 0

    @property
    def running(self) -> bool:
        return bool(self._thread is not None and self._thread.is_alive())

    def poll_once(self) -> list[dict[str, str]]:
        """Inspect active window once and emit any foreground_changed / title_changed transitions."""
        title, proc = self._window_probe()
        emitted: list[dict[str, str]] = []
        if not title and not proc:
            return emitted
        if proc != self._last_proc:
            ev_type = "foreground_changed"
            self._last_proc = proc
            self._last_title = title
            self._events_emitted += 1
            self._on_window_event(ev_type, title, proc)
            emitted.append({"event_type": ev_type, "window_title": title, "process_name": proc})
        elif title != self._last_title:
            ev_type = "title_changed"
            self._last_title = title
            self._events_emitted += 1
            self._on_window_event(ev_type, title, proc)
            emitted.append({"event_type": ev_type, "window_title": title, "process_name": proc})
        return emitted

    def start(self) -> dict[str, Any]:
        if self.running:
            return self.status()
        self._stop_event.clear()
        if sys.platform == "win32" and self._window_probe is _query_active_window_info:
            self._thread = threading.Thread(target=self._run_win32_winevent_hook, name="astron-win-events", daemon=True)
        else:
            self._thread = threading.Thread(target=self._run_poll_loop, name="astron-win-events", daemon=True)
        self._thread.start()
        return self.status()

    def stop(self) -> dict[str, Any]:
        self._stop_event.set()
        if sys.platform == "win32" and self._win_thread_id:
            try:
                import ctypes

                ctypes.windll.user32.PostThreadMessageW(self._win_thread_id, 0x0012, 0, 0)
            except Exception:
                pass
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        return self.status()

    def status(self) -> dict[str, Any]:
        return {
            "running": self.running,
            "platform": sys.platform,
            "events_emitted": self._events_emitted,
            "last_window_title": self._last_title,
            "last_process_name": self._last_proc,
        }

    def _run_poll_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.poll_once()
            except Exception:
                logger.debug("NativeWindowEventMonitor poll error", exc_info=True)
            self._stop_event.wait(timeout=self.poll_interval_seconds)

    def _run_win32_winevent_hook(self) -> None:
        import ctypes
        import ctypes.wintypes as wt

        EVENT_SYSTEM_FOREGROUND = 0x0003
        EVENT_OBJECT_CREATE = 0x8000
        EVENT_OBJECT_NAMECHANGE = 0x800C
        WINEVENT_OUTOFCONTEXT = 0x0000

        WINEVENTPROC = ctypes.WINFUNCTYPE(
            None,
            wt.HANDLE,
            wt.DWORD,
            wt.HWND,
            wt.LONG,
            wt.LONG,
            wt.DWORD,
            wt.DWORD,
        )
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._win_thread_id = kernel32.GetCurrentThreadId()

        def _cb(_hook: Any, event: int, hwnd: int, id_obj: int, _id_child: int, _tid: int, _ts: int) -> None:
            if not hwnd or id_obj != 0:
                return
            tbuf = ctypes.create_unicode_buffer(512)
            user32.GetWindowTextW(hwnd, tbuf, 512)
            title = tbuf.value.strip()
            if not title:
                return
            if event == EVENT_SYSTEM_FOREGROUND:
                ev_type = "foreground_changed"
            elif event == EVENT_OBJECT_CREATE:
                ev_type = "window_created"
            else:
                ev_type = "title_changed"
            _, proc = _query_active_window_info()
            self._last_title = title
            self._last_proc = proc
            self._events_emitted += 1
            try:
                self._on_window_event(ev_type, title, proc)
            except Exception:
                pass

        cb_ref = WINEVENTPROC(_cb)
        h_fg = user32.SetWinEventHook(EVENT_SYSTEM_FOREGROUND, EVENT_SYSTEM_FOREGROUND, 0, cb_ref, 0, 0, WINEVENT_OUTOFCONTEXT)
        h_obj = user32.SetWinEventHook(EVENT_OBJECT_CREATE, EVENT_OBJECT_NAMECHANGE, 0, cb_ref, 0, 0, WINEVENT_OUTOFCONTEXT)
        try:
            msg = wt.MSG()
            while not self._stop_event.is_set():
                ret = user32.GetMessageW(ctypes.byref(msg), 0, 0, 0)
                if ret <= 0:
                    break
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            if h_fg:
                user32.UnhookWinEvent(h_fg)
            if h_obj:
                user32.UnhookWinEvent(h_obj)
