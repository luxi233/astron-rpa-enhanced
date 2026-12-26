"""SQL Server 扩展指令集单元测试。"""

import sys
import types
import unittest
from pathlib import Path
from unittest import mock

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

try:
    import astronverse.actionlib  # noqa: F401
except Exception:
    _av = sys.modules.setdefault("astronverse", types.ModuleType("astronverse"))
    _al = types.ModuleType("astronverse.actionlib")

    class _EnumItem:
        def __init__(self, v):
            self.value = v

    class _AtomicFormType:
        DEFAULTPASSWORD = _EnumItem("DEFAULTPASSWORD")
        INPUT_PYTHON_TEXTAREAMODAL_VARIABLE = _EnumItem("INPUT_PYTHON_TEXTAREAMODAL_VARIABLE")

    class _AtomicFormTypeMeta:
        def __init__(self, *args, **kwargs):
            pass

    _al.AtomicFormType = _AtomicFormType
    _al.AtomicFormTypeMeta = _AtomicFormTypeMeta
    _atomic_mod = types.ModuleType("astronverse.actionlib.atomic")

    class _AtomicMg:
        @staticmethod
        def param(*args, **kwargs):
            return {}

        @staticmethod
        def atomic(*args, **kwargs):
            def _dec(fn):
                return fn

            return _dec

    _atomic_mod.atomicMg = _AtomicMg
    sys.modules["astronverse.actionlib"] = _al
    sys.modules["astronverse.actionlib.atomic"] = _atomic_mod

from astronverse.database.sqlserver_ext import SQLServer, SQLServerConnectionHandle


class _FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self.description = None
        self.rowcount = 0
        self.fast_executemany = False
        self._rows = []

    def execute(self, sql, params=None):
        self.conn.executed.append((sql, params))
        if sql.startswith("SELECT"):
            self.description = [("id",), ("name",), ("amount",)]
            self._rows = [(1, "OrderA", 120), (2, "OrderB", 340)]
            self.rowcount = len(self._rows)
        elif sql.startswith("UPDATE"):
            self.rowcount = 1
        elif sql.startswith("DELETE"):
            self.rowcount = 1
        else:
            self.rowcount = 1

    def executemany(self, sql, seq_of_params):
        rows = list(seq_of_params)
        self.conn.executed.append((sql, rows))
        self.conn.fast_flags.append(self.fast_executemany)
        self.rowcount = len(rows)

    def fetchall(self):
        return list(self._rows)

    def fetchmany(self, size):
        return list(self._rows[:size])

    def close(self):
        pass


class _FakeSQLServerConnection:
    def __init__(self):
        self.executed = []
        self.fast_flags = []
        self.commits = 0
        self.rollbacks = 0
        self.closed = False

    def cursor(self):
        return _FakeCursor(self)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        self.closed = True


class TestSQLServerExt(unittest.TestCase):
    def test_connect_pyodbc_and_close(self):
        fake_conn = _FakeSQLServerConnection()
        fake_driver = types.SimpleNamespace(connect=mock.MagicMock(return_value=fake_conn))
        with mock.patch("astronverse.database.sqlserver_ext._load_sqlserver_driver", return_value=(fake_driver, "pyodbc")):
            handle = SQLServer.connect(
                host="127.0.0.1",
                port=1433,
                database="erp_db",
                user="sa",
                password="secret",
            )
        self.assertIsInstance(handle, SQLServerConnectionHandle)
        self.assertEqual(handle.driver_name, "pyodbc")
        conn_str = fake_driver.connect.call_args[0][0]
        self.assertIn("SERVER=127.0.0.1,1433", conn_str)
        self.assertIn("DATABASE=erp_db", conn_str)

        self.assertTrue(SQLServer.close(handle)["closed"])
        self.assertTrue(fake_conn.closed)
        with self.assertRaises(RuntimeError):
            handle.get_conn()

    def test_all_crud_execute_and_merge_upsert(self):
        fake_conn = _FakeSQLServerConnection()
        handle = SQLServerConnectionHandle(fake_conn, "pyodbc", "127.0.0.1", 1433, "erp", "sa")

        # 1. Batch insert with fast_executemany
        ins = SQLServer.insert_data(
            handle,
            table_name="dbo.orders",
            data=[{"id": 1, "name": "OrderA", "amount": 120}, {"id": 2, "name": "OrderB", "amount": 340}],
        )
        self.assertEqual(ins["inserted_rows"], 2)
        self.assertTrue(fake_conn.fast_flags[-1])
        self.assertEqual(fake_conn.executed[-1][0], "INSERT INTO [dbo].[orders] ([id], [name], [amount]) VALUES (?, ?, ?)")

        # 2. Query with TOP and OFFSET/FETCH
        q_top = SQLServer.query_data(handle, table_name="dbo.orders", columns=["id", "name"], where={"name": "OrderA"}, limit=5)
        self.assertEqual(q_top["rowcount"], 2)
        self.assertIn("SELECT TOP (5) [id], [name] FROM [dbo].[orders] WHERE [name] = ?", fake_conn.executed[-1][0])

        SQLServer.query_data(handle, table_name="orders", order_by="amount DESC", limit=10, offset=20)
        self.assertIn("ORDER BY [amount] DESC OFFSET 20 ROWS FETCH NEXT 10 ROWS ONLY", fake_conn.executed[-1][0])

        # 3. Execute raw SQL (query & write)
        ex_q = SQLServer.execute_sql(handle, "SELECT id, name, amount FROM dbo.orders WHERE id = ?", params=[1])
        self.assertTrue(ex_q["is_query"])
        self.assertEqual(ex_q["rowcount"], 2)
        ex_w = SQLServer.execute_sql(handle, "CREATE INDEX idx_name ON dbo.orders(name)")
        self.assertFalse(ex_w["is_query"])
        self.assertTrue(ex_w["committed"])

        # 4. Update & Delete safety guards + parameterized queries
        with self.assertRaises(ValueError):
            SQLServer.update_data(handle, table_name="orders", data={"amount": 500})
        upd = SQLServer.update_data(handle, table_name="orders", data={"amount": 500}, where={"id": 1})
        self.assertEqual(upd["updated_rows"], 1)
        self.assertEqual(fake_conn.executed[-1][0], "UPDATE [orders] SET [amount] = ? WHERE [id] = ?")

        with self.assertRaises(ValueError):
            SQLServer.delete_data(handle, table_name="orders")
        dele = SQLServer.delete_data(handle, table_name="orders", where="id = ?", params=[2])
        self.assertEqual(dele["deleted_rows"], 1)

        # 5. Upsert via T-SQL MERGE INTO
        ups = SQLServer.upsert_data(
            handle,
            table_name="dbo.orders",
            data=[{"id": 1, "name": "OrderA", "amount": 999}, {"id": 3, "name": "OrderC", "amount": 50}],
            key_columns=["id"],
        )
        self.assertEqual(ups["affected_rows"], 2)
        self.assertEqual(ups["update_columns"], ["name", "amount"])
        merge_sql = fake_conn.executed[-1][0]
        self.assertTrue(merge_sql.startswith("MERGE INTO [dbo].[orders] AS target"))
        self.assertIn("ON (target.[id] = source.[id])", merge_sql)
        self.assertTrue(merge_sql.endswith(";"))


if __name__ == "__main__":
    unittest.main()
