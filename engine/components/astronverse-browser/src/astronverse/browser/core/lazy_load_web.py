"""懒加载操作指令集（LazyLoadWeb）。

提供 2 个原子指令：
1. 获取相似元素列表-懒加载(web)（get_similar_elements_lazy）
2. 获取相似元素列表-懒加载-xpath(web)（get_similar_elements_lazy_xpath）

支持整页或局部滚动容器的边滚动边采集、虚拟列表去重、分批获取（batch_size）、
无新增自动终止及跨域 iframe（frame_url_match）。
"""

from __future__ import annotations

import json
import time
from typing import Any, Callable

from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta
from astronverse.actionlib.atomic import atomicMg

_JS_LAZY_HELPERS = r"""
function __findAll(selector, useXpath) {
  if (!selector) return [];
  if (useXpath || selector.startsWith("/") || selector.startsWith("(")) {
    const snap = document.evaluate(selector, document, null, XPathResult.ORDERED_NODE_SNAPSHOT_TYPE, null);
    const out = [];
    for (let i = 0; i < snap.snapshotLength; i++) {
      const n = snap.snapshotItem(i);
      if (n && n.nodeType === 1) out.push(n);
    }
    return out;
  }
  return Array.from(document.querySelectorAll(selector));
}
function __findOne(selector) {
  if (!selector) return null;
  if (selector.startsWith("/") || selector.startsWith("(")) {
    return document.evaluate(selector, document, null, XPathResult.FIRST_ORDERED_NODE_TYPE, null).singleNodeValue;
  }
  return document.querySelector(selector);
}
function __serializeNode(el, attrName) {
  const r = el.getBoundingClientRect ? el.getBoundingClientRect() : { left: 0, top: 0, width: 0, height: 0 };
  const text = String(el.innerText || el.textContent || "").trim();
  const href = el.getAttribute ? (el.getAttribute("href") || "") : "";
  const id = el.id || (el.getAttribute ? (el.getAttribute("data-id") || el.getAttribute("data-key") || "") : "");
  const attrVal = attrName && el.getAttribute ? (el.getAttribute(attrName) || "") : "";
  return {
    tag: String(el.tagName || "").toLowerCase(),
    id: String(id),
    text: text,
    href: String(href),
    html: String(el.outerHTML || "").slice(0, 2000),
    attr: String(attrVal),
    rect: { x: Math.round(r.left), y: Math.round(r.top), width: Math.round(r.width), height: Math.round(r.height) }
  };
}
"""


def _eval_js(
    browser_obj: Any,
    js_body: str,
    frame_url_match: str = "",
    js_executor: Callable[[str], Any] | None = None,
) -> Any:
    wrapped = f"(() => {{\n{_JS_LAZY_HELPERS}\n{js_body}\n}})()"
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


def _make_dedup_key(item: dict[str, Any], dedup_key: str) -> str | None:
    mode = str(dedup_key or "signature").strip().lower()
    if mode == "none":
        return None
    if mode == "text":
        return str(item.get("text") or "")
    if mode == "href":
        return str(item.get("href") or item.get("text") or "")
    return f"{item.get('tag','')}|{item.get('id','')}|{item.get('href','')}|{item.get('text','')}"


def _format_item(item: dict[str, Any], extract_field: str) -> Any:
    mode = str(extract_field or "info").strip().lower()
    if mode == "text":
        return item.get("text", "")
    if mode == "html":
        return item.get("html", "")
    if mode == "href":
        return item.get("href", "")
    if mode == "attr":
        return item.get("attr", "")
    return item


def _collect_lazy_elements(
    browser_obj: Any,
    selector: str,
    use_xpath: bool,
    scroll_container: str = "",
    scroll_step: int = 600,
    batch_size: int = -1,
    max_items: int = 0,
    max_scrolls: int = 50,
    wait_timeout: float = 3.0,
    scroll_interval: float = 0.4,
    extract_field: str = "info",
    attr_name: str = "",
    dedup_key: str = "signature",
    frame_url_match: str = "",
    js_executor: Callable[[str], Any] | None = None,
) -> list[Any]:
    sel = str(selector or "").strip()
    if not sel:
        raise ValueError("元素选择器 / XPath 不能为空")

    limit = max(0, int(max_items or 0))
    rounds = max(0, int(max_scrolls if max_scrolls is not None else 50))
    batch = int(batch_size if batch_size is not None else -1)
    step = int(scroll_step if scroll_step is not None else 600)
    wait_sec = max(0.0, float(wait_timeout if wait_timeout is not None else 3.0))
    interval = max(0.0, float(scroll_interval if scroll_interval is not None else 0.4))
    container = str(scroll_container or "").strip()

    collected: list[Any] = []
    seen: set[str] = set()

    def _snapshot() -> list[dict[str, Any]]:
        js = (
            f"const nodes = __findAll({json.dumps(sel)}, {'true' if use_xpath else 'false'});"
            f"return nodes.map(n => __serializeNode(n, {json.dumps(str(attr_name or ''))}));"
        )
        res = _eval_js(browser_obj, js, frame_url_match=frame_url_match, js_executor=js_executor)
        return [x for x in res if isinstance(x, dict)] if isinstance(res, list) else []

    def _absorb(nodes: list[dict[str, Any]]) -> int:
        added = 0
        for node in nodes:
            if batch > 0 and added >= batch:
                break
            if limit > 0 and len(collected) >= limit:
                break
            dk = _make_dedup_key(node, dedup_key)
            if dk is not None:
                if dk in seen:
                    continue
                seen.add(dk)
            collected.append(_format_item(node, extract_field))
            added += 1
        return added

    def _scroll_once() -> bool:
        js = (
            f"const cSel = {json.dumps(container)};"
            f"const step = {step};"
            f"const nodes = __findAll({json.dumps(sel)}, {'true' if use_xpath else 'false'});"
            "if (cSel) {"
            "  const c = __findOne(cSel);"
            "  if (!c) return false;"
            "  const before = c.scrollTop;"
            "  if (step > 0) c.scrollTop = before + step;"
            "  else if (nodes.length > 0 && nodes[nodes.length - 1].scrollIntoView) nodes[nodes.length - 1].scrollIntoView({ block: 'end' });"
            "  else c.scrollTop = c.scrollHeight;"
            "  return c.scrollTop > before || (c.scrollTop + c.clientHeight < c.scrollHeight);"
            "} else {"
            "  const el = document.scrollingElement || document.documentElement || document.body;"
            "  const before = window.scrollY || el.scrollTop || 0;"
            "  if (step > 0) window.scrollBy(0, step);"
            "  else if (nodes.length > 0 && nodes[nodes.length - 1].scrollIntoView) nodes[nodes.length - 1].scrollIntoView({ block: 'end' });"
            "  else window.scrollTo(0, el.scrollHeight);"
            "  const after = window.scrollY || el.scrollTop || 0;"
            "  return after > before || (after + window.innerHeight < el.scrollHeight);"
            "}"
        )
        return bool(_eval_js(browser_obj, js, frame_url_match=frame_url_match, js_executor=js_executor))

    # 初始屏采集
    _absorb(_snapshot())
    if limit > 0 and len(collected) >= limit:
        return collected

    # 边滚边采集
    for _ in range(rounds):
        moved = _scroll_once()
        if interval > 0:
            time.sleep(interval)

        added = _absorb(_snapshot())
        if limit > 0 and len(collected) >= limit:
            break

        if added == 0:
            # 等待异步懒加载响应
            deadline = time.monotonic() + wait_sec
            while added == 0 and time.monotonic() < deadline:
                poll = min(0.2, max(0.01, deadline - time.monotonic()))
                time.sleep(poll)
                added = _absorb(_snapshot())
                if limit > 0 and len(collected) >= limit:
                    break
            if added == 0 and not moved:
                break
            if added == 0:
                break

    return collected


class LazyLoadWeb:
    """懒加载操作指令集。"""

    @staticmethod
    @atomicMg.atomic(
        "LazyLoadWeb",
        inputList=[
            atomicMg.param("browser_obj", types="Any"),
            atomicMg.param("selector", types="Str"),
            atomicMg.param("wait_timeout", types="Float", required=False),
            atomicMg.param("batch_size", types="Int", required=False),
            atomicMg.param("max_items", types="Int", required=False),
            atomicMg.param("max_scrolls", types="Int", required=False),
            atomicMg.param("scroll_container", types="Str", required=False),
            atomicMg.param("scroll_step", types="Int", required=False),
            atomicMg.param("scroll_interval", types="Float", required=False),
            atomicMg.param(
                "extract_field",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.SELECT.value,
                    params={
                        "filters": [
                            {"label": "完整元素信息 (info)", "value": "info"},
                            {"label": "元素文本 (text)", "value": "text"},
                            {"label": "链接地址 (href)", "value": "href"},
                            {"label": "元素源码 (html)", "value": "html"},
                            {"label": "指定属性 (attr)", "value": "attr"},
                        ]
                    },
                ),
                required=False,
            ),
            atomicMg.param("attr_name", types="Str", required=False),
            atomicMg.param("dedup_key", types="Str", required=False),
            atomicMg.param("frame_url_match", types="Str", required=False),
        ],
        outputList=[atomicMg.param("lazy_elements", types="List")],
    )
    def get_similar_elements_lazy(
        browser_obj: Any,
        selector: str,
        wait_timeout: float = 3.0,
        batch_size: int = -1,
        max_items: int = 0,
        max_scrolls: int = 50,
        scroll_container: str = "",
        scroll_step: int = 600,
        scroll_interval: float = 0.4,
        extract_field: str = "info",
        attr_name: str = "",
        dedup_key: str = "signature",
        frame_url_match: str = "",
        js_executor: Callable[[str], Any] | None = None,
    ) -> list[Any]:
        """获取相似元素列表-懒加载(web)：边滚动边收集动态加载的相似网页元素并自动去重。"""
        return _collect_lazy_elements(
            browser_obj=browser_obj,
            selector=selector,
            use_xpath=False,
            scroll_container=scroll_container,
            scroll_step=scroll_step,
            batch_size=batch_size,
            max_items=max_items,
            max_scrolls=max_scrolls,
            wait_timeout=wait_timeout,
            scroll_interval=scroll_interval,
            extract_field=extract_field,
            attr_name=attr_name,
            dedup_key=dedup_key,
            frame_url_match=frame_url_match,
            js_executor=js_executor,
        )

    @staticmethod
    @atomicMg.atomic(
        "LazyLoadWeb",
        inputList=[
            atomicMg.param("browser_obj", types="Any"),
            atomicMg.param("xpath", types="Str"),
            atomicMg.param("wait_timeout", types="Float", required=False),
            atomicMg.param("batch_size", types="Int", required=False),
            atomicMg.param("max_items", types="Int", required=False),
            atomicMg.param("max_scrolls", types="Int", required=False),
            atomicMg.param("scroll_container", types="Str", required=False),
            atomicMg.param("scroll_step", types="Int", required=False),
            atomicMg.param("scroll_interval", types="Float", required=False),
            atomicMg.param(
                "extract_field",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.SELECT.value,
                    params={
                        "filters": [
                            {"label": "完整元素信息 (info)", "value": "info"},
                            {"label": "元素文本 (text)", "value": "text"},
                            {"label": "链接地址 (href)", "value": "href"},
                            {"label": "元素源码 (html)", "value": "html"},
                            {"label": "指定属性 (attr)", "value": "attr"},
                        ]
                    },
                ),
                required=False,
            ),
            atomicMg.param("attr_name", types="Str", required=False),
            atomicMg.param("dedup_key", types="Str", required=False),
            atomicMg.param("frame_url_match", types="Str", required=False),
        ],
        outputList=[atomicMg.param("lazy_elements", types="List")],
    )
    def get_similar_elements_lazy_xpath(
        browser_obj: Any,
        xpath: str,
        wait_timeout: float = 3.0,
        batch_size: int = -1,
        max_items: int = 0,
        max_scrolls: int = 50,
        scroll_container: str = "",
        scroll_step: int = 600,
        scroll_interval: float = 0.4,
        extract_field: str = "info",
        attr_name: str = "",
        dedup_key: str = "signature",
        frame_url_match: str = "",
        js_executor: Callable[[str], Any] | None = None,
    ) -> list[Any]:
        """获取相似元素列表-懒加载-xpath(web)：按 XPath 边滚动边收集动态加载的相似元素并自动去重。"""
        return _collect_lazy_elements(
            browser_obj=browser_obj,
            selector=xpath,
            use_xpath=True,
            scroll_container=scroll_container,
            scroll_step=scroll_step,
            batch_size=batch_size,
            max_items=max_items,
            max_scrolls=max_scrolls,
            wait_timeout=wait_timeout,
            scroll_interval=scroll_interval,
            extract_field=extract_field,
            attr_name=attr_name,
            dedup_key=dedup_key,
            frame_url_match=frame_url_match,
            js_executor=js_executor,
        )
