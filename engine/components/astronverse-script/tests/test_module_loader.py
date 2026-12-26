"""PythonModuleLoader 单元测试。"""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import types
import unittest

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

try:
    from astronverse.actionlib.atomic import atomicMg  # noqa: F401
except Exception:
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
    sys.modules.setdefault("astronverse.actionlib", types.ModuleType("astronverse.actionlib"))
    sys.modules["astronverse.actionlib.atomic"] = atomic_mod

from astronverse.script.module_loader import PythonModuleLoader


class TestPythonModuleLoader(unittest.TestCase):
    def test_import_path_module_file_and_reload_and_call(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            py_file = Path(td) / "calc_helper.py"
            py_file.write_text("FACTOR = 2\ndef multiply(x, y=1):\n    return (x + y) * FACTOR\n", encoding="utf-8")

            mod = PythonModuleLoader.import_path_module(str(py_file), module_name="test_calc_helper_mod")
            self.assertEqual(mod.multiply(3, 4), 14)

            # 修改源码后重新加载生效
            py_file.write_text("FACTOR = 10\ndef multiply(x, y=1):\n    return (x + y) * FACTOR\n", encoding="utf-8")
            res = PythonModuleLoader.import_path_module(
                str(py_file),
                module_name="test_calc_helper_mod",
                reload_if_loaded=True,
                call_function="multiply",
                func_args=[3],
                func_kwargs={"y": 2},
            )
            self.assertEqual(res, 50)

    def test_import_path_module_package_dir(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td) / "my_pkg"
            pkg.mkdir()
            (pkg / "sub.py").write_text("VALUE = 99\n", encoding="utf-8")
            (pkg / "__init__.py").write_text("from .sub import VALUE\n", encoding="utf-8")

            mod = PythonModuleLoader.import_path_module(str(pkg), module_name="test_my_pkg_mod")
            self.assertEqual(mod.VALUE, 99)

    def test_import_app_module_by_folder_and_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            apps_root = Path(td)
            app1 = apps_root / "app_uuid_001"
            (app1 / "modules").mkdir(parents=True)
            (app1 / "app.json").write_text(json.dumps({"name": "财务对账应用"}), encoding="utf-8")
            (app1 / "modules" / "reconcile.py").write_text(
                "def check_balance(a, b):\n    return a - b\n", encoding="utf-8"
            )

            mod = PythonModuleLoader.import_app_module(
                app_name="财务对账应用",
                module_name="reconcile",
                apps_root_dir=str(apps_root),
            )
            self.assertEqual(mod.check_balance(100, 35), 65)

            diff = PythonModuleLoader.import_app_module(
                app_name="app_uuid_001",
                module_name="reconcile.py",
                apps_root_dir=str(apps_root),
                call_function="check_balance",
                func_args=[200, 80],
            )
            self.assertEqual(diff, 120)

            with self.assertRaises(FileNotFoundError):
                PythonModuleLoader.import_app_module("不存在的应用", "reconcile", apps_root_dir=str(apps_root))


if __name__ == "__main__":
    unittest.main()
