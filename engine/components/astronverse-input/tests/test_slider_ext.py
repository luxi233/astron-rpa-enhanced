"""Unit tests for SliderExt (slider_drag human-like trajectory)."""

import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
for extra in (
    ROOT / "engine/shared/astronverse-baseline/src",
    ROOT / "engine/shared/astronverse-actionlib/src",
    ROOT / "engine/components/astronverse-input/src",
):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

for mod_name in ("keyring", "loguru"):
    if mod_name not in sys.modules:
        stub = types.ModuleType(mod_name)
        if mod_name == "loguru":
            stub.logger = types.SimpleNamespace(
                info=lambda *a, **k: None,
                warning=lambda *a, **k: None,
                error=lambda *a, **k: None,
                debug=lambda *a, **k: None,
            )
        sys.modules[mod_name] = stub

from astronverse.input.slider_ext import SliderExt  # noqa: E402


class _FakeMouseDriver:
    def __init__(self):
        self.events = []

    def move_to(self, x, y):
        self.events.append(("move", x, y))

    def mouse_down(self, x, y):
        self.events.append(("down", x, y))

    def mouse_up(self, x, y):
        self.events.append(("up", x, y))


class TestSliderExt(unittest.TestCase):
    def test_slider_drag_modes(self):
        for mode in ("ease_out", "bezier", "overshoot", "linear"):
            drv = _FakeMouseDriver()
            res = SliderExt.slider_drag(
                start_x=100,
                start_y=200,
                distance_x=180,
                distance_y=0,
                duration_ms=400,
                track_mode=mode,
                overshoot_px=10,
                _mouse_driver=drv,
            )
            self.assertEqual(res["start"], [100, 200])
            self.assertEqual(res["end"], [280, 200])
            self.assertGreaterEqual(res["steps"], 12)
            self.assertEqual(drv.events[0], ("move", 100, 200))
            self.assertEqual(drv.events[1], ("down", 100, 200))
            self.assertEqual(drv.events[-1], ("up", 280, 200))
            if mode == "overshoot":
                max_x = max(pt[0] for pt in res["track"])
                self.assertGreater(max_x, 280)


if __name__ == "__main__":
    unittest.main()
