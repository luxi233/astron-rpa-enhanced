"""Unit tests for SynologyOfficeSheet (18-command parity, Main World JS Web-API bridge & offline fallback)."""

from __future__ import annotations

import ast
import pathlib
import sys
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
    def test_18_atomic_commands_parity(self):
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
        self.assertEqual(len(methods), 18)
        self.assertIn("init_office", methods)
        self.assertIn("copy_and_paste_cells", methods)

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
            if action == "read_cell":
                return "Hello"
            if action == "write_cell":
                return {"ok": True, "sheet_name": payload.get("sheet_name") or "Sheet1", "cell": payload["cell"], "value": payload["value"]}
            if action == "clear_cells":
                return {"ok": True, "sheet_name": "Sheet1", "cleared_cells": 4}
            if action == "get_sheet_data":
                return [["A", "B"], ["1", "2"]]
            if action == "set_sheet_data":
                mat = payload["matrix"]
                return {"ok": True, "sheet_name": "Sheet1", "rows": len(mat), "written_cells": sum(len(r) for r in mat)}
            if action == "get_row_col_count":
                return {"ok": True, "sheet_name": "Sheet1", "row_count": 2, "col_count": 2}
            if action == "list_sheets":
                return [{"index": 0, "name": "Sheet1", "active": True, "row_count": 2, "col_count": 2}]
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
            raise AssertionError(f"Unexpected action: {action}")

        with patch.object(syno, "_invoke_bridge", side_effect=fake_invoke):
            self.assertEqual(SynologyOfficeSheet.read_cell(sheet_obj, "a1"), "Hello")
            self.assertEqual(SynologyOfficeSheet.write_cell(sheet_obj, "b2", 99)["cell"], "B2")
            self.assertEqual(SynologyOfficeSheet.clear_cells(sheet_obj, "A1:B2")["cleared_cells"], 4)
            self.assertEqual(SynologyOfficeSheet.get_sheet_data(sheet_obj, "A1:B2"), [["A", "B"], ["1", "2"]])

            set_res = SynologyOfficeSheet.set_sheet_data(sheet_obj, [["X", "Y"], [1, 2]], start_cell="C3", clear_existing=True)
            self.assertEqual(set_res["written_cells"], 4)

            batch_res = SynologyOfficeSheet.batch_write_cells(sheet_obj, {"A1": 10, "B1": 20})
            self.assertEqual(batch_res["updated_cells"], 2)

            dim = SynologyOfficeSheet.get_row_col_count(sheet_obj)
            self.assertEqual((dim["row_count"], dim["col_count"]), (2, 2))
            self.assertEqual(SynologyOfficeSheet.list_sheets(sheet_obj)[0]["name"], "Sheet1")

            app = SynologyOfficeSheet.append_rows(sheet_obj, [["R3C1", "R3C2"]])
            self.assertEqual(app["start_row"], 3)
            self.assertEqual(app["appended_rows"], 1)

            self.assertEqual(SynologyOfficeSheet.add_sheet(sheet_obj, "Q2")["sheet_name"], "Q2")
            self.assertEqual(SynologyOfficeSheet.switch_sheet(sheet_obj, "Q2")["active_sheet"], "Q2")
            self.assertEqual(SynologyOfficeSheet.rename_sheet(sheet_obj, "Q2_Final", "Q2")["new_name"], "Q2_Final")
            self.assertEqual(SynologyOfficeSheet.duplicate_sheet(sheet_obj, "Q2_Final", "Q2_Copy")["new_sheet_name"], "Q2_Copy")
            self.assertEqual(SynologyOfficeSheet.delete_sheet(sheet_obj, "Q2_Copy")["deleted_sheet"], "Q2_Copy")

            cp = SynologyOfficeSheet.copy_cells(sheet_obj, "A1:B2")
            self.assertEqual(cp["data"], [["A", "B"], ["1", "2"]])
            ps = SynologyOfficeSheet.paste_cells(sheet_obj, "E1")
            self.assertEqual(ps["pasted_cells"], 4)
            cp_ps = SynologyOfficeSheet.copy_and_paste_cells(sheet_obj, "A1:B2", "G1")
            self.assertEqual(cp_ps["pasted_cells"], 4)

    def test_disconnect_and_auto_reinit(self):
        # 1. auto_reinit=False raises RuntimeError on disconnect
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

        # 2. auto_reinit=True automatically re-injects bridge and retries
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

    def test_memory_fallback_and_none_safe_params(self):
        sess = SynologyOfficeSheet.init_office(sheet_name="Main", initial_data=[["Name", "Val"], ["A", 1]])
        self.assertEqual(sess["mode"], "memory")
        self.assertEqual(SynologyOfficeSheet.read_cell(sess, "A2", sheet_name=None), "A")
        SynologyOfficeSheet.write_cell(sess, "B2", 42)
        self.assertEqual(SynologyOfficeSheet.read_cell(sess, "B2"), 42)
        SynologyOfficeSheet.copy_and_paste_cells(sess, "A1:B2", "D1")
        self.assertEqual(SynologyOfficeSheet.read_cell(sess, "E2"), 42)


if __name__ == "__main__":
    unittest.main()
