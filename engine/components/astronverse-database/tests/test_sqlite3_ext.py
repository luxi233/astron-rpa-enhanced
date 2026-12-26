"""真实端到端单元测试：Sqlite3 扩展操作 6 条原子指令（连接、建表/执行SQL、批量插入、查询表、导出CSV、关闭）。"""

from __future__ import annotations

import csv
import os
import sys
import tempfile
import types
import unittest

SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

if "astronverse.actionlib" not in sys.modules:
    actionlib_pkg = types.ModuleType("astronverse.actionlib")

    class _MetaCls(type):
        def __getattr__(cls, name):
            return types.SimpleNamespace(value=name)

    class _AtomicFormType(metaclass=_MetaCls):
        pass

    class _AtomicFormTypeMeta:
        def __init__(self, *args, **kwargs):
            pass

    actionlib_pkg.AtomicFormType = _AtomicFormType
    actionlib_pkg.AtomicFormTypeMeta = _AtomicFormTypeMeta

    atomic_mod = types.ModuleType("astronverse.actionlib.atomic")

    class _AtomicMg:
        @staticmethod
        def atomic(*args, **kwargs):
            def _dec(fn):
                return fn

            return _dec

        @staticmethod
        def param(*args, **kwargs):
            return (args, kwargs)

    atomic_mod.atomicMg = _AtomicMg
    sys.modules["astronverse.actionlib"] = actionlib_pkg
    sys.modules["astronverse.actionlib.atomic"] = atomic_mod

from astronverse.database.sqlite3_ext import SQLite3


class TestSQLite3Ext(unittest.TestCase):
    def test_end_to_end_real_sqlite_workflow(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_file = os.path.join(tmpdir, "nested", "orders.db")
            csv_file = os.path.join(tmpdir, "out", "orders.csv")

            # 1. 连接数据库（自动建目录 + WAL）
            conn = SQLite3.connect(db_path=db_file, enable_wal=True)

            # 2. 执行建表 SQL
            r_create = SQLite3.execute_sql(
                conn,
                "CREATE TABLE orders (id INTEGER PRIMARY KEY, customer TEXT, amount REAL)",
            )
            self.assertFalse(r_create["is_query"])

            # 3. 批量插入（含 OR IGNORE 冲突策略与分批）
            rows = [
                {"id": 1, "customer": "张三", "amount": 120.5},
                {"id": 2, "customer": "李四", "amount": 88.0},
                {"id": 3, "customer": "王五", "amount": 350.0},
            ]
            r_ins = SQLite3.batch_insert(conn, "orders", rows, batch_size=2)
            self.assertEqual(r_ins["inserted_rows"], 3)
            self.assertEqual(r_ins["batches"], 2)

            # 重复主键使用 ignore 不报错
            SQLite3.batch_insert(conn, "orders", [{"id": 1, "customer": "重复", "amount": 0}], conflict_policy="ignore")

            # 4. 查询数据表（带 WHERE / ORDER BY / LIMIT）
            r_q = SQLite3.query_table(
                conn,
                "orders",
                columns=["id", "customer", "amount"],
                where="amount >= ?",
                params=[100],
                order_by="amount DESC",
                limit=2,
            )
            self.assertEqual(r_q["rowcount"], 2)
            self.assertEqual(r_q["rows"][0]["customer"], "王五")
            self.assertEqual(r_q["rows"][1]["customer"], "张三")

            # 5. 导出数据至 CSV
            r_csv = SQLite3.export_to_csv(conn, csv_path=csv_file, table_name="orders")
            self.assertEqual(r_csv["exported_rows"], 3)
            self.assertEqual(r_csv["columns"], ["id", "customer", "amount"])
            with open(csv_file, "r", encoding="utf-8-sig") as fp:
                parsed = list(csv.reader(fp))
            self.assertEqual(parsed[0], ["id", "customer", "amount"])
            self.assertEqual(len(parsed), 4)
            self.assertEqual(parsed[1][1], "张三")

            # 6. 关闭数据库
            r_close = SQLite3.close(conn)
            self.assertTrue(r_close["closed"])
            with self.assertRaises(RuntimeError):
                SQLite3.query_table(conn, "orders")


if __name__ == "__main__":
    unittest.main()
