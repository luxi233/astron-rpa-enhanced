"""SAP HANA SQL 扩展指令集单元测试。"""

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

from astronverse.database.hana_ext import Hana, HanaConnectionHandle


class _FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self.description = None
        self.rowcount = 0
        self._rows = []

    def execute(self, sql, params=None):
        self.conn.executed.append((sql, params))
        if sql.startswith("SELECT"):
            self.description = [("MATNR",), ("MENGE",)]
            self._rows = [("M001", 10), ("M002", 25)]
            self.rowcount = len(self._rows)
        else:
            self.rowcount = 1

    def executemany(self, sql, seq_of_params):
        rows = list(seq_of_params)
        self.conn.executed.append((sql, rows))
        self.rowcount = len(rows)

    def fetchall(self):
        return list(self._rows)

    def fetchmany(self, size):
        return list(self._rows[:size])

    def close(self):
        pass


class _FakeHanaConnection:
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


class TestHanaExt(unittest.TestCase):
    def test_connect_batch_execute_and_close(self):
        fake_conn = _FakeHanaConnection()
        fake_driver = types.SimpleNamespace(connect=mock.MagicMock(return_value=fake_conn))
        with mock.patch("astronverse.database.hana_ext._load_hana_driver", return_value=(fake_driver, "hdbcli.dbapi")):
            handle = Hana.connect(
                host="10.0.0.5",
                port=30015,
                user="SYSTEM",
                password="secret",
                schema="SAPABAP1",
                encrypt=True,
            )
        self.assertIsInstance(handle, HanaConnectionHandle)
        self.assertEqual(handle.schema, "SAPABAP1")
        fake_driver.connect.assert_called_once()

        # Batch insert
        ins = Hana.batch_insert(
            handle,
            table_name="SAPABAP1.ZORDERS",
            rows=[{"MATNR": "M001", "MENGE": 10}, {"MATNR": "M002", "MENGE": 25}],
        )
        self.assertEqual(ins["inserted_rows"], 2)
        self.assertEqual(fake_conn.executed[-1][0], 'INSERT INTO "SAPABAP1"."ZORDERS" ("MATNR", "MENGE") VALUES (?, ?)')

        # Batch upsert (SAP HANA native UPSERT WITH PRIMARY KEY)
        ups = Hana.batch_insert(
            handle,
            table_name="ZORDERS",
            rows=[["M001", 99]],
            columns=["MATNR", "MENGE"],
            upsert=True,
        )
        self.assertEqual(ups["inserted_rows"], 1)
        self.assertEqual(fake_conn.executed[-1][0], 'UPSERT "ZORDERS" ("MATNR", "MENGE") VALUES (?, ?) WITH PRIMARY KEY')

        # Execute query & DDL
        q = Hana.execute_sql(handle, 'SELECT "MATNR", "MENGE" FROM "ZORDERS" WHERE "MENGE" > ?', params=[5])
        self.assertTrue(q["is_query"])
        self.assertEqual(q["rowcount"], 2)
        self.assertEqual(q["rows"][0]["MATNR"], "M001")

        w = Hana.execute_sql(handle, 'DELETE FROM "ZORDERS" WHERE "MATNR" = ?', params=["M002"])
        self.assertFalse(w["is_query"])
        self.assertTrue(w["committed"])

        # Close
        self.assertTrue(Hana.close(handle)["closed"])
        self.assertTrue(fake_conn.closed)
        with self.assertRaises(RuntimeError):
            handle.get_conn()


if __name__ == "__main__":
    unittest.main()
