"""SQL Server 扩展指令集（自动兼容 pyodbc / pymssql / mssql_python）。

统一覆盖「Sql Server 扩展-新」与「Sql Server扩展」共 8 条原子指令：
1. SQLServer.connect      — 连接数据库
2. SQLServer.close        — 关闭数据库连接
3. SQLServer.execute_sql  — 执行SQL指令
4. SQLServer.query_data   — 查询数据
5. SQLServer.insert_data  — 插入数据（支持单条与高性能批量插入）
6. SQLServer.update_data  — 更新数据
7. SQLServer.delete_data  — 删除数据
8. SQLServer.upsert_data  — 更新插入数据（T-SQL MERGE INTO）
"""

from __future__ import annotations

import csv
import importlib
import json
import os
import re
from typing import Any

from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta
from astronverse.actionlib.atomic import atomicMg

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_QUALIFIED_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*){0,2}$")
_ORDER_CLAUSE_RE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)(?:\s+(ASC|DESC))?\s*$", re.IGNORECASE)


def _validate_tsql_ident(name: str, *, allow_qualified: bool = False, label: str = "标识符") -> str:
    clean = str(name or "").strip()
    clean = ".".join(part.strip().strip("[]") for part in clean.split("."))
    pattern = _QUALIFIED_IDENT_RE if allow_qualified else _IDENT_RE
    if not clean or not pattern.match(clean):
        raise ValueError(f"非法 SQL Server {label}: {name!r}")
    return clean


def _quote_tsql_ident(name: str, *, allow_qualified: bool = False, label: str = "标识符") -> str:
    clean = _validate_tsql_ident(name, allow_qualified=allow_qualified, label=label)
    return ".".join(f"[{part}]" for part in clean.split("."))


def _build_order_by(order_by: str) -> str:
    raw = str(order_by or "").strip()
    if not raw:
        return ""
    parts: list[str] = []
    for seg in raw.split(","):
        m = _ORDER_CLAUSE_RE.match(seg)
        if not m:
            raise ValueError(f"非法 ORDER BY 子句: {order_by!r}")
        col = f"[{m.group(1)}]"
        direction = f" {m.group(2).upper()}" if m.group(2) else ""
        parts.append(col + direction)
    return ", ".join(parts)


def _load_sqlserver_driver():
    """按优先级加载 SQL Server 驱动：pyodbc -> pymssql -> mssql_python。"""
    for mod_name in ("pyodbc", "pymssql", "mssql_python"):
        try:
            mod = importlib.import_module(mod_name)
            if hasattr(mod, "connect"):
                return mod, mod_name
        except ImportError:
            continue
    raise ImportError(
        "未安装 SQL Server Python 驱动，请安装 `pyodbc`、`pymssql` 或 `mssql-python`"
    )


def _placeholder_for_driver(driver_name: str) -> str:
    return "%s" if driver_name == "pymssql" else "?"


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
    parsed = _parse_json_or_raw(columns)
    if isinstance(parsed, str):
        raw = [c.strip() for c in re.split(r"[,;\n\r]+", parsed) if c.strip()]
    elif isinstance(parsed, (list, tuple)):
        raw = [str(c).strip() for c in parsed if str(c).strip()]
    else:
        raise ValueError(f"列名参数必须为列表或逗号分隔字符串: {columns!r}")
    return [_validate_tsql_ident(c, label="列名") for c in raw]


def _normalize_rows(rows: Any, columns: Any = None) -> tuple[list[str], list[tuple[Any, ...]]]:
    """支持单条字典、字典列表、二维列表（配合 columns）。"""
    parsed = _parse_json_or_raw(rows)
    if parsed is None:
        return [], []
    if isinstance(parsed, dict):
        parsed = [parsed]
    if not isinstance(parsed, (list, tuple)) or len(parsed) == 0:
        return [], []

    explicit_cols = _normalize_col_list(columns)
    first = parsed[0]
    if isinstance(first, dict):
        cols = explicit_cols or [_validate_tsql_ident(k, label="列名") for k in first.keys()]
        return cols, [tuple(r.get(c) for c in cols) for r in parsed]

    if isinstance(first, (list, tuple)):
        if not explicit_cols:
            raise ValueError("当待写入数据为二维列表时，必须提供 columns 目标列名列表")
        tuples = []
        for idx, r in enumerate(parsed):
            if not isinstance(r, (list, tuple)) or len(r) != len(explicit_cols):
                raise ValueError(f"第 {idx} 行列数与 columns({len(explicit_cols)}) 不一致")
            tuples.append(tuple(r))
        return explicit_cols, tuples

    raise ValueError("待写入数据必须是字典、字典列表或二维列表")


def _build_where_clause(where: Any, params: Any, placeholder: str) -> tuple[str, list[Any]]:
    parsed_where = _parse_json_or_raw(where)
    parsed_params = _parse_json_or_raw(params)

    if parsed_where is None or parsed_where == "" or parsed_where == {}:
        return "", []

    if isinstance(parsed_where, dict):
        clauses: list[str] = []
        values: list[Any] = []
        for k, v in parsed_where.items():
            qcol = _quote_tsql_ident(k, label="条件列名")
            if v is None:
                clauses.append(f"{qcol} IS NULL")
            else:
                clauses.append(f"{qcol} = {placeholder}")
                values.append(v)
        return " AND ".join(clauses), values

    where_str = str(parsed_where).strip()
    if where_str.upper().startswith("WHERE "):
        where_str = where_str[6:].strip()

    if parsed_params is None:
        return where_str, []
    if isinstance(parsed_params, (list, tuple)):
        return where_str, list(parsed_params)
    return where_str, [parsed_params]


def _fetch_cursor(cursor: Any, return_dict: bool = True, fetch_size: int = 0) -> tuple[list[str], list[Any]]:
    desc = getattr(cursor, "description", None)
    if not desc:
        return [], []
    cols = [str(col[0]) for col in desc]
    raw_rows = cursor.fetchmany(int(fetch_size)) if fetch_size and int(fetch_size) > 0 else cursor.fetchall()
    if return_dict:
        out = []
        for row in raw_rows:
            if isinstance(row, dict):
                out.append(dict(row))
            else:
                out.append(dict(zip(cols, row)))
        return cols, out
    out_list = []
    for row in raw_rows:
        if isinstance(row, dict):
            out_list.append([row.get(c) for c in cols])
        else:
            out_list.append(list(row))
    return cols, out_list


class SQLServerConnectionHandle:
    """SQL Server 连接对象轻量封装。"""

    def __init__(
        self,
        conn: Any,
        driver_name: str,
        host: str,
        port: int,
        database: str,
        user: str,
    ):
        self.conn = conn
        self.driver_name = driver_name
        self.host = host
        self.port = port
        self.database = database
        self.user = user
        self.closed = False

    def get_conn(self) -> Any:
        if self.closed:
            raise RuntimeError("SQL Server 数据库连接已关闭，请重新调用「连接数据库」")
        return self.conn

    def close(self) -> None:
        if self.closed:
            return
        if hasattr(self.conn, "close"):
            self.conn.close()
        self.closed = True


def _unwrap_conn(mssql_conn: Any) -> tuple[Any, str]:
    if mssql_conn is None:
        raise ValueError("mssql_conn 不能为空，请先调用「连接数据库」")
    if isinstance(mssql_conn, SQLServerConnectionHandle):
        return mssql_conn.get_conn(), mssql_conn.driver_name
    if hasattr(mssql_conn, "cursor"):
        mod_name = type(mssql_conn).__module__ or ""
        driver_name = "pymssql" if "pymssql" in mod_name else "pyodbc"
        return mssql_conn, driver_name
    raise TypeError("mssql_conn 必须是「连接数据库」返回的 SQL Server 连接对象")


class SQLServer:
    """SQL Server 扩展指令集。"""

    @staticmethod
    @atomicMg.atomic(
        "SQLServer",
        inputList=[
            atomicMg.param("host", types="Str"),
            atomicMg.param("port", types="Int", required=False),
            atomicMg.param("database", types="Str"),
            atomicMg.param("user", types="Str", required=False),
            atomicMg.param(
                "password",
                types="Str",
                formType=AtomicFormTypeMeta(AtomicFormType.DEFAULTPASSWORD.value),
                required=False,
            ),
            atomicMg.param("odbc_driver", types="Str", required=False),
            atomicMg.param("trusted_connection", types="Bool", required=False),
            atomicMg.param("encrypt", types="Bool", required=False),
            atomicMg.param("trust_server_certificate", types="Bool", required=False),
            atomicMg.param("connect_timeout", types="Int", required=False),
        ],
        outputList=[atomicMg.param("mssql_conn", types="Any")],
    )
    def connect(
        host: str,
        port: int = 1433,
        database: str = "master",
        user: str = "",
        password: str = "",
        odbc_driver: str = "ODBC Driver 17 for SQL Server",
        trusted_connection: bool = False,
        encrypt: bool = False,
        trust_server_certificate: bool = True,
        connect_timeout: int = 15,
    ) -> SQLServerConnectionHandle:
        """连接 SQL Server 数据库并返回连接对象。"""
        host_clean = str(host or "").strip()
        db_clean = str(database or "").strip()
        user_clean = str(user or "").strip()
        if not host_clean or not db_clean:
            raise ValueError("host 和 database 不能为空")
        if not trusted_connection and not user_clean:
            raise ValueError("未启用 Windows 集成认证时，user 不能为空")

        driver, driver_name = _load_sqlserver_driver()
        port_int = int(port or 1433)
        timeout_int = int(connect_timeout or 15)

        if driver_name == "pymssql":
            raw_conn = driver.connect(
                server=host_clean,
                port=port_int,
                user=user_clean,
                password=str(password),
                database=db_clean,
                login_timeout=timeout_int,
                charset="UTF-8",
            )
        else:
            drv = str(odbc_driver or "ODBC Driver 17 for SQL Server").strip()
            parts = [
                f"DRIVER={{{drv}}}",
                f"SERVER={host_clean},{port_int}",
                f"DATABASE={db_clean}",
                f"Encrypt={'yes' if encrypt else 'no'}",
                f"TrustServerCertificate={'yes' if trust_server_certificate else 'no'}",
            ]
            if trusted_connection:
                parts.append("Trusted_Connection=yes")
            else:
                parts.append(f"UID={user_clean}")
                parts.append(f"PWD={password}")
            conn_str = ";".join(parts)
            raw_conn = driver.connect(conn_str, timeout=timeout_int)

        return SQLServerConnectionHandle(
            conn=raw_conn,
            driver_name=driver_name,
            host=host_clean,
            port=port_int,
            database=db_clean,
            user=user_clean,
        )

    @staticmethod
    @atomicMg.atomic(
        "SQLServer",
        inputList=[
            atomicMg.param("mssql_conn", types="Any"),
        ],
        outputList=[atomicMg.param("close_result", types="Dict")],
    )
    def close(mssql_conn: Any) -> dict[str, Any]:
        """关闭 SQL Server 数据库连接并释放资源。"""
        if mssql_conn is None:
            return {"closed": True}
        if isinstance(mssql_conn, SQLServerConnectionHandle):
            mssql_conn.close()
        elif hasattr(mssql_conn, "close"):
            mssql_conn.close()
        return {"closed": True}

    @staticmethod
    @atomicMg.atomic(
        "SQLServer",
        inputList=[
            atomicMg.param("mssql_conn", types="Any"),
            atomicMg.param("sql", types="Str"),
            atomicMg.param("params", types="Any", required=False),
            atomicMg.param("return_dict", types="Bool", required=False),
            atomicMg.param("fetch_size", types="Int", required=False),
            atomicMg.param("auto_commit", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def execute_sql(
        mssql_conn: Any,
        sql: str,
        params: Any = None,
        return_dict: bool = True,
        fetch_size: int = 0,
        auto_commit: bool = True,
    ) -> dict[str, Any]:
        """在 SQL Server 中执行任意查询、写入或 DDL T-SQL 语句。"""
        sql_clean = str(sql or "").strip()
        if not sql_clean:
            raise ValueError("sql 不能为空")
        conn, _ = _unwrap_conn(mssql_conn)
        bound = _parse_json_or_raw(params)
        cursor = conn.cursor()
        try:
            if bound is None:
                cursor.execute(sql_clean)
            elif isinstance(bound, (list, tuple)):
                cursor.execute(sql_clean, tuple(bound))
            else:
                cursor.execute(sql_clean, bound)

            if getattr(cursor, "description", None):
                cols, rows = _fetch_cursor(
                    cursor,
                    return_dict=bool(return_dict),
                    fetch_size=int(fetch_size or 0),
                )
                return {
                    "is_query": True,
                    "columns": cols,
                    "rows": rows,
                    "rowcount": len(rows),
                    "committed": False,
                }

            rowcount = int(getattr(cursor, "rowcount", 0) or 0)
            if auto_commit:
                conn.commit()
            return {
                "is_query": False,
                "columns": [],
                "rows": [],
                "rowcount": rowcount,
                "committed": bool(auto_commit),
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
        "SQLServer",
        inputList=[
            atomicMg.param("mssql_conn", types="Any"),
            atomicMg.param("table_name", types="Str", required=False),
            atomicMg.param("columns", types="Any", required=False),
            atomicMg.param("where", types="Any", required=False),
            atomicMg.param("params", types="Any", required=False),
            atomicMg.param("order_by", types="Str", required=False),
            atomicMg.param("limit", types="Int", required=False),
            atomicMg.param("offset", types="Int", required=False),
            atomicMg.param("sql", types="Str", required=False),
            atomicMg.param("return_dict", types="Bool", required=False),
            atomicMg.param("fetch_size", types="Int", required=False),
        ],
        outputList=[atomicMg.param("query_result", types="Dict")],
    )
    def query_data(
        mssql_conn: Any,
        table_name: str = "",
        columns: Any = None,
        where: Any = None,
        params: Any = None,
        order_by: str = "",
        limit: int = 0,
        offset: int = 0,
        sql: str = "",
        return_dict: bool = True,
        fetch_size: int = 0,
    ) -> dict[str, Any]:
        """查询 SQL Server 数据（支持结构化按表查询或自定义 SELECT SQL）。"""
        conn, driver_name = _unwrap_conn(mssql_conn)
        ph = _placeholder_for_driver(driver_name)
        sql_clean = str(sql or "").strip()

        if sql_clean:
            query_sql = sql_clean
            bound = _parse_json_or_raw(params)
        else:
            if not str(table_name or "").strip():
                raise ValueError("table_name 和 sql 不能同时为空")
            safe_table = _quote_tsql_ident(table_name, allow_qualified=True, label="表名")
            col_list = _normalize_col_list(columns)
            col_expr = ", ".join(f"[{c}]" for c in col_list) if col_list else "*"

            limit_int = int(limit or 0)
            offset_int = int(offset or 0)
            top_prefix = f"TOP ({limit_int}) " if (limit_int > 0 and offset_int <= 0) else ""
            query_sql = f"SELECT {top_prefix}{col_expr} FROM {safe_table}"

            where_sql, where_params = _build_where_clause(where, params, ph)
            if where_sql:
                query_sql += f" WHERE {where_sql}"

            order_clause = _build_order_by(order_by)
            if offset_int > 0:
                query_sql += f" ORDER BY {order_clause or '(SELECT NULL)'} OFFSET {offset_int} ROWS"
                if limit_int > 0:
                    query_sql += f" FETCH NEXT {limit_int} ROWS ONLY"
            elif order_clause:
                query_sql += f" ORDER BY {order_clause}"

            bound = tuple(where_params) if where_params else None

        cursor = conn.cursor()
        try:
            if bound is None:
                cursor.execute(query_sql)
            elif isinstance(bound, (list, tuple)):
                cursor.execute(query_sql, tuple(bound))
            else:
                cursor.execute(query_sql, bound)
            cols, rows = _fetch_cursor(
                cursor,
                return_dict=bool(return_dict),
                fetch_size=int(fetch_size or 0),
            )
            return {
                "columns": cols,
                "rows": rows,
                "rowcount": len(rows),
            }
        finally:
            cursor.close()

    @staticmethod
    @atomicMg.atomic(
        "SQLServer",
        inputList=[
            atomicMg.param("mssql_conn", types="Any"),
            atomicMg.param("table_name", types="Str"),
            atomicMg.param(
                "data",
                types="Any",
                formType=AtomicFormTypeMeta(AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
            ),
            atomicMg.param("columns", types="Any", required=False),
            atomicMg.param("batch_size", types="Int", required=False),
            atomicMg.param("fast_executemany", types="Bool", required=False),
            atomicMg.param("auto_commit", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("insert_result", types="Dict")],
    )
    def insert_data(
        mssql_conn: Any,
        table_name: str,
        data: Any,
        columns: Any = None,
        batch_size: int = 1000,
        fast_executemany: bool = True,
        auto_commit: bool = True,
    ) -> dict[str, Any]:
        """向 SQL Server 数据表插入单条或分批批量数据（pyodbc 下自动启用 fast_executemany）。"""
        safe_table = _quote_tsql_ident(table_name, allow_qualified=True, label="表名")
        cols, tuple_rows = _normalize_rows(data, columns)
        if not tuple_rows:
            return {
                "table": table_name,
                "columns": cols,
                "inserted_rows": 0,
                "batches": 0,
            }

        conn, driver_name = _unwrap_conn(mssql_conn)
        ph = _placeholder_for_driver(driver_name)
        quoted_cols = ", ".join(f"[{c}]" for c in cols)
        placeholders = ", ".join([ph] * len(cols))
        sql = f"INSERT INTO {safe_table} ({quoted_cols}) VALUES ({placeholders})"

        chunk_size = max(1, int(batch_size or 1000))
        batches = 0
        cursor = conn.cursor()
        try:
            if fast_executemany and len(tuple_rows) > 1 and hasattr(cursor, "fast_executemany"):
                cursor.fast_executemany = True
            for start in range(0, len(tuple_rows), chunk_size):
                chunk = tuple_rows[start : start + chunk_size]
                if len(chunk) == 1:
                    cursor.execute(sql, chunk[0])
                else:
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
        "SQLServer",
        inputList=[
            atomicMg.param("mssql_conn", types="Any"),
            atomicMg.param("table_name", types="Str"),
            atomicMg.param(
                "data",
                types="Dict",
                formType=AtomicFormTypeMeta(AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
            ),
            atomicMg.param("where", types="Any", required=False),
            atomicMg.param("params", types="Any", required=False),
            atomicMg.param("allow_update_all", types="Bool", required=False),
            atomicMg.param("auto_commit", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("update_result", types="Dict")],
    )
    def update_data(
        mssql_conn: Any,
        table_name: str,
        data: Any,
        where: Any = None,
        params: Any = None,
        allow_update_all: bool = False,
        auto_commit: bool = True,
    ) -> dict[str, Any]:
        """更新 SQL Server 数据表中符合条件的记录。"""
        parsed_data = _parse_json_or_raw(data)
        if not isinstance(parsed_data, dict) or not parsed_data:
            raise ValueError("data 必须是非空字典（键为待更新列名，值为新值）")

        conn, driver_name = _unwrap_conn(mssql_conn)
        ph = _placeholder_for_driver(driver_name)
        safe_table = _quote_tsql_ident(table_name, allow_qualified=True, label="表名")

        set_clauses: list[str] = []
        set_values: list[Any] = []
        for col, val in parsed_data.items():
            qcol = _quote_tsql_ident(col, label="更新列名")
            set_clauses.append(f"{qcol} = {ph}")
            set_values.append(val)

        where_sql, where_params = _build_where_clause(where, params, ph)
        if not where_sql and not allow_update_all:
            raise ValueError("为防止误更新全表，未提供 where 条件时请显式开启 allow_update_all=True")

        sql = f"UPDATE {safe_table} SET {', '.join(set_clauses)}"
        if where_sql:
            sql += f" WHERE {where_sql}"

        all_params = tuple(set_values + where_params)
        cursor = conn.cursor()
        try:
            cursor.execute(sql, all_params)
            updated_rows = int(getattr(cursor, "rowcount", 0) or 0)
            if auto_commit:
                conn.commit()
            return {
                "table": table_name,
                "updated_rows": updated_rows,
                "committed": bool(auto_commit),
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
        "SQLServer",
        inputList=[
            atomicMg.param("mssql_conn", types="Any"),
            atomicMg.param("table_name", types="Str"),
            atomicMg.param("where", types="Any", required=False),
            atomicMg.param("params", types="Any", required=False),
            atomicMg.param("allow_delete_all", types="Bool", required=False),
            atomicMg.param("auto_commit", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("delete_result", types="Dict")],
    )
    def delete_data(
        mssql_conn: Any,
        table_name: str,
        where: Any = None,
        params: Any = None,
        allow_delete_all: bool = False,
        auto_commit: bool = True,
    ) -> dict[str, Any]:
        """删除 SQL Server 数据表中符合条件的记录。"""
        conn, driver_name = _unwrap_conn(mssql_conn)
        ph = _placeholder_for_driver(driver_name)
        safe_table = _quote_tsql_ident(table_name, allow_qualified=True, label="表名")

        where_sql, where_params = _build_where_clause(where, params, ph)
        if not where_sql and not allow_delete_all:
            raise ValueError("为防止误清空全表，未提供 where 条件时请显式开启 allow_delete_all=True")

        sql = f"DELETE FROM {safe_table}"
        if where_sql:
            sql += f" WHERE {where_sql}"

        cursor = conn.cursor()
        try:
            if where_params:
                cursor.execute(sql, tuple(where_params))
            else:
                cursor.execute(sql)
            deleted_rows = int(getattr(cursor, "rowcount", 0) or 0)
            if auto_commit:
                conn.commit()
            return {
                "table": table_name,
                "deleted_rows": deleted_rows,
                "committed": bool(auto_commit),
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
        "SQLServer",
        inputList=[
            atomicMg.param("mssql_conn", types="Any"),
            atomicMg.param("table_name", types="Str"),
            atomicMg.param(
                "data",
                types="Any",
                formType=AtomicFormTypeMeta(AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
            ),
            atomicMg.param("key_columns", types="Any"),
            atomicMg.param("columns", types="Any", required=False),
            atomicMg.param("update_columns", types="Any", required=False),
            atomicMg.param("batch_size", types="Int", required=False),
            atomicMg.param("auto_commit", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("upsert_result", types="Dict")],
    )
    def upsert_data(
        mssql_conn: Any,
        table_name: str,
        data: Any,
        key_columns: Any,
        columns: Any = None,
        update_columns: Any = None,
        batch_size: int = 500,
        auto_commit: bool = True,
    ) -> dict[str, Any]:
        """使用 T-SQL MERGE INTO 按主键/匹配列更新或插入单条/批量数据。"""
        safe_table = _quote_tsql_ident(table_name, allow_qualified=True, label="表名")
        cols, tuple_rows = _normalize_rows(data, columns)
        if not tuple_rows:
            return {
                "table": table_name,
                "columns": cols,
                "key_columns": [],
                "update_columns": [],
                "affected_rows": 0,
                "batches": 0,
            }

        keys = _normalize_col_list(key_columns)
        if not keys:
            raise ValueError("key_columns 不能为空（至少指定一个用于 MERGE ON 匹配的主键列）")
        missing_keys = [k for k in keys if k not in cols]
        if missing_keys:
            raise ValueError(f"key_columns 中存在未在写入数据中出现的列: {missing_keys}")

        explicit_updates = _normalize_col_list(update_columns)
        if explicit_updates:
            missing_upd = [c for c in explicit_updates if c not in cols]
            if missing_upd:
                raise ValueError(f"update_columns 中存在未在写入数据中出现的列: {missing_upd}")
            upd_cols = explicit_updates
        else:
            key_set = set(keys)
            upd_cols = [c for c in cols if c not in key_set]

        conn, driver_name = _unwrap_conn(mssql_conn)
        ph = _placeholder_for_driver(driver_name)
        quoted_cols = ", ".join(f"[{c}]" for c in cols)
        placeholders = ", ".join([ph] * len(cols))
        on_clause = " AND ".join(f"target.[{k}] = source.[{k}]" for k in keys)
        insert_vals = ", ".join(f"source.[{c}]" for c in cols)

        matched_clause = ""
        if upd_cols:
            set_expr = ", ".join(f"target.[{c}] = source.[{c}]" for c in upd_cols)
            matched_clause = f" WHEN MATCHED THEN UPDATE SET {set_expr}"

        sql = (
            f"MERGE INTO {safe_table} AS target "
            f"USING (VALUES ({placeholders})) AS source ({quoted_cols}) "
            f"ON ({on_clause})"
            f"{matched_clause} "
            f"WHEN NOT MATCHED THEN INSERT ({quoted_cols}) VALUES ({insert_vals});"
        )

        chunk_size = max(1, int(batch_size or 500))
        batches = 0
        cursor = conn.cursor()
        try:
            for start in range(0, len(tuple_rows), chunk_size):
                chunk = tuple_rows[start : start + chunk_size]
                if len(chunk) == 1:
                    cursor.execute(sql, chunk[0])
                else:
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
            "key_columns": keys,
            "update_columns": upd_cols,
            "affected_rows": len(tuple_rows),
            "batches": batches,
        }

    @staticmethod
    @atomicMg.atomic(
        "SQLServer",
        inputList=[
            atomicMg.param("mssql_conn", types="Any"),
            atomicMg.param("table_name", types="Str"),
            atomicMg.param("source", types="Any"),
            atomicMg.param("columns", types="Any", required=False),
            atomicMg.param("sheet_name", types="Str", required=False),
            atomicMg.param("delimiter", types="Str", required=False),
            atomicMg.param("encoding", types="Str", required=False),
            atomicMg.param("has_header", types="Bool", required=False),
            atomicMg.param("truncate_before", types="Bool", required=False),
            atomicMg.param("batch_size", types="Int", required=False),
            atomicMg.param("fast_executemany", types="Bool", required=False),
            atomicMg.param("auto_commit", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("import_result", types="Dict")],
    )
    def bulk_import(
        mssql_conn: Any,
        table_name: str,
        source: Any,
        columns: Any = None,
        sheet_name: str = "",
        delimiter: str = ",",
        encoding: str = "utf-8-sig",
        has_header: bool = True,
        truncate_before: bool = False,
        batch_size: int = 1000,
        fast_executemany: bool = True,
        auto_commit: bool = True,
    ) -> dict[str, Any]:
        """SQLServer 批量导入数据（支持 CSV/TSV、Excel .xlsx 文件或内存列表/字典列表分批导入）。"""
        safe_table = _quote_tsql_ident(table_name, allow_qualified=True, label="表名")
        source_type = "memory"
        rows_data: Any = source
        inferred_cols: Any = columns

        if isinstance(source, str) and os.path.isfile(source):
            ext = os.path.splitext(source)[1].lower()
            if ext in (".csv", ".tsv", ".txt"):
                source_type = "csv"
                sep = "\t" if ext == ".tsv" and delimiter == "," else str(delimiter or ",")
                with open(source, "r", encoding=encoding or "utf-8-sig", newline="") as f:
                    reader = list(csv.reader(f, delimiter=sep))
                if not reader:
                    rows_data = []
                elif has_header:
                    if not inferred_cols:
                        inferred_cols = reader[0]
                    rows_data = reader[1:]
                else:
                    rows_data = reader
            elif ext in (".xlsx", ".xlsm"):
                source_type = "excel"
                import openpyxl

                wb = openpyxl.load_workbook(source, read_only=True, data_only=True)
                try:
                    ws = wb[sheet_name] if (sheet_name and sheet_name in wb.sheetnames) else wb.active
                    all_rows = [list(r) for r in ws.iter_rows(values_only=True)]
                finally:
                    wb.close()
                if not all_rows:
                    rows_data = []
                elif has_header:
                    if not inferred_cols:
                        inferred_cols = [str(c) for c in all_rows[0]]
                    rows_data = all_rows[1:]
                else:
                    rows_data = all_rows
            else:
                raise ValueError(f"Unsupported bulk import file format: {ext}")

        cols, tuple_rows = _normalize_rows(rows_data, inferred_cols)
        conn, driver_name = _unwrap_conn(mssql_conn)
        ph = _placeholder_for_driver(driver_name)

        cursor = conn.cursor()
        batches = 0
        try:
            if truncate_before:
                cursor.execute(f"TRUNCATE TABLE {safe_table}")
            if tuple_rows:
                quoted_cols = ", ".join(f"[{c}]" for c in cols)
                placeholders = ", ".join([ph] * len(cols))
                sql = f"INSERT INTO {safe_table} ({quoted_cols}) VALUES ({placeholders})"
                chunk_size = max(1, int(batch_size or 1000))
                if fast_executemany and len(tuple_rows) > 1 and hasattr(cursor, "fast_executemany"):
                    cursor.fast_executemany = True
                for start in range(0, len(tuple_rows), chunk_size):
                    chunk = tuple_rows[start : start + chunk_size]
                    if len(chunk) == 1:
                        cursor.execute(sql, chunk[0])
                    else:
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
            "source_type": source_type,
            "columns": cols,
            "imported_rows": len(tuple_rows),
            "batches": batches,
            "truncated": bool(truncate_before),
        }
