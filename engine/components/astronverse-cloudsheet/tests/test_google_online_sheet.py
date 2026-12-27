"""Unit tests for Web-mode GoogleOnlineSheet (38-command parity & Main World JS bridge)."""

from __future__ import annotations

import ast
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

from astronverse.cloudsheet import google_online_sheet as gs  # noqa: E402
from astronverse.cloudsheet.google_online_sheet import GoogleOnlineSheet  # noqa: E402


class _FakeBrowserExt:
    browser_type = "chrome"

    def __init__(self, handler):
        self._handler = handler
        self.calls = []

    def send_browser_extension(self, browser_type, key, data):
        self.calls.append((browser_type, key, data))
        return self._handler(data)


class TestGoogleOnlineSheet(unittest.TestCase):
    def test_41_atomic_commands_parity(self):
        src = (SRC_DIR / "astronverse/cloudsheet/google_online_sheet.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        methods = []
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name == "GoogleOnlineSheet":
                for item in node.body:
                    if isinstance(item, ast.FunctionDef) and any(
                        "atomic" in ast.unparse(d).lower() for d in item.decorator_list
                    ):
                        methods.append(item.name)
        self.assertEqual(len(methods), 41)
        for extra in ("web_batch_write_cells", "web_duplicate_sheet", "web_copy_and_paste_range"):
            self.assertIn(extra, methods)
        self.assertIn("web_init_sheet", methods)
        self.assertIn("web_set_row_col_size", methods)

    def test_init_and_main_world_invocation(self):
        def handler(data):
            self.assertEqual(data.get("world"), "MAIN")
            return {
                "ok": True,
                "token": "gsheet_bridge_test",
                "url": "/spreadsheets/d/1AbCdEfGh/edit#gid=0",
                "spreadsheet_id": "1AbCdEfGh",
                "engine": "google_web_gviz",
                "sheets": ["Sheet1", "Summary"],
                "active_sheet": "Sheet1",
            }

        ext = _FakeBrowserExt(handler)
        obj = GoogleOnlineSheet.web_init_sheet(browser_obj=ext, auto_reinit=True)
        self.assertEqual(obj["__type__"], "google_web_sheet")
        self.assertEqual(obj["mode"], "browser_ext")
        self.assertEqual(obj["spreadsheet_id"], "1AbCdEfGh")
        self.assertEqual(obj["sheets"], ["Sheet1", "Summary"])
        self.assertEqual(obj["active_sheet"], "Sheet1")

    def test_business_operations_find_replace_filter_csv(self):
        sheet_obj = {
            "__type__": "google_web_sheet",
            "bridge_token": "tok",
            "mode": "cdp",
            "session_id": "s1",
            "auto_reinit": False,
        }
        table = [
            ["Name", "Amount", "Status"],
            ["Alice", "120", "Open"],
            ["Bob", "50", "Done"],
            ["Alice", "200", "Open"],
        ]
        writes = []
        deletes = []

        def fake_invoke(_obj, action, payload=None):
            payload = payload or {}
            if action == "read_range":
                return {"values": [list(r) for r in table]}
            if action == "write_range":
                writes.append((payload["cell_range"], payload["values"]))
                return {"written_rows": len(payload["values"])}
            if action == "delete_row_col":
                deletes.append((payload["target_type"], payload["index_zero"]))
                return {"deleted": True}
            if action == "get_row_col_count":
                return {"row_count": len(table), "col_count": 3, "first_free_row": len(table) + 1, "first_free_col": 4}
            raise AssertionError(f"Unexpected action: {action}")

        with patch.object(gs, "_invoke_bridge", side_effect=fake_invoke):
            hits = GoogleOnlineSheet.web_find_cells(sheet_obj, keyword="Alice", match_mode="exact")
            self.assertEqual([h["cell"] for h in hits], ["A2", "A4"])

            rep = GoogleOnlineSheet.web_replace_text(sheet_obj, find_text="Open", replace_text="Closed")
            self.assertEqual(rep["replaced_count"], 2)
            self.assertEqual(rep["cells"], ["C2", "C4"])

            filtered = GoogleOnlineSheet.web_filter_rows(sheet_obj, col="B", operator="gt", value="100")
            self.assertEqual([r["row_index"] for r in filtered], [2, 4])

            del_res = GoogleOnlineSheet.web_delete_rows_by_condition(sheet_obj, col="C", operator="eq", value="Open")
            self.assertEqual(del_res["deleted_rows"], [2, 4])
            # Must delete bottom-up (row index 3 then 1 in 0-based)
            self.assertEqual(deletes, [("row", 3), ("row", 1)])

            # Copy & paste
            copied = GoogleOnlineSheet.web_copy_range(sheet_obj, cell_range="A1:C4")
            self.assertEqual(copied["rows"], 4)
            pasted = GoogleOnlineSheet.web_paste_range(sheet_obj, target_cell="E2")
            self.assertEqual(pasted["range"], "E2:G5")

            # Export & Import CSV
            with tempfile.TemporaryDirectory() as tmp:
                csv_path = pathlib.Path(tmp) / "out.csv"
                exp = GoogleOnlineSheet.web_export_csv(sheet_obj, file_path=str(csv_path))
                self.assertEqual(exp["exported_rows"], 4)
                imp = GoogleOnlineSheet.web_import_csv(
                    sheet_obj, file_path=str(csv_path), start_cell="A1", import_mode="append"
                )
                self.assertEqual(imp["imported_rows"], 4)
                self.assertEqual(imp["start_row"], 5)

    def test_none_safe_parameters(self):
        sheet_obj = {
            "__type__": "google_web_sheet",
            "bridge_token": "tok",
            "mode": "cdp",
            "session_id": "s1",
            "auto_reinit": False,
        }
        with patch.object(gs, "_invoke_bridge", return_value={"values": [["ok"]]}):
            self.assertEqual(GoogleOnlineSheet.web_read_cell(sheet_obj, cell="A1", sheet_name=None), "ok")


if __name__ == "__main__":
    unittest.main()
