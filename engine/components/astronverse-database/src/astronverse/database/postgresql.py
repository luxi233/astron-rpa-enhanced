"""PostgreSQL 扩展指令集（自动兼容 psycopg3 / psycopg2 / pg8000）。

包含 6 条原子指令：
1. PostgreSQL.connect       — 建立连接
2. PostgreSQL.execute_sql   — 执行sql语句
3. PostgreSQL.insert_record — 添加数据记录
4. PostgreSQL.batch_insert  — 批量添加记录
5. PostgreSQL.query_sql     — 执行sql查询
6. PostgreSQL.close         — 关闭数据库
"""

from __future__ import annotations

import importlib
import json
import re
from typing import Any

from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta
from astronverse.actionlib.atomic import atomicMg

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_QUALIFIED_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)?$")


def _validate_pg_ident(name: str, *, allow_qualified: bool = False, label: str = "标识符") -> str:
    clean = str(name or "").strip()
    pattern = _QUALIFIED_IDENT_RE if allow_qualified else _IDENT_RE
    if not clean or not pattern.match(clean):
        raise ValueError(f"非法 PostgreSQL {label}: {name!r}")
    return clean


def _quote_pg_ident(name: str, *, allow_qualified: bool = False, label: str = "标识符") -> str:
    clean = _validate_pg_ident(name, allow_qualified=allow_qualified, label=label)
    return ".".join(f'"{part}"' for part in clean.split("."))


def _load_pg_driver():
    """按优先级加载 PostgreSQL 驱动：psycopg (v3) -> psycopg2 -> pg8000。"""
    for mod_name in ("psycopg", "psycopg2", "pg8000.dbapi", "pg8000"):
        try:
            mod = importlib.import_module(mod_name)
            if hasattr(mod, "connect"):
                return mod, mod_name
        except ImportError:
            continue
    raise ImportError("未安装 PostgreSQL Python 驱动，请安装 `psycopg`、`psycopg2-binary` 或 `pg8000`")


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
    return [_validate_pg_ident(c, label="列名") for c in raw]


def _normalize_rows(rows: Any, columns: Any = None) -> tuple[list[str], list[tuple[Any, ...]]]:
    parsed = _parse_json_or_raw(rows)
    if not isinstance(parsed, (list, tuple)) or len(parsed) == 0:
        return [], []

    explicit_cols = _normalize_col_list(columns)
    first = parsed[0]
    if isinstance(first, dict):
        cols = explicit_cols or [_validate_pg_ident(k, label="列名") for k in first.keys()]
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


def _fetch_cursor(cursor: Any, return_dict: bool = True, fetch_size: int = 0) -> tuple[list[str], list[Any]]:
    desc = getattr(cursor, "description", None)
    if not desc:
        return [], []
    cols = [str(col[0]) for col in desc]
    raw_rows = cursor.fetchmany(int(fetch_size)) if fetch_size and int(fetch_size) > 0 else cursor.fetchall()
    if return_dict:
        return cols, [dict(zip(cols, row)) for row in raw_rows]
    return cols, [list(row) for row in raw_rows]


class PostgreSQLConnectionHandle:
    """PostgreSQL 连接对象轻量封装。"""

    def __init__(self, conn: Any, driver_name: str, host: str, port: int, database: str, user: str, schema: str = "public"):
        self.conn = conn
        self.driver_name = driver_name
        self.host = host
        self.port = port
        self.database = database
        self.user = user
        self.schema = schema
        self.closed = False

    def get_conn(self) -> Any:
        if self.closed:
            raise RuntimeError("PostgreSQL 数据库连接已关闭，请重新建立连接")
        return self.conn

    def close(self) -> None:
        if self.closed:
            return
        if hasattr(self.conn, "close"):
            self.conn.close()
        self.closed = True


def _unwrap_conn(pg_conn: Any) -> Any:
    if pg_conn is None:
        raise ValueError("pg_conn 不能为空，请先调用「建立连接」")
    if isinstance(pg_conn, PostgreSQLConnectionHandle):
        return pg_conn.get_conn()
    if hasattr(pg_conn, "cursor"):
        return pg_conn
    raise TypeError("pg_conn 必须是「建立连接」返回的 PostgreSQL 连接对象")


class PostgreSQL:
    """PostgreSQL 扩展指令集。"""

    @staticmethod
    @atomicMg.atomic(
        "PostgreSQL",
        inputList=[
            atomicMg.param("host", types="Str"),
            atomicMg.param("port", types="Int", required=False),
            atomicMg.param("database", types="Str"),
            atomicMg.param("user", types="Str"),
            atomicMg.param(
                "password",
                types="Str",
                formType=AtomicFormTypeMeta(AtomicFormType.DEFAULTPASSWORD.value),
            ),
            atomicMg.param("schema", types="Str", required=False),
            atomicMg.param(
                "sslmode",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.SELECT.value,
                    params={
                        "filters": [
                            {"label": "优先 SSL (prefer)", "value": "prefer"},
                            {"label": "禁用 (disable)", "value": "disable"},
                            {"label": "强制 SSL (require)", "value": "require"},
                            {"label": "校验证书 (verify-ca)", "value": "verify-ca"},
                            {"label": "全量校验 (verify-full)", "value": "verify-full"},
                        ]
                    },
                ),
                required=False,
            ),
            atomicMg.param("connect_timeout", types="Int", required=False),
        ],
        outputList=[atomicMg.param("pg_conn", types="Any")],
    )
    def connect(
        host: str,
        port: int = 5432,
        database: str = "postgres",
        user: str = "postgres",
        password: str = "",
        schema: str = "public",
        sslmode: str = "prefer",
        connect_timeout: int = 15,
    ) -> PostgreSQLConnectionHandle:
        """建立 PostgreSQL 数据库连接并返回连接对象。"""
        host_clean = str(host or "").strip()
        db_clean = str(database or "").strip()
        user_clean = str(user or "").strip()
        if not host_clean or not db_clean or not user_clean:
            raise ValueError("host、database、user 不能为空")

        driver, driver_name = _load_pg_driver()
        port_int = int(port or 5432)
        kwargs: dict[str, Any] = {
            "host": host_clean,
            "port": port_int,
            "user": user_clean,
            "password": str(password),
        }
        if driver_name.startswith("pg8000"):
            kwargs["database"] = db_clean
            kwargs["timeout"] = int(connect_timeout or 15)
        else:
            kwargs["dbname"] = db_clean
            kwargs["connect_timeout"] = int(connect_timeout or 15)
            if sslmode:
                kwargs["sslmode"] = str(sslmode).strip()

        raw_conn = driver.connect(**kwargs)

        schema_clean = str(schema or "").strip()
        if schema_clean and schema_clean != "public":
            safe_schema = _quote_pg_ident(schema_clean, label="模式名")
            cur = raw_conn.cursor()
            try:
                cur.execute(f"SET search_path TO {safe_schema}, public")
                raw_conn.commit()
            finally:
                cur.close()

        return PostgreSQLConnectionHandle(
            conn=raw_conn,
            driver_name=driver_name,
            host=host_clean,
            port=port_int,
            database=db_clean,
            user=user_clean,
            schema=schema_clean or "public",
        )

    @staticmethod
    @atomicMg.atomic(
        "PostgreSQL",
        inputList=[
            atomicMg.param("pg_conn", types="Any"),
            atomicMg.param("sql", types="Str"),
            atomicMg.param("params", types="Any", required=False),
            atomicMg.param("auto_commit", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def execute_sql(
        pg_conn: Any,
        sql: str,
        params: Any = None,
        auto_commit: bool = True,
    ) -> dict[str, Any]:
        """在 PostgreSQL 中执行写入或 DDL SQL 语句（支持参数绑定与 RETURNING 捕获）。"""
        sql_clean = str(sql or "").strip()
        if not sql_clean:
            raise ValueError("sql 不能为空")
        conn = _unwrap_conn(pg_conn)
        bound = _parse_json_or_raw(params)
        cursor = conn.cursor()
        try:
            if bound is None:
                cursor.execute(sql_clean)
            else:
                cursor.execute(sql_clean, bound)

            returning_rows: list[Any] = []
            if getattr(cursor, "description", None):
                _, returning_rows = _fetch_cursor(cursor, return_dict=True)

            rowcount = int(getattr(cursor, "rowcount", 0) or 0)
            if auto_commit:
                conn.commit()
            return {
                "rowcount": rowcount,
                "committed": bool(auto_commit),
                "returning": returning_rows,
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
        "PostgreSQL",
        inputList=[
            atomicMg.param("pg_conn", types="Any"),
            atomicMg.param("table_name", types="Str"),
            atomicMg.param(
                "record",
                types="Dict",
                formType=AtomicFormTypeMeta(AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
            ),
            atomicMg.param("returning_columns", types="Any", required=False),
            atomicMg.param("on_conflict_do_nothing", types="Bool", required=False),
            atomicMg.param("auto_commit", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("insert_result", types="Dict")],
    )
    def insert_record(
        pg_conn: Any,
        table_name: str,
        record: dict[str, Any],
        returning_columns: Any = None,
        on_conflict_do_nothing: bool = False,
        auto_commit: bool = True,
    ) -> dict[str, Any]:
        """向 PostgreSQL 指定表添加单条数据记录（支持 ON CONFLICT DO NOTHING 与 RETURNING）。"""
        parsed_rec = _parse_json_or_raw(record)
        if not isinstance(parsed_rec, dict) or not parsed_rec:
            raise ValueError("record 必须是非空字典（键为列名，值为待写入数据）")

        safe_table = _quote_pg_ident(table_name, allow_qualified=True, label="表名")
        cols = [_validate_pg_ident(k, label="列名") for k in parsed_rec.keys()]
        quoted_cols = ", ".join(f'"{c}"' for c in cols)
        placeholders = ", ".join(["%s"] * len(cols))
        values = tuple(parsed_rec[c] for c in cols)

        sql = f"INSERT INTO {safe_table} ({quoted_cols}) VALUES ({placeholders})"
        if on_conflict_do_nothing:
            sql += " ON CONFLICT DO NOTHING"

        ret_cols = _normalize_col_list(returning_columns)
        if ret_cols:
            sql += " RETURNING " + ", ".join(f'"{c}"' for c in ret_cols)

        conn = _unwrap_conn(pg_conn)
        cursor = conn.cursor()
        try:
            cursor.execute(sql, values)
            returning_row = None
            if ret_cols and getattr(cursor, "description", None):
                _, rows = _fetch_cursor(cursor, return_dict=True)
                returning_row = rows[0] if rows else None
            rowcount = int(getattr(cursor, "rowcount", 0) or 0)
            if auto_commit:
                conn.commit()
            return {
                "table": table_name,
                "inserted_rows": rowcount if rowcount >= 0 else 1,
                "returning": returning_row,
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
        "PostgreSQL",
        inputList=[
            atomicMg.param("pg_conn", types="Any"),
            atomicMg.param("table_name", types="Str"),
            atomicMg.param(
                "rows",
                types="List",
                formType=AtomicFormTypeMeta(AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
            ),
            atomicMg.param("columns", types="List", required=False),
            atomicMg.param("batch_size", types="Int", required=False),
            atomicMg.param("on_conflict_do_nothing", types="Bool", required=False),
            atomicMg.param("auto_commit", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("batch_result", types="Dict")],
    )
    def batch_insert(
        pg_conn: Any,
        table_name: str,
        rows: list[Any],
        columns: list[str] | None = None,
        batch_size: int = 1000,
        on_conflict_do_nothing: bool = False,
        auto_commit: bool = True,
    ) -> dict[str, Any]:
        """向 PostgreSQL 指定表分批批量添加多条记录。"""
        safe_table = _quote_pg_ident(table_name, allow_qualified=True, label="表名")
        cols, tuple_rows = _normalize_rows(rows, columns)
        if not tuple_rows:
            return {"table": table_name, "columns": cols, "inserted_rows": 0, "batches": 0}

        quoted_cols = ", ".join(f'"{c}"' for c in cols)
        placeholders = ", ".join(["%s"] * len(cols))
        sql = f"INSERT INTO {safe_table} ({quoted_cols}) VALUES ({placeholders})"
        if on_conflict_do_nothing:
            sql += " ON CONFLICT DO NOTHING"

        chunk_size = max(1, int(batch_size or 1000))
        batches = 0
        conn = _unwrap_conn(pg_conn)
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
        "PostgreSQL",
        inputList=[
            atomicMg.param("pg_conn", types="Any"),
            atomicMg.param("sql", types="Str"),
            atomicMg.param("params", types="Any", required=False),
            atomicMg.param("return_dict", types="Bool", required=False),
            atomicMg.param("fetch_size", types="Int", required=False),
        ],
        outputList=[atomicMg.param("query_result", types="Dict")],
    )
    def query_sql(
        pg_conn: Any,
        sql: str,
        params: Any = None,
        return_dict: bool = True,
        fetch_size: int = 0,
    ) -> dict[str, Any]:
        """执行 PostgreSQL SELECT 查询并返回列名与记录列表。"""
        sql_clean = str(sql or "").strip()
        if not sql_clean:
            raise ValueError("sql 不能为空")
        conn = _unwrap_conn(pg_conn)
        bound = _parse_json_or_raw(params)
        cursor = conn.cursor()
        try:
            if bound is None:
                cursor.execute(sql_clean)
            else:
                cursor.execute(sql_clean, bound)
            cols, rows = _fetch_cursor(cursor, return_dict=bool(return_dict), fetch_size=int(fetch_size or 0))
            return {
                "columns": cols,
                "rows": rows,
                "rowcount": len(rows),
            }
        finally:
            cursor.close()

    @staticmethod
    @atomicMg.atomic(
        "PostgreSQL",
        inputList=[
            atomicMg.param("pg_conn", types="Any"),
        ],
        outputList=[atomicMg.param("close_result", types="Dict")],
    )
    def close(pg_conn: Any) -> dict[str, Any]:
        """关闭 PostgreSQL 数据库连接并释放资源。"""
        if pg_conn is None:
            return {"closed": True}
        if isinstance(pg_conn, PostgreSQLConnectionHandle):
            pg_conn.close()
        elif hasattr(pg_conn, "close"):
            pg_conn.close()
        return {"closed": True}
