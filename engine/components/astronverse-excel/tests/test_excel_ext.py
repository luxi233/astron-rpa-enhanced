"""Unit tests for ExcelExt (41 Excel extension instructions)."""

import os
import sys
import tempfile
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
for extra in (
    ROOT / "engine/shared/astronverse-baseline/src",
    ROOT / "engine/shared/astronverse-actionlib/src",
    ROOT / "engine/components/astronverse-excel/src",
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

import openpyxl  # noqa: E402
from openpyxl.styles import PatternFill  # noqa: E402
from PIL import Image  # noqa: E402
from astronverse.excel.excel_ext import ExcelExt  # noqa: E402


class TestExcelExt(unittest.TestCase):
    def _make_sample_wb(self, path: str) -> None:
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Data"
        ws.append(["Dept", "Item", "Qty", "Price", "Formula"])
        ws.append(["A", "Apple", 10, "5.5", "=C2*D2"])
        ws.append(["A", "Banana", 20, "2.0", None])
        ws.append(["B", "Cherry", 5, "8.0", None])
        ws.append(["B", None, 15, "4.0", None])
        ws["A2"].fill = PatternFill(start_color="FFFF00", end_color="FFFF00", fill_type="solid")
        ws["A3"].fill = PatternFill(start_color="FFFF00", end_color="FFFF00", fill_type="solid")

        ws2 = wb.create_sheet("S2")
        ws2.append(["Dept", "Amount"])
        ws2.append(["A", 100])
        ws2.append(["B", 50])
        wb.save(path)

    def test_comments_macro_pivot_images_screenshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            xlsx = os.path.join(tmp, "t1.xlsx")
            img_path = os.path.join(tmp, "pic.png")
            shot_path = os.path.join(tmp, "shot.png")
            out_dir = os.path.join(tmp, "exported")
            self._make_sample_wb(xlsx)
            Image.new("RGB", (60, 30), color=(20, 140, 220)).save(img_path)

            ExcelExt.new_comment(excel=xlsx, cell="A1", text="Dept Header", author="QA")
            cm = ExcelExt.read_cell_comment(excel=xlsx, cell="A1")
            self.assertTrue(cm["has_comment"])
            self.assertEqual(cm["text"], "Dept Header")

            m_res = ExcelExt.execute_text_macro(
                excel=xlsx,
                vba_code="Sub Foo()\nEnd Sub",
                macro_name="Foo",
                _macro_runner=lambda p, code, name, args: f"ran:{name}",
            )
            self.assertEqual(m_res["return_value"], "ran:Foo")

            pv = ExcelExt.refresh_pivot_table(excel=xlsx)
            self.assertTrue(pv["refresh_on_load"])

            ExcelExt.fill_cell_image(excel=xlsx, cell="F2", image_path=img_path, col_width=18, row_height=30)
            exp = ExcelExt.export_cell_image(excel=xlsx, cell="F2", output_dir=out_dir)
            self.assertEqual(exp["count"], 1)
            self.assertTrue(os.path.exists(exp["exported_files"][0]))

            d1 = ExcelExt.delete_cell_image(excel=xlsx, cell="F2")
            self.assertEqual(d1["removed_images"], 1)

            ExcelExt.fill_cell_image(excel=xlsx, cell="F3", image_path=img_path)
            da = ExcelExt.delete_all_images(excel=xlsx)
            self.assertEqual(da["removed_images"], 1)

            shot = ExcelExt.screenshot_range(excel=xlsx, output_image_path=shot_path, cell_range="A1:D4")
            self.assertTrue(os.path.exists(shot["output_image_path"]))

    def test_formulas_types_split_dicts_lookup_replace(self):
        with tempfile.TemporaryDirectory() as tmp:
            xlsx = os.path.join(tmp, "t2.xlsx")
            self._make_sample_wb(xlsx)

            ExcelExt.batch_fill_down_formula(excel=xlsx, source_cell="E2", end_row=5)
            ExcelExt.batch_fill_right_formula(excel=xlsx, source_cell="E2", end_column="F")
            ExcelExt.auto_fill_down(excel=xlsx, source_cell="F2", reference_column="A")
            wb = openpyxl.load_workbook(xlsx)
            self.assertEqual(wb["Data"]["E3"].value, "=C3*D3")
            self.assertEqual(wb["Data"]["F3"].value, "=D3*E3")

            ExcelExt.range_text_to_number(excel=xlsx, cell_range="D2:D5")
            ExcelExt.range_number_to_text(excel=xlsx, cell_range="C2:C5")
            wb2 = openpyxl.load_workbook(xlsx)
            self.assertEqual(wb2["Data"]["D2"].value, 5.5)
            self.assertEqual(wb2["Data"]["C2"].value, "10")

            d_list = ExcelExt.build_dict_list_concat(excel=xlsx, key_column="A", value_column="B")
            self.assertEqual(d_list["A"], ["Apple", "Banana"])
            d_sum = ExcelExt.build_dict_sum(excel=xlsx, key_column="A", value_column="D")
            self.assertAlmostEqual(d_sum["A"], 7.5)

            cols = ExcelExt.find_data_column(excel=xlsx, target_value="Cherry")
            self.assertEqual(cols[0]["column_letter"], "B")
            rows = ExcelExt.find_data_row(excel=xlsx, target_value="Cherry")
            self.assertEqual(rows, [4])

            self.assertEqual(ExcelExt.convert_column_index_letter(value=27), "AA")
            self.assertEqual(ExcelExt.convert_column_index_letter(value="AA"), 27)

            rep = ExcelExt.replace_content(excel=xlsx, old_text="Apple", new_text="Red,Apple")
            self.assertEqual(rep["replaced_cells"], 1)
            sp = ExcelExt.text_to_columns(excel=xlsx, column="B", delimiter=",", start_row=2, dest_start_column="G")
            self.assertGreaterEqual(sp["max_columns"], 2)

            # Formula to value (SUM fallback)
            wb3 = openpyxl.load_workbook(xlsx)
            wb3["Data"]["H2"].value = "=SUM(D2:D3)"
            wb3.save(xlsx)
            fv = ExcelExt.formulas_to_values(excel=xlsx, cell_range="H2:H2")
            self.assertEqual(fv["converted_formulas"], 1)
            self.assertAlmostEqual(openpyxl.load_workbook(xlsx)["Data"]["H2"].value, 7.5)

    def test_filter_color_hyperlinks_merge_hide_sheets_consolidate_slicer(self):
        with tempfile.TemporaryDirectory() as tmp:
            xlsx = os.path.join(tmp, "t3.xlsx")
            self._make_sample_wb(xlsx)

            bg = ExcelExt.get_background_color(excel=xlsx, cell="A2")
            self.assertEqual(bg["color_hex"], "#FFFF00")

            fc = ExcelExt.filter_by_color(excel=xlsx, column="A", color_hex="#FFFF00")
            self.assertEqual(fc["matched_rows"], [2, 3])
            vis = ExcelExt.read_filtered_content(excel=xlsx, include_header=False)
            self.assertEqual(len(vis), 2)

            ExcelExt.clear_filter(excel=xlsx)
            f_res = ExcelExt.filter_range(excel=xlsx, column="A", operator="==", value="B")
            self.assertEqual(f_res["matched_rows"], [4, 5])
            del_f = ExcelExt.delete_filtered_content(excel=xlsx, has_header=True)
            self.assertEqual(del_f["deleted_rows"], 2)
            ExcelExt.clear_filter(excel=xlsx)

            url = "https" + "://example.com"
            ExcelExt.set_cell_hyperlink(excel=xlsx, cell="A1", url=url, display_text="Home")
            hl = ExcelExt.get_cell_hyperlink(excel=xlsx, cell="A1")
            self.assertTrue(hl["has_hyperlink"])
            self.assertEqual(hl["target"], url)

            ExcelExt.merge_cells_range(excel=xlsx, cell_range="A1:B1")
            merged = ExcelExt.get_merged_cell_ranges(excel=xlsx, cell="B1")
            self.assertEqual(merged, ["A1:B1"])

            ExcelExt.hide_cells(excel=xlsx, cell_range="C2:C2", mode="format")
            ExcelExt.fill_blank_cells(excel=xlsx, fill_value="EMPTY", cell_range="E2:E3")
            ExcelExt.set_wrap_text(excel=xlsx, cell_range="A1:E3", enabled=True)
            ExcelExt.freeze_top_row(excel=xlsx, rows=1)
            ExcelExt.set_password(excel=xlsx, password="123", scope="sheet")

            ExcelExt.toggle_sheet_visibility(excel=xlsx, sheet_name="S2", hidden=True)
            self.assertEqual(ExcelExt.get_hidden_sheets(excel=xlsx), ["S2"])
            ExcelExt.toggle_sheet_visibility(excel=xlsx, sheet_name="S2", hidden=False)
            self.assertEqual(ExcelExt.get_hidden_sheets(excel=xlsx), [])

            cons = ExcelExt.consolidate_data(
                excel=xlsx,
                source_sheets=["S2"],
                key_column="A",
                value_column="B",
                agg_func="sum",
            )
            self.assertEqual(cons["summary"]["A"], 100.0)

            sl = ExcelExt.set_slicer(excel=xlsx, slicer_name="DeptSlicer", selected_items=["A"], column="A")
            self.assertEqual(sl["slicer_name"], "DeptSlicer")


if __name__ == "__main__":
    unittest.main()
