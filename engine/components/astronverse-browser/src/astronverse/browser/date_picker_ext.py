"""通用日期选择指令集（7 条指令）.

Clean-room implementation in astronverse-browser:
1. DatePickerExt.select_date_web_v2       — 通用日期选择二(web)
2. DatePickerExt.select_date_web          — 通用日期选择(web)
3. DatePickerExt.select_date_win          — 通用日期选择(win)
4. DatePickerExt.calendar_picker_v1_web   — 日历日期选择器一(web)
5. DatePickerExt.calendar_picker_v2_web   — 日历日期选择器二(web)
6. DatePickerExt.switch_by_button_web     — 按钮切换至指定内容(web)
7. DatePickerExt.click_element_by_text_web — 点击指定内容的元素(web)
"""

from __future__ import annotations

import datetime as _dt
import json
import re
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from astronverse.actionlib.atomic import atomicMg


def _parse_date(val: Union[str, _dt.date, _dt.datetime]) -> _dt.datetime:
    if isinstance(val, _dt.datetime):
        return val
    if isinstance(val, _dt.date):
        return _dt.datetime(val.year, val.month, val.day)
    s = str(val or "").strip()
    if not s:
        raise ValueError("Target date cannot be empty")
    # Support Chinese format e.g. 2026年12月27日 08:30:00
    s_norm = s.replace("年", "-").replace("月", "-").replace("日", "").replace("/", "-").strip()
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d",
        "%Y-%m",
    ):
        try:
            return _dt.datetime.strptime(s_norm, fmt)
        except ValueError:
            continue
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})(?:\s+(\d{1,2}):(\d{1,2})(?::(\d{1,2}))?)?$", s_norm)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        hh = int(m.group(4) or 0)
        mm = int(m.group(5) or 0)
        ss = int(m.group(6) or 0)
        return _dt.datetime(y, mo, d, hh, mm, ss)
    raise ValueError(f"Unable to parse date string: {val!r}")


def _extract_year_month(text: str) -> Tuple[Optional[int], Optional[int]]:
    s = str(text or "").strip()
    m_ym = re.search(r"(\d{4})\s*[年\-/\.]\s*(\d{1,2})", s)
    if m_ym:
        return int(m_ym.group(1)), int(m_ym.group(2))
    m_y = re.search(r"(\d{4})", s)
    y = int(m_y.group(1)) if m_y else None
    m_m = re.search(r"(?:^|\D)(1[0-2]|0?[1-9])\s*月", s)
    mo = int(m_m.group(1)) if m_m else None
    return y, mo


def _run_js(
    web_page: Any,
    script: str,
    arg: Any = None,
    _js_runner: Optional[Callable[[str, Any], Any]] = None,
) -> Any:
    if _js_runner is not None:
        return _js_runner(script, arg)
    if web_page is None:
        raise ValueError("web_page cannot be None when _js_runner is not provided")
    if hasattr(web_page, "send_browser_extension") and hasattr(web_page, "browser_type"):
        arg_json = json.dumps(arg, ensure_ascii=False)
        wrapped = f"return ({script})({arg_json});"
        btype = getattr(web_page.browser_type, "value", str(web_page.browser_type))
        return web_page.send_browser_extension(
            browser_type=btype,
            key="runJS",
            data={"code": wrapped},
        )
    if hasattr(web_page, "evaluate"):
        return web_page.evaluate(script, arg) if arg is not None else web_page.evaluate(script)
    if hasattr(web_page, "execute_script"):
        return web_page.execute_script(script, arg) if arg is not None else web_page.execute_script(script)
    if hasattr(web_page, "run_js"):
        return web_page.run_js(script)
    raise TypeError(f"Unsupported web_page object type: {type(web_page).__name__}")


_SET_INPUT_JS = """(payload) => {
    const el = document.querySelector(payload.selector);
    if (!el) return {ok: false, error: 'Element not found: ' + payload.selector};
    if (payload.removeReadonly && el.hasAttribute('readonly')) {
        el.removeAttribute('readonly');
    }
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')?.set;
    if (setter) {
        setter.call(el, payload.value);
    } else {
        el.value = payload.value;
    }
    el.dispatchEvent(new Event('input', {bubbles: true}));
    el.dispatchEvent(new Event('change', {bubbles: true}));
    el.dispatchEvent(new Event('blur', {bubbles: true}));
    return {ok: true, value: el.value};
}"""

_CLICK_BY_TEXT_JS = """(payload) => {
    const root = payload.container ? document.querySelector(payload.container) : document;
    if (!root) return {clicked: false, matched: 0, error: 'Container not found'};
    const nodes = Array.from(root.querySelectorAll(payload.itemSelector || '*'));
    const re = payload.matchMode === 'regex' ? new RegExp(payload.text) : null;
    const matches = nodes.filter((el) => {
        if (payload.skipDisabled && (el.disabled || el.classList.contains('disabled') || el.getAttribute('aria-disabled') === 'true')) {
            return false;
        }
        const t = (el.innerText || el.textContent || '').trim();
        if (payload.matchMode === 'contains') return t.includes(payload.text);
        if (payload.matchMode === 'regex') return re.test(t);
        return t === payload.text;
    });
    const idx = payload.index || 0;
    if (matches.length <= idx) return {clicked: false, matched: matches.length};
    matches[idx].click();
    return {clicked: true, matched: matches.length, text: (matches[idx].innerText || matches[idx].textContent || '').trim()};
}"""

_READ_TEXT_JS = """(payload) => {
    const el = document.querySelector(payload.selector);
    return el ? (el.innerText || el.textContent || '').trim() : '';
}"""

_CLICK_SELECTOR_JS = """(payload) => {
    const el = document.querySelector(payload.selector);
    if (!el) return {clicked: false};
    el.click();
    return {clicked: true};
}"""


class DatePickerExt:
    """通用日期选择指令集（7 条）."""

    # 1. 通用日期选择二(web)
    @staticmethod
    @atomicMg.atomic("DatePickerExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def select_date_web_v2(
        web_page: Any,
        input_selector: str,
        target_date: Union[str, _dt.date, _dt.datetime],
        date_format: str = "%Y-%m-%d",
        confirm_selector: str = "",
        mode: str = "auto",
        _js_runner: Optional[Callable[[str, Any], Any]] = None,
    ) -> Dict[str, Any]:
        dt = _parse_date(target_date)
        formatted = dt.strftime(date_format)
        res = _run_js(
            web_page,
            _SET_INPUT_JS,
            {"selector": input_selector, "value": formatted, "removeReadonly": True},
            _js_runner=_js_runner,
        )
        confirmed = False
        if confirm_selector:
            c_res = _run_js(web_page, _CLICK_SELECTOR_JS, {"selector": confirm_selector}, _js_runner=_js_runner)
            confirmed = bool(isinstance(c_res, dict) and c_res.get("clicked"))
        return {
            "ok": bool(isinstance(res, dict) and res.get("ok", True)),
            "formatted_date": formatted,
            "year": dt.year,
            "month": dt.month,
            "day": dt.day,
            "confirmed": confirmed,
            "mode": mode,
        }

    # 2. 通用日期选择(web)
    @staticmethod
    @atomicMg.atomic("DatePickerExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def select_date_web(
        web_page: Any,
        input_selector: str,
        target_date: Union[str, _dt.date, _dt.datetime],
        date_format: str = "%Y-%m-%d",
        remove_readonly: bool = True,
        _js_runner: Optional[Callable[[str, Any], Any]] = None,
    ) -> Dict[str, Any]:
        dt = _parse_date(target_date)
        formatted = dt.strftime(date_format)
        res = _run_js(
            web_page,
            _SET_INPUT_JS,
            {"selector": input_selector, "value": formatted, "removeReadonly": bool(remove_readonly)},
            _js_runner=_js_runner,
        )
        return {
            "ok": bool(isinstance(res, dict) and res.get("ok", True)),
            "formatted_date": formatted,
            "year": dt.year,
            "month": dt.month,
            "day": dt.day,
        }

    # 3. 通用日期选择(win)
    @staticmethod
    @atomicMg.atomic("DatePickerExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def select_date_win(
        control: Any,
        target_date: Union[str, _dt.date, _dt.datetime],
        date_format: str = "%Y-%m-%d",
        press_enter: bool = True,
        _win_runner: Optional[Callable[[Any, str, bool], Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        dt = _parse_date(target_date)
        formatted = dt.strftime(date_format)
        if _win_runner is not None:
            runner_res = _win_runner(control, formatted, bool(press_enter))
            return {
                "ok": bool(runner_res.get("ok", True)),
                "formatted_date": formatted,
                "year": dt.year,
                "month": dt.month,
                "day": dt.day,
                "detail": runner_res,
            }
        if control is not None and hasattr(control, "set_text"):
            control.set_text(formatted)
            return {"ok": True, "formatted_date": formatted, "year": dt.year, "month": dt.month, "day": dt.day}
        if control is not None and hasattr(control, "type_keys"):
            control.type_keys("^a" + formatted + ("{ENTER}" if press_enter else ""))
            return {"ok": True, "formatted_date": formatted, "year": dt.year, "month": dt.month, "day": dt.day}
        raise RuntimeError("Windows date control must support set_text/type_keys or provide _win_runner")

    # 4. 日历日期选择器一(web)
    @staticmethod
    @atomicMg.atomic("DatePickerExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def calendar_picker_v1_web(
        web_page: Any,
        target_date: Union[str, _dt.date, _dt.datetime],
        header_selector: str,
        prev_month_selector: str,
        next_month_selector: str,
        day_item_selector: str = "td, .day",
        panel_container: str = "",
        max_steps: int = 120,
        _js_runner: Optional[Callable[[str, Any], Any]] = None,
    ) -> Dict[str, Any]:
        dt = _parse_date(target_date)
        steps = 0
        for _ in range(int(max_steps)):
            hdr = str(_run_js(web_page, _READ_TEXT_JS, {"selector": header_selector}, _js_runner=_js_runner) or "")
            cur_y, cur_m = _extract_year_month(hdr)
            if cur_y == dt.year and cur_m == dt.month:
                break
            if cur_y is None or cur_m is None:
                raise RuntimeError(f"Cannot parse year/month from calendar header: {hdr!r}")
            cur_total = cur_y * 12 + cur_m
            tgt_total = dt.year * 12 + dt.month
            btn = next_month_selector if tgt_total > cur_total else prev_month_selector
            _run_js(web_page, _CLICK_SELECTOR_JS, {"selector": btn}, _js_runner=_js_runner)
            steps += 1
        click_res = DatePickerExt.click_element_by_text_web(
            web_page=web_page,
            text=str(dt.day),
            item_selector=day_item_selector,
            container_selector=panel_container,
            match_mode="exact",
            _js_runner=_js_runner,
        )
        return {
            "ok": bool(click_res.get("clicked")),
            "formatted_date": dt.strftime("%Y-%m-%d"),
            "nav_steps": steps,
            "day_click": click_res,
        }

    # 5. 日历日期选择器二(web)
    @staticmethod
    @atomicMg.atomic("DatePickerExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def calendar_picker_v2_web(
        web_page: Any,
        start_date: Union[str, _dt.date, _dt.datetime],
        end_date: Optional[Union[str, _dt.date, _dt.datetime]] = None,
        header_selector: str = "",
        prev_month_selector: str = "",
        next_month_selector: str = "",
        day_item_selector: str = "td, .day",
        panel_container: str = "",
        confirm_selector: str = "",
        max_steps: int = 120,
        _js_runner: Optional[Callable[[str, Any], Any]] = None,
    ) -> Dict[str, Any]:
        s_res = DatePickerExt.calendar_picker_v1_web(
            web_page=web_page,
            target_date=start_date,
            header_selector=header_selector,
            prev_month_selector=prev_month_selector,
            next_month_selector=next_month_selector,
            day_item_selector=day_item_selector,
            panel_container=panel_container,
            max_steps=max_steps,
            _js_runner=_js_runner,
        )
        e_res = None
        if end_date is not None:
            e_res = DatePickerExt.calendar_picker_v1_web(
                web_page=web_page,
                target_date=end_date,
                header_selector=header_selector,
                prev_month_selector=prev_month_selector,
                next_month_selector=next_month_selector,
                day_item_selector=day_item_selector,
                panel_container=panel_container,
                max_steps=max_steps,
                _js_runner=_js_runner,
            )
        confirmed = False
        if confirm_selector:
            c = _run_js(web_page, _CLICK_SELECTOR_JS, {"selector": confirm_selector}, _js_runner=_js_runner)
            confirmed = bool(isinstance(c, dict) and c.get("clicked"))
        return {
            "ok": bool(s_res.get("ok") and (e_res is None or e_res.get("ok"))),
            "start": s_res,
            "end": e_res,
            "confirmed": confirmed,
        }

    # 6. 按钮切换至指定内容(web)
    @staticmethod
    @atomicMg.atomic("DatePickerExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def switch_by_button_web(
        web_page: Any,
        display_selector: str,
        target_text: str,
        next_button_selector: str,
        prev_button_selector: str = "",
        match_mode: str = "exact",
        max_steps: int = 60,
        _js_runner: Optional[Callable[[str, Any], Any]] = None,
    ) -> Dict[str, Any]:
        mode = str(match_mode or "exact").strip().lower()
        tgt = str(target_text)
        steps = 0
        current = ""
        for _ in range(int(max_steps) + 1):
            current = str(_run_js(web_page, _READ_TEXT_JS, {"selector": display_selector}, _js_runner=_js_runner) or "")
            matched = (
                (tgt in current)
                if mode == "contains"
                else (re.search(tgt, current) is not None if mode == "regex" else current == tgt)
            )
            if matched:
                return {"matched": True, "current_text": current, "steps": steps}
            if steps >= int(max_steps):
                break
            btn = next_button_selector
            if prev_button_selector:
                # Choose direction numerically if both look numeric
                m_cur = re.search(r"-?\d+", current)
                m_tgt = re.search(r"-?\d+", tgt)
                if m_cur and m_tgt and int(m_tgt.group(0)) < int(m_cur.group(0)):
                    btn = prev_button_selector
            _run_js(web_page, _CLICK_SELECTOR_JS, {"selector": btn}, _js_runner=_js_runner)
            steps += 1
        return {"matched": False, "current_text": current, "steps": steps}

    # 7. 点击指定内容的元素(web)
    @staticmethod
    @atomicMg.atomic("DatePickerExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def click_element_by_text_web(
        web_page: Any,
        text: str,
        item_selector: str = "*",
        container_selector: str = "",
        match_mode: str = "exact",
        index: int = 0,
        skip_disabled: bool = True,
        _js_runner: Optional[Callable[[str, Any], Any]] = None,
    ) -> Dict[str, Any]:
        res = _run_js(
            web_page,
            _CLICK_BY_TEXT_JS,
            {
                "text": str(text),
                "itemSelector": str(item_selector or "*"),
                "container": str(container_selector or ""),
                "matchMode": str(match_mode or "exact").strip().lower(),
                "index": int(index or 0),
                "skipDisabled": bool(skip_disabled),
            },
            _js_runner=_js_runner,
        )
        return res if isinstance(res, dict) else {"clicked": bool(res)}
