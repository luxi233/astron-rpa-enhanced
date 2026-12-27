"""Unit tests for the 6 Mobile System Operations in astronverse-mobile."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image, ImageDraw

import types

COMPONENT_SRC = Path(__file__).resolve().parents[1] / "src"
ACTIONLIB_SRC = Path(__file__).resolve().parents[3] / "shared" / "astronverse-actionlib" / "src"
BASELINE_SRC = Path(__file__).resolve().parents[3] / "shared" / "astronverse-baseline" / "src"
for p in (COMPONENT_SRC, ACTIONLIB_SRC, BASELINE_SRC):
    if p.exists() and str(p) not in sys.path:
        sys.path.insert(0, str(p))

try:
    import keyring  # noqa: F401
except ModuleNotFoundError:
    sys.modules["keyring"] = types.ModuleType("keyring")

try:
    import loguru  # noqa: F401
except ModuleNotFoundError:
    _loguru = types.ModuleType("loguru")
    _loguru.logger = mock.MagicMock()  # type: ignore[attr-defined]
    sys.modules["loguru"] = _loguru

try:
    import dateutil  # noqa: F401
except ModuleNotFoundError:
    _du = types.ModuleType("dateutil")
    _du.parser = types.ModuleType("dateutil.parser")  # type: ignore[attr-defined]
    sys.modules["dateutil"] = _du
    sys.modules["dateutil.parser"] = _du.parser  # type: ignore[attr-defined]

from astronverse.mobile.mobile import (  # noqa: E402
    MobileDevice,
    _compute_safe_swipe_coords,
    _stitch_vertical_images,
    evaluate_ui_xpath,
)

PAGE_1_XML = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
<hierarchy rotation="0">
  <node index="0" text="商品A" resource-id="com.shop:id/title" class="android.widget.TextView" content-desc="" clickable="true" enabled="true" bounds="[40,300][500,380]" />
  <node index="1" text="商品B" resource-id="com.shop:id/title" class="android.widget.TextView" content-desc="" clickable="true" enabled="true" bounds="[40,420][500,500]" />
  <node index="2" text="确定" resource-id="com.shop:id/btn_ok" class="android.widget.Button" content-desc="确认按钮" clickable="true" enabled="true" bounds="[100,1700][400,1800]" />
</hierarchy>
"""

PAGE_2_XML = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
<hierarchy rotation="0">
  <node index="0" text="商品B" resource-id="com.shop:id/title" class="android.widget.TextView" content-desc="" clickable="true" enabled="true" bounds="[40,220][500,300]" />
  <node index="1" text="商品C" resource-id="com.shop:id/title" class="android.widget.TextView" content-desc="" clickable="true" enabled="true" bounds="[40,340][500,420]" />
</hierarchy>
"""


def _make_striped_canvas(width: int = 200, total_height: int = 600) -> Image.Image:
    """Create a synthetic tall page with distinct colored bands every 20px."""
    img = Image.new("RGB", (width, total_height), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    for y in range(0, total_height, 20):
        r = (y * 37) % 256
        g = (y * 73 + 50) % 256
        b = (y * 19 + 120) % 256
        draw.rectangle([0, y, width, y + 19], fill=(r, g, b))
        draw.rectangle([10 + (y % 80), y + 4, 50 + (y % 80), y + 15], fill=(255 - r, 255 - g, 255 - b))
    return img


class TestMobileSystemOps(unittest.TestCase):
    def test_run_adb_command_strips_prefix_and_injects_serial(self) -> None:
        fake_proc = subprocess.CompletedProcess(
            args=["adb", "-s", "emu-5554", "shell", "getprop", "ro.product.model"],
            returncode=0,
            stdout="Pixel 8\n",
            stderr="",
        )
        with mock.patch("astronverse.mobile.mobile._run_adb", return_value=fake_proc) as m_run:
            res = MobileDevice.run_adb_command(
                command="adb shell getprop ro.product.model",
                serial="emu-5554",
                timeout=15,
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["returncode"], 0)
            self.assertEqual(res["stdout"], "Pixel 8")
            m_run.assert_called_once_with(
                ["shell", "getprop", "ro.product.model"],
                adb_path="adb",
                serial="emu-5554",
                timeout=15,
                check=False,
            )

    def test_run_adb_command_nonzero_returns_ok_false(self) -> None:
        fake_proc = subprocess.CompletedProcess(args=["adb", "shell", "bad"], returncode=1, stdout="", stderr="not found")
        with mock.patch("astronverse.mobile.mobile._run_adb", return_value=fake_proc):
            res = MobileDevice.run_adb_command(command="shell bad", serial="dev1")
            self.assertFalse(res["ok"])
            self.assertEqual(res["returncode"], 1)
            self.assertEqual(res["stderr"], "not found")

    def test_wake_screen_from_asleep_with_unlock_and_keep_awake(self) -> None:
        calls: list[list[str]] = []

        def fake_run(args, adb_path="adb", serial="", timeout=30, check=True):
            calls.append(args)
            if args == ["shell", "dumpsys", "power"]:
                return subprocess.CompletedProcess(args, 0, "mWakefulness=Asleep\n", "")
            return subprocess.CompletedProcess(args, 0, "", "")

        with mock.patch("astronverse.mobile.mobile._run_adb", side_effect=fake_run):
            res = MobileDevice.wake_screen(serial="dev1", unlock=True, pin="1234", keep_awake=True)

        self.assertTrue(res["ok"])
        self.assertFalse(res["was_awake"])
        self.assertTrue(res["woke_up"])
        self.assertTrue(res["unlocked"])
        self.assertTrue(res["keep_awake"])
        self.assertIn(["shell", "input", "keyevent", "KEYCODE_WAKEUP"], calls)
        self.assertIn(["shell", "wm", "dismiss-keyguard"], calls)
        self.assertIn(["shell", "input", "text", "1234"], calls)
        self.assertIn(["shell", "svc", "power", "stayon", "usb"], calls)

    def test_wake_screen_already_awake_skips_wakeup(self) -> None:
        calls: list[list[str]] = []

        def fake_run(args, adb_path="adb", serial="", timeout=30, check=True):
            calls.append(args)
            return subprocess.CompletedProcess(args, 0, "mWakefulness=Awake\n", "")

        with mock.patch("astronverse.mobile.mobile._run_adb", side_effect=fake_run):
            res = MobileDevice.wake_screen(serial="dev1", unlock=False)

        self.assertTrue(res["was_awake"])
        self.assertFalse(res["woke_up"])
        self.assertNotIn(["shell", "input", "keyevent", "KEYCODE_WAKEUP"], calls)

    def test_evaluate_ui_xpath_supports_node_and_class_shorthand(self) -> None:
        m1 = evaluate_ui_xpath(PAGE_1_XML, "//node[@resource-id='com.shop:id/title']")
        self.assertEqual([n["text"] for n in m1], ["商品A", "商品B"])

        m2 = evaluate_ui_xpath(PAGE_1_XML, "//android.widget.TextView[contains(@text, '商品')]")
        self.assertEqual([n["text"] for n in m2], ["商品A", "商品B"])

        m3 = evaluate_ui_xpath(PAGE_1_XML, "//*[@text='确定' and @clickable='true']")
        self.assertEqual(len(m3), 1)
        self.assertEqual(m3[0]["center"], [250, 1750])

    def test_compute_safe_swipe_coords_avoids_occlusion(self) -> None:
        # Top banner [0, 0, 1080, 500], bottom bar [0, 1500, 1080, 420]
        occlusions = [{"bbox": [0, 0, 1080, 500]}, {"bbox": [0, 1500, 1080, 420]}]
        x1, y1, x2, y2 = _compute_safe_swipe_coords(1080, 1920, "上", occlusions)
        self.assertEqual(x1, 540)
        self.assertEqual(x2, 540)
        self.assertLessEqual(y1, 1488)
        self.assertGreaterEqual(y2, 512)
        self.assertGreater(y1, y2)

    def test_lazy_load_xpath_deduplicates_and_stops_early(self) -> None:
        xml_seq = [PAGE_1_XML, PAGE_2_XML, PAGE_2_XML]
        with (
            mock.patch("astronverse.mobile.mobile._get_screen_size", return_value=(1080, 1920)),
            mock.patch("astronverse.mobile.mobile._dump_ui_hierarchy_xml", side_effect=xml_seq),
            mock.patch.object(MobileDevice, "swipe", return_value=True) as m_swipe,
        ):
            items = MobileDevice.lazy_load_xpath(
                serial="dev1",
                xpath="//node[@resource-id='com.shop:id/title']",
                direction="上",
                speed_ms=400,
                max_scrolls=5,
                wait_ms=0,
            )

        self.assertEqual([i["text"] for i in items], ["商品A", "商品B", "商品C"])
        self.assertEqual(m_swipe.call_count, 2)

    def test_lazy_load_elements_deduplicates_and_filters(self) -> None:
        xml_seq = [PAGE_1_XML, PAGE_2_XML, PAGE_2_XML]
        with (
            mock.patch("astronverse.mobile.mobile._get_screen_size", return_value=(1080, 1920)),
            mock.patch("astronverse.mobile.mobile._dump_ui_hierarchy_xml", side_effect=xml_seq),
            mock.patch.object(MobileDevice, "swipe", return_value=True),
        ):
            items = MobileDevice.lazy_load_elements(
                serial="dev1",
                resource_id="com.shop:id/title",
                direction="up",
                max_scrolls=5,
                wait_ms=0,
            )

        self.assertEqual([i["text"] for i in items], ["商品A", "商品B", "商品C"])

    def test_click_modes_single_double_long_press(self) -> None:
        with mock.patch.object(MobileDevice, "tap", return_value=True) as m_tap:
            r1 = MobileDevice.click(serial="dev1", x=100, y=200, offset_x=5, offset_y=-10)
            self.assertEqual(r1["point"], [105, 190])
            m_tap.assert_called_once_with(serial="dev1", x=105, y=190, adb_path="adb")

        elem = {"text": "OK", "center": [300, 400]}
        with mock.patch.object(MobileDevice, "tap", return_value=True) as m_tap:
            r2 = MobileDevice.click(serial="dev1", click_type="double", element=elem)
            self.assertEqual(r2["click_type"], "double")
            self.assertEqual(m_tap.call_count, 2)

        with (
            mock.patch("astronverse.mobile.mobile._dump_ui_hierarchy_xml", return_value=PAGE_1_XML),
            mock.patch.object(MobileDevice, "swipe", return_value=True) as m_swipe,
        ):
            r3 = MobileDevice.click(
                serial="dev1",
                click_type="long_press",
                xpath="//*[@text='确定']",
                duration_ms=1000,
            )
            self.assertEqual(r3["point"], [250, 1750])
            m_swipe.assert_called_once_with(
                serial="dev1",
                x1=250,
                y1=1750,
                x2=250,
                y2=1750,
                duration_ms=1000,
                adb_path="adb",
            )

    def test_scroll_long_screenshot_stitches_and_stops_at_bottom(self) -> None:
        canvas = _make_striped_canvas(width=200, total_height=560)
        # 3 overlapping viewports of height 300: [0..300], [130..430], [260..560], then repeat bottom
        viewports = [
            canvas.crop((0, 0, 200, 300)),
            canvas.crop((0, 130, 200, 430)),
            canvas.crop((0, 260, 200, 560)),
            canvas.crop((0, 260, 200, 560)),
        ]
        idx_box = {"i": 0}

        def fake_screenshot(serial, output_path, adb_path="adb"):
            im = viewports[min(idx_box["i"], len(viewports) - 1)]
            idx_box["i"] += 1
            im.save(output_path)
            return output_path

        with tempfile.TemporaryDirectory() as tmpdir:
            out_file = Path(tmpdir) / "longshot.png"
            with (
                mock.patch("astronverse.mobile.mobile._get_screen_size", return_value=(200, 300)),
                mock.patch.object(MobileDevice, "take_screenshot", side_effect=fake_screenshot),
                mock.patch.object(MobileDevice, "swipe", return_value=True),
            ):
                res = MobileDevice.scroll_long_screenshot(
                    serial="dev1",
                    output_path=str(out_file),
                    scroll_count="",
                    stitch_algorithm=0,
                    wait_ms=0,
                    max_scrolls=10,
                )

            self.assertTrue(res["ok"])
            self.assertTrue(out_file.exists())
            self.assertEqual(res["frames"], 3)
            self.assertEqual(res["width"], 200)
            # Stitched height should closely match original 560px canvas
            self.assertAlmostEqual(res["height"], 560, delta=6)

            # Also verify algorithm=2 (fixed ratio)
            stitched_fixed = _stitch_vertical_images(viewports[:2], algorithm=2)
            self.assertEqual(stitched_fixed.size[0], 200)
            self.assertGreater(stitched_fixed.size[1], 300)


if __name__ == "__main__":
    unittest.main()
