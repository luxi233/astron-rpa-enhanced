"""In-memory 2D DataTable / DataFrame analytics engine for AstronRPA.

Provides zero-dependency, JSON-serializable tabular data operations
(filter, sort, deduplicate, missing-value fill, computed columns, group
aggregation, pivot table, inner/left join, CSV & Markdown I/O) bridging
Excel, CSV, WPS Online, Feishu Bitable, and DingTalk Sheets.
"""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta, AtomicLevel, AtomicOption
from astronverse.actionlib.atomic import atomicMg


def _col_index(table: dict[str, Any], column: str) -> int:
    cols = list(table.get("columns") or [])
    if column not in cols:
        raise KeyError(f"Column '{column}' not found in table columns {cols}.")
    return cols.index(column)


def _to_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    if isinstance(val, bool):
        return float(int(val))
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _is_empty(val: Any) -> bool:
    return val is None or (isinstance(val, str) and val.strip() == "")


def _normalize_row(row: list[Any], width: int) -> list[Any]:
    if len(row) == width:
        return list(row)
    if len(row) < width:
        return list(row) + [None] * (width - len(row))
    return list(row[:width])


def _aggregate(values: list[Any], agg_func: str) -> Any:
    fn = agg_func.strip().lower()
    if fn == "count":
        return len(values)
    nums = [n for n in (_to_float(v) for v in values) if n is not None]
    if not nums:
        return 0.0 if fn in {"sum", "avg", "mean"} else None
    if fn == "sum":
        return round(sum(nums), 6)
    if fn in {"avg", "mean"}:
        return round(sum(nums) / len(nums), 6)
    if fn == "min":
        return min(nums)
    if fn == "max":
        return max(nums)
    raise ValueError(f"Unsupported aggregation function: '{agg_func}'.")


class DataTableOps:
    """In-memory 2D tabular processing atomics (``{"columns": [...], "rows": [[...]]}``)."""

    @staticmethod
    @atomicMg.atomic(
        "DataTableOps",
        inputList=[
            atomicMg.param("columns", types="List"),
            atomicMg.param("rows", types="List", required=False),
        ],
        outputList=[atomicMg.param("table", types="Dict")],
    )
    def create_table(columns: list[str], rows: list[list[Any]] | None = None) -> dict[str, Any]:
        """Create a normalized in-memory 2D table from header names and row lists."""
        cols = [str(c) for c in columns]
        width = len(cols)
        norm_rows = [_normalize_row(list(r), width) for r in (rows or [])]
        return {"columns": cols, "rows": norm_rows}

    @staticmethod
    @atomicMg.atomic(
        "DataTableOps",
        inputList=[
            atomicMg.param("records", types="List"),
            atomicMg.param("columns", types="List", required=False),
        ],
        outputList=[atomicMg.param("table", types="Dict")],
    )
    def from_records(records: list[dict[str, Any]], columns: list[str] | None = None) -> dict[str, Any]:
        """Convert a list of record dicts (e.g. from Bitable/JSON) into a 2D table."""
        if columns:
            cols = [str(c) for c in columns]
        else:
            seen: list[str] = []
            for rec in records:
                for k in rec:
                    sk = str(k)
                    if sk not in seen:
                        seen.append(sk)
            cols = seen
        rows = [[rec.get(c) for c in cols] for rec in records]
        return {"columns": cols, "rows": rows}

    @staticmethod
    @atomicMg.atomic(
        "DataTableOps",
        inputList=[atomicMg.param("table", types="Dict")],
        outputList=[atomicMg.param("records", types="List")],
    )
    def to_records(table: dict[str, Any]) -> list[dict[str, Any]]:
        """Convert a 2D table into a list of column-keyed dicts."""
        cols = list(table.get("columns") or [])
        return [dict(zip(cols, _normalize_row(r, len(cols)), strict=False)) for r in (table.get("rows") or [])]

    @staticmethod
    @atomicMg.atomic(
        "DataTableOps",
        inputList=[
            atomicMg.param("table", types="Dict"),
            atomicMg.param("column", types="Str"),
            atomicMg.param(
                "operator",
                types="Str",
                formType=AtomicFormTypeMeta(AtomicFormType.SELECT.value),
                options=[
                    AtomicOption(label="等于 (==)", value="=="),
                    AtomicOption(label="不等于 (!=)", value="!="),
                    AtomicOption(label="大于 (>)", value=">"),
                    AtomicOption(label="大于等于 (>=)", value=">="),
                    AtomicOption(label="小于 (<)", value="<"),
                    AtomicOption(label="小于等于 (<=)", value="<="),
                    AtomicOption(label="包含 (contains)", value="contains"),
                    AtomicOption(label="为空 (is_empty)", value="is_empty"),
                    AtomicOption(label="非空 (not_empty)", value="not_empty"),
                ],
            ),
            atomicMg.param("value", types="Any", required=False),
        ],
        outputList=[atomicMg.param("filtered_table", types="Dict")],
    )
    def filter_rows(
        table: dict[str, Any],
        column: str,
        operator: str,
        value: Any = None,
    ) -> dict[str, Any]:
        """Filter rows by comparison or text predicate (==, !=, >, >=, <, <=, contains, is_empty, not_empty)."""
        idx = _col_index(table, column)
        op = operator.strip().lower()
        out_rows: list[list[Any]] = []
        for row in table.get("rows") or []:
            cell = row[idx] if idx < len(row) else None
            keep = False
            if op == "==":
                keep = cell == value or (
                    _to_float(cell) is not None and _to_float(value) is not None and _to_float(cell) == _to_float(value)
                )
            elif op == "!=":
                keep = cell != value
            elif op in {">", ">=", "<", "<="}:
                lc, rv = _to_float(cell), _to_float(value)
                if lc is not None and rv is not None:
                    if op == ">":
                        keep = lc > rv
                    elif op == ">=":
                        keep = lc >= rv
                    elif op == "<":
                        keep = lc < rv
                    else:
                        keep = lc <= rv
            elif op == "contains":
                keep = str(value or "") in str(cell or "")
            elif op == "startswith":
                keep = str(cell or "").startswith(str(value or ""))
            elif op == "is_empty":
                keep = _is_empty(cell)
            elif op == "not_empty":
                keep = not _is_empty(cell)
            else:
                raise ValueError(f"Unsupported filter operator: '{operator}'.")
            if keep:
                out_rows.append(list(row))
        return {"columns": list(table["columns"]), "rows": out_rows}

    @staticmethod
    @atomicMg.atomic(
        "DataTableOps",
        inputList=[
            atomicMg.param("table", types="Dict"),
            atomicMg.param("column", types="Str"),
            atomicMg.param(
                "descending", types="Bool", required=False, formType=AtomicFormTypeMeta(AtomicFormType.SWITCH.value)
            ),
        ],
        outputList=[atomicMg.param("sorted_table", types="Dict")],
    )
    def sort_rows(
        table: dict[str, Any],
        column: str,
        descending: bool = False,
    ) -> dict[str, Any]:
        """Sort table rows by one column (numeric-aware with empty values last)."""
        idx = _col_index(table, column)

        def _sort_key(row: list[Any]) -> tuple[int, float, str]:
            val = row[idx] if idx < len(row) else None
            if _is_empty(val):
                return (1, 0.0, "")
            num = _to_float(val)
            if num is not None:
                return (0, -num if descending else num, "")
            return (0, 0.0, str(val))

        rows = [list(r) for r in (table.get("rows") or [])]
        non_empty = [r for r in rows if not _is_empty(r[idx] if idx < len(r) else None)]
        empty = [r for r in rows if _is_empty(r[idx] if idx < len(r) else None)]
        all_numeric = all(_to_float(r[idx]) is not None for r in non_empty)
        if all_numeric:
            non_empty.sort(key=lambda r: float(_to_float(r[idx]) or 0.0), reverse=descending)
        else:
            non_empty.sort(key=lambda r: str(r[idx]), reverse=descending)
        return {"columns": list(table["columns"]), "rows": non_empty + empty}

    @staticmethod
    @atomicMg.atomic(
        "DataTableOps",
        inputList=[
            atomicMg.param("table", types="Dict"),
            atomicMg.param("subset_columns", types="List", required=False),
            atomicMg.param(
                "keep",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SELECT.value),
                options=[
                    AtomicOption(label="保留首条 (first)", value="first"),
                    AtomicOption(label="保留末条 (last)", value="last"),
                ],
            ),
        ],
        outputList=[atomicMg.param("deduped_table", types="Dict")],
    )
    def deduplicate_rows(
        table: dict[str, Any],
        subset_columns: list[str] | None = None,
        keep: str = "first",
    ) -> dict[str, Any]:
        """Remove duplicate rows based on all columns or ``subset_columns`` (keep='first'|'last')."""
        cols = list(table.get("columns") or [])
        indices = [_col_index(table, c) for c in subset_columns] if subset_columns else list(range(len(cols)))
        rows = [list(r) for r in (table.get("rows") or [])]
        mode = keep.strip().lower()
        if mode == "last":
            rows.reverse()
        seen: set[tuple[Any, ...]] = set()
        kept: list[list[Any]] = []
        for row in rows:
            key = tuple(row[i] if i < len(row) else None for i in indices)
            if key not in seen:
                seen.add(key)
                kept.append(row)
        if mode == "last":
            kept.reverse()
        return {"columns": cols, "rows": kept}

    @staticmethod
    @atomicMg.atomic(
        "DataTableOps",
        inputList=[
            atomicMg.param("table", types="Dict"),
            atomicMg.param("column", types="Str"),
            atomicMg.param(
                "strategy",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SELECT.value),
                options=[
                    AtomicOption(label="常量填充 (constant)", value="constant"),
                    AtomicOption(label="前向填充 (ffill)", value="ffill"),
                    AtomicOption(label="均值填充 (mean)", value="mean"),
                    AtomicOption(label="删除缺失行 (drop)", value="drop"),
                ],
            ),
            atomicMg.param("fill_value", types="Any", required=False),
        ],
        outputList=[atomicMg.param("cleaned_table", types="Dict")],
    )
    def fill_missing(
        table: dict[str, Any],
        column: str,
        strategy: str = "constant",
        fill_value: Any = "",
    ) -> dict[str, Any]:
        """Handle missing/empty cells in a column (strategy='constant'|'ffill'|'mean'|'drop')."""
        idx = _col_index(table, column)
        strat = strategy.strip().lower()
        rows = [list(r) for r in (table.get("rows") or [])]
        if strat == "drop":
            rows = [r for r in rows if not _is_empty(r[idx] if idx < len(r) else None)]
            return {"columns": list(table["columns"]), "rows": rows}

        computed_fill = fill_value
        if strat == "mean":
            nums = [n for n in (_to_float(r[idx]) for r in rows) if n is not None]
            computed_fill = round(sum(nums) / len(nums), 6) if nums else 0.0

        last_valid: Any = fill_value
        for row in rows:
            if _is_empty(row[idx]):
                row[idx] = last_valid if strat == "ffill" else computed_fill
            else:
                last_valid = row[idx]
        return {"columns": list(table["columns"]), "rows": rows}

    @staticmethod
    @atomicMg.atomic(
        "DataTableOps",
        inputList=[
            atomicMg.param("table", types="Dict"),
            atomicMg.param("target_column", types="Str"),
            atomicMg.param("left_column", types="Str"),
            atomicMg.param(
                "operator",
                types="Str",
                formType=AtomicFormTypeMeta(AtomicFormType.SELECT.value),
                options=[
                    AtomicOption(label="加 (+)", value="+"),
                    AtomicOption(label="减 (-)", value="-"),
                    AtomicOption(label="乘 (*)", value="*"),
                    AtomicOption(label="除 (/)", value="/"),
                    AtomicOption(label="拼接 (concat)", value="concat"),
                ],
            ),
            atomicMg.param("right", types="Any"),
        ],
        outputList=[atomicMg.param("updated_table", types="Dict")],
    )
    def compute_column(
        table: dict[str, Any],
        target_column: str,
        left_column: str,
        operator: str,
        right: Any,
    ) -> dict[str, Any]:
        """Add or update a derived column using arithmetic (+, -, *, /) or string concat."""
        cols = list(table.get("columns") or [])
        left_idx = _col_index(table, left_column)
        right_is_col = isinstance(right, str) and right in cols
        right_idx = cols.index(right) if right_is_col else -1
        op = operator.strip().lower()

        if target_column in cols:
            target_idx = cols.index(target_column)
            append_new = False
        else:
            cols.append(target_column)
            target_idx = len(cols) - 1
            append_new = True

        new_rows: list[list[Any]] = []
        for raw_row in table.get("rows") or []:
            row = list(raw_row)
            lv = row[left_idx]
            rv = row[right_idx] if right_is_col else right
            if op == "concat":
                res: Any = f"{'' if lv is None else lv}{'' if rv is None else rv}"
            else:
                ln, rn = _to_float(lv), _to_float(rv)
                if ln is None or rn is None:
                    res = None
                elif op == "+":
                    res = round(ln + rn, 6)
                elif op == "-":
                    res = round(ln - rn, 6)
                elif op == "*":
                    res = round(ln * rn, 6)
                elif op == "/":
                    res = round(ln / rn, 6) if rn != 0 else None
                else:
                    raise ValueError(f"Unsupported column operator: '{operator}'.")
            if append_new:
                row.append(res)
            else:
                row[target_idx] = res
            new_rows.append(row)
        return {"columns": cols, "rows": new_rows}

    @staticmethod
    @atomicMg.atomic(
        "DataTableOps",
        inputList=[
            atomicMg.param("table", types="Dict"),
            atomicMg.param("group_by", types="Str"),
            atomicMg.param("agg_column", types="Str"),
            atomicMg.param(
                "agg_func",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SELECT.value),
                options=[
                    AtomicOption(label="求和 (sum)", value="sum"),
                    AtomicOption(label="平均值 (avg)", value="avg"),
                    AtomicOption(label="最小值 (min)", value="min"),
                    AtomicOption(label="最大值 (max)", value="max"),
                    AtomicOption(label="计数 (count)", value="count"),
                ],
            ),
        ],
        outputList=[atomicMg.param("summary_table", types="Dict")],
    )
    def group_aggregate(
        table: dict[str, Any],
        group_by: str,
        agg_column: str,
        agg_func: str = "sum",
    ) -> dict[str, Any]:
        """Group rows by ``group_by`` and aggregate ``agg_column`` (sum, avg, min, max, count)."""
        g_idx = _col_index(table, group_by)
        v_idx = _col_index(table, agg_column)
        buckets: dict[Any, list[Any]] = {}
        for row in table.get("rows") or []:
            buckets.setdefault(row[g_idx], []).append(row[v_idx])
        out_col = f"{agg_column}_{agg_func.lower()}"
        out_rows = [[g_key, _aggregate(vals, agg_func)] for g_key, vals in buckets.items()]
        return {"columns": [group_by, out_col], "rows": out_rows}

    @staticmethod
    @atomicMg.atomic(
        "DataTableOps",
        inputList=[
            atomicMg.param("table", types="Dict"),
            atomicMg.param("index_col", types="Str"),
            atomicMg.param("columns_col", types="Str"),
            atomicMg.param("values_col", types="Str"),
            atomicMg.param(
                "agg_func",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SELECT.value),
                options=[
                    AtomicOption(label="求和 (sum)", value="sum"),
                    AtomicOption(label="平均值 (avg)", value="avg"),
                    AtomicOption(label="最小值 (min)", value="min"),
                    AtomicOption(label="最大值 (max)", value="max"),
                    AtomicOption(label="计数 (count)", value="count"),
                ],
            ),
        ],
        outputList=[atomicMg.param("pivot", types="Dict")],
    )
    def pivot_table(
        table: dict[str, Any],
        index_col: str,
        columns_col: str,
        values_col: str,
        agg_func: str = "sum",
    ) -> dict[str, Any]:
        """Generate a cross-tabulated pivot table from long-format rows."""
        i_idx = _col_index(table, index_col)
        c_idx = _col_index(table, columns_col)
        v_idx = _col_index(table, values_col)

        row_keys: list[Any] = []
        col_keys: list[Any] = []
        cells: dict[tuple[Any, Any], list[Any]] = {}
        for row in table.get("rows") or []:
            rk, ck, val = row[i_idx], row[c_idx], row[v_idx]
            if rk not in row_keys:
                row_keys.append(rk)
            if ck not in col_keys:
                col_keys.append(ck)
            cells.setdefault((rk, ck), []).append(val)

        out_cols = [index_col] + [str(c) for c in col_keys]
        out_rows: list[list[Any]] = []
        for rk in row_keys:
            r_vals = [rk]
            for ck in col_keys:
                bucket = cells.get((rk, ck), [])
                r_vals.append(_aggregate(bucket, agg_func) if bucket else 0)
            out_rows.append(r_vals)
        return {"columns": out_cols, "rows": out_rows}

    @staticmethod
    @atomicMg.atomic(
        "DataTableOps",
        inputList=[
            atomicMg.param("left_table", types="Dict"),
            atomicMg.param("right_table", types="Dict"),
            atomicMg.param("on_column", types="Str"),
            atomicMg.param(
                "how",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SELECT.value),
                options=[
                    AtomicOption(label="内连接 (inner)", value="inner"),
                    AtomicOption(label="左连接 (left)", value="left"),
                ],
            ),
        ],
        outputList=[atomicMg.param("joined_table", types="Dict")],
    )
    def join_tables(
        left_table: dict[str, Any],
        right_table: dict[str, Any],
        on_column: str,
        how: str = "inner",
    ) -> dict[str, Any]:
        """Join two 2D tables on a shared key column (how='inner'|'left')."""
        l_cols = list(left_table.get("columns") or [])
        r_cols = list(right_table.get("columns") or [])
        l_idx = _col_index(left_table, on_column)
        r_idx = _col_index(right_table, on_column)

        r_extra_indices = [i for i, c in enumerate(r_cols) if i != r_idx]
        r_extra_names = [f"{r_cols[i]}_right" if r_cols[i] in l_cols else r_cols[i] for i in r_extra_indices]
        out_cols = l_cols + r_extra_names

        right_index: dict[Any, list[list[Any]]] = {}
        for rrow in right_table.get("rows") or []:
            right_index.setdefault(rrow[r_idx], []).append([rrow[i] for i in r_extra_indices])

        mode = how.strip().lower()
        out_rows: list[list[Any]] = []
        for lrow in left_table.get("rows") or []:
            matches = right_index.get(lrow[l_idx], [])
            if matches:
                for m in matches:
                    out_rows.append(list(lrow) + list(m))
            elif mode == "left":
                out_rows.append(list(lrow) + [None] * len(r_extra_indices))
        return {"columns": out_cols, "rows": out_rows}

    @staticmethod
    @atomicMg.atomic(
        "DataTableOps",
        inputList=[
            atomicMg.param(
                "csv_path",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value, params={"file_type": "file"}
                ),
            ),
            atomicMg.param("encoding", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("table", types="Dict")],
    )
    def read_csv_table(csv_path: str, encoding: str = "utf-8-sig") -> dict[str, Any]:
        """Load a CSV file into a normalized 2D table."""
        with Path(csv_path).open("r", encoding=encoding, newline="") as fh:
            rows = list(csv.reader(fh))
        if not rows:
            return {"columns": [], "rows": []}
        return DataTableOps.create_table(columns=rows[0], rows=rows[1:])

    @staticmethod
    @atomicMg.atomic(
        "DataTableOps",
        inputList=[
            atomicMg.param("table", types="Dict"),
            atomicMg.param(
                "csv_path",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value, params={"file_type": "file"}
                ),
            ),
            atomicMg.param("encoding", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("output_path", types="Str")],
    )
    def write_csv_table(table: dict[str, Any], csv_path: str, encoding: str = "utf-8-sig") -> str:
        """Persist a 2D table to a CSV file."""
        target = Path(csv_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("w", encoding=encoding, newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(table.get("columns") or [])
            for row in table.get("rows") or []:
                writer.writerow(["" if c is None else c for c in row])
        return str(target.resolve())

    @staticmethod
    @atomicMg.atomic(
        "DataTableOps",
        inputList=[
            atomicMg.param("table", types="Dict"),
            atomicMg.param("max_rows", types="Int", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("markdown", types="Str")],
    )
    def to_markdown(table: dict[str, Any], max_rows: int = 50) -> str:
        """Render a 2D table as a GitHub-Flavored Markdown table for reports/IM cards."""
        cols = [str(c) for c in (table.get("columns") or [])]
        if not cols:
            return ""
        lines = [
            "| " + " | ".join(cols) + " |",
            "| " + " | ".join("---" for _ in cols) + " |",
        ]
        for row in (table.get("rows") or [])[: max(1, int(max_rows))]:
            padded = _normalize_row(list(row), len(cols))
            lines.append("| " + " | ".join("" if c is None else str(c) for c in padded) + " |")
        return "\n".join(lines)
