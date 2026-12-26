"""
SAP GUI Scripting 桌面元素定位器。
基于 SAP 官方 COM Scripting 接口（SAPGUI ROT -> GuiApplication -> GuiSession），
支持原生 SAP ID 直达（如 wnd[0]/usr/ctxtRF02D-KUNNR）与结构化路径遍历、相似元素批量定位及运行期自愈重试。
"""

import re
import sys
from typing import Any, Optional, Union

from astronverse.baseline.logger.logger import logger
from astronverse.locator import ILocator, PickerType, Rect


def _extract_sap_rect(comp: Any) -> Optional[Rect]:
    """从 SAP GuiComponent 读取屏幕坐标"""
    try:
        left = int(getattr(comp, "ScreenLeft", 0))
        top = int(getattr(comp, "ScreenTop", 0))
        width = int(getattr(comp, "Width", 0))
        height = int(getattr(comp, "Height", 0))
        if width > 0 and height > 0:
            return Rect(left, top, left + width, top + height)
    except Exception:
        pass
    return None


class SAPLocator(ILocator):
    """SAP GUI 定位器返回对象（保留原生 COM GuiComponent 以便直接调用 Press/Text/SetFocus）"""

    def __init__(self, component: Any):
        self._component = component
        self._rect = _extract_sap_rect(component)

    def rect(self) -> Optional[Rect]:
        return self._rect

    def control(self) -> Any:
        return self._component


class SAPBridge:
    """
    SAP GUI Scripting COM 封装层（Windows 下连接运行中的 SAPGUI 实例，
    非 Windows 或单元测试环境可注入模拟桥接）。
    """

    def iter_sessions(self) -> list[Any]:
        if sys.platform != "win32":
            return []
        try:
            import win32com.client  # type: ignore

            sap_gui_auto = win32com.client.GetObject("SAPGUI")
            application = sap_gui_auto.GetScriptingEngine
            sessions: list[Any] = []
            for conn_idx in range(application.Children.Count):
                conn = application.Children(conn_idx)
                for sess_idx in range(conn.Children.Count):
                    sessions.append(conn.Children(sess_idx))
            return sessions
        except Exception as exc:
            logger.debug(f"[SAP] SAPGUI Scripting unavailable: {exc}")
            return []

    def find_by_id(self, session: Any, sap_id: str) -> Optional[Any]:
        try:
            return session.FindById(sap_id)
        except Exception:
            return None

    def get_children(self, comp: Any) -> list[Any]:
        children_col = getattr(comp, "Children", None)
        if children_col is None:
            return []
        if isinstance(children_col, (list, tuple)):
            return list(children_col)
        try:
            count = int(getattr(children_col, "Count", 0))
            return [children_col(i) for i in range(count)]
        except Exception:
            return []


def _extract_direct_sap_id(ele: dict) -> Optional[str]:
    """提取原生 SAP Scripting ID（如 wnd[0]/usr/btnOK）"""
    path = ele.get("path")
    if isinstance(path, str) and path.strip().startswith("wnd["):
        return path.strip()
    if isinstance(path, dict):
        for key in ("sap_id", "id", "path"):
            val = str(path.get(key) or "").strip()
            if val.startswith("wnd["):
                return val
    if isinstance(path, list) and path:
        leaf = path[-1]
        if isinstance(leaf, dict):
            for key in ("sap_id", "automation_id", "id"):
                val = str(leaf.get(key) or "").strip()
                if val.startswith("wnd["):
                    return val
    return None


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


def _sap_comp_matches(comp: Any, spec: dict, position_index: int) -> bool:
    disable_keys = set(spec.get("disable_keys") or [])
    is_regex = str(spec.get("match_type") or "").lower() == "regex"

    comp_type = str(getattr(comp, "Type", "") or "")
    comp_name = str(getattr(comp, "Name", "") or "")
    comp_text = str(getattr(comp, "Text", "") or "")
    comp_id = str(getattr(comp, "Id", "") or "")

    type_exp = spec.get("type") or spec.get("tag_name")
    if type_exp and "type" not in disable_keys and "tag_name" not in disable_keys:
        if comp_type.lower() != str(type_exp).strip().lower():
            return False

    if "name" not in disable_keys and not _match_text(comp_name, spec.get("name"), is_regex=is_regex):
        return False

    if "text" not in disable_keys and not _match_text(comp_text, spec.get("text"), is_regex=is_regex):
        return False

    id_exp = spec.get("id") or spec.get("automation_id")
    if id_exp and "id" not in disable_keys and "automation_id" not in disable_keys:
        if not comp_id.endswith(str(id_exp).strip()) and comp_id != str(id_exp).strip():
            return False

    idx_exp = spec.get("index")
    if idx_exp not in (None, "") and "index" not in disable_keys:
        try:
            if position_index != int(idx_exp):
                return False
        except (TypeError, ValueError):
            pass

    return True


class SAPFactory:
    """SAP GUI Scripting 定位器工厂"""

    def __init__(self, bridge: Optional[SAPBridge] = None):
        self.bridge = bridge or SAPBridge()

    def _collect_all(self, bridge: Any, root: Any, max_depth: int = 8) -> list[tuple[Any, int]]:
        result: list[tuple[Any, int]] = []
        queue = [(root, 0)]
        while queue:
            curr, depth = queue.pop(0)
            if depth >= max_depth:
                continue
            children = bridge.get_children(curr)
            for idx, child in enumerate(children):
                result.append((child, idx))
                queue.append((child, depth + 1))
        return result

    def find(
        self,
        ele: dict,
        picker_type: str = "",
        **kwargs,
    ) -> Union[list[SAPLocator], SAPLocator, None]:
        bridge = kwargs.get("sap_bridge") or self.bridge
        sessions = bridge.iter_sessions()
        if not sessions:
            return None

        # 1. 优先尝试原生 SAP ID 直达（单元素精确模式）
        direct_id = _extract_direct_sap_id(ele)
        if direct_id and picker_type != PickerType.SIMILAR.value:
            for session in sessions:
                comp = bridge.find_by_id(session, direct_id)
                if comp is not None:
                    return SAPLocator(comp)

        # 2. 结构化路径遍历（支持 SIMILAR 与 SelfHealingEngine 松弛重试）
        path = ele.get("path")
        if not isinstance(path, list) or not path:
            return None
        active_nodes = [n for n in path if isinstance(n, dict) and n.get("checked", True)]
        if not active_nodes:
            return None

        leaf_spec = active_nodes[-1]
        matched: list[Any] = []
        for session in sessions:
            all_comps = self._collect_all(bridge, session)
            for comp, idx in all_comps:
                if _sap_comp_matches(comp, leaf_spec, idx):
                    matched.append(comp)

        if not matched:
            return None

        locators = [SAPLocator(comp) for comp in matched]
        if picker_type == PickerType.SIMILAR.value:
            return locators
        return locators[0]


sap_factory = SAPFactory()
