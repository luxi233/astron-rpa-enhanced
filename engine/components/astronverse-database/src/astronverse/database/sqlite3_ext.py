"""Sqlite3 扩展操作指令集（基于 Python 标准库 sqlite3，零外部依赖）。

包含 6 条原子指令：
1. SQLite3.connect       — 连接 Sqlite3 数据库
2. SQLite3.close         — 关闭 Sqlite3 数据库
3. SQLite3.execute_sql   — 执行 SQL 语句
4. SQLite3.query_table   — 查询数据表
5. SQLite3.batch_insert  — 批量插入数据
6. SQLite3.export_to_csv — 导出数据至 CSV
"""

from __future__ import annotations

import csv
import json
import os
import re
import sqlite3
from typing import Any

from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta
from astronverse.actionlib.atomic import atomicMg

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_QUALIFIED_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)?$")


def _validate_sqlite_ident(name: str, *, allow_qualified: bool = False, label: str = "标识符") -> str:
    clean = str(name or "").strip()
    pattern = _QUALIFIED_IDENT_RE if allow_qualified else _IDENT_RE
    if not clean or not pattern.match(clean):
        raise ValueError(f"非法 Sqlite3 {label}: {name!r}")
    return clean


def _quote_ident(name: str, *, allow_qualified: bool = False, label: str = "标识符") -> str:
    clean = _validate_sqlite_ident(name, allow_qualified=allow_qualified, label=label)
    return ".".join(f'"{part}"' for part in clean.split("."))


def _parse_json_or_raw(val: Any) -> Any:
    if val is None or val == "":
        return None
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return None
        try:
            return json.loads(s)
        except Exception:
            return val
    return val


def _normalize_col_list(columns: Any) -> list[str]:
    if columns is None or columns == "":
        return []
    if isinstance(columns, str):
        raw = [c.strip() for c in re.split(r"[,;\n\r]+", columns) if c.strip()]
    elif isinstance(columns, (list, tuple)):
        raw = [str(c).strip() for c in columns if str(c).strip()]
    else:
        raise ValueError(f"列名参数必须为列表或逗号分隔字符串: {columns!r}")
    return [_validate_sqlite_ident(c, label="列名") for c in raw]


def _normalize_rows(rows: Any, columns: Any = None) -> tuple[list[str], list[tuple[Any, ...]]]:
    parsed = _parse_json_or_raw(rows)
    if not isinstance(parsed, (list, tuple)) or len(parsed) == 0:
        return [], []

    explicit_cols = _normalize_col_list(columns)
    first = parsed[0]
    if isinstance(first, dict):
        cols = explicit_cols or [_validate_sqlite_ident(k, label="列名") for k in first.keys()]
        return cols, [tuple(r.get(c) for c in cols) for r in parsed]

    if isinstance(first, (list, tuple)):
        if not explicit_cols:
            raise ValueError("当 rows 为二维列表时，必须提供 columns 目标列名列表")
        tuples = []
        for idx, r in enumerate(parsed):
            if not isinstance(r, (list, tuple)) or len(r) != len(explicit_cols):
                raise ValueError(f"第 {idx} 行列数与 columns({len(explicit_cols)}) 不一致")
            tuples.append(tuple(r))
        return explicit_cols, tuples

    raise ValueError("rows 必须是字典列表或二维列表")


def _fetch_cursor(cursor: sqlite3.Cursor, return_dict: bool = True, fetch_size: int = 0) -> tuple[list[str], list[Any]]:
    desc = cursor.description
    if not desc:
        return [], []
    cols = [str(col[0]) for col in desc]
    raw_rows = cursor.fetchmany(int(fetch_size)) if fetch_size and int(fetch_size) > 0 else cursor.fetchall()
    if return_dict:
        return cols, [dict(zip(cols, row)) for row in raw_rows]
    return cols, [list(row) for row in raw_rows]


class SQLite3ConnectionHandle:
    """Sqlite3 连接对象轻量封装。"""

    def __init__(self, conn: sqlite3.Connection, db_path: str):
        self.conn = conn
        self.db_path = db_path
        self.closed = False

    def get_conn(self) -> sqlite3.Connection:
        if self.closed:
            raise RuntimeError("Sqlite3 数据库连接已关闭，请重新连接")
        return self.conn

    def close(self) -> None:
        if self.closed:
            return
        self.conn.close()
        self.closed = True


def _unwrap_sqlite_conn(sqlite_conn: Any) -> sqlite3.Connection:
    if sqlite_conn is None:
        raise ValueError("sqlite_conn 不能为空，请先调用「连接 Sqlite3 数据库」")
    if isinstance(sqlite_conn, SQLite3ConnectionHandle):
        return sqlite_conn.get_conn()
    if isinstance(sqlite_conn, sqlite3.Connection) or hasattr(sqlite_conn, "cursor"):
        return sqlite_conn
    raise TypeError("sqlite_conn 必须是「连接 Sqlite3 数据库」返回的连接对象")


class SQLite3:
    """Sqlite3 扩展操作指令集。"""

    @staticmethod
    @atomicMg.atomic(
        "SQLite3",
        inputList=[
            atomicMg.param("db_path", types="Str", required=False),
            atomicMg.param("timeout", types="Float", required=False),
            atomicMg.param("enable_wal", types="Bool", required=False),
            atomicMg.param("check_same_thread", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("sqlite_conn", types="Any")],
    )
    def connect(
        db_path: str = ":memory:",
        timeout: float = 15.0,
        enable_wal: bool = True,
        check_same_thread: bool = False,
    ) -> SQLite3ConnectionHandle:
        """连接 Sqlite3 数据库文件（支持 :memory: 内存库，文件目录不存在时自动创建）。"""
        path_clean = str(db_path or ":memory:").strip() or ":memory:"
        if path_clean != ":memory:":
            parent = os.path.dirname(os.path.abspath(path_clean))
            if parent:
                os.makedirs(parent, exist_ok=True)

        conn = sqlite3.connect(
            path_clean,
            timeout=float(timeout or 15.0),
            check_same_thread=bool(check_same_thread),
        )
        if enable_wal and path_clean != ":memory:":
            try:
                conn.execute("PRAGMA journal_mode=WAL")
            except Exception:
                pass

        return SQLite3ConnectionHandle(conn=conn, db_path=path_clean)

    @staticmethod
    @atomicMg.atomic(
        "SQLite3",
        inputList=[
            atomicMg.param("sqlite_conn", types="Any"),
        ],
        outputList=[atomicMg.param("close_result", types="Dict")],
    )
    def close(sqlite_conn: Any) -> dict[str, Any]:
        """关闭 Sqlite3 数据库连接。"""
        if sqlite_conn is None:
            return {"closed": True}
        if isinstance(sqlite_conn, SQLite3ConnectionHandle):
            sqlite_conn.close()
        elif hasattr(sqlite_conn, "close"):
            sqlite_conn.close()
        return {"closed": True}

    @staticmethod
    @atomicMg.atomic(
        "SQLite3",
        inputList=[
            atomicMg.param("sqlite_conn", types="Any"),
            atomicMg.param("sql", types="Str"),
            atomicMg.param("params", types="Any", required=False),
            atomicMg.param("return_dict", types="Bool", required=False),
            atomicMg.param("fetch_size", types="Int", required=False),
            atomicMg.param("auto_commit", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def execute_sql(
        sqlite_conn: Any,
        sql: str,
        params: Any = None,
        return_dict: bool = True,
        fetch_size: int = 0,
        auto_commit: bool = True,
    ) -> dict[str, Any]:
        """执行任意 Sqlite3 SQL 语句（自动区分 SELECT 查询与 DML/DDL 写入）。"""
        sql_clean = str(sql or "").strip()
        if not sql_clean:
            raise ValueError("sql 不能为空")
        conn = _unwrap_sqlite_conn(sqlite_conn)
        bound = _parse_json_or_raw(params)
        cursor = conn.cursor()
        try:
            if bound is None:
                cursor.execute(sql_clean)
            else:
                cursor.execute(sql_clean, bound)

            if cursor.description:
                cols, rows = _fetch_cursor(cursor, return_dict=bool(return_dict), fetch_size=int(fetch_size or 0))
                return {
                    "is_query": True,
                    "columns": cols,
                    "rows": rows,
                    "rowcount": len(rows),
                    "lastrowid": None,
                }

            rowcount = int(cursor.rowcount if cursor.rowcount is not None else 0)
            lastrowid = cursor.lastrowid
            if auto_commit:
                conn.commit()
            return {
                "is_query": False,
                "columns": [],
                "rows": [],
                "rowcount": rowcount,
                "lastrowid": lastrowid,
            }
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            raise
        finally:
            cursor.close()

    @staticmethod
    @atomicMg.atomic(
        "SQLite3",
        inputList=[
            atomicMg.param("sqlite_conn", types="Any"),
            atomicMg.param("table_name", types="Str"),
            atomicMg.param("columns", types="Any", required=False),
            atomicMg.param("where", types="Str", required=False),
            atomicMg.param("params", types="Any", required=False),
            atomicMg.param("order_by", types="Str", required=False),
            atomicMg.param("limit", types="Int", required=False),
            atomicMg.param("offset", types="Int", required=False),
            atomicMg.param("return_dict", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("query_result", types="Dict")],
    )
    def query_table(
        sqlite_conn: Any,
        table_name: str,
        columns: Any = None,
        where: str = "",
        params: Any = None,
        order_by: str = "",
        limit: int = 0,
        offset: int = 0,
        return_dict: bool = True,
    ) -> dict[str, Any]:
        """按表名便捷查询 Sqlite3 数据表（支持指定列、WHERE 条件、排序与分页）。"""
        safe_table = _quote_ident(table_name, allow_qualified=True, label="表名")
        col_list = _normalize_col_list(columns)
        col_expr = ", ".join(f'"{c}"' for c in col_list) if col_list else "*"

        sql_parts = [f"SELECT {col_expr} FROM {safe_table}"]
        if str(where or "").strip():
            sql_parts.append(f"WHERE {str(where).strip()}")
        if str(order_by or "").strip():
            sql_parts.append(f"ORDER BY {str(order_by).strip()}")
        if limit and int(limit) > 0:
            sql_parts.append(f"LIMIT {int(limit)}")
            if offset and int(offset) > 0:
                sql_parts.append(f"OFFSET {int(offset)}")

        sql = " ".join(sql_parts)
        conn = _unwrap_sqlite_conn(sqlite_conn)
        bound = _parse_json_or_raw(params)
        cursor = conn.cursor()
        try:
            if bound is None:
                cursor.execute(sql)
            else:
                cursor.execute(sql, bound)
            cols, rows = _fetch_cursor(cursor, return_dict=bool(return_dict))
            return {
                "table": table_name,
                "columns": cols,
                "rows": rows,
                "rowcount": len(rows),
            }
        finally:
            cursor.close()

    @staticmethod
    @atomicMg.atomic(
        "SQLite3",
        inputList=[
            atomicMg.param("sqlite_conn", types="Any"),
            atomicMg.param("table_name", types="Str"),
            atomicMg.param(
                "rows",
                types="List",
                formType=AtomicFormTypeMeta(AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
            ),
            atomicMg.param("columns", types="List", required=False),
            atomicMg.param(
                "conflict_policy",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.SELECT.value,
                    params={
                        "filters": [
                            {"label": "冲突报错 (abort)", "value": "abort"},
                            {"label": "冲突忽略 (ignore)", "value": "ignore"},
                            {"label": "冲突替换 (replace)", "value": "replace"},
                        ]
                    },
                ),
                required=False,
            ),
            atomicMg.param("batch_size", types="Int", required=False),
            atomicMg.param("auto_commit", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("insert_result", types="Dict")],
    )
    def batch_insert(
        sqlite_conn: Any,
        table_name: str,
        rows: list[Any],
        columns: list[str] | None = None,
        conflict_policy: str = "abort",
        batch_size: int = 1000,
        auto_commit: bool = True,
    ) -> dict[str, Any]:
        """向 Sqlite3 指定表分批批量插入数据（支持 OR IGNORE / OR REPLACE 冲突策略）。"""
        safe_table = _quote_ident(table_name, allow_qualified=True, label="表名")
        cols, tuple_rows = _normalize_rows(rows, columns)
        if not tuple_rows:
            return {"table": table_name, "columns": cols, "inserted_rows": 0, "batches": 0}

        policy = str(conflict_policy or "abort").strip().lower()
        prefix_map = {
            "abort": "INSERT",
            "ignore": "INSERT OR IGNORE",
            "replace": "INSERT OR REPLACE",
        }
        if policy not in prefix_map:
            raise ValueError(f"不支持的冲突策略: {conflict_policy}（可选 abort / ignore / replace）")

        quoted_cols = ", ".join(f'"{c}"' for c in cols)
        placeholders = ", ".join(["?"] * len(cols))
        sql = f"{prefix_map[policy]} INTO {safe_table} ({quoted_cols}) VALUES ({placeholders})"

        chunk_size = max(1, int(batch_size or 1000))
        batches = 0
        conn = _unwrap_sqlite_conn(sqlite_conn)
        cursor = conn.cursor()
        try:
            for start in range(0, len(tuple_rows), chunk_size):
                chunk = tuple_rows[start : start + chunk_size]
                cursor.executemany(sql, chunk)
                batches += 1
            if auto_commit:
                conn.commit()
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            raise
        finally:
            cursor.close()

        return {
            "table": table_name,
            "columns": cols,
            "inserted_rows": len(tuple_rows),
            "batches": batches,
        }

    @staticmethod
    @atomicMg.atomic(
        "SQLite3",
        inputList=[
            atomicMg.param("sqlite_conn", types="Any"),
            atomicMg.param("csv_path", types="Str"),
            atomicMg.param("table_name", types="Str", required=False),
            atomicMg.param("sql", types="Str", required=False),
            atomicMg.param("params", types="Any", required=False),
            atomicMg.param("include_header", types="Bool", required=False),
            atomicMg.param("encoding", types="Str", required=False),
            atomicMg.param("delimiter", types="Str", required=False),
        ],
        outputList=[atomicMg.param("export_result", types="Dict")],
    )
    def export_to_csv(
        sqlite_conn: Any,
        csv_path: str,
        table_name: str = "",
        sql: str = "",
        params: Any = None,
        include_header: bool = True,
        encoding: str = "utf-8-sig",
        delimiter: str = ",",
    ) -> dict[str, Any]:
        """将 Sqlite3 指定数据表或自定义查询结果导出为 CSV 文件（默认 utf-8-sig 兼容 Excel）。"""
        out_path = str(csv_path or "").strip()
        if not out_path:
            raise ValueError("csv_path 不能为空")

        query_sql = str(sql or "").strip()
        if not query_sql:
            if not str(table_name or "").strip():
                raise ValueError("table_name 与 sql 至少需要填写一项")
            safe_table = _quote_ident(table_name, allow_qualified=True, label="表名")
            query_sql = f"SELECT * FROM {safe_table}"

        conn = _unwrap_sqlite_conn(sqlite_conn)
        bound = _parse_json_or_raw(params)
        cursor = conn.cursor()
        try:
            if bound is None:
                cursor.execute(query_sql)
            else:
                cursor.execute(query_sql, bound)

            cols = [str(col[0]) for col in (cursor.description or [])]
            parent = os.path.dirname(os.path.abspath(out_path))
            if parent:
                os.makedirs(parent, exist_ok=True)

            exported = 0
            with open(out_path, "w", newline="", encoding=str(encoding or "utf-8-sig")) as fp:
                writer = csv.writer(fp, delimiter=str(delimiter or ","))
                if include_header and cols:
                    writer.writerow(cols)
                while True:
                    chunk = cursor.fetchmany(1000)
                    if not chunk:
                        break
                    writer.writerows(chunk)
                    exported += len(chunk)

            return {
                "csv_path": out_path,
                "columns": cols,
                "exported_rows": exported,
            }
        finally:
            cursor.close()
