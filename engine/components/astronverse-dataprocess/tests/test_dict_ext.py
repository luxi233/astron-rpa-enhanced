"""Unit tests for DictExt (6 dictionary extension instructions)."""

import json
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
for extra in (
    ROOT / "engine/shared/astronverse-baseline/src",
    ROOT / "engine/shared/astronverse-actionlib/src",
    ROOT / "engine/components/astronverse-dataprocess/src",
):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

for mod_name in ("keyring", "loguru"):
    if mod_name not in sys.modules:
        stub = types.ModuleType(mod_name)
        if mod_name == "loguru":
            stub.logger = types.SimpleNamespace(
                info=lambda *a, **k: None,
                warning=lambda *a, **k: None,
                error=lambda *a, **k: None,
                debug=lambda *a, **k: None,
            )
        sys.modules[mod_name] = stub

from astronverse.dataprocess.dict_ext import DictExt  # noqa: E402


class TestDictExt(unittest.TestCase):
    def test_all_6_dict_ext_instructions(self):
        # 1. merge_dicts (shallow & deep)
        m1 = DictExt.merge_dicts(dict_a={"a": 1, "b": {"x": 1}}, dict_b={"b": {"y": 2}, "c": 3}, deep=True)
        self.assertEqual(m1, {"a": 1, "b": {"x": 1, "y": 2}, "c": 3})
        m2 = DictExt.merge_dicts(dict_a={"a": 1}, dict_b={"a": 2, "b": 3}, overwrite=False)
        self.assertEqual(m2, {"a": 1, "b": 3})

        # 2. clear_dict
        d = {"k": "v"}
        res = DictExt.clear_dict(data=d, in_place=True)
        self.assertEqual(res, {})
        self.assertEqual(d, {})

        # 3. strip_dict_keys
        sk = DictExt.strip_dict_keys(data={" name ": "Alice", " nested ": {" age ": 30}}, recursive=True)
        self.assertEqual(sk, {"name": "Alice", "nested": {"age": 30}})

        # 4. strip_dict_values
        sv = DictExt.strip_dict_values(data={"name": "  Alice  ", "tags": [" a ", "b "], "n": 1}, recursive=True)
        self.assertEqual(sv, {"name": "Alice", "tags": ["a", "b"], "n": 1})

        # 5. has_key
        sample = {"user": {"profile": {"email": "a@b.com"}}}
        self.assertTrue(DictExt.has_key(data=sample, target_key="user"))
        self.assertFalse(DictExt.has_key(data=sample, target_key="missing"))
        self.assertTrue(DictExt.has_key(data=sample, target_key="user.profile.email", nested_sep="."))
        self.assertFalse(DictExt.has_key(data=sample, target_key="user.profile.phone", nested_sep="."))

        # 6. format_dict_to_text
        kv = DictExt.format_dict_to_text(data={"b": 2, "a": 1}, fmt="kv", kv_separator="=", item_separator="; ", sort_keys=True)
        self.assertEqual(kv, "a=1; b=2")
        js = DictExt.format_dict_to_text(data={"姓名": "张三", "年龄": 28}, fmt="json")
        self.assertEqual(json.loads(js), {"姓名": "张三", "年龄": 28})


if __name__ == "__main__":
    unittest.main()
