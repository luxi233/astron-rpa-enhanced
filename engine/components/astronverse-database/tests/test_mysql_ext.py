"""MySQL 扩展操作指令集单元测试。"""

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
        SELECT = _EnumItem("SELECT")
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

from astronverse.database.mysql_ext import MySQL, MySQLConnectionHandle, MySQLTransactionHandle


class _FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self.description = None
        self.rowcount = 0
        self.lastrowid = 0
        self._rows = []

    def execute(self, sql, params=None):
        self.conn.executed.append((sql, params))
        if sql.startswith("SELECT"):
            self.description = [("id",), ("name",), ("score",)]
            self._rows = [(1, "Alice", 95), (2, "Bob", 88)]
            self.rowcount = len(self._rows)
        elif sql.startswith("INSERT"):
            self.rowcount = 1
            self.lastrowid = 101
        elif sql.startswith("UPDATE"):
            self.rowcount = 2
        elif sql.startswith("DELETE"):
            self.rowcount = 1

    def executemany(self, sql, seq_of_params):
        rows = list(seq_of_params)
        self.conn.executed.append((sql, rows))
        self.rowcount = len(rows)
        self.lastrowid = 200 + len(rows)

    def fetchall(self):
        return list(self._rows)

    def fetchmany(self, size):
        return list(self._rows[:size])

    def close(self):
        pass


class _FakeMySQLConnection:
    def __init__(self):
        self.executed = []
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


class TestMySQLExt(unittest.TestCase):
    def test_connect_and_close(self):
        fake_conn = _FakeMySQLConnection()
        fake_driver = types.SimpleNamespace(connect=mock.MagicMock(return_value=fake_conn))
        with mock.patch("astronverse.database.mysql_ext._load_mysql_driver", return_value=(fake_driver, "pymysql")):
            handle = MySQL.connect(
                host="127.0.0.1",
                port=3306,
                user="root",
                password="secret",
                database="demo_db",
            )
        self.assertIsInstance(handle, MySQLConnectionHandle)
        self.assertEqual(handle.driver_name, "pymysql")
        fake_driver.connect.assert_called_once()

        res = MySQL.close(handle)
        self.assertTrue(res["closed"])
        self.assertTrue(fake_conn.closed)
        with self.assertRaises(RuntimeError):
            handle.get_conn()

    def test_crud_and_upsert_lifecycle(self):
        fake_conn = _FakeMySQLConnection()
        handle = MySQLConnectionHandle(fake_conn, "pymysql", "127.0.0.1", 3306, "demo", "root")

        ins = MySQL.insert_data(
            handle,
            table_name="demo.users",
            data=[{"id": 1, "name": "Alice", "score": 95}, {"id": 2, "name": "Bob", "score": 88}],
            ignore_duplicates=True,
            batch_size=10,
        )
        self.assertEqual(ins["inserted_rows"], 2)
        self.assertEqual(ins["batches"], 1)
        self.assertIn("INSERT IGNORE INTO `demo`.`users` (`id`, `name`, `score`) VALUES (%s, %s, %s)", fake_conn.executed[-1][0])

        q = MySQL.query_data(
            handle,
            table_name="users",
            columns=["id", "name", "score"],
            where={"name": "Alice"},
            order_by="score DESC",
            limit=5,
            offset=1,
            return_dict=True,
        )
        self.assertEqual(q["rowcount"], 2)
        self.assertEqual(q["rows"][0]["name"], "Alice")
        self.assertIn("SELECT `id`, `name`, `score` FROM `users` WHERE `name` = %s ORDER BY `score` DESC LIMIT 5 OFFSET 1", fake_conn.executed[-1][0])
        self.assertEqual(fake_conn.executed[-1][1], ("Alice",))

        with self.assertRaises(ValueError):
            MySQL.update_data(handle, table_name="users", data={"score": 100})
        upd = MySQL.update_data(
            handle,
            table_name="users",
            data={"score": 99},
            where={"id": 1},
        )
        self.assertEqual(upd["updated_rows"], 2)
        self.assertEqual(fake_conn.executed[-1][0], "UPDATE `users` SET `score` = %s WHERE `id` = %s")
        self.assertEqual(fake_conn.executed[-1][1], (99, 1))

        with self.assertRaises(ValueError):
            MySQL.delete_data(handle, table_name="users")
        dele = MySQL.delete_data(
            handle,
            table_name="users",
            where="id = %s",
            params=[2],
        )
        self.assertEqual(dele["deleted_rows"], 1)
        self.assertEqual(fake_conn.executed[-1][0], "DELETE FROM `users` WHERE id = %s")
        self.assertEqual(fake_conn.executed[-1][1], (2,))

        ups = MySQL.upsert_data(
            handle,
            table_name="users",
            data=[{"id": 1, "name": "Alice", "score": 100}, {"id": 3, "name": "Cara", "score": 91}],
            key_columns=["id"],
        )
        self.assertEqual(ups["affected_rows"], 2)
        self.assertEqual(ups["update_columns"], ["name", "score"])
        self.assertIn(
            "ON DUPLICATE KEY UPDATE `name` = VALUES(`name`), `score` = VALUES(`score`)",
            fake_conn.executed[-1][0],
        )
        self.assertEqual(fake_conn.commits, 4)

    def test_transaction_lifecycle(self):
        fake_conn = _FakeMySQLConnection()
        handle = MySQLConnectionHandle(fake_conn, "pymysql", "127.0.0.1", 3306, "demo", "root")

        tx = MySQL.open_transaction(handle, isolation_level="READ COMMITTED")
        self.assertIsInstance(tx, MySQLTransactionHandle)
        self.assertEqual(fake_conn.executed[0][0], "SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
        self.assertEqual(fake_conn.executed[1][0], "START TRANSACTION")

        MySQL.insert_data(tx, table_name="users", data={"id": 10, "name": "Dan", "score": 80})
        upd = MySQL.update_data(tx, table_name="users", data={"score": 85}, where={"id": 10})
        self.assertFalse(upd["committed"])
        self.assertEqual(fake_conn.commits, 0)

        c_res = MySQL.commit(tx)
        self.assertTrue(c_res["committed"])
        self.assertEqual(fake_conn.commits, 1)
        self.assertFalse(tx.active)

        tx2 = MySQL.open_transaction(handle)
        MySQL.delete_data(tx2, table_name="users", where={"id": 10})
        self.assertEqual(fake_conn.commits, 1)
        close_res = MySQL.close_transaction(tx2)
        self.assertTrue(close_res["closed"])
        self.assertTrue(close_res["rolled_back"])
        self.assertEqual(fake_conn.rollbacks, 1)
        self.assertFalse(fake_conn.closed)

        tx3 = MySQL.open_transaction(handle)
        rb = MySQL.rollback(tx3)
        self.assertTrue(rb["rolled_back"])
        self.assertEqual(fake_conn.rollbacks, 2)
        with self.assertRaises(RuntimeError):
            tx2.get_conn()


if __name__ == "__main__":
    unittest.main()
