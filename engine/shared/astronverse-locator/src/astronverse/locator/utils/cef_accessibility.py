"""
CEF / Electron / Chromium 内嵌浏览器无障碍树自动唤醒工具

国内常见桌面客户端（千牛、微信内置浏览器、企业微信、钉钉、WPS 等）基于 CEF/Electron 渲染。
Chromium 默认延迟构建无障碍树（UIA 仅能看到一个空白的 Chrome_RenderWidgetHostHWND 容器）。
向该渲染窗口发送标准的 WM_GETOBJECT (lParam=1 / OBJID_CLIENT) 后，Chromium 渲染进程会自动激活
完整 UIA 无障碍树，从而使桌面拾取器与 UIA 定位器可以直接穿透拾取内嵌网页控件。
"""

import sys
import threading
from typing import Callable, Optional

CEF_RENDER_CLASS_NAMES = frozenset(
    {
        "Chrome_RenderWidgetHostHWND",
        "CefBrowserWindow",
        "Chrome_WidgetWin_0",
        "Chrome_WidgetWin_1",
    }
)

WM_GETOBJECT = 0x003D
SMTO_ABORTIFHUNG = 0x0002
OBJID_CLIENT = 1

_activated_hwnds: set[int] = set()
_lock = threading.Lock()


def is_chromium_render_class(class_name: Optional[str]) -> bool:
    """判断窗口类名是否属于 Chromium / CEF / Electron 渲染宿主"""
    if not class_name:
        return False
    return str(class_name).strip() in CEF_RENDER_CLASS_NAMES


def activate_cef_accessibility(
    hwnd: int,
    timeout_ms: int = 500,
    force: bool = False,
    _sender: Optional[Callable[[int, int, int, int, int], bool]] = None,
) -> bool:
    """
    唤醒指定 CEF / Electron 窗口的 UIA 无障碍树。
    - 带句柄级去重缓存，避免在高频拾取/定位循环中重复发送消息
    - 使用 SendMessageTimeoutW 防止目标窗口无响应时卡死拾取器
    - 非 Windows 平台默认安全返回 False（单元测试可通过 _sender 注入模拟）
    """
    if not hwnd or hwnd <= 0:
        return False

    with _lock:
        if not force and hwnd in _activated_hwnds:
            return True

    ok = False
    if _sender is not None:
        ok = bool(_sender(hwnd, WM_GETOBJECT, 0, OBJID_CLIENT, timeout_ms))
    elif sys.platform == "win32":
        try:
            import ctypes

            result = ctypes.c_ulong(0)
            ret = ctypes.windll.user32.SendMessageTimeoutW(
                int(hwnd),
                WM_GETOBJECT,
                0,
                OBJID_CLIENT,
                SMTO_ABORTIFHUNG,
                int(timeout_ms),
                ctypes.byref(result),
            )
            ok = bool(ret)
        except Exception:
            ok = False

    if ok:
        with _lock:
            _activated_hwnds.add(hwnd)
    return ok


def _enum_child_windows_win32(parent_hwnd: int) -> list[tuple[int, str]]:
    """Windows 下枚举指定父窗口内的所有子窗口句柄及类名"""
    if sys.platform != "win32":
        return []
    try:
        import ctypes
        from ctypes import wintypes

        children: list[tuple[int, str]] = []
        buf = ctypes.create_unicode_buffer(256)

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def _cb(child_hwnd, _lparam):
            ctypes.windll.user32.GetClassNameW(child_hwnd, buf, 256)
            children.append((int(child_hwnd), buf.value))
            return True

        ctypes.windll.user32.EnumChildWindows(int(parent_hwnd), _cb, 0)
        return children
    except Exception:
        return []


def activate_cef_tree(
    root_hwnd: int,
    timeout_ms: int = 500,
    force: bool = False,
    _sender: Optional[Callable[[int, int, int, int, int], bool]] = None,
    _enum_children: Optional[Callable[[int], list[tuple[int, str]]]] = None,
) -> int:
    """
    唤醒顶层窗口及其内部所有 Chromium / CEF 子渲染宿主（如 Chrome_RenderWidgetHostHWND）。
    返回成功唤醒的句柄数量。
    """
    if not root_hwnd or root_hwnd <= 0:
        return 0

    woken = 0
    if activate_cef_accessibility(root_hwnd, timeout_ms=timeout_ms, force=force, _sender=_sender):
        woken += 1

    enumerator = _enum_children if _enum_children is not None else _enum_child_windows_win32
    try:
        children = enumerator(root_hwnd) or []
    except Exception:
        children = []

    for child_hwnd, cls_name in children:
        if child_hwnd and is_chromium_render_class(cls_name):
            if activate_cef_accessibility(child_hwnd, timeout_ms=timeout_ms, force=force, _sender=_sender):
                woken += 1

    return woken


def reset_activation_cache() -> None:
    """清空已激活窗口句柄缓存（用于测试或窗口重建）"""
    with _lock:
        _activated_hwnds.clear()
