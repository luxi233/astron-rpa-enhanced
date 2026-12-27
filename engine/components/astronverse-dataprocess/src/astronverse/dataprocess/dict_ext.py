"""字典扩展功能指令集（6 条指令）.

Clean-room implementation of extended dictionary operations in astronverse-dataprocess:
merge dicts (shallow/deep, conflict policy), clear dict, strip dict keys,
strip dict values, key existence check (including nested dot-path), and format dict to text.
"""

from __future__ import annotations

import copy
import json
from typing import Any, Dict, List, Mapping, Optional, Sequence, Union

from astronverse.actionlib.atomic import atomicMg


def _deep_merge(target: Dict[Any, Any], source: Mapping[Any, Any], overwrite: bool = True) -> Dict[Any, Any]:
    for k, v in source.items():
        if k in target and isinstance(target[k], dict) and isinstance(v, Mapping):
            _deep_merge(target[k], v, overwrite=overwrite)
        elif overwrite or k not in target:
            target[k] = copy.deepcopy(v)
    return target


class DictExt:
    """字典扩展功能指令集（6 条）."""

    # 1. 合并字典
    @staticmethod
    @atomicMg.atomic("DictExt", inputList=[], outputList=[atomicMg.param("merged_dict", types="Dict")])
    def merge_dicts(
        dict_a: Optional[Mapping[Any, Any]] = None,
        dict_b: Optional[Mapping[Any, Any]] = None,
        extra_dicts: Optional[Sequence[Mapping[Any, Any]]] = None,
        deep: bool = False,
        overwrite: bool = True,
    ) -> Dict[Any, Any]:
        sources: List[Mapping[Any, Any]] = []
        if dict_a is not None:
            sources.append(dict_a)
        if dict_b is not None:
            sources.append(dict_b)
        if extra_dicts:
            sources.extend(extra_dicts)

        result: Dict[Any, Any] = {}
        for src in sources:
            if not isinstance(src, Mapping):
                raise TypeError(f"Expected a dict/Mapping, got {type(src).__name__}")
            if deep:
                _deep_merge(result, src, overwrite=overwrite)
            else:
                for k, v in src.items():
                    if overwrite or k not in result:
                        result[k] = copy.deepcopy(v)
        return result

    # 2. 清空字典
    @staticmethod
    @atomicMg.atomic("DictExt", inputList=[], outputList=[atomicMg.param("empty_dict", types="Dict")])
    def clear_dict(
        data: Optional[Dict[Any, Any]] = None,
        in_place: bool = True,
    ) -> Dict[Any, Any]:
        if isinstance(data, dict) and in_place:
            data.clear()
            return data
        return {}

    # 3. 删除字典键两端空格
    @staticmethod
    @atomicMg.atomic("DictExt", inputList=[], outputList=[atomicMg.param("cleaned_dict", types="Dict")])
    def strip_dict_keys(
        data: Mapping[Any, Any],
        chars: Optional[str] = None,
        recursive: bool = False,
    ) -> Dict[Any, Any]:
        if not isinstance(data, Mapping):
            raise TypeError(f"Expected a dict/Mapping, got {type(data).__name__}")

        def _proc(obj: Any) -> Any:
            if isinstance(obj, Mapping):
                out: Dict[Any, Any] = {}
                for k, v in obj.items():
                    nk = k.strip(chars) if isinstance(k, str) else k
                    out[nk] = _proc(v) if recursive else copy.deepcopy(v)
                return out
            if recursive and isinstance(obj, list):
                return [_proc(x) for x in obj]
            return copy.deepcopy(obj)

        return _proc(data)

    # 4. 删除字典值两端空格
    @staticmethod
    @atomicMg.atomic("DictExt", inputList=[], outputList=[atomicMg.param("cleaned_dict", types="Dict")])
    def strip_dict_values(
        data: Mapping[Any, Any],
        chars: Optional[str] = None,
        recursive: bool = False,
    ) -> Dict[Any, Any]:
        if not isinstance(data, Mapping):
            raise TypeError(f"Expected a dict/Mapping, got {type(data).__name__}")

        def _proc(obj: Any) -> Any:
            if isinstance(obj, Mapping):
                out: Dict[Any, Any] = {}
                for k, v in obj.items():
                    if isinstance(v, str):
                        out[k] = v.strip(chars)
                    elif recursive and isinstance(v, (Mapping, list)):
                        out[k] = _proc(v)
                    else:
                        out[k] = copy.deepcopy(v)
                return out
            if isinstance(obj, list):
                return [x.strip(chars) if isinstance(x, str) else (_proc(x) if recursive else copy.deepcopy(x)) for x in obj]
            return copy.deepcopy(obj)

        return _proc(data)

    # 5. 字典指定键是否存在
    @staticmethod
    @atomicMg.atomic("DictExt", inputList=[], outputList=[atomicMg.param("exists", types="Bool")])
    def has_key(
        data: Mapping[Any, Any],
        target_key: Any,
        nested_sep: Optional[str] = None,
    ) -> bool:
        if not isinstance(data, Mapping):
            return False
        if nested_sep and isinstance(target_key, str) and nested_sep in target_key:
            curr: Any = data
            for part in target_key.split(nested_sep):
                if isinstance(curr, Mapping) and part in curr:
                    curr = curr[part]
                else:
                    return False
            return True
        return target_key in data

    # 6. 字典格式成文本
    @staticmethod
    @atomicMg.atomic("DictExt", inputList=[], outputList=[atomicMg.param("formatted_text", types="Str")])
    def format_dict_to_text(
        data: Mapping[Any, Any],
        fmt: str = "kv",
        kv_separator: str = ": ",
        item_separator: str = "\n",
        indent: int = 2,
        sort_keys: bool = False,
    ) -> str:
        if not isinstance(data, Mapping):
            raise TypeError(f"Expected a dict/Mapping, got {type(data).__name__}")
        f = str(fmt or "kv").strip().lower()
        if f == "json":
            return json.dumps(dict(data), ensure_ascii=False, indent=indent, sort_keys=sort_keys)
        keys = sorted(data.keys(), key=lambda x: str(x)) if sort_keys else list(data.keys())
        return str(item_separator).join(f"{k}{kv_separator}{data[k]}" for k in keys)
