"""MySQL 扩展操作指令集（自动兼容 pymysql / mysql-connector-python / mysqlclient）。

包含 11 条原子指令：
1.  MySQL.connect           — 连接数据库
2.  MySQL.close             — 关闭数据库连接
3.  MySQL.open_transaction  — 开启事务
4.  MySQL.commit            — 提交
5.  MySQL.rollback          — 回滚
6.  MySQL.close_transaction — 关闭事务对象
7.  MySQL.query_data        — 查询数据
8.  MySQL.insert_data       — 插入数据（支持单条与批量）
9.  MySQL.update_data       — 更新数据
10. MySQL.delete_data       — 删除数据
11. MySQL.upsert_data       — 更新插入数据（支持单条与批量）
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
_ORDER_CLAUSE_RE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)(?:\s+(ASC|DESC))?\s*$", re.IGNORECASE)
_ISOLATION_LEVELS = {
    "READ UNCOMMITTED",
    "READ COMMITTED",
    "REPEATABLE READ",
    "SERIALIZABLE",
}


def _validate_mysql_ident(name: str, *, allow_qualified: bool = False, label: str = "标识符") -> str:
    clean = str(name or "").strip().strip("`")
    pattern = _QUALIFIED_IDENT_RE if allow_qualified else _IDENT_RE
    if not clean or not pattern.match(clean):
        raise ValueError(f"非法 MySQL {label}: {name!r}")
    return clean


def _quote_mysql_ident(name: str, *, allow_qualified: bool = False, label: str = "标识符") -> str:
    clean = _validate_mysql_ident(name, allow_qualified=allow_qualified, label=label)
    return ".".join(f"`{part}`" for part in clean.split("."))


def _build_order_by(order_by: str) -> str:
    raw = str(order_by or "").strip()
    if not raw:
        return ""
    parts: list[str] = []
    for seg in raw.split(","):
        m = _ORDER_CLAUSE_RE.match(seg)
        if not m:
            raise ValueError(f"非法 ORDER BY 子句: {order_by!r}")
        col = f"`{m.group(1)}`"
        direction = f" {m.group(2).upper()}" if m.group(2) else ""
        parts.append(col + direction)
    return ", ".join(parts)


def _load_mysql_driver():
    """按优先级加载 MySQL 驱动：pymysql -> mysql.connector -> MySQLdb。"""
    for mod_name in ("pymysql", "mysql.connector", "MySQLdb"):
        try:
            mod = importlib.import_module(mod_name)
            if hasattr(mod, "connect"):
                return mod, mod_name
        except ImportError:
            continue
    raise ImportError(
        "未安装 MySQL Python 驱动，请安装 `pymysql`、`mysql-connector-python` 或 `mysqlclient`"
    )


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
    return [_validate_mysql_ident(c, label="列名") for c in raw]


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
        cols = explicit_cols or [_validate_mysql_ident(k, label="列名") for k in first.keys()]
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


def _build_where_clause(where: Any, params: Any = None) -> tuple[str, list[Any]]:
    """支持条件字典（自动参数化 AND 拼接）或原生 WHERE 字符串 + params。"""
    parsed_where = _parse_json_or_raw(where)
    parsed_params = _parse_json_or_raw(params)

    if parsed_where is None or parsed_where == "" or parsed_where == {}:
        return "", []

    if isinstance(parsed_where, dict):
        clauses: list[str] = []
        values: list[Any] = []
        for k, v in parsed_where.items():
            qcol = _quote_mysql_ident(k, label="条件列名")
            if v is None:
                clauses.append(f"{qcol} IS NULL")
            else:
                clauses.append(f"{qcol} = %s")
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


class MySQLConnectionHandle:
    """MySQL 连接对象轻量封装。"""

    def __init__(
        self,
        conn: Any,
        driver_name: str,
        host: str,
        port: int,
        database: str,
        user: str,
        charset: str = "utf8mb4",
    ):
        self.conn = conn
        self.driver_name = driver_name
        self.host = host
        self.port = port
        self.database = database
        self.user = user
        self.charset = charset
        self.closed = False

    def get_conn(self) -> Any:
        if self.closed:
            raise RuntimeError("MySQL 数据库连接已关闭，请重新调用「连接数据库」")
        return self.conn

    def close(self) -> None:
        if self.closed:
            return
        if hasattr(self.conn, "close"):
            self.conn.close()
        self.closed = True


class MySQLTransactionHandle:
    """MySQL 显式事务句柄（透传给 CRUD 指令时自动抑制单步 auto_commit）。"""

    def __init__(self, conn_handle: Any, isolation_level: str = ""):
        self.conn_handle = conn_handle
        self.isolation_level = isolation_level
        self.active = True
        self.closed = False

    def get_conn(self) -> Any:
        if self.closed:
            raise RuntimeError("MySQL 事务对象已关闭，请重新调用「开启事务」")
        if isinstance(self.conn_handle, MySQLConnectionHandle):
            return self.conn_handle.get_conn()
        return self.conn_handle

    def commit(self) -> None:
        conn = self.get_conn()
        conn.commit()
        self.active = False

    def rollback(self) -> None:
        conn = self.get_conn()
        conn.rollback()
        self.active = False

    def close(self, rollback_if_active: bool = True) -> bool:
        if self.closed:
            return False
        rolled_back = False
        if self.active and rollback_if_active:
            try:
                self.get_conn().rollback()
                rolled_back = True
            except Exception:
                pass
        self.active = False
        self.closed = True
        return rolled_back


def _unwrap_conn(mysql_conn: Any) -> Any:
    if mysql_conn is None:
        raise ValueError("mysql_conn 不能为空，请先调用「连接数据库」或「开启事务」")
    if isinstance(mysql_conn, (MySQLConnectionHandle, MySQLTransactionHandle)):
        return mysql_conn.get_conn()
    if hasattr(mysql_conn, "cursor"):
        return mysql_conn
    raise TypeError("mysql_conn 必须是「连接数据库」或「开启事务」返回的对象")


def _should_auto_commit(mysql_conn: Any, auto_commit: bool) -> bool:
    if isinstance(mysql_conn, MySQLTransactionHandle):
        return False
    return bool(auto_commit)


class MySQL:
    """MySQL 扩展操作指令集。"""

    @staticmethod
    @atomicMg.atomic(
        "MySQL",
        inputList=[
            atomicMg.param("host", types="Str"),
            atomicMg.param("port", types="Int", required=False),
            atomicMg.param("user", types="Str"),
            atomicMg.param(
                "password",
                types="Str",
                formType=AtomicFormTypeMeta(AtomicFormType.DEFAULTPASSWORD.value),
            ),
            atomicMg.param("database", types="Str"),
            atomicMg.param("charset", types="Str", required=False),
            atomicMg.param("connect_timeout", types="Int", required=False),
            atomicMg.param("autocommit", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("mysql_conn", types="Any")],
    )
    def connect(
        host: str,
        port: int = 3306,
        user: str = "root",
        password: str = "",
        database: str = "",
        charset: str = "utf8mb4",
        connect_timeout: int = 15,
        autocommit: bool = False,
    ) -> MySQLConnectionHandle:
        """连接 MySQL 数据库并返回连接对象。"""
        host_clean = str(host or "").strip()
        user_clean = str(user or "").strip()
        db_clean = str(database or "").strip()
        if not host_clean or not user_clean or not db_clean:
            raise ValueError("host、user、database 不能为空")

        driver, driver_name = _load_mysql_driver()
        port_int = int(port or 3306)
        charset_clean = str(charset or "utf8mb4").strip()
        timeout_int = int(connect_timeout or 15)

        kwargs: dict[str, Any] = {
            "host": host_clean,
            "port": port_int,
            "user": user_clean,
            "password": str(password),
            "database": db_clean,
            "charset": charset_clean,
        }
        if driver_name == "mysql.connector":
            kwargs["connection_timeout"] = timeout_int
            kwargs["autocommit"] = bool(autocommit)
        else:
            kwargs["connect_timeout"] = timeout_int
            kwargs["autocommit"] = bool(autocommit)

        raw_conn = driver.connect(**kwargs)
        return MySQLConnectionHandle(
            conn=raw_conn,
            driver_name=driver_name,
            host=host_clean,
            port=port_int,
            database=db_clean,
            user=user_clean,
            charset=charset_clean,
        )

    @staticmethod
    @atomicMg.atomic(
        "MySQL",
        inputList=[
            atomicMg.param("mysql_conn", types="Any"),
        ],
        outputList=[atomicMg.param("close_result", types="Dict")],
    )
    def close(mysql_conn: Any) -> dict[str, Any]:
        """关闭 MySQL 数据库连接并释放资源。"""
        if mysql_conn is None:
            return {"closed": True}
        if isinstance(mysql_conn, MySQLConnectionHandle):
            mysql_conn.close()
        elif hasattr(mysql_conn, "close"):
            mysql_conn.close()
        return {"closed": True}

    @staticmethod
    @atomicMg.atomic(
        "MySQL",
        inputList=[
            atomicMg.param("mysql_conn", types="Any"),
            atomicMg.param(
                "isolation_level",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.SELECT.value,
                    params={
                        "filters": [
                            {"label": "默认隔离级别", "value": ""},
                            {"label": "READ COMMITTED", "value": "READ COMMITTED"},
                            {"label": "REPEATABLE READ", "value": "REPEATABLE READ"},
                            {"label": "SERIALIZABLE", "value": "SERIALIZABLE"},
                            {"label": "READ UNCOMMITTED", "value": "READ UNCOMMITTED"},
                        ]
                    },
                ),
                required=False,
            ),
        ],
        outputList=[atomicMg.param("tx_obj", types="Any")],
    )
    def open_transaction(
        mysql_conn: Any,
        isolation_level: str = "",
    ) -> MySQLTransactionHandle:
        """在 MySQL 连接上开启显式事务并返回事务对象（传入后续读写指令将自动抑制单步提交）。"""
        conn = _unwrap_conn(mysql_conn)
        iso = str(isolation_level or "").strip().upper()
        if iso and iso not in _ISOLATION_LEVELS:
            raise ValueError(f"不支持的事务隔离级别: {isolation_level!r}")

        cursor = conn.cursor()
        try:
            if iso:
                cursor.execute(f"SET TRANSACTION ISOLATION LEVEL {iso}")
            cursor.execute("START TRANSACTION")
        finally:
            cursor.close()

        return MySQLTransactionHandle(conn_handle=mysql_conn, isolation_level=iso)

    @staticmethod
    @atomicMg.atomic(
        "MySQL",
        inputList=[
            atomicMg.param("tx_obj", types="Any"),
        ],
        outputList=[atomicMg.param("commit_result", types="Dict")],
    )
    def commit(tx_obj: Any) -> dict[str, Any]:
        """提交当前 MySQL 事务或连接上的未提交变更。"""
        if isinstance(tx_obj, MySQLTransactionHandle):
            tx_obj.commit()
        else:
            conn = _unwrap_conn(tx_obj)
            conn.commit()
        return {"committed": True}

    @staticmethod
    @atomicMg.atomic(
        "MySQL",
        inputList=[
            atomicMg.param("tx_obj", types="Any"),
        ],
        outputList=[atomicMg.param("rollback_result", types="Dict")],
    )
    def rollback(tx_obj: Any) -> dict[str, Any]:
        """回滚当前 MySQL 事务或连接上的未提交变更。"""
        if isinstance(tx_obj, MySQLTransactionHandle):
            tx_obj.rollback()
        else:
            conn = _unwrap_conn(tx_obj)
            conn.rollback()
        return {"rolled_back": True}

    @staticmethod
    @atomicMg.atomic(
        "MySQL",
        inputList=[
            atomicMg.param("tx_obj", types="Any"),
            atomicMg.param("rollback_uncommitted", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("close_result", types="Dict")],
    )
    def close_transaction(
        tx_obj: Any,
        rollback_uncommitted: bool = True,
    ) -> dict[str, Any]:
        """关闭 MySQL 事务对象（不关闭底层连接；如有未提交变更默认自动回滚）。"""
        if tx_obj is None:
            return {"closed": True, "rolled_back": False}
        if isinstance(tx_obj, MySQLTransactionHandle):
            rolled_back = tx_obj.close(rollback_if_active=bool(rollback_uncommitted))
            return {"closed": True, "rolled_back": rolled_back}
        raise TypeError("tx_obj 必须是「开启事务」返回的 MySQL 事务对象")

    @staticmethod
    @atomicMg.atomic(
        "MySQL",
        inputList=[
            atomicMg.param("mysql_conn", types="Any"),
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
        mysql_conn: Any,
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
        """查询 MySQL 数据（支持结构化按表查询或自定义 SELECT SQL）。"""
        conn = _unwrap_conn(mysql_conn)
        sql_clean = str(sql or "").strip()

        if sql_clean:
            query_sql = sql_clean
            bound = _parse_json_or_raw(params)
        else:
            if not str(table_name or "").strip():
                raise ValueError("table_name 和 sql 不能同时为空")
            safe_table = _quote_mysql_ident(table_name, allow_qualified=True, label="表名")
            col_list = _normalize_col_list(columns)
            col_expr = ", ".join(f"`{c}`" for c in col_list) if col_list else "*"
            query_sql = f"SELECT {col_expr} FROM {safe_table}"

            where_sql, where_params = _build_where_clause(where, params)
            if where_sql:
                query_sql += f" WHERE {where_sql}"

            order_clause = _build_order_by(order_by)
            if order_clause:
                query_sql += f" ORDER BY {order_clause}"

            limit_int = int(limit or 0)
            offset_int = int(offset or 0)
            if limit_int > 0:
                query_sql += f" LIMIT {limit_int}"
                if offset_int > 0:
                    query_sql += f" OFFSET {offset_int}"
            elif offset_int > 0:
                query_sql += f" LIMIT 18446744073709551615 OFFSET {offset_int}"

            bound = tuple(where_params) if where_params else None

        cursor = conn.cursor()
        try:
            if bound is None:
                cursor.execute(query_sql)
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
        "MySQL",
        inputList=[
            atomicMg.param("mysql_conn", types="Any"),
            atomicMg.param("table_name", types="Str"),
            atomicMg.param(
                "data",
                types="Any",
                formType=AtomicFormTypeMeta(AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
            ),
            atomicMg.param("columns", types="Any", required=False),
            atomicMg.param("ignore_duplicates", types="Bool", required=False),
            atomicMg.param("batch_size", types="Int", required=False),
            atomicMg.param("auto_commit", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("insert_result", types="Dict")],
    )
    def insert_data(
        mysql_conn: Any,
        table_name: str,
        data: Any,
        columns: Any = None,
        ignore_duplicates: bool = False,
        batch_size: int = 1000,
        auto_commit: bool = True,
    ) -> dict[str, Any]:
        """向 MySQL 数据表插入单条或批量数据（支持 INSERT IGNORE）。"""
        safe_table = _quote_mysql_ident(table_name, allow_qualified=True, label="表名")
        cols, tuple_rows = _normalize_rows(data, columns)
        if not tuple_rows:
            return {
                "table": table_name,
                "columns": cols,
                "inserted_rows": 0,
                "batches": 0,
                "lastrowid": None,
            }

        quoted_cols = ", ".join(f"`{c}`" for c in cols)
        placeholders = ", ".join(["%s"] * len(cols))
        verb = "INSERT IGNORE INTO" if ignore_duplicates else "INSERT INTO"
        sql = f"{verb} {safe_table} ({quoted_cols}) VALUES ({placeholders})"

        chunk_size = max(1, int(batch_size or 1000))
        batches = 0
        affected_total = 0
        lastrowid = None

        conn = _unwrap_conn(mysql_conn)
        do_commit = _should_auto_commit(mysql_conn, auto_commit)
        cursor = conn.cursor()
        try:
            for start in range(0, len(tuple_rows), chunk_size):
                chunk = tuple_rows[start : start + chunk_size]
                if len(chunk) == 1:
                    cursor.execute(sql, chunk[0])
                else:
                    cursor.executemany(sql, chunk)
                rc = getattr(cursor, "rowcount", None)
                affected_total += int(rc) if isinstance(rc, int) and rc >= 0 else len(chunk)
                lastrowid = getattr(cursor, "lastrowid", lastrowid)
                batches += 1
            if do_commit:
                conn.commit()
        except Exception:
            if do_commit:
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
            "inserted_rows": affected_total,
            "batches": batches,
            "lastrowid": lastrowid,
        }

    @staticmethod
    @atomicMg.atomic(
        "MySQL",
        inputList=[
            atomicMg.param("mysql_conn", types="Any"),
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
        mysql_conn: Any,
        table_name: str,
        data: Any,
        where: Any = None,
        params: Any = None,
        allow_update_all: bool = False,
        auto_commit: bool = True,
    ) -> dict[str, Any]:
        """更新 MySQL 数据表中符合条件的记录。"""
        parsed_data = _parse_json_or_raw(data)
        if not isinstance(parsed_data, dict) or not parsed_data:
            raise ValueError("data 必须是非空字典（键为待更新列名，值为新值）")

        safe_table = _quote_mysql_ident(table_name, allow_qualified=True, label="表名")
        set_clauses: list[str] = []
        set_values: list[Any] = []
        for col, val in parsed_data.items():
            qcol = _quote_mysql_ident(col, label="更新列名")
            set_clauses.append(f"{qcol} = %s")
            set_values.append(val)

        where_sql, where_params = _build_where_clause(where, params)
        if not where_sql and not allow_update_all:
            raise ValueError("为防止误更新全表，未提供 where 条件时请显式开启 allow_update_all=True")

        sql = f"UPDATE {safe_table} SET {', '.join(set_clauses)}"
        if where_sql:
            sql += f" WHERE {where_sql}"

        all_params = tuple(set_values + where_params)
        conn = _unwrap_conn(mysql_conn)
        do_commit = _should_auto_commit(mysql_conn, auto_commit)
        cursor = conn.cursor()
        try:
            cursor.execute(sql, all_params)
            updated_rows = int(getattr(cursor, "rowcount", 0) or 0)
            if do_commit:
                conn.commit()
            return {
                "table": table_name,
                "updated_rows": updated_rows,
                "committed": do_commit,
            }
        except Exception:
            if do_commit:
                try:
                    conn.rollback()
                except Exception:
                    pass
            raise
        finally:
            cursor.close()

    @staticmethod
    @atomicMg.atomic(
        "MySQL",
        inputList=[
            atomicMg.param("mysql_conn", types="Any"),
            atomicMg.param("table_name", types="Str"),
            atomicMg.param("where", types="Any", required=False),
            atomicMg.param("params", types="Any", required=False),
            atomicMg.param("allow_delete_all", types="Bool", required=False),
            atomicMg.param("auto_commit", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("delete_result", types="Dict")],
    )
    def delete_data(
        mysql_conn: Any,
        table_name: str,
        where: Any = None,
        params: Any = None,
        allow_delete_all: bool = False,
        auto_commit: bool = True,
    ) -> dict[str, Any]:
        """删除 MySQL 数据表中符合条件的记录。"""
        safe_table = _quote_mysql_ident(table_name, allow_qualified=True, label="表名")
        where_sql, where_params = _build_where_clause(where, params)
        if not where_sql and not allow_delete_all:
            raise ValueError("为防止误清空全表，未提供 where 条件时请显式开启 allow_delete_all=True")

        sql = f"DELETE FROM {safe_table}"
        if where_sql:
            sql += f" WHERE {where_sql}"

        conn = _unwrap_conn(mysql_conn)
        do_commit = _should_auto_commit(mysql_conn, auto_commit)
        cursor = conn.cursor()
        try:
            if where_params:
                cursor.execute(sql, tuple(where_params))
            else:
                cursor.execute(sql)
            deleted_rows = int(getattr(cursor, "rowcount", 0) or 0)
            if do_commit:
                conn.commit()
            return {
                "table": table_name,
                "deleted_rows": deleted_rows,
                "committed": do_commit,
            }
        except Exception:
            if do_commit:
                try:
                    conn.rollback()
                except Exception:
                    pass
            raise
        finally:
            cursor.close()

    @staticmethod
    @atomicMg.atomic(
        "MySQL",
        inputList=[
            atomicMg.param("mysql_conn", types="Any"),
            atomicMg.param("table_name", types="Str"),
            atomicMg.param(
                "data",
                types="Any",
                formType=AtomicFormTypeMeta(AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
            ),
            atomicMg.param("columns", types="Any", required=False),
            atomicMg.param("key_columns", types="Any", required=False),
            atomicMg.param("update_columns", types="Any", required=False),
            atomicMg.param("batch_size", types="Int", required=False),
            atomicMg.param("auto_commit", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("upsert_result", types="Dict")],
    )
    def upsert_data(
        mysql_conn: Any,
        table_name: str,
        data: Any,
        columns: Any = None,
        key_columns: Any = None,
        update_columns: Any = None,
        batch_size: int = 500,
        auto_commit: bool = True,
    ) -> dict[str, Any]:
        """使用 MySQL ON DUPLICATE KEY UPDATE 更新或插入单条/批量数据。"""
        safe_table = _quote_mysql_ident(table_name, allow_qualified=True, label="表名")
        cols, tuple_rows = _normalize_rows(data, columns)
        if not tuple_rows:
            return {
                "table": table_name,
                "columns": cols,
                "update_columns": [],
                "affected_rows": 0,
                "batches": 0,
            }

        key_set = set(_normalize_col_list(key_columns))
        explicit_updates = _normalize_col_list(update_columns)
        if explicit_updates:
            missing = [c for c in explicit_updates if c not in cols]
            if missing:
                raise ValueError(f"update_columns 中存在未在写入数据中出现的列: {missing}")
            upd_cols = explicit_updates
        else:
            upd_cols = [c for c in cols if c not in key_set]
            if not upd_cols:
                upd_cols = list(cols)

        quoted_cols = ", ".join(f"`{c}`" for c in cols)
        placeholders = ", ".join(["%s"] * len(cols))
        update_expr = ", ".join(f"`{c}` = VALUES(`{c}`)" for c in upd_cols)
        sql = (
            f"INSERT INTO {safe_table} ({quoted_cols}) VALUES ({placeholders}) "
            f"ON DUPLICATE KEY UPDATE {update_expr}"
        )

        chunk_size = max(1, int(batch_size or 500))
        batches = 0
        affected_total = 0

        conn = _unwrap_conn(mysql_conn)
        do_commit = _should_auto_commit(mysql_conn, auto_commit)
        cursor = conn.cursor()
        try:
            for start in range(0, len(tuple_rows), chunk_size):
                chunk = tuple_rows[start : start + chunk_size]
                if len(chunk) == 1:
                    cursor.execute(sql, chunk[0])
                else:
                    cursor.executemany(sql, chunk)
                rc = getattr(cursor, "rowcount", None)
                affected_total += int(rc) if isinstance(rc, int) and rc >= 0 else len(chunk)
                batches += 1
            if do_commit:
                conn.commit()
        except Exception:
            if do_commit:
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
            "update_columns": upd_cols,
            "affected_rows": affected_total,
            "batches": batches,
        }
