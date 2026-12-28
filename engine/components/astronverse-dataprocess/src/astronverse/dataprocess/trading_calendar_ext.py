"""Chinese Financial/Securities Trading Calendar atomics (A-share market vs Bank/Gov workday & custom special days)."""

from __future__ import annotations

import datetime as _dt
from typing import Any

from astronverse.actionlib import AtomicLevel
from astronverse.actionlib.atomic import atomicMg
from astronverse.dataprocess.datetime_ext import _CN_ADJUSTED_WORKDAYS, _CN_HOLIDAYS, _parse_dt


def _parse_date_set(items: Any) -> set[str]:
    if not items:
        return set()
    if isinstance(items, str):
        raw = [x.strip() for x in items.replace(";", ",").split(",") if x.strip()]
    else:
        raw = [str(x).strip() for x in items if str(x).strip()]
    return {_parse_dt(x).date().strftime("%Y-%m-%d") for x in raw}


def _check_day_open(
    d: _dt.date,
    *,
    market: str = "CN_A",
    extra_holidays: set[str] | None = None,
    extra_workdays: set[str] | None = None,
) -> tuple[bool, str]:
    """Return (is_open, reason).

    - ``CN_A`` (A-share / securities exchange): closed on ALL weekends (even statutory adjusted workdays) and statutory holidays.
    - ``CN_BANK`` (banking / enterprise workday): open on statutory adjusted weekend workdays, closed on regular weekends and holidays.
    """
    key = d.strftime("%Y-%m-%d")
    is_weekend = d.weekday() >= 5
    mkt = str(market or "CN_A").strip().upper()

    if extra_workdays and key in extra_workdays:
        return True, "自定义开市/工作日"
    if extra_holidays and key in extra_holidays:
        return False, "自定义休市/节假日"
    if key in _CN_HOLIDAYS:
        return False, _CN_HOLIDAYS[key]

    if mkt in ("CN_A", "SSE", "SZSE", "A_SHARE", "SECURITIES"):
        if is_weekend:
            return False, "周末休市(调休亦休市)" if key in _CN_ADJUSTED_WORKDAYS else "周末休市"
        return True, "A股交易日"

    # CN_BANK / enterprise workday
    if key in _CN_ADJUSTED_WORKDAYS:
        return True, "法定调休工作日"
    if is_weekend:
        return False, "周末非工作日"
    return True, "正常工作日"


class TradingCalendarExt:
    """Financial & securities trading calendar atomics for clearing, valuation, treasury, and settlement RPA."""

    @staticmethod
    @atomicMg.atomic(
        "TradingCalendarExt",
        inputList=[
            atomicMg.param("date_value", types="Str", required=False),
            atomicMg.param("market", types="Str", required=False),
            atomicMg.param("extra_holidays", types="Any", required=False, level=AtomicLevel.ADVANCED),
            atomicMg.param("extra_workdays", types="Any", required=False, level=AtomicLevel.ADVANCED),
        ],
        outputList=[atomicMg.param("trading_info", types="Dict")],
    )
    def is_trading_day(
        date_value: str = "",
        market: str = "CN_A",
        extra_holidays: list[str] | str | None = None,
        extra_workdays: list[str] | str | None = None,
    ) -> dict[str, Any]:
        """Check whether a date is an open trading day (CN_A securities vs CN_BANK workday)."""
        d = _parse_dt(date_value).date()
        is_open, reason = _check_day_open(
            d,
            market=market,
            extra_holidays=_parse_date_set(extra_holidays),
            extra_workdays=_parse_date_set(extra_workdays),
        )
        return {
            "date": d.strftime("%Y-%m-%d"),
            "weekday": d.weekday() + 1,
            "market": str(market or "CN_A").strip().upper(),
            "is_trading_day": is_open,
            "reason": reason,
        }

    @staticmethod
    @atomicMg.atomic(
        "TradingCalendarExt",
        inputList=[
            atomicMg.param("date_value", types="Str", required=False),
            atomicMg.param("offset_days", types="Int"),
            atomicMg.param("market", types="Str", required=False),
            atomicMg.param("date_format", types="Str", required=False, level=AtomicLevel.ADVANCED),
            atomicMg.param("extra_holidays", types="Any", required=False, level=AtomicLevel.ADVANCED),
            atomicMg.param("extra_workdays", types="Any", required=False, level=AtomicLevel.ADVANCED),
        ],
        outputList=[atomicMg.param("offset_result", types="Dict")],
    )
    def get_offset_trading_day(
        date_value: str = "",
        offset_days: int = 1,
        market: str = "CN_A",
        date_format: str = "%Y-%m-%d",
        extra_holidays: list[str] | str | None = None,
        extra_workdays: list[str] | str | None = None,
    ) -> dict[str, Any]:
        """Compute T+N or T-N trading day (offset_days > 0 forward, < 0 backward, 0 nearest current/next trading day)."""
        base = _parse_dt(date_value).date()
        n = int(offset_days)
        eh = _parse_date_set(extra_holidays)
        ew = _parse_date_set(extra_workdays)

        cur = base
        if n == 0:
            while not _check_day_open(cur, market=market, extra_holidays=eh, extra_workdays=ew)[0]:
                cur += _dt.timedelta(days=1)
        else:
            step = 1 if n > 0 else -1
            remaining = abs(n)
            while remaining > 0:
                cur += _dt.timedelta(days=step)
                if _check_day_open(cur, market=market, extra_holidays=eh, extra_workdays=ew)[0]:
                    remaining -= 1

        return {
            "base_date": base.strftime(date_format),
            "offset_days": n,
            "market": str(market or "CN_A").strip().upper(),
            "target_date": cur.strftime(date_format),
            "calendar_days_delta": (cur - base).days,
        }

    @staticmethod
    @atomicMg.atomic(
        "TradingCalendarExt",
        inputList=[
            atomicMg.param("start_date", types="Str"),
            atomicMg.param("end_date", types="Str"),
            atomicMg.param("market", types="Str", required=False),
            atomicMg.param("inclusive", types="Bool", required=False, level=AtomicLevel.NORMAL),
            atomicMg.param("extra_holidays", types="Any", required=False, level=AtomicLevel.ADVANCED),
            atomicMg.param("extra_workdays", types="Any", required=False, level=AtomicLevel.ADVANCED),
        ],
        outputList=[atomicMg.param("range_summary", types="Dict")],
    )
    def count_trading_days(
        start_date: str,
        end_date: str,
        market: str = "CN_A",
        inclusive: bool = True,
        extra_holidays: list[str] | str | None = None,
        extra_workdays: list[str] | str | None = None,
    ) -> dict[str, Any]:
        """Count and list all open trading days between start_date and end_date."""
        s = _parse_dt(start_date).date()
        e = _parse_dt(end_date).date()
        if e < s:
            raise ValueError("end_date must be >= start_date")
        eh = _parse_date_set(extra_holidays)
        ew = _parse_date_set(extra_workdays)
        days: list[str] = []
        cur = s
        while (cur <= e) if inclusive else (cur < e):
            if _check_day_open(cur, market=market, extra_holidays=eh, extra_workdays=ew)[0]:
                days.append(cur.strftime("%Y-%m-%d"))
            cur += _dt.timedelta(days=1)
        return {
            "start_date": s.strftime("%Y-%m-%d"),
            "end_date": e.strftime("%Y-%m-%d"),
            "market": str(market or "CN_A").strip().upper(),
            "count": len(days),
            "trading_days": days,
        }

    @staticmethod
    @atomicMg.atomic(
        "TradingCalendarExt",
        inputList=[
            atomicMg.param("date_value", types="Str"),
            atomicMg.param("special_days", types="Any"),
            atomicMg.param("n", types="Int", required=False),
        ],
        outputList=[atomicMg.param("special_result", types="Dict")],
    )
    def get_n_special_days_later(
        date_value: str,
        special_days: list[str] | str,
        n: int = 1,
    ) -> dict[str, Any]:
        """Find the N-th custom special date (e.g. interest settlement / payroll / month-close dates) after or before date_value."""
        base = _parse_dt(date_value).date()
        parsed = sorted(_parse_dt(x).date() for x in _parse_date_set(special_days))
        step = int(n)
        if step == 0:
            raise ValueError("n must be non-zero")
        if step > 0:
            candidates = [d for d in parsed if d > base]
            if len(candidates) < step:
                raise IndexError(f"Only {len(candidates)} special day(s) after {base}, requested {step}")
            target = candidates[step - 1]
        else:
            candidates = [d for d in parsed if d < base]
            if len(candidates) < abs(step):
                raise IndexError(f"Only {len(candidates)} special day(s) before {base}, requested {abs(step)}")
            target = candidates[step]
        return {
            "base_date": base.strftime("%Y-%m-%d"),
            "n": step,
            "target_date": target.strftime("%Y-%m-%d"),
            "calendar_days_delta": (target - base).days,
        }
