"""Unit tests for JAB (Java Access Bridge) and SAP GUI Scripting locators."""

import sys
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

if "astronverse.baseline" not in sys.modules:
    baseline_pkg = types.ModuleType("astronverse.baseline")
    logger_pkg = types.ModuleType("astronverse.baseline.logger")
    logger_mod = types.ModuleType("astronverse.baseline.logger.logger")
    logger_mod.logger = MagicMock()
    sys.modules["astronverse.baseline"] = baseline_pkg
    sys.modules["astronverse.baseline.logger"] = logger_pkg
    sys.modules["astronverse.baseline.logger.logger"] = logger_mod

if "astronverse.locator.utils.move" not in sys.modules:
    move_mod = types.ModuleType("astronverse.locator.utils.move")
    move_mod.smooth_move = MagicMock()
    sys.modules["astronverse.locator.utils.move"] = move_mod

from astronverse.locator import PickerDomain, PickerType, Rect  # noqa: E402
from astronverse.locator.core.jab_locator import JABNodeInfo, jab_factory  # noqa: E402
from astronverse.locator.core.sap_locator import sap_factory  # noqa: E402
from astronverse.locator.locator import LocatorManager, jab_factory_callback, sap_factory_callback  # noqa: E402


class FakeJABBridge:
    def __init__(self, tree: dict[int, list[JABNodeInfo]], root: JABNodeInfo):
        self._tree = tree
        self._root = root

    def find_java_windows(self):
        return [(self._root.hwnd, self._root.name)]

    def get_root_node(self, hwnd):
        return self._root if hwnd == self._root.hwnd else None

    def get_children(self, node: JABNodeInfo):
        return self._tree.get(node.context, [])


class FakeSAPComponent:
    def __init__(self, comp_id, comp_type, name="", text="", rect=(10, 20, 100, 30), children=None):
        self.Id = comp_id
        self.Type = comp_type
        self.Name = name
        self.Text = text
        self.ScreenLeft, self.ScreenTop, self.Width, self.Height = rect
        self.Children = children or []


class FakeSAPSession:
    def __init__(self, root_children, id_map):
        self.Children = root_children
        self._id_map = id_map

    def FindById(self, sap_id):
        return self._id_map.get(sap_id)


class FakeSAPBridge:
    def __init__(self, sessions):
        self._sessions = sessions

    def iter_sessions(self):
        return self._sessions

    def find_by_id(self, session, sap_id):
        return session.FindById(sap_id)

    def get_children(self, comp):
        return list(getattr(comp, "Children", []) or [])


class TestJABSapLocators(unittest.TestCase):
    def test_locator_manager_loads_real_jab_and_sap_callbacks(self):
        self.assertEqual(jab_factory_callback(), jab_factory.find)
        self.assertEqual(sap_factory_callback(), sap_factory.find)

    def test_jab_exact_similar_and_self_healing_relaxed_retry(self):
        root = JABNodeInfo(1, 100, "ERP Swing Client", "frame", "", 0, 1, Rect(0, 0, 1000, 700), hwnd=9001)
        panel = JABNodeInfo(1, 101, "", "panel", "", 0, 2, Rect(10, 10, 500, 400), hwnd=9001)
        btn_save = JABNodeInfo(1, 102, "保存订单", "push button", "Save", 0, 0, Rect(50, 80, 130, 110), hwnd=9001)
        btn_cancel = JABNodeInfo(1, 103, "取消", "push button", "Cancel", 1, 0, Rect(150, 80, 230, 110), hwnd=9001)
        bridge = FakeJABBridge({100: [panel], 101: [btn_save, btn_cancel]}, root)

        # Exact lookup
        ele = {
            "type": PickerDomain.JAB.value,
            "path": [
                {"name": "ERP Swing Client", "role": "frame", "checked": True},
                {"role": "panel", "checked": True},
                {"name": "保存订单", "role": "push button", "index": 0, "checked": True},
            ],
        }
        loc = jab_factory.find(ele, jab_bridge=bridge)
        self.assertIsNotNone(loc)
        self.assertEqual(loc.rect(), Rect(50, 80, 130, 110))

        # Shifted index -> healed automatically via LocatorManager + SelfHealingEngine
        mgr = LocatorManager()
        ele_shifted = {
            "type": PickerDomain.JAB.value,
            "path": [
                {"name": "ERP Swing Client", "role": "frame", "checked": True},
                {"role": "panel", "checked": True},
                {"name": "保存订单", "role": "push button", "index": 5, "checked": True},
            ],
        }
        healed = mgr.locator(ele_shifted, jab_bridge=bridge)
        self.assertIsNotNone(healed)
        self.assertTrue(mgr.last_healing_report.healed)
        self.assertEqual(healed.rect(), Rect(50, 80, 130, 110))

        # Similar elements lookup
        ele_similar = {
            "type": PickerDomain.JAB.value,
            "picker_type": PickerType.SIMILAR.value,
            "path": [
                {"name": "ERP Swing Client", "role": "frame", "checked": True},
                {"role": "panel", "checked": True},
                {"role": "push button", "checked": True},
            ],
        }
        similar = jab_factory.find(ele_similar, picker_type=PickerType.SIMILAR.value, jab_bridge=bridge)
        self.assertEqual(len(similar), 2)

    def test_sap_direct_id_structured_and_similar(self):
        field_kunnr = FakeSAPComponent("wnd[0]/usr/ctxtRF02D-KUNNR", "GuiCTextField", "RF02D-KUNNR", "100023", (120, 200, 180, 24))
        btn_ok = FakeSAPComponent("wnd[0]/tbar[0]/btn[0]", "GuiButton", "btn[0]", "执行", (20, 40, 60, 24))
        btn_back = FakeSAPComponent("wnd[0]/tbar[0]/btn[3]", "GuiButton", "btn[3]", "返回", (90, 40, 60, 24))
        wnd = FakeSAPComponent("wnd[0]", "GuiMainWindow", "wnd[0]", "SAP Easy Access", (0, 0, 1200, 800), [field_kunnr, btn_ok, btn_back])
        session = FakeSAPSession([wnd], {field_kunnr.Id: field_kunnr, btn_ok.Id: btn_ok})
        bridge = FakeSAPBridge([session])

        # 1. Direct SAP ID lookup
        ele_direct = {"type": PickerDomain.SAP.value, "path": "wnd[0]/usr/ctxtRF02D-KUNNR"}
        loc = sap_factory.find(ele_direct, sap_bridge=bridge)
        self.assertIsNotNone(loc)
        self.assertIs(loc.control(), field_kunnr)
        self.assertEqual(loc.rect(), Rect(120, 200, 300, 224))

        # 2. Structured lookup with index shift healed via LocatorManager
        mgr = LocatorManager()
        ele_shifted = {
            "type": PickerDomain.SAP.value,
            "path": [{"type": "GuiButton", "name": "btn[0]", "text": "执行", "index": 9, "checked": True}],
        }
        healed = mgr.locator(ele_shifted, sap_bridge=bridge)
        self.assertIsNotNone(healed)
        self.assertIs(healed.control(), btn_ok)
        self.assertTrue(mgr.last_healing_report.healed)

        # 3. Similar buttons
        ele_similar = {
            "type": PickerDomain.SAP.value,
            "picker_type": PickerType.SIMILAR.value,
            "path": [{"type": "GuiButton", "checked": True}],
        }
        similar = sap_factory.find(ele_similar, picker_type=PickerType.SIMILAR.value, sap_bridge=bridge)
        self.assertEqual(len(similar), 2)


if __name__ == "__main__":
    unittest.main()
