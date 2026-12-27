"""Unit tests for PptExt (12 PowerPoint extension instructions)."""

import os
import sys
import tempfile
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
for extra in (
    ROOT / "engine/shared/astronverse-baseline/src",
    ROOT / "engine/shared/astronverse-actionlib/src",
    ROOT / "engine/components/astronverse-ppt/src",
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

from PIL import Image  # noqa: E402
from pptx import Presentation  # noqa: E402
from astronverse.ppt.ppt_ext import PptExt  # noqa: E402


class TestPptExt(unittest.TestCase):
    def test_full_12_command_workflow(self):
        with tempfile.TemporaryDirectory() as tmp:
            pptx_path = os.path.join(tmp, "demo.pptx")
            img_path = os.path.join(tmp, "logo.png")
            Image.new("RGB", (80, 40), color=(30, 120, 220)).save(img_path)

            # 1. launch_ppt
            ppt = PptExt.launch_ppt(file_path=pptx_path, create_if_missing=True)
            self.assertEqual(ppt["status"], "open")

            # 2. add_slide (x3)
            PptExt.add_slide(ppt=ppt, layout_index=0)
            PptExt.add_slide(ppt=ppt, layout_index=6)
            s3 = PptExt.add_slide(ppt=ppt, layout_index=6)
            self.assertEqual(s3["slide_count"], 3)

            # 3. delete_slide
            del_res = PptExt.delete_slide(ppt=ppt, slide_index=3)
            self.assertEqual(del_res["slide_count"], 2)

            # 4. set_slide_title
            t_res = PptExt.set_slide_title(ppt=ppt, slide_index=1, title="Q4 Report {{YEAR}}", color_hex="#112233")
            self.assertEqual(t_res["slide_index"], 1)

            # 5. add_text_to_slide
            PptExt.add_text_to_slide(ppt=ppt, slide_index=1, text="Summary for {{YEAR}}", font_size=16)

            # 6. replace_slide_text
            r_res = PptExt.replace_slide_text(ppt=ppt, old_text="{{YEAR}}", new_text="2026", slide_index=1)
            self.assertEqual(r_res["replacements"], 2)

            # 7. add_image_to_slide
            img_res = PptExt.add_image_to_slide(ppt=ppt, slide_index=1, image_path=img_path, width_cm=4.0)
            self.assertEqual(img_res["slide_index"], 1)

            # 8. paste_to_slide (text & image)
            p1 = PptExt.paste_to_slide(ppt=ppt, slide_index=1, _clipboard_content="Pasted note")
            self.assertEqual(p1["pasted_type"], "text")
            p2 = PptExt.paste_to_slide(ppt=ppt, slide_index=1, _clipboard_content=img_path)
            self.assertEqual(p2["pasted_type"], "image")

            # 9. add_text_to_slide_table_create
            tc = PptExt.add_text_to_slide_table_create(
                ppt=ppt,
                slide_index=2,
                headers=["Region", "Status"],
                table_data=[["East", "OLD"], ["West", "OLD"]],
            )
            self.assertEqual(tc["rows"], 3)
            self.assertEqual(tc["cols"], 2)

            # 10. add_text_to_slide_table_existing
            te = PptExt.add_text_to_slide_table_existing(
                ppt=ppt,
                slide_index=2,
                table_data=[["North", "OLD"]],
                table_index=1,
                start_row=2,
                start_col=1,
            )
            self.assertEqual(te["cells_written"], 2)

            # 11. replace_slide_table_text
            tr = PptExt.replace_slide_table_text(
                ppt=ppt, old_text="OLD", new_text="DONE", slide_index=2, table_index=1
            )
            self.assertEqual(tr["replacements"], 2)
            self.assertEqual(tr["tables_affected"], 1)

            # 12. close_ppt (save)
            cl = PptExt.close_ppt(ppt=ppt, save=True)
            self.assertTrue(cl["closed"])
            self.assertTrue(cl["saved"])
            self.assertTrue(os.path.exists(pptx_path))

            # Verify persisted .pptx content
            reopened = Presentation(pptx_path)
            self.assertEqual(len(reopened.slides), 2)
            slide2_tbl = [s for s in reopened.slides[1].shapes if s.has_table][0].table
            self.assertEqual(slide2_tbl.cell(1, 0).text, "North")
            self.assertEqual(slide2_tbl.cell(1, 1).text, "DONE")
            self.assertEqual(slide2_tbl.cell(2, 1).text, "DONE")


if __name__ == "__main__":
    unittest.main()
