"""CSV 扩展指令集单元测试。"""

from __future__ import annotations

import csv
import sys
import tempfile
import types
import unittest
from pathlib import Path

DT_SRC = Path(__file__).resolve().parents[1] / "src"
if DT_SRC.exists() and str(DT_SRC) not in sys.path:
    sys.path.insert(0, str(DT_SRC))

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

from astronverse.datatable.csv_ext import CsvExt  # noqa: E402


class TestCsvExt(unittest.TestCase):
    def test_create_and_append_csv_with_header_alignment(self):
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "orders"
            c_res = CsvExt.create_csv(
                file_path=str(csv_path),
                headers=["order_id", "customer", "amount"],
                rows=[["O1", "张三", 100]],
            )
            real_path = Path(c_res["file_path"])
            self.assertEqual(real_path.suffix, ".csv")
            self.assertEqual(c_res["rows_written"], 1)

            # 追加单行列表 + 字典列表（乱序键自动按表头对齐）
            a1 = CsvExt.append_csv(str(real_path), ["O2", "李四", 200])
            self.assertEqual(a1["rows_appended"], 1)

            a2 = CsvExt.append_csv(
                str(real_path),
                [{"amount": 350, "customer": "王五", "order_id": "O3"}],
            )
            self.assertEqual(a2["rows_appended"], 1)

            # 读取验证无重复 BOM 且内容正确
            raw_bytes = real_path.read_bytes()
            self.assertEqual(raw_bytes.count(b"\xef\xbb\xbf"), 1)

            with real_path.open("r", encoding="utf-8-sig", newline="") as f:
                rows = list(csv.reader(f))
            self.assertEqual(
                rows,
                [
                    ["order_id", "customer", "amount"],
                    ["O1", "张三", "100"],
                    ["O2", "李四", "200"],
                    ["O3", "王五", "350"],
                ],
            )

    def test_overwrite_guard_and_create_if_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "items.csv"
            CsvExt.create_csv(str(p), rows=[{"name": "A", "price": 10}])
            with self.assertRaises(FileExistsError):
                CsvExt.create_csv(str(p), rows=[["B", 20]], overwrite=False)

            missing = Path(tmp) / "missing.csv"
            with self.assertRaises(FileNotFoundError):
                CsvExt.append_csv(str(missing), [["X", 1]], create_if_missing=False)

            res = CsvExt.append_csv(str(missing), [{"k": "v"}], create_if_missing=True)
            self.assertEqual(res["rows_appended"], 1)
            self.assertTrue(missing.is_file())


if __name__ == "__main__":
    unittest.main()
