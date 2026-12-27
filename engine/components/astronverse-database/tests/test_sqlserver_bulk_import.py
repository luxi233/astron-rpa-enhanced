"""Unit tests for SQLServer.bulk_import (SQLServer 批量导入数据)."""

import os
import sqlite3
import sys
import tempfile
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
for extra in (
    ROOT / "engine/shared/astronverse-baseline/src",
    ROOT / "engine/shared/astronverse-actionlib/src",
    ROOT / "engine/components/astronverse-database/src",
):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

for mod_name in ("keyring", "loguru"):
    if mod_name not in sys.modules:
        stub = types.ModuleType(mod_name)
        if mod_name == "loguru":
            stub.logger = types.SimpleNamespace(
                info=lambda *a, **k: None,
                warning=lambda *a, **k: None,
                error=lambda *a, **k: None,
                debug=lambda *a, **k: None,
            )
        sys.modules[mod_name] = stub

from astronverse.database.sqlserver_ext import SQLServer, SQLServerConnectionHandle  # noqa: E402


class TestSQLServerBulkImport(unittest.TestCase):
    def setUp(self):
        self.raw_conn = sqlite3.connect(":memory:")
        self.raw_conn.execute("CREATE TABLE users (id INTEGER, name TEXT, score REAL)")
        self.raw_conn.commit()
        self.handle = SQLServerConnectionHandle(
            conn=self.raw_conn,
            driver_name="pyodbc",
            host="localhost",
            port=1433,
            database="testdb",
            user="sa",
        )

    def tearDown(self):
        self.raw_conn.close()

    def test_bulk_import_from_csv_and_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = os.path.join(tmp, "users.csv")
            with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
                f.write("id,name,score\n1,Alice,95.5\n2,Bob,88.0\n")

            res1 = SQLServer.bulk_import(
                mssql_conn=self.handle,
                table_name="users",
                source=csv_path,
                batch_size=1,
            )
            self.assertEqual(res1["imported_rows"], 2)
            self.assertEqual(res1["batches"], 2)
            self.assertEqual(res1["source_type"], "csv")

            res2 = SQLServer.bulk_import(
                mssql_conn=self.handle,
                table_name="users",
                source=[{"id": 3, "name": "Charlie", "score": 91.0}],
            )
            self.assertEqual(res2["imported_rows"], 1)
            self.assertEqual(res2["source_type"], "memory")

            rows = self.raw_conn.execute("SELECT id, name, score FROM users ORDER BY id").fetchall()
            self.assertEqual(rows, [(1, "Alice", 95.5), (2, "Bob", 88.0), (3, "Charlie", 91.0)])


if __name__ == "__main__":
    unittest.main()
