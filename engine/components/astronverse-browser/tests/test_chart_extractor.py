"""获取图表元素数据指令集单元测试。"""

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

from astronverse.browser.core.chart_extractor import ChartDataExtractor  # noqa: E402


class TestChartDataExtractor(unittest.TestCase):
    def test_extract_line_bar_chart_echarts(self):
        def fake_js(code: str):
            self.assertIn("__findEChartsInstance", code)
            return {
                "found": True,
                "engine": "echarts",
                "title": "月度销售额",
                "x_axis": ["1月", "2月", "3月"],
                "series": [
                    {"name": "线上", "type": "line", "data": [100, 150, 200]},
                    {"name": "线下", "type": "bar", "data": [80, 90, 120]},
                ],
                "tooltips": [],
            }

        res = ChartDataExtractor.extract_line_bar_chart(None, selector="#sales-chart", js_executor=fake_js)
        self.assertEqual(res["chart_type"], "line_bar")
        self.assertEqual(res["engine"], "echarts")
        self.assertEqual(res["title"], "月度销售额")
        self.assertEqual(len(res["rows"]), 3)
        self.assertEqual(res["rows"][1], {"category": "2月", "线上": 150, "线下": 90})

    def test_extract_pie_chart_auto_percent(self):
        def fake_js(code: str):
            return {
                "found": True,
                "engine": "echarts",
                "title": "渠道占比",
                "slices": [
                    {"name": "淘宝", "value": 60},
                    {"name": "京东", "value": 30},
                    {"name": "拼多多", "value": 10},
                ],
                "tooltips": [],
            }

        res = ChartDataExtractor.extract_pie_chart(None, selector="#pie-chart", js_executor=fake_js)
        self.assertEqual(res["chart_type"], "pie")
        self.assertEqual(res["total"], 100.0)
        self.assertEqual(res["slices"][0]["percent"], 60.0)
        self.assertEqual(res["slices"][1]["percent"], 30.0)
        self.assertEqual(res["slices"][2]["percent"], 10.0)

    def test_tooltip_sweep_fallback_and_missing_error(self):
        def fake_tooltip_js(code: str):
            return {
                "found": True,
                "engine": "tooltip_sweep",
                "title": "",
                "x_axis": [],
                "series": [],
                "tooltips": ["1月: 100", "2月: 150"],
            }

        res = ChartDataExtractor.extract_line_bar_chart(
            None,
            selector="canvas.chart",
            extract_mode="tooltip",
            js_executor=fake_tooltip_js,
        )
        self.assertEqual(res["engine"], "tooltip_sweep")
        self.assertEqual(res["tooltips"], ["1月: 100", "2月: 150"])

        with self.assertRaises(LookupError):
            ChartDataExtractor.extract_pie_chart(
                None,
                selector="#none",
                js_executor=lambda _: {"found": False, "error": "未找到饼状图元素"},
            )


if __name__ == "__main__":
    unittest.main()
