"""翻页扩展指令集 — 翻页器(XPath)。

支持：
1. 点击「下一页」按钮翻页（自动识别 disabled / aria-disabled / AntD / ElementUI 禁用态）
2. 输入页码跳转翻页（支持回车或点击跳转按钮）
3. 按页码 XPath 模板点击翻页（如 //li[normalize-space()='{page}']）
4. 可选按 content_xpath 检测内容变化（页面无变化时自动判定末页）与跨域 iframe 支持
"""

from __future__ import annotations

import json
import time
from typing import Any, Callable

from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta
from astronverse.actionlib.atomic import atomicMg

_JS_XPATH_PAGINATION_HELPERS = r"""
function __xpFirst(xpath) {
  if (!xpath) return null;
  return document.evaluate(xpath, document, null, XPathResult.FIRST_ORDERED_NODE_TYPE, null).singleNodeValue;
}
function __xpTexts(xpath) {
  if (!xpath) return [];
  const snap = document.evaluate(xpath, document, null, XPathResult.ORDERED_NODE_SNAPSHOT_TYPE, null);
  const out = [];
  for (let i = 0; i < snap.snapshotLength; i++) {
    const n = snap.snapshotItem(i);
    out.push(String((n && (n.innerText || n.textContent)) || "").trim());
  }
  return out;
}
function __isDisabled(el) {
  if (!el || !el.isConnected) return true;
  if (el.disabled === true) return true;
  if (String(el.getAttribute && el.getAttribute("aria-disabled") || "").toLowerCase() === "true") return true;
  const cls = String(el.className || "").toLowerCase();
  if (/(^|\s)(disabled|is-disabled|ant-pagination-disabled|el-pager-disabled|btn-disabled)(\s|$)/.test(cls)) return true;
  const st = window.getComputedStyle(el);
  if (!st || st.display === "none" || st.visibility === "hidden" || st.pointerEvents === "none") return true;
  const parent = el.parentElement;
  if (parent) {
    const pcls = String(parent.className || "").toLowerCase();
    if (/(^|\s)(disabled|is-disabled|ant-pagination-disabled)(\s|$)/.test(pcls)) return true;
    if (String(parent.getAttribute && parent.getAttribute("aria-disabled") || "").toLowerCase() === "true") return true;
  }
  return false;
}
function __clickEl(el) {
  if (el.scrollIntoView) el.scrollIntoView({ block: "center", inline: "center" });
  const r = el.getBoundingClientRect();
  const ev = { bubbles: true, cancelable: true, clientX: r.left + r.width / 2, clientY: r.top + r.height / 2, button: 0 };
  el.dispatchEvent(new MouseEvent("mousedown", ev));
  el.dispatchEvent(new MouseEvent("mouseup", ev));
  if (el.click) el.click(); else el.dispatchEvent(new MouseEvent("click", ev));
}
"""


def _eval_page_js(
    browser_obj: Any,
    js_body: str,
    frame_url_match: str = "",
    js_executor: Callable[[str], Any] | None = None,
) -> Any:
    wrapped = f"(() => {{\n{_JS_XPATH_PAGINATION_HELPERS}\n{js_body}\n}})()"
    if callable(js_executor):
        raw = js_executor(wrapped)
    elif browser_obj is not None and hasattr(browser_obj, "send_browser_extension"):
        payload: dict[str, Any] = {"code": wrapped, "url": getattr(browser_obj, "url", "") or ""}
        if str(frame_url_match or "").strip():
            payload["frameUrlMatch"] = str(frame_url_match).strip()
        resp = browser_obj.send_browser_extension(
            browser_type=getattr(browser_obj, "browser_type", None),
            key="runJS",
            data=payload,
        )
        if isinstance(resp, dict) and isinstance(resp.get("data"), dict) and "result" in resp["data"]:
            raw = resp["data"]["result"]
        else:
            raw = resp
    elif browser_obj is not None and hasattr(browser_obj, "evaluate"):
        raw = browser_obj.evaluate(wrapped)
    elif isinstance(browser_obj, str) and browser_obj.strip():
        from astronverse.browser.core.cdp_backend import _DEFAULT_MANAGER

        raw = _DEFAULT_MANAGER.evaluate(browser_obj.strip(), wrapped)
    else:
        raise ValueError("必须提供有效的 browser_obj、受控浏览器会话 ID 或 js_executor")

    if isinstance(raw, str):
        s = raw.strip()
        if (s.startswith("{") and s.endswith("}")) or (s.startswith("[") and s.endswith("]")):
            try:
                return json.loads(s)
            except Exception:
                return raw
    return raw


class PaginationExt:
    """翻页扩展指令集。"""

    @staticmethod
    @atomicMg.atomic(
        "PaginationExt",
        inputList=[
            atomicMg.param("browser_obj", types="Any"),
            atomicMg.param("next_xpath", types="Str", required=False),
            atomicMg.param(
                "pagination_mode",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.SELECT.value,
                    params={
                        "filters": [
                            {"label": "点击下一页按钮 (next_button)", "value": "next_button"},
                            {"label": "输入页码跳转 (page_input)", "value": "page_input"},
                            {"label": "按页码XPath模板点击 (page_number_click)", "value": "page_number_click"},
                        ]
                    },
                ),
                required=False,
            ),
            atomicMg.param("start_page", types="Int", required=False),
            atomicMg.param("max_pages", types="Int", required=False),
            atomicMg.param("wait_after_click", types="Float", required=False),
            atomicMg.param("input_xpath", types="Str", required=False),
            atomicMg.param("jump_button_xpath", types="Str", required=False),
            atomicMg.param("page_xpath_template", types="Str", required=False),
            atomicMg.param("content_xpath", types="Str", required=False),
            atomicMg.param("frame_url_match", types="Str", required=False),
        ],
        outputList=[atomicMg.param("pagination_result", types="Dict")],
    )
    def paginate_xpath(
        browser_obj: Any,
        next_xpath: str = "",
        pagination_mode: str = "next_button",
        start_page: int = 1,
        max_pages: int = 1,
        wait_after_click: float = 0.8,
        input_xpath: str = "",
        jump_button_xpath: str = "",
        page_xpath_template: str = "",
        content_xpath: str = "",
        frame_url_match: str = "",
        js_executor: Callable[[str], Any] | None = None,
        on_page: Callable[[int, list[str]], None] | None = None,
    ) -> dict[str, Any]:
        """翻页器(XPath)：按 XPath 执行单次或连续多页翻页，自动检测末页禁用态与内容变化。"""
        mode = str(pagination_mode or "next_button").strip().lower()
        if mode not in ("next_button", "page_input", "page_number_click"):
            raise ValueError(f"不支持的 pagination_mode: {pagination_mode}")
        if mode == "next_button" and not str(next_xpath or "").strip():
            raise ValueError("pagination_mode='next_button' 时必须提供 next_xpath")
        if mode == "page_input" and not str(input_xpath or "").strip():
            raise ValueError("pagination_mode='page_input' 时必须提供 input_xpath")
        if mode == "page_number_click" and not str(page_xpath_template or "").strip():
            raise ValueError("pagination_mode='page_number_click' 时必须提供 page_xpath_template")

        cur_page = max(1, int(start_page or 1))
        total_steps = max(1, int(max_pages or 1))
        wait_sec = max(0.0, float(wait_after_click if wait_after_click is not None else 0.8))
        content_xp = str(content_xpath or "").strip()

        collected_items: list[str] = []
        last_sig: tuple[str, ...] | None = None
        pages_visited = 0
        any_clicked = False
        stop_reason = "reached_max_pages"

        def _snapshot_content() -> list[str]:
            if not content_xp:
                return []
            res = _eval_page_js(
                browser_obj,
                f"return __xpTexts({json.dumps(content_xp)});",
                frame_url_match=frame_url_match,
                js_executor=js_executor,
            )
            return [str(x) for x in res] if isinstance(res, list) else []

        if content_xp:
            initial = _snapshot_content()
            last_sig = tuple(initial)
            collected_items.extend(initial)
            if callable(on_page):
                on_page(cur_page, initial)

        for _ in range(total_steps):
            target_page = cur_page + 1
            if mode == "next_button":
                js = (
                    f"const el = __xpFirst({json.dumps(str(next_xpath).strip())});"
                    "if (!el) return { status: 'button_missing' };"
                    "if (__isDisabled(el)) return { status: 'button_disabled' };"
                    "__clickEl(el);"
                    "return { status: 'clicked' };"
                )
            elif mode == "page_input":
                js = (
                    f"const inp = __xpFirst({json.dumps(str(input_xpath).strip())});"
                    "if (!inp) return { status: 'button_missing' };"
                    "if (inp.focus) inp.focus();"
                    f"const val = {json.dumps(str(target_page))};"
                    "const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')?.set;"
                    "if (setter) setter.call(inp, val); else inp.value = val;"
                    "inp.dispatchEvent(new Event('input', { bubbles: true }));"
                    "inp.dispatchEvent(new Event('change', { bubbles: true }));"
                    f"const jumpXp = {json.dumps(str(jump_button_xpath or '').strip())};"
                    "if (jumpXp) {"
                    "  const btn = __xpFirst(jumpXp);"
                    "  if (!btn) return { status: 'button_missing' };"
                    "  if (__isDisabled(btn)) return { status: 'button_disabled' };"
                    "  __clickEl(btn);"
                    "} else {"
                    "  inp.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', keyCode: 13, bubbles: true }));"
                    "  inp.dispatchEvent(new KeyboardEvent('keyup', { key: 'Enter', code: 'Enter', keyCode: 13, bubbles: true }));"
                    "}"
                    "return { status: 'clicked' };"
                )
            else:  # page_number_click
                xp_page = str(page_xpath_template).replace("{page}", str(target_page))
                js = (
                    f"const el = __xpFirst({json.dumps(xp_page)});"
                    "if (!el) return { status: 'button_missing' };"
                    "if (__isDisabled(el)) return { status: 'button_disabled' };"
                    "__clickEl(el);"
                    "return { status: 'clicked' };"
                )

            step_res = _eval_page_js(browser_obj, js, frame_url_match=frame_url_match, js_executor=js_executor)
            status = str(step_res.get("status") if isinstance(step_res, dict) else "button_missing")
            if status != "clicked":
                stop_reason = status
                break

            any_clicked = True
            cur_page = target_page
            pages_visited += 1

            if wait_sec > 0:
                time.sleep(wait_sec)

            if content_xp:
                items = _snapshot_content()
                sig = tuple(items)
                if last_sig is not None and sig == last_sig:
                    stop_reason = "content_unchanged"
                    break
                last_sig = sig
                collected_items.extend(items)
                if callable(on_page):
                    on_page(cur_page, items)
            elif callable(on_page):
                on_page(cur_page, [])

        has_next = stop_reason == "reached_max_pages"
        return {
            "has_next": has_next,
            "clicked": any_clicked,
            "current_page": cur_page,
            "pages_visited": pages_visited,
            "stop_reason": stop_reason,
            "collected_items": collected_items,
        }
