"""DataFrame 表格扩展指令集（33 条指令）.

Clean-room implementation of pandas DataFrame table operations covering:
creation/IO, schema & index manipulation, cleaning, sorting/filtering,
grouping/aggregation, concat/merge, batch apply, type/datetime conversion,
export (Excel/HTML/CSV), and database read/batch-insert/update.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union

from astronverse.actionlib.atomic import atomicMg


def _require_pandas():
    try:
        import pandas as pd  # type: ignore

        return pd
    except ImportError as exc:
        raise RuntimeError(
            "pandas is required for DataFrameExt operations. Please install pandas."
        ) from exc


def _ensure_df(data: Any):
    pd = _require_pandas()
    if isinstance(data, pd.DataFrame):
        return data
    if isinstance(data, str):
        stripped = data.strip()
        if stripped.startswith(("[", "{")):
            return pd.DataFrame(json.loads(stripped))
        raise TypeError("Expected a pandas.DataFrame or JSON-formatted table data.")
    if isinstance(data, (list, dict)):
        return pd.DataFrame(data)
    raise TypeError(f"Unsupported DataFrame input type: {type(data).__name__}")


def _normalize_col_list(cols: Union[str, Sequence[str], None]) -> List[str]:
    if cols is None:
        return []
    if isinstance(cols, str):
        return [c.strip() for c in cols.split(",") if c.strip()]
    return [str(c) for c in cols]


def _open_db_connection(connection: Any) -> Tuple[Any, bool]:
    """Return (conn, should_close). Supports sqlite3 path/URI, DB-API conn, or SQLAlchemy engine."""
    if isinstance(connection, (str, Path)):
        conn_str = str(connection).strip()
        if conn_str.startswith("sqlite:///"):
            db_path = conn_str[len("sqlite:///") :]
            return sqlite3.connect(db_path), True
        if conn_str.startswith("sqlite://"):
            db_path = conn_str[len("sqlite://") :] or ":memory:"
            return sqlite3.connect(db_path), True
        # Treat plain file path or ":memory:" as SQLite database
        if "://" not in conn_str:
            return sqlite3.connect(conn_str), True
        # Try SQLAlchemy for other URIs (mysql://, postgresql://, etc.)
        try:
            from sqlalchemy import create_engine  # type: ignore

            engine = create_engine(conn_str)
            return engine.raw_connection(), True
        except Exception as exc:
            raise RuntimeError(
                f"Unable to open database URI '{conn_str}': install sqlalchemy and driver."
            ) from exc
    # Already a connection or SQLAlchemy Engine
    if hasattr(connection, "raw_connection") and callable(connection.raw_connection):
        return connection.raw_connection(), True
    if hasattr(connection, "cursor") and callable(connection.cursor):
        return connection, False
    raise TypeError(f"Unsupported database connection object: {type(connection).__name__}")


def _detect_placeholder(conn: Any) -> str:
    mod = type(conn).__module__.lower()
    if "sqlite" in mod or "pyodbc" in mod:
        return "?"
    return "%s"


def _quote_ident(name: str) -> str:
    cleaned = str(name).replace('"', '""')
    return f'"{cleaned}"'


def _build_condition_mask(df: Any, column: str, operator: str, value: Any = None):
    pd = _require_pandas()
    if column not in df.columns:
        raise KeyError(f"Column not found: {column}")
    series = df[column]
    op = str(operator or "==").strip().lower()

    if op in ("==", "=", "eq", "equal", "等于"):
        return series == value
    if op in ("!=", "<>", "ne", "not_equal", "不等于"):
        return series != value
    if op in (">", "gt", "大于"):
        return series > value
    if op in (">=", "ge", "gte", "大于等于"):
        return series >= value
    if op in ("<", "lt", "小于"):
        return series < value
    if op in ("<=", "le", "lte", "小于等于"):
        return series <= value
    if op in ("contains", "包含"):
        return series.astype(str).str.contains(str(value), na=False, regex=False)
    if op in ("not_contains", "不包含"):
        return ~series.astype(str).str.contains(str(value), na=False, regex=False)
    if op in ("startswith", "开头是"):
        return series.astype(str).str.startswith(str(value), na=False)
    if op in ("endswith", "结尾是"):
        return series.astype(str).str.endswith(str(value), na=False)
    if op in ("regex", "正则匹配"):
        return series.astype(str).str.contains(str(value), na=False, regex=True)
    if op in ("in", "在列表中"):
        vals = value if isinstance(value, (list, tuple, set)) else _normalize_col_list(value)
        return series.isin(vals)
    if op in ("not_in", "不在列表中"):
        vals = value if isinstance(value, (list, tuple, set)) else _normalize_col_list(value)
        return ~series.isin(vals)
    if op in ("isnull", "is_null", "isna", "为空"):
        return series.isna()
    if op in ("notnull", "not_null", "notna", "不为空"):
        return series.notna()
    raise ValueError(f"Unsupported filter operator: {operator}")


def _compile_apply_callable(func: Union[Callable[..., Any], str]) -> Callable[..., Any]:
    if callable(func):
        return func
    expr = str(func).strip()
    if not expr:
        raise ValueError("func cannot be empty")
    safe_builtins = {
        "abs": abs,
        "bool": bool,
        "dict": dict,
        "float": float,
        "int": int,
        "len": len,
        "list": list,
        "max": max,
        "min": min,
        "round": round,
        "set": set,
        "sorted": sorted,
        "str": str,
        "sum": sum,
        "tuple": tuple,
    }
    safe_globals = {"__builtins__": safe_builtins, "re": re}
    if expr.startswith("lambda"):
        fn = eval(expr, safe_globals, {})
        if not callable(fn):
            raise ValueError("Expression did not evaluate to a callable")
        return fn
    # Convenience expression using `x` (or `row`)
    return eval(f"lambda x: ({expr})", safe_globals, {})


class DataFrameExt:
    """DataFrame 表格扩展指令集（33 条指令）."""

    # 1. 创建DataFrame
    @staticmethod
    @atomicMg.atomic(
        "DataFrameExt",
        inputList=[],
        outputList=[atomicMg.param("df", types="Any")],
    )
    def create_dataframe(
        data: Any = None,
        columns: Optional[Union[List[str], str]] = None,
        first_row_as_header: bool = False,
    ) -> Any:
        pd = _require_pandas()
        if data is None:
            cols = _normalize_col_list(columns)
            return pd.DataFrame(columns=cols if cols else None)

        if isinstance(data, pd.DataFrame):
            df = data.copy()
        elif isinstance(data, str):
            parsed = json.loads(data)
            df = DataFrameExt.create_dataframe(
                data=parsed, columns=columns, first_row_as_header=first_row_as_header
            )
            return df
        elif isinstance(data, list) and data and isinstance(data[0], (list, tuple)):
            if first_row_as_header:
                header = [str(c) for c in data[0]]
                df = pd.DataFrame(data[1:], columns=header)
            else:
                cols = _normalize_col_list(columns) if columns is not None else None
                df = pd.DataFrame(data, columns=cols)
        else:
            df = pd.DataFrame(data)
            if columns is not None:
                cols = _normalize_col_list(columns)
                if len(cols) == len(df.columns):
                    df.columns = cols
        return df

    # 2. 修改列名
    @staticmethod
    @atomicMg.atomic(
        "DataFrameExt",
        inputList=[],
        outputList=[atomicMg.param("df", types="Any")],
    )
    def rename_columns(
        df: Any,
        columns_map: Optional[Union[Dict[str, str], List[str], str]] = None,
        old_name: str = "",
        new_name: str = "",
    ) -> Any:
        frame = _ensure_df(df).copy()
        if old_name and new_name:
            return frame.rename(columns={old_name: new_name})
        if isinstance(columns_map, str):
            stripped = columns_map.strip()
            if stripped.startswith("{"):
                columns_map = json.loads(stripped)
            else:
                columns_map = _normalize_col_list(stripped)
        if isinstance(columns_map, dict):
            return frame.rename(columns=columns_map)
        if isinstance(columns_map, list):
            if len(columns_map) != len(frame.columns):
                raise ValueError(
                    f"Column count mismatch: expected {len(frame.columns)}, got {len(columns_map)}"
                )
            frame.columns = columns_map
            return frame
        raise ValueError("Provide either columns_map (dict/list) or old_name + new_name.")

    # 3. 新增列
    @staticmethod
    @atomicMg.atomic(
        "DataFrameExt",
        inputList=[],
        outputList=[atomicMg.param("df", types="Any")],
    )
    def add_column(
        df: Any,
        column_name: str,
        value: Any = None,
        position: Optional[int] = None,
        is_expression: bool = False,
    ) -> Any:
        frame = _ensure_df(df).copy()
        if is_expression and isinstance(value, str):
            col_val = frame.eval(value)
        else:
            col_val = value
        if position is not None and 0 <= int(position) <= len(frame.columns):
            if column_name in frame.columns:
                frame = frame.drop(columns=[column_name])
            frame.insert(int(position), column_name, col_val)
        else:
            frame[column_name] = col_val
        return frame

    # 4. 设置列为index
    @staticmethod
    @atomicMg.atomic(
        "DataFrameExt",
        inputList=[],
        outputList=[atomicMg.param("df", types="Any")],
    )
    def set_index(
        df: Any,
        columns: Union[str, List[str]],
        drop: bool = True,
        append: bool = False,
    ) -> Any:
        frame = _ensure_df(df).copy()
        cols = _normalize_col_list(columns)
        if not cols:
            raise ValueError("columns cannot be empty")
        key = cols[0] if len(cols) == 1 else cols
        return frame.set_index(key, drop=drop, append=append)

    # 5. 重置index
    @staticmethod
    @atomicMg.atomic(
        "DataFrameExt",
        inputList=[],
        outputList=[atomicMg.param("df", types="Any")],
    )
    def reset_index(
        df: Any,
        drop: bool = False,
    ) -> Any:
        frame = _ensure_df(df).copy()
        return frame.reset_index(drop=drop)

    # 6. 填充NaN
    @staticmethod
    @atomicMg.atomic(
        "DataFrameExt",
        inputList=[],
        outputList=[atomicMg.param("df", types="Any")],
    )
    def fill_na(
        df: Any,
        value: Any = "",
        method: str = "",
        columns: Optional[Union[str, List[str]]] = None,
    ) -> Any:
        frame = _ensure_df(df).copy()
        target_cols = _normalize_col_list(columns) if columns else list(frame.columns)
        m = str(method or "").strip().lower()

        if m in ("ffill", "pad"):
            frame[target_cols] = frame[target_cols].ffill()
            return frame
        if m in ("bfill", "backfill"):
            frame[target_cols] = frame[target_cols].bfill()
            return frame
        if m == "mean":
            for col in target_cols:
                if frame[col].dtype.kind in ("i", "u", "f"):
                    frame[col] = frame[col].fillna(frame[col].mean())
            return frame
        if m == "median":
            for col in target_cols:
                if frame[col].dtype.kind in ("i", "u", "f"):
                    frame[col] = frame[col].fillna(frame[col].median())
            return frame
        if m == "mode":
            for col in target_cols:
                modes = frame[col].mode(dropna=True)
                if not modes.empty:
                    frame[col] = frame[col].fillna(modes.iloc[0])
            return frame

        if isinstance(value, dict):
            return frame.fillna(value=value)
        for col in target_cols:
            frame[col] = frame[col].fillna(value)
        return frame

    # 7. 复制列
    @staticmethod
    @atomicMg.atomic(
        "DataFrameExt",
        inputList=[],
        outputList=[atomicMg.param("df", types="Any")],
    )
    def copy_column(
        df: Any,
        source_column: str,
        target_column: str,
        position: Optional[int] = None,
    ) -> Any:
        frame = _ensure_df(df).copy()
        if source_column not in frame.columns:
            raise KeyError(f"Source column not found: {source_column}")
        series_copy = frame[source_column].copy()
        if position is not None and 0 <= int(position) <= len(frame.columns):
            if target_column in frame.columns:
                frame = frame.drop(columns=[target_column])
            frame.insert(int(position), target_column, series_copy)
        else:
            frame[target_column] = series_copy
        return frame

    # 8. DataFrame转list
    @staticmethod
    @atomicMg.atomic(
        "DataFrameExt",
        inputList=[],
        outputList=[atomicMg.param("data_list", types="List")],
    )
    def to_list(
        df: Any,
        include_header: bool = False,
        as_dicts: bool = False,
    ) -> List[Any]:
        frame = _ensure_df(df)
        if as_dicts:
            return frame.to_dict(orient="records")
        rows = frame.values.tolist()
        if include_header:
            return [list(frame.columns)] + rows
        return rows

    # 9. 列转化列表
    @staticmethod
    @atomicMg.atomic(
        "DataFrameExt",
        inputList=[],
        outputList=[atomicMg.param("column_list", types="List")],
    )
    def column_to_list(
        df: Any,
        column: str,
        drop_na: bool = False,
        unique: bool = False,
    ) -> List[Any]:
        frame = _ensure_df(df)
        if column not in frame.columns:
            raise KeyError(f"Column not found: {column}")
        series = frame[column]
        if drop_na:
            series = series.dropna()
        if unique:
            return series.drop_duplicates().tolist()
        return series.tolist()

    # 10. 去重
    @staticmethod
    @atomicMg.atomic(
        "DataFrameExt",
        inputList=[],
        outputList=[atomicMg.param("df", types="Any")],
    )
    def drop_duplicates(
        df: Any,
        subset: Optional[Union[str, List[str]]] = None,
        keep: Union[str, bool] = "first",
        reset_index: bool = True,
    ) -> Any:
        frame = _ensure_df(df).copy()
        sub = _normalize_col_list(subset) if subset else None
        keep_arg: Any = keep
        if isinstance(keep, str) and keep.strip().lower() in ("false", "none", "all"):
            keep_arg = False
        result = frame.drop_duplicates(subset=sub, keep=keep_arg)
        if reset_index:
            result = result.reset_index(drop=True)
        return result

    # 11. 排序
    @staticmethod
    @atomicMg.atomic(
        "DataFrameExt",
        inputList=[],
        outputList=[atomicMg.param("df", types="Any")],
    )
    def sort_values(
        df: Any,
        by: Union[str, List[str]],
        ascending: Union[bool, List[bool]] = True,
        na_position: str = "last",
        reset_index: bool = False,
    ) -> Any:
        frame = _ensure_df(df).copy()
        cols = _normalize_col_list(by)
        if not cols:
            raise ValueError("by cannot be empty")
        result = frame.sort_values(
            by=cols, ascending=ascending, na_position=na_position
        )
        if reset_index:
            result = result.reset_index(drop=True)
        return result

    # 12. 按列取出df
    @staticmethod
    @atomicMg.atomic(
        "DataFrameExt",
        inputList=[],
        outputList=[atomicMg.param("df", types="Any")],
    )
    def select_columns(
        df: Any,
        columns: Union[str, List[str]],
    ) -> Any:
        frame = _ensure_df(df)
        cols = _normalize_col_list(columns)
        if not cols:
            raise ValueError("columns cannot be empty")
        missing = [c for c in cols if c not in frame.columns]
        if missing:
            raise KeyError(f"Columns not found: {missing}")
        return frame[cols].copy()

    # 13–16. 分组统计辅助
    @staticmethod
    def _groupby_agg(
        df: Any,
        by: Union[str, List[str]],
        agg_func: str,
        agg_columns: Optional[Union[str, List[str]]] = None,
        as_index: bool = False,
    ) -> Any:
        frame = _ensure_df(df)
        group_cols = _normalize_col_list(by)
        if not group_cols:
            raise ValueError("by cannot be empty")
        grouped = frame.groupby(group_cols, as_index=as_index)
        target_cols = _normalize_col_list(agg_columns) if agg_columns else None
        if target_cols:
            grouped = grouped[target_cols]
        if agg_func == "mean":
            return grouped.mean(numeric_only=True)
        if agg_func == "sum":
            return grouped.sum(numeric_only=True)
        if agg_func == "max":
            return grouped.max(numeric_only=False if target_cols else True)
        if agg_func == "min":
            return grouped.min(numeric_only=False if target_cols else True)
        raise ValueError(f"Unsupported aggregation: {agg_func}")

    # 13. 统计分组平均值
    @staticmethod
    @atomicMg.atomic(
        "DataFrameExt",
        inputList=[],
        outputList=[atomicMg.param("df", types="Any")],
    )
    def groupby_mean(
        df: Any,
        by: Union[str, List[str]],
        agg_columns: Optional[Union[str, List[str]]] = None,
        as_index: bool = False,
    ) -> Any:
        return DataFrameExt._groupby_agg(df, by, "mean", agg_columns, as_index)

    # 14. 统计分组求和
    @staticmethod
    @atomicMg.atomic(
        "DataFrameExt",
        inputList=[],
        outputList=[atomicMg.param("df", types="Any")],
    )
    def groupby_sum(
        df: Any,
        by: Union[str, List[str]],
        agg_columns: Optional[Union[str, List[str]]] = None,
        as_index: bool = False,
    ) -> Any:
        return DataFrameExt._groupby_agg(df, by, "sum", agg_columns, as_index)

    # 15. 统计分组最大值
    @staticmethod
    @atomicMg.atomic(
        "DataFrameExt",
        inputList=[],
        outputList=[atomicMg.param("df", types="Any")],
    )
    def groupby_max(
        df: Any,
        by: Union[str, List[str]],
        agg_columns: Optional[Union[str, List[str]]] = None,
        as_index: bool = False,
    ) -> Any:
        return DataFrameExt._groupby_agg(df, by, "max", agg_columns, as_index)

    # 16. 统计分组最小值
    @staticmethod
    @atomicMg.atomic(
        "DataFrameExt",
        inputList=[],
        outputList=[atomicMg.param("df", types="Any")],
    )
    def groupby_min(
        df: Any,
        by: Union[str, List[str]],
        agg_columns: Optional[Union[str, List[str]]] = None,
        as_index: bool = False,
    ) -> Any:
        return DataFrameExt._groupby_agg(df, by, "min", agg_columns, as_index)

    # 17. concat(合并)
    @staticmethod
    @atomicMg.atomic(
        "DataFrameExt",
        inputList=[],
        outputList=[atomicMg.param("df", types="Any")],
    )
    def concat_dataframes(
        dataframes: List[Any],
        axis: int = 0,
        join: str = "outer",
        ignore_index: bool = True,
    ) -> Any:
        pd = _require_pandas()
        if not dataframes:
            return pd.DataFrame()
        frames = [_ensure_df(item) for item in dataframes]
        return pd.concat(frames, axis=int(axis), join=join, ignore_index=ignore_index)

    # 18. df列转时间格式
    @staticmethod
    @atomicMg.atomic(
        "DataFrameExt",
        inputList=[],
        outputList=[atomicMg.param("df", types="Any")],
    )
    def to_datetime(
        df: Any,
        columns: Union[str, List[str]],
        input_format: Optional[str] = None,
        output_format: Optional[str] = None,
        errors: str = "coerce",
    ) -> Any:
        pd = _require_pandas()
        frame = _ensure_df(df).copy()
        cols = _normalize_col_list(columns)
        if not cols:
            raise ValueError("columns cannot be empty")
        for col in cols:
            if col not in frame.columns:
                raise KeyError(f"Column not found: {col}")
            dt_series = pd.to_datetime(
                frame[col], format=input_format or None, errors=errors
            )
            if output_format:
                frame[col] = dt_series.dt.strftime(output_format)
            else:
                frame[col] = dt_series
        return frame

    # 19. apply(批量函数处理)
    @staticmethod
    @atomicMg.atomic(
        "DataFrameExt",
        inputList=[],
        outputList=[atomicMg.param("df", types="Any")],
    )
    def apply_func(
        df: Any,
        transform_func: Union[Callable[..., Any], str],
        column: str = "",
        target_column: str = "",
        axis: int = 0,
    ) -> Any:
        frame = _ensure_df(df).copy()
        fn = _compile_apply_callable(transform_func)
        if column:
            if column not in frame.columns:
                raise KeyError(f"Column not found: {column}")
            dest = target_column or column
            frame[dest] = frame[column].apply(fn)
            return frame
        if target_column:
            frame[target_column] = frame.apply(fn, axis=int(axis))
            return frame
        return frame.apply(fn, axis=int(axis))

    # 20. df表格过滤(单条件)
    @staticmethod
    @atomicMg.atomic(
        "DataFrameExt",
        inputList=[],
        outputList=[atomicMg.param("df", types="Any")],
    )
    def filter_single(
        df: Any,
        column: str,
        operator: str = "==",
        value: Any = None,
        reset_index: bool = True,
    ) -> Any:
        frame = _ensure_df(df)
        mask = _build_condition_mask(frame, column, operator, value)
        result = frame.loc[mask].copy()
        if reset_index:
            result = result.reset_index(drop=True)
        return result

    # 21. df表格过滤(多条件)
    @staticmethod
    @atomicMg.atomic(
        "DataFrameExt",
        inputList=[],
        outputList=[atomicMg.param("df", types="Any")],
    )
    def filter_multi(
        df: Any,
        conditions: Optional[Union[List[Dict[str, Any]], str]] = None,
        logic: str = "and",
        query_expr: str = "",
        reset_index: bool = True,
    ) -> Any:
        pd = _require_pandas()
        frame = _ensure_df(df)
        if query_expr:
            result = frame.query(query_expr).copy()
            return result.reset_index(drop=True) if reset_index else result

        if isinstance(conditions, str):
            conditions = json.loads(conditions)
        if not conditions:
            return frame.copy()

        combine_or = str(logic or "and").strip().lower() in ("or", "|", "any", "或")
        combined_mask = pd.Series(
            [False] * len(frame) if combine_or else [True] * len(frame),
            index=frame.index,
        )
        for cond in conditions:
            col = cond["column"]
            op = cond.get("operator", "==")
            val = cond.get("value")
            m = _build_condition_mask(frame, col, op, val)
            combined_mask = (combined_mask | m) if combine_or else (combined_mask & m)

        result = frame.loc[combined_mask].copy()
        if reset_index:
            result = result.reset_index(drop=True)
        return result

    # 22. 读取Excel
    @staticmethod
    @atomicMg.atomic(
        "DataFrameExt",
        inputList=[],
        outputList=[atomicMg.param("df", types="Any")],
    )
    def read_excel(
        file_path: str,
        sheet_name: Union[str, int] = 0,
        header: Optional[int] = 0,
        usecols: Optional[Union[str, List[Any]]] = None,
        nrows: Optional[int] = None,
    ) -> Any:
        pd = _require_pandas()
        if not os.path.exists(file_path):
            raise FileNotFoundError(f"Excel file not found: {file_path}")
        return pd.read_excel(
            file_path,
            sheet_name=sheet_name,
            header=header,
            usecols=usecols,
            nrows=nrows,
        )

    # 23. 读取CSV
    @staticmethod
    @atomicMg.atomic(
        "DataFrameExt",
        inputList=[],
        outputList=[atomicMg.param("df", types="Any")],
    )
    def read_csv(
        file_path: str,
        sep: str = ",",
        encoding: str = "auto",
        header: Optional[Union[int, str]] = "infer",
        nrows: Optional[int] = None,
    ) -> Any:
        pd = _require_pandas()
        if not os.path.exists(file_path):
            raise FileNotFoundError(f"CSV file not found: {file_path}")
        if encoding and encoding.lower() != "auto":
            return pd.read_csv(
                file_path, sep=sep, encoding=encoding, header=header, nrows=nrows
            )
        last_err: Optional[Exception] = None
        for enc in ("utf-8-sig", "utf-8", "gbk", "gb18030", "latin1"):
            try:
                return pd.read_csv(
                    file_path, sep=sep, encoding=enc, header=header, nrows=nrows
                )
            except UnicodeDecodeError as exc:
                last_err = exc
        raise last_err or RuntimeError(f"Failed to decode CSV file: {file_path}")

    # 24. merge(拼接)
    @staticmethod
    @atomicMg.atomic(
        "DataFrameExt",
        inputList=[],
        outputList=[atomicMg.param("df", types="Any")],
    )
    def merge_dataframes(
        left_df: Any,
        right_df: Any,
        how: str = "inner",
        on: Optional[Union[str, List[str]]] = None,
        left_on: Optional[Union[str, List[str]]] = None,
        right_on: Optional[Union[str, List[str]]] = None,
        suffixes: Tuple[str, str] = ("_x", "_y"),
    ) -> Any:
        pd = _require_pandas()
        left = _ensure_df(left_df)
        right = _ensure_df(right_df)
        kwargs: Dict[str, Any] = {"how": how, "suffixes": tuple(suffixes)}
        if on:
            kwargs["on"] = _normalize_col_list(on)
        else:
            if left_on:
                kwargs["left_on"] = _normalize_col_list(left_on)
            if right_on:
                kwargs["right_on"] = _normalize_col_list(right_on)
        return pd.merge(left, right, **kwargs)

    # 25. 数据库读取
    @staticmethod
    @atomicMg.atomic(
        "DataFrameExt",
        inputList=[],
        outputList=[atomicMg.param("df", types="Any")],
    )
    def read_database(
        connection: Any,
        sql: str,
        params: Optional[Any] = None,
    ) -> Any:
        pd = _require_pandas()
        conn, should_close = _open_db_connection(connection)
        try:
            query = sql.strip()
            if not re.match(r"^(select|with|pragma|show|explain)\b", query, re.IGNORECASE):
                query = f"SELECT * FROM {_quote_ident(query)}"
            return pd.read_sql_query(query, conn, params=params)
        finally:
            if should_close:
                conn.close()

    # 26. 批量插入数据库
    @staticmethod
    @atomicMg.atomic(
        "DataFrameExt",
        inputList=[],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def batch_insert_database(
        df: Any,
        connection: Any,
        table_name: str,
        if_exists: str = "append",
        chunksize: int = 500,
    ) -> Dict[str, Any]:
        frame = _ensure_df(df)
        if not table_name or not str(table_name).strip():
            raise ValueError("table_name cannot be empty")
        conn, should_close = _open_db_connection(connection)
        try:
            frame.to_sql(
                name=table_name,
                con=conn,
                if_exists=if_exists,
                index=False,
                chunksize=int(chunksize) if chunksize and int(chunksize) > 0 else None,
            )
            if hasattr(conn, "commit"):
                conn.commit()
            return {
                "table_name": table_name,
                "inserted_rows": int(len(frame)),
                "if_exists": if_exists,
            }
        finally:
            if should_close:
                conn.close()

    # 27. 更新数据库
    @staticmethod
    @atomicMg.atomic(
        "DataFrameExt",
        inputList=[],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def update_database(
        df: Any,
        connection: Any,
        table_name: str,
        key_columns: Union[str, List[str]],
        update_columns: Optional[Union[str, List[str]]] = None,
        upsert: bool = False,
    ) -> Dict[str, Any]:
        frame = _ensure_df(df)
        keys = _normalize_col_list(key_columns)
        if not keys:
            raise ValueError("key_columns cannot be empty")
        upd_cols = (
            _normalize_col_list(update_columns)
            if update_columns
            else [c for c in frame.columns if c not in keys]
        )
        if not upd_cols:
            raise ValueError("update_columns cannot be empty")

        conn, should_close = _open_db_connection(connection)
        try:
            ph = _detect_placeholder(conn)
            q_table = _quote_ident(table_name)
            set_clause = ", ".join(f"{_quote_ident(c)} = {ph}" for c in upd_cols)
            where_clause = " AND ".join(f"{_quote_ident(k)} = {ph}" for k in keys)
            update_sql = f"UPDATE {q_table} SET {set_clause} WHERE {where_clause}"

            all_cols = list(frame.columns)
            insert_sql = (
                f"INSERT INTO {q_table} ({', '.join(_quote_ident(c) for c in all_cols)}) "
                f"VALUES ({', '.join(ph for _ in all_cols)})"
            )

            cursor = conn.cursor()
            updated_rows = 0
            inserted_rows = 0
            for _, row in frame.iterrows():
                params = [row[c] for c in upd_cols] + [row[k] for k in keys]
                cursor.execute(update_sql, params)
                affected = cursor.rowcount if cursor.rowcount and cursor.rowcount > 0 else 0
                if affected > 0:
                    updated_rows += affected
                elif upsert:
                    cursor.execute(insert_sql, [row[c] for c in all_cols])
                    inserted_rows += 1
            if hasattr(conn, "commit"):
                conn.commit()
            return {
                "table_name": table_name,
                "updated_rows": int(updated_rows),
                "inserted_rows": int(inserted_rows),
                "total_processed": int(len(frame)),
            }
        finally:
            if should_close:
                conn.close()

    # 28. 修改df列类型
    @staticmethod
    @atomicMg.atomic(
        "DataFrameExt",
        inputList=[],
        outputList=[atomicMg.param("df", types="Any")],
    )
    def change_column_type(
        df: Any,
        columns: Union[str, List[str], Dict[str, str]],
        target_type: str = "",
        errors: str = "raise",
    ) -> Any:
        pd = _require_pandas()
        frame = _ensure_df(df).copy()

        type_map: Dict[str, str] = {}
        if isinstance(columns, dict):
            type_map = {str(k): str(v) for k, v in columns.items()}
        elif isinstance(columns, str) and columns.strip().startswith("{"):
            type_map = json.loads(columns)
        else:
            for col in _normalize_col_list(columns):
                type_map[col] = target_type

        if not type_map:
            raise ValueError("Provide columns and target_type (or a {col: dtype} dict).")

        for col, dtype_name in type_map.items():
            if col not in frame.columns:
                raise KeyError(f"Column not found: {col}")
            dt = str(dtype_name).strip().lower()
            if dt in ("int", "int64", "integer"):
                if errors == "coerce":
                    frame[col] = pd.to_numeric(frame[col], errors="coerce").astype("Int64")
                else:
                    frame[col] = frame[col].astype("int64")
            elif dt in ("float", "float64", "number"):
                if errors == "coerce":
                    frame[col] = pd.to_numeric(frame[col], errors="coerce")
                else:
                    frame[col] = frame[col].astype("float64")
            elif dt in ("str", "string", "object"):
                frame[col] = frame[col].astype(str)
            elif dt in ("bool", "boolean"):
                frame[col] = frame[col].astype(bool)
            elif dt in ("datetime", "date", "timestamp"):
                frame[col] = pd.to_datetime(frame[col], errors=errors)
            elif dt == "category":
                frame[col] = frame[col].astype("category")
            else:
                frame[col] = frame[col].astype(dtype_name)
        return frame

    # 29. 获取df列名
    @staticmethod
    @atomicMg.atomic(
        "DataFrameExt",
        inputList=[],
        outputList=[atomicMg.param("columns", types="List")],
    )
    def get_columns(df: Any) -> List[str]:
        frame = _ensure_df(df)
        return [str(c) for c in frame.columns.tolist()]

    # 30. 获取df信息
    @staticmethod
    @atomicMg.atomic(
        "DataFrameExt",
        inputList=[],
        outputList=[atomicMg.param("info", types="Dict")],
    )
    def get_info(df: Any, preview_rows: int = 5) -> Dict[str, Any]:
        frame = _ensure_df(df)
        rows, cols = frame.shape
        return {
            "rows": int(rows),
            "cols": int(cols),
            "shape": [int(rows), int(cols)],
            "columns": [str(c) for c in frame.columns.tolist()],
            "dtypes": {str(k): str(v) for k, v in frame.dtypes.items()},
            "non_null_counts": {str(k): int(v) for k, v in frame.notna().sum().items()},
            "null_counts": {str(k): int(v) for k, v in frame.isna().sum().items()},
            "memory_usage_bytes": int(frame.memory_usage(deep=True).sum()),
            "head": frame.head(int(preview_rows)).to_dict(orient="records"),
        }

    # 31. 导出excel
    @staticmethod
    @atomicMg.atomic(
        "DataFrameExt",
        inputList=[],
        outputList=[atomicMg.param("output_path", types="Str")],
    )
    def export_excel(
        df: Any,
        output_path: str,
        sheet_name: str = "Sheet1",
        index: bool = False,
    ) -> str:
        frame = _ensure_df(df)
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        frame.to_excel(str(out), sheet_name=sheet_name, index=index)
        return str(out)

    # 32. 导出html
    @staticmethod
    @atomicMg.atomic(
        "DataFrameExt",
        inputList=[],
        outputList=[atomicMg.param("html_result", types="Str")],
    )
    def export_html(
        df: Any,
        output_path: str = "",
        index: bool = False,
        border: int = 1,
        classes: Optional[str] = None,
    ) -> str:
        frame = _ensure_df(df)
        html_str = frame.to_html(index=index, border=border, classes=classes)
        if output_path:
            out = Path(output_path)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(html_str, encoding="utf-8")
            return str(out)
        return html_str

    # 33. 导出csv
    @staticmethod
    @atomicMg.atomic(
        "DataFrameExt",
        inputList=[],
        outputList=[atomicMg.param("output_path", types="Str")],
    )
    def export_csv(
        df: Any,
        output_path: str,
        sep: str = ",",
        encoding: str = "utf-8-sig",
        index: bool = False,
    ) -> str:
        frame = _ensure_df(df)
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        frame.to_csv(str(out), sep=sep, encoding=encoding, index=index)
        return str(out)
