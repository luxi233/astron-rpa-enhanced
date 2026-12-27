"""Unit tests for DataFrameExt (33 DataFrame table extension instructions)."""

import os
import sqlite3
import sys
import tempfile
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

import pandas as pd  # noqa: E402
from astronverse.dataprocess.dataframe_ext import DataFrameExt  # noqa: E402


class TestDataFrameExt(unittest.TestCase):
    def setUp(self):
        self.sample_rows = [
            {"dept": "A", "name": "Alice", "score": 80, "bonus": 10},
            {"dept": "A", "name": "Bob", "score": 90, "bonus": 20},
            {"dept": "B", "name": "Carol", "score": 70, "bonus": 15},
            {"dept": "B", "name": "Dave", "score": 100, "bonus": 25},
        ]
        self.df = DataFrameExt.create_dataframe(data=self.sample_rows)

    def test_create_rename_add_copy_index_columns_info(self):
        df2 = DataFrameExt.create_dataframe(
            data=[["k", "v"], [1, 10], [2, 20]], first_row_as_header=True
        )
        self.assertEqual(DataFrameExt.get_columns(df=df2), ["k", "v"])

        renamed = DataFrameExt.rename_columns(df=df2, old_name="v", new_name="val")
        self.assertEqual(DataFrameExt.get_columns(df=renamed), ["k", "val"])

        added = DataFrameExt.add_column(
            df=renamed, column_name="double", value="val * 2", is_expression=True
        )
        self.assertEqual(added["double"].tolist(), [20, 40])

        copied = DataFrameExt.copy_column(
            df=added, source_column="val", target_column="val_copy", position=1
        )
        self.assertEqual(DataFrameExt.get_columns(df=copied), ["k", "val_copy", "val", "double"])

        indexed = DataFrameExt.set_index(df=copied, columns="k")
        self.assertEqual(indexed.index.name, "k")
        reset = DataFrameExt.reset_index(df=indexed, drop=False)
        self.assertIn("k", reset.columns)

        info = DataFrameExt.get_info(df=reset)
        self.assertEqual(info["rows"], 2)
        self.assertEqual(info["cols"], 4)

    def test_fillna_lists_dedup_sort_select(self):
        df_na = DataFrameExt.create_dataframe(
            data=[
                {"a": 1.0, "b": "x"},
                {"a": None, "b": None},
                {"a": 3.0, "b": "x"},
                {"a": 1.0, "b": "x"},
            ]
        )
        filled = DataFrameExt.fill_na(df=df_na, method="mean", columns=["a"])
        self.assertAlmostEqual(filled.loc[1, "a"], (1.0 + 3.0 + 1.0) / 3.0)
        filled = DataFrameExt.fill_na(df=filled, value="N/A", columns=["b"])
        self.assertEqual(filled.loc[1, "b"], "N/A")

        as_list = DataFrameExt.to_list(df=filled, include_header=True)
        self.assertEqual(as_list[0], ["a", "b"])
        self.assertEqual(len(as_list), 5)

        col_list = DataFrameExt.column_to_list(df=filled, column="b", unique=True)
        self.assertEqual(col_list, ["x", "N/A"])

        deduped = DataFrameExt.drop_duplicates(df=filled, subset=["a", "b"])
        self.assertEqual(len(deduped), 3)

        sorted_df = DataFrameExt.sort_values(df=deduped, by="a", ascending=False, reset_index=True)
        self.assertEqual(sorted_df.loc[0, "a"], 3.0)

        sub = DataFrameExt.select_columns(df=sorted_df, columns=["b"])
        self.assertEqual(list(sub.columns), ["b"])

    def test_groupby_concat_merge(self):
        g_mean = DataFrameExt.groupby_mean(df=self.df, by="dept", agg_columns=["score"])
        self.assertEqual(dict(zip(g_mean["dept"], g_mean["score"])), {"A": 85.0, "B": 85.0})

        g_sum = DataFrameExt.groupby_sum(df=self.df, by="dept", agg_columns=["score"])
        self.assertEqual(dict(zip(g_sum["dept"], g_sum["score"])), {"A": 170, "B": 170})

        g_max = DataFrameExt.groupby_max(df=self.df, by="dept", agg_columns=["score"])
        self.assertEqual(dict(zip(g_max["dept"], g_max["score"])), {"A": 90, "B": 100})

        g_min = DataFrameExt.groupby_min(df=self.df, by="dept", agg_columns=["score"])
        self.assertEqual(dict(zip(g_min["dept"], g_min["score"])), {"A": 80, "B": 70})

        conc = DataFrameExt.concat_dataframes(dataframes=[self.df.iloc[:2], self.df.iloc[2:]])
        self.assertEqual(len(conc), 4)

        right = DataFrameExt.create_dataframe(data=[{"dept": "A", "loc": "SH"}, {"dept": "B", "loc": "BJ"}])
        merged = DataFrameExt.merge_dataframes(left_df=self.df, right_df=right, how="left", on="dept")
        self.assertEqual(merged.loc[0, "loc"], "SH")
        self.assertEqual(merged.loc[3, "loc"], "BJ")

    def test_datetime_apply_filter_type(self):
        df = DataFrameExt.create_dataframe(
            data=[
                {"id": "1", "dt": "2026/01/05", "val": 10, "tag": "alpha"},
                {"id": "2", "dt": "2026/02/15", "val": 25, "tag": "beta"},
                {"id": "3", "dt": "2026/03/20", "val": 40, "tag": "alpha_2"},
            ]
        )
        df_dt = DataFrameExt.to_datetime(df=df, columns="dt", output_format="%Y-%m-%d")
        self.assertEqual(df_dt.loc[0, "dt"], "2026-01-05")

        df_typed = DataFrameExt.change_column_type(df=df_dt, columns="id", target_type="int")
        self.assertEqual(int(df_typed.loc[2, "id"]), 3)

        df_applied = DataFrameExt.apply_func(
            df=df_typed, transform_func="lambda x: x * 2", column="val", target_column="val2"
        )
        self.assertEqual(df_applied["val2"].tolist(), [20, 50, 80])

        f1 = DataFrameExt.filter_single(df=df_applied, column="tag", operator="contains", value="alpha")
        self.assertEqual(len(f1), 2)

        f2 = DataFrameExt.filter_multi(
            df=df_applied,
            conditions=[
                {"column": "tag", "operator": "contains", "value": "alpha"},
                {"column": "val", "operator": ">=", "value": 30},
            ],
            logic="and",
        )
        self.assertEqual(len(f2), 1)
        self.assertEqual(int(f2.loc[0, "id"]), 3)

    def test_io_excel_csv_html_and_sqlite_db(self):
        with tempfile.TemporaryDirectory() as tmp:
            xlsx_path = os.path.join(tmp, "out.xlsx")
            csv_path = os.path.join(tmp, "out.csv")
            html_path = os.path.join(tmp, "out.html")
            db_path = os.path.join(tmp, "test.db")

            DataFrameExt.export_excel(df=self.df, output_path=xlsx_path)
            df_xl = DataFrameExt.read_excel(file_path=xlsx_path)
            self.assertEqual(len(df_xl), 4)

            DataFrameExt.export_csv(df=self.df, output_path=csv_path)
            df_csv = DataFrameExt.read_csv(file_path=csv_path)
            self.assertEqual(len(df_csv), 4)

            html_str = DataFrameExt.export_html(df=self.df)
            self.assertIn("<table", html_str)
            DataFrameExt.export_html(df=self.df, output_path=html_path)
            self.assertTrue(os.path.exists(html_path))

            ins = DataFrameExt.batch_insert_database(
                df=self.df, connection=db_path, table_name="scores", if_exists="replace"
            )
            self.assertEqual(ins["inserted_rows"], 4)

            df_db = DataFrameExt.read_database(connection=db_path, sql="SELECT * FROM scores ORDER BY score DESC")
            self.assertEqual(df_db.loc[0, "name"], "Dave")

            upd_df = DataFrameExt.create_dataframe(
                data=[
                    {"dept": "A", "name": "Alice", "score": 95, "bonus": 30},
                    {"dept": "C", "name": "Eve", "score": 88, "bonus": 18},
                ]
            )
            upd = DataFrameExt.update_database(
                df=upd_df,
                connection=db_path,
                table_name="scores",
                key_columns=["name"],
                update_columns=["score", "bonus"],
                upsert=True,
            )
            self.assertEqual(upd["updated_rows"], 1)
            self.assertEqual(upd["inserted_rows"], 1)

            df_after = DataFrameExt.read_database(connection=db_path, sql="scores")
            self.assertEqual(len(df_after), 5)
            alice_score = int(df_after.loc[df_after["name"] == "Alice", "score"].iloc[0])
            self.assertEqual(alice_score, 95)


if __name__ == "__main__":
    unittest.main()
