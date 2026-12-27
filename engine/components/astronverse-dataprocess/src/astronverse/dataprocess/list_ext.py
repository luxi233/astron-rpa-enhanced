"""列表扩展指令集（24 条指令）.

Clean-room implementation of extended 1D/2D list operations in astronverse-dataprocess:
extrema, list-to-dict-keys, filter empty, strip text, transpose, flatten, reshape 1D->2D,
nested text replace, sum, count, zip/assemble, delete/get/add 2D column, deep copy,
average, 2D deduplicate by column, slice, item replace, 2D filter, 2D group, 2D sort,
type conversion, and containment check.
"""

from __future__ import annotations

import copy
import re
from collections import defaultdict
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union

from astronverse.actionlib.atomic import atomicMg


def _to_float_or_none(val: Any) -> Optional[float]:
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, str):
        s = val.strip().replace(",", "")
        if not s:
            return None
        try:
            return float(s)
        except ValueError:
            return None
    return None


def _compare_val(cell: Any, op: str, target: Any, case_sensitive: bool = True) -> bool:
    op_norm = str(op or "==").strip().lower()
    if op_norm in ("==", "eq", "等于"):
        if not case_sensitive and isinstance(cell, str) and isinstance(target, str):
            return cell.lower() == target.lower()
        return cell == target
    if op_norm in ("!=", "ne", "不等于"):
        if not case_sensitive and isinstance(cell, str) and isinstance(target, str):
            return cell.lower() != target.lower()
        return cell != target
    if op_norm in (">", "gt", "大于", ">=", "ge", "大于等于", "<", "lt", "小于", "<=", "le", "小于等于"):
        a = _to_float_or_none(cell)
        b = _to_float_or_none(target)
        if a is None or b is None:
            return False
        if op_norm in (">", "gt", "大于"):
            return a > b
        if op_norm in (">=", "ge", "大于等于"):
            return a >= b
        if op_norm in ("<", "lt", "小于"):
            return a < b
        return a <= b
    s_cell = "" if cell is None else str(cell)
    s_target = "" if target is None else str(target)
    if not case_sensitive:
        s_cell, s_target = s_cell.lower(), s_target.lower()
    if op_norm in ("contains", "in", "包含"):
        return s_target in s_cell
    if op_norm in ("not_contains", "不包含"):
        return s_target not in s_cell
    if op_norm in ("startswith", "开头是"):
        return s_cell.startswith(s_target)
    if op_norm in ("endswith", "结尾是"):
        return s_cell.endswith(s_target)
    if op_norm in ("regex", "正则"):
        flags = 0 if case_sensitive else re.IGNORECASE
        return re.search(str(target), "" if cell is None else str(cell), flags) is not None
    raise ValueError(f"Unsupported filter operator: {op}")


class ListExt:
    """列表扩展指令集（24 条）."""

    # 1. 获取列表最值
    @staticmethod
    @atomicMg.atomic("ListExt", inputList=[], outputList=[atomicMg.param("result", types="Any")])
    def get_extrema(
        items: Sequence[Any],
        mode: str = "both",
        ignore_non_numeric: bool = True,
    ) -> Any:
        nums: List[Tuple[int, float, Any]] = []
        for idx, val in enumerate(items or []):
            f = _to_float_or_none(val)
            if f is None:
                if not ignore_non_numeric:
                    raise ValueError(f"Non-numeric item at index {idx}: {val!r}")
                continue
            nums.append((idx, f, val))
        if not nums:
            raise ValueError("No numeric values found in list")
        max_item = max(nums, key=lambda x: x[1])
        min_item = min(nums, key=lambda x: x[1])
        m = str(mode or "both").strip().lower()
        if m in ("max", "最大值"):
            return max_item[2]
        if m in ("min", "最小值"):
            return min_item[2]
        return {
            "max": max_item[2],
            "max_index": max_item[0],
            "min": min_item[2],
            "min_index": min_item[0],
        }

    # 2. 列表项转字典键
    @staticmethod
    @atomicMg.atomic("ListExt", inputList=[], outputList=[atomicMg.param("result_dict", types="Dict")])
    def list_to_dict_keys(
        keys: Sequence[Any],
        default_value: Any = None,
        values: Optional[Sequence[Any]] = None,
    ) -> Dict[Any, Any]:
        result: Dict[Any, Any] = {}
        if values is not None:
            for idx, k in enumerate(keys or []):
                result[k] = values[idx] if idx < len(values) else copy.deepcopy(default_value)
        else:
            for k in (keys or []):
                result[k] = copy.deepcopy(default_value)
        return result

    # 3. 过滤空值项
    @staticmethod
    @atomicMg.atomic("ListExt", inputList=[], outputList=[atomicMg.param("filtered_list", types="List")])
    def filter_empty_items(
        items: Sequence[Any],
        strip_whitespace: bool = True,
        remove_empty_containers: bool = True,
    ) -> List[Any]:
        out: List[Any] = []
        for item in (items or []):
            if item is None:
                continue
            if isinstance(item, str):
                if (item.strip() if strip_whitespace else item) == "":
                    continue
            elif remove_empty_containers and isinstance(item, (list, dict, tuple, set)) and len(item) == 0:
                continue
            out.append(item)
        return out

    # 4. 删除文本项两端空格
    @staticmethod
    @atomicMg.atomic("ListExt", inputList=[], outputList=[atomicMg.param("cleaned_list", types="List")])
    def strip_text_items(
        items: Sequence[Any],
        side: str = "both",
        chars: Optional[str] = None,
        recursive: bool = False,
    ) -> List[Any]:
        s = str(side or "both").strip().lower()

        def _strip_one(v: Any) -> Any:
            if isinstance(v, str):
                if s in ("left", "lstrip"):
                    return v.lstrip(chars)
                if s in ("right", "rstrip"):
                    return v.rstrip(chars)
                return v.strip(chars)
            if recursive and isinstance(v, list):
                return [_strip_one(x) for x in v]
            return v

        return [_strip_one(x) for x in (items or [])]

    # 5. 列表转置
    @staticmethod
    @atomicMg.atomic("ListExt", inputList=[], outputList=[atomicMg.param("transposed", types="List")])
    def transpose_list(
        matrix: Sequence[Sequence[Any]],
        fill_value: Any = None,
    ) -> List[List[Any]]:
        rows = [list(r) for r in (matrix or [])]
        if not rows:
            return []
        max_cols = max((len(r) for r in rows), default=0)
        return [
            [rows[r_idx][c_idx] if c_idx < len(rows[r_idx]) else fill_value for r_idx in range(len(rows))]
            for c_idx in range(max_cols)
        ]

    # 6. 多维列表转一维列表
    @staticmethod
    @atomicMg.atomic("ListExt", inputList=[], outputList=[atomicMg.param("flat_list", types="List")])
    def flatten_list(
        items: Sequence[Any],
        max_depth: Optional[int] = None,
    ) -> List[Any]:
        result: List[Any] = []

        def _walk(seq: Any, depth: int) -> None:
            for elem in seq:
                if isinstance(elem, (list, tuple)) and (max_depth is None or depth < max_depth):
                    _walk(elem, depth + 1)
                else:
                    result.append(elem)

        _walk(items or [], 0)
        return result

    # 7. 一维列表转二维列表
    @staticmethod
    @atomicMg.atomic("ListExt", inputList=[], outputList=[atomicMg.param("matrix", types="List")])
    def reshape_1d_to_2d(
        items: Sequence[Any],
        cols: int,
        pad_last: bool = False,
        pad_value: Any = None,
    ) -> List[List[Any]]:
        c = int(cols)
        if c <= 0:
            raise ValueError("cols must be a positive integer")
        src = list(items or [])
        out: List[List[Any]] = []
        for i in range(0, len(src), c):
            chunk = src[i : i + c]
            if pad_last and len(chunk) < c:
                chunk.extend([pad_value] * (c - len(chunk)))
            out.append(chunk)
        return out

    # 8. 多维列表文本替换
    @staticmethod
    @atomicMg.atomic("ListExt", inputList=[], outputList=[atomicMg.param("replaced_list", types="List")])
    def replace_text_nested(
        items: Sequence[Any],
        old: str,
        new: str,
        use_regex: bool = False,
        count: int = 0,
    ) -> List[Any]:
        pattern = re.compile(old) if use_regex else None

        def _rec(val: Any) -> Any:
            if isinstance(val, list):
                return [_rec(x) for x in val]
            if isinstance(val, tuple):
                return tuple(_rec(x) for x in val)
            if isinstance(val, str):
                if use_regex and pattern is not None:
                    return pattern.sub(new, val, count=max(0, int(count)))
                return val.replace(old, new) if int(count) <= 0 else val.replace(old, new, int(count))
            return val

        return [_rec(x) for x in (items or [])]

    # 9. 列表求和
    @staticmethod
    @atomicMg.atomic("ListExt", inputList=[], outputList=[atomicMg.param("total", types="Float")])
    def sum_list(
        items: Sequence[Any],
        ignore_non_numeric: bool = True,
        ndigits: Optional[int] = None,
    ) -> Union[int, float]:
        total = 0.0
        all_int = True
        for idx, val in enumerate(items or []):
            f = _to_float_or_none(val)
            if f is None:
                if not ignore_non_numeric:
                    raise ValueError(f"Non-numeric item at index {idx}: {val!r}")
                continue
            if not (isinstance(val, int) and not isinstance(val, bool)):
                all_int = False
            total += f
        if ndigits is not None:
            return round(total, int(ndigits))
        return int(total) if all_int and total.is_integer() else total

    # 10. 列表计数
    @staticmethod
    @atomicMg.atomic("ListExt", inputList=[], outputList=[atomicMg.param("count", types="Any")])
    def count_items(
        items: Sequence[Any],
        target: Any = None,
        count_all: bool = False,
    ) -> Any:
        src = list(items or [])
        if count_all:
            freq: Dict[Any, int] = {}
            for x in src:
                key = x if isinstance(x, (str, int, float, bool, tuple)) or x is None else str(x)
                freq[key] = freq.get(key, 0) + 1
            return freq
        if target is None:
            return len(src)
        return sum(1 for x in src if x == target)

    # 11. 列表组装
    @staticmethod
    @atomicMg.atomic("ListExt", inputList=[], outputList=[atomicMg.param("assembled", types="List")])
    def zip_lists(
        lists: Sequence[Sequence[Any]],
        fill_missing: bool = False,
        fill_value: Any = None,
    ) -> List[List[Any]]:
        seqs = [list(s) for s in (lists or [])]
        if not seqs:
            return []
        if not fill_missing:
            length = min(len(s) for s in seqs)
            return [[s[i] for s in seqs] for i in range(length)]
        length = max(len(s) for s in seqs)
        return [[s[i] if i < len(s) else fill_value for s in seqs] for i in range(length)]

    # 12. 删除二维列表指定列
    @staticmethod
    @atomicMg.atomic("ListExt", inputList=[], outputList=[atomicMg.param("matrix", types="List")])
    def delete_2d_column(
        matrix: Sequence[Sequence[Any]],
        col_index: Union[int, Sequence[int]],
    ) -> List[List[Any]]:
        indices = [col_index] if isinstance(col_index, int) else list(col_index)
        out: List[List[Any]] = []
        for row in (matrix or []):
            r = list(row)
            resolved = {i if i >= 0 else len(r) + i for i in indices}
            out.append([val for idx, val in enumerate(r) if idx not in resolved])
        return out

    # 13. 获取二维列表指定列
    @staticmethod
    @atomicMg.atomic("ListExt", inputList=[], outputList=[atomicMg.param("column", types="List")])
    def get_2d_column(
        matrix: Sequence[Sequence[Any]],
        col_index: int,
        default_value: Any = None,
    ) -> List[Any]:
        out: List[Any] = []
        c = int(col_index)
        for row in (matrix or []):
            r = list(row)
            idx = c if c >= 0 else len(r) + c
            out.append(r[idx] if 0 <= idx < len(r) else default_value)
        return out

    # 14. 复制列表
    @staticmethod
    @atomicMg.atomic("ListExt", inputList=[], outputList=[atomicMg.param("copied_list", types="List")])
    def copy_list(items: Sequence[Any], deep: bool = True) -> List[Any]:
        src = list(items or [])
        return copy.deepcopy(src) if deep else src.copy()

    # 15. 获取列表平均值
    @staticmethod
    @atomicMg.atomic("ListExt", inputList=[], outputList=[atomicMg.param("average", types="Float")])
    def average_list(
        items: Sequence[Any],
        ignore_non_numeric: bool = True,
        ndigits: Optional[int] = None,
    ) -> float:
        vals: List[float] = []
        for idx, val in enumerate(items or []):
            f = _to_float_or_none(val)
            if f is None:
                if not ignore_non_numeric:
                    raise ValueError(f"Non-numeric item at index {idx}: {val!r}")
                continue
            vals.append(f)
        if not vals:
            raise ValueError("No numeric values found in list")
        avg = sum(vals) / len(vals)
        return round(avg, int(ndigits)) if ndigits is not None else avg

    # 16. 二维列表按列去重
    @staticmethod
    @atomicMg.atomic("ListExt", inputList=[], outputList=[atomicMg.param("deduped", types="List")])
    def deduplicate_2d_by_column(
        matrix: Sequence[Sequence[Any]],
        col_index: Union[int, Sequence[int]],
        keep: str = "first",
    ) -> List[List[Any]]:
        indices = [col_index] if isinstance(col_index, int) else list(col_index)
        rows = [list(r) for r in (matrix or [])]
        keep_last = str(keep or "first").strip().lower() == "last"
        iter_rows = list(reversed(rows)) if keep_last else rows
        seen = set()
        kept: List[List[Any]] = []
        for r in iter_rows:
            key = tuple(
                r[i if i >= 0 else len(r) + i] if (0 <= (i if i >= 0 else len(r) + i) < len(r)) else None
                for i in indices
            )
            if key not in seen:
                seen.add(key)
                kept.append(r)
        return list(reversed(kept)) if keep_last else kept

    # 17. 截取列表项
    @staticmethod
    @atomicMg.atomic("ListExt", inputList=[], outputList=[atomicMg.param("sliced_list", types="List")])
    def slice_list(
        items: Sequence[Any],
        start: Optional[int] = None,
        end: Optional[int] = None,
        step: Optional[int] = None,
    ) -> List[Any]:
        return list(items or [])[slice(start, end, step)]

    # 18. 二维列表添加列
    @staticmethod
    @atomicMg.atomic("ListExt", inputList=[], outputList=[atomicMg.param("matrix", types="List")])
    def add_2d_column(
        matrix: Sequence[Sequence[Any]],
        column_values: Sequence[Any],
        col_index: Optional[int] = None,
        fill_value: Any = None,
    ) -> List[List[Any]]:
        vals = list(column_values or [])
        out: List[List[Any]] = []
        for r_idx, row in enumerate(matrix or []):
            r = list(row)
            val = vals[r_idx] if r_idx < len(vals) else fill_value
            if col_index is None:
                r.append(val)
            else:
                idx = int(col_index)
                if idx < 0:
                    idx = max(0, len(r) + idx + 1)
                r.insert(idx, val)
            out.append(r)
        return out

    # 19. 列表项替换
    @staticmethod
    @atomicMg.atomic("ListExt", inputList=[], outputList=[atomicMg.param("replaced_list", types="List")])
    def replace_items(
        items: Sequence[Any],
        old_value: Any,
        new_value: Any,
        max_replacements: int = 0,
    ) -> List[Any]:
        out: List[Any] = []
        replaced = 0
        limit = int(max_replacements)
        for x in (items or []):
            if x == old_value and (limit <= 0 or replaced < limit):
                out.append(new_value)
                replaced += 1
            else:
                out.append(x)
        return out

    # 20. 筛选二维列表
    @staticmethod
    @atomicMg.atomic("ListExt", inputList=[], outputList=[atomicMg.param("filtered", types="List")])
    def filter_2d_list(
        matrix: Sequence[Sequence[Any]],
        col_index: int,
        operator: str = "==",
        value: Any = None,
        case_sensitive: bool = True,
        has_header: bool = False,
    ) -> List[List[Any]]:
        rows = [list(r) for r in (matrix or [])]
        if not rows:
            return []
        header = [rows[0]] if has_header else []
        body = rows[1:] if has_header else rows
        c = int(col_index)
        matched: List[List[Any]] = []
        for r in body:
            idx = c if c >= 0 else len(r) + c
            cell = r[idx] if 0 <= idx < len(r) else None
            if _compare_val(cell, operator, value, case_sensitive=case_sensitive):
                matched.append(r)
        return header + matched

    # 21. 二维列表分组
    @staticmethod
    @atomicMg.atomic("ListExt", inputList=[], outputList=[atomicMg.param("groups", types="Dict")])
    def group_2d_list(
        matrix: Sequence[Sequence[Any]],
        col_index: int,
        has_header: bool = False,
    ) -> Dict[Any, List[List[Any]]]:
        rows = [list(r) for r in (matrix or [])]
        body = rows[1:] if (has_header and rows) else rows
        c = int(col_index)
        grouped: Dict[Any, List[List[Any]]] = defaultdict(list)
        for r in body:
            idx = c if c >= 0 else len(r) + c
            key = r[idx] if 0 <= idx < len(r) else None
            grouped[key].append(r)
        return dict(grouped)

    # 22. 二维列表排序
    @staticmethod
    @atomicMg.atomic("ListExt", inputList=[], outputList=[atomicMg.param("sorted_matrix", types="List")])
    def sort_2d_list(
        matrix: Sequence[Sequence[Any]],
        col_index: int = 0,
        descending: bool = False,
        numeric: bool = False,
        has_header: bool = False,
    ) -> List[List[Any]]:
        rows = [list(r) for r in (matrix or [])]
        if not rows:
            return []
        header = [rows[0]] if has_header else []
        body = rows[1:] if has_header else rows
        c = int(col_index)

        def _sort_key(r: List[Any]) -> Tuple[int, Any]:
            idx = c if c >= 0 else len(r) + c
            val = r[idx] if 0 <= idx < len(r) else None
            if val is None:
                return (1, "")
            if numeric:
                f = _to_float_or_none(val)
                return (0, f) if f is not None else (1, str(val))
            return (0, val)

        sorted_body = sorted(body, key=_sort_key, reverse=bool(descending))
        return header + sorted_body

    # 23. 列表项类型转换
    @staticmethod
    @atomicMg.atomic("ListExt", inputList=[], outputList=[atomicMg.param("converted_list", types="List")])
    def convert_item_types(
        items: Sequence[Any],
        target_type: str = "str",
        errors: str = "raise",
    ) -> List[Any]:
        t = str(target_type or "str").strip().lower()
        err_mode = str(errors or "raise").strip().lower()

        def _cast(val: Any) -> Any:
            if t in ("str", "string", "文本"):
                return "" if val is None else str(val)
            if t in ("int", "integer", "整数"):
                return int(float(str(val).strip()))
            if t in ("float", "小数", "浮点数"):
                return float(str(val).strip())
            if t in ("bool", "boolean", "布尔"):
                if isinstance(val, str):
                    s = val.strip().lower()
                    if s in ("true", "1", "yes", "y", "是"):
                        return True
                    if s in ("false", "0", "no", "n", "否", ""):
                        return False
                return bool(val)
            raise ValueError(f"Unsupported target_type: {target_type}")

        out: List[Any] = []
        for x in (items or []):
            try:
                out.append(_cast(x))
            except Exception:
                if err_mode == "ignore":
                    out.append(x)
                elif err_mode == "none":
                    out.append(None)
                else:
                    raise
        return out

    # 24. 列表项判断包含
    @staticmethod
    @atomicMg.atomic("ListExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def contains_item(
        items: Sequence[Any],
        target: Any,
        match_mode: str = "exact",
        case_sensitive: bool = True,
    ) -> Dict[str, Any]:
        mode = str(match_mode or "exact").strip().lower()
        matched_indices: List[int] = []
        matched_items: List[Any] = []
        for idx, x in enumerate(items or []):
            hit = False
            if mode == "exact":
                if not case_sensitive and isinstance(x, str) and isinstance(target, str):
                    hit = x.lower() == target.lower()
                else:
                    hit = x == target
            elif mode == "substring":
                s_x = "" if x is None else str(x)
                s_t = "" if target is None else str(target)
                hit = (s_t in s_x) if case_sensitive else (s_t.lower() in s_x.lower())
            elif mode == "regex":
                flags = 0 if case_sensitive else re.IGNORECASE
                hit = re.search(str(target), "" if x is None else str(x), flags) is not None
            else:
                raise ValueError(f"Unsupported match_mode: {match_mode}")
            if hit:
                matched_indices.append(idx)
                matched_items.append(x)
        return {
            "contains": len(matched_indices) > 0,
            "count": len(matched_indices),
            "indices": matched_indices,
            "matched_items": matched_items,
        }
