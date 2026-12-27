"""日期时间扩展指令集（5 条指令）.

Clean-room implementation in astronverse-dataprocess:
1. DateTimeExt.date_to_chinese   — 汉字表示日期
2. DateTimeExt.get_common_date   — 常用日期
3. DateTimeExt.get_datetime_list — 获取日期时间列表
4. DateTimeExt.modify_datetime   — 修改日期时间
5. DateTimeExt.is_holiday        — 是否放假
"""

from __future__ import annotations

import calendar
import datetime as _dt
from typing import Any, Dict, Iterable, List, Optional, Sequence, Union

from astronverse.actionlib.atomic import atomicMg

_LOWER_DIGITS = "〇一二三四五六七八九"
_UPPER_DIGITS = "零壹贰叁肆伍陆柒捌玖"

# Built-in China statutory holidays (YYYY-MM-DD -> name) & adjusted workdays (调休) for 2024-2027
_CN_HOLIDAYS: Dict[str, str] = {
    # 2025
    "2025-01-01": "元旦",
    "2025-01-28": "春节", "2025-01-29": "春节", "2025-01-30": "春节", "2025-01-31": "春节",
    "2025-02-01": "春节", "2025-02-02": "春节", "2025-02-03": "春节", "2025-02-04": "春节",
    "2025-04-04": "清明节", "2025-04-05": "清明节", "2025-04-06": "清明节",
    "2025-05-01": "劳动节", "2025-05-02": "劳动节", "2025-05-03": "劳动节", "2025-05-04": "劳动节", "2025-05-05": "劳动节",
    "2025-05-31": "端午节", "2025-06-01": "端午节", "2025-06-02": "端午节",
    "2025-10-01": "国庆节", "2025-10-02": "国庆节", "2025-10-03": "国庆节", "2025-10-04": "国庆节",
    "2025-10-05": "国庆节", "2025-10-06": "中秋节", "2025-10-07": "国庆节", "2025-10-08": "国庆节",
    # 2026
    "2026-01-01": "元旦", "2026-01-02": "元旦", "2026-01-03": "元旦",
    "2026-02-15": "春节", "2026-02-16": "春节", "2026-02-17": "春节", "2026-02-18": "春节",
    "2026-02-19": "春节", "2026-02-20": "春节", "2026-02-21": "春节", "2026-02-22": "春节", "2026-02-23": "春节",
    "2026-04-04": "清明节", "2026-04-05": "清明节", "2026-04-06": "清明节",
    "2026-05-01": "劳动节", "2026-05-02": "劳动节", "2026-05-03": "劳动节", "2026-05-04": "劳动节", "2026-05-05": "劳动节",
    "2026-06-19": "端午节", "2026-06-20": "端午节", "2026-06-21": "端午节",
    "2026-09-25": "中秋节", "2026-09-26": "中秋节", "2026-09-27": "中秋节",
    "2026-10-01": "国庆节", "2026-10-02": "国庆节", "2026-10-03": "国庆节", "2026-10-04": "国庆节",
    "2026-10-05": "国庆节", "2026-10-06": "国庆节", "2026-10-07": "国庆节",
    # 2027
    "2027-01-01": "元旦",
    "2027-05-01": "劳动节",
    "2027-10-01": "国庆节", "2027-10-02": "国庆节", "2027-10-03": "国庆节",
}

_CN_ADJUSTED_WORKDAYS = {
    "2025-01-26", "2025-02-08", "2025-04-27", "2025-09-28", "2025-10-11",
    "2026-01-04", "2026-02-14", "2026-02-28", "2026-05-09", "2026-09-20", "2026-10-10",
}


def _parse_dt(val: Optional[Union[str, _dt.date, _dt.datetime]]) -> _dt.datetime:
    if val is None or (isinstance(val, str) and val.strip().lower() in ("", "now", "today")):
        return _dt.datetime.now()
    if isinstance(val, _dt.datetime):
        return val
    if isinstance(val, _dt.date):
        return _dt.datetime(val.year, val.month, val.day)
    s = str(val).strip().replace("年", "-").replace("月", "-").replace("日", "").replace("/", "-")
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d",
        "%Y%m%d",
    ):
        try:
            return _dt.datetime.strptime(s, fmt)
        except ValueError:
            continue
    return _dt.datetime.fromisoformat(s)


def _num_to_cn_1_31(n: int, upper: bool = False) -> str:
    digits = _UPPER_DIGITS if upper else _LOWER_DIGITS
    ten = "拾" if upper else "十"
    if n < 10:
        return (digits[0] + digits[n]) if upper else digits[n]
    q, r = divmod(n, 10)
    if q == 1:
        lead = (digits[1] + ten) if upper else ten
    else:
        lead = digits[q] + ten
    return lead + (digits[r] if r > 0 else "")


def _add_months(dt: _dt.datetime, months: int) -> _dt.datetime:
    total_months = dt.year * 12 + (dt.month - 1) + months
    year, month_zero = divmod(total_months, 12)
    month = month_zero + 1
    max_day = calendar.monthrange(year, month)[1]
    return dt.replace(year=year, month=month, day=min(dt.day, max_day))


class DateTimeExt:
    """日期时间扩展指令集（5 条）."""

    # 1. 汉字表示日期
    @staticmethod
    @atomicMg.atomic("DateTimeExt", inputList=[], outputList=[atomicMg.param("chinese_date", types="Str")])
    def date_to_chinese(
        date_value: Optional[Union[str, _dt.date, _dt.datetime]] = None,
        style: str = "lower",
        zero_char: str = "〇",
    ) -> str:
        dt = _parse_dt(date_value)
        upper = str(style or "lower").strip().lower() in ("upper", "大写", "financial")
        digits = _UPPER_DIGITS if upper else (str(zero_char or "〇")[0] + _LOWER_DIGITS[1:])
        year_cn = "".join(digits[int(ch)] for ch in f"{dt.year:04d}")
        month_cn = _num_to_cn_1_31(dt.month, upper=upper)
        day_cn = _num_to_cn_1_31(dt.day, upper=upper)
        return f"{year_cn}年{month_cn}月{day_cn}日"

    # 2. 常用日期
    @staticmethod
    @atomicMg.atomic("DateTimeExt", inputList=[], outputList=[atomicMg.param("date_str", types="Str")])
    def get_common_date(
        preset: str = "today",
        base_date: Optional[Union[str, _dt.date, _dt.datetime]] = None,
        date_format: str = "%Y-%m-%d",
    ) -> str:
        base = _parse_dt(base_date).date()
        p = str(preset or "today").strip().lower()
        mapping = {
            "today": base,
            "今天": base,
            "yesterday": base - _dt.timedelta(days=1),
            "昨天": base - _dt.timedelta(days=1),
            "tomorrow": base + _dt.timedelta(days=1),
            "明天": base + _dt.timedelta(days=1),
            "week_start": base - _dt.timedelta(days=base.weekday()),
            "本周一": base - _dt.timedelta(days=base.weekday()),
            "week_end": base + _dt.timedelta(days=6 - base.weekday()),
            "本周日": base + _dt.timedelta(days=6 - base.weekday()),
            "last_week_start": base - _dt.timedelta(days=base.weekday() + 7),
            "上周一": base - _dt.timedelta(days=base.weekday() + 7),
            "last_week_end": base - _dt.timedelta(days=base.weekday() + 1),
            "上周日": base - _dt.timedelta(days=base.weekday() + 1),
            "month_start": base.replace(day=1),
            "月初": base.replace(day=1),
            "month_end": base.replace(day=calendar.monthrange(base.year, base.month)[1]),
            "月末": base.replace(day=calendar.monthrange(base.year, base.month)[1]),
            "year_start": _dt.date(base.year, 1, 1),
            "年初": _dt.date(base.year, 1, 1),
            "year_end": _dt.date(base.year, 12, 31),
            "年末": _dt.date(base.year, 12, 31),
        }
        if p in ("last_month_start", "上月初"):
            prev_last = base.replace(day=1) - _dt.timedelta(days=1)
            target = prev_last.replace(day=1)
        elif p in ("last_month_end", "上月末"):
            target = base.replace(day=1) - _dt.timedelta(days=1)
        elif p in ("quarter_start", "季初"):
            q_month = ((base.month - 1) // 3) * 3 + 1
            target = _dt.date(base.year, q_month, 1)
        elif p in ("quarter_end", "季末"):
            q_end_month = ((base.month - 1) // 3) * 3 + 3
            target = _dt.date(base.year, q_end_month, calendar.monthrange(base.year, q_end_month)[1])
        elif p in mapping:
            target = mapping[p]
        else:
            raise ValueError(f"Unsupported common date preset: {preset!r}")
        return target.strftime(date_format)

    # 3. 获取日期时间列表
    @staticmethod
    @atomicMg.atomic("DateTimeExt", inputList=[], outputList=[atomicMg.param("datetime_list", types="List")])
    def get_datetime_list(
        start: Union[str, _dt.date, _dt.datetime],
        end: Union[str, _dt.date, _dt.datetime],
        step: int = 1,
        unit: str = "days",
        date_format: str = "%Y-%m-%d",
        inclusive: bool = True,
    ) -> List[str]:
        s_dt = _parse_dt(start)
        e_dt = _parse_dt(end)
        st = int(step)
        if st <= 0:
            raise ValueError("step must be a positive integer")
        u = str(unit or "days").strip().lower()
        out: List[str] = []
        cur = s_dt
        while (cur <= e_dt) if inclusive else (cur < e_dt):
            out.append(cur.strftime(date_format))
            if u in ("day", "days", "天"):
                cur += _dt.timedelta(days=st)
            elif u in ("week", "weeks", "周"):
                cur += _dt.timedelta(weeks=st)
            elif u in ("hour", "hours", "小时"):
                cur += _dt.timedelta(hours=st)
            elif u in ("minute", "minutes", "分钟"):
                cur += _dt.timedelta(minutes=st)
            elif u in ("second", "seconds", "秒"):
                cur += _dt.timedelta(seconds=st)
            elif u in ("month", "months", "月"):
                cur = _add_months(cur, st)
            else:
                raise ValueError(f"Unsupported unit: {unit!r}")
        return out

    # 4. 修改日期时间
    @staticmethod
    @atomicMg.atomic("DateTimeExt", inputList=[], outputList=[atomicMg.param("modified", types="Str")])
    def modify_datetime(
        date_value: Optional[Union[str, _dt.date, _dt.datetime]] = None,
        years: int = 0,
        months: int = 0,
        weeks: int = 0,
        days: int = 0,
        hours: int = 0,
        minutes: int = 0,
        seconds: int = 0,
        date_format: str = "%Y-%m-%d %H:%M:%S",
    ) -> str:
        dt = _parse_dt(date_value)
        total_months = int(years or 0) * 12 + int(months or 0)
        if total_months != 0:
            dt = _add_months(dt, total_months)
        dt += _dt.timedelta(
            weeks=int(weeks or 0),
            days=int(days or 0),
            hours=int(hours or 0),
            minutes=int(minutes or 0),
            seconds=int(seconds or 0),
        )
        return dt.strftime(date_format)

    # 5. 是否放假
    @staticmethod
    @atomicMg.atomic("DateTimeExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def is_holiday(
        date_value: Optional[Union[str, _dt.date, _dt.datetime]] = None,
        extra_holidays: Optional[Sequence[str]] = None,
        extra_workdays: Optional[Sequence[str]] = None,
    ) -> Dict[str, Any]:
        d = _parse_dt(date_value).date()
        key = d.strftime("%Y-%m-%d")
        is_weekend = d.weekday() >= 5

        if extra_workdays and key in set(extra_workdays):
            return {"date": key, "is_holiday": False, "is_workday": True, "is_weekend": is_weekend, "holiday_name": ""}
        if extra_holidays and key in set(extra_holidays):
            return {"date": key, "is_holiday": True, "is_workday": False, "is_weekend": is_weekend, "holiday_name": "自定义节假日"}

        # Try optional chinese_calendar library if installed
        try:
            import chinese_calendar  # type: ignore

            on_holiday, holiday_name = chinese_calendar.get_holiday_detail(d)
            return {
                "date": key,
                "is_holiday": bool(on_holiday),
                "is_workday": not bool(on_holiday),
                "is_weekend": is_weekend,
                "holiday_name": str(holiday_name or ""),
            }
        except Exception:
            pass

        if key in _CN_ADJUSTED_WORKDAYS:
            return {"date": key, "is_holiday": False, "is_workday": True, "is_weekend": is_weekend, "holiday_name": "调休上班"}
        if key in _CN_HOLIDAYS:
            return {"date": key, "is_holiday": True, "is_workday": False, "is_weekend": is_weekend, "holiday_name": _CN_HOLIDAYS[key]}
        return {
            "date": key,
            "is_holiday": is_weekend,
            "is_workday": not is_weekend,
            "is_weekend": is_weekend,
            "holiday_name": "周末" if is_weekend else "",
        }
