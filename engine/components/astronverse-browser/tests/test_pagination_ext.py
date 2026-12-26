"""翻页扩展 翻页器(XPath) 单元测试。"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

BROWSER_SRC = Path(__file__).resolve().parents[1] / "src"
if BROWSER_SRC.exists() and str(BROWSER_SRC) not in sys.path:
    sys.path.insert(0, str(BROWSER_SRC))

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

from astronverse.browser.core.pagination_ext import PaginationExt  # noqa: E402


class TestPaginationExt(unittest.TestCase):
    def test_next_button_multi_page_stops_on_disabled(self):
        pages = [["A1", "A2"], ["B1", "B2"], ["C1"]]
        state = {"page": 0}

        def fake_js(code: str):
            if "return __xpTexts(" in code:
                return pages[state["page"]]
            if state["page"] >= len(pages) - 1:
                return {"status": "button_disabled"}
            state["page"] += 1
            return {"status": "clicked"}

        visited = []
        res = PaginationExt.paginate_xpath(
            None,
            next_xpath="//button[@class='next']",
            max_pages=5,
            wait_after_click=0.0,
            content_xpath="//div[@class='item']",
            js_executor=fake_js,
            on_page=lambda p, items: visited.append((p, items)),
        )
        self.assertFalse(res["has_next"])
        self.assertTrue(res["clicked"])
        self.assertEqual(res["current_page"], 3)
        self.assertEqual(res["pages_visited"], 2)
        self.assertEqual(res["stop_reason"], "button_disabled")
        self.assertEqual(res["collected_items"], ["A1", "A2", "B1", "B2", "C1"])
        self.assertEqual(len(visited), 3)

    def test_page_input_and_number_template_modes(self):
        seen_codes = []

        def fake_js(code: str):
            seen_codes.append(code)
            return {"status": "clicked"}

        r1 = PaginationExt.paginate_xpath(
            None,
            pagination_mode="page_input",
            input_xpath="//input[@class='pager-input']",
            jump_button_xpath="//button[text()='跳转']",
            start_page=2,
            max_pages=1,
            wait_after_click=0.0,
            js_executor=fake_js,
        )
        self.assertTrue(r1["has_next"])
        self.assertEqual(r1["current_page"], 3)
        self.assertIn('"3"', seen_codes[-1])

        r2 = PaginationExt.paginate_xpath(
            None,
            pagination_mode="page_number_click",
            page_xpath_template="//li[text()='{page}']",
            start_page=4,
            max_pages=1,
            wait_after_click=0.0,
            js_executor=fake_js,
        )
        self.assertTrue(r2["has_next"])
        self.assertEqual(r2["current_page"], 5)
        self.assertIn("//li[text()='5']", seen_codes[-1])

    def test_content_unchanged_stops_early(self):
        def fake_js(code: str):
            if "return __xpTexts(" in code:
                return ["same-item"]
            return {"status": "clicked"}

        res = PaginationExt.paginate_xpath(
            None,
            next_xpath="//a[@rel='next']",
            max_pages=5,
            wait_after_click=0.0,
            content_xpath="//li",
            js_executor=fake_js,
        )
        self.assertEqual(res["stop_reason"], "content_unchanged")
        self.assertEqual(res["pages_visited"], 1)


if __name__ == "__main__":
    unittest.main()
