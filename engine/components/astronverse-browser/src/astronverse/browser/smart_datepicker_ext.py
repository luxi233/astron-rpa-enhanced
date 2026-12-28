"""Unified multi-framework Smart Web Date Picker planner (AntD, ElementUI, Layui, MUI, Flatpickr)."""

from __future__ import annotations

import datetime as _dt
import re
from typing import Any

from astronverse.actionlib.atomic import atomicMg

_DATE_RE = re.compile(r"^(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})日?$")

_FRAMEWORK_SELECTORS: dict[str, dict[str, str]] = {
    "antd": {
        "prev_year": ".ant-picker-header-super-prev-btn",
        "next_year": ".ant-picker-header-super-next-btn",
        "prev_month": ".ant-picker-header-prev-btn",
        "next_month": ".ant-picker-header-next-btn",
        "day_cell": ".ant-picker-cell-in-view .ant-picker-cell-inner",
        "input": ".ant-picker-input input",
    },
    "element-ui": {
        "prev_year": ".el-date-picker__prev-btn.el-icon-d-arrow-left, .d-arrow-left",
        "next_year": ".el-date-picker__next-btn.el-icon-d-arrow-right, .d-arrow-right",
        "prev_month": ".el-date-picker__prev-btn.el-icon-arrow-left, .arrow-left",
        "next_month": ".el-date-picker__next-btn.el-icon-arrow-right, .arrow-right",
        "day_cell": ".el-date-table td.available",
        "input": ".el-date-editor input",
    },
    "layui": {
        "prev_year": ".laydate-prev-y",
        "next_year": ".laydate-next-y",
        "prev_month": ".laydate-prev-m",
        "next_month": ".laydate-next-m",
        "day_cell": ".layui-laydate-content td:not(.laydate-day-prev):not(.laydate-day-next)",
        "input": "input.layui-input",
    },
    "flatpickr": {
        "prev_year": ".flatpickr-prev-month",
        "next_year": ".flatpickr-next-month",
        "prev_month": ".flatpickr-prev-month",
        "next_month": ".flatpickr-next-month",
        "day_cell": ".flatpickr-day:not(.prevMonthDay):not(.nextMonthDay)",
        "input": "input.flatpickr-input",
    },
    "generic": {
        "prev_year": "[aria-label*='previous year' i], [title*='上一年']",
        "next_year": "[aria-label*='next year' i], [title*='下一年']",
        "prev_month": "[aria-label*='previous month' i], [title*='上个月']",
        "next_month": "[aria-label*='next month' i], [title*='下个月']",
        "day_cell": "td button, td div, td",
        "input": "input[type='date'], input[placeholder*='日期']",
    },
}


def _parse_date(date_str: str) -> _dt.date:
    s = str(date_str or "").strip()
    m = _DATE_RE.match(s)
    if not m:
        raise ValueError(f"Unsupported date format: {date_str!r} (expected YYYY-MM-DD)")
    return _dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))


class SmartDatePickerExt:
    """Framework-aware calendar pagination planner & JS value setter for web date pickers."""

    @staticmethod
    @atomicMg.atomic(
        "SmartDatePickerExt",
        inputList=[
            atomicMg.param("current_year", types="Int"),
            atomicMg.param("current_month", types="Int"),
            atomicMg.param("target_date", types="Str"),
            atomicMg.param("framework", types="Str", required=False),
        ],
        outputList=[atomicMg.param("nav_plan", types="Dict")],
    )
    def plan_calendar_navigation(
        current_year: int,
        current_month: int,
        target_date: str,
        framework: str = "generic",
    ) -> dict[str, Any]:
        """Compute exact year/month navigation clicks and cell selectors to pick a target date."""
        tgt = _parse_date(target_date)
        fw = str(framework or "generic").strip().lower()
        if fw not in _FRAMEWORK_SELECTORS:
            fw = "generic"
        sels = _FRAMEWORK_SELECTORS[fw]

        year_diff = tgt.year - int(current_year)
        month_diff = tgt.month - int(current_month)
        steps: list[dict[str, Any]] = []

        if fw == "flatpickr":
            total_months = year_diff * 12 + month_diff
            if total_months != 0:
                key = "next_month" if total_months > 0 else "prev_month"
                steps.append({"action": "click", "role": key, "selector": sels[key], "count": abs(total_months)})
        else:
            if year_diff != 0:
                key = "next_year" if year_diff > 0 else "prev_year"
                steps.append({"action": "click", "role": key, "selector": sels[key], "count": abs(year_diff)})
            if month_diff != 0:
                key = "next_month" if month_diff > 0 else "prev_month"
                steps.append({"action": "click", "role": key, "selector": sels[key], "count": abs(month_diff)})

        steps.append({
            "action": "click_text",
            "role": "day_cell",
            "selector": sels["day_cell"],
            "text": str(tgt.day),
            "iso_date": tgt.isoformat(),
        })
        return {
            "ok": True,
            "framework": fw,
            "target_iso": tgt.isoformat(),
            "year_delta": year_diff,
            "month_delta": month_diff,
            "steps": steps,
        }

    @staticmethod
    @atomicMg.atomic(
        "SmartDatePickerExt",
        inputList=[
            atomicMg.param("target_date", types="Str"),
            atomicMg.param("framework", types="Str", required=False),
            atomicMg.param("current_ym", types="Str", required=False),
            atomicMg.param("range_end_date", types="Str", required=False),
            atomicMg.param("input_selector", types="Str", required=False),
        ],
        outputList=[atomicMg.param("picker_plan", types="Dict")],
    )
    def select_smart_date(
        target_date: str,
        framework: str = "antd",
        current_ym: str = "",
        range_end_date: str = "",
        input_selector: str = "",
    ) -> dict[str, Any]:
        """Build a unified DOM + calendar-grid date or date-range selection plan with React/Vue-safe JS setter."""
        start = _parse_date(target_date)
        end = _parse_date(range_end_date) if str(range_end_date or "").strip() else None
        if end is not None and end < start:
            raise ValueError("range_end_date must be >= target_date")

        today = _dt.date.today()
        cur_y, cur_m = today.year, today.month
        if str(current_ym or "").strip():
            parts = re.findall(r"\d+", str(current_ym))
            if len(parts) >= 2:
                cur_y, cur_m = int(parts[0]), int(parts[1])

        fw = str(framework or "antd").strip().lower()
        if fw not in _FRAMEWORK_SELECTORS:
            fw = "generic"
        sel = input_selector.strip() or _FRAMEWORK_SELECTORS[fw]["input"]

        start_plan = SmartDatePickerExt.plan_calendar_navigation(
            current_year=cur_y, current_month=cur_m, target_date=start.isoformat(), framework=fw
        )
        end_plan = (
            SmartDatePickerExt.plan_calendar_navigation(
                current_year=start.year, current_month=start.month, target_date=end.isoformat(), framework=fw
            )
            if end is not None
            else None
        )

        # React/Vue reactive input setter snippet for direct DOM fast-path
        val_str = start.isoformat() if end is None else f"{start.isoformat()} ~ {end.isoformat()}"
        js_fast_path = (
            f"(() => {{ const el = document.querySelector({sel!r}); if (!el) return false; "
            f"const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')?.set; "
            f"if (setter) setter.call(el, {val_str!r}); else el.value = {val_str!r}; "
            f"el.dispatchEvent(new Event('input', {{ bubbles: true }})); "
            f"el.dispatchEvent(new Event('change', {{ bubbles: true }})); return true; }})()"
        )
        return {
            "ok": True,
            "mode": "range" if end is not None else "single",
            "framework": fw,
            "start_iso": start.isoformat(),
            "end_iso": end.isoformat() if end is not None else None,
            "input_selector": sel,
            "js_fast_path": js_fast_path,
            "calendar_steps": start_plan["steps"] + (end_plan["steps"] if end_plan else []),
        }

    @staticmethod
    @atomicMg.atomic(
        "SmartDatePickerExt",
        inputList=[
            atomicMg.param("session_id", types="Str"),
            atomicMg.param("target_date", types="Str"),
            atomicMg.param("framework", types="Str", required=False),
            atomicMg.param("current_ym", types="Str", required=False),
            atomicMg.param("range_end_date", types="Str", required=False),
            atomicMg.param("input_selector", types="Str", required=False),
            atomicMg.param("prefer_fast_path", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("exec_result", types="Dict")],
    )
    def execute_smart_date_picker(
        session_id: str,
        target_date: str,
        framework: str = "antd",
        current_ym: str = "",
        range_end_date: str = "",
        input_selector: str = "",
        prefer_fast_path: bool = True,
    ) -> dict[str, Any]:
        """Execute multi-framework web date selection live on a ControlledBrowser CDP session."""
        from astronverse.browser.core.cdp_backend import _DEFAULT_MANAGER

        plan = SmartDatePickerExt.select_smart_date(
            target_date=target_date,
            framework=framework,
            current_ym=current_ym,
            range_end_date=range_end_date,
            input_selector=input_selector,
        )
        sess = _DEFAULT_MANAGER.get(session_id)
        page = sess.page

        if prefer_fast_path:
            applied = bool(page.evaluate(plan["js_fast_path"]))
            if applied:
                return {
                    "ok": True,
                    "live": True,
                    "method": "js_fast_path",
                    "framework": plan["framework"],
                    "start_iso": plan["start_iso"],
                    "end_iso": plan["end_iso"],
                }

        # Live UI click execution of calendar navigation steps
        executed_clicks = 0
        for step in plan["calendar_steps"]:
            sel = str(step.get("selector") or "")
            if not sel:
                continue
            times = max(1, int(step.get("count", 1)))
            day_text = step.get("text")
            for _ in range(times):
                if day_text:
                    loc = page.locator(sel).filter(has_text=str(day_text))
                    if loc.count() > 0:
                        loc.first.click()
                        executed_clicks += 1
                else:
                    loc = page.locator(sel)
                    if loc.count() > 0:
                        loc.first.click()
                        executed_clicks += 1

        return {
            "ok": executed_clicks > 0,
            "live": True,
            "method": "calendar_ui_clicks",
            "executed_clicks": executed_clicks,
            "framework": plan["framework"],
            "start_iso": plan["start_iso"],
            "end_iso": plan["end_iso"],
        }
