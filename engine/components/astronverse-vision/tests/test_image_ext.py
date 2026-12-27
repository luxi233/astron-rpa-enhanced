"""Unit tests for ImageExt (21 image extension instructions)."""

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
    ROOT / "engine/components/astronverse-vision/src",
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

from astronverse.vision.image_ext import ImageExt  # noqa: E402


class TestImageExt(unittest.TestCase):
    def test_all_21_image_ext_instructions(self):
        with tempfile.TemporaryDirectory() as tmp:
            # Create a base 80x60 image with white border and red center box
            src_path = os.path.join(tmp, "sample.png")
            img = Image.new("RGB", (80, 60), (255, 255, 255))
            draw = ImageDraw.Draw(img)
            draw.rectangle([20, 15, 60, 45], fill=(220, 40, 40))
            img.save(src_path, dpi=(150, 150))

            # 1. get_dpi & 14. set_dpi
            dpi1 = ImageExt.get_dpi(image_path=src_path)
            self.assertAlmostEqual(dpi1["dpi_x"], 150.0, places=0)
            dpi_out = os.path.join(tmp, "dpi300.png")
            ImageExt.set_dpi(image_path=src_path, output_path=dpi_out, dpi_x=300)
            self.assertAlmostEqual(ImageExt.get_dpi(image_path=dpi_out)["dpi_x"], 300.0, places=0)

            # 2, 3, 4. resize_by_pixels, resize_by_ratio, get_dimensions
            dim = ImageExt.get_dimensions(image_path=src_path)
            self.assertEqual((dim["width"], dim["height"]), (80, 60))

            px_out = os.path.join(tmp, "px.png")
            ImageExt.resize_by_pixels(image_path=src_path, output_path=px_out, width=40, height=30)
            self.assertEqual(ImageExt.get_dimensions(image_path=px_out)["width"], 40)

            ratio_out = os.path.join(tmp, "ratio.png")
            ImageExt.resize_by_ratio(image_path=src_path, output_path=ratio_out, scale=0.5)
            self.assertEqual(ImageExt.get_dimensions(image_path=ratio_out)["height"], 30)

            # 5. convert_format
            jpg_out = os.path.join(tmp, "converted.jpg")
            ImageExt.convert_format(image_path=src_path, output_path=jpg_out, target_format="JPEG")
            self.assertEqual(ImageExt.get_dimensions(image_path=jpg_out)["format"], "JPEG")

            # 6, 7, 10. split_by_size, crop_image, split_equal_grid
            tiles = ImageExt.split_by_size(image_path=src_path, output_dir=os.path.join(tmp, "tiles"), tile_width=40, tile_height=30)
            self.assertEqual(len(tiles), 4)

            crop_out = os.path.join(tmp, "crop.png")
            ImageExt.crop_image(image_path=src_path, output_path=crop_out, left=10, top=10, width=30, height=20)
            self.assertEqual((ImageExt.get_dimensions(image_path=crop_out)["width"], ImageExt.get_dimensions(image_path=crop_out)["height"]), (30, 20))

            grid = ImageExt.split_equal_grid(image_path=src_path, output_dir=os.path.join(tmp, "grid"), rows=2, cols=3)
            self.assertEqual(len(grid), 6)

            # 8, 9. stitch_images, overlay_layer
            stitched = os.path.join(tmp, "stitched.png")
            ImageExt.stitch_images(image_paths=[src_path, src_path], output_path=stitched, direction="horizontal", spacing=10)
            self.assertEqual(ImageExt.get_dimensions(image_path=stitched)["width"], 170)

            ov_out = os.path.join(tmp, "overlay.png")
            ImageExt.overlay_layer(base_image_path=src_path, overlay_image_path=px_out, output_path=ov_out, x=5, y=5, opacity=0.7)
            self.assertTrue(os.path.isfile(ov_out))

            # 11. trim_border
            trim_out = os.path.join(tmp, "trimmed.png")
            ImageExt.trim_border(image_path=src_path, output_path=trim_out, tolerance=5)
            td = ImageExt.get_dimensions(image_path=trim_out)
            self.assertLess(td["width"], 80)
            self.assertLess(td["height"], 60)

            # 12, 13. add_image_watermark, add_text_watermark
            wm_img_out = os.path.join(tmp, "wm_img.png")
            ImageExt.add_image_watermark(image_path=src_path, watermark_path=px_out, output_path=wm_img_out)
            self.assertTrue(os.path.isfile(wm_img_out))

            wm_txt_out = os.path.join(tmp, "wm_txt.png")
            ImageExt.add_text_watermark(image_path=src_path, text="ASTRON", output_path=wm_txt_out, color="#000000")
            self.assertTrue(os.path.isfile(wm_txt_out))

            # 15. compare_similarity
            sim_same = ImageExt.compare_similarity(image_path_a=src_path, image_path_b=src_path)
            self.assertAlmostEqual(sim_same["similarity"], 1.0, places=4)

            # 16. save_clipboard_image (offline stub)
            cb_out = os.path.join(tmp, "clip.png")
            ImageExt.save_clipboard_image(output_path=cb_out, _clipboard_grabber=lambda: Image.new("RGB", (16, 16), (0, 128, 255)))
            self.assertEqual(ImageExt.get_dimensions(image_path=cb_out)["width"], 16)

            # 17, 18. compress_image, adjust_opacity
            cmp_res = ImageExt.compress_image(image_path=src_path, output_path=os.path.join(tmp, "compressed.jpg"), quality=60)
            self.assertGreater(cmp_res["compressed_bytes"], 0)

            op_out = os.path.join(tmp, "opacity.png")
            ImageExt.adjust_opacity(image_path=src_path, output_path=op_out, opacity=0.5)
            with Image.open(op_out) as oimg:
                self.assertEqual(oimg.mode, "RGBA")
                self.assertAlmostEqual(oimg.getpixel((0, 0))[3], 127, delta=2)

            # 19. fix_extension (PNG saved with .jpg extension)
            wrong_ext = os.path.join(tmp, "wrong.jpg")
            img.save(wrong_ext, format="PNG")
            fix_res = ImageExt.fix_extension(image_path=wrong_ext, in_place=True)
            self.assertTrue(fix_res["changed"])
            self.assertTrue(fix_res["path"].endswith(".png"))

            # 20. color_to_sketch
            sketch_out = os.path.join(tmp, "sketch.png")
            ImageExt.color_to_sketch(image_path=src_path, output_path=sketch_out)
            self.assertEqual(ImageExt.get_dimensions(image_path=sketch_out)["mode"], "L")

            # 21. replace_id_photo_bg
            id_out = os.path.join(tmp, "id_blue.png")
            ImageExt.replace_id_photo_bg(image_path=src_path, output_path=id_out, new_bg_color="blue", tolerance=20)
            with Image.open(id_out) as idimg:
                # Corner background should be blue; center foreground box stays red
                self.assertEqual(idimg.getpixel((0, 0)), (67, 142, 219))
                self.assertEqual(idimg.getpixel((40, 30)), (220, 40, 40))


if __name__ == "__main__":
    unittest.main()
