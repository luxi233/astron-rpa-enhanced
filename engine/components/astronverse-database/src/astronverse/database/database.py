import platform
import sys
from typing import Any

from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta, AtomicLevel
from astronverse.actionlib.atomic import atomicMg
from astronverse.database import DatabaseType
from astronverse.database.core import IDatabaseCore
from astronverse.database.error import *

if sys.platform == "win32":
    from astronverse.database.core_win import DatabaseCore
elif platform.system() in {"Linux", "Darwin"}:
    from astronverse.database.core_unix import DatabaseCore
else:
    raise NotImplementedError("Your platform ({}) is not supported by ({}).".format(platform.system(), "database"))


DatabaseCore: IDatabaseCore = DatabaseCore()


class Database:
    @staticmethod
    @atomicMg.atomic(
        "Database",
        inputList=[
            atomicMg.param("connect_info", types="Dict"),
        ],
        outputList=[atomicMg.param("connect_db_obj", types="Any")],
    )
    def connect_database(connect_info: dict, db_type: DatabaseType = DatabaseType.MySQL):
        connect_db_obj = DatabaseCore.connect(connect_info, db_type)
        return connect_db_obj

    @staticmethod
    @atomicMg.atomic("Database", inputList=[], outputList=[])
    def disconnect_database(database_obj: Any):
        DatabaseCore.disconnect(database_obj)

    @staticmethod
    @atomicMg.atomic("Database", inputList=[], outputList=[])
    def execute_sql(database_obj: Any, sql: str):
        DatabaseCore.execute(database_obj, sql)

    @staticmethod
    @atomicMg.atomic(
        "Database",
        inputList=[],
        outputList=[atomicMg.param("query_db_result", types="Any")],
    )
    def query_sql(database_obj: Any, sql: str):
        query_db_result = DatabaseCore.query(database_obj, sql)
        return query_db_result

    @staticmethod
    @atomicMg.atomic(
        "Database",
        inputList=[
            atomicMg.param(
                "database_obj",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                required=True,
            ),
            atomicMg.param(
                "table_name",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                required=True,
            ),
            atomicMg.param(
                "rows",
                types="List",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                required=True,
            ),
            atomicMg.param(
                "columns",
                types="List",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                required=False,
            ),
            atomicMg.param(
                "batch_size",
                types="Int",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
                required=False,
            ),
        ],
        outputList=[
            atomicMg.param(
                "insert_result",
                types="Dict",
                formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value),
            )
        ],
    )
    def batch_insert(
        database_obj: Any,
        table_name: str,
        rows: list[Any],
        columns: list[str] | None = None,
        batch_size: int = 500,
    ) -> dict[str, Any]:
        """Batch-insert rows (list of dicts or list of sequences) into ``table_name`` using parameterized SQL."""
        import re
        import sqlite3

        ident_re = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
        if not ident_re.match(str(table_name or "")):
            raise ValueError(f"Invalid SQL table_name: {table_name!r}")
        if not rows:
            return {"ok": True, "table": table_name, "inserted": 0, "batches": 0}

        if isinstance(rows[0], dict):
            cols = list(columns) if columns else list(rows[0].keys())
            values_seq = [tuple(r.get(c) for c in cols) for r in rows]
        else:
            if not columns:
                raise ValueError("columns must be provided when rows are sequences.")
            cols = list(columns)
            values_seq = [tuple(r) for r in rows]

        for col in cols:
            if not ident_re.match(str(col or "")):
                raise ValueError(f"Invalid SQL column name: {col!r}")

        is_sqlite = isinstance(database_obj, sqlite3.Connection) or "sqlite" in type(database_obj).__module__.lower()
        placeholder = "?" if is_sqlite else "%s"
        col_clause = ", ".join(cols)
        val_clause = ", ".join([placeholder] * len(cols))
        sql = f"INSERT INTO {table_name} ({col_clause}) VALUES ({val_clause})"

        step = max(1, int(batch_size))
        cursor = database_obj.cursor()
        batches = 0
        try:
            for idx in range(0, len(values_seq), step):
                chunk = values_seq[idx : idx + step]
                cursor.executemany(sql, chunk)
                batches += 1
            if hasattr(database_obj, "commit"):
                database_obj.commit()
        finally:
            if hasattr(cursor, "close"):
                cursor.close()

        return {
            "ok": True,
            "table": table_name,
            "inserted": len(values_seq),
            "batches": batches,
        }
