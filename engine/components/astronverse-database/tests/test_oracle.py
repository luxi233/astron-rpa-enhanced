"""单元测试：Oracle 指令集 7 条原子指令（连接池、执行SQL、批量插入、MERGE更新插入、事务回滚、关闭连接池、存储过程）。"""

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

from astronverse.database.oracle import Oracle, OraclePoolHandle, build_merge_sql


class _FakeVar:
    def __init__(self, var_type, value=None):
        self.var_type = var_type
        self._value = value

    def getvalue(self):
        return self._value


class _FakeRefCursor:
    def __init__(self):
        self.description = [("ID",), ("NAME",)]
        self._rows = [(1, "Alice"), (2, "Bob")]
        self.closed = False

    def fetchall(self):
        return list(self._rows)

    def fetchmany(self, n):
        return list(self._rows[:n])

    def close(self):
        self.closed = True


class _FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self.description = None
        self.rowcount = 0
        self._rows = []
        self.closed = False

    def execute(self, sql, params=None):
        self.conn.log.append(("execute", sql, params))
        if "FAIL_TX" in sql:
            raise RuntimeError("ORA-00001: unique constraint violated")
        if sql.strip().upper().startswith("SELECT"):
            self.description = [("ID",), ("NAME",)]
            self._rows = [(101, "张三"), (102, "李四")]
            self.rowcount = len(self._rows)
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

    def var(self, var_type):
        return _FakeVar(var_type)

    def callproc(self, proc_name, args=None, keyword_parameters=None):
        self.conn.log.append(("callproc", proc_name, args, keyword_parameters))
        if args:
            for item in args:
                if isinstance(item, _FakeVar):
                    if item.var_type == "CURSOR":
                        item._value = _FakeRefCursor()
                    else:
                        item._value = "PROC_OK"

    def close(self):
        self.closed = True


class _FakeConnection:
    def __init__(self):
        self.log = []
        self.commits = 0
        self.rollbacks = 0

    def cursor(self):
        return _FakeCursor(self)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


class _FakePool:
    def __init__(self):
        self.conn = _FakeConnection()
        self.acquired = 0
        self.released = 0
        self.closed = False
        self.force_closed = None

    def acquire(self):
        self.acquired += 1
        return self.conn

    def release(self, conn):
        self.released += 1

    def close(self, force=False):
        self.closed = True
        self.force_closed = force


class _FakeOracleDriver:
    DB_TYPE_VARCHAR = "VARCHAR"
    DB_TYPE_NUMBER = "NUMBER"
    DB_TYPE_CURSOR = "CURSOR"

    def __init__(self):
        self.created_kwargs = None
        self.pool = _FakePool()

    @staticmethod
    def makedsn(host, port, service_name=None, sid=None):
        return f"{host}:{port}/{service_name or sid}"

    def create_pool(self, **kwargs):
        self.created_kwargs = kwargs
        return self.pool


class TestOracleCommands(unittest.TestCase):
    def setUp(self):
        self.driver = _FakeOracleDriver()
        self.handle = OraclePoolHandle(
            pool=self.driver.pool,
            driver=self.driver,
            driver_name="oracledb",
            dsn="127.0.0.1:1521/orclpdb1",
            user="scott",
        )

    def test_create_and_close_pool(self):
        with patch("astronverse.database.oracle._load_oracle_driver", return_value=(self.driver, "oracledb")):
            pool_handle = Oracle.create_pool(
                host="10.0.0.5",
                port=1521,
                user="scott",
                password="tiger",
                service_name="orclpdb1",
                min_size=2,
                max_size=8,
            )
        self.assertIsInstance(pool_handle, OraclePoolHandle)
        self.assertEqual(self.driver.created_kwargs["dsn"], "10.0.0.5:1521/orclpdb1")
        self.assertEqual(self.driver.created_kwargs["min"], 2)
        self.assertEqual(self.driver.created_kwargs["max"], 8)

        res = Oracle.close_pool(pool_handle, force=True)
        self.assertTrue(res["closed"])
        self.assertTrue(self.driver.pool.closed)
        self.assertTrue(self.driver.pool.force_closed)

    def test_execute_sql_select_and_dml(self):
        q = Oracle.execute_sql(self.handle, "SELECT ID, NAME FROM EMP WHERE ID > :1", params=[100], return_dict=True)
        self.assertTrue(q["is_query"])
        self.assertEqual(q["columns"], ["ID", "NAME"])
        self.assertEqual(q["rows"], [{"ID": 101, "NAME": "张三"}, {"ID": 102, "NAME": "李四"}])

        dml = Oracle.execute_sql(self.handle, "UPDATE EMP SET NAME = :1 WHERE ID = :2", params=["王五", 101])
        self.assertFalse(dml["is_query"])
        self.assertEqual(dml["rowcount"], 1)
        self.assertEqual(self.driver.pool.conn.commits, 1)

    def test_batch_insert_chunking(self):
        rows = [{"ID": i, "NAME": f"u{i}"} for i in range(5)]
        res = Oracle.batch_insert(self.handle, "HR.EMPLOYEES", rows, batch_size=2)
        self.assertEqual(res["inserted_rows"], 5)
        self.assertEqual(res["batches"], 3)
        self.assertEqual(self.driver.pool.conn.commits, 1)
        first_call = self.driver.pool.conn.log[0]
        self.assertEqual(first_call[0], "executemany")
        self.assertIn("INSERT INTO HR.EMPLOYEES (ID, NAME) VALUES (:1, :2)", first_call[1])

    def test_build_merge_sql_and_upsert(self):
        sql, upd = build_merge_sql("HR.EMP", ["ID", "NAME", "DEPT"], ["ID"])
        self.assertEqual(upd, ["NAME", "DEPT"])
        self.assertIn("MERGE INTO HR.EMP t", sql)
        self.assertIn("ON (t.ID = s.ID)", sql)
        self.assertIn("WHEN MATCHED THEN UPDATE SET t.NAME = s.NAME, t.DEPT = s.DEPT", sql)
        self.assertIn("WHEN NOT MATCHED THEN INSERT (ID, NAME, DEPT) VALUES (s.ID, s.NAME, s.DEPT)", sql)

        res = Oracle.upsert(
            self.handle,
            "HR.EMP",
            [{"ID": 1, "NAME": "A", "DEPT": "IT"}, {"ID": 2, "NAME": "B", "DEPT": "HR"}],
            key_columns="ID",
        )
        self.assertEqual(res["affected_rows"], 2)
        self.assertEqual(res["update_columns"], ["NAME", "DEPT"])
        self.assertEqual(self.driver.pool.conn.commits, 1)

    def test_execute_transaction_commit_and_rollback(self):
        tx_ok = Oracle.execute_transaction(
            self.handle,
            [
                {"sql": "UPDATE ACC SET BAL = BAL - :1 WHERE ID = 1", "params": [50]},
                {"sql": "UPDATE ACC SET BAL = BAL + :1 WHERE ID = 2", "params": [50]},
            ],
        )
        self.assertTrue(tx_ok["committed"])
        self.assertEqual(tx_ok["statement_count"], 2)
        self.assertEqual(self.driver.pool.conn.commits, 1)

        with self.assertRaises(RuntimeError):
            Oracle.execute_transaction(
                self.handle,
                ["UPDATE ACC SET BAL = 0 WHERE ID = 1", "INSERT INTO FAIL_TX VALUES (1)"],
            )
        self.assertEqual(self.driver.pool.conn.rollbacks, 1)

    def test_call_procedure_with_out_and_ref_cursor(self):
        res = Oracle.call_procedure(
            self.handle,
            "PKG_ORDER.GET_SUMMARY",
            in_params=[2026],
            out_param_types=["str", "cursor"],
        )
        self.assertEqual(res["proc_name"], "PKG_ORDER.GET_SUMMARY")
        self.assertEqual(res["out_params"][0], "PROC_OK")
        self.assertEqual(
            res["out_params"][1],
            {"columns": ["ID", "NAME"], "rows": [{"ID": 1, "NAME": "Alice"}, {"ID": 2, "NAME": "Bob"}]},
        )
        self.assertEqual(self.driver.pool.conn.commits, 1)


if __name__ == "__main__":
    unittest.main()
