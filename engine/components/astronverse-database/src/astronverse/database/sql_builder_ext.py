"""Clean-room injection-safe parameterized SQL builder for SELECT and batch INSERT/UPSERT across major SQL dialects."""

from __future__ import annotations

import json
import re
from typing import Any

from astronverse.actionlib.atomic import atomicMg

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)?$")
_ALLOWED_OPS = {"=", "!=", "<>", ">", ">=", "<", "<=", "LIKE", "NOT LIKE", "IN", "NOT IN", "IS NULL", "IS NOT NULL", "BETWEEN"}


def _quote_ident(name: str, dialect: str) -> str:
    raw = str(name or "").strip()
    if raw == "*":
        return "*"
    if not _IDENT_RE.fullmatch(raw):
        raise ValueError(f"Unsafe or invalid SQL identifier: {name!r}")
    parts = raw.split(".")
    d = str(dialect or "mysql").strip().lower()
    if d in {"postgres", "postgresql", "sqlite", "sqlite3", "oracle"}:
        return ".".join(f'"{p}"' for p in parts)
    if d in {"mssql", "sqlserver", "sql_server"}:
        return ".".join(f"[{p}]" for p in parts)
    return ".".join(f"`{p}`" for p in parts)


def _placeholder(index: int, dialect: str) -> str:
    d = str(dialect or "mysql").strip().lower()
    if d in {"postgres", "postgresql"}:
        return f"${index}"
    if d in {"sqlite", "sqlite3", "mssql", "sqlserver", "sql_server"}:
        return "?"
    return "%s"


def _parse_json_or_obj(val: Any, default: Any) -> Any:
    if val is None or val == "":
        return default
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return default
        if s.startswith(("[", "{")):
            return json.loads(s)
        return [x.strip() for x in s.split(",") if x.strip()]
    return val


class SqlBuilderExt:
    """Declarative parameterized SQL query and batch insert generator with strict identifier validation."""

    @staticmethod
    @atomicMg.atomic("SqlBuilderExt", outputList=[atomicMg.param("sql_result", types="Dict")])
    def build_select_sql(
        table_name: str,
        columns: list[str] | str = "*",
        conditions: list[dict[str, Any]] | str = "",
        order_by: list[dict[str, Any]] | str = "",
        limit: int = 0,
        offset: int = 0,
        dialect: str = "mysql",
    ) -> dict[str, Any]:
        """Build an injection-safe parameterized SELECT query with WHERE, ORDER BY, LIMIT, and OFFSET."""
        d = str(dialect or "mysql").strip().lower()
        tbl = _quote_ident(table_name, d)

        col_list = _parse_json_or_obj(columns, ["*"])
        if isinstance(col_list, str):
            col_list = [col_list]
        quoted_cols = [_quote_ident(c, d) for c in (col_list or ["*"])]

        cond_list = _parse_json_or_obj(conditions, [])
        where_clauses: list[str] = []
        params: list[Any] = []
        for idx, cond in enumerate(cond_list):
            if not isinstance(cond, dict):
                continue
            col = _quote_ident(str(cond.get("column") or cond.get("field") or ""), d)
            op = str(cond.get("op") or cond.get("operator") or "=").strip().upper()
            if op not in _ALLOWED_OPS:
                raise ValueError(f"Unsupported SQL operator: {op}")
            logic = str(cond.get("logic") or "AND").strip().upper()
            if logic not in {"AND", "OR"}:
                logic = "AND"
            prefix = f" {logic} " if idx > 0 and where_clauses else ""

            if op in {"IS NULL", "IS NOT NULL"}:
                where_clauses.append(f"{prefix}{col} {op}")
            elif op in {"IN", "NOT IN"}:
                vals = cond.get("value")
                if not isinstance(vals, (list, tuple)) or not vals:
                    raise ValueError(f"Operator {op} requires a non-empty list value")
                phs = []
                for v in vals:
                    params.append(v)
                    phs.append(_placeholder(len(params), d))
                where_clauses.append(f"{prefix}{col} {op} ({', '.join(phs)})")
            elif op == "BETWEEN":
                vals = cond.get("value")
                if not isinstance(vals, (list, tuple)) or len(vals) != 2:
                    raise ValueError("Operator BETWEEN requires a 2-element list [low, high]")
                params.append(vals[0])
                p1 = _placeholder(len(params), d)
                params.append(vals[1])
                p2 = _placeholder(len(params), d)
                where_clauses.append(f"{prefix}{col} BETWEEN {p1} AND {p2}")
            else:
                params.append(cond.get("value"))
                ph = _placeholder(len(params), d)
                where_clauses.append(f"{prefix}{col} {op} {ph}")

        order_list = _parse_json_or_obj(order_by, [])
        order_clauses: list[str] = []
        for item in order_list:
            if isinstance(item, str) and item.strip():
                parts = item.strip().split()
                col = _quote_ident(parts[0], d)
                direction = parts[1].upper() if len(parts) > 1 and parts[1].upper() in {"ASC", "DESC"} else "ASC"
                order_clauses.append(f"{col} {direction}")
            elif isinstance(item, dict):
                col = _quote_ident(str(item.get("column") or item.get("field") or ""), d)
                direction = str(item.get("direction") or "ASC").strip().upper()
                if direction not in {"ASC", "DESC"}:
                    direction = "ASC"
                order_clauses.append(f"{col} {direction}")

        sql_parts = [f"SELECT {', '.join(quoted_cols)} FROM {tbl}"]
        if where_clauses:
            sql_parts.append("WHERE " + "".join(where_clauses))
        if order_clauses:
            sql_parts.append("ORDER BY " + ", ".join(order_clauses))
        lim = max(0, int(limit or 0))
        off = max(0, int(offset or 0))
        if lim > 0:
            if d in {"mssql", "sqlserver", "sql_server"}:
                if not order_clauses:
                    sql_parts.append("ORDER BY (SELECT NULL)")
                sql_parts.append(f"OFFSET {off} ROWS FETCH NEXT {lim} ROWS ONLY")
            else:
                sql_parts.append(f"LIMIT {lim}")
                if off > 0:
                    sql_parts.append(f"OFFSET {off}")

        return {
            "ok": True,
            "dialect": d,
            "sql": " ".join(sql_parts),
            "params": params,
            "param_count": len(params),
        }

    @staticmethod
    @atomicMg.atomic("SqlBuilderExt", outputList=[atomicMg.param("sql_result", types="Dict")])
    def build_batch_insert_sql(
        table_name: str,
        rows: list[dict[str, Any]] | str,
        conflict_columns: list[str] | str = "",
        mode: str = "insert",
        dialect: str = "mysql",
    ) -> dict[str, Any]:
        """Build a parameterized multi-row INSERT or dialect-aware UPSERT statement."""
        d = str(dialect or "mysql").strip().lower()
        tbl = _quote_ident(table_name, d)
        parsed_rows = _parse_json_or_obj(rows, [])
        if not isinstance(parsed_rows, list) or not parsed_rows or not isinstance(parsed_rows[0], dict):
            raise ValueError("rows must be a non-empty list of column->value dicts")

        raw_cols = list(parsed_rows[0].keys())
        if not raw_cols:
            raise ValueError("Row objects must contain at least one column")
        quoted_cols = [_quote_ident(c, d) for c in raw_cols]

        params: list[Any] = []
        row_tuples: list[str] = []
        for row in parsed_rows:
            if not isinstance(row, dict):
                continue
            phs = []
            for c in raw_cols:
                params.append(row.get(c))
                phs.append(_placeholder(len(params), d))
            row_tuples.append(f"({', '.join(phs)})")

        m = str(mode or "insert").strip().lower()
        conflict_list = _parse_json_or_obj(conflict_columns, [])
        if isinstance(conflict_list, str):
            conflict_list = [x.strip() for x in conflict_list.split(",") if x.strip()]

        if m == "upsert":
            if d in {"sqlite", "sqlite3"}:
                sql = f"INSERT OR REPLACE INTO {tbl} ({', '.join(quoted_cols)}) VALUES {', '.join(row_tuples)}"
            elif d in {"postgres", "postgresql"}:
                if not conflict_list:
                    raise ValueError("PostgreSQL upsert requires conflict_columns")
                q_conf = [_quote_ident(c, d) for c in conflict_list]
                upd_cols = [c for c in raw_cols if c not in conflict_list] or raw_cols
                upd_expr = ", ".join(f"{_quote_ident(c, d)} = EXCLUDED.{_quote_ident(c, d)}" for c in upd_cols)
                sql = (
                    f"INSERT INTO {tbl} ({', '.join(quoted_cols)}) VALUES {', '.join(row_tuples)} "
                    f"ON CONFLICT ({', '.join(q_conf)}) DO UPDATE SET {upd_expr}"
                )
            else:
                upd_cols = [c for c in raw_cols if c not in conflict_list] or raw_cols
                upd_expr = ", ".join(f"{_quote_ident(c, d)} = VALUES({_quote_ident(c, d)})" for c in upd_cols)
                sql = (
                    f"INSERT INTO {tbl} ({', '.join(quoted_cols)}) VALUES {', '.join(row_tuples)} "
                    f"ON DUPLICATE KEY UPDATE {upd_expr}"
                )
        else:
            sql = f"INSERT INTO {tbl} ({', '.join(quoted_cols)}) VALUES {', '.join(row_tuples)}"

        return {
            "ok": True,
            "dialect": d,
            "mode": m,
            "columns": raw_cols,
            "row_count": len(row_tuples),
            "sql": sql,
            "params": params,
        }
