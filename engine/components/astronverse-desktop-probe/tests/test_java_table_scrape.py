"""Unit tests for DesktopProbe Java table scraping atomics."""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from typing import Any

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
    "engine/components/astronverse-desktop-probe/src",
):
    _p = str(REPO_ROOT / _rel)
    if _p not in sys.path:
        sys.path.insert(0, _p)

from astronverse.desktop_probe.probe import DesktopProbe  # noqa: E402


def _make_jab_tree(rows: list[list[str]], table_name: str = "OrderTable") -> dict[str, Any]:
    return {
        "role": "frame",
        "name": "ERP Client",
        "children": [
            {
                "role": "table",
                "name": table_name,
                "headers": ["OrderID", "Customer", "Amount"],
                "children": [
                    {
                        "role": "table row",
                        "children": [{"role": "table cell", "text": val} for val in r],
                    }
                    for r in rows
                ],
            }
        ],
    }


class TestJavaTableScrape(unittest.TestCase):
    def test_java_scrape_table_once_rows_and_dicts(self) -> None:
        tree = _make_jab_tree([["1001", "Alice", "500"], ["1002", "Bob", "800"]])
        res = DesktopProbe.java_scrape_table_once(
            window_title="ERP Client",
            table_name="OrderTable",
            include_header=True,
            output_format="rows",
            _bridge=lambda _title: tree,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["row_count"], 2)
        self.assertEqual(
            res["rows"],
            [["OrderID", "Customer", "Amount"], ["1001", "Alice", "500"], ["1002", "Bob", "800"]],
        )

        res_dicts = DesktopProbe.java_scrape_table_once(
            window_title="ERP Client",
            output_format="dicts",
            max_rows=1,
            _bridge=lambda _title: tree,
        )
        self.assertEqual(res_dicts["rows"], [{"OrderID": "1001", "Customer": "Alice", "Amount": "500"}])

    def test_java_scrape_table_multipage_dedup_and_stop(self) -> None:
        pages = {
            1: _make_jab_tree([["1001", "Alice", "500"], ["1002", "Bob", "800"]]),
            2: _make_jab_tree([["1002", "Bob", "800"], ["1003", "Cara", "950"]]),
            3: _make_jab_tree([["1002", "Bob", "800"], ["1003", "Cara", "950"]]),  # duplicate page -> stops
        }
        clicks: list[tuple[int, str]] = []

        def next_fn(page_num: int, btn: str) -> bool:
            clicks.append((page_num, btn))
            return page_num < 3

        res = DesktopProbe.java_scrape_table_multipage(
            window_title="ERP Client",
            table_name="OrderTable",
            next_button_name="下一页",
            max_pages=5,
            include_header=False,
            deduplicate=True,
            _page_provider=lambda p: pages[p],
            _next_page_fn=next_fn,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["pages_scraped"], 2)
        self.assertEqual(res["row_count"], 3)
        self.assertEqual(
            res["rows"],
            [["1001", "Alice", "500"], ["1002", "Bob", "800"], ["1003", "Cara", "950"]],
        )
        self.assertEqual(clicks, [(1, "下一页"), (2, "下一页")])


if __name__ == "__main__":
    unittest.main()
