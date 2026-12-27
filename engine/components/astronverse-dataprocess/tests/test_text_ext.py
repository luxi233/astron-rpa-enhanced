"""Unit tests for TextExt (16 text extension utility instructions)."""

import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
for extra in (
    ROOT / "engine/shared/astronverse-baseline/src",
    ROOT / "engine/shared/astronverse-actionlib/src",
    ROOT / "engine/components/astronverse-dataprocess/src",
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

from astronverse.dataprocess.text_ext import TextExt  # noqa: E402


class TestTextExt(unittest.TestCase):
    def test_numerals_and_numbers(self):
        # 1. arabic_to_chinese
        self.assertEqual(TextExt.arabic_to_chinese(number=12345, style="lower"), "一万二千三百四十五")
        self.assertEqual(TextExt.arabic_to_chinese(number=123.45, style="rmb"), "壹佰贰拾叁元肆角伍分")

        # 2. chinese_to_arabic
        self.assertEqual(TextExt.chinese_to_arabic(text="一万二千三百四十五"), 12345)
        self.assertAlmostEqual(TextExt.chinese_to_arabic(text="壹佰贰拾叁元肆角伍分"), 123.45)

        # 12. round_number (true half-up)
        self.assertEqual(TextExt.round_number(number=2.5, digits=0), 3)
        self.assertAlmostEqual(TextExt.round_number(number=3.145, digits=2), 3.15)

        # 13. truncate_decimal
        self.assertEqual(TextExt.truncate_decimal(number=3.9, mode="trunc"), 3)
        self.assertEqual(TextExt.truncate_decimal(number=3.1, mode="ceil"), 4)
        self.assertEqual(TextExt.truncate_decimal(number=-3.1, mode="floor"), -4)

        # 14. convert_number_percent
        self.assertEqual(TextExt.convert_number_percent(value=0.256, mode="auto", decimals=1), "25.6%")
        self.assertAlmostEqual(TextExt.convert_number_percent(value="25.6%", mode="auto"), 0.256)

    def test_text_ops_punctuation_diff_address_translate_random(self):
        # 3, 4, 5
        self.assertEqual(TextExt.merge_lines_to_one(text="a\n\nb\nc", separator=","), "a,b,c")
        self.assertEqual(TextExt.concat_texts(items=["x", "y"], separator="-", prefix="[", suffix="]"), "[x-y]")
        self.assertEqual(TextExt.remove_blank_lines(text="line1\n   \nline2\n"), "line1\nline2")

        # 6, 7, 8
        self.assertEqual(TextExt.en_to_zh_punctuation(text='Hello,"world"!'), "Hello，“world”！")
        self.assertEqual(TextExt.zh_to_en_punctuation(text="你好，“世界”！"), '你好,"世界"!')
        self.assertEqual(TextExt.fullwidth_to_halfwidth(text="ＡＢＣ１２３　！"), "ABC123 !")

        # 9, 10
        cmp_res = TextExt.compare_texts(text_a="hello\nworld", text_b="hello\nRPA")
        self.assertFalse(cmp_res["equal"])
        self.assertEqual(cmp_res["added"], ["RPA"])
        self.assertEqual(cmp_res["removed"], ["world"])

        sim = TextExt.match_similar_text(query="上海浦东", candidates=["北京朝阳", "上海市浦东新区", "广州天河"])
        self.assertEqual(sim["best_match"], "上海市浦东新区")

        # 11. split_china_address
        addr1 = TextExt.split_china_address(address="浙江省杭州市余杭区文一西路969号")
        self.assertEqual(addr1["province"], "浙江省")
        self.assertEqual(addr1["city"], "杭州市")
        self.assertEqual(addr1["district"], "余杭区")
        self.assertEqual(addr1["detail"], "文一西路969号")

        addr2 = TextExt.split_china_address(address="北京市朝阳区建国门外大街1号")
        self.assertEqual(addr2["province"], "北京市")
        self.assertEqual(addr2["city"], "北京市")
        self.assertEqual(addr2["district"], "朝阳区")

        # 15. zh_en_translate
        tr = TextExt.zh_en_translate(text="你好世界", provider="offline")
        self.assertEqual(tr["translated_text"], "Hello World")

        # 16. generate_random_string
        r1 = TextExt.generate_random_string(length=12, seed=42)
        self.assertEqual(len(r1), 12)
        self.assertEqual(r1, TextExt.generate_random_string(length=12, seed=42))


if __name__ == "__main__":
    unittest.main()
