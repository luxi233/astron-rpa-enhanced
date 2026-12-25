"""
多显示器 Per-Monitor V2 DPI 感知与虚拟桌面坐标校准工具。
解决高分屏（125%/150%/200%）及多屏异构缩放（含副屏负坐标）下的坐标漂移与越界裁剪问题。
"""

import sys
from typing import Optional

from astronverse.locator import Rect

# Windows GetSystemMetrics 常量（虚拟桌面，涵盖所有显示器）
SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79
MONITOR_DEFAULTTONEAREST = 2
MDT_EFFECTIVE_DPI = 0
DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4

_dpi_initialized = False


def enable_per_monitor_dpi_awareness() -> bool:
    """
    启用 Windows Per-Monitor V2 DPI 感知（幂等，非 Windows 平台安全返回 False）。
    """
    global _dpi_initialized
    if _dpi_initialized:
        return True
    if sys.platform != "win32":
        return False

    try:
        import ctypes

        user32 = ctypes.windll.user32
        if hasattr(user32, "SetProcessDpiAwarenessContext"):
            if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)):
                _dpi_initialized = True
                return True
        if hasattr(ctypes.windll, "shcore"):
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
            _dpi_initialized = True
            return True
    except Exception:
        pass
    return False


def get_monitor_dpi_scale(hwnd: Optional[int] = None) -> float:
    """
    获取指定窗口句柄所在显示器的实时 DPI 缩放比例（如 1.0, 1.25, 1.5, 2.0）。
    若未传句柄或非 Windows 平台，返回 1.0。
    """
    if sys.platform != "win32":
        return 1.0

    try:
        import ctypes

        user32 = ctypes.windll.user32
        shcore = ctypes.windll.shcore

        if hwnd:
            hmonitor = user32.MonitorFromWindow(ctypes.c_void_p(hwnd), MONITOR_DEFAULTTONEAREST)
        else:
            pt = ctypes.wintypes.POINT(0, 0)
            hmonitor = user32.MonitorFromPoint(pt, MONITOR_DEFAULTTONEAREST)

        if hmonitor:
            dpi_x = ctypes.c_uint(96)
            dpi_y = ctypes.c_uint(96)
            res = shcore.GetDpiForMonitor(
                ctypes.c_void_p(hmonitor),
                MDT_EFFECTIVE_DPI,
                ctypes.byref(dpi_x),
                ctypes.byref(dpi_y),
            )
            if res == 0 and dpi_x.value > 0:
                return round(dpi_x.value / 96.0, 4)
    except Exception:
        pass
    return 1.0


def get_virtual_screen_bounds() -> Optional[Rect]:
    """
    获取覆盖所有显示器的虚拟桌面边界（支持副屏在主屏左侧的负坐标）。
    非 Windows 平台返回 None。
    """
    if sys.platform != "win32":
        return None
    try:
        import ctypes

        user32 = ctypes.windll.user32
        vx = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
        vy = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
        vw = user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)
        vh = user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)
        if vw > 0 and vh > 0:
            return Rect(vx, vy, vx + vw, vy + vh)
    except Exception:
        pass
    return None


def clamp_rect_to_virtual_screen(rect: Rect, bounds: Optional[Rect] = None) -> Rect:
    """
    将矩形安全裁剪到虚拟桌面范围内，保留多显示器副屏的合法负坐标与扩展坐标。
    """
    if bounds is None:
        bounds = get_virtual_screen_bounds()
    if bounds is None:
        return rect

    left = max(bounds.left, min(rect.left, bounds.right - 1))
    top = max(bounds.top, min(rect.top, bounds.bottom - 1))
    right = max(left + 1, min(rect.right, bounds.right))
    bottom = max(top + 1, min(rect.bottom, bounds.bottom))
    return Rect(left, top, right, bottom)


def calibrate_web_rect(
    plugin_rect: dict,
    menu_left: int,
    menu_top: int,
    window_dpi_scale: float = 1.0,
    browser_dpr: Optional[float] = None,
) -> Rect:
    """
    将浏览器插件返回的视口内物理坐标校准为桌面屏幕坐标：
    - 当浏览器窗口所在显示器缩放与插件测得的 devicePixelRatio 一致时，ratio=1.0（零偏差）。
    - 当跨屏拖动导致 browser_dpr 与 window_dpi_scale 出现差异时，自动按比例换算修正偏移。
    """
    ratio = 1.0
    if browser_dpr and browser_dpr > 0 and window_dpi_scale > 0:
        ratio = window_dpi_scale / browser_dpr

    left = int(round(plugin_rect["x"] * ratio + menu_left))
    top = int(round(plugin_rect["y"] * ratio + menu_top))
    right = int(round(plugin_rect["right"] * ratio + menu_left))
    bottom = int(round(plugin_rect["bottom"] * ratio + menu_top))
    return Rect(left, top, right, bottom)
