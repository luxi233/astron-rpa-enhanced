from typing import Any

import win32com.client
import win32con
import win32gui
from astronverse.actionlib.types import WinPick
from astronverse.window import ControlInfo, WalkControlInfo, WindowSizeType
from astronverse.window.core import IUITreeCore, IWindowsCore
from astronverse.window.error import *


class WindowsCore(IWindowsCore):
    @staticmethod
    def toControl(handler: Any) -> Any:
        import uiautomation

        return uiautomation.ControlFromHandle(handler)

    @staticmethod
    def find(pick: WinPick) -> Any:
        """
        _find 查找 handle（支持精确匹配 + cls/cls_name 兼容 + EnumWindows 可见窗口模糊回退）
        """
        path_list = pick.get("elementData", {}).get("path", []) if isinstance(pick, dict) else []
        first_node = path_list[0] if isinstance(path_list, list) and path_list else {}
        wnd_name = str(first_node.get("name") or "").strip()
        wnd_class_name = str(first_node.get("cls") or first_node.get("cls_name") or "").strip()

        cls_arg = wnd_class_name or None
        name_arg = wnd_name or None
        window_handle = win32gui.FindWindow(cls_arg, name_arg) if (cls_arg or name_arg) else 0
        if not window_handle and name_arg:
            window_handle = win32gui.FindWindowEx(None, None, None, name_arg)

        # 精确查找失败时，使用 EnumWindows 在可见顶层窗口中按类名 + 标题子串模糊匹配
        if not window_handle and (wnd_name or wnd_class_name):
            candidates: list[tuple[int, int]] = []

            def _enum_cb(hwnd, _):
                if not win32gui.IsWindowVisible(hwnd):
                    return True
                title = win32gui.GetWindowText(hwnd) or ""
                cls_name = win32gui.GetClassName(hwnd) or ""
                score = 0
                if wnd_class_name and cls_name.lower() == wnd_class_name.lower():
                    score += 50
                if wnd_name:
                    if title == wnd_name:
                        score += 100
                    elif wnd_name.lower() in title.lower():
                        score += 40
                    elif title and title.lower() in wnd_name.lower():
                        score += 20
                if score >= 50 or (not wnd_class_name and score >= 40):
                    candidates.append((score, hwnd))
                return True

            try:
                win32gui.EnumWindows(_enum_cb, None)
            except Exception:
                pass
            if candidates:
                candidates.sort(key=lambda item: item[0], reverse=True)
                window_handle = candidates[0][1]

        if not window_handle:
            raise BaseException(WINDOW_NO_FIND, "未找到目标窗口{}".format(pick))
        return window_handle

    @staticmethod
    def info(handler: Any) -> ControlInfo:
        """
        info 查询信息
        """
        return ControlInfo(
            name=win32gui.GetWindowText(handler),
            classname=win32gui.GetClassName(handler),
            position=win32gui.GetWindowRect(handler),
            handler=handler,
        )

    @staticmethod
    def top(handler: Any):
        """
        top 置顶（兼容最小化恢复 + 前台焦点锁绕过）
        """
        if win32gui.IsIconic(handler):
            win32gui.ShowWindow(handler, win32con.SW_RESTORE)
        else:
            win32gui.ShowWindow(handler, win32con.SW_SHOW)

        try:
            win32gui.SetForegroundWindow(handler)
            return
        except Exception:
            pass

        # 前台锁拦截时，使用 Alt 键唤醒 + BringWindowToTop 兜底
        try:
            shell = win32com.client.Dispatch("WScript.Shell")
            shell.SendKeys("%")
        except Exception:
            pass
        try:
            win32gui.BringWindowToTop(handler)
        except Exception:
            pass
        try:
            win32gui.SetForegroundWindow(handler)
        except Exception:
            pass

    @staticmethod
    def close(handler: Any):
        """
        close 关闭
        """
        win32gui.SendMessage(handler, win32con.WM_CLOSE, None, None)

    @staticmethod
    def size(
        handler: Any,
        size_type: WindowSizeType = WindowSizeType.MAX,
        width: int = 0,
        height: int = 0,
    ):
        """
        size 设置尺寸
        """
        if size_type == WindowSizeType.CUSTOM:
            win32gui.ShowWindow(handler, win32con.SW_RESTORE)

            rect = win32gui.GetWindowRect(handler)
            win32gui.SetWindowPos(
                handler,
                win32con.HWND_NOTOPMOST,
                rect[0],
                rect[1],
                width,
                height,
                win32con.SWP_SHOWWINDOW,
            )
        elif size_type == WindowSizeType.MAX:
            win32gui.ShowWindow(handler, win32con.SW_MAXIMIZE)
            # 兜底
            rect = win32gui.GetWindowRect(handler)
            x = rect[0]
            y = rect[1]
            w = rect[2] - x
            h = rect[3] - y
            win32gui.SetWindowPos(
                handler,
                win32con.HWND_NOTOPMOST,
                x,
                y,
                w,
                h,
                win32con.SWP_SHOWWINDOW,
            )
        elif size_type == WindowSizeType.MIN:
            win32gui.ShowWindow(handler, win32con.SW_MINIMIZE)


class UITreeCore(IUITreeCore):
    @staticmethod
    def GetRootControl() -> Any:
        import uiautomation

        return uiautomation.GetRootControl()

    @staticmethod
    def WalkControl(control: Any, includeTop: bool = False, maxDepth: int = 0xFFFFFFFF):
        """
        WalkControl Control遍历
        """
        import uiautomation

        for control, depth in uiautomation.WalkControl(control, includeTop=includeTop, maxDepth=maxDepth):
            yield WalkControlInfo(
                name=control.Name,
                classname=control.ClassName,
                position=control.BoundingRectangle,
                control_type=control.ControlType,
                control_type_name=control.LocalizedControlType,
                control=control,
                depth=depth,
                automation_id=control.AutomationId,
            )

    @staticmethod
    def toHandler(control) -> Any:
        return control.NativeWindowHandle

    @staticmethod
    def setAction(control) -> bool:
        return control.SetActive()
