"""
Java Access Bridge (JAB) 桌面元素定位器。
基于 Windows 标准 WindowsAccessBridge-64.dll / 32.dll 接口遍历 Java Swing / AWT 控件树，
支持精确路径匹配、相似元素批量定位与运行期 SelfHealingEngine 语义松弛重试。
"""

import ctypes
import os
import re
import sys
from dataclasses import dataclass
from typing import Any, Optional, Union

from astronverse.baseline.logger.logger import logger
from astronverse.locator import ILocator, PickerType, Rect

MAX_STRING_SIZE = 1024
SHORT_STRING_SIZE = 256


class AccessibleContextInfo(ctypes.Structure):
    """Windows Access Bridge 标准 AccessibleContextInfo 结构体"""

    _fields_ = [
        ("name", ctypes.c_wchar * MAX_STRING_SIZE),
        ("description", ctypes.c_wchar * MAX_STRING_SIZE),
        ("role", ctypes.c_wchar * SHORT_STRING_SIZE),
        ("role_en_US", ctypes.c_wchar * SHORT_STRING_SIZE),
        ("states", ctypes.c_wchar * SHORT_STRING_SIZE),
        ("states_en_US", ctypes.c_wchar * SHORT_STRING_SIZE),
        ("indexInParent", ctypes.c_int),
        ("childrenCount", ctypes.c_int),
        ("x", ctypes.c_int),
        ("y", ctypes.c_int),
        ("width", ctypes.c_int),
        ("height", ctypes.c_int),
        ("accessibleComponent", ctypes.c_bool),
        ("accessibleAction", ctypes.c_bool),
        ("accessibleSelection", ctypes.c_bool),
        ("accessibleText", ctypes.c_bool),
        ("accessibleInterfaces", ctypes.c_bool),
    ]


@dataclass
class JABNodeInfo:
    """标准化 JAB 控件节点快照"""

    vm_id: int
    context: Any
    name: str
    role: str
    description: str
    index_in_parent: int
    children_count: int
    rect: Optional[Rect] = None
    hwnd: int = 0


class JABLocator(ILocator):
    """JAB 定位器返回对象"""

    def __init__(self, node: JABNodeInfo):
        self._node = node

    def rect(self) -> Optional[Rect]:
        return self._node.rect

    def control(self) -> Any:
        return self._node


class JABBridge:
    """
    Windows Access Bridge 封装层（Windows 下延迟加载 WindowsAccessBridge-64.dll，
    非 Windows 或单元测试环境可注入模拟实现）。
    """

    def __init__(self):
        self._dll = None
        self._initialized = False

    def _load_dll(self):
        if self._initialized:
            return self._dll
        self._initialized = True
        if sys.platform != "win32":
            return None

        candidates = ["WindowsAccessBridge-64.dll", "WindowsAccessBridge-32.dll"]
        java_home = os.environ.get("JAVA_HOME")
        if java_home:
            candidates.insert(0, os.path.join(java_home, "bin", "WindowsAccessBridge-64.dll"))

        for dll_path in candidates:
            try:
                dll = ctypes.cdll.LoadLibrary(dll_path)
                dll.Windows_run()
                self._dll = dll
                logger.info(f"[JAB] Loaded Java Access Bridge: {dll_path}")
                return self._dll
            except Exception:
                continue
        logger.warning("[JAB] WindowsAccessBridge DLL not found; ensure Java Access Bridge is enabled via jabswitch -enable")
        return None

    def find_java_windows(self) -> list[tuple[int, str]]:
        """枚举当前桌面所有由 JVM 渲染的顶层窗口 (hwnd, title)"""
        dll = self._load_dll()
        if dll is None or sys.platform != "win32":
            return []
        try:
            from ctypes import wintypes

            windows: list[tuple[int, str]] = []
            buf = ctypes.create_unicode_buffer(512)

            @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
            def _cb(hwnd, _lparam):
                if ctypes.windll.user32.IsWindowVisible(hwnd) and dll.isJavaWindow(hwnd):
                    ctypes.windll.user32.GetWindowTextW(hwnd, buf, 512)
                    windows.append((int(hwnd), buf.value))
                return True

            ctypes.windll.user32.EnumWindows(_cb, 0)
            return windows
        except Exception as exc:
            logger.debug(f"[JAB] EnumWindows failed: {exc}")
            return []

    def get_root_node(self, hwnd: int) -> Optional[JABNodeInfo]:
        dll = self._load_dll()
        if dll is None:
            return None
        vm_id = ctypes.c_long(0)
        ac = ctypes.c_int64(0)
        if not dll.getAccessibleContextFromHWND(int(hwnd), ctypes.byref(vm_id), ctypes.byref(ac)):
            return None
        return self.get_node_info(vm_id.value, ac.value, hwnd=hwnd)

    def get_node_info(self, vm_id: int, context: Any, hwnd: int = 0) -> Optional[JABNodeInfo]:
        dll = self._load_dll()
        if dll is None:
            return None
        info = AccessibleContextInfo()
        if not dll.getAccessibleContextInfo(ctypes.c_long(vm_id), ctypes.c_int64(int(context)), ctypes.byref(info)):
            return None
        rect = Rect(info.x, info.y, info.x + info.width, info.y + info.height) if info.width > 0 and info.height > 0 else None
        return JABNodeInfo(
            vm_id=vm_id,
            context=context,
            name=str(info.name or "").strip(),
            role=str(info.role_en_US or info.role or "").strip(),
            description=str(info.description or "").strip(),
            index_in_parent=int(info.indexInParent),
            children_count=int(info.childrenCount),
            rect=rect,
            hwnd=hwnd,
        )

    def get_children(self, node: JABNodeInfo) -> list[JABNodeInfo]:
        dll = self._load_dll()
        if dll is None or node.children_count <= 0:
            return []
        children: list[JABNodeInfo] = []
        for idx in range(node.children_count):
            child_ac = dll.getAccessibleChildFromContext(
                ctypes.c_long(node.vm_id),
                ctypes.c_int64(int(node.context)),
                ctypes.c_int(idx),
            )
            if child_ac:
                child_info = self.get_node_info(node.vm_id, child_ac, hwnd=node.hwnd)
                if child_info is not None:
                    children.append(child_info)
        return children


def _match_text(actual: str, expected: Any, is_regex: bool = False) -> bool:
    if expected in (None, ""):
        return True
    exp = str(expected).strip()
    if not exp:
        return True
    if is_regex:
        try:
            return bool(re.search(exp, actual or ""))
        except re.error:
            return False
    return (actual or "").strip() == exp


def _node_matches(node: JABNodeInfo, spec: dict, position_index: int) -> bool:
    disable_keys = set(spec.get("disable_keys") or [])
    is_regex = str(spec.get("match_type") or "").lower() == "regex"

    role_exp = spec.get("role") or spec.get("tag_name")
    if role_exp and "role" not in disable_keys and "tag_name" not in disable_keys:
        if node.role.lower() != str(role_exp).strip().lower():
            return False

    if "name" not in disable_keys and not _match_text(node.name, spec.get("name"), is_regex=is_regex):
        return False

    if "description" not in disable_keys and not _match_text(node.description, spec.get("description"), is_regex=is_regex):
        return False

    idx_exp = spec.get("index")
    if idx_exp not in (None, "") and "index" not in disable_keys:
        try:
            if position_index != int(idx_exp) and node.index_in_parent != int(idx_exp):
                return False
        except (TypeError, ValueError):
            pass

    return True


class JABFactory:
    """Java Access Bridge 定位器工厂"""

    def __init__(self, bridge: Optional[JABBridge] = None):
        self.bridge = bridge or JABBridge()

    def _search_level(
        self,
        bridge: Any,
        parents: list[JABNodeInfo],
        spec: dict,
        allow_deep: bool = False,
    ) -> list[JABNodeInfo]:
        matched: list[JABNodeInfo] = []
        for parent in parents:
            children = bridge.get_children(parent)
            for idx, child in enumerate(children):
                if _node_matches(child, spec, idx):
                    matched.append(child)
            if not matched and allow_deep:
                # 若直接子节点未命中（如 Swing 外套 JPanel），广度向下最多再探 2 层
                queue = [(c, 1) for c in children]
                while queue:
                    curr, depth = queue.pop(0)
                    sub_children = bridge.get_children(curr)
                    for sidx, sc in enumerate(sub_children):
                        if _node_matches(sc, spec, sidx):
                            matched.append(sc)
                        elif depth < 2:
                            queue.append((sc, depth + 1))
        return matched

    def find(
        self,
        ele: dict,
        picker_type: str = "",
        **kwargs,
    ) -> Union[list[JABLocator], JABLocator, None]:
        bridge = kwargs.get("jab_bridge") or self.bridge
        path = ele.get("path")
        if not isinstance(path, list) or not path:
            return None

        active_nodes = [n for n in path if isinstance(n, dict) and n.get("checked", True)]
        if not active_nodes:
            return None

        java_windows = bridge.find_java_windows()
        if not java_windows:
            return None

        root_spec = active_nodes[0]
        root_name = str(root_spec.get("name") or root_spec.get("title") or "").strip()
        candidate_roots: list[JABNodeInfo] = []
        for hwnd, title in java_windows:
            if root_name and root_name not in title and title != root_name:
                continue
            root_node = bridge.get_root_node(hwnd)
            if root_node is not None:
                candidate_roots.append(root_node)

        if not candidate_roots:
            return None

        current_nodes = candidate_roots
        for depth_idx, spec in enumerate(active_nodes[1:], start=1):
            allow_deep = spec.get("index") in (None, "") or depth_idx == len(active_nodes) - 1
            current_nodes = self._search_level(bridge, current_nodes, spec, allow_deep=allow_deep)
            if not current_nodes:
                return None

        locators = [JABLocator(node) for node in current_nodes]
        if picker_type == PickerType.SIMILAR.value:
            return locators
        return locators[0] if locators else None


jab_factory = JABFactory()
