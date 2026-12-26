"""SAP HANA SQL 扩展指令集（自动兼容 hdbcli / pyhdb / pyodbc）。

包含 4 条原子指令：
1. Hana.connect      — 连接数据库
2. Hana.batch_insert — 批量插入指令
3. Hana.execute_sql  — 执行SQL指令
4. Hana.close        — 关闭连接
"""

from __future__ import annotations

import importlib
import json
import re
from typing import Any

from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta
from astronverse.actionlib.atomic import atomicMg

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_$/#]*$")
_QUALIFIED_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_$/#]*(\.[A-Za-z_][A-Za-z0-9_$/#]*)?$")


def _validate_hana_ident(name: str, *, allow_qualified: bool = False, label: str = "标识符") -> str:
    clean = str(name or "").strip()
    clean = ".".join(part.strip().strip('"') for part in clean.split("."))
    pattern = _QUALIFIED_IDENT_RE if allow_qualified else _IDENT_RE
    if not clean or not pattern.match(clean):
        raise ValueError(f"非法 SAP HANA {label}: {name!r}")
    return clean


def _quote_hana_ident(name: str, *, allow_qualified: bool = False, label: str = "标识符") -> str:
    clean = _validate_hana_ident(name, allow_qualified=allow_qualified, label=label)
    return ".".join(f'"{part}"' for part in clean.split("."))


def _load_hana_driver():
    """按优先级加载 SAP HANA 驱动：hdbcli.dbapi -> pyhdb -> pyodbc。"""
    for mod_name in ("hdbcli.dbapi", "pyhdb", "pyodbc"):
        try:
            mod = importlib.import_module(mod_name)
            if hasattr(mod, "connect"):
                return mod, mod_name
        except ImportError:
            continue
    raise ImportError(
        "未安装 SAP HANA Python 驱动，请安装官方 `hdbcli`（pip install hdbcli）、`pyhdb` 或 `pyodbc`"
    )


def _placeholder_for_driver(driver_name: str) -> str:
    return "%s" if driver_name == "pyhdb" else "?"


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
    return [_validate_hana_ident(c, label="列名") for c in raw]


def _normalize_rows(rows: Any, columns: Any = None) -> tuple[list[str], list[tuple[Any, ...]]]:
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
        cols = explicit_cols or [_validate_hana_ident(k, label="列名") for k in first.keys()]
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


def _fetch_cursor(cursor: Any, return_dict: bool = True, fetch_size: int = 0) -> tuple[list[str], list[Any]]:
    desc = getattr(cursor, "description", None)
    if not desc:
        return [], []
    cols = [str(col[0]) for col in desc]
    raw_rows = cursor.fetchmany(int(fetch_size)) if fetch_size and int(fetch_size) > 0 else cursor.fetchall()
    if return_dict:
        return cols, [dict(zip(cols, row)) for row in raw_rows]
    return cols, [list(row) for row in raw_rows]


class HanaConnectionHandle:
    """SAP HANA 连接对象轻量封装。"""

    def __init__(
        self,
        conn: Any,
        driver_name: str,
        host: str,
        port: int,
        user: str,
        schema: str = "",
    ):
        self.conn = conn
        self.driver_name = driver_name
        self.host = host
        self.port = port
        self.user = user
        self.schema = schema
        self.closed = False

    def get_conn(self) -> Any:
        if self.closed:
            raise RuntimeError("SAP HANA 数据库连接已关闭，请重新调用「连接数据库」")
        return self.conn

    def close(self) -> None:
        if self.closed:
            return
        if hasattr(self.conn, "close"):
            self.conn.close()
        self.closed = True


def _unwrap_conn(hana_conn: Any) -> tuple[Any, str]:
    if hana_conn is None:
        raise ValueError("hana_conn 不能为空，请先调用「连接数据库」")
    if isinstance(hana_conn, HanaConnectionHandle):
        return hana_conn.get_conn(), hana_conn.driver_name
    if hasattr(hana_conn, "cursor"):
        mod_name = type(hana_conn).__module__ or ""
        driver_name = "pyhdb" if "pyhdb" in mod_name else "hdbcli.dbapi"
        return hana_conn, driver_name
    raise TypeError("hana_conn 必须是「连接数据库」返回的 SAP HANA 连接对象")


class Hana:
    """SAP HANA SQL 扩展指令集。"""

    @staticmethod
    @atomicMg.atomic(
        "Hana",
        inputList=[
            atomicMg.param("host", types="Str"),
            atomicMg.param("port", types="Int", required=False),
            atomicMg.param("user", types="Str"),
            atomicMg.param(
                "password",
                types="Str",
                formType=AtomicFormTypeMeta(AtomicFormType.DEFAULTPASSWORD.value),
            ),
            atomicMg.param("schema", types="Str", required=False),
            atomicMg.param("encrypt", types="Bool", required=False),
            atomicMg.param("ssl_validate_certificate", types="Bool", required=False),
            atomicMg.param("autocommit", types="Bool", required=False),
            atomicMg.param("connect_timeout", types="Int", required=False),
        ],
        outputList=[atomicMg.param("hana_conn", types="Any")],
    )
    def connect(
        host: str,
        port: int = 30015,
        user: str = "",
        password: str = "",
        schema: str = "",
        encrypt: bool = False,
        ssl_validate_certificate: bool = True,
        autocommit: bool = False,
        connect_timeout: int = 15,
    ) -> HanaConnectionHandle:
        """连接 SAP HANA 数据库并返回连接对象。"""
        host_clean = str(host or "").strip()
        user_clean = str(user or "").strip()
        if not host_clean or not user_clean:
            raise ValueError("host 和 user 不能为空")

        driver, driver_name = _load_hana_driver()
        port_int = int(port or 30015)
        timeout_int = int(connect_timeout or 15)

        if driver_name == "hdbcli.dbapi":
            kwargs: dict[str, Any] = {
                "address": host_clean,
                "port": port_int,
                "user": user_clean,
                "password": str(password),
                "encrypt": bool(encrypt),
                "sslValidateCertificate": bool(ssl_validate_certificate),
                "autocommit": bool(autocommit),
                "connectTimeout": timeout_int * 1000,
            }
            if schema and str(schema).strip():
                kwargs["currentSchema"] = _validate_hana_ident(schema, label="Schema名")
            raw_conn = driver.connect(**kwargs)
        elif driver_name == "pyhdb":
            raw_conn = driver.connect(
                host=host_clean,
                port=port_int,
                user=user_clean,
                password=str(password),
                timeout=timeout_int,
            )
            if schema and str(schema).strip():
                safe_schema = _quote_hana_ident(schema, label="Schema名")
                cur = raw_conn.cursor()
                try:
                    cur.execute(f"SET SCHEMA {safe_schema}")
                finally:
                    cur.close()
        else:
            conn_str = (
                f"DRIVER={{HDBODBC}};SERVERNODE={host_clean}:{port_int};"
                f"UID={user_clean};PWD={password};"
                f"ENCRYPT={'TRUE' if encrypt else 'FALSE'};"
                f"sslValidateCertificate={'TRUE' if ssl_validate_certificate else 'FALSE'}"
            )
            if schema and str(schema).strip():
                conn_str += f";CURRENTSCHEMA={_validate_hana_ident(schema, label='Schema名')}"
            raw_conn = driver.connect(conn_str, timeout=timeout_int, autocommit=bool(autocommit))

        return HanaConnectionHandle(
            conn=raw_conn,
            driver_name=driver_name,
            host=host_clean,
            port=port_int,
            user=user_clean,
            schema=str(schema or "").strip(),
        )

    @staticmethod
    @atomicMg.atomic(
        "Hana",
        inputList=[
            atomicMg.param("hana_conn", types="Any"),
            atomicMg.param("table_name", types="Str"),
            atomicMg.param(
                "rows",
                types="Any",
                formType=AtomicFormTypeMeta(AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
            ),
            atomicMg.param("columns", types="Any", required=False),
            atomicMg.param("upsert", types="Bool", required=False),
            atomicMg.param("batch_size", types="Int", required=False),
            atomicMg.param("auto_commit", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("insert_result", types="Dict")],
    )
    def batch_insert(
        hana_conn: Any,
        table_name: str,
        rows: Any,
        columns: Any = None,
        upsert: bool = False,
        batch_size: int = 1000,
        auto_commit: bool = True,
    ) -> dict[str, Any]:
        """向 SAP HANA 数据表分批批量插入数据（可选启用原生 UPSERT WITH PRIMARY KEY）。"""
        safe_table = _quote_hana_ident(table_name, allow_qualified=True, label="表名")
        cols, tuple_rows = _normalize_rows(rows, columns)
        if not tuple_rows:
            return {
                "table": table_name,
                "columns": cols,
                "inserted_rows": 0,
                "batches": 0,
            }

        conn, driver_name = _unwrap_conn(hana_conn)
        ph = _placeholder_for_driver(driver_name)
        quoted_cols = ", ".join(f'"{c}"' for c in cols)
        placeholders = ", ".join([ph] * len(cols))
        if upsert:
            sql = f"UPSERT {safe_table} ({quoted_cols}) VALUES ({placeholders}) WITH PRIMARY KEY"
        else:
            sql = f"INSERT INTO {safe_table} ({quoted_cols}) VALUES ({placeholders})"

        chunk_size = max(1, int(batch_size or 1000))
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
            "inserted_rows": len(tuple_rows),
            "batches": batches,
        }

    @staticmethod
    @atomicMg.atomic(
        "Hana",
        inputList=[
            atomicMg.param("hana_conn", types="Any"),
            atomicMg.param("sql", types="Str"),
            atomicMg.param("params", types="Any", required=False),
            atomicMg.param("return_dict", types="Bool", required=False),
            atomicMg.param("fetch_size", types="Int", required=False),
            atomicMg.param("auto_commit", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def execute_sql(
        hana_conn: Any,
        sql: str,
        params: Any = None,
        return_dict: bool = True,
        fetch_size: int = 0,
        auto_commit: bool = True,
    ) -> dict[str, Any]:
        """在 SAP HANA 中执行查询、写入、DDL 或存储过程 SQL 语句。"""
        sql_clean = str(sql or "").strip()
        if not sql_clean:
            raise ValueError("sql 不能为空")
        conn, _ = _unwrap_conn(hana_conn)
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
        "Hana",
        inputList=[
            atomicMg.param("hana_conn", types="Any"),
        ],
        outputList=[atomicMg.param("close_result", types="Dict")],
    )
    def close(hana_conn: Any) -> dict[str, Any]:
        """关闭 SAP HANA 数据库连接并释放资源。"""
        if hana_conn is None:
            return {"closed": True}
        if isinstance(hana_conn, HanaConnectionHandle):
            hana_conn.close()
        elif hasattr(hana_conn, "close"):
            hana_conn.close()
        return {"closed": True}
