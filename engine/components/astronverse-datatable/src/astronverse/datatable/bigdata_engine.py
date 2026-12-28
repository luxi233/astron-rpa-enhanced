"""High-performance streaming & SQL engine for large CSV/Excel tables (DuckDB with automatic SQLite/streaming fallback)."""

from __future__ import annotations

import csv
import json
import sqlite3
from pathlib import Path
from typing import Any

from astronverse.actionlib.atomic import atomicMg


def _eval_predicate(cell: str, op: str, target: str) -> bool:
    o = op.strip().lower()
    if o in {"eq", "=="}:
        return cell == target
    if o in {"ne", "!="}:
        return cell != target
    if o == "contains":
        return target in cell
    if o == "startswith":
        return cell.startswith(target)
    try:
        a, b = float(cell), float(target)
        if o in {"gt", ">"}:
            return a > b
        if o in {"ge", ">="}:
            return a >= b
        if o in {"lt", "<"}:
            return a < b
        if o in {"le", "<="}:
            return a <= b
    except ValueError:
        return False
    return False


def _coerce_sql_val(val: Any) -> Any:
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return val
    s = str(val).strip()
    if not s:
        return ""
    try:
        return int(s)
    except ValueError:
        pass
    try:
        return float(s)
    except ValueError:
        return s


def _load_file_into_sqlite(conn: sqlite3.Connection, table_name: str, file_path: Path) -> None:
    safe_tbl = "".join(c if c.isalnum() or c == "_" else "_" for c in table_name)
    if file_path.suffix.lower() == ".csv":
        with open(file_path, encoding="utf-8-sig", newline="") as fh:
            reader = csv.reader(fh)
            headers = next(reader, [])
            if not headers:
                return
            cols = ["".join(c if c.isalnum() or c == "_" else "_" for c in h.strip()) or f"col_{i}" for i, h in enumerate(headers)]
            col_defs = ", ".join(f'"{c}"' for c in cols)
            conn.execute(f'CREATE TABLE "{safe_tbl}" ({col_defs})')
            placeholders = ", ".join("?" for _ in cols)
            batch: list[tuple[Any, ...]] = []
            for row in reader:
                padded = list(row[: len(cols)]) + [""] * max(0, len(cols) - len(row))
                batch.append(tuple(_coerce_sql_val(v) for v in padded))
                if len(batch) >= 5000:
                    conn.executemany(f'INSERT INTO "{safe_tbl}" VALUES ({placeholders})', batch)
                    batch.clear()
            if batch:
                conn.executemany(f'INSERT INTO "{safe_tbl}" VALUES ({placeholders})', batch)
    elif file_path.suffix.lower() == ".json":
        raw = json.loads(file_path.read_text(encoding="utf-8"))
        rows = raw if isinstance(raw, list) else (raw.get("rows") or [raw])
        if not rows or not isinstance(rows[0], dict):
            return
        cols = list(rows[0].keys())
        col_defs = ", ".join(f'"{c}"' for c in cols)
        conn.execute(f'CREATE TABLE "{safe_tbl}" ({col_defs})')
        placeholders = ", ".join("?" for _ in cols)
        conn.executemany(
            f'INSERT INTO "{safe_tbl}" VALUES ({placeholders})',
            [tuple(_coerce_sql_val(r.get(c)) for c in cols) for r in rows if isinstance(r, dict)],
        )
    else:
        import openpyxl

        wb = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
        try:
            ws = wb.active
            it = ws.iter_rows(values_only=True)
            headers = list(next(it, ()))
            if not headers:
                return
            cols = [str(h or f"col_{i}").strip() for i, h in enumerate(headers)]
            col_defs = ", ".join(f'"{c}"' for c in cols)
            conn.execute(f'CREATE TABLE "{safe_tbl}" ({col_defs})')
            placeholders = ", ".join("?" for _ in cols)
            batch = []
            for row in it:
                padded = list(row[: len(cols)]) + [None] * max(0, len(cols) - len(row))
                batch.append(tuple(_coerce_sql_val(v) for v in padded))
                if len(batch) >= 5000:
                    conn.executemany(f'INSERT INTO "{safe_tbl}" VALUES ({placeholders})', batch)
                    batch.clear()
            if batch:
                conn.executemany(f'INSERT INTO "{safe_tbl}" VALUES ({placeholders})', batch)
        finally:
            wb.close()
    conn.commit()


class BigDataTable:
    """O(1)-memory streaming CSV/Excel engine & SQL query runner for 100k–1M+ row tables."""

    @staticmethod
    @atomicMg.atomic(
        "BigDataTable",
        inputList=[
            atomicMg.param("input_csv", types="Str"),
            atomicMg.param("output_csv", types="Str"),
            atomicMg.param("where_column", types="Str", required=False),
            atomicMg.param("op", types="Str", required=False),
            atomicMg.param("value", types="Str", required=False),
            atomicMg.param("select_columns", types="List", required=False),
        ],
        outputList=[atomicMg.param("summary", types="Dict")],
    )
    def stream_csv_filter_transform(
        input_csv: str,
        output_csv: str,
        where_column: str = "",
        op: str = "eq",
        value: str = "",
        select_columns: list[str] | None = None,
    ) -> dict[str, Any]:
        """Filter and project a large CSV file in O(1) memory without loading it into RAM."""
        src = Path(input_csv).expanduser().resolve()
        dst = Path(output_csv).expanduser().resolve()
        if not src.is_file():
            raise FileNotFoundError(f"Input CSV not found: {src}")
        dst.parent.mkdir(parents=True, exist_ok=True)

        read_rows = 0
        written_rows = 0
        with open(src, encoding="utf-8-sig", newline="") as fin:
            reader = csv.DictReader(fin)
            src_fields = list(reader.fieldnames or [])
            out_fields = [c for c in (select_columns or src_fields) if c in src_fields]
            with open(dst, "w", encoding="utf-8-sig", newline="") as fout:
                writer = csv.DictWriter(fout, fieldnames=out_fields)
                writer.writeheader()
                for row in reader:
                    read_rows += 1
                    if where_column and not _eval_predicate(str(row.get(where_column, "")), op, str(value)):
                        continue
                    writer.writerow({k: row.get(k, "") for k in out_fields})
                    written_rows += 1
        return {
            "input_csv": str(src),
            "output_csv": str(dst),
            "read_rows": read_rows,
            "written_rows": written_rows,
            "columns": out_fields,
        }

    @staticmethod
    @atomicMg.atomic(
        "BigDataTable",
        inputList=[
            atomicMg.param("xlsx_path", types="Str"),
            atomicMg.param("output_csv", types="Str"),
            atomicMg.param("sheet_name", types="Str", required=False),
        ],
        outputList=[atomicMg.param("summary", types="Dict")],
    )
    def stream_xlsx_to_csv(
        xlsx_path: str,
        output_csv: str,
        sheet_name: str = "",
    ) -> dict[str, Any]:
        """Convert a huge Excel workbook to CSV in streaming ``read_only`` mode with minimal RAM usage."""
        import openpyxl

        src = Path(xlsx_path).expanduser().resolve()
        dst = Path(output_csv).expanduser().resolve()
        if not src.is_file():
            raise FileNotFoundError(f"Workbook not found: {src}")
        dst.parent.mkdir(parents=True, exist_ok=True)

        wb = openpyxl.load_workbook(src, read_only=True, data_only=True)
        row_count = 0
        try:
            ws = wb[sheet_name] if sheet_name and sheet_name in wb.sheetnames else wb.active
            with open(dst, "w", encoding="utf-8-sig", newline="") as fh:
                writer = csv.writer(fh)
                for row in ws.iter_rows(values_only=True):
                    writer.writerow(["" if v is None else v for v in row])
                    row_count += 1
        finally:
            wb.close()
        return {"xlsx_path": str(src), "output_csv": str(dst), "row_count": row_count}

    @staticmethod
    @atomicMg.atomic(
        "BigDataTable",
        inputList=[
            atomicMg.param("sql", types="Str"),
            atomicMg.param("tables", types="Dict"),
            atomicMg.param("output_csv", types="Str", required=False),
            atomicMg.param("max_return_rows", types="Int", required=False),
        ],
        outputList=[atomicMg.param("query_result", types="Dict")],
    )
    def sql_query_files(
        sql: str,
        tables: dict[str, str],
        output_csv: str = "",
        max_return_rows: int = 1000,
    ) -> dict[str, Any]:
        """Run SQL (JOIN/GROUP BY/SUM/ORDER BY) directly across local CSV/JSON/Excel files via DuckDB or SQLite."""
        engine = "sqlite"
        columns: list[str] = []
        rows: list[list[Any]] = []

        try:
            import duckdb

            engine = "duckdb"
            con = duckdb.connect(":memory:")
            try:
                for tname, fpath in (tables or {}).items():
                    p = Path(fpath).expanduser().resolve()
                    if not p.is_file():
                        raise FileNotFoundError(f"Table file not found: {p}")
                    safe_t = "".join(c if c.isalnum() or c == "_" else "_" for c in tname)
                    if p.suffix.lower() == ".csv":
                        con.execute(f"CREATE VIEW \"{safe_t}\" AS SELECT * FROM read_csv_auto(?)", [str(p)])
                    elif p.suffix.lower() == ".json":
                        con.execute(f"CREATE VIEW \"{safe_t}\" AS SELECT * FROM read_json_auto(?)", [str(p)])
                    else:
                        raise ImportError("Fallback to SQLite loader for xlsx")
                cur = con.execute(sql)
                columns = [d[0] for d in (cur.description or [])]
                rows = [list(r) for r in cur.fetchall()]
            finally:
                con.close()
        except ImportError:
            engine = "sqlite"
            conn = sqlite3.connect(":memory:")
            try:
                for tname, fpath in (tables or {}).items():
                    p = Path(fpath).expanduser().resolve()
                    if not p.is_file():
                        raise FileNotFoundError(f"Table file not found: {p}")
                    _load_file_into_sqlite(conn, tname, p)
                cur = conn.execute(sql)
                columns = [d[0] for d in (cur.description or [])]
                rows = [list(r) for r in cur.fetchall()]
            finally:
                conn.close()

        saved_path = ""
        if output_csv.strip():
            dst = Path(output_csv).expanduser().resolve()
            dst.parent.mkdir(parents=True, exist_ok=True)
            with open(dst, "w", encoding="utf-8-sig", newline="") as fh:
                writer = csv.writer(fh)
                if columns:
                    writer.writerow(columns)
                writer.writerows(rows)
            saved_path = str(dst)

        limit = max(1, int(max_return_rows))
        return {
            "engine": engine,
            "columns": columns,
            "row_count": len(rows),
            "rows": rows[:limit],
            "truncated": len(rows) > limit,
            "output_csv": saved_path,
        }

    @staticmethod
    @atomicMg.atomic(
        "BigDataTable",
        inputList=[
            atomicMg.param("input_csv", types="Str"),
            atomicMg.param("output_csv", types="Str"),
            atomicMg.param("key_columns", types="List"),
        ],
        outputList=[atomicMg.param("dedup_summary", types="Dict")],
    )
    def deduplicate_large_csv(
        input_csv: str,
        output_csv: str,
        key_columns: list[str],
    ) -> dict[str, Any]:
        """Stream-deduplicate a large CSV file on one or more key columns."""
        src = Path(input_csv).expanduser().resolve()
        dst = Path(output_csv).expanduser().resolve()
        if not src.is_file():
            raise FileNotFoundError(f"Input CSV not found: {src}")
        dst.parent.mkdir(parents=True, exist_ok=True)

        seen: set[tuple[str, ...]] = set()
        total = 0
        kept = 0
        with open(src, encoding="utf-8-sig", newline="") as fin:
            reader = csv.DictReader(fin)
            fields = list(reader.fieldnames or [])
            with open(dst, "w", encoding="utf-8-sig", newline="") as fout:
                writer = csv.DictWriter(fout, fieldnames=fields)
                writer.writeheader()
                for row in reader:
                    total += 1
                    key = tuple(str(row.get(c, "")) for c in key_columns)
                    if key in seen:
                        continue
                    seen.add(key)
                    writer.writerow(row)
                    kept += 1
        return {"total_rows": total, "unique_rows": kept, "duplicates_removed": total - kept, "output_csv": str(dst)}

    @staticmethod
    @atomicMg.atomic(
        "BigDataTable",
        inputList=[
            atomicMg.param("folder_path", types="Str"),
            atomicMg.param("output_csv", types="Str"),
            atomicMg.param("pattern", types="Str", required=False),
            atomicMg.param("add_source_column", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("merge_summary", types="Dict")],
    )
    def merge_csv_folder(
        folder_path: str,
        output_csv: str,
        pattern: str = "*.csv",
        add_source_column: bool = True,
    ) -> dict[str, Any]:
        """Stream-merge all matching CSV files in a folder into one consolidated CSV."""
        folder = Path(folder_path).expanduser().resolve()
        dst = Path(output_csv).expanduser().resolve()
        if not folder.is_dir():
            raise FileNotFoundError(f"Folder not found: {folder}")
        dst.parent.mkdir(parents=True, exist_ok=True)

        files = sorted(p for p in folder.glob(pattern) if p.is_file() and p.resolve() != dst)
        all_fields: list[str] = []
        for f in files:
            with open(f, encoding="utf-8-sig", newline="") as fh:
                r = csv.reader(fh)
                hdr = next(r, [])
                for col in hdr:
                    if col not in all_fields:
                        all_fields.append(col)
        if add_source_column and "_source_file" not in all_fields:
            all_fields.append("_source_file")

        total_rows = 0
        with open(dst, "w", encoding="utf-8-sig", newline="") as fout:
            writer = csv.DictWriter(fout, fieldnames=all_fields)
            writer.writeheader()
            for f in files:
                with open(f, encoding="utf-8-sig", newline="") as fin:
                    reader = csv.DictReader(fin)
                    for row in reader:
                        out_row = {k: row.get(k, "") for k in all_fields}
                        if add_source_column:
                            out_row["_source_file"] = f.name
                        writer.writerow(out_row)
                        total_rows += 1
        return {"file_count": len(files), "total_rows": total_rows, "columns": all_fields, "output_csv": str(dst)}

    @staticmethod
    @atomicMg.atomic(
        "BigDataTable",
        inputList=[
            atomicMg.param("csv_path", types="Str"),
            atomicMg.param("sample_limit", types="Int", required=False),
        ],
        outputList=[atomicMg.param("profile", types="Dict")],
    )
    def profile_large_table(csv_path: str, sample_limit: int = 200000) -> dict[str, Any]:
        """Stream-profile a large CSV table: row count, null counts, distinct counts, and numeric min/max/avg."""
        src = Path(csv_path).expanduser().resolve()
        if not src.is_file():
            raise FileNotFoundError(f"CSV file not found: {src}")

        with open(src, encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            fields = list(reader.fieldnames or [])
            stats: dict[str, dict[str, Any]] = {
                c: {"nulls": 0, "distinct": set(), "num_count": 0, "num_sum": 0.0, "num_min": None, "num_max": None}
                for c in fields
            }
            row_count = 0
            cap = max(1, int(sample_limit))
            for row in reader:
                row_count += 1
                if row_count > cap:
                    break
                for c in fields:
                    val = str(row.get(c, "")).strip()
                    st = stats[c]
                    if not val:
                        st["nulls"] += 1
                        continue
                    if len(st["distinct"]) < 10000:
                        st["distinct"].add(val)
                    try:
                        fv = float(val)
                        st["num_count"] += 1
                        st["num_sum"] += fv
                        st["num_min"] = fv if st["num_min"] is None else min(st["num_min"], fv)
                        st["num_max"] = fv if st["num_max"] is None else max(st["num_max"], fv)
                    except ValueError:
                        pass

        col_report: dict[str, Any] = {}
        for c, st in stats.items():
            entry: dict[str, Any] = {"null_count": st["nulls"], "distinct_count": len(st["distinct"])}
            if st["num_count"] > 0:
                entry["min"] = st["num_min"]
                entry["max"] = st["num_max"]
                entry["avg"] = round(st["num_sum"] / st["num_count"], 4)
            col_report[c] = entry
        return {"csv_path": str(src), "profiled_rows": min(row_count, cap), "columns": col_report}
