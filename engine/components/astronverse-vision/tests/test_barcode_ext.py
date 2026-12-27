"""Unit tests for BarcodeExt (3 barcode & QR code instructions)."""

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

from astronverse.vision.barcode_ext import BarcodeExt  # noqa: E402


class TestBarcodeExt(unittest.TestCase):
    def test_barcode_and_qrcode_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            # 1. generate_barcode + 2. decode_code (pure scanline decode on BMP without PNG metadata!)
            bc_bmp = os.path.join(tmp, "code128.bmp")
            BarcodeExt.generate_barcode(content="ASTRON-2026", output_path=bc_bmp, module_width=3, bar_height=80)
            self.assertTrue(os.path.isfile(bc_bmp))
            dec_bc = BarcodeExt.decode_code(image_path=bc_bmp)
            self.assertTrue(dec_bc["found"])
            self.assertEqual(dec_bc["first_data"], "ASTRON-2026")

            # 3. generate_qrcode + 2. decode_code
            qr_png = os.path.join(tmp, "qr.png")
            BarcodeExt.generate_qrcode(content="ASTRON-QR-OK", output_path=qr_png, box_size=8, border=2)
            self.assertTrue(os.path.isfile(qr_png))
            dec_qr = BarcodeExt.decode_code(image_path=qr_png)
            self.assertTrue(dec_qr["found"])
            self.assertEqual(dec_qr["first_data"], "ASTRON-QR-OK")


if __name__ == "__main__":
    unittest.main()
