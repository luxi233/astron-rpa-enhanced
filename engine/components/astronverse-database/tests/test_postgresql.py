"""单元测试：PostgreSQL 扩展 6 条原子指令（建立连接、执行SQL、单条插入+RETURNING、批量插入、查询、关闭连接）。"""

from __future__ import annotations

import os
import sys
import types
import unittest
from unittest.mock import patch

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

from astronverse.database.postgresql import PostgreSQL, PostgreSQLConnectionHandle


class _FakePGCursor:
    def __init__(self, conn):
        self.conn = conn
        self.description = None
        self.rowcount = 0
        self._rows = []

    def execute(self, sql, params=None):
        self.conn.log.append(("execute", sql, params))
        upper = sql.strip().upper()
        if "RETURNING" in upper:
            self.description = [("id",)]
            self._rows = [(9001,)]
            self.rowcount = 1
        elif upper.startswith("SELECT"):
            self.description = [("id",), ("name",)]
            self._rows = [(1, "Alice"), (2, "Bob")]
            self.rowcount = 2
        else:
            self.description = None
            self._rows = []
            self.rowcount = 1

    def executemany(self, sql, batch):
        self.conn.log.append(("executemany", sql, list(batch)))
        self.description = None
        self.rowcount = len(batch)

    def fetchall(self):
        return list(self._rows)

    def fetchmany(self, n):
        return list(self._rows[:n])

    def close(self):
        pass


class _FakePGConnection:
    def __init__(self):
        self.log = []
        self.commits = 0
        self.rollbacks = 0
        self.closed = False

    def cursor(self):
        return _FakePGCursor(self)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        self.closed = True


class _FakePGDriver:
    def __init__(self):
        self.connect_kwargs = None
        self.conn = _FakePGConnection()

    def connect(self, **kwargs):
        self.connect_kwargs = kwargs
        return self.conn


class TestPostgreSQLCommands(unittest.TestCase):
    def setUp(self):
        self.driver = _FakePGDriver()

    def test_connect_with_schema_and_close(self):
        with patch("astronverse.database.postgresql._load_pg_driver", return_value=(self.driver, "psycopg")):
            handle = PostgreSQL.connect(
                host="127.0.0.1",
                port=5432,
                database="analytics",
                user="rpa_user",
                password="secret",
                schema="erp",
            )
        self.assertIsInstance(handle, PostgreSQLConnectionHandle)
        self.assertEqual(self.driver.connect_kwargs["dbname"], "analytics")
        self.assertIn('SET search_path TO "erp", public', self.driver.conn.log[0][1])

        res = PostgreSQL.close(handle)
        self.assertTrue(res["closed"])
        self.assertTrue(self.driver.conn.closed)

    def test_execute_insert_batch_and_query(self):
        handle = PostgreSQLConnectionHandle(self.driver.conn, "psycopg", "localhost", 5432, "db", "u")

        # 1. 执行 SQL
        r_exec = PostgreSQL.execute_sql(handle, "UPDATE orders SET status = %s WHERE id = %s", params=["paid", 1])
        self.assertEqual(r_exec["rowcount"], 1)
        self.assertTrue(r_exec["committed"])

        # 2. 添加单条记录（带 RETURNING + ON CONFLICT DO NOTHING）
        r_ins = PostgreSQL.insert_record(
            handle,
            "public.orders",
            {"order_no": "ORD-1", "amount": 99.5},
            returning_columns="id",
            on_conflict_do_nothing=True,
        )
        self.assertEqual(r_ins["returning"], {"id": 9001})
        self.assertIn('INSERT INTO "public"."orders" ("order_no", "amount") VALUES (%s, %s) ON CONFLICT DO NOTHING RETURNING "id"', self.driver.conn.log[-1][1])

        # 3. 批量添加记录
        rows = [{"order_no": f"ORD-{i}", "amount": i * 10} for i in range(5)]
        r_batch = PostgreSQL.batch_insert(handle, "orders", rows, batch_size=2)
        self.assertEqual(r_batch["inserted_rows"], 5)
        self.assertEqual(r_batch["batches"], 3)

        # 4. 执行 SQL 查询
        r_q = PostgreSQL.query_sql(handle, "SELECT id, name FROM users", return_dict=True)
        self.assertEqual(r_q["columns"], ["id", "name"])
        self.assertEqual(r_q["rows"], [{"id": 1, "name": "Alice"}, {"id": 2, "name": "Bob"}])
        self.assertEqual(r_q["rowcount"], 2)


if __name__ == "__main__":
    unittest.main()
