"""数据转换处理模块"""

import ast
import json
from typing import Any

from astronverse.actionlib.atomic import atomicMg
from astronverse.dataprocess import JSONConvertType, StringConvertType


class DataConvertProcess:
    """数据转换处理组件"""

    @staticmethod
    @atomicMg.atomic(
        "DataConvertProcess",
        outputList=[atomicMg.param("json_convert_data", types="Any")],
    )
    def json_convertor(input_data: Any, convert_type: JSONConvertType = JSONConvertType.JSON_TO_STR):
        """
        JSON数据类型转换
        """
        if convert_type == JSONConvertType.JSON_TO_STR:
            return json.dumps(input_data, ensure_ascii=False)
        elif convert_type == JSONConvertType.STR_TO_JSON:
            return json.loads(input_data)

    @staticmethod
    @atomicMg.atomic(
        "DataConvertProcess",
        outputList=[atomicMg.param("extracted_values", types="List")],
    )
    def json_extract(
        input_data: Any,
        key_name: str,
        parse_nested_json: bool = True,
        exact_match: bool = True,
    ) -> list[Any]:
        """从 JSON 字符串或嵌套字典/列表对象中递归提取指定键名的所有值。"""
        if input_data is None:
            return []
        target_key = str(key_name or "").strip()
        if not target_key:
            raise ValueError("key_name must not be empty")

        def _maybe_parse_json(value: Any) -> Any:
            if not isinstance(value, str):
                return value
            text = value.strip()
            if not text or text[0] not in "{[":
                return value
            try:
                return json.loads(text)
            except Exception:
                return value

        def _key_matches(candidate: Any, expected: str) -> bool:
            cand_str = str(candidate)
            return cand_str == expected if exact_match else cand_str.lower() == expected.lower()

        def _extract_by_path(node: Any, parts: list[str], out: list[Any]) -> None:
            if parse_nested_json and isinstance(node, str):
                parsed = _maybe_parse_json(node)
                if parsed is not node:
                    node = parsed
            if not parts:
                out.append(node)
                return
            head, tail = parts[0], parts[1:]
            if isinstance(node, dict):
                for k, v in node.items():
                    if _key_matches(k, head):
                        _extract_by_path(v, tail, out)
            elif isinstance(node, (list, tuple)):
                for item in node:
                    _extract_by_path(item, parts, out)

        root = _maybe_parse_json(input_data) if isinstance(input_data, str) else input_data
        results: list[Any] = []
        dot_parts = target_key.split(".") if "." in target_key else []

        def _walk(node: Any) -> None:
            if parse_nested_json and isinstance(node, str):
                parsed = _maybe_parse_json(node)
                if parsed is not node:
                    _walk(parsed)
                    return

            if isinstance(node, dict):
                has_literal_key = any(_key_matches(k, target_key) for k in node)
                for k, v in node.items():
                    if _key_matches(k, target_key):
                        results.append(v)
                    elif dot_parts and not has_literal_key and _key_matches(k, dot_parts[0]):
                        _extract_by_path(v, dot_parts[1:], results)
                    if parse_nested_json and isinstance(v, str):
                        parsed_v = _maybe_parse_json(v)
                        if parsed_v is not v:
                            _walk(parsed_v)
                            continue
                    if isinstance(v, (dict, list, tuple)):
                        _walk(v)
            elif isinstance(node, (list, tuple)):
                for item in node:
                    _walk(item)

        _walk(root)
        return results

    @staticmethod
    @atomicMg.atomic(
        "DataConvertProcess",
        outputList=[atomicMg.param("other_convert_str", types="Any")],
    )
    def other_to_str(input_data: Any):
        """
        其他数据类型强转为字符串
        """
        try:
            return str(input_data)
        except Exception:
            raise ValueError("数据类型不支持强转str!")

    @staticmethod
    @atomicMg.atomic(
        "DataConvertProcess",
        outputList=[atomicMg.param("str_convert_other", types="Any")],
    )
    def str_to_other(input_data: Any, convert_type: StringConvertType = StringConvertType.STR_TO_INT):
        """
        字符串转其他数据类型
        """
        try:
            if convert_type == StringConvertType.STR_TO_INT:
                return int(str(input_data).split(".")[0])
            elif convert_type == StringConvertType.STR_TO_FLOAT:
                return float(input_data)
            elif convert_type == StringConvertType.STR_TO_BOOL:
                if input_data in ["1", "True", "true"]:
                    return True
                elif input_data in ["0", "False", "false"]:
                    return False
                else:
                    return bool(input_data)
            elif convert_type in [
                StringConvertType.STR_TO_LIST,
                StringConvertType.STR_TO_TUPLE,
                StringConvertType.STR_TO_DICT,
            ]:
                return ast.literal_eval(input_data)
        except Exception:
            raise Exception("请输入正确的待转换目标字符串")
