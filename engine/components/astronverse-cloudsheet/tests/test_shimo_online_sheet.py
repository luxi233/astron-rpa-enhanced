"""Unit tests for ShimoOnlineSheet (石墨在线表格) 41-command suite."""

from __future__ import annotations

import ast
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch


def _install_stubs() -> None:
    if "requests" not in sys.modules:
        req_mod = types.ModuleType("requests")
        req_mod.Response = object
        sys.modules["requests"] = req_mod
    if "astronverse.actionlib" in sys.modules:
        return
    actionlib = types.ModuleType("astronverse.actionlib")

    class _EnumVal:
        def __init__(self, v: str):
            self.value = v

    class AtomicFormType:
        INPUT_VARIABLE_PYTHON = _EnumVal("INPUT_VARIABLE_PYTHON")
        DEFAULTPASSWORD = _EnumVal("DEFAULTPASSWORD")
        SELECT = _EnumVal("SELECT")
        SWITCH = _EnumVal("SWITCH")
        RESULT = _EnumVal("RESULT")

    class AtomicLevel:
        ADVANCED = _EnumVal("ADVANCED")

    class AtomicFormTypeMeta:
        def __init__(self, **kw):
            self.kw = kw

    class AtomicOption:
        def __init__(self, label: str, value: str):
            self.label = label
            self.value = value

    actionlib.AtomicFormType = AtomicFormType
    actionlib.AtomicFormTypeMeta = AtomicFormTypeMeta
    actionlib.AtomicLevel = AtomicLevel
    actionlib.AtomicOption = AtomicOption

    atomic_mod = types.ModuleType("astronverse.actionlib.atomic")

    class _AtomicMg:
        @staticmethod
        def param(*args, **kwargs):
            return {"args": args, "kwargs": kwargs}

        @staticmethod
        def atomic(*args, **kwargs):
            def _dec(fn):
                return fn

            return _dec

    atomic_mod.atomicMg = _AtomicMg()

    cdp_mod = types.ModuleType("astronverse.browser.core.cdp_backend")
    cdp_mod._DEFAULT_MANAGER = types.SimpleNamespace(get=lambda sid: None)

    src_dir = Path(__file__).resolve().parents[1] / "src"
    for pkg in ("astronverse", "astronverse.browser", "astronverse.browser.core"):
        if pkg not in sys.modules:
            m = types.ModuleType(pkg)
            if pkg == "astronverse":
                m.__path__ = [str(src_dir / "astronverse")]
            sys.modules[pkg] = m
    sys.modules["astronverse.actionlib"] = actionlib
    sys.modules["astronverse.actionlib.atomic"] = atomic_mod
    sys.modules["astronverse.browser.core.cdp_backend"] = cdp_mod


_install_stubs()

from astronverse.cloudsheet.shimo_online_sheet import (  # noqa: E402
    ShimoOnlineSheet,
    _SHIMO_BRIDGE_INSTALL_JS,
)


class _FakeBrowserExt:
    browser_type = "chrome"

    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    def send_browser_extension(self, browser_type, key, data):
        self.calls.append((browser_type, key, data))
        return self.handler(browser_type, key, data)


class _FakePage:
    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    def evaluate(self, script, arg):
        self.calls.append((script, arg))
        return self.handler(script, arg)


class _FakeCdpSession:
    def __init__(self, handler):
        self.page = _FakePage(handler)


class TestShimoOnlineSheet(unittest.TestCase):
    def test_41_atomic_commands_parity(self):
        src_dir = Path(__file__).resolve().parents[1] / "src" / "astronverse" / "cloudsheet"
        shimo_tree = ast.parse((src_dir / "shimo_online_sheet.py").read_text(encoding="utf-8"))
        google_tree = ast.parse((src_dir / "google_online_sheet.py").read_text(encoding="utf-8"))
        tencent_tree = ast.parse((src_dir / "tencent_online_sheet.py").read_text(encoding="utf-8"))

        def _atomic_methods(tree, cls_name):
            cls = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == cls_name][0]
            return [m.name for m in cls.body if isinstance(m, ast.FunctionDef) and m.name.startswith("web_")]

        shimo_methods = _atomic_methods(shimo_tree, "ShimoOnlineSheet")
        google_methods = _atomic_methods(google_tree, "GoogleOnlineSheet")
        tencent_methods = _atomic_methods(tencent_tree, "TencentOnlineSheet")
        self.assertEqual(len(shimo_methods), 41)
        self.assertEqual(shimo_methods, google_methods)
        self.assertEqual(shimo_methods, tencent_methods)
        for extra in ("web_batch_write_cells", "web_duplicate_sheet", "web_copy_and_paste_range"):
            self.assertIn(extra, shimo_methods)

    def test_live_calibrated_bridge_script_contains_verified_shimo_apis(self):
        for marker in (
            "#sm-sheet-fx-editor",
            "memoizedProps.U",
            "u._AS",
            "_AGAS",
            "getEditText",
            "setEditText",
            "clearRange",
            "setSelectionWithActiveCell",
            "removeRows",
            "removeColumns",
            "mergeCells",
            "unMergeCells",
            "hideRowOrCols",
            "setRangeStyles",
            ".sm-sheet-tab-item",
            "input.sm-quick-jump-input",
        ):
            self.assertIn(marker, _SHIMO_BRIDGE_INSTALL_JS)

    def test_init_browser_ext_and_cdp_modes(self):
        ext = _FakeBrowserExt(
            lambda bt, k, d: {
                "ok": True,
                "token": "tok_ext",
                "url": "shimo.local/sheets/test/MODOC",
                "engine": "shimo_web_api",
                "sheets": ["工作表1"],
                "active_sheet": "工作表1",
            }
        )
        obj = ShimoOnlineSheet.web_init_sheet(web_obj=ext)
        self.assertEqual(obj["__type__"], "shimo_web_sheet")
        self.assertEqual(obj["mode"], "browser_ext")
        self.assertEqual(obj["engine"], "shimo_web_api")
        self.assertEqual(ext.calls[0][1], "runJS")
        self.assertEqual(ext.calls[0][2]["world"], "MAIN")

        fake_sess = _FakeCdpSession(
            lambda script, arg: {
                "ok": True,
                "token": arg["token"],
                "url": "shimo.local/sheets/test/MODOC",
                "engine": "shimo_web_api",
                "sheets": ["工作表1", "Sheet2"],
                "active_sheet": "工作表1",
            }
        )
        with patch("astronverse.cloudsheet.shimo_online_sheet._DEFAULT_MANAGER.get", return_value=fake_sess):
            cdp_obj = ShimoOnlineSheet.web_init_sheet(web_obj="cdp_sess_1")
        self.assertEqual(cdp_obj["mode"], "cdp")
        self.assertEqual(cdp_obj["session_id"], "cdp_sess_1")
        self.assertEqual(cdp_obj["sheets"], ["工作表1", "Sheet2"])

    def test_disconnect_and_auto_reinit(self):
        state = {"step": 0}

        def _handler(script, arg):
            state["step"] += 1
            if "window.__ASTRON_SHIMO_SHEET_BRIDGE__ = bridge" in script:
                return {
                    "ok": True,
                    "token": arg["token"],
                    "url": "shimo.local/sheets/test/MODOC",
                    "engine": "shimo_web_api",
                    "sheets": ["工作表1"],
                    "active_sheet": "工作表1",
                }
            if state["step"] == 2:
                return {"__disconnected__": True}
            return {"ok": True, "data": "HELLO"}

        fake_sess = _FakeCdpSession(_handler)
        with patch("astronverse.cloudsheet.shimo_online_sheet._DEFAULT_MANAGER.get", return_value=fake_sess):
            obj_no_auto = ShimoOnlineSheet.web_init_sheet(web_obj="cdp_1", auto_reinit=False)
            with self.assertRaises(RuntimeError):
                ShimoOnlineSheet.web_read_cell(obj_no_auto, "A1")

            state["step"] = 0
            obj_auto = ShimoOnlineSheet.web_init_sheet(web_obj="cdp_1", auto_reinit=True)
            val = ShimoOnlineSheet.web_read_cell(obj_auto, "A1")
            self.assertEqual(val, "HELLO")

    def test_memory_mode_full_41_operations_and_csv(self):
        obj = ShimoOnlineSheet.web_init_sheet(sheet_name="工作表1")
        self.assertTrue(ShimoOnlineSheet.web_check_connection(obj)["connected"])

        ShimoOnlineSheet.web_write_range(
            obj,
            data=[
                ["姓名", "部门", "分数"],
                ["张三", "研发", "95"],
                ["李四", "产品", "82"],
                ["王五", "研发", "90"],
            ],
            start_cell="A1",
        )
        self.assertEqual(ShimoOnlineSheet.web_read_cell(obj, "B2"), "研发")
        self.assertEqual(ShimoOnlineSheet.web_get_row_col_count(obj)["row_count"], 4)
        self.assertEqual(ShimoOnlineSheet.web_get_first_free_row(obj), 5)
        self.assertEqual(ShimoOnlineSheet.web_get_first_free_row_col(obj)["first_free_col_letter"], "D")

        ShimoOnlineSheet.web_append_data(obj, ["赵六", "测试", "88"])
        self.assertEqual(ShimoOnlineSheet.web_read_row(obj, 5), ["赵六", "测试", "88"])
        self.assertEqual(ShimoOnlineSheet.web_read_column(obj, "A", start_row=2), ["张三", "李四", "王五", "赵六"])
        ShimoOnlineSheet.web_write_row(obj, 6, ["孙七", "研发", "91"])
        ShimoOnlineSheet.web_write_column(obj, "D", ["备注", "ok"], start_row=1)
        self.assertEqual(ShimoOnlineSheet.web_read_cell(obj, "D2"), "ok")

        found = ShimoOnlineSheet.web_find_cells(obj, "研发")
        self.assertEqual(len(found), 3)
        repl = ShimoOnlineSheet.web_replace_text(obj, "测试", "QA")
        self.assertEqual(repl["replaced_count"], 1)
        filtered = ShimoOnlineSheet.web_filter_rows(obj, col="C", operator=">=", value=90)
        self.assertEqual(len(filtered), 3)
        deleted = ShimoOnlineSheet.web_delete_rows_by_condition(obj, col="B", operator="==", value="QA")
        self.assertEqual(deleted["deleted_count"], 1)

        ShimoOnlineSheet.web_copy_range(obj, "A1:C2")
        pasted = ShimoOnlineSheet.web_paste_range(obj, "F1")
        self.assertEqual(pasted["pasted_cells"], 6)
        self.assertEqual(ShimoOnlineSheet.web_read_cell(obj, "F2"), "张三")
        ShimoOnlineSheet.web_clear_range(obj, "F1:H2")
        self.assertEqual(ShimoOnlineSheet.web_read_cell(obj, "F2"), "")
        ShimoOnlineSheet.web_insert_row_col(obj, "row", 2, 1)
        self.assertEqual(ShimoOnlineSheet.web_read_cell(obj, "A2"), "")
        ShimoOnlineSheet.web_delete_row_col(obj, "row", 2, 1)
        self.assertEqual(ShimoOnlineSheet.web_read_cell(obj, "A2"), "张三")

        batch_res = ShimoOnlineSheet.web_batch_write_cells(obj, {"H1": "批1", "H2": "批2"})
        self.assertEqual(batch_res["updated_cells"], 2)
        self.assertEqual(ShimoOnlineSheet.web_read_cell(obj, "H2"), "批2")
        cp_res = ShimoOnlineSheet.web_copy_and_paste_range(obj, "A1:B2", "J1")
        self.assertEqual(cp_res["pasted_cells"], 4)
        self.assertEqual(ShimoOnlineSheet.web_read_cell(obj, "J2"), "张三")
        ShimoOnlineSheet.web_clear_range(obj, "H1:K2")

        dup_res = ShimoOnlineSheet.web_duplicate_sheet(obj, source_sheet="工作表1", new_sheet_name="副本1")
        self.assertEqual(dup_res["new_sheet_name"], "副本1")
        self.assertEqual(ShimoOnlineSheet.web_read_cell(obj, "A2", sheet_name="副本1"), "张三")
        ShimoOnlineSheet.web_delete_sheet(obj, "副本1")

        ShimoOnlineSheet.web_add_sheet(obj, "汇总")
        self.assertEqual(len(ShimoOnlineSheet.web_list_sheets(obj)), 2)
        ShimoOnlineSheet.web_rename_sheet(obj, new_name="汇总表", old_name="汇总")
        ShimoOnlineSheet.web_switch_sheet(obj, "工作表1")
        ShimoOnlineSheet.web_delete_sheet(obj, "汇总表")
        self.assertEqual(len(ShimoOnlineSheet.web_list_sheets(obj)), 1)

        self.assertTrue(ShimoOnlineSheet.web_select_cell(obj, "A1")["ok"])
        self.assertTrue(ShimoOnlineSheet.web_select_range(obj, "A1:C2")["ok"])
        self.assertTrue(ShimoOnlineSheet.web_set_cell_style(obj, "A1:C1", bold=True, bg_color="#F0F0F0")["ok"])
        self.assertTrue(ShimoOnlineSheet.web_merge_cells(obj, "A10:B10")["merged"])
        self.assertFalse(ShimoOnlineSheet.web_unmerge_cells(obj, "A10:B10")["merged"])
        self.assertTrue(ShimoOnlineSheet.web_hide_row_col(obj, "row", 3, 1)["hidden"])
        self.assertFalse(ShimoOnlineSheet.web_show_row_col(obj, "row", 3, 1)["hidden"])
        self.assertEqual(ShimoOnlineSheet.web_set_row_col_size(obj, "col", "A", 160)["size"], 160)

        with tempfile.TemporaryDirectory() as td:
            csv_path = os.path.join(td, "shimo_export.csv")
            exp = ShimoOnlineSheet.web_export_csv(obj, csv_path, cell_range="A1:C3")
            self.assertEqual(exp["rows"], 3)
            ShimoOnlineSheet.web_add_sheet(obj, "导入页")
            imp = ShimoOnlineSheet.web_import_csv(obj, csv_path, start_cell="A1", sheet_name="导入页")
            self.assertEqual(imp["rows"], 3)
            self.assertEqual(ShimoOnlineSheet.web_read_cell(obj, "A2", sheet_name="导入页"), "张三")


if __name__ == "__main__":
    unittest.main()
