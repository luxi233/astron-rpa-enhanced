"""Unit tests for ListExt (24 list extension instructions)."""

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

from astronverse.dataprocess.list_ext import ListExt  # noqa: E402


class TestListExt(unittest.TestCase):
    def test_1d_and_stats_operations(self):
        # 1. get_extrema
        ext = ListExt.get_extrema(items=[3, 10, -2, "N/A", 7])
        self.assertEqual(ext["max"], 10)
        self.assertEqual(ext["min"], -2)
        self.assertEqual(ListExt.get_extrema(items=[3, 10, -2], mode="max"), 10)

        # 2. list_to_dict_keys
        self.assertEqual(ListExt.list_to_dict_keys(keys=["a", "b"], default_value=0), {"a": 0, "b": 0})
        self.assertEqual(ListExt.list_to_dict_keys(keys=["a", "b"], values=[1, 2]), {"a": 1, "b": 2})

        # 3. filter_empty_items
        self.assertEqual(ListExt.filter_empty_items(items=[None, "", "  ", [], {}, 0, "ok"]), [0, "ok"])

        # 4. strip_text_items
        self.assertEqual(ListExt.strip_text_items(items=["  a ", " b\n", 123]), ["a", "b", 123])

        # 6, 7. flatten_list & reshape_1d_to_2d
        self.assertEqual(ListExt.flatten_list(items=[1, [2, [3, 4]], 5]), [1, 2, 3, 4, 5])
        self.assertEqual(
            ListExt.reshape_1d_to_2d(items=[1, 2, 3, 4, 5], cols=2, pad_last=True, pad_value=0),
            [[1, 2], [3, 4], [5, 0]],
        )

        # 9, 10, 15. sum_list, count_items, average_list
        self.assertEqual(ListExt.sum_list(items=[1, 2, 3, "x"]), 6)
        self.assertEqual(ListExt.count_items(items=["a", "b", "a"], target="a"), 2)
        self.assertEqual(ListExt.count_items(items=["a", "b", "a"], count_all=True), {"a": 2, "b": 1})
        self.assertAlmostEqual(ListExt.average_list(items=[10, 20, 30, "x"]), 20.0)

        # 11. zip_lists
        self.assertEqual(
            ListExt.zip_lists(lists=[[1, 2], ["a", "b", "c"]], fill_missing=True, fill_value=None),
            [[1, "a"], [2, "b"], [None, "c"]],
        )

        # 14, 17, 19. copy_list, slice_list, replace_items
        orig = [[1, 2], [3, 4]]
        copied = ListExt.copy_list(items=orig, deep=True)
        copied[0].append(99)
        self.assertEqual(orig[0], [1, 2])
        self.assertEqual(ListExt.slice_list(items=[0, 1, 2, 3, 4], start=1, end=4), [1, 2, 3])
        self.assertEqual(ListExt.replace_items(items=["a", "b", "a"], old_value="a", new_value="z", max_replacements=1), ["z", "b", "a"])

        # 23, 24. convert_item_types, contains_item
        self.assertEqual(ListExt.convert_item_types(items=["1", "2.0", "3"], target_type="int"), [1, 2, 3])
        self.assertEqual(ListExt.convert_item_types(items=["true", "0", "yes"], target_type="bool"), [True, False, True])
        c_res = ListExt.contains_item(items=["Apple", "Banana", "Apricot"], target="ap", match_mode="substring", case_sensitive=False)
        self.assertTrue(c_res["contains"])
        self.assertEqual(c_res["indices"], [0, 2])

    def test_2d_and_nested_operations(self):
        matrix = [
            ["name", "dept", "score"],
            ["Alice", "R&D", 90],
            ["Bob", "Sales", 80],
            ["Alice", "R&D", 95],
        ]

        # 5. transpose_list
        self.assertEqual(ListExt.transpose_list(matrix=[[1, 2], [3, 4, 5]], fill_value=0), [[1, 3], [2, 4], [0, 5]])

        # 8. replace_text_nested
        self.assertEqual(ListExt.replace_text_nested(items=[["foo-1", "foo-2"]], old="foo", new="bar"), [["bar-1", "bar-2"]])

        # 12, 13, 18. delete_2d_column, get_2d_column, add_2d_column
        self.assertEqual(ListExt.get_2d_column(matrix=matrix, col_index=0), ["name", "Alice", "Bob", "Alice"])
        deleted = ListExt.delete_2d_column(matrix=matrix, col_index=1)
        self.assertEqual(deleted[1], ["Alice", 90])
        added = ListExt.add_2d_column(matrix=deleted, column_values=["tag", "t1", "t2", "t3"], col_index=1)
        self.assertEqual(added[1], ["Alice", "t1", 90])

        # 16. deduplicate_2d_by_column
        dedup_first = ListExt.deduplicate_2d_by_column(matrix=matrix[1:], col_index=0, keep="first")
        self.assertEqual(len(dedup_first), 2)
        self.assertEqual(dedup_first[0][2], 90)
        dedup_last = ListExt.deduplicate_2d_by_column(matrix=matrix[1:], col_index=0, keep="last")
        self.assertEqual(dedup_last[1][2], 95)

        # 20. filter_2d_list
        flt = ListExt.filter_2d_list(matrix=matrix, col_index=2, operator=">=", value=90, has_header=True)
        self.assertEqual(len(flt), 3)
        self.assertEqual(flt[0], ["name", "dept", "score"])

        # 21. group_2d_list
        grp = ListExt.group_2d_list(matrix=matrix, col_index=1, has_header=True)
        self.assertEqual(len(grp["R&D"]), 2)
        self.assertEqual(len(grp["Sales"]), 1)

        # 22. sort_2d_list
        srt = ListExt.sort_2d_list(matrix=matrix, col_index=2, descending=True, numeric=True, has_header=True)
        self.assertEqual([r[2] for r in srt[1:]], [95, 90, 80])


if __name__ == "__main__":
    unittest.main()
