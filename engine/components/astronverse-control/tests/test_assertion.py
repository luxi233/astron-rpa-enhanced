"""断言指令集单元测试。"""

from __future__ import annotations

import sys
import tempfile
import types
import unittest
from pathlib import Path

CTRL_SRC = Path(__file__).resolve().parents[1] / "src"
if CTRL_SRC.exists() and str(CTRL_SRC) not in sys.path:
    sys.path.insert(0, str(CTRL_SRC))

try:
    from astronverse.actionlib.atomic import atomicMg as _atomic_mg  # noqa: F401
except Exception:
    actionlib_mod = types.ModuleType("astronverse.actionlib")

    class _AtomicFormType:
        class _Val:
            def __init__(self, value):
                self.value = value

        SELECT = _Val("SELECT")

    class _AtomicFormTypeMeta:
        def __init__(self, *args, **kwargs):
            pass

    actionlib_mod.AtomicFormType = _AtomicFormType
    actionlib_mod.AtomicFormTypeMeta = _AtomicFormTypeMeta

    atomic_mod = types.ModuleType("astronverse.actionlib.atomic")

    class _DummyAtomicMg:
        @staticmethod
        def param(*args, **kwargs):
            return {"args": args, "kwargs": kwargs}

        @staticmethod
        def atomic(*args, **kwargs):
            def _decorator(fn):
                return fn
            return _decorator

    atomic_mod.atomicMg = _DummyAtomicMg
    sys.modules["astronverse.actionlib"] = actionlib_mod
    sys.modules["astronverse.actionlib.atomic"] = atomic_mod

from astronverse.control.assertion import Assertion  # noqa: E402


class TestAssertion(unittest.TestCase):
    def test_assert_condition(self):
        self.assertTrue(Assertion.assert_condition(10, "gt", "2")["passed"])
        self.assertTrue(Assertion.assert_condition("Astron RPA", "contains", "rpa", case_sensitive=False)["passed"])
        self.assertTrue(Assertion.assert_condition("order-2026", "regex", r"^order-\d{4}$")["passed"])
        self.assertTrue(Assertion.assert_condition("b", "in", ["a", "b", "c"])["passed"])
        self.assertTrue(Assertion.assert_condition(True, "is_true")["passed"])

        res_no_raise = Assertion.assert_condition(1, "eq", 2, message="数值不相等", raise_on_fail=False)
        self.assertFalse(res_no_raise["passed"])
        self.assertEqual(res_no_raise["message"], "数值不相等")

        with self.assertRaises(AssertionError) as cm:
            Assertion.assert_condition(1, "eq", 2, message="自定义失败提示")
        self.assertIn("自定义失败提示", str(cm.exception))

    def test_assert_empty(self):
        self.assertTrue(Assertion.assert_empty("", expect_mode="is_empty")["passed"])
        self.assertTrue(Assertion.assert_empty("   ", expect_mode="is_empty", strip_whitespace=True)["passed"])
        self.assertTrue(Assertion.assert_empty("   ", expect_mode="not_empty", strip_whitespace=False)["passed"])
        self.assertTrue(Assertion.assert_empty([], expect_mode="is_empty")["passed"])
        self.assertTrue(Assertion.assert_empty({"k": 1}, expect_mode="not_empty")["passed"])

        with self.assertRaises(AssertionError):
            Assertion.assert_empty(None, expect_mode="not_empty")

    def test_assert_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            empty_file = root / "empty.txt"
            empty_file.write_text("", encoding="utf-8")
            data_file = root / "data.txt"
            data_file.write_text("hello", encoding="utf-8")
            empty_dir = root / "empty_dir"
            empty_dir.mkdir()
            missing = root / "missing.txt"

            self.assertTrue(Assertion.assert_path(str(data_file), target_type="file", expect_mode="exists")["passed"])
            self.assertTrue(Assertion.assert_path(str(data_file), target_type="file", expect_mode="non_empty")["passed"])
            self.assertTrue(Assertion.assert_path(str(empty_file), target_type="file", expect_mode="empty")["passed"])
            self.assertTrue(Assertion.assert_path(str(empty_dir), target_type="folder", expect_mode="empty")["passed"])
            self.assertTrue(Assertion.assert_path(str(root), target_type="folder", expect_mode="non_empty")["passed"])
            self.assertTrue(Assertion.assert_path(str(missing), target_type="file", expect_mode="not_exists")["passed"])

            with self.assertRaises(AssertionError):
                Assertion.assert_path(str(missing), target_type="file", expect_mode="exists")

    def test_assert_element_object_and_dom_polling(self):
        el_dict = {
            "exists": True,
            "visible": True,
            "text": "提交成功",
            "attributes": {"data-status": "ok"},
        }
        self.assertTrue(Assertion.assert_element(element=el_dict, expect_mode="visible")["passed"])
        self.assertTrue(Assertion.assert_element(element=el_dict, expect_mode="text_contains", expected_value="成功")["passed"])
        self.assertTrue(
            Assertion.assert_element(element=el_dict, expect_mode="attr_equals", attr_name="data-status", expected_value="ok")["passed"]
        )
        self.assertTrue(Assertion.assert_element(element=None, expect_mode="not_exists")["passed"])

        # 模拟轮询直到元素出现
        calls = {"n": 0}

        def fake_js(code: str):
            calls["n"] += 1
            if calls["n"] < 2:
                return {"exists": False, "visible": False, "text": "", "attributes": {}}
            return {"exists": True, "visible": True, "text": "已完成", "attributes": {}}

        res = Assertion.assert_element(
            selector="//div[@id='status']",
            expect_mode="text_equals",
            expected_value="已完成",
            timeout=1.0,
            js_executor=fake_js,
        )
        self.assertTrue(res["passed"])
        self.assertGreaterEqual(calls["n"], 2)

        with self.assertRaises(AssertionError):
            Assertion.assert_element(element=el_dict, expect_mode="text_equals", expected_value="失败")


if __name__ == "__main__":
    unittest.main()
