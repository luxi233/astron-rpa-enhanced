"""Unit tests for DateTimeExt (5 datetime extension instructions)."""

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

from astronverse.dataprocess.datetime_ext import DateTimeExt  # noqa: E402


class TestDateTimeExt(unittest.TestCase):
    def test_all_5_datetime_ext_instructions(self):
        # 1. date_to_chinese
        self.assertEqual(
            DateTimeExt.date_to_chinese(date_value="2026-12-27", style="lower"),
            "二〇二六年十二月二十七日",
        )
        self.assertEqual(
            DateTimeExt.date_to_chinese(date_value="2026-01-05", style="upper"),
            "贰零贰陆年零壹月零伍日",
        )

        # 2. get_common_date
        self.assertEqual(DateTimeExt.get_common_date(preset="yesterday", base_date="2026-03-01"), "2026-02-28")
        self.assertEqual(DateTimeExt.get_common_date(preset="month_end", base_date="2026-02-10"), "2026-02-28")
        self.assertEqual(DateTimeExt.get_common_date(preset="quarter_start", base_date="2026-08-15"), "2026-07-01")

        # 3. get_datetime_list
        days = DateTimeExt.get_datetime_list(start="2026-01-01", end="2026-01-05", step=2, unit="days")
        self.assertEqual(days, ["2026-01-01", "2026-01-03", "2026-01-05"])
        months = DateTimeExt.get_datetime_list(start="2026-01-31", end="2026-03-31", step=1, unit="months")
        self.assertEqual(months, ["2026-01-31", "2026-02-28", "2026-03-28"])

        # 4. modify_datetime
        m = DateTimeExt.modify_datetime(
            date_value="2026-01-31 10:00:00",
            months=1,
            days=2,
            hours=3,
            date_format="%Y-%m-%d %H:%M:%S",
        )
        self.assertEqual(m, "2026-03-02 13:00:00")

        # 5. is_holiday
        h1 = DateTimeExt.is_holiday(date_value="2026-10-01")
        self.assertTrue(h1["is_holiday"])
        self.assertEqual(h1["holiday_name"], "国庆节")

        h2 = DateTimeExt.is_holiday(date_value="2026-10-10")  # 调休上班周六
        self.assertFalse(h2["is_holiday"])
        self.assertTrue(h2["is_workday"])

        h3 = DateTimeExt.is_holiday(date_value="2026-12-28")  # 周一工作日
        self.assertFalse(h3["is_holiday"])


if __name__ == "__main__":
    unittest.main()
