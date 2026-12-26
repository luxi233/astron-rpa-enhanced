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


def reset_activation_cache() -> None:
    """清空已激活窗口句柄缓存（用于测试或窗口重建）"""
    with _lock:
        _activated_hwnds.clear()
