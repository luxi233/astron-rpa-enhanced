"""Unit tests for astronverse.locator runtime self-healing engine."""

import sys
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock

# Ensure src is importable without installing package
SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

# Provide minimal stubs for Windows-only / baseline dependencies during cross-platform unit tests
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

from astronverse.locator import ILocator, PickerDomain, Rect  # noqa: E402
from astronverse.locator.core.self_healing import (  # noqa: E402
    HealingReport,
    extract_template_b64,
    is_dynamic_value,
    relax_uia_element,
    relax_web_element,
)
from astronverse.locator.locator import LocatorManager  # noqa: E402


class DummyLocator(ILocator):
    def __init__(self, rect: Rect):
        self._rect = rect

    def rect(self):
        return self._rect

    def control(self):
        return None


class TestSelfHealing(unittest.TestCase):
    def test_is_dynamic_value(self):
        self.assertTrue(is_dynamic_value("HwndWrapper[MyApp.exe;;a1b2c3d4-e5f6-4789-abcd-0123456789ef]"))
        self.assertTrue(is_dynamic_value("css-1a2b3c4"))
        self.assertTrue(is_dynamic_value("el-id-1024-56"))
        self.assertTrue(is_dynamic_value("550e8400-e29b-41d4-a716-446655440000"))
        self.assertTrue(is_dynamic_value("item-1703123456789"))
        self.assertFalse(is_dynamic_value("登录"))
        self.assertFalse(is_dynamic_value("submit-btn"))

    def test_relax_uia_element_drops_index_and_dynamic_cls(self):
        ele = {
            "type": PickerDomain.UIA.value,
            "path": [
                {
                    "tag_name": "WindowControl",
                    "name": "主窗口",
                    "cls_name": "HwndWrapper[App;;1234]",
                    "index": 1,
                    "checked": True,
                },
                {
                    "tag_name": "ButtonControl",
                    "name": "确定",
                    "cls_name": "Button",
                    "index": 3,
                    "checked": True,
                },
            ],
        }
        relaxed = relax_uia_element(ele)
        self.assertIsNotNone(relaxed)
        self.assertIsNone(relaxed["path"][0]["index"])
        self.assertEqual(relaxed["path"][0]["cls_name"], "")
        self.assertIsNone(relaxed["path"][1]["index"])
        self.assertEqual(relaxed["path"][1]["cls_name"], "Button")
        self.assertEqual(relaxed["path"][1]["name"], "确定")
        # Original element must not be mutated
        self.assertEqual(ele["path"][1]["index"], 3)

    def test_relax_uia_rejects_when_no_semantic_anchor(self):
        ele = {
            "type": PickerDomain.UIA.value,
            "path": [{"tag_name": "PaneControl", "name": "", "cls_name": "", "index": 2}],
        }
        self.assertIsNone(relax_uia_element(ele))

    def test_relax_web_element_drops_class_index_and_only_position(self):
        ele = {
            "type": PickerDomain.WEB.value,
            "path": {
                "matchTypes": ["onlyPosition"],
                "pathDirs": [
                    {
                        "tag": "button",
                        "checked": True,
                        "attrs": [
                            {"name": "class", "value": "css-1a2b3c", "checked": True, "type": 1},
                            {"name": "index", "value": 2, "checked": True, "type": 0},
                            {"name": "data-testid", "value": "submit-order", "checked": True, "type": 0},
                        ],
                    }
                ],
            },
        }
        relaxed = relax_web_element(ele)
        self.assertIsNotNone(relaxed)
        attrs = {a["name"]: a["checked"] for a in relaxed["path"]["pathDirs"][0]["attrs"]}
        self.assertFalse(attrs["class"])
        self.assertFalse(attrs["index"])
        self.assertTrue(attrs["data-testid"])
        self.assertNotIn("onlyPosition", relaxed["path"]["matchTypes"])

    def test_extract_template_b64(self):
        self.assertEqual(extract_template_b64({"img": {"self": "AAA=="}}), "AAA==")
        self.assertEqual(extract_template_b64({"fallback_meta": {"template_b64": "BBB=="}}), "BBB==")
        self.assertIsNone(extract_template_b64({}))

    def test_locator_manager_heals_via_relaxed_uia(self):
        mgr = LocatorManager()
        calls = []

        def fake_uia_find(ele, picker_type, **kwargs):
            calls.append(ele["path"][0]["index"])
            # Primary call with index=3 fails; relaxed call with index=None succeeds
            if ele["path"][0]["index"] is not None:
                return None
            return DummyLocator(Rect(10, 20, 110, 60))

        mgr.locator_handler[PickerDomain.UIA.value] = [lambda: fake_uia_find]

        ele = {
            "type": PickerDomain.UIA.value,
            "path": [{"tag_name": "ButtonControl", "name": "提交", "index": 3, "checked": True}],
        }
        res = mgr.locator(ele)
        self.assertIsNotNone(res)
        self.assertEqual(calls, [3, None])
        self.assertIsInstance(mgr.last_healing_report, HealingReport)
        self.assertTrue(mgr.last_healing_report.healed)
        self.assertEqual(mgr.last_healing_report.strategy, "relaxed_uia")
        self.assertEqual(res.rect(), Rect(10, 20, 110, 60))

    def test_locator_manager_respects_disable_self_healing(self):
        mgr = LocatorManager()
        mgr.locator_handler[PickerDomain.UIA.value] = [lambda: (lambda ele, picker_type, **kw: None)]
        ele = {
            "type": PickerDomain.UIA.value,
            "path": [{"tag_name": "ButtonControl", "name": "提交", "index": 3, "checked": True}],
        }
        self.assertIsNone(mgr.locator(ele, enable_self_healing=False))
        self.assertIsNone(mgr.last_healing_report)


if __name__ == "__main__":
    unittest.main()
