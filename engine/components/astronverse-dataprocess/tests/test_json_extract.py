"""Unit tests for DataConvertProcess.json_extract."""

from __future__ import annotations

import json
import sys
import types
import unittest
from pathlib import Path

for _mod_name in ("keyring", "loguru", "dateutil", "dateutil.parser"):
    if _mod_name not in sys.modules:
        try:
            __import__(_mod_name)
        except ModuleNotFoundError:
            _stub = types.ModuleType(_mod_name)
            if _mod_name == "loguru":
                _stub.logger = types.SimpleNamespace(
                    info=lambda *a, **k: None,
                    warning=lambda *a, **k: None,
                    error=lambda *a, **k: None,
                    debug=lambda *a, **k: None,
                )
            sys.modules[_mod_name] = _stub

REPO_ROOT = Path(__file__).resolve().parents[4]
for _rel in (
    "engine/shared/astronverse-baseline/src",
    "engine/shared/astronverse-actionlib/src",
    "engine/components/astronverse-dataprocess/src",
):
    _p = str(REPO_ROOT / _rel)
    if _p not in sys.path:
        sys.path.insert(0, _p)

from astronverse.dataprocess.dataconvert import DataConvertProcess  # noqa: E402


class TestJsonExtract(unittest.TestCase):
    def test_official_example_list_of_dicts(self) -> None:
        data = [{"a": "1", "b": "2"}, {"b": 3}]
        self.assertEqual(DataConvertProcess.json_extract(input_data=data, key_name="b"), ["2", 3])

    def test_top_level_json_string_and_nested_json_string(self) -> None:
        payload = json.dumps(
            {
                "code": 0,
                "body": json.dumps({"items": [{"price": 19.9}, {"price": 29.9}]}),
            }
        )
        self.assertEqual(DataConvertProcess.json_extract(input_data=payload, key_name="price"), [19.9, 29.9])
        self.assertEqual(
            DataConvertProcess.json_extract(input_data=payload, key_name="price", parse_nested_json=False),
            [],
        )

    def test_case_insensitive_and_dot_path(self) -> None:
        data = {
            "User": {"Email": "a@example.com"},
            "items": [{"user": {"email": "b@example.com"}}],
        }
        self.assertEqual(
            DataConvertProcess.json_extract(input_data=data, key_name="user.email", exact_match=True),
            ["b@example.com"],
        )
        self.assertEqual(
            DataConvertProcess.json_extract(input_data=data, key_name="user.email", exact_match=False),
            ["a@example.com", "b@example.com"],
        )

    def test_literal_dotted_key_preferred(self) -> None:
        data = {"a.b": 42, "nested": {"a.b": 99}}
        self.assertEqual(DataConvertProcess.json_extract(input_data=data, key_name="a.b"), [42, 99])

    def test_none_missing_and_empty_key(self) -> None:
        self.assertEqual(DataConvertProcess.json_extract(input_data=None, key_name="x"), [])
        self.assertEqual(DataConvertProcess.json_extract(input_data={"a": 1}, key_name="not_found"), [])
        with self.assertRaises(ValueError):
            DataConvertProcess.json_extract(input_data={"a": 1}, key_name="   ")


if __name__ == "__main__":
    unittest.main()
