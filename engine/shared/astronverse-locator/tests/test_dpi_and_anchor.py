"""Unit tests for Per-Monitor DPI calibration and desktop UIA static label anchors."""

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

from astronverse.locator import Rect  # noqa: E402
from astronverse.locator.core.uia_anchor import (  # noqa: E402
    UIAAnchorInfo,
    capture_uia_anchor,
    find_uia_by_anchor,
    normalize_label_text,
)
from astronverse.locator.utils.dpi import calibrate_web_rect, clamp_rect_to_virtual_screen  # noqa: E402


class FakeUIAControl:
    def __init__(self, control_type: str, name: str, rect: Rect, parent=None):
        self.ControlTypeName = control_type
        self.Name = name
        self.BoundingRectangle = rect
        self._parent = parent
        self._children: list["FakeUIAControl"] = []

    def add_child(self, child: "FakeUIAControl"):
        child._parent = self
        self._children.append(child)
        return child

    def GetParentControl(self):
        return self._parent

    def GetFirstChildControl(self):
        return self._children[0] if self._children else None

    def GetNextSiblingControl(self):
        if self._parent is None:
            return None
        siblings = self._parent._children
        idx = siblings.index(self)
        return siblings[idx + 1] if idx + 1 < len(siblings) else None


class TestDpiAndUiaAnchor(unittest.TestCase):
    def test_clamp_rect_preserves_negative_secondary_monitor_coords(self):
        # Dual monitor: left monitor [-1920, 0), primary [0, 1920)
        virtual_bounds = Rect(-1920, 0, 1920, 1080)
        secondary_rect = Rect(-1200, 100, -1000, 140)
        clamped = clamp_rect_to_virtual_screen(secondary_rect, bounds=virtual_bounds)
        self.assertEqual(clamped, secondary_rect)

    def test_calibrate_web_rect_handles_dpi_mismatch(self):
        plugin_rect = {"x": 100, "y": 200, "right": 300, "bottom": 240}
        # Same scale (1.5 vs 1.5) -> 1:1
        same = calibrate_web_rect(plugin_rect, menu_left=50, menu_top=80, window_dpi_scale=1.5, browser_dpr=1.5)
        self.assertEqual(same, Rect(150, 280, 350, 320))
        # Mismatched scale (1.5 window vs 1.0 dpr) -> 1.5x
        scaled = calibrate_web_rect(plugin_rect, menu_left=50, menu_top=80, window_dpi_scale=1.5, browser_dpr=1.0)
        self.assertEqual(scaled, Rect(200, 380, 500, 440))

    def test_normalize_label_text(self):
        self.assertEqual(normalize_label_text(" * 手机号： "), "手机号")
        self.assertEqual(normalize_label_text("Email:"), "Email")

    def test_capture_and_recover_uia_left_label_anchor(self):
        form = FakeUIAControl("PaneControl", "Form", Rect(0, 0, 600, 400))
        form.add_child(FakeUIAControl("TextControl", "用户名：", Rect(20, 40, 100, 70)))
        user_input = form.add_child(FakeUIAControl("EditControl", "", Rect(110, 40, 310, 70)))
        form.add_child(FakeUIAControl("TextControl", "密码：", Rect(20, 90, 100, 120)))
        form.add_child(FakeUIAControl("EditControl", "", Rect(110, 90, 310, 120)))

        anchor = capture_uia_anchor(user_input)
        self.assertIsNotNone(anchor)
        self.assertEqual(anchor.text, "用户名")
        self.assertEqual(anchor.relation, "left")
        self.assertEqual(anchor.target_tag, "EditControl")

        # Round-trip JSON serialization
        restored_anchor = UIAAnchorInfo.from_dict(anchor.to_dict())
        recovered = find_uia_by_anchor(form, restored_anchor)
        self.assertIs(recovered, user_input)

    def test_capture_and_recover_uia_top_label_anchor(self):
        panel = FakeUIAControl("PaneControl", "Panel", Rect(0, 0, 500, 300))
        panel.add_child(FakeUIAControl("TextControl", "备注说明", Rect(30, 20, 150, 45)))
        memo_edit = panel.add_child(FakeUIAControl("EditControl", "", Rect(30, 55, 350, 120)))

        anchor = capture_uia_anchor(memo_edit)
        self.assertIsNotNone(anchor)
        self.assertEqual(anchor.text, "备注说明")
        self.assertEqual(anchor.relation, "top")

        recovered = find_uia_by_anchor(panel, anchor)
        self.assertIs(recovered, memo_edit)


if __name__ == "__main__":
    unittest.main()
