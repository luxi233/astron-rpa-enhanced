"""Unit tests for CaptchaExt (8 captcha recognition instructions)."""

import os
import sys
import tempfile
import types
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[4]
for extra in (
    ROOT / "engine/shared/astronverse-baseline/src",
    ROOT / "engine/shared/astronverse-actionlib/src",
    ROOT / "engine/components/astronverse-verifycode/src",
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

from astronverse.verifycode.captcha_ext import CaptchaExt  # noqa: E402


class TestCaptchaExt(unittest.TestCase):
    def test_all_8_captcha_ext_instructions(self):
        with tempfile.TemporaryDirectory() as tmp:
            img_path = os.path.join(tmp, "captcha.png")
            img = Image.new("RGB", (120, 50), (255, 255, 255))
            draw = ImageDraw.Draw(img)
            # Red target character block & blue noise block
            draw.rectangle([10, 10, 40, 40], fill=(220, 30, 30))
            draw.rectangle([70, 10, 100, 40], fill=(30, 90, 220))
            img.save(img_path)

            mock_cjy = lambda url, payload, timeout: {
                "err_no": 0,
                "err_str": "OK",
                "pic_id": "998877",
                "pic_str": "AB12",
            }

            # 1. recognize_local_chaojiying
            r1 = CaptchaExt.recognize_local_chaojiying(
                image_path=img_path,
                username="u",
                password="p",
                soft_id="12345",
                _http_post=mock_cjy,
            )
            self.assertTrue(r1["success"])
            self.assertEqual(r1["code"], "AB12")

            # 8. recognize_chaojiying (bytes)
            r8 = CaptchaExt.recognize_chaojiying(
                image_source=b"fake-png-bytes",
                username="u",
                password="p",
                soft_id="12345",
                _http_post=mock_cjy,
            )
            self.assertEqual(r8["pic_id"], "998877")

            # 2. solve_slider_puzzle
            s_res = CaptchaExt.solve_slider_puzzle(
                bg_image_path=img_path,
                scale_factor=1.25,
                offset_adjust=-5,
                seed=7,
                _recognizer=lambda bg, sl: 80,
            )
            self.assertEqual(s_res["distance"], 95)
            self.assertEqual(s_res["track_sum"], 95)

            # 3. solve_click_captcha
            c_res = CaptchaExt.solve_click_captcha(
                image_path=img_path,
                raw_coords="10,20|50,30",
                origin_x=100,
                origin_y=200,
                scale_factor=1.0,
            )
            self.assertEqual(c_res["count"], 2)
            self.assertEqual((c_res["points"][0]["x"], c_res["points"][0]["y"]), (110, 220))

            # 4. solve_rotate_captcha
            rot_res = CaptchaExt.solve_rotate_captcha(
                image_path=img_path,
                track_width=360,
                angle=90,
                seed=3,
            )
            self.assertEqual(rot_res["angle"], 90.0)
            self.assertEqual(rot_res["slider_distance"], 90)
            self.assertEqual(sum(rot_res["tracks"]), 90)

            # 5. solve_reasoning_puzzle
            reas_res = CaptchaExt.solve_reasoning_puzzle(
                image_path=img_path,
                raw_answer="10,10|50,50|20,20|60,60",
            )
            self.assertEqual(reas_res["swap_count"], 2)
            self.assertEqual(reas_res["swaps"][0]["from"], {"x": 10, "y": 10})
            self.assertEqual(reas_res["swaps"][0]["to"], {"x": 50, "y": 50})

            # 6. get_screen_scale
            sc = CaptchaExt.get_screen_scale()
            self.assertGreater(sc["scale"], 0)
            self.assertGreaterEqual(sc["percent"], 50)

            # 7. highlight_captcha_color
            hl_out = os.path.join(tmp, "hl.png")
            CaptchaExt.highlight_captcha_color(
                image_path=img_path,
                output_path=hl_out,
                target_color="red",
                tolerance=60,
                binarize=True,
            )
            with Image.open(hl_out) as h_img:
                # Red region becomes black (0,0,0); blue noise becomes white (255,255,255)
                self.assertEqual(h_img.getpixel((20, 20)), (0, 0, 0))
                self.assertEqual(h_img.getpixel((85, 20)), (255, 255, 255))


if __name__ == "__main__":
    unittest.main()
