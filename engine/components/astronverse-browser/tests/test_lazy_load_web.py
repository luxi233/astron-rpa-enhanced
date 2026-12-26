"""LazyLoadWeb 单元测试。"""

from __future__ import annotations

from pathlib import Path
import sys
import types
import unittest

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

try:
    from astronverse.actionlib.atomic import atomicMg  # noqa: F401
except Exception:
    actionlib_mod = types.ModuleType("astronverse.actionlib")

    class _AtomicFormType:
        class _Val:
            def __init__(self, v):
                self.value = v

        SELECT = _Val("SELECT")

    class _AtomicFormTypeMeta:
        def __init__(self, *args, **kwargs):
            pass

    actionlib_mod.AtomicFormType = _AtomicFormType
    actionlib_mod.AtomicFormTypeMeta = _AtomicFormTypeMeta
    atomic_mod = types.ModuleType("astronverse.actionlib.atomic")

    class _AtomicMg:
        @staticmethod
        def atomic(*args, **kwargs):
            def _dec(fn):
                return fn

            return _dec

        @staticmethod
        def param(*args, **kwargs):
            return {}

    atomic_mod.atomicMg = _AtomicMg
    sys.modules.setdefault("astronverse", types.ModuleType("astronverse"))
    sys.modules["astronverse.actionlib"] = actionlib_mod
    sys.modules["astronverse.actionlib.atomic"] = atomic_mod

from astronverse.browser.core.lazy_load_web import LazyLoadWeb


class TestLazyLoadWeb(unittest.TestCase):
    def test_lazy_scroll_dedup_virtual_list(self) -> None:
        # 模拟虚拟列表：每次滚动后窗口内元素滑窗更新，存在重叠项，滚到第 3 屏后到底
        screens = [
            [{"tag": "div", "id": "1", "text": "SKU-1", "href": ""}, {"tag": "div", "id": "2", "text": "SKU-2", "href": ""}],
            [{"tag": "div", "id": "2", "text": "SKU-2", "href": ""}, {"tag": "div", "id": "3", "text": "SKU-3", "href": ""}],
            [{"tag": "div", "id": "3", "text": "SKU-3", "href": ""}, {"tag": "div", "id": "4", "text": "SKU-4", "href": ""}],
        ]
        state = {"idx": 0}

        def _fake_js(code: str):
            if "nodes.map(n => __serializeNode" in code:
                return screens[state["idx"]]
            if state["idx"] < len(screens) - 1:
                state["idx"] += 1
                return True
            return False

        texts = LazyLoadWeb.get_similar_elements_lazy(
            None,
            selector=".sku-card",
            wait_timeout=0.02,
            scroll_interval=0.0,
            extract_field="text",
            js_executor=_fake_js,
        )
        self.assertEqual(texts, ["SKU-1", "SKU-2", "SKU-3", "SKU-4"])

    def test_lazy_xpath_with_max_items_and_batch_size(self) -> None:
        screens = [
            [{"tag": "li", "id": "a", "text": "Row A", "href": "/a"}, {"tag": "li", "id": "b", "text": "Row B", "href": "/b"}],
            [{"tag": "li", "id": "c", "text": "Row C", "href": "/c"}, {"tag": "li", "id": "d", "text": "Row D", "href": "/d"}],
        ]
        state = {"idx": 0}

        def _fake_js(code: str):
            if "nodes.map(n => __serializeNode" in code:
                return screens[state["idx"]]
            if state["idx"] < len(screens) - 1:
                state["idx"] += 1
                return True
            return False

        items = LazyLoadWeb.get_similar_elements_lazy_xpath(
            None,
            xpath="//ul/li",
            max_items=3,
            wait_timeout=0.02,
            scroll_interval=0.0,
            extract_field="text",
            js_executor=_fake_js,
        )
        self.assertEqual(items, ["Row A", "Row B", "Row C"])


if __name__ == "__main__":
    unittest.main()
