"""Comprehensive unit tests for the 17 new instructions across 6 components."""

from __future__ import annotations

import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from typing import Any

# Ensure all 6 component src directories are importable
_REPO = Path(__file__).resolve().parents[4]
for _comp in (
    "astronverse-system",
    "astronverse-browser",
    "astronverse-ai",
    "astronverse-pdf",
    "astronverse-control",
    "astronverse-archive",
):
    _p = str(_REPO / "engine" / "components" / _comp / "src")
    if _p not in sys.path:
        sys.path.insert(0, _p)


def _install_actionlib_stub() -> None:
    if "astronverse.actionlib.atomic" in sys.modules:
        return
    try:
        import astronverse.actionlib.atomic  # noqa: F401
        return
    except Exception:
        pass
    al = sys.modules.setdefault("astronverse.actionlib", types.ModuleType("astronverse.actionlib"))
    at = types.ModuleType("astronverse.actionlib.atomic")

    class _DummyEnum:
        def __getattr__(self, _name: str) -> Any:
            return self

        def __call__(self, *_a: Any, **_kw: Any) -> Any:
            return self

    class _StubAtomicMg:
        @staticmethod
        def atomic(*_a: Any, **_kw: Any) -> Any:
            return lambda fn: fn

        @staticmethod
        def param(*_a: Any, **_kw: Any) -> dict[str, Any]:
            return {}

    at.atomicMg = _StubAtomicMg  # type: ignore[attr-defined]
    al.atomic = at  # type: ignore[attr-defined]
    al.__getattr__ = lambda _name: _DummyEnum()  # type: ignore[attr-defined]
    sys.modules["astronverse.actionlib.atomic"] = at

    # Lightweight stub for astronverse.baseline.error.error when offline
    for _mod_name in (
        "astronverse.baseline",
        "astronverse.baseline.error",
        "astronverse.baseline.error.error",
        "astronverse.baseline.i18n",
        "astronverse.baseline.i18n.i18n",
    ):
        if _mod_name not in sys.modules:
            _m = types.ModuleType(_mod_name)
            _m._ = lambda s: str(s)  # type: ignore[attr-defined]
            _m.__getattr__ = lambda _n: _DummyEnum()  # type: ignore[attr-defined]
            sys.modules[_mod_name] = _m


_install_actionlib_stub()

from astronverse.ai.offline_nlp import OfflineNLP
from astronverse.archive.archive import Archive
from astronverse.browser.browser_window_ext import BrowserWindowExt
from astronverse.browser.canvas_table_ext import CanvasTableExt
from astronverse.control.concurrency import Concurrency
from astronverse.pdf.pdf_ext import PdfExt
from astronverse.system.app_info_ext import AppInfoExt


class _FakeWindowController:
    def __init__(self) -> None:
        self.hidden: list[Any] = []
        self.shown: list[Any] = []
        self.all_targets: list[str] = []

    def hide_window(self, w: Any) -> bool:
        self.hidden.append(w)
        return True

    def show_window(self, w: Any) -> bool:
        self.shown.append(w)
        return True

    def hide_all(self, targets: list[str]) -> int:
        self.all_targets = list(targets)
        return len(targets)


class _FakeCanvasPage:
    def __init__(self) -> None:
        self.grid: list[list[Any]] = [["A1", "B1"], ["A2", "B2"]]

    def init_canvas_table(self, anchor: str, canvas_index: int) -> dict[str, Any]:
        return {"anchor": anchor, "canvas_index": canvas_index, "initialized": True, "width": 800, "height": 400}

    def get_canvas_table_data(self, anchor: str, sheet_index: int) -> list[list[Any]]:
        return [list(r) for r in self.grid]

    def set_canvas_cell_value(self, row: int, col: int, value: Any, anchor: str, sheet_index: int) -> bool:
        while len(self.grid) <= row:
            self.grid.append([])
        while len(self.grid[row]) <= col:
            self.grid[row].append("")
        self.grid[row][col] = value
        return True


class TestMiscParityBatch(unittest.TestCase):
    def test_app_info_ext_4(self) -> None:
        ctx = {
            "flow_name": "订单同步子流程",
            "account_name": "ops_bot_01",
            "app_name": "ERP自动对账",
            "app_uuid": "11111111-2222-3333-4444-555555555555",
        }
        self.assertEqual(AppInfoExt.get_current_flow_name(context=ctx), "订单同步子流程")
        self.assertEqual(AppInfoExt.get_current_account_name(context=ctx), "ops_bot_01")
        self.assertEqual(AppInfoExt.get_current_app_name(context=ctx), "ERP自动对账")
        self.assertEqual(AppInfoExt.get_current_app_uuid(context=ctx), "11111111-2222-3333-4444-555555555555")
        # Fallback UUID determinism
        self.assertEqual(len(AppInfoExt.get_current_app_uuid(context={"app_name": "demo"})), 36)

    def test_browser_window_ext_3(self) -> None:
        ctrl = _FakeWindowController()
        self.assertTrue(BrowserWindowExt.hide_browser_window(browser_window="ChromeWin", _controller=ctrl))
        self.assertTrue(BrowserWindowExt.show_browser_window(browser_window="ChromeWin", _controller=ctrl))
        self.assertEqual(
            BrowserWindowExt.hide_all_browsers(browser_types=["chrome", "edge"], _controller=ctrl),
            2,
        )
        self.assertEqual(ctrl.hidden, ["ChromeWin"])
        self.assertEqual(ctrl.shown, ["ChromeWin"])

    def test_canvas_table_ext_4(self) -> None:
        page = _FakeCanvasPage()
        h = CanvasTableExt.init_table(web_page=page, anchor="#spread canvas", canvas_index=0)
        self.assertTrue(h["initialized"])
        self.assertEqual(CanvasTableExt.get_table_data(web_page=page), [["A1", "B1"], ["A2", "B2"]])
        self.assertTrue(CanvasTableExt.set_cell_value(web_page=page, row=0, col=1, value="B1_new"))
        self.assertEqual(
            CanvasTableExt.edit_table_data(web_page=page, rows=[["X1", "Y1"], ["X2", "Y2"]], start_row=1, start_col=0),
            4,
        )
        self.assertEqual(
            CanvasTableExt.get_table_data(web_page=page),
            [["A1", "B1_new"], ["X1", "Y1"], ["X2", "Y2"]],
        )

    def test_offline_nlp_3(self) -> None:
        pos = OfflineNLP.sentiment_analysis(text="物流非常快，质量很好，强烈推荐！")
        self.assertEqual(pos["label"], "positive")
        neg = OfflineNLP.sentiment_analysis(text="包装破损，客服态度很差，非常失望。")
        self.assertEqual(neg["label"], "negative")

        ext = OfflineNLP.extract_data(
            text="订单号: ORD20261227，联系电话13812345678，日期2026-12-27，金额¥199.50元，客户: 张三",
            schema=["order_id", "phone", "date", "amount", "客户"],
        )
        self.assertEqual(ext["order_id"], ["ORD20261227"])
        self.assertEqual(ext["phone"], ["13812345678"])
        self.assertEqual(ext["客户"], ["张三"])

        ops = OfflineNLP.opinion_analysis(text="物流很快，但是价格太贵，质量不错。")
        aspects = {o["aspect"]: o["polarity"] for o in ops}
        self.assertEqual(aspects["物流"], "positive")
        self.assertEqual(aspects["价格"], "negative")
        self.assertEqual(aspects["质量"], "positive")

    def test_pdf_save_pages_as_images(self) -> None:
        from pypdf import PdfWriter

        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = Path(tmp) / "sample.pdf"
            w = PdfWriter()
            w.add_blank_page(width=200, height=200)
            w.add_blank_page(width=200, height=200)
            with pdf_path.open("wb") as f:
                w.write(f)
            out_dir = Path(tmp) / "imgs"
            imgs = PdfExt.save_pages_as_images(
                pdf_path=str(pdf_path), output_dir=str(out_dir), pages="1-2", image_format="png", dpi=72
            )
            self.assertEqual(len(imgs), 2)
            self.assertTrue(all(os.path.isfile(p) for p in imgs))

    def test_concurrency_spawn_subflow(self) -> None:
        handle = Concurrency.spawn_subflow(
            flow_name="worker_flow",
            flow_params={"x": 6, "y": 7},
            daemon=True,
            runner=lambda x, y: x * y,
        )
        handle["thread"].join(timeout=5.0)
        self.assertTrue(handle["done"])
        self.assertIsNone(handle["error"])
        self.assertEqual(handle["result"], 42)

    def test_archive_extract_rar(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rar = Path(tmp) / "demo.rar"
            rar.write_bytes(b"Rar!\x1a\x07\x00")
            out = Path(tmp) / "out"
            res = Archive.extract_rar(
                rar_path=str(rar),
                extract_dir=str(out),
                password="secret",
                _runner=lambda src, dst, pwd: [str(Path(dst) / "a.txt")],
            )
            self.assertEqual(res["count"], 1)
            self.assertTrue(res["files"][0].endswith("a.txt"))


if __name__ == "__main__":
    unittest.main()
