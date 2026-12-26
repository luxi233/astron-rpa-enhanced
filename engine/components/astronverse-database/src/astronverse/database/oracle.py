"""Oracle 数据库连接池指令集（支持 oracledb Thin/Thick 模式及 cx_Oracle 自动兼容）。

包含 7 条原子指令：
1. Oracle.create_pool          — 创建连接池
2. Oracle.execute_sql          — 执行sql语句
3. Oracle.batch_insert         — 批量插入
4. Oracle.upsert               — 更新插入（MERGE INTO）
5. Oracle.execute_transaction  — 执行事务
6. Oracle.close_pool           — 关闭连接池
7. Oracle.call_procedure       — 运行存储过程
"""

from __future__ import annotations

import importlib
import json
import re
from contextlib import contextmanager
from typing import Any

from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta
from astronverse.actionlib.atomic import atomicMg

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_$#]*$")
_QUALIFIED_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_$#]*(\.[A-Za-z_][A-Za-z0-9_$#]*){0,2}$")


def _validate_identifier(name: str, *, allow_qualified: bool = False, label: str = "identifier") -> str:
    clean = str(name or "").strip()
    pattern = _QUALIFIED_IDENT_RE if allow_qualified else _IDENT_RE
    if not clean or not pattern.match(clean):
        raise ValueError(f"非法 Oracle {label}: {name!r}")
    return clean


def _load_oracle_driver(thick_lib_dir: str = ""):
    """按优先级加载 python-oracledb（默认 Thin 零依赖模式），未安装时回退 cx_Oracle。"""
    driver = None
    driver_name = ""
    for mod_name in ("oracledb", "cx_Oracle"):
        try:
            driver = importlib.import_module(mod_name)
            driver_name = mod_name
            break
        except ImportError:
            continue

    if driver is None:
        raise ImportError(
            "未安装 Oracle Python 驱动，请安装 `oracledb`（推荐，Thin 模式免装 Instant Client）或 `cx_Oracle`"
        )

    if thick_lib_dir and driver_name == "oracledb" and hasattr(driver, "init_oracle_client"):
        try:
            driver.init_oracle_client(lib_dir=thick_lib_dir)
        except Exception as exc:
            # 同一进程重复调用 init_oracle_client 时忽略已初始化提示
            if "already" not in str(exc).lower():
                raise

    return driver, driver_name


def _build_oracle_dsn(
    host: str = "",
    port: int = 1521,
    service_name: str = "",
    sid: str = "",
    dsn: str = "",
    driver: Any = None,
) -> str:
    """构造 Oracle 连接 DSN（优先使用显式 dsn，其次 service_name / sid）。"""
    if str(dsn or "").strip():
        return str(dsn).strip()
    host_clean = str(host or "").strip()
    if not host_clean:
        raise ValueError("host 与 dsn 不能同时为空")
    port_int = int(port or 1521)
    svc = str(service_name or "").strip()
    sid_clean = str(sid or "").strip()
    if not svc and not sid_clean:
        raise ValueError("service_name、sid、dsn 至少需要填写一项")

    if driver is not None and hasattr(driver, "makedsn"):
        if svc:
            return str(driver.makedsn(host_clean, port_int, service_name=svc))
        return str(driver.makedsn(host_clean, port_int, sid=sid_clean))

    if svc:
        return f"{host_clean}:{port_int}/{svc}"
    return f"(DESCRIPTION=(ADDRESS=(PROTOCOL=TCP)(HOST={host_clean})(PORT={port_int}))(CONNECT_DATA=(SID={sid_clean})))"


def _parse_params(params: Any) -> Any:
    if params is None or params == "":
        return None
    if isinstance(params, str):
        s = params.strip()
        if not s:
            return None
        try:
            return json.loads(s)
        except Exception:
            return [s]
    return params


def _normalize_column_list(columns: Any) -> list[str]:
    if columns is None or columns == "":
        return []
    if isinstance(columns, str):
        items = [c.strip() for c in re.split(r"[,;\n\r]+", columns) if c.strip()]
    elif isinstance(columns, (list, tuple)):
        items = [str(c).strip() for c in columns if str(c).strip()]
    else:
        raise ValueError(f"列名参数必须为列表或逗号分隔字符串: {columns!r}")
    return [_validate_identifier(c, allow_qualified=False, label="列名") for c in items]


def _normalize_rows_and_columns(rows: Any, columns: Any = None) -> tuple[list[str], list[tuple[Any, ...]]]:
    """统一解析字典列表或二维列表为 (columns, list[tuple])。"""
    if isinstance(rows, str) and rows.strip():
        rows = json.loads(rows)
    if not isinstance(rows, (list, tuple)) or len(rows) == 0:
        return [], []

    explicit_cols = _normalize_column_list(columns)
    first = rows[0]

    if isinstance(first, dict):
        cols = explicit_cols or [_validate_identifier(k, label="列名") for k in first.keys()]
        tuples = [tuple(r.get(c) for c in cols) for r in rows]
        return cols, tuples

    if isinstance(first, (list, tuple)):
        if not explicit_cols:
            raise ValueError("当 rows 为二维列表时，必须提供 columns 目标列名列表")
        tuples = []
        for idx, r in enumerate(rows):
            if not isinstance(r, (list, tuple)) or len(r) != len(explicit_cols):
                raise ValueError(f"第 {idx} 行列数与 columns({len(explicit_cols)}) 不一致")
            tuples.append(tuple(r))
        return explicit_cols, tuples

    raise ValueError("rows 必须是字典列表或二维列表")


def _extract_cursor_rows(cursor: Any, return_dict: bool = True, fetch_size: int = 0) -> tuple[list[str], list[Any]]:
    desc = getattr(cursor, "description", None)
    if not desc:
        return [], []
    cols = [str(col[0]) for col in desc]
    raw_rows = cursor.fetchmany(int(fetch_size)) if fetch_size and int(fetch_size) > 0 else cursor.fetchall()
    if return_dict:
        return cols, [dict(zip(cols, row)) for row in raw_rows]
    return cols, [list(row) for row in raw_rows]


class OraclePoolHandle:
    """Oracle 连接池轻量封装，持有底层驱动连接池及元数据。"""

    def __init__(self, pool: Any, driver: Any, driver_name: str, dsn: str, user: str):
        self.pool = pool
        self.driver = driver
        self.driver_name = driver_name
        self.dsn = dsn
        self.user = user
        self.closed = False

    def acquire(self) -> Any:
        if self.closed:
            raise RuntimeError("Oracle 连接池已关闭，请重新创建连接池")
        return self.pool.acquire()

    def release(self, conn: Any) -> None:
        if hasattr(self.pool, "release"):
            self.pool.release(conn)
        elif hasattr(conn, "close"):
            conn.close()

    def close(self, force: bool = False) -> None:
        if self.closed:
            return
        try:
            self.pool.close(force=force)
        except TypeError:
            self.pool.close()
        self.closed = True


@contextmanager
def _acquire_connection(oracle_pool: Any):
    """从 OraclePoolHandle 或原生连接池借出连接，退出时自动归还。"""
    if oracle_pool is None:
        raise ValueError("oracle_pool 不能为空，请先调用「创建连接池」")
    if isinstance(oracle_pool, OraclePoolHandle):
        conn = oracle_pool.acquire()
        try:
            yield conn, oracle_pool.driver
        finally:
            oracle_pool.release(conn)
    elif hasattr(oracle_pool, "acquire"):
        conn = oracle_pool.acquire()
        try:
            yield conn, getattr(oracle_pool, "driver", None)
        finally:
            if hasattr(oracle_pool, "release"):
                oracle_pool.release(conn)
            elif hasattr(conn, "close"):
                conn.close()
    else:
        raise TypeError("oracle_pool 必须是「创建连接池」返回的连接池对象")


def _resolve_oracle_var_type(type_name: str, driver: Any) -> Any:
    key = str(type_name or "str").strip().lower()
    if driver is not None:
        mapping = {
            "str": getattr(driver, "DB_TYPE_VARCHAR", getattr(driver, "STRING", str)),
            "string": getattr(driver, "DB_TYPE_VARCHAR", getattr(driver, "STRING", str)),
            "varchar": getattr(driver, "DB_TYPE_VARCHAR", getattr(driver, "STRING", str)),
            "int": getattr(driver, "DB_TYPE_NUMBER", getattr(driver, "NUMBER", int)),
            "number": getattr(driver, "DB_TYPE_NUMBER", getattr(driver, "NUMBER", float)),
            "float": getattr(driver, "DB_TYPE_NUMBER", getattr(driver, "NUMBER", float)),
            "clob": getattr(driver, "DB_TYPE_CLOB", getattr(driver, "CLOB", str)),
            "blob": getattr(driver, "DB_TYPE_BLOB", getattr(driver, "BLOB", bytes)),
            "cursor": getattr(driver, "DB_TYPE_CURSOR", getattr(driver, "CURSOR", None)),
            "ref_cursor": getattr(driver, "DB_TYPE_CURSOR", getattr(driver, "CURSOR", None)),
        }
        if key in mapping and mapping[key] is not None:
            return mapping[key]
    py_map = {"str": str, "string": str, "int": int, "float": float, "number": float, "bytes": bytes}
    return py_map.get(key, str)


def build_merge_sql(
    table_name: str,
    columns: list[str],
    key_columns: list[str],
    update_columns: list[str] | None = None,
) -> tuple[str, list[str]]:
    """构造标准 Oracle MERGE INTO 更新插入 SQL（纯参数绑定，防 SQL 注入）。"""
    safe_table = _validate_identifier(table_name, allow_qualified=True, label="表名")
    safe_cols = [_validate_identifier(c, label="列名") for c in columns]
    safe_keys = [_validate_identifier(k, label="主键列") for k in key_columns]

    col_set = set(safe_cols)
    missing_keys = [k for k in safe_keys if k not in col_set]
    if missing_keys:
        raise ValueError(f"key_columns 中存在未包含在 columns 中的列: {missing_keys}")

    if update_columns:
        safe_updates = [_validate_identifier(u, label="更新列") for u in update_columns]
        missing_upd = [u for u in safe_updates if u not in col_set]
        if missing_upd:
            raise ValueError(f"update_columns 中存在未包含在 columns 中的列: {missing_upd}")
    else:
        key_set = set(safe_keys)
        safe_updates = [c for c in safe_cols if c not in key_set]

    select_exprs = ", ".join(f":{i + 1} AS {col}" for i, col in enumerate(safe_cols))
    on_expr = " AND ".join(f"t.{k} = s.{k}" for k in safe_keys)
    insert_cols = ", ".join(safe_cols)
    insert_vals = ", ".join(f"s.{c}" for c in safe_cols)

    sql_parts = [
        f"MERGE INTO {safe_table} t",
        f"USING (SELECT {select_exprs} FROM DUAL) s",
        f"ON ({on_expr})",
    ]
    if safe_updates:
        set_expr = ", ".join(f"t.{c} = s.{c}" for c in safe_updates)
        sql_parts.append(f"WHEN MATCHED THEN UPDATE SET {set_expr}")
    sql_parts.append(f"WHEN NOT MATCHED THEN INSERT ({insert_cols}) VALUES ({insert_vals})")
    return " ".join(sql_parts), safe_updates


class Oracle:
    """Oracle 数据库连接池指令集。"""

    @staticmethod
    @atomicMg.atomic(
        "Oracle",
        inputList=[
            atomicMg.param("host", types="Str", required=False),
            atomicMg.param("port", types="Int", required=False),
            atomicMg.param("user", types="Str"),
            atomicMg.param(
                "password",
                types="Str",
                formType=AtomicFormTypeMeta(AtomicFormType.DEFAULTPASSWORD.value),
            ),
            atomicMg.param("service_name", types="Str", required=False),
            atomicMg.param("sid", types="Str", required=False),
            atomicMg.param("dsn", types="Str", required=False),
            atomicMg.param("min_size", types="Int", required=False),
            atomicMg.param("max_size", types="Int", required=False),
            atomicMg.param("increment", types="Int", required=False),
            atomicMg.param("thick_lib_dir", types="Str", required=False),
            atomicMg.param("timeout", types="Int", required=False),
        ],
        outputList=[atomicMg.param("oracle_pool", types="Any")],
    )
    def create_pool(
        host: str = "",
        port: int = 1521,
        user: str = "",
        password: str = "",
        service_name: str = "",
        sid: str = "",
        dsn: str = "",
        min_size: int = 1,
        max_size: int = 10,
        increment: int = 1,
        thick_lib_dir: str = "",
        timeout: int = 60,
    ) -> OraclePoolHandle:
        """创建 Oracle 连接池（支持 Thin 零客户端模式与 Thick 模式）。"""
        if not str(user or "").strip():
            raise ValueError("user 不能为空")
        driver, driver_name = _load_oracle_driver(thick_lib_dir=thick_lib_dir)
        resolved_dsn = _build_oracle_dsn(
            host=host,
            port=port,
            service_name=service_name,
            sid=sid,
            dsn=dsn,
            driver=driver,
        )
        pool_kwargs: dict[str, Any] = {
            "user": str(user).strip(),
            "password": str(password),
            "dsn": resolved_dsn,
            "min": max(0, int(min_size)),
            "max": max(1, int(max_size)),
            "increment": max(1, int(increment)),
        }
        if timeout and int(timeout) > 0:
            pool_kwargs["timeout"] = int(timeout)

        if hasattr(driver, "create_pool"):
            raw_pool = driver.create_pool(**pool_kwargs)
        elif hasattr(driver, "SessionPool"):
            raw_pool = driver.SessionPool(**pool_kwargs)
        else:
            raise RuntimeError(f"当前 Oracle 驱动 {driver_name} 不支持连接池创建")

        return OraclePoolHandle(
            pool=raw_pool,
            driver=driver,
            driver_name=driver_name,
            dsn=resolved_dsn,
            user=str(user).strip(),
        )

    @staticmethod
    @atomicMg.atomic(
        "Oracle",
        inputList=[
            atomicMg.param("oracle_pool", types="Any"),
            atomicMg.param("sql", types="Str"),
            atomicMg.param("params", types="Any", required=False),
            atomicMg.param("return_dict", types="Bool", required=False),
            atomicMg.param("fetch_size", types="Int", required=False),
            atomicMg.param("auto_commit", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def execute_sql(
        oracle_pool: Any,
        sql: str,
        params: Any = None,
        return_dict: bool = True,
        fetch_size: int = 0,
        auto_commit: bool = True,
    ) -> dict[str, Any]:
        """在 Oracle 连接池中执行单条 SQL（自动区分 SELECT 查询与 DML/DDL 写操作）。"""
        sql_clean = str(sql or "").strip()
        if not sql_clean:
            raise ValueError("sql 不能为空")
        bound = _parse_params(params)

        with _acquire_connection(oracle_pool) as (conn, _):
            cursor = conn.cursor()
            try:
                if bound is None:
                    cursor.execute(sql_clean)
                else:
                    cursor.execute(sql_clean, bound)

                if getattr(cursor, "description", None):
                    cols, rows = _extract_cursor_rows(cursor, return_dict=bool(return_dict), fetch_size=int(fetch_size or 0))
                    return {
                        "is_query": True,
                        "columns": cols,
                        "rows": rows,
                        "rowcount": len(rows),
                    }

                rowcount = int(getattr(cursor, "rowcount", 0) or 0)
                if auto_commit:
                    conn.commit()
                return {
                    "is_query": False,
                    "columns": [],
                    "rows": [],
                    "rowcount": rowcount,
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
        "Oracle",
        inputList=[
            atomicMg.param("oracle_pool", types="Any"),
            atomicMg.param("table_name", types="Str"),
            atomicMg.param(
                "rows",
                types="List",
                formType=AtomicFormTypeMeta(AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
            ),
            atomicMg.param("columns", types="List", required=False),
            atomicMg.param("batch_size", types="Int", required=False),
            atomicMg.param("auto_commit", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("insert_result", types="Dict")],
    )
    def batch_insert(
        oracle_pool: Any,
        table_name: str,
        rows: list[Any],
        columns: list[str] | None = None,
        batch_size: int = 1000,
        auto_commit: bool = True,
    ) -> dict[str, Any]:
        """向 Oracle 目标表高性能分批批量插入数据（executemany）。"""
        safe_table = _validate_identifier(table_name, allow_qualified=True, label="表名")
        cols, tuple_rows = _normalize_rows_and_columns(rows, columns)
        if not tuple_rows:
            return {"table": safe_table, "columns": cols, "inserted_rows": 0, "batches": 0}

        placeholders = ", ".join(f":{i + 1}" for i in range(len(cols)))
        sql = f"INSERT INTO {safe_table} ({', '.join(cols)}) VALUES ({placeholders})"
        chunk_size = max(1, int(batch_size or 1000))
        batches = 0

        with _acquire_connection(oracle_pool) as (conn, _):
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
            "table": safe_table,
            "columns": cols,
            "inserted_rows": len(tuple_rows),
            "batches": batches,
        }

    @staticmethod
    @atomicMg.atomic(
        "Oracle",
        inputList=[
            atomicMg.param("oracle_pool", types="Any"),
            atomicMg.param("table_name", types="Str"),
            atomicMg.param(
                "rows",
                types="List",
                formType=AtomicFormTypeMeta(AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
            ),
            atomicMg.param("key_columns", types="Any"),
            atomicMg.param("columns", types="List", required=False),
            atomicMg.param("update_columns", types="List", required=False),
            atomicMg.param("batch_size", types="Int", required=False),
            atomicMg.param("auto_commit", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("upsert_result", types="Dict")],
    )
    def upsert(
        oracle_pool: Any,
        table_name: str,
        rows: list[Any],
        key_columns: Any,
        columns: list[str] | None = None,
        update_columns: list[str] | None = None,
        batch_size: int = 500,
        auto_commit: bool = True,
    ) -> dict[str, Any]:
        """使用 Oracle MERGE INTO 批量执行更新插入（存在则更新，不存在则插入）。"""
        safe_table = _validate_identifier(table_name, allow_qualified=True, label="表名")
        safe_keys = _normalize_column_list(key_columns)
        if not safe_keys:
            raise ValueError("key_columns 不能为空，请指定用于匹配的主键或唯一列名")
        cols, tuple_rows = _normalize_rows_and_columns(rows, columns)
        if not tuple_rows:
            return {
                "table": safe_table,
                "key_columns": safe_keys,
                "update_columns": [],
                "affected_rows": 0,
                "batches": 0,
            }

        explicit_updates = _normalize_column_list(update_columns) if update_columns else None
        merge_sql, resolved_updates = build_merge_sql(
            table_name=safe_table,
            columns=cols,
            key_columns=safe_keys,
            update_columns=explicit_updates,
        )
        chunk_size = max(1, int(batch_size or 500))
        batches = 0

        with _acquire_connection(oracle_pool) as (conn, _):
            cursor = conn.cursor()
            try:
                for start in range(0, len(tuple_rows), chunk_size):
                    chunk = tuple_rows[start : start + chunk_size]
                    cursor.executemany(merge_sql, chunk)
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
            "table": safe_table,
            "key_columns": safe_keys,
            "update_columns": resolved_updates,
            "affected_rows": len(tuple_rows),
            "batches": batches,
        }

    @staticmethod
    @atomicMg.atomic(
        "Oracle",
        inputList=[
            atomicMg.param("oracle_pool", types="Any"),
            atomicMg.param(
                "statements",
                types="List",
                formType=AtomicFormTypeMeta(AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
            ),
            atomicMg.param("return_dict", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("tx_result", types="Dict")],
    )
    def execute_transaction(
        oracle_pool: Any,
        statements: list[Any],
        return_dict: bool = True,
    ) -> dict[str, Any]:
        """在同一连接上原子执行多条 SQL 事务：全部成功则提交，任一失败则自动回滚。"""
        if isinstance(statements, str) and statements.strip():
            statements = json.loads(statements)
        if not isinstance(statements, (list, tuple)) or not statements:
            raise ValueError("statements 不能为空，请提供至少一条 SQL 语句")

        step_results: list[dict[str, Any]] = []
        with _acquire_connection(oracle_pool) as (conn, _):
            cursor = conn.cursor()
            try:
                for idx, stmt in enumerate(statements):
                    if isinstance(stmt, str):
                        sql_str, bound = stmt.strip(), None
                    elif isinstance(stmt, dict):
                        sql_str = str(stmt.get("sql") or "").strip()
                        bound = _parse_params(stmt.get("params"))
                    elif isinstance(stmt, (list, tuple)) and len(stmt) >= 1:
                        sql_str = str(stmt[0] or "").strip()
                        bound = _parse_params(stmt[1]) if len(stmt) > 1 else None
                    else:
                        raise ValueError(f"事务第 {idx} 项格式无效: {stmt!r}")

                    if not sql_str:
                        raise ValueError(f"事务第 {idx} 条 SQL 为空")

                    if bound is None:
                        cursor.execute(sql_str)
                    else:
                        cursor.execute(sql_str, bound)

                    if getattr(cursor, "description", None):
                        cols, rows = _extract_cursor_rows(cursor, return_dict=bool(return_dict))
                        step_results.append(
                            {"index": idx, "is_query": True, "columns": cols, "rows": rows, "rowcount": len(rows)}
                        )
                    else:
                        step_results.append(
                            {
                                "index": idx,
                                "is_query": False,
                                "columns": [],
                                "rows": [],
                                "rowcount": int(getattr(cursor, "rowcount", 0) or 0),
                            }
                        )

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
            "committed": True,
            "statement_count": len(step_results),
            "results": step_results,
        }

    @staticmethod
    @atomicMg.atomic(
        "Oracle",
        inputList=[
            atomicMg.param("oracle_pool", types="Any"),
            atomicMg.param("force", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("close_result", types="Dict")],
    )
    def close_pool(
        oracle_pool: Any,
        force: bool = False,
    ) -> dict[str, Any]:
        """关闭 Oracle 连接池并释放底层连接资源。"""
        if oracle_pool is None:
            return {"closed": True, "force": bool(force)}
        if isinstance(oracle_pool, OraclePoolHandle):
            oracle_pool.close(force=bool(force))
        elif hasattr(oracle_pool, "close"):
            try:
                oracle_pool.close(force=bool(force))
            except TypeError:
                oracle_pool.close()
        return {"closed": True, "force": bool(force)}

    @staticmethod
    @atomicMg.atomic(
        "Oracle",
        inputList=[
            atomicMg.param("oracle_pool", types="Any"),
            atomicMg.param("proc_name", types="Str"),
            atomicMg.param("in_params", types="Any", required=False),
            atomicMg.param("out_param_types", types="List", required=False),
            atomicMg.param("return_dict", types="Bool", required=False),
            atomicMg.param("auto_commit", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("proc_result", types="Dict")],
    )
    def call_procedure(
        oracle_pool: Any,
        proc_name: str,
        in_params: Any = None,
        out_param_types: list[str] | None = None,
        return_dict: bool = True,
        auto_commit: bool = True,
    ) -> dict[str, Any]:
        """运行 Oracle 存储过程（支持位置参数、命名参数与 OUT / REF CURSOR 输出参数解包）。"""
        safe_proc = _validate_identifier(proc_name, allow_qualified=True, label="存储过程名")
        parsed_in = _parse_params(in_params)
        out_types = list(out_param_types or [])

        with _acquire_connection(oracle_pool) as (conn, driver):
            cursor = conn.cursor()
            try:
                out_vars: list[tuple[str, Any]] = []
                for tname in out_types:
                    var_type = _resolve_oracle_var_type(tname, driver)
                    out_vars.append((str(tname).strip().lower(), cursor.var(var_type)))

                if isinstance(parsed_in, dict):
                    call_kwargs = dict(parsed_in)
                    for idx, (_, ov) in enumerate(out_vars):
                        call_kwargs[f"out_{idx + 1}"] = ov
                    cursor.callproc(safe_proc, keyword_parameters=call_kwargs)
                else:
                    call_args = list(parsed_in) if isinstance(parsed_in, (list, tuple)) else ([] if parsed_in is None else [parsed_in])
                    call_args.extend(ov for _, ov in out_vars)
                    cursor.callproc(safe_proc, call_args)

                unpacked_outs: list[Any] = []
                for tname, ov in out_vars:
                    val = ov.getvalue() if hasattr(ov, "getvalue") else ov
                    if tname in ("cursor", "ref_cursor") and val is not None and hasattr(val, "fetchall"):
                        cols, rows = _extract_cursor_rows(val, return_dict=bool(return_dict))
                        try:
                            val.close()
                        except Exception:
                            pass
                        unpacked_outs.append({"columns": cols, "rows": rows})
                    else:
                        unpacked_outs.append(val)

                if auto_commit:
                    conn.commit()

                return {
                    "proc_name": safe_proc,
                    "out_params": unpacked_outs,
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
