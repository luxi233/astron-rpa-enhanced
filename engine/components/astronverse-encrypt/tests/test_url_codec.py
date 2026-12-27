"""Unit tests for UrlCodecExt (URL encode & decode instructions)."""

import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
for extra in (
    ROOT / "engine/shared/astronverse-baseline/src",
    ROOT / "engine/shared/astronverse-actionlib/src",
    ROOT / "engine/components/astronverse-encrypt/src",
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

from astronverse.encrypt.url_codec import UrlCodecExt  # noqa: E402


class TestUrlCodecExt(unittest.TestCase):
    def test_url_encode_and_decode(self):
        raw = "星辰 RPA/测试?q=hello world&k=1"
        enc = UrlCodecExt.url_encode(text=raw)
        self.assertIn("%E6%98%9F%E8%BE%B0", enc)
        self.assertIn("%20", enc)
        self.assertEqual(UrlCodecExt.url_decode(text=enc), raw)

        # quote_plus & unquote_plus
        enc_plus = UrlCodecExt.url_encode(text="hello world", plus_for_space=True)
        self.assertEqual(enc_plus, "hello+world")
        self.assertEqual(UrlCodecExt.url_decode(text=enc_plus, plus_as_space=True), "hello world")

        # preserve_url_structure
        path_sample = "/api/路径?q=中文 1&page=2"
        enc_struct = UrlCodecExt.url_encode(text=path_sample, preserve_url_structure=True)
        self.assertTrue(enc_struct.startswith("/api/"))
        self.assertIn("?q=", enc_struct)
        self.assertEqual(UrlCodecExt.url_decode(text=enc_struct), path_sample)

        # recursive decode
        double_enc = UrlCodecExt.url_encode(text=UrlCodecExt.url_encode(text="中文"))
        self.assertEqual(UrlCodecExt.url_decode(text=double_enc, recursive=True), "中文")


if __name__ == "__main__":
    unittest.main()
