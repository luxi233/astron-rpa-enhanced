"""Unit tests for TranslateExt (traditional/simplified, pinyin, zh-en translation)."""

from __future__ import annotations

import sys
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
    "engine/components/astronverse-dataprocess/src",
):
    _p = str(REPO_ROOT / _rel)
    if _p not in sys.path:
        sys.path.insert(0, _p)

from astronverse.dataprocess.translate_ext import TranslateExt  # noqa: E402


class TestTranslateExt(unittest.TestCase):
    def test_convert_traditional_simplified(self) -> None:
        self.assertEqual(
            TranslateExt.convert_traditional_simplified(text="繁體中文測試", mode="t2s"),
            "繁体中文测试",
        )
        self.assertEqual(
            TranslateExt.convert_traditional_simplified(text="简体中文测试", mode="s2t"),
            "簡體中文測試",
        )

    def test_text_to_pinyin_styles(self) -> None:
        self.assertEqual(
            TranslateExt.text_to_pinyin(text="中国", style="normal", separator=" "),
            "zhong guo",
        )
        self.assertEqual(
            TranslateExt.text_to_pinyin(text="中国", style="first_letter", separator="", uppercase=True),
            "ZG",
        )
        self.assertEqual(
            TranslateExt.text_to_pinyin(text="你好", style="tone3", separator="-"),
            "ni3-hao3",
        )

    def test_translate_zh_en_custom_and_offline(self) -> None:
        res_offline = TranslateExt.translate_zh_en(text="你好世界", direction="auto", provider="offline")
        self.assertTrue(res_offline["ok"])
        self.assertEqual(res_offline["source_lang"], "zh-CN")
        self.assertEqual(res_offline["target_lang"], "en")
        self.assertEqual(res_offline["translated_text"], "Hello World")

        res_en2zh = TranslateExt.translate_zh_en(text="Printer", direction="auto", provider="offline")
        self.assertEqual(res_en2zh["source_lang"], "en")
        self.assertEqual(res_en2zh["target_lang"], "zh-CN")
        self.assertEqual(res_en2zh["translated_text"], "打印机")

        res_custom = TranslateExt.translate_zh_en(
            text="RPA",
            direction="en2zh",
            _translator=lambda txt, s, d: f"{txt}->{d}",
        )
        self.assertEqual(res_custom["translated_text"], "RPA->zh-CN")

    def test_deepl_translate_free_and_pro_endpoints(self) -> None:
        captured = {}

        def fake_http(url, headers, payload, timeout):
            captured["url"] = url
            captured["headers"] = headers
            captured["payload"] = payload
            return {
                "translations": [
                    {"detected_source_language": "EN", "text": "你好，星辰RPA"}
                ]
            }

        res_free = TranslateExt.deepl_translate(
            text="Hello Astron RPA",
            target_lang="ZH",
            api_key="test-key:fx",
            _http_client=fake_http,
        )
        self.assertTrue(res_free["ok"])
        self.assertEqual(res_free["translated_text"], "你好，星辰RPA")
        self.assertEqual(res_free["detected_source_lang"], "EN")
        self.assertIn("api-free.deepl.com", captured["url"])
        self.assertEqual(captured["headers"]["Authorization"], "DeepL-Auth-Key test-key:fx")

        TranslateExt.deepl_translate(
            text="你好",
            target_lang="EN",
            api_key="pro-key-123",
            _http_client=fake_http,
        )
        self.assertIn("api.deepl.com", captured["url"])
        self.assertEqual(captured["payload"]["target_lang"], "EN-US")


if __name__ == "__main__":
    unittest.main()
