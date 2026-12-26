"""CSV 扩展指令集（创建CSV、追加CSV）。

包含 2 条原子指令：
1. CsvExt.create_csv — 创建CSV
2. CsvExt.append_csv — 追加CSV
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta
from astronverse.actionlib.atomic import atomicMg

_ENCODING_OPTIONS = [
    {"label": "UTF-8 (带BOM，兼容Excel) (utf-8-sig)", "value": "utf-8-sig"},
    {"label": "UTF-8 (utf-8)", "value": "utf-8"},
    {"label": "GBK (gbk)", "value": "gbk"},
    {"label": "GB18030 (gb18030)", "value": "gb18030"},
]


def _normalize_csv_path(file_path: str) -> Path:
    raw = str(file_path or "").strip()
    if not raw:
        raise ValueError("file_path 不能为空")
    p = Path(raw).expanduser()
    if not p.suffix:
        p = p.with_suffix(".csv")
    return p.resolve()


def _parse_headers(headers: Any) -> list[str]:
    if headers is None or headers == "":
        return []
    if isinstance(headers, (list, tuple)):
        return [str(h) for h in headers]
    if isinstance(headers, str):
        s = headers.strip()
        if not s:
            return []
        if s.startswith("["):
            parsed = json.loads(s)
            if isinstance(parsed, list):
                return [str(h) for h in parsed]
        return [part.strip() for part in s.split(",") if part.strip()]
    raise ValueError(f"不支持的 headers 类型: {type(headers).__name__}")


def _parse_rows(rows: Any) -> list[Any]:
    if rows is None or rows == "":
        return []
    if isinstance(rows, str):
        s = rows.strip()
        if not s:
            return []
        parsed = json.loads(s)
        return _parse_rows(parsed)
    if isinstance(rows, dict):
        return [rows]
    if isinstance(rows, (list, tuple)):
        if len(rows) == 0:
            return []
        # 判断是一维单行 [a, b, c] 还是二维多行 [[a, b], [c, d]] / [{...}, {...}]
        if not isinstance(rows[0], (list, tuple, dict)):
            return [list(rows)]
        return list(rows)
    raise ValueError(f"不支持的 rows 类型: {type(rows).__name__}")


def _append_encoding(encoding: str, file_exists_non_empty: bool) -> str:
    """向已有文件追加时避免在文件中间重复写入 UTF-8 BOM。"""
    enc = str(encoding or "utf-8-sig").strip() or "utf-8-sig"
    if file_exists_non_empty and enc.lower() in ("utf-8-sig", "utf_8_sig"):
        return "utf-8"
    return enc


class CsvExt:
    """CSV 扩展指令集。"""

    @staticmethod
    @atomicMg.atomic(
        "CsvExt",
        inputList=[
            atomicMg.param("file_path", types="Str"),
            atomicMg.param("headers", types="Any", required=False),
            atomicMg.param("rows", types="Any", required=False),
            atomicMg.param(
                "encoding",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.SELECT.value,
                    params={"filters": _ENCODING_OPTIONS},
                ),
                required=False,
            ),
            atomicMg.param("delimiter", types="Str", required=False),
            atomicMg.param("overwrite", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("csv_result", types="Dict")],
    )
    def create_csv(
        file_path: str,
        headers: Any = None,
        rows: Any = None,
        encoding: str = "utf-8-sig",
        delimiter: str = ",",
        overwrite: bool = True,
    ) -> dict[str, Any]:
        """创建新的 CSV 文件，支持自定义表头、初始数据行、编码与分隔符。"""
        target = _normalize_csv_path(file_path)
        if target.exists() and not overwrite:
            raise FileExistsError(f"CSV 文件已存在且 overwrite=False: {target}")

        target.parent.mkdir(parents=True, exist_ok=True)
        hdrs = _parse_headers(headers)
        parsed_rows = _parse_rows(rows)
        delim = str(delimiter or ",")
        enc = str(encoding or "utf-8-sig").strip() or "utf-8-sig"

        # 若 rows 为字典列表且未显式传入 headers，自动按顺序收集列名
        if not hdrs and parsed_rows and isinstance(parsed_rows[0], dict):
            seen: dict[str, None] = {}
            for r in parsed_rows:
                if isinstance(r, dict):
                    for k in r.keys():
                        seen[str(k)] = None
            hdrs = list(seen.keys())

        written = 0
        with target.open("w", encoding=enc, newline="") as f:
            writer = csv.writer(f, delimiter=delim)
            if hdrs:
                writer.writerow(hdrs)
            for row in parsed_rows:
                if isinstance(row, dict):
                    cols = hdrs or list(row.keys())
                    writer.writerow([row.get(c, "") for c in cols])
                else:
                    writer.writerow(list(row))
                written += 1

        return {
            "file_path": str(target),
            "headers": hdrs,
            "rows_written": written,
            "encoding": enc,
            "delimiter": delim,
        }

    @staticmethod
    @atomicMg.atomic(
        "CsvExt",
        inputList=[
            atomicMg.param("file_path", types="Str"),
            atomicMg.param("rows", types="Any"),
            atomicMg.param(
                "encoding",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.SELECT.value,
                    params={"filters": _ENCODING_OPTIONS},
                ),
                required=False,
            ),
            atomicMg.param("delimiter", types="Str", required=False),
            atomicMg.param("create_if_missing", types="Bool", required=False),
            atomicMg.param("align_by_header", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("append_result", types="Dict")],
    )
    def append_csv(
        file_path: str,
        rows: Any,
        encoding: str = "utf-8-sig",
        delimiter: str = ",",
        create_if_missing: bool = True,
        align_by_header: bool = True,
    ) -> dict[str, Any]:
        """向已有 CSV 文件末尾追加单行或多行数据（支持字典按表头自动对齐列顺序）。"""
        target = _normalize_csv_path(file_path)
        parsed_rows = _parse_rows(rows)
        delim = str(delimiter or ",")
        enc = str(encoding or "utf-8-sig").strip() or "utf-8-sig"

        if not target.exists():
            if not create_if_missing:
                raise FileNotFoundError(f"CSV 文件不存在: {target}")
            res = CsvExt.create_csv(
                file_path=str(target),
                headers=None,
                rows=parsed_rows,
                encoding=enc,
                delimiter=delim,
                overwrite=True,
            )
            return {
                "file_path": res["file_path"],
                "rows_appended": res["rows_written"],
                "encoding": enc,
                "delimiter": delim,
            }

        file_non_empty = target.stat().st_size > 0
        existing_headers: list[str] = []
        if file_non_empty and align_by_header and any(isinstance(r, dict) for r in parsed_rows):
            with target.open("r", encoding=enc, newline="") as rf:
                reader = csv.reader(rf, delimiter=delim)
                first = next(reader, None)
                if first:
                    existing_headers = [str(c) for c in first]

        # 若原文件末尾缺少换行符，先补换行防止首条追加行粘连
        needs_leading_newline = False
        if file_non_empty:
            with target.open("rb") as bf:
                bf.seek(-1, 2)
                last_byte = bf.read(1)
                needs_leading_newline = last_byte not in (b"\n", b"\r")

        write_enc = _append_encoding(enc, file_non_empty)
        appended = 0
        with target.open("a", encoding=write_enc, newline="") as af:
            if needs_leading_newline:
                af.write("\n")
            writer = csv.writer(af, delimiter=delim)
            for row in parsed_rows:
                if isinstance(row, dict):
                    cols = existing_headers or list(row.keys())
                    writer.writerow([row.get(c, "") for c in cols])
                else:
                    writer.writerow(list(row))
                appended += 1

        return {
            "file_path": str(target),
            "rows_appended": appended,
            "encoding": enc,
            "delimiter": delim,
        }
