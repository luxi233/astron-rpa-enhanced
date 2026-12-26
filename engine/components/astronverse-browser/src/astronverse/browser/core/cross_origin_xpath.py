"""XPath 跨域获取与操作网页元素指令集（基于浏览器插件 CDP frameUrlMatch / 受控浏览器跨帧执行）。

包含 9 条原子指令：
1. CrossOriginXPath.init_iframe          — 初始化IFrame
2. CrossOriginXPath.switch_iframe        — 切换IFrame
3. CrossOriginXPath.get_element          — 获取元素对象-XPath跨域
4. CrossOriginXPath.get_similar_elements — 获取相似元素列表-XPath跨域
5. CrossOriginXPath.click_element        — 点击元素-Xpath跨域
6. CrossOriginXPath.fill_input           — 填写输入框-Xpath跨域
7. CrossOriginXPath.wait_element         — 等待元素-XPath跨域
8. CrossOriginXPath.get_attribute        — 获取元素属性-XPath跨域
9. CrossOriginXPath.get_element_info     — 获取元素信息-XPath跨域
"""

from __future__ import annotations

import json
import time
from typing import Any

from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta
from astronverse.actionlib.atomic import atomicMg


# 注入到目标帧内的轻量 XPath 工具辅助段（使用全局 Map 缓存元素引用，支持跨调用复用）
_JS_XPATH_HELPERS = r"""
const __reg = (window.__ASTRON_XPATH_REFS__ = window.__ASTRON_XPATH_REFS__ || { seq: 0, map: new Map() });
function __resolveDoc(iframeXpath) {
  let doc = document;
  if (iframeXpath) {
    const res = doc.evaluate(iframeXpath, doc, null, XPathResult.FIRST_ORDERED_NODE_TYPE, null);
    const frame = res.singleNodeValue;
    if (!frame || !frame.contentDocument) {
      throw new Error("未找到同域 iframe 或无访问权限（跨域请填写 frame_url_match）: " + iframeXpath);
    }
    doc = frame.contentDocument;
  }
  return doc;
}
function __evalAll(doc, xpath) {
  const snap = doc.evaluate(xpath, doc, null, XPathResult.ORDERED_NODE_SNAPSHOT_TYPE, null);
  const out = [];
  for (let i = 0; i < snap.snapshotLength; i++) {
    out.push(snap.snapshotItem(i));
  }
  return out;
}
function __registerEl(el) {
  const id = "axp_" + (++__reg.seq);
  __reg.map.set(id, el);
  return id;
}
function __resolveTarget(doc, elementId, xpath, index) {
  if (elementId && __reg.map.has(elementId)) {
    const cached = __reg.map.get(elementId);
    if (cached && cached.isConnected) return cached;
  }
  if (!xpath) return null;
  const list = __evalAll(doc, xpath);
  const idx = index >= 0 ? index : list.length + index;
  return (idx >= 0 && idx < list.length) ? list[idx] : null;
}
function __isVisible(el) {
  if (!el || !el.isConnected) return false;
  const st = window.getComputedStyle(el);
  if (!st || st.display === "none" || st.visibility === "hidden" || parseFloat(st.opacity) <= 0.01) return false;
  const r = el.getBoundingClientRect();
  return r.width > 0 && r.height > 0;
}
function __packRect(el) {
  const r = el.getBoundingClientRect();
  return { left: Math.round(r.left), top: Math.round(r.top), width: Math.round(r.width), height: Math.round(r.height) };
}
"""


def _unwrap_js_result(raw: Any) -> Any:
    """兼容浏览器插件 send_browser_extension 返回包裹与直接返回值。"""
    if isinstance(raw, dict):
        if "data" in raw and isinstance(raw["data"], dict) and "result" in raw["data"]:
            val = raw["data"]["result"]
        elif "result" in raw and len(raw) <= 3 and ("code" in raw or "status" in raw or "success" in raw):
            val = raw["result"]
        else:
            val = raw
    else:
        val = raw

    if isinstance(val, str):
        s = val.strip()
        if (s.startswith("{") and s.endswith("}")) or (s.startswith("[") and s.endswith("]")):
            try:
                return json.loads(s)
            except Exception:
                return val
    return val


def _eval_in_frame(iframe_ctx: dict[str, Any], js_body: str) -> Any:
    """在目标跨域/同域 iframe 帧中执行 JS 并返回解析结果。"""
    if not isinstance(iframe_ctx, dict):
        raise ValueError("iframe_ctx 必须是「初始化IFrame」或「切换IFrame」返回的上下文对象")

    frame_url_match = str(iframe_ctx.get("frame_url_match") or "").strip()
    browser_obj = iframe_ctx.get("browser_obj")
    js_executor = iframe_ctx.get("js_executor")

    wrapped_code = f"(() => {{\n{_JS_XPATH_HELPERS}\n{js_body}\n}})()"

    if callable(js_executor):
        return _unwrap_js_result(js_executor(wrapped_code, frame_url_match))

    if browser_obj is not None and hasattr(browser_obj, "send_browser_extension"):
        payload: dict[str, Any] = {
            "code": wrapped_code,
            "url": getattr(browser_obj, "url", "") or "",
        }
        if frame_url_match:
            payload["frameUrlMatch"] = frame_url_match
        raw = browser_obj.send_browser_extension(
            browser_type=getattr(browser_obj, "browser_type", None),
            key="runJS",
            data=payload,
        )
        return _unwrap_js_result(raw)

    if browser_obj is not None and hasattr(browser_obj, "evaluate"):
        return _unwrap_js_result(browser_obj.evaluate(wrapped_code, frame_url_match=frame_url_match))

    if isinstance(browser_obj, str) and browser_obj.strip():
        from astronverse.browser.core.cdp_backend import _DEFAULT_MANAGER

        return _unwrap_js_result(_DEFAULT_MANAGER.evaluate(browser_obj.strip(), wrapped_code))

    raise ValueError("无法执行跨域 JS：请传入有效的浏览器对象（browser_obj）或自定义 js_executor")


def _extract_target(iframe_ctx: Any, xpath: str = "", element_obj: Any = None) -> tuple[dict[str, Any], str, str, int]:
    """统一解析 (iframe_ctx, element_id, xpath, iframe_xpath)。"""
    ctx = iframe_ctx
    el_id = ""
    resolved_xpath = str(xpath or "").strip()
    if isinstance(element_obj, dict):
        el_id = str(element_obj.get("element_id") or "").strip()
        if not resolved_xpath:
            resolved_xpath = str(element_obj.get("xpath") or "").strip()
        if ctx is None and isinstance(element_obj.get("iframe_ctx"), dict):
            ctx = element_obj["iframe_ctx"]
    if not isinstance(ctx, dict):
        raise ValueError("必须提供有效的 iframe_ctx")
    if not el_id and not resolved_xpath:
        raise ValueError("xpath 与 element_obj 至少需要提供一项")
    return ctx, el_id, resolved_xpath, 0


class CrossOriginXPath:
    """XPath 跨域获取与操作网页元素指令集。"""

    @staticmethod
    @atomicMg.atomic(
        "CrossOriginXPath",
        inputList=[
            atomicMg.param("browser_obj", types="Any"),
            atomicMg.param("frame_url_match", types="Str", required=False),
            atomicMg.param("iframe_xpath", types="Str", required=False),
            atomicMg.param("timeout", types="Float", required=False),
        ],
        outputList=[atomicMg.param("iframe_ctx", types="Dict")],
    )
    def init_iframe(
        browser_obj: Any,
        frame_url_match: str = "",
        iframe_xpath: str = "",
        timeout: float = 10.0,
        js_executor: Any = None,
    ) -> dict[str, Any]:
        """初始化 IFrame 上下文（支持按 URL 关键字匹配跨域 iframe 或按 XPath 定位同域 iframe）。"""
        ctx: dict[str, Any] = {
            "browser_obj": browser_obj,
            "js_executor": js_executor,
            "frame_url_match": str(frame_url_match or "").strip(),
            "iframe_xpath": str(iframe_xpath or "").strip(),
            "history": [],
        }

        probe_js = (
            f"const doc = __resolveDoc({json.dumps(ctx['iframe_xpath'])});"
            "return { href: String(doc.location && doc.location.href || ''), "
            "title: String(doc.title || ''), "
            "readyState: String(doc.readyState || ''), "
            "iframeCount: doc.querySelectorAll('iframe').length };"
        )
        deadline = time.time() + max(0.5, float(timeout or 10.0))
        last_err: Exception | None = None
        while True:
            try:
                info = _eval_in_frame(ctx, probe_js)
                if isinstance(info, dict):
                    ctx["frame_url"] = info.get("href", "")
                    ctx["frame_title"] = info.get("title", "")
                    ctx["ready_state"] = info.get("readyState", "")
                    ctx["iframe_count"] = int(info.get("iframeCount", 0) or 0)
                    return ctx
            except Exception as exc:
                last_err = exc
            if time.time() >= deadline:
                raise RuntimeError(f"初始化 IFrame 失败 (frame_url_match={ctx['frame_url_match']!r}): {last_err}")
            time.sleep(0.25)

    @staticmethod
    @atomicMg.atomic(
        "CrossOriginXPath",
        inputList=[
            atomicMg.param("iframe_ctx", types="Dict"),
            atomicMg.param("frame_url_match", types="Str", required=False),
            atomicMg.param("iframe_xpath", types="Str", required=False),
            atomicMg.param(
                "switch_mode",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.SELECT.value,
                    params={
                        "filters": [
                            {"label": "切换到目标 IFrame (target)", "value": "target"},
                            {"label": "返回上一级 IFrame (parent)", "value": "parent"},
                            {"label": "返回主页面 (default)", "value": "default"},
                        ]
                    },
                ),
                required=False,
            ),
            atomicMg.param("timeout", types="Float", required=False),
        ],
        outputList=[atomicMg.param("iframe_ctx", types="Dict")],
    )
    def switch_iframe(
        iframe_ctx: dict[str, Any],
        frame_url_match: str = "",
        iframe_xpath: str = "",
        switch_mode: str = "target",
        timeout: float = 10.0,
    ) -> dict[str, Any]:
        """切换当前活动的跨域/同域 IFrame 上下文（支持进入子帧、返回上一级或回到主页面）。"""
        if not isinstance(iframe_ctx, dict):
            raise ValueError("iframe_ctx 必须是有效的 IFrame 上下文对象")

        mode = str(switch_mode or "target").strip().lower()
        history = list(iframe_ctx.get("history") or [])

        if mode == "default":
            next_match, next_xpath = "", ""
            history = []
        elif mode == "parent":
            if history:
                prev = history.pop()
                next_match = str(prev.get("frame_url_match") or "")
                next_xpath = str(prev.get("iframe_xpath") or "")
            else:
                next_match, next_xpath = "", ""
        elif mode == "target":
            history.append(
                {
                    "frame_url_match": str(iframe_ctx.get("frame_url_match") or ""),
                    "iframe_xpath": str(iframe_ctx.get("iframe_xpath") or ""),
                }
            )
            next_match = str(frame_url_match or "").strip()
            next_xpath = str(iframe_xpath or "").strip()
        else:
            raise ValueError(f"不支持的 switch_mode: {switch_mode}（可选 target / parent / default）")

        new_ctx = CrossOriginXPath.init_iframe(
            browser_obj=iframe_ctx.get("browser_obj"),
            frame_url_match=next_match,
            iframe_xpath=next_xpath,
            timeout=timeout,
            js_executor=iframe_ctx.get("js_executor"),
        )
        new_ctx["history"] = history
        return new_ctx

    @staticmethod
    @atomicMg.atomic(
        "CrossOriginXPath",
        inputList=[
            atomicMg.param("iframe_ctx", types="Dict"),
            atomicMg.param("xpath", types="Str"),
            atomicMg.param("index", types="Int", required=False),
            atomicMg.param("timeout", types="Float", required=False),
        ],
        outputList=[atomicMg.param("element_obj", types="Dict")],
    )
    def get_element(
        iframe_ctx: dict[str, Any],
        xpath: str,
        index: int = 0,
        timeout: float = 10.0,
    ) -> dict[str, Any]:
        """通过 XPath 在目标跨域 IFrame 中获取单个元素对象。"""
        xp = str(xpath or "").strip()
        if not xp:
            raise ValueError("xpath 不能为空")
        iframe_xpath = str(iframe_ctx.get("iframe_xpath") or "")
        js = (
            f"const doc = __resolveDoc({json.dumps(iframe_xpath)});"
            f"const el = __resolveTarget(doc, '', {json.dumps(xp)}, {int(index)});"
            "if (!el) return null;"
            "return { element_id: __registerEl(el), tag: (el.tagName || '').toLowerCase(), "
            "text: String(el.innerText || el.textContent || '').trim(), "
            "visible: __isVisible(el), rect: __packRect(el) };"
        )
        deadline = time.time() + max(0.2, float(timeout or 10.0))
        while True:
            hit = _eval_in_frame(iframe_ctx, js)
            if isinstance(hit, dict) and hit.get("element_id"):
                hit["xpath"] = xp
                hit["index"] = int(index)
                hit["frame_url_match"] = str(iframe_ctx.get("frame_url_match") or "")
                hit["iframe_ctx"] = iframe_ctx
                return hit
            if time.time() >= deadline:
                raise LookupError(f"在目标帧中未找到 XPath 元素: {xp} (index={index})")
            time.sleep(0.2)

    @staticmethod
    @atomicMg.atomic(
        "CrossOriginXPath",
        inputList=[
            atomicMg.param("iframe_ctx", types="Dict"),
            atomicMg.param("xpath", types="Str"),
            atomicMg.param("max_count", types="Int", required=False),
            atomicMg.param("timeout", types="Float", required=False),
        ],
        outputList=[atomicMg.param("elements", types="List")],
    )
    def get_similar_elements(
        iframe_ctx: dict[str, Any],
        xpath: str,
        max_count: int = 0,
        timeout: float = 10.0,
    ) -> list[dict[str, Any]]:
        """通过 XPath 在目标跨域 IFrame 中获取所有匹配的相似元素对象列表。"""
        xp = str(xpath or "").strip()
        if not xp:
            raise ValueError("xpath 不能为空")
        iframe_xpath = str(iframe_ctx.get("iframe_xpath") or "")
        limit = max(0, int(max_count or 0))
        js = (
            f"const doc = __resolveDoc({json.dumps(iframe_xpath)});"
            f"const list = __evalAll(doc, {json.dumps(xp)});"
            f"const cap = {limit} > 0 ? Math.min(list.length, {limit}) : list.length;"
            "const out = [];"
            "for (let i = 0; i < cap; i++) {"
            "  const el = list[i];"
            "  out.push({ element_id: __registerEl(el), index: i, tag: (el.tagName || '').toLowerCase(), "
            "  text: String(el.innerText || el.textContent || '').trim(), visible: __isVisible(el), rect: __packRect(el) });"
            "}"
            "return out;"
        )
        deadline = time.time() + max(0.2, float(timeout or 10.0))
        while True:
            items = _eval_in_frame(iframe_ctx, js)
            if isinstance(items, list) and len(items) > 0:
                for it in items:
                    if isinstance(it, dict):
                        it["xpath"] = xp
                        it["frame_url_match"] = str(iframe_ctx.get("frame_url_match") or "")
                        it["iframe_ctx"] = iframe_ctx
                return items
            if time.time() >= deadline:
                return []
            time.sleep(0.2)

    @staticmethod
    @atomicMg.atomic(
        "CrossOriginXPath",
        inputList=[
            atomicMg.param("iframe_ctx", types="Dict", required=False),
            atomicMg.param("xpath", types="Str", required=False),
            atomicMg.param("element_obj", types="Dict", required=False),
            atomicMg.param(
                "click_type",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.SELECT.value,
                    params={
                        "filters": [
                            {"label": "单击左键 (left)", "value": "left"},
                            {"label": "双击左键 (double)", "value": "double"},
                            {"label": "右键点击 (right)", "value": "right"},
                        ]
                    },
                ),
                required=False,
            ),
            atomicMg.param("index", types="Int", required=False),
            atomicMg.param("scroll_into_view", types="Bool", required=False),
            atomicMg.param("timeout", types="Float", required=False),
        ],
        outputList=[atomicMg.param("click_result", types="Dict")],
    )
    def click_element(
        iframe_ctx: Any = None,
        xpath: str = "",
        element_obj: Any = None,
        click_type: str = "left",
        index: int = 0,
        scroll_into_view: bool = True,
        timeout: float = 10.0,
    ) -> dict[str, Any]:
        """在目标跨域 IFrame 中点击 XPath 元素（支持单击、双击、右键）。"""
        ctx, el_id, xp, _ = _extract_target(iframe_ctx, xpath, element_obj)
        iframe_xpath = str(ctx.get("iframe_xpath") or "")
        ctype = str(click_type or "left").strip().lower()
        js = (
            f"const doc = __resolveDoc({json.dumps(iframe_xpath)});"
            f"const el = __resolveTarget(doc, {json.dumps(el_id)}, {json.dumps(xp)}, {int(index)});"
            "if (!el) return { clicked: false };"
            f"if ({'true' if scroll_into_view else 'false'} && el.scrollIntoView) el.scrollIntoView({{ block: 'center', inline: 'center' }});"
            "const r = el.getBoundingClientRect();"
            "const cx = r.left + r.width / 2, cy = r.top + r.height / 2;"
            f"const ctype = {json.dumps(ctype)};"
            "const btn = ctype === 'right' ? 2 : 0;"
            "const evInit = { bubbles: true, cancelable: true, clientX: cx, clientY: cy, button: btn };"
            "el.dispatchEvent(new MouseEvent('mouseover', evInit));"
            "el.dispatchEvent(new MouseEvent('mousedown', evInit));"
            "el.dispatchEvent(new MouseEvent('mouseup', evInit));"
            "if (ctype === 'right') {"
            "  el.dispatchEvent(new MouseEvent('contextmenu', evInit));"
            "} else if (ctype === 'double') {"
            "  if (el.click) el.click(); else el.dispatchEvent(new MouseEvent('click', evInit));"
            "  el.dispatchEvent(new MouseEvent('dblclick', evInit));"
            "} else {"
            "  if (el.click) el.click(); else el.dispatchEvent(new MouseEvent('click', evInit));"
            "}"
            "return { clicked: true, tag: (el.tagName || '').toLowerCase(), click_type: ctype };"
        )
        deadline = time.time() + max(0.2, float(timeout or 10.0))
        while True:
            res = _eval_in_frame(ctx, js)
            if isinstance(res, dict) and res.get("clicked"):
                return res
            if time.time() >= deadline:
                raise LookupError(f"点击跨域元素失败，未找到目标元素: xpath={xp!r}, element_id={el_id!r}")
            time.sleep(0.2)

    @staticmethod
    @atomicMg.atomic(
        "CrossOriginXPath",
        inputList=[
            atomicMg.param("iframe_ctx", types="Dict", required=False),
            atomicMg.param("text", types="Str"),
            atomicMg.param("xpath", types="Str", required=False),
            atomicMg.param("element_obj", types="Dict", required=False),
            atomicMg.param("clear_first", types="Bool", required=False),
            atomicMg.param("press_enter", types="Bool", required=False),
            atomicMg.param("index", types="Int", required=False),
            atomicMg.param("timeout", types="Float", required=False),
        ],
        outputList=[atomicMg.param("fill_result", types="Dict")],
    )
    def fill_input(
        iframe_ctx: Any = None,
        text: str = "",
        xpath: str = "",
        element_obj: Any = None,
        clear_first: bool = True,
        press_enter: bool = False,
        index: int = 0,
        timeout: float = 10.0,
    ) -> dict[str, Any]:
        """在目标跨域 IFrame 中填写输入框（兼容 React/Vue 受控组件与 contenteditable）。"""
        ctx, el_id, xp, _ = _extract_target(iframe_ctx, xpath, element_obj)
        iframe_xpath = str(ctx.get("iframe_xpath") or "")
        js = (
            f"const doc = __resolveDoc({json.dumps(iframe_xpath)});"
            f"const el = __resolveTarget(doc, {json.dumps(el_id)}, {json.dumps(xp)}, {int(index)});"
            "if (!el) return { filled: false };"
            "if (el.scrollIntoView) el.scrollIntoView({ block: 'center', inline: 'center' });"
            "if (el.focus) el.focus();"
            f"const txt = {json.dumps(str(text))};"
            f"const clearFirst = {'true' if clear_first else 'false'};"
            "const tag = (el.tagName || '').toLowerCase();"
            "let finalVal = txt;"
            "if (tag === 'input' || tag === 'textarea') {"
            "  finalVal = clearFirst ? txt : (String(el.value || '') + txt);"
            "  const proto = tag === 'textarea' ? window.HTMLTextAreaElement.prototype : window.HTMLInputElement.prototype;"
            "  const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;"
            "  if (setter) setter.call(el, finalVal); else el.value = finalVal;"
            "} else if (el.isContentEditable) {"
            "  finalVal = clearFirst ? txt : (String(el.textContent || '') + txt);"
            "  el.textContent = finalVal;"
            "} else {"
            "  el.textContent = txt;"
            "}"
            "el.dispatchEvent(new Event('input', { bubbles: true }));"
            "el.dispatchEvent(new Event('change', { bubbles: true }));"
            f"if ({'true' if press_enter else 'false'}) {{"
            "  el.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', keyCode: 13, bubbles: true }));"
            "  el.dispatchEvent(new KeyboardEvent('keyup', { key: 'Enter', code: 'Enter', keyCode: 13, bubbles: true }));"
            "}"
            "return { filled: true, tag: tag, value: finalVal };"
        )
        deadline = time.time() + max(0.2, float(timeout or 10.0))
        while True:
            res = _eval_in_frame(ctx, js)
            if isinstance(res, dict) and res.get("filled"):
                return res
            if time.time() >= deadline:
                raise LookupError(f"填写跨域输入框失败，未找到目标元素: xpath={xp!r}, element_id={el_id!r}")
            time.sleep(0.2)

    @staticmethod
    @atomicMg.atomic(
        "CrossOriginXPath",
        inputList=[
            atomicMg.param("iframe_ctx", types="Dict"),
            atomicMg.param("xpath", types="Str"),
            atomicMg.param(
                "wait_state",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.SELECT.value,
                    params={
                        "filters": [
                            {"label": "等待元素出现 (appear)", "value": "appear"},
                            {"label": "等待元素可见 (visible)", "value": "visible"},
                            {"label": "等待元素消失 (disappear)", "value": "disappear"},
                        ]
                    },
                ),
                required=False,
            ),
            atomicMg.param("timeout", types="Float", required=False),
            atomicMg.param("poll_interval", types="Float", required=False),
        ],
        outputList=[atomicMg.param("wait_result", types="Dict")],
    )
    def wait_element(
        iframe_ctx: dict[str, Any],
        xpath: str,
        wait_state: str = "appear",
        timeout: float = 10.0,
        poll_interval: float = 0.25,
    ) -> dict[str, Any]:
        """等待跨域 IFrame 中的 XPath 元素出现、可见或消失。"""
        xp = str(xpath or "").strip()
        if not xp:
            raise ValueError("xpath 不能为空")
        state = str(wait_state or "appear").strip().lower()
        if state not in ("appear", "visible", "disappear"):
            raise ValueError(f"不支持的 wait_state: {wait_state}（可选 appear / visible / disappear）")

        iframe_xpath = str(iframe_ctx.get("iframe_xpath") or "")
        js = (
            f"const doc = __resolveDoc({json.dumps(iframe_xpath)});"
            f"const list = __evalAll(doc, {json.dumps(xp)});"
            "const visibleCount = list.filter(__isVisible).length;"
            "return { count: list.length, visibleCount: visibleCount };"
        )
        started = time.time()
        deadline = started + max(0.1, float(timeout or 10.0))
        interval = max(0.05, float(poll_interval or 0.25))

        last_count = 0
        while True:
            try:
                probe = _eval_in_frame(iframe_ctx, js)
                count = int(probe.get("count", 0)) if isinstance(probe, dict) else 0
                vis = int(probe.get("visibleCount", 0)) if isinstance(probe, dict) else 0
                last_count = count
                matched = (
                    (state == "appear" and count > 0)
                    or (state == "visible" and vis > 0)
                    or (state == "disappear" and count == 0)
                )
                if matched:
                    return {
                        "matched": True,
                        "wait_state": state,
                        "count": count,
                        "elapsed_seconds": round(time.time() - started, 3),
                    }
            except Exception:
                if state == "disappear":
                    return {
                        "matched": True,
                        "wait_state": state,
                        "count": 0,
                        "elapsed_seconds": round(time.time() - started, 3),
                    }

            if time.time() >= deadline:
                return {
                    "matched": False,
                    "wait_state": state,
                    "count": last_count,
                    "elapsed_seconds": round(time.time() - started, 3),
                }
            time.sleep(interval)

    @staticmethod
    @atomicMg.atomic(
        "CrossOriginXPath",
        inputList=[
            atomicMg.param("iframe_ctx", types="Dict", required=False),
            atomicMg.param("attr_name", types="Str"),
            atomicMg.param("xpath", types="Str", required=False),
            atomicMg.param("element_obj", types="Dict", required=False),
            atomicMg.param("index", types="Int", required=False),
            atomicMg.param("timeout", types="Float", required=False),
        ],
        outputList=[atomicMg.param("attr_value", types="Any")],
    )
    def get_attribute(
        iframe_ctx: Any = None,
        attr_name: str = "",
        xpath: str = "",
        element_obj: Any = None,
        index: int = 0,
        timeout: float = 10.0,
    ) -> Any:
        """获取跨域 IFrame 中指定 XPath 元素的属性值（兼容 HTML 属性与 DOM 属性）。"""
        aname = str(attr_name or "").strip()
        if not aname:
            raise ValueError("attr_name 不能为空")
        ctx, el_id, xp, _ = _extract_target(iframe_ctx, xpath, element_obj)
        iframe_xpath = str(ctx.get("iframe_xpath") or "")
        js = (
            f"const doc = __resolveDoc({json.dumps(iframe_xpath)});"
            f"const el = __resolveTarget(doc, {json.dumps(el_id)}, {json.dumps(xp)}, {int(index)});"
            "if (!el) return { found: false, value: null };"
            f"const k = {json.dumps(aname)};"
            "let v = el.getAttribute ? el.getAttribute(k) : null;"
            "if (v === null && (k in el)) v = el[k];"
            "return { found: true, value: v };"
        )
        deadline = time.time() + max(0.2, float(timeout or 10.0))
        while True:
            res = _eval_in_frame(ctx, js)
            if isinstance(res, dict) and res.get("found"):
                return res.get("value")
            if time.time() >= deadline:
                raise LookupError(f"获取跨域元素属性失败，未找到目标元素: xpath={xp!r}, attr={aname!r}")
            time.sleep(0.2)

    @staticmethod
    @atomicMg.atomic(
        "CrossOriginXPath",
        inputList=[
            atomicMg.param("iframe_ctx", types="Dict", required=False),
            atomicMg.param("xpath", types="Str", required=False),
            atomicMg.param("element_obj", types="Dict", required=False),
            atomicMg.param("index", types="Int", required=False),
            atomicMg.param("timeout", types="Float", required=False),
        ],
        outputList=[atomicMg.param("element_info", types="Dict")],
    )
    def get_element_info(
        iframe_ctx: Any = None,
        xpath: str = "",
        element_obj: Any = None,
        index: int = 0,
        timeout: float = 10.0,
    ) -> dict[str, Any]:
        """获取跨域 IFrame 中 XPath 元素的完整信息（文本、值、标签、属性集、可见性与坐标矩形）。"""
        ctx, el_id, xp, _ = _extract_target(iframe_ctx, xpath, element_obj)
        iframe_xpath = str(ctx.get("iframe_xpath") or "")
        js = (
            f"const doc = __resolveDoc({json.dumps(iframe_xpath)});"
            f"const el = __resolveTarget(doc, {json.dumps(el_id)}, {json.dumps(xp)}, {int(index)});"
            "if (!el) return null;"
            "const attrs = {};"
            "if (el.attributes) { for (const a of el.attributes) attrs[a.name] = a.value; }"
            "return {"
            "  tag: (el.tagName || '').toLowerCase(),"
            "  id: String(el.id || ''),"
            "  className: String(el.className || ''),"
            "  name: String(el.getAttribute ? (el.getAttribute('name') || '') : ''),"
            "  text: String(el.innerText || el.textContent || '').trim(),"
            "  value: ('value' in el) ? el.value : null,"
            "  href: el.href || (el.getAttribute ? el.getAttribute('href') : null),"
            "  src: el.src || (el.getAttribute ? el.getAttribute('src') : null),"
            "  html: String(el.outerHTML || ''),"
            "  visible: __isVisible(el),"
            "  disabled: Boolean(el.disabled),"
            "  checked: Boolean(el.checked),"
            "  rect: __packRect(el),"
            "  attributes: attrs"
            "};"
        )
        deadline = time.time() + max(0.2, float(timeout or 10.0))
        while True:
            info = _eval_in_frame(ctx, js)
            if isinstance(info, dict) and info.get("tag"):
                info["xpath"] = xp
                info["frame_url_match"] = str(ctx.get("frame_url_match") or "")
                return info
            if time.time() >= deadline:
                raise LookupError(f"获取跨域元素信息失败，未找到目标元素: xpath={xp!r}, element_id={el_id!r}")
            time.sleep(0.2)
