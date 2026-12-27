"""Unit tests for ExcelOps.merge_excel_files, merge_sheets, and split_sheet."""

from __future__ import annotations

import sys
import tempfile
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
    "engine/components/astronverse-excel/src",
):
    _p = str(REPO_ROOT / _rel)
    if _p not in sys.path:
        sys.path.insert(0, _p)

import openpyxl  # noqa: E402
from astronverse.excel.excel_ops import ExcelOps  # noqa: E402


def _create_wb(path: Path, sheets: dict[str, list[list[object]]]) -> Path:
    wb = openpyxl.Workbook()
    first = True
    for name, rows in sheets.items():
        ws = wb.active if first else wb.create_sheet(title=name)
        ws.title = name
        first = False
        for row in rows:
            ws.append(row)
    wb.save(str(path))
    wb.close()
    return path


def _read_sheet_rows(path: Path, sheet_name: str) -> list[list[object]]:
    wb = openpyxl.load_workbook(str(path), data_only=True)
    try:
        return [list(r) for r in wb[sheet_name].iter_rows(values_only=True)]
    finally:
        wb.close()


class TestExcelMergeSplit(unittest.TestCase):
    def test_merge_excel_files_append_rows_from_folder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src_dir = Path(tmp) / "src"
            src_dir.mkdir()
            _create_wb(src_dir / "a.xlsx", {"Sheet1": [["Name", "Score"], ["Alice", 90]]})
            _create_wb(src_dir / "b.xlsx", {"Sheet1": [["Name", "Score"], ["Bob", 85], ["Cara", 95]]})
            # Temporary lock file should be ignored
            (src_dir / "~$temp.xlsx").write_bytes(b"ignore")

            out_file = Path(tmp) / "merged.xlsx"
            res = ExcelOps.merge_excel_files(
                source_paths=str(src_dir),
                output_path=str(out_file),
                merge_mode="append_rows",
                target_sheet_name="Summary",
                has_header=True,
                add_source_column=True,
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["file_count"], 2)
            self.assertEqual(res["total_rows"], 3)
            rows = _read_sheet_rows(out_file, "Summary")
            self.assertEqual(
                rows,
                [
                    ["Name", "Score", "来源文件"],
                    ["Alice", 90, "a.xlsx"],
                    ["Bob", 85, "b.xlsx"],
                    ["Cara", 95, "b.xlsx"],
                ],
            )

    def test_merge_excel_files_separate_sheets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            f1 = _create_wb(Path(tmp) / "q1.xlsx", {"Data": [["K", "V"], ["x", 1]]})
            f2 = _create_wb(Path(tmp) / "q2.xlsx", {"Data": [["K", "V"], ["y", 2]]})
            out_file = Path(tmp) / "combined.xlsx"
            res = ExcelOps.merge_excel_files(
                source_paths=[str(f1), str(f2)],
                output_path=str(out_file),
                merge_mode="separate_sheets",
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["created_sheets"], ["q1", "q2"])
            self.assertEqual(_read_sheet_rows(out_file, "q1"), [["K", "V"], ["x", 1]])
            self.assertEqual(_read_sheet_rows(out_file, "q2"), [["K", "V"], ["y", 2]])

    def test_merge_sheets_with_source_column(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wb_path = _create_wb(
                Path(tmp) / "multi.xlsx",
                {
                    "Jan": [["Dept", "Amount"], ["Sales", 100]],
                    "Feb": [["Dept", "Amount"], ["Ops", 200], ["HR", 50]],
                },
            )
            res = ExcelOps.merge_sheets(
                excel=str(wb_path),
                sheet_names="Jan,Feb",
                target_sheet_name="Total",
                has_header=True,
                add_source_sheet_column=True,
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["sheet_count"], 2)
            self.assertEqual(res["total_rows"], 3)
            self.assertEqual(
                _read_sheet_rows(wb_path, "Total"),
                [
                    ["Dept", "Amount", "来源工作表"],
                    ["Sales", 100, "Jan"],
                    ["Ops", 200, "Feb"],
                    ["HR", 50, "Feb"],
                ],
            )

    def test_split_sheet_by_column_to_sheets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wb_path = _create_wb(
                Path(tmp) / "orders.xlsx",
                {
                    "All": [
                        ["Region", "OrderId", "Amt"],
                        ["East", "O1", 10],
                        ["West", "O2", 20],
                        ["East", "O3", 30],
                    ]
                },
            )
            res = ExcelOps.split_sheet(
                excel=str(wb_path),
                sheet_name="All",
                split_mode="by_column",
                split_column="Region",
                output_mode="sheets",
                has_header=True,
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["outputs"], ["East", "West"])
            self.assertEqual(
                _read_sheet_rows(wb_path, "East"),
                [["Region", "OrderId", "Amt"], ["East", "O1", 10], ["East", "O3", 30]],
            )
            self.assertEqual(
                _read_sheet_rows(wb_path, "West"),
                [["Region", "OrderId", "Amt"], ["West", "O2", 20]],
            )

    def test_split_sheet_by_rows_to_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wb_path = _create_wb(
                Path(tmp) / "batch.xlsx",
                {
                    "Sheet1": [
                        ["ID", "Val"],
                        [1, "a"],
                        [2, "b"],
                        [3, "c"],
                        [4, "d"],
                        [5, "e"],
                    ]
                },
            )
            out_dir = Path(tmp) / "parts"
            res = ExcelOps.split_sheet(
                excel=str(wb_path),
                split_mode="by_rows",
                rows_per_chunk=2,
                output_mode="files",
                output_dir=str(out_dir),
                has_header=True,
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["group_count"], 3)
            self.assertEqual(len(res["outputs"]), 3)
            self.assertEqual(
                _read_sheet_rows(Path(res["outputs"][0]), "Part1"),
                [["ID", "Val"], [1, "a"], [2, "b"]],
            )
            self.assertEqual(
                _read_sheet_rows(Path(res["outputs"][2]), "Part3"),
                [["ID", "Val"], [5, "e"]],
            )


if __name__ == "__main__":
    unittest.main()
