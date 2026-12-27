"""Unit tests for WpsExt (embed_image_in_cell, execute_js_code)."""

from __future__ import annotations

import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path

for _mod_name in ("keyring", "loguru", "dateutil", "dateutil.parser"):
    if _mod_name not in sys.modules:
        try:
            __import__(_mod_name)
        except ModuleNotFoundError:
            _stub = types.ModuleType(_mod_name)
            if _mod_name == "loguru":
                _stub.logger = types.SimpleNamespace(
                    info=lambda *a, **k: None,
                    warning=lambda *a, **k: None,
                    error=lambda *a, **k: None,
                    debug=lambda *a, **k: None,
                )
            sys.modules[_mod_name] = _stub

REPO_ROOT = Path(__file__).resolve().parents[4]
for _rel in (
    "engine/shared/astronverse-baseline/src",
    "engine/shared/astronverse-actionlib/src",
    "engine/components/astronverse-excel/src",
):
    _p = str(REPO_ROOT / _rel)
    if _p not in sys.path:
        sys.path.insert(0, _p)

import openpyxl  # noqa: E402
from PIL import Image  # noqa: E402
from astronverse.excel.wps_ext import WpsExt  # noqa: E402


class TestWpsExt(unittest.TestCase):
    def test_embed_image_in_cell_openpyxl(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wb_path = Path(tmp) / "sheet.xlsx"
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = "Sheet1"
            ws["A1"] = "Logo"
            wb.save(str(wb_path))
            wb.close()

            img_path = Path(tmp) / "logo.png"
            Image.new("RGB", (64, 64), color=(30, 120, 220)).save(str(img_path))

            res = WpsExt.embed_image_in_cell(
                excel=str(wb_path),
                cell="B2",
                image_path=str(img_path),
                fit_cell=True,
                col_width=18,
                row_height=72,
                wps_dispimg_formula=True,
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["cell"], "B2")
            self.assertTrue(res["dispimg_id"].startswith("ID_"))

            wb2 = openpyxl.load_workbook(str(wb_path))
            try:
                ws2 = wb2["Sheet1"]
                self.assertEqual(len(ws2._images), 1)
                self.assertIn("=DISPIMG(", str(ws2["B2"].value))
            finally:
                wb2.close()

    def test_execute_js_code_custom_and_node(self) -> None:
        res_custom = WpsExt.execute_js_code(
            js_code="return args[0] + args[1];",
            args=[3, 4],
            _runner=lambda **kw: sum(kw["args"]),
        )
        self.assertTrue(res_custom["ok"])
        self.assertEqual(res_custom["result"], 7)

        if shutil.which("node"):
            res_node = WpsExt.execute_js_code(
                js_code="console.log('hi wps'); return { sum: args[0] + args[1] };",
                args=[10, 25],
            )
            self.assertTrue(res_node["ok"])
            self.assertEqual(res_node["mode"], "node")
            self.assertEqual(res_node["stdout"], "hi wps")
            self.assertEqual(res_node["result"], {"sum": 35})


if __name__ == "__main__":
    unittest.main()
