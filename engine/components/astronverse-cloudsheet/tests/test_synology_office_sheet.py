"""Unit tests for SynologyOfficeSheet (41-command suite, Main World JS Web-API bridge & offline fallback)."""

from __future__ import annotations

import ast
import os
import pathlib
import sys
import tempfile
import types
import unittest
from unittest.mock import patch


def _install_stubs() -> None:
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

    for pkg in ("astronverse", "astronverse.browser", "astronverse.browser.core"):
        if pkg not in sys.modules:
            m = types.ModuleType(pkg)
            if pkg == "astronverse":
                m.__path__ = [str(SRC_DIR / "astronverse")]
            sys.modules[pkg] = m
    sys.modules["astronverse.actionlib"] = actionlib
    sys.modules["astronverse.actionlib.atomic"] = atomic_mod
    sys.modules["astronverse.browser.core.cdp_backend"] = cdp_mod
    if "requests" not in sys.modules:
        req_mod = types.ModuleType("requests")
        req_mod.Response = object
        sys.modules["requests"] = req_mod


SRC_DIR = pathlib.Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

_install_stubs()

from astronverse.cloudsheet import synology_office_sheet as syno  # noqa: E402
from astronverse.cloudsheet.synology_office_sheet import SynologyOfficeSheet  # noqa: E402


class _FakeBrowserExt:
    browser_type = "chrome"

    def __init__(self, handler):
        self._handler = handler
        self.calls = []

    def send_browser_extension(self, browser_type, key, data):
        self.calls.append((browser_type, key, data))
        return self._handler(data)


class _FakeCDPPage:
    def __init__(self, handler):
        self._handler = handler
        self.calls = []

    def evaluate(self, script, arg):
        self.calls.append((script, arg))
        return self._handler(script, arg)


class TestSynologyOfficeSheet(unittest.TestCase):
    def test_41_atomic_commands_parity(self):
        src = (SRC_DIR / "astronverse/cloudsheet/synology_office_sheet.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        methods = []
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name == "SynologyOfficeSheet":
                for item in node.body:
                    if isinstance(item, ast.FunctionDef) and any(
                        "atomic" in ast.unparse(d).lower() for d in item.decorator_list
                    ):
                        methods.append(item.name)
        self.assertEqual(len(methods), 41)
        for required in (
            # Original 18
            "init_office",
            "read_cell",
            "write_cell",
            "clear_cells",
            "get_sheet_data",
            "set_sheet_data",
            "batch_write_cells",
            "get_row_col_count",
            "list_sheets",
            "append_rows",
            "add_sheet",
            "switch_sheet",
            "delete_sheet",
            "rename_sheet",
            "duplicate_sheet",
            "copy_cells",
            "paste_cells",
            "copy_and_paste_cells",
            # Added 23
            "check_connection",
            "select_cell",
            "select_range",
            "read_row",
            "read_column",
            "write_row",
            "write_column",
            "get_first_free_row_col",
            "get_first_free_row",
            "find_cells",
            "replace_text",
            "filter_rows",
            "delete_rows_by_condition",
            "export_csv",
            "import_csv",
            "insert_row_col",
            "delete_row_col",
            "set_cell_style",
            "merge_cells",
            "unmerge_cells",
            "hide_row_col",
            "show_row_col",
            "set_row_col_size",
        ):
            self.assertIn(required, methods)

    def test_init_browser_ext_main_world(self):
        def handler(data):
            self.assertEqual(data.get("world"), "MAIN")
            self.assertIn("__ASTRON_SYNO_SHEET_BRIDGE__", data.get("code", ""))
            return {
                "ok": True,
                "token": "syno_bridge_test",
                "url": "/oo/r/abc123",
                "engine": "synology_web_api",
                "sheets": ["Sheet1", "Summary"],
                "active_sheet": "Sheet1",
            }

        ext = _FakeBrowserExt(handler)
        obj = SynologyOfficeSheet.init_office(browser_obj=ext, auto_reinit=True)
        self.assertEqual(obj["__type__"], "synology_web_sheet")
        self.assertEqual(obj["mode"], "browser_ext")
        self.assertEqual(obj["engine"], "synology_web_api")
        self.assertEqual(obj["sheets"], ["Sheet1", "Summary"])
        self.assertEqual(obj["active_sheet"], "Sheet1")
        self.assertTrue(obj["auto_reinit"])

    def test_init_cdp_mode(self):
        page = _FakeCDPPage(
            lambda _script, arg: {
                "ok": True,
                "token": arg["token"],
                "url": "/oo/r/cdp_doc",
                "engine": "synology_web_dom",
                "sheets": ["Data"],
                "active_sheet": "Data",
            }
        )
        fake_mgr = types.SimpleNamespace(get=lambda sid: types.SimpleNamespace(page=page) if sid == "cdp_1" else None)
        with patch.object(syno, "_DEFAULT_MANAGER", fake_mgr):
            obj = SynologyOfficeSheet.init_office(browser_obj="cdp_1")
        self.assertEqual(obj["mode"], "cdp")
        self.assertEqual(obj["session_id"], "cdp_1")
        self.assertEqual(obj["active_sheet"], "Data")
        self.assertEqual(len(page.calls), 1)

    def test_web_api_bridge_all_operations(self):
        sheet_obj = {
            "__type__": "synology_web_sheet",
            "bridge_token": "tok_syno",
            "mode": "cdp",
            "session_id": "s1",
            "auto_reinit": False,
        }
        calls = []

        def fake_invoke(_obj, action, payload=None):
            payload = payload or {}
            calls.append((action, payload))
            if action == "ping":
                return {"connected": True, "engine": "synology_web_api", "active_sheet": "Sheet1", "sheets": ["Sheet1"]}
            if action == "select_range":
                return {"ok": True, "sheet_name": "Sheet1", "range": payload["range"]}
            if action == "read_cell":
                return "Hello"
            if action == "write_cell":
                return {"ok": True, "sheet_name": payload.get("sheet_name") or "Sheet1", "cell": payload["cell"], "value": payload["value"]}
            if action == "clear_cells":
                return {"ok": True, "sheet_name": "Sheet1", "cleared_cells": 4}
            if action == "get_sheet_data":
                return [["Name", "Status"], ["Alice", "OK"], ["Bob", "FAIL"]]
            if action == "set_sheet_data":
                mat = payload["matrix"]
                return {"ok": True, "sheet_name": "Sheet1", "rows": len(mat), "written_cells": sum(len(r) for r in mat)}
            if action == "get_row_col_count":
                return {"ok": True, "sheet_name": "Sheet1", "row_count": 3, "col_count": 2}
            if action == "list_sheets":
                return [{"index": 0, "name": "Sheet1", "active": True, "row_count": 3, "col_count": 2}]
            if action == "add_sheet":
                return {"ok": True, "sheet_name": payload["sheet_name"], "active_sheet": payload["sheet_name"]}
            if action == "switch_sheet":
                return {"ok": True, "active_sheet": payload["sheet_name"]}
            if action == "delete_sheet":
                return {"ok": True, "deleted_sheet": payload["sheet_name"], "active_sheet": "Sheet1"}
            if action == "rename_sheet":
                return {"ok": True, "old_name": payload["old_name"], "new_name": payload["new_name"]}
            if action == "duplicate_sheet":
                return {"ok": True, "source_sheet": payload["source_sheet"], "new_sheet_name": payload["new_sheet_name"]}
            if action == "insert_row_col":
                return {"ok": True, "kind": payload["kind"], "index": payload["index"], "count": payload["count"]}
            if action == "delete_row_col":
                return {"ok": True, "kind": payload["kind"], "index": payload["index"], "count": payload["count"]}
            if action == "merge_cells":
                return {"ok": True, "range": payload["range"], "merged": payload["merge"]}
            if action == "hide_show_row_col":
                return {"ok": True, "kind": payload["kind"], "index": payload["index"], "hidden": payload["hide"]}
            if action == "set_cell_style":
                return {"ok": True, "range": payload["range"], "style": payload["style"]}
            if action == "set_row_col_size":
                return {"ok": True, "kind": payload["kind"], "index": payload["index"], "size": payload["size"]}
            raise AssertionError(f"Unexpected action: {action}")

        with patch.object(syno, "_invoke_bridge", side_effect=fake_invoke):
            self.assertTrue(SynologyOfficeSheet.check_connection(sheet_obj)["connected"])
            self.assertEqual(SynologyOfficeSheet.select_cell(sheet_obj, "b2")["range"], "B2")
            self.assertEqual(SynologyOfficeSheet.select_range(sheet_obj, "A1:C3")["range"], "A1:C3")
            self.assertEqual(SynologyOfficeSheet.read_cell(sheet_obj, "a1"), "Hello")
            self.assertEqual(SynologyOfficeSheet.write_cell(sheet_obj, "b2", 99)["cell"], "B2")
            self.assertEqual(SynologyOfficeSheet.clear_cells(sheet_obj, "A1:B2")["cleared_cells"], 4)
            self.assertEqual(len(SynologyOfficeSheet.get_sheet_data(sheet_obj, "A1:B3")), 3)

            set_res = SynologyOfficeSheet.set_sheet_data(sheet_obj, [["X", "Y"], [1, 2]], start_cell="C3", clear_existing=True)
            self.assertEqual(set_res["written_cells"], 4)

            batch_res = SynologyOfficeSheet.batch_write_cells(sheet_obj, {"A1": 10, "B1": 20})
            self.assertEqual(batch_res["updated_cells"], 2)

            dim = SynologyOfficeSheet.get_row_col_count(sheet_obj)
            self.assertEqual((dim["row_count"], dim["col_count"]), (3, 2))
            self.assertEqual(SynologyOfficeSheet.list_sheets(sheet_obj)[0]["name"], "Sheet1")

            app = SynologyOfficeSheet.append_rows(sheet_obj, [["R4C1", "R4C2"]])
            self.assertEqual(app["start_row"], 4)
            self.assertEqual(app["appended_rows"], 1)

            self.assertEqual(SynologyOfficeSheet.add_sheet(sheet_obj, "Q2")["sheet_name"], "Q2")
            self.assertEqual(SynologyOfficeSheet.switch_sheet(sheet_obj, "Q2")["active_sheet"], "Q2")
            self.assertEqual(SynologyOfficeSheet.rename_sheet(sheet_obj, "Q2_Final", "Q2")["new_name"], "Q2_Final")
            self.assertEqual(SynologyOfficeSheet.duplicate_sheet(sheet_obj, "Q2_Final", "Q2_Copy")["new_sheet_name"], "Q2_Copy")
            self.assertEqual(SynologyOfficeSheet.delete_sheet(sheet_obj, "Q2_Copy")["deleted_sheet"], "Q2_Copy")

            cp = SynologyOfficeSheet.copy_cells(sheet_obj, "A1:B3")
            self.assertEqual(len(cp["data"]), 3)
            ps = SynologyOfficeSheet.paste_cells(sheet_obj, "E1")
            self.assertEqual(ps["pasted_cells"], 6)
            cp_ps = SynologyOfficeSheet.copy_and_paste_cells(sheet_obj, "A1:B3", "G1")
            self.assertEqual(cp_ps["pasted_cells"], 6)

            # New 23 operations via bridge
            self.assertEqual(SynologyOfficeSheet.get_first_free_row_col(sheet_obj)["first_free_row"], 4)
            self.assertEqual(SynologyOfficeSheet.get_first_free_row(sheet_obj), 4)
            self.assertEqual(SynologyOfficeSheet.write_row(sheet_obj, 5, ["x", "y"])["written_cells"], 2)
            self.assertEqual(SynologyOfficeSheet.write_column(sheet_obj, "C", ["p", "q"])["written_cells"], 2)
            self.assertEqual(len(SynologyOfficeSheet.find_cells(sheet_obj, "Alice")), 1)
            self.assertEqual(SynologyOfficeSheet.replace_text(sheet_obj, "FAIL", "FIXED")["replaced_count"], 1)
            self.assertEqual(len(SynologyOfficeSheet.filter_rows(sheet_obj, "B", "==", "OK")), 1)
            self.assertEqual(SynologyOfficeSheet.delete_rows_by_condition(sheet_obj, "B", "==", "FAIL")["deleted_count"], 1)
            self.assertTrue(SynologyOfficeSheet.insert_row_col(sheet_obj, "row", 2, 1)["ok"])
            self.assertTrue(SynologyOfficeSheet.delete_row_col(sheet_obj, "col", "B", 1)["ok"])
            self.assertTrue(SynologyOfficeSheet.merge_cells(sheet_obj, "A1:B1")["merged"])
            self.assertFalse(SynologyOfficeSheet.unmerge_cells(sheet_obj, "A1:B1")["merged"])
            self.assertTrue(SynologyOfficeSheet.hide_row_col(sheet_obj, "row", 2, 1)["hidden"])
            self.assertFalse(SynologyOfficeSheet.show_row_col(sheet_obj, "row", 2, 1)["hidden"])
            self.assertEqual(SynologyOfficeSheet.set_cell_style(sheet_obj, "A1:B1", bold=True, bg_color="#FFFF00")["style"]["bgColor"], "#FFFF00")
            self.assertEqual(SynologyOfficeSheet.set_row_col_size(sheet_obj, "col", "A", 140)["size"], 140)

    def test_disconnect_and_auto_reinit(self):
        sheet_no_reinit = {
            "__type__": "synology_web_sheet",
            "bridge_token": "stale_tok",
            "mode": "cdp",
            "session_id": "s_disc",
            "auto_reinit": False,
        }
        with patch.object(syno, "_eval_js_raw", return_value={"__disconnected__": True}):
            with self.assertRaises(RuntimeError):
                SynologyOfficeSheet.read_cell(sheet_no_reinit, "A1")

        responses = [
            {"__disconnected__": True},
            {"ok": True, "token": "new_tok", "url": "/oo/r/1", "engine": "synology_web_api", "sheets": ["Sheet1"], "active_sheet": "Sheet1"},
            {"ok": True, "data": "RecoveredValue"},
        ]
        sheet_reinit = {
            "__type__": "synology_web_sheet",
            "bridge_token": "old_tok",
            "mode": "cdp",
            "session_id": "s_reinit",
            "auto_reinit": True,
        }
        with patch.object(syno, "_eval_js_raw", side_effect=responses):
            val = SynologyOfficeSheet.read_cell(sheet_reinit, "A1")
        self.assertEqual(val, "RecoveredValue")
        self.assertNotEqual(sheet_reinit["bridge_token"], "old_tok")

    def test_memory_fallback_full_41_workflow(self):
        sess = SynologyOfficeSheet.init_office(
            sheet_name="Main",
            initial_data=[["Name", "Score"], ["Alice", 90], ["Bob", 40], ["Carol", 85]],
        )
        self.assertEqual(sess["mode"], "memory")
        self.assertTrue(SynologyOfficeSheet.check_connection(sess)["connected"])
        self.assertEqual(SynologyOfficeSheet.read_cell(sess, "A2", sheet_name=None), "Alice")
        self.assertEqual(SynologyOfficeSheet.read_row(sess, 2), ["Alice", 90])
        self.assertEqual(SynologyOfficeSheet.read_column(sess, "A"), ["Name", "Alice", "Bob", "Carol"])
        self.assertEqual(SynologyOfficeSheet.get_first_free_row(sess), 5)
        self.assertEqual(SynologyOfficeSheet.get_first_free_row(sess, col="A"), 5)
        self.assertEqual(SynologyOfficeSheet.get_first_free_row_col(sess)["first_free_col_letter"], "C")

        SynologyOfficeSheet.write_row(sess, 5, ["Dave", 70])
        self.assertEqual(SynologyOfficeSheet.read_cell(sess, "A5"), "Dave")
        SynologyOfficeSheet.write_column(sess, "C", ["Grade", "A", "D", "B", "C"])
        self.assertEqual(SynologyOfficeSheet.read_cell(sess, "C2"), "A")

        self.assertEqual(len(SynologyOfficeSheet.find_cells(sess, "alice")), 1)
        self.assertEqual(SynologyOfficeSheet.replace_text(sess, "Bob", "Robert")["replaced_count"], 1)
        self.assertEqual(SynologyOfficeSheet.read_cell(sess, "A3"), "Robert")

        high = SynologyOfficeSheet.filter_rows(sess, "B", ">=", 80)
        self.assertEqual(len(high), 2)
        del_res = SynologyOfficeSheet.delete_rows_by_condition(sess, "B", "<", 60)
        self.assertEqual(del_res["deleted_count"], 1)
        self.assertEqual(SynologyOfficeSheet.read_cell(sess, "A3"), "Carol")

        SynologyOfficeSheet.insert_row_col(sess, "row", 2, 1)
        self.assertEqual(SynologyOfficeSheet.read_cell(sess, "A3"), "Alice")
        SynologyOfficeSheet.delete_row_col(sess, "row", 2, 1)
        self.assertEqual(SynologyOfficeSheet.read_cell(sess, "A2"), "Alice")

        self.assertTrue(SynologyOfficeSheet.select_cell(sess, "B2")["ok"])
        self.assertTrue(SynologyOfficeSheet.merge_cells(sess, "A1:C1")["merged"])
        self.assertFalse(SynologyOfficeSheet.unmerge_cells(sess, "A1:C1")["merged"])
        self.assertTrue(SynologyOfficeSheet.hide_row_col(sess, "row", 2, 1)["hidden"])
        self.assertFalse(SynologyOfficeSheet.show_row_col(sess, "row", 2, 1)["hidden"])
        self.assertEqual(SynologyOfficeSheet.set_cell_style(sess, "A1:C1", bold=True, font_color="#FF0000")["style"]["bold"], True)
        self.assertEqual(SynologyOfficeSheet.set_row_col_size(sess, "row", 1, 36)["size"], 36)

        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = os.path.join(tmpdir, "syno_export.csv")
            exp = SynologyOfficeSheet.export_csv(sess, csv_path)
            self.assertEqual(exp["rows"], 4)
            SynologyOfficeSheet.add_sheet(sess, "Imported")
            imp = SynologyOfficeSheet.import_csv(sess, csv_path, sheet_name="Imported")
            self.assertEqual(imp["rows"], 4)
            self.assertEqual(SynologyOfficeSheet.read_cell(sess, "A2", sheet_name="Imported"), "Alice")


if __name__ == "__main__":
    unittest.main()
