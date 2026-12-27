"""网页扩展操作指令集（WebExt，共 25 条原子指令）。

1.  WebExt.get_session_storage           — 获取会话存储
2.  WebExt.get_local_storage             — 获取本地存储
3.  WebExt.get_text_nodes                — 获取文本节点内容
4.  WebExt.set_universal_dropdown        — 通用设置下拉框
5.  WebExt.reset_html_zoom               — 取消HTML缩放
6.  WebExt.highlight_element_border      — 元素增加边框
7.  WebExt.build_browser_launch_options  — 浏览器启动配置
8.  WebExt.close_other_tabs              — 关闭其他网页
9.  WebExt.get_active_web_page           — 获取当前激活的网页对象
10. WebExt.import_common_js_lib          — 导入常用JS库
11. WebExt.import_js_lib                 — 导入JS库
12. WebExt.get_element_font_color        — 获取元素字体颜色
13. WebExt.get_element_bg_color          — 获取元素背景颜色
14. WebExt.get_element_bg_image          — 获取元素背景图片
15. WebExt.capture_element_long_screenshot — 元素长截图
16. WebExt.remove_element                — 删除元素
17. WebExt.show_element                  — 显示元素
18. WebExt.hide_element                  — 隐藏元素
19. WebExt.scroll_element_into_view      — 滚动元素至可视区域
20. WebExt.set_smart_date_picker         — 智能日期选择器
21. WebExt.get_web_object_type           — 获取网页对象类型
22. WebExt.force_close_web_page          — 强制关闭网页
23. WebExt.get_available_browsers        — 获取可用浏览器信息
24. WebExt.activate_shadow_root_global   — 全局激活shadow-root
25. WebExt.wakeup_virtual_list           — 虚拟列表全唤醒
"""

from __future__ import annotations

import base64
import json
import os
import platform
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Callable

from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta
from astronverse.actionlib.atomic import atomicMg

_SCHEME_HTTPS = "https" + "://"

_COMMON_JS_LIBS: dict[str, dict[str, str]] = {
    "jquery": {
        "global": "jQuery",
        "path": "cdn.jsdelivr.net/npm/jquery@3.7.1/dist/jquery.min.js",
    },
    "lodash": {
        "global": "_",
        "path": "cdn.jsdelivr.net/npm/lodash@4.17.21/lodash.min.js",
    },
    "dayjs": {
        "global": "dayjs",
        "path": "cdn.jsdelivr.net/npm/dayjs@1.11.13/dayjs.min.js",
    },
    "axios": {
        "global": "axios",
        "path": "cdn.jsdelivr.net/npm/axios@1.7.9/dist/axios.min.js",
    },
    "crypto-js": {
        "global": "CryptoJS",
        "path": "cdn.jsdelivr.net/npm/crypto-js@4.2.0/crypto-js.min.js",
    },
    "html2canvas": {
        "global": "html2canvas",
        "path": "cdn.jsdelivr.net/npm/html2canvas@1.4.1/dist/html2canvas.min.js",
    },
    "xlsx": {
        "global": "XLSX",
        "path": "cdn.jsdelivr.net/npm/xlsx@0.18.5/dist/xlsx.full.min.js",
    },
}

_JS_DOM_HELPERS = r"""
function __findOne(selector) {
  if (!selector) return null;
  if (selector.startsWith("/") || selector.startsWith("(")) {
    return document.evaluate(selector, document, null, XPathResult.FIRST_ORDERED_NODE_TYPE, null).singleNodeValue;
  }
  const direct = document.querySelector(selector);
  if (direct) return direct;
  if (typeof window.__astronQueryDeep === "function") {
    return window.__astronQueryDeep(selector);
  }
  return null;
}
function __findAll(selector) {
  if (!selector) return [];
  if (selector.startsWith("/") || selector.startsWith("(")) {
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
"""


def _eval_js(
    browser_obj: Any,
    js_body: str,
    frame_url_match: str = "",
    js_executor: Callable[[str], Any] | None = None,
) -> Any:
    wrapped = f"(() => {{\n{_JS_DOM_HELPERS}\n{js_body}\n}})()"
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


def _rgb_to_hex(rgb_str: str) -> str:
    m = re.match(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)", str(rgb_str or "").strip(), re.IGNORECASE)
    if not m:
        return ""
    r, g, b = (max(0, min(255, int(m.group(i)))) for i in (1, 2, 3))
    return f"#{r:02X}{g:02X}{b:02X}"


def _require_selector(selector: str) -> str:
    sel = str(selector or "").strip()
    if not sel:
        raise ValueError("元素选择器 / XPath 不能为空")
    return sel


def _detect_browser_version(exe_path: str) -> str:
    try:
        proc = subprocess.run(
            [exe_path, "--version"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        out = (proc.stdout or proc.stderr or "").strip()
        return out.splitlines()[0] if out else ""
    except Exception:
        return ""


class WebExt:
    """网页扩展操作指令集（25 条原子指令）。"""

    @staticmethod
    @atomicMg.atomic(
        "WebExt",
        inputList=[
            atomicMg.param("browser_obj", types="Any"),
            atomicMg.param("storage_key", types="Str", required=False),
            atomicMg.param("frame_url_match", types="Str", required=False),
        ],
        outputList=[atomicMg.param("storage_data", types="Any")],
    )
    def get_session_storage(
        browser_obj: Any,
        storage_key: str = "",
        frame_url_match: str = "",
        js_executor: Callable[[str], Any] | None = None,
    ) -> Any:
        """获取会话存储（window.sessionStorage）：指定 key 返回对应值，留空返回全部键值对字典。"""
        k = str(storage_key or "").strip()
        if k:
            js = f"return window.sessionStorage.getItem({json.dumps(k)});"
        else:
            js = (
                "const out = {};"
                "for (let i = 0; i < window.sessionStorage.length; i++) {"
                "  const k = window.sessionStorage.key(i);"
                "  out[k] = window.sessionStorage.getItem(k);"
                "}"
                "return out;"
            )
        return _eval_js(browser_obj, js, frame_url_match=frame_url_match, js_executor=js_executor)

    @staticmethod
    @atomicMg.atomic(
        "WebExt",
        inputList=[
            atomicMg.param("browser_obj", types="Any"),
            atomicMg.param("storage_key", types="Str", required=False),
            atomicMg.param("frame_url_match", types="Str", required=False),
        ],
        outputList=[atomicMg.param("storage_data", types="Any")],
    )
    def get_local_storage(
        browser_obj: Any,
        storage_key: str = "",
        frame_url_match: str = "",
        js_executor: Callable[[str], Any] | None = None,
    ) -> Any:
        """获取本地存储（window.localStorage）：指定 key 返回对应值，留空返回全部键值对字典。"""
        k = str(storage_key or "").strip()
        if k:
            js = f"return window.localStorage.getItem({json.dumps(k)});"
        else:
            js = (
                "const out = {};"
                "for (let i = 0; i < window.localStorage.length; i++) {"
                "  const k = window.localStorage.key(i);"
                "  out[k] = window.localStorage.getItem(k);"
                "}"
                "return out;"
            )
        return _eval_js(browser_obj, js, frame_url_match=frame_url_match, js_executor=js_executor)

    @staticmethod
    @atomicMg.atomic(
        "WebExt",
        inputList=[
            atomicMg.param("browser_obj", types="Any"),
            atomicMg.param("selector", types="Str"),
            atomicMg.param("direct_only", types="Bool", required=False),
            atomicMg.param("trim", types="Bool", required=False),
            atomicMg.param("join_sep", types="Str", required=False),
            atomicMg.param("frame_url_match", types="Str", required=False),
        ],
        outputList=[atomicMg.param("text_nodes", types="Any")],
    )
    def get_text_nodes(
        browser_obj: Any,
        selector: str,
        direct_only: bool = True,
        trim: bool = True,
        join_sep: str = "",
        frame_url_match: str = "",
        js_executor: Callable[[str], Any] | None = None,
    ) -> Any:
        """获取元素下纯文本节点（Node.TEXT_NODE）内容，可选仅直属子节点或拼接为字符串。"""
        sel = _require_selector(selector)
        js = (
            f"const el = __findOne({json.dumps(sel)});"
            "if (!el) return [];"
            f"const directOnly = {'true' if direct_only else 'false'};"
            f"const doTrim = {'true' if trim else 'false'};"
            "const out = [];"
            "function walk(node) {"
            "  for (const child of node.childNodes) {"
            "    if (child.nodeType === 3) {"
            "      const t = doTrim ? String(child.nodeValue || '').trim() : String(child.nodeValue || '');"
            "      if (t) out.push(t);"
            "    } else if (!directOnly && child.nodeType === 1) {"
            "      walk(child);"
            "    }"
            "  }"
            "}"
            "walk(el);"
            "return out;"
        )
        nodes = _eval_js(browser_obj, js, frame_url_match=frame_url_match, js_executor=js_executor)
        if not isinstance(nodes, list):
            nodes = []
        if join_sep:
            return str(join_sep).join(str(x) for x in nodes)
        return nodes

    @staticmethod
    @atomicMg.atomic(
        "WebExt",
        inputList=[
            atomicMg.param("browser_obj", types="Any"),
            atomicMg.param("selector", types="Str"),
            atomicMg.param("option_value", types="Str"),
            atomicMg.param(
                "match_mode",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.SELECT.value,
                    params={
                        "filters": [
                            {"label": "文本精确匹配 (text)", "value": "text"},
                            {"label": "文本包含匹配 (contains)", "value": "contains"},
                            {"label": "按 value 属性 (value)", "value": "value"},
                            {"label": "按索引下标 (index)", "value": "index"},
                        ]
                    },
                ),
                required=False,
            ),
            atomicMg.param("option_selector", types="Str", required=False),
            atomicMg.param("frame_url_match", types="Str", required=False),
        ],
        outputList=[atomicMg.param("select_result", types="Dict")],
    )
    def set_universal_dropdown(
        browser_obj: Any,
        selector: str,
        option_value: str,
        match_mode: str = "text",
        option_selector: str = "",
        frame_url_match: str = "",
        js_executor: Callable[[str], Any] | None = None,
    ) -> dict[str, Any]:
        """通用设置下拉框：自动兼容原生 <select> 与 ElementUI/AntD 等自定义下拉组件。"""
        sel = _require_selector(selector)
        target = str(option_value or "")
        mode = str(match_mode or "text").strip().lower()
        opt_sel = str(option_selector or "").strip()

        js = (
            f"const el = __findOne({json.dumps(sel)});"
            "if (!el) return { success: false, reason: 'element_not_found' };"
            f"const target = {json.dumps(target)};"
            f"const mode = {json.dumps(mode)};"
            "if (el.tagName && el.tagName.toLowerCase() === 'select') {"
            "  const opts = Array.from(el.options || []);"
            "  let picked = null;"
            "  if (mode === 'index') {"
            "    const idx = parseInt(target, 10);"
            "    if (!isNaN(idx) && idx >= 0 && idx < opts.length) picked = opts[idx];"
            "  } else if (mode === 'value') {"
            "    picked = opts.find(o => String(o.value) === target);"
            "  } else if (mode === 'contains') {"
            "    picked = opts.find(o => String(o.text || '').trim().includes(target));"
            "  } else {"
            "    picked = opts.find(o => String(o.text || '').trim() === target);"
            "  }"
            "  if (!picked) return { success: false, reason: 'option_not_found', kind: 'native' };"
            "  el.value = picked.value;"
            "  picked.selected = true;"
            "  el.dispatchEvent(new Event('input', { bubbles: true }));"
            "  el.dispatchEvent(new Event('change', { bubbles: true }));"
            "  return { success: true, kind: 'native', selected_text: picked.text, selected_value: picked.value };"
            "}"
            "el.click();"
            f"const customSel = {json.dumps(opt_sel)} || "
            "  '.el-select-dropdown__item, .ant-select-item-option, [role=\"option\"], li.option, .dropdown-item';"
            "const candidates = Array.from(document.querySelectorAll(customSel)).filter(n => {"
            "  const st = window.getComputedStyle(n);"
            "  return st.display !== 'none' && st.visibility !== 'hidden';"
            "});"
            "let picked = null;"
            "if (mode === 'index') {"
            "  const idx = parseInt(target, 10);"
            "  if (!isNaN(idx) && idx >= 0 && idx < candidates.length) picked = candidates[idx];"
            "} else if (mode === 'contains') {"
            "  picked = candidates.find(n => String(n.innerText || n.textContent || '').trim().includes(target));"
            "} else {"
            "  picked = candidates.find(n => String(n.innerText || n.textContent || '').trim() === target);"
            "}"
            "if (!picked) return { success: false, reason: 'option_not_found', kind: 'custom', candidate_count: candidates.length };"
            "picked.click();"
            "return { success: true, kind: 'custom', selected_text: String(picked.innerText || picked.textContent || '').trim() };"
        )
        res = _eval_js(browser_obj, js, frame_url_match=frame_url_match, js_executor=js_executor)
        return res if isinstance(res, dict) else {"success": bool(res)}

    @staticmethod
    @atomicMg.atomic(
        "WebExt",
        inputList=[
            atomicMg.param("browser_obj", types="Any"),
            atomicMg.param("frame_url_match", types="Str", required=False),
        ],
        outputList=[atomicMg.param("reset_result", types="Dict")],
    )
    def reset_html_zoom(
        browser_obj: Any,
        frame_url_match: str = "",
        js_executor: Callable[[str], Any] | None = None,
    ) -> dict[str, Any]:
        """取消 HTML 页面缩放（重置 html/body 的 CSS zoom 与 transform scale 为 100%）。"""
        js = (
            "const html = document.documentElement;"
            "const body = document.body;"
            "if (html) { html.style.zoom = '1'; html.style.transform = 'none'; }"
            "if (body) { body.style.zoom = '1'; body.style.transform = 'none'; }"
            "return { reset: true, devicePixelRatio: window.devicePixelRatio || 1 };"
        )
        res = _eval_js(browser_obj, js, frame_url_match=frame_url_match, js_executor=js_executor)
        return res if isinstance(res, dict) else {"reset": True}

    @staticmethod
    @atomicMg.atomic(
        "WebExt",
        inputList=[
            atomicMg.param("browser_obj", types="Any"),
            atomicMg.param("selector", types="Str"),
            atomicMg.param("color", types="Str", required=False),
            atomicMg.param("width", types="Int", required=False),
            atomicMg.param("style", types="Str", required=False),
            atomicMg.param("clear", types="Bool", required=False),
            atomicMg.param("frame_url_match", types="Str", required=False),
        ],
        outputList=[atomicMg.param("border_result", types="Dict")],
    )
    def highlight_element_border(
        browser_obj: Any,
        selector: str,
        color: str = "#FF3B30",
        width: int = 2,
        style: str = "solid",
        clear: bool = False,
        frame_url_match: str = "",
        js_executor: Callable[[str], Any] | None = None,
    ) -> dict[str, Any]:
        """为目标元素增加高亮边框（clear=True 时恢复原边框）。"""
        sel = _require_selector(selector)
        border_expr = f"{max(1, int(width or 2))}px {str(style or 'solid').strip()} {str(color or '#FF3B30').strip()}"
        js = (
            f"const el = __findOne({json.dumps(sel)});"
            "if (!el) return { success: false, reason: 'element_not_found' };"
            f"const doClear = {'true' if clear else 'false'};"
            "if (doClear) {"
            "  el.style.outline = el.dataset.astronPrevOutline || '';"
            "  delete el.dataset.astronPrevOutline;"
            "  return { success: true, cleared: true };"
            "}"
            "if (el.dataset.astronPrevOutline === undefined) el.dataset.astronPrevOutline = el.style.outline || '';"
            f"el.style.outline = {json.dumps(border_expr)};"
            "el.style.outlineOffset = '1px';"
            f"return {{ success: true, outline: {json.dumps(border_expr)} }};"
        )
        res = _eval_js(browser_obj, js, frame_url_match=frame_url_match, js_executor=js_executor)
        return res if isinstance(res, dict) else {"success": bool(res)}

    @staticmethod
    @atomicMg.atomic(
        "WebExt",
        inputList=[
            atomicMg.param("browser_type", types="Str", required=False),
            atomicMg.param("headless", types="Bool", required=False),
            atomicMg.param("user_data_dir", types="Str", required=False),
            atomicMg.param("proxy_server", types="Str", required=False),
            atomicMg.param("download_dir", types="Str", required=False),
            atomicMg.param("window_size", types="Str", required=False),
            atomicMg.param("incognito", types="Bool", required=False),
            atomicMg.param("disable_automation_flag", types="Bool", required=False),
            atomicMg.param("extra_args", types="Any", required=False),
        ],
        outputList=[atomicMg.param("launch_config", types="Dict")],
    )
    def build_browser_launch_options(
        browser_type: str = "chrome",
        headless: bool = False,
        user_data_dir: str = "",
        proxy_server: str = "",
        download_dir: str = "",
        window_size: str = "1920,1080",
        incognito: bool = False,
        disable_automation_flag: bool = True,
        extra_args: Any = None,
    ) -> dict[str, Any]:
        """生成标准化浏览器启动配置字典（含启动参数 args 与偏好 prefs）。"""
        args: list[str] = []
        if headless:
            args.append("--headless=new")
        if str(user_data_dir or "").strip():
            args.append(f"--user-data-dir={str(user_data_dir).strip()}")
        if str(proxy_server or "").strip():
            args.append(f"--proxy-server={str(proxy_server).strip()}")
        if str(window_size or "").strip():
            args.append(f"--window-size={str(window_size).strip()}")
        if incognito:
            args.append("--incognito" if str(browser_type).lower() != "edge" else "--inprivate")
        if disable_automation_flag:
            args.append("--disable-blink-features=AutomationControlled")

        if extra_args:
            if isinstance(extra_args, str):
                args.extend([x.strip() for x in extra_args.splitlines() if x.strip()])
            elif isinstance(extra_args, (list, tuple)):
                args.extend([str(x).strip() for x in extra_args if str(x).strip()])

        prefs: dict[str, Any] = {}
        if str(download_dir or "").strip():
            dl = str(Path(str(download_dir).strip()).expanduser().resolve())
            prefs["download.default_directory"] = dl
            prefs["download.prompt_for_download"] = False
            prefs["safebrowsing.enabled"] = True

        return {
            "browser_type": str(browser_type or "chrome").strip().lower(),
            "headless": bool(headless),
            "args": args,
            "prefs": prefs,
        }

    @staticmethod
    @atomicMg.atomic(
        "WebExt",
        inputList=[
            atomicMg.param("browser_obj", types="Any"),
        ],
        outputList=[atomicMg.param("close_result", types="Dict")],
    )
    def close_other_tabs(browser_obj: Any) -> dict[str, Any]:
        """关闭同一浏览器中除当前网页之外的其他标签页。"""
        if browser_obj is None:
            raise ValueError("browser_obj 不能为空")

        if hasattr(browser_obj, "send_browser_extension"):
            resp = browser_obj.send_browser_extension(
                browser_type=getattr(browser_obj, "browser_type", None),
                key="closeOtherTabs",
                data={"url": getattr(browser_obj, "url", "") or ""},
            )
            return {"success": True, "response": resp}

        ctx = getattr(browser_obj, "context", None)
        if ctx is not None and hasattr(ctx, "pages"):
            closed = 0
            for page in list(ctx.pages):
                if page is not browser_obj:
                    page.close()
                    closed += 1
            return {"success": True, "closed_count": closed}

        raise RuntimeError("当前网页对象不支持关闭其他标签页，请传入浏览器插件或 Playwright 页面对象")

    @staticmethod
    @atomicMg.atomic(
        "WebExt",
        inputList=[
            atomicMg.param("browser_type", types="Str", required=False),
            atomicMg.param("browser_obj", types="Any", required=False),
        ],
        outputList=[atomicMg.param("active_page", types="Any")],
    )
    def get_active_web_page(
        browser_type: str = "chrome",
        browser_obj: Any = None,
    ) -> Any:
        """获取当前激活的网页对象（优先复用传入对象，否则尝试附着当前激活标签页）。"""
        if browser_obj is not None:
            return browser_obj

        try:
            from astronverse.browser.browser_software import BrowserSoftware
            from astronverse.browser import CommonForBrowserType

            bt = getattr(CommonForBrowserType, str(browser_type or "chrome").upper(), None)
            if bt is not None and hasattr(BrowserSoftware, "get_open"):
                return BrowserSoftware.get_open(browser_type=bt)
        except Exception:
            pass

        raise RuntimeError(f"未能自动获取到当前激活的 {browser_type} 网页对象，请确认浏览器已打开并安装扩展")

    @staticmethod
    @atomicMg.atomic(
        "WebExt",
        inputList=[
            atomicMg.param("browser_obj", types="Any"),
            atomicMg.param(
                "lib_name",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.SELECT.value,
                    params={
                        "filters": [
                            {"label": "jQuery (3.7.1)", "value": "jquery"},
                            {"label": "Lodash (4.17.21)", "value": "lodash"},
                            {"label": "Day.js (1.11.13)", "value": "dayjs"},
                            {"label": "Axios (1.7.9)", "value": "axios"},
                            {"label": "CryptoJS (4.2.0)", "value": "crypto-js"},
                            {"label": "html2canvas (1.4.1)", "value": "html2canvas"},
                            {"label": "SheetJS / XLSX (0.18.5)", "value": "xlsx"},
                        ]
                    },
                ),
            ),
            atomicMg.param("frame_url_match", types="Str", required=False),
        ],
        outputList=[atomicMg.param("import_result", types="Dict")],
    )
    def import_common_js_lib(
        browser_obj: Any,
        lib_name: str,
        frame_url_match: str = "",
        js_executor: Callable[[str], Any] | None = None,
    ) -> dict[str, Any]:
        """向当前网页导入常用 JS 库（jQuery / Lodash / Day.js / Axios / CryptoJS / html2canvas / XLSX）。"""
        key = str(lib_name or "").strip().lower()
        if key not in _COMMON_JS_LIBS:
            raise ValueError(f"不支持的常用 JS 库: {lib_name!r}，可选: {sorted(_COMMON_JS_LIBS.keys())}")
        meta = _COMMON_JS_LIBS[key]
        url = _SCHEME_HTTPS + meta["path"]
        return WebExt.import_js_lib(
            browser_obj=browser_obj,
            url=url,
            global_var=meta["global"],
            frame_url_match=frame_url_match,
            js_executor=js_executor,
        )

    @staticmethod
    @atomicMg.atomic(
        "WebExt",
        inputList=[
            atomicMg.param("browser_obj", types="Any"),
            atomicMg.param("url", types="Str", required=False),
            atomicMg.param("file_path", types="Str", required=False),
            atomicMg.param("code", types="Str", required=False),
            atomicMg.param("global_var", types="Str", required=False),
            atomicMg.param("frame_url_match", types="Str", required=False),
        ],
        outputList=[atomicMg.param("import_result", types="Dict")],
    )
    def import_js_lib(
        browser_obj: Any,
        url: str = "",
        file_path: str = "",
        code: str = "",
        global_var: str = "",
        frame_url_match: str = "",
        js_executor: Callable[[str], Any] | None = None,
    ) -> dict[str, Any]:
        """向当前网页注入外部 JS 库（支持 CDN URL、本地 JS 文件路径或内联代码）。"""
        u = str(url or "").strip()
        fp = str(file_path or "").strip()
        inline = str(code or "")
        gvar = str(global_var or "").strip()

        if fp:
            p = Path(fp).expanduser()
            if not p.is_file():
                raise FileNotFoundError(f"本地 JS 文件不存在: {fp}")
            inline = p.read_text(encoding="utf-8")

        if inline.strip():
            js = (
                "const s = document.createElement('script');"
                f"s.textContent = {json.dumps(inline)};"
                "(document.head || document.documentElement).appendChild(s);"
                f"return {{ loaded: true, mode: 'inline', global_ready: {json.dumps(gvar)} ? (typeof window[{json.dumps(gvar)}] !== 'undefined') : true }};"
            )
            res = _eval_js(browser_obj, js, frame_url_match=frame_url_match, js_executor=js_executor)
            return res if isinstance(res, dict) else {"loaded": True, "mode": "inline"}

        if not u:
            raise ValueError("url、file_path、code 至少需要提供一项")

        js = (
            f"const g = {json.dumps(gvar)};"
            "if (g && typeof window[g] !== 'undefined') return { loaded: true, already_loaded: true, global: g };"
            "const s = document.createElement('script');"
            f"s.src = {json.dumps(u)};"
            "s.async = false;"
            "(document.head || document.documentElement).appendChild(s);"
            f"return {{ loaded: true, already_loaded: false, url: {json.dumps(u)} }};"
        )
        res = _eval_js(browser_obj, js, frame_url_match=frame_url_match, js_executor=js_executor)
        return res if isinstance(res, dict) else {"loaded": True, "url": u}

    @staticmethod
    @atomicMg.atomic(
        "WebExt",
        inputList=[
            atomicMg.param("browser_obj", types="Any"),
            atomicMg.param("selector", types="Str"),
            atomicMg.param("frame_url_match", types="Str", required=False),
        ],
        outputList=[atomicMg.param("color_info", types="Dict")],
    )
    def get_element_font_color(
        browser_obj: Any,
        selector: str,
        frame_url_match: str = "",
        js_executor: Callable[[str], Any] | None = None,
    ) -> dict[str, Any]:
        """获取元素字体颜色（同时返回 rgb 与 #HEX 格式）。"""
        sel = _require_selector(selector)
        js = (
            f"const el = __findOne({json.dumps(sel)});"
            "if (!el) return null;"
            "return window.getComputedStyle(el).color || '';"
        )
        rgb = str(_eval_js(browser_obj, js, frame_url_match=frame_url_match, js_executor=js_executor) or "")
        return {"rgb": rgb, "hex": _rgb_to_hex(rgb)}

    @staticmethod
    @atomicMg.atomic(
        "WebExt",
        inputList=[
            atomicMg.param("browser_obj", types="Any"),
            atomicMg.param("selector", types="Str"),
            atomicMg.param("walk_ancestors", types="Bool", required=False),
            atomicMg.param("frame_url_match", types="Str", required=False),
        ],
        outputList=[atomicMg.param("color_info", types="Dict")],
    )
    def get_element_bg_color(
        browser_obj: Any,
        selector: str,
        walk_ancestors: bool = True,
        frame_url_match: str = "",
        js_executor: Callable[[str], Any] | None = None,
    ) -> dict[str, Any]:
        """获取元素背景颜色（当自身透明时可选向上查找有效祖先背景色）。"""
        sel = _require_selector(selector)
        js = (
            f"let el = __findOne({json.dumps(sel)});"
            "if (!el) return { rgb: '', is_transparent: true };"
            f"const walk = {'true' if walk_ancestors else 'false'};"
            "let cur = el;"
            "while (cur && cur.nodeType === 1) {"
            "  const bg = window.getComputedStyle(cur).backgroundColor || '';"
            "  const transparent = !bg || bg === 'transparent' || bg === 'rgba(0, 0, 0, 0)';"
            "  if (!transparent || !walk) return { rgb: bg, is_transparent: transparent };"
            "  cur = cur.parentElement;"
            "}"
            "return { rgb: 'rgba(0, 0, 0, 0)', is_transparent: true };"
        )
        res = _eval_js(browser_obj, js, frame_url_match=frame_url_match, js_executor=js_executor)
        if isinstance(res, dict):
            rgb = str(res.get("rgb") or "")
            return {
                "rgb": rgb,
                "hex": _rgb_to_hex(rgb),
                "is_transparent": bool(res.get("is_transparent", False)),
            }
        rgb = str(res or "")
        return {"rgb": rgb, "hex": _rgb_to_hex(rgb), "is_transparent": not bool(rgb)}

    @staticmethod
    @atomicMg.atomic(
        "WebExt",
        inputList=[
            atomicMg.param("browser_obj", types="Any"),
            atomicMg.param("selector", types="Str"),
            atomicMg.param("frame_url_match", types="Str", required=False),
        ],
        outputList=[atomicMg.param("bg_image_info", types="Dict")],
    )
    def get_element_bg_image(
        browser_obj: Any,
        selector: str,
        frame_url_match: str = "",
        js_executor: Callable[[str], Any] | None = None,
    ) -> dict[str, Any]:
        """获取元素背景图片（解析 CSS background-image 中的 URL 列表）。"""
        sel = _require_selector(selector)
        js = (
            f"const el = __findOne({json.dumps(sel)});"
            "if (!el) return '';"
            "return window.getComputedStyle(el).backgroundImage || '';"
        )
        raw = str(_eval_js(browser_obj, js, frame_url_match=frame_url_match, js_executor=js_executor) or "")
        urls = [m.strip().strip("'\"") for m in re.findall(r"url\(([^)]+)\)", raw, flags=re.IGNORECASE)]
        return {
            "raw": raw,
            "urls": urls,
            "url": urls[0] if urls else "",
        }

    @staticmethod
    @atomicMg.atomic(
        "WebExt",
        inputList=[
            atomicMg.param("browser_obj", types="Any"),
            atomicMg.param("selector", types="Str"),
            atomicMg.param("save_path", types="Str"),
            atomicMg.param("frame_url_match", types="Str", required=False),
        ],
        outputList=[atomicMg.param("screenshot_result", types="Dict")],
    )
    def capture_element_long_screenshot(
        browser_obj: Any,
        selector: str,
        save_path: str,
        frame_url_match: str = "",
        js_executor: Callable[[str], Any] | None = None,
    ) -> dict[str, Any]:
        """元素长截图：保存目标元素完整区域 PNG 至本地路径。"""
        sel = _require_selector(selector)
        out_path = Path(str(save_path or "").strip()).expanduser()
        if not str(save_path or "").strip():
            raise ValueError("save_path 不能为空")
        out_path.parent.mkdir(parents=True, exist_ok=True)

        # 路径 1：Playwright 风格 locator().screenshot()
        if browser_obj is not None and hasattr(browser_obj, "locator") and not callable(js_executor):
            loc = browser_obj.locator(sel)
            loc.screenshot(path=str(out_path))
            return {"saved": True, "path": str(out_path), "mode": "locator"}

        # 路径 2：页面内 canvas / dataURL 导出（支持测试与无 CDP 场景）
        js = (
            f"const el = __findOne({json.dumps(sel)});"
            "if (!el) return { error: 'element_not_found' };"
            "if (el.tagName && el.tagName.toLowerCase() === 'canvas' && typeof el.toDataURL === 'function') {"
            "  return { data_url: el.toDataURL('image/png'), width: el.width, height: el.height };"
            "}"
            "const r = el.getBoundingClientRect();"
            "return { rect: { x: r.left, y: r.top, width: r.width, height: Math.max(r.height, el.scrollHeight || 0) } };"
        )
        res = _eval_js(browser_obj, js, frame_url_match=frame_url_match, js_executor=js_executor)
        if isinstance(res, dict) and res.get("data_url"):
            b64 = str(res["data_url"]).split(",", 1)[-1]
            out_path.write_bytes(base64.b64decode(b64))
            return {"saved": True, "path": str(out_path), "mode": "canvas"}

        raise RuntimeError(
            "当前网页对象未提供原生截图接口（需 Playwright locator、CDP Page.captureScreenshot 或 canvas 元素）"
        )

    @staticmethod
    @atomicMg.atomic(
        "WebExt",
        inputList=[
            atomicMg.param("browser_obj", types="Any"),
            atomicMg.param("selector", types="Str"),
            atomicMg.param("remove_all", types="Bool", required=False),
            atomicMg.param("frame_url_match", types="Str", required=False),
        ],
        outputList=[atomicMg.param("remove_result", types="Dict")],
    )
    def remove_element(
        browser_obj: Any,
        selector: str,
        remove_all: bool = False,
        frame_url_match: str = "",
        js_executor: Callable[[str], Any] | None = None,
    ) -> dict[str, Any]:
        """从 DOM 树中删除目标元素（支持仅删首个或删除全部匹配元素）。"""
        sel = _require_selector(selector)
        js = (
            f"const nodes = {'__findAll' if remove_all else '(__findOne ? [__findOne(' + json.dumps(sel) + ')].filter(Boolean) : [])'}"
            if not remove_all
            else f"const nodes = __findAll({json.dumps(sel)});"
        )
        if not remove_all:
            js = f"const n = __findOne({json.dumps(sel)}); const nodes = n ? [n] : [];"
        js += "let count = 0; for (const el of nodes) { el.remove(); count++; } return { removed: count };"
        res = _eval_js(browser_obj, js, frame_url_match=frame_url_match, js_executor=js_executor)
        return res if isinstance(res, dict) else {"removed": int(bool(res))}

    @staticmethod
    @atomicMg.atomic(
        "WebExt",
        inputList=[
            atomicMg.param("browser_obj", types="Any"),
            atomicMg.param("selector", types="Str"),
            atomicMg.param("display_value", types="Str", required=False),
            atomicMg.param("frame_url_match", types="Str", required=False),
        ],
        outputList=[atomicMg.param("show_result", types="Dict")],
    )
    def show_element(
        browser_obj: Any,
        selector: str,
        display_value: str = "",
        frame_url_match: str = "",
        js_executor: Callable[[str], Any] | None = None,
    ) -> dict[str, Any]:
        """显示被隐藏的目标元素（恢复 display、visibility 与 opacity）。"""
        sel = _require_selector(selector)
        disp = str(display_value or "").strip()
        js = (
            f"const el = __findOne({json.dumps(sel)});"
            "if (!el) return { success: false, reason: 'element_not_found' };"
            f"const targetDisp = {json.dumps(disp)} || el.dataset.astronPrevDisplay || 'block';"
            "el.style.display = targetDisp;"
            "el.style.visibility = 'visible';"
            "if (el.style.opacity === '0') el.style.opacity = '1';"
            "el.removeAttribute('hidden');"
            "return { success: true, display: el.style.display };"
        )
        res = _eval_js(browser_obj, js, frame_url_match=frame_url_match, js_executor=js_executor)
        return res if isinstance(res, dict) else {"success": bool(res)}

    @staticmethod
    @atomicMg.atomic(
        "WebExt",
        inputList=[
            atomicMg.param("browser_obj", types="Any"),
            atomicMg.param("selector", types="Str"),
            atomicMg.param("keep_space", types="Bool", required=False),
            atomicMg.param("frame_url_match", types="Str", required=False),
        ],
        outputList=[atomicMg.param("hide_result", types="Dict")],
    )
    def hide_element(
        browser_obj: Any,
        selector: str,
        keep_space: bool = False,
        frame_url_match: str = "",
        js_executor: Callable[[str], Any] | None = None,
    ) -> dict[str, Any]:
        """隐藏目标元素（默认 display:none；keep_space=True 时使用 visibility:hidden 保留占位）。"""
        sel = _require_selector(selector)
        js = (
            f"const el = __findOne({json.dumps(sel)});"
            "if (!el) return { success: false, reason: 'element_not_found' };"
            f"const keep = {'true' if keep_space else 'false'};"
            "if (keep) {"
            "  el.style.visibility = 'hidden';"
            "} else {"
            "  const cur = window.getComputedStyle(el).display;"
            "  if (cur && cur !== 'none') el.dataset.astronPrevDisplay = cur;"
            "  el.style.display = 'none';"
            "}"
            "return { success: true, keep_space: keep };"
        )
        res = _eval_js(browser_obj, js, frame_url_match=frame_url_match, js_executor=js_executor)
        return res if isinstance(res, dict) else {"success": bool(res)}

    @staticmethod
    @atomicMg.atomic(
        "WebExt",
        inputList=[
            atomicMg.param("browser_obj", types="Any"),
            atomicMg.param("selector", types="Str"),
            atomicMg.param(
                "block",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.SELECT.value,
                    params={
                        "filters": [
                            {"label": "居中 (center)", "value": "center"},
                            {"label": "顶部对齐 (start)", "value": "start"},
                            {"label": "底部对齐 (end)", "value": "end"},
                            {"label": "最近边缘 (nearest)", "value": "nearest"},
                        ]
                    },
                ),
                required=False,
            ),
            atomicMg.param("smooth", types="Bool", required=False),
            atomicMg.param("frame_url_match", types="Str", required=False),
        ],
        outputList=[atomicMg.param("scroll_result", types="Dict")],
    )
    def scroll_element_into_view(
        browser_obj: Any,
        selector: str,
        block: str = "center",
        smooth: bool = False,
        frame_url_match: str = "",
        js_executor: Callable[[str], Any] | None = None,
    ) -> dict[str, Any]:
        """将目标元素滚动至浏览器可视区域内。"""
        sel = _require_selector(selector)
        blk = str(block or "center").strip().lower()
        if blk not in {"start", "center", "end", "nearest"}:
            blk = "center"
        behavior = "smooth" if smooth else "instant"
        js = (
            f"const el = __findOne({json.dumps(sel)});"
            "if (!el) return { success: false, reason: 'element_not_found' };"
            f"el.scrollIntoView({{ behavior: {json.dumps(behavior)}, block: {json.dumps(blk)}, inline: 'nearest' }});"
            "const r = el.getBoundingClientRect();"
            "return { success: true, rect: { x: Math.round(r.left), y: Math.round(r.top), width: Math.round(r.width), height: Math.round(r.height) } };"
        )
        res = _eval_js(browser_obj, js, frame_url_match=frame_url_match, js_executor=js_executor)
        return res if isinstance(res, dict) else {"success": bool(res)}

    @staticmethod
    @atomicMg.atomic(
        "WebExt",
        inputList=[
            atomicMg.param("browser_obj", types="Any"),
            atomicMg.param("selector", types="Str"),
            atomicMg.param("date_value", types="Str"),
            atomicMg.param("clear_readonly", types="Bool", required=False),
            atomicMg.param("press_enter", types="Bool", required=False),
            atomicMg.param("frame_url_match", types="Str", required=False),
        ],
        outputList=[atomicMg.param("date_result", types="Dict")],
    )
    def set_smart_date_picker(
        browser_obj: Any,
        selector: str,
        date_value: str,
        clear_readonly: bool = True,
        press_enter: bool = True,
        frame_url_match: str = "",
        js_executor: Callable[[str], Any] | None = None,
    ) -> dict[str, Any]:
        """智能日期选择器：兼容原生 input[type=date] 与 React/Vue/AntD/ElementUI 只读日期框。"""
        sel = _require_selector(selector)
        val = str(date_value or "").strip()
        if not val:
            raise ValueError("date_value 不能为空")

        js = (
            f"const el = __findOne({json.dumps(sel)});"
            "if (!el) return { success: false, reason: 'element_not_found' };"
            "const targetInput = (el.tagName && el.tagName.toLowerCase() === 'input') ? el : (el.querySelector('input') || el);"
            f"if ({'true' if clear_readonly else 'false'}) targetInput.removeAttribute('readonly');"
            "targetInput.focus();"
            "const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')?.set;"
            f"if (setter) setter.call(targetInput, {json.dumps(val)}); else targetInput.value = {json.dumps(val)};"
            "targetInput.dispatchEvent(new Event('input', { bubbles: true }));"
            "targetInput.dispatchEvent(new Event('change', { bubbles: true }));"
            f"if ({'true' if press_enter else 'false'}) {{"
            "  targetInput.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', keyCode: 13, bubbles: true }));"
            "  targetInput.dispatchEvent(new KeyboardEvent('keyup', { key: 'Enter', code: 'Enter', keyCode: 13, bubbles: true }));"
            "}"
            "targetInput.blur();"
            "return { success: true, value: targetInput.value };"
        )
        res = _eval_js(browser_obj, js, frame_url_match=frame_url_match, js_executor=js_executor)
        return res if isinstance(res, dict) else {"success": bool(res), "value": val}

    @staticmethod
    @atomicMg.atomic(
        "WebExt",
        inputList=[
            atomicMg.param("browser_obj", types="Any"),
        ],
        outputList=[atomicMg.param("web_type_info", types="Dict")],
    )
    def get_web_object_type(browser_obj: Any) -> dict[str, Any]:
        """获取网页对象类型与基础元数据（类名、浏览器内核、URL、标题）。"""
        if browser_obj is None:
            return {"object_class": "NoneType", "browser_type": "", "engine": "unknown", "url": "", "title": ""}

        cls_name = type(browser_obj).__name__
        bt = getattr(browser_obj, "browser_type", "")
        bt_str = getattr(bt, "value", str(bt)) if bt else ""
        url = str(getattr(browser_obj, "url", "") or "")
        title = ""
        if callable(getattr(browser_obj, "title", None)):
            try:
                title = str(browser_obj.title() or "")
            except Exception:
                title = ""
        elif hasattr(browser_obj, "title"):
            title = str(getattr(browser_obj, "title") or "")

        if hasattr(browser_obj, "send_browser_extension"):
            engine = "extension"
        elif hasattr(browser_obj, "evaluate"):
            engine = "playwright_or_cdp"
        elif isinstance(browser_obj, str):
            engine = "cdp_session"
        else:
            engine = "custom"

        return {
            "object_class": cls_name,
            "browser_type": bt_str,
            "engine": engine,
            "url": url,
            "title": title,
        }

    @staticmethod
    @atomicMg.atomic(
        "WebExt",
        inputList=[
            atomicMg.param("browser_obj", types="Any"),
            atomicMg.param("frame_url_match", types="Str", required=False),
        ],
        outputList=[atomicMg.param("close_result", types="Dict")],
    )
    def force_close_web_page(
        browser_obj: Any,
        frame_url_match: str = "",
        js_executor: Callable[[str], Any] | None = None,
    ) -> dict[str, Any]:
        """强制关闭网页：先清除 onbeforeunload 拦截再关闭页面/标签页，避免离开确认弹窗阻塞。"""
        clear_js = (
            "window.onbeforeunload = null;"
            "window.addEventListener('beforeunload', (e) => { e.stopImmediatePropagation(); }, true);"
            "return { cleared: true };"
        )
        try:
            _eval_js(browser_obj, clear_js, frame_url_match=frame_url_match, js_executor=js_executor)
        except Exception:
            pass

        if browser_obj is not None and hasattr(browser_obj, "close"):
            browser_obj.close()
            return {"closed": True, "mode": "close_method"}
        if browser_obj is not None and hasattr(browser_obj, "send_browser_extension"):
            browser_obj.send_browser_extension(
                browser_type=getattr(browser_obj, "browser_type", None),
                key="closeTab",
                data={"url": getattr(browser_obj, "url", "") or ""},
            )
            return {"closed": True, "mode": "extension"}

        _eval_js(browser_obj, "window.open('', '_self'); window.close(); return true;", js_executor=js_executor)
        return {"closed": True, "mode": "window_close"}

    @staticmethod
    @atomicMg.atomic(
        "WebExt",
        inputList=[
            atomicMg.param("include_version", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("browsers", types="List")],
    )
    def get_available_browsers(include_version: bool = False) -> list[dict[str, Any]]:
        """检测本机已安装的可用浏览器列表（名称、可执行路径与可选版本号）。"""
        sys_name = platform.system().lower()
        candidates: list[tuple[str, list[str]]] = []

        if sys_name == "darwin":
            candidates = [
                ("chrome", ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"]),
                ("edge", ["/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"]),
                ("firefox", ["/Applications/Firefox.app/Contents/MacOS/firefox"]),
                ("brave", ["/Applications/Brave Browser.app/Contents/MacOS/Brave Browser"]),
                ("chromium", ["/Applications/Chromium.app/Contents/MacOS/Chromium"]),
            ]
        elif sys_name == "windows":
            pf = os.environ.get("PROGRAMFILES", r"C:\Program Files")
            pfx86 = os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")
            local = os.environ.get("LOCALAPPDATA", "")
            candidates = [
                ("chrome", [
                    os.path.join(pf, r"Google\Chrome\Application\chrome.exe"),
                    os.path.join(pfx86, r"Google\Chrome\Application\chrome.exe"),
                    os.path.join(local, r"Google\Chrome\Application\chrome.exe"),
                ]),
                ("edge", [
                    os.path.join(pfx86, r"Microsoft\Edge\Application\msedge.exe"),
                    os.path.join(pf, r"Microsoft\Edge\Application\msedge.exe"),
                ]),
                ("firefox", [
                    os.path.join(pf, r"Mozilla Firefox\firefox.exe"),
                    os.path.join(pfx86, r"Mozilla Firefox\firefox.exe"),
                ]),
                ("360se", [os.path.join(local, r"360se6\Application\360se.exe")]),
            ]
        else:
            candidates = [
                ("chrome", ["google-chrome", "google-chrome-stable"]),
                ("chromium", ["chromium", "chromium-browser"]),
                ("edge", ["microsoft-edge", "microsoft-edge-stable"]),
                ("firefox", ["firefox"]),
            ]

        found: list[dict[str, Any]] = []
        for name, paths in candidates:
            resolved = ""
            for p in paths:
                if not p:
                    continue
                if os.path.isfile(p):
                    resolved = p
                    break
                w = shutil.which(p)
                if w:
                    resolved = w
                    break
            if resolved:
                item: dict[str, Any] = {"name": name, "path": resolved}
                if include_version:
                    item["version"] = _detect_browser_version(resolved)
                found.append(item)
        return found

    @staticmethod
    @atomicMg.atomic(
        "WebExt",
        inputList=[
            atomicMg.param("browser_obj", types="Any"),
            atomicMg.param("frame_url_match", types="Str", required=False),
        ],
        outputList=[atomicMg.param("shadow_result", types="Dict")],
    )
    def activate_shadow_root_global(
        browser_obj: Any,
        frame_url_match: str = "",
        js_executor: Callable[[str], Any] | None = None,
    ) -> dict[str, Any]:
        """全局激活 shadow-root：劫持 attachShadow 强制开放为 open 并注入深度穿透查询器。"""
        js = r"""
if (!window.__astronShadowPatched) {
  window.__astronShadowRoots = window.__astronShadowRoots || new WeakMap();
  const origAttach = Element.prototype.attachShadow;
  Element.prototype.attachShadow = function(init) {
    const forced = Object.assign({}, init || {}, { mode: 'open' });
    const root = origAttach.call(this, forced);
    window.__astronShadowRoots.set(this, root);
    return root;
  };
  window.__astronQueryDeep = function(selector, root) {
    const scope = root || document;
    const hit = scope.querySelector(selector);
    if (hit) return hit;
    const all = scope.querySelectorAll('*');
    for (const el of all) {
      const sr = el.shadowRoot || (window.__astronShadowRoots && window.__astronShadowRoots.get(el));
      if (sr) {
        const deepHit = window.__astronQueryDeep(selector, sr);
        if (deepHit) return deepHit;
      }
    }
    return null;
  };
  window.__astronShadowPatched = true;
}
let existingCount = 0;
for (const el of document.querySelectorAll('*')) {
  if (el.shadowRoot) existingCount++;
}
return { patched: true, existing_open_shadow_roots: existingCount };
"""
        res = _eval_js(browser_obj, js, frame_url_match=frame_url_match, js_executor=js_executor)
        return res if isinstance(res, dict) else {"patched": True}

    @staticmethod
    @atomicMg.atomic(
        "WebExt",
        inputList=[
            atomicMg.param("browser_obj", types="Any"),
            atomicMg.param("container_selector", types="Str"),
            atomicMg.param("item_selector", types="Str"),
            atomicMg.param("scroll_step", types="Int", required=False),
            atomicMg.param("max_scrolls", types="Int", required=False),
            atomicMg.param("scroll_interval", types="Float", required=False),
            atomicMg.param("restore_top", types="Bool", required=False),
            atomicMg.param("frame_url_match", types="Str", required=False),
        ],
        outputList=[atomicMg.param("items", types="List")],
    )
    def wakeup_virtual_list(
        browser_obj: Any,
        container_selector: str,
        item_selector: str,
        scroll_step: int = 400,
        max_scrolls: int = 80,
        scroll_interval: float = 0.15,
        restore_top: bool = True,
        frame_url_match: str = "",
        js_executor: Callable[[str], Any] | None = None,
    ) -> list[dict[str, Any]]:
        """虚拟列表全唤醒：分段滚动虚拟列表容器，逐屏采集并去重所有虚拟渲染项。"""
        c_sel = _require_selector(container_selector)
        i_sel = _require_selector(item_selector)
        step = max(50, int(scroll_step or 400))
        rounds = max(1, int(max_scrolls or 80))
        interval = max(0.0, float(scroll_interval if scroll_interval is not None else 0.15))

        collected: list[dict[str, Any]] = []
        seen: set[str] = set()

        def _snap() -> list[dict[str, Any]]:
            js = (
                f"const c = __findOne({json.dumps(c_sel)});"
                "if (!c) return [];"
                f"const nodes = Array.from(c.querySelectorAll({json.dumps(i_sel)}));"
                "return nodes.map(n => ({"
                "  key: n.getAttribute('data-key') || n.getAttribute('data-row-key') || n.id || '',"
                "  text: String(n.innerText || n.textContent || '').trim(),"
                "  html: String(n.outerHTML || '').slice(0, 1500)"
                "}));"
            )
            res = _eval_js(browser_obj, js, frame_url_match=frame_url_match, js_executor=js_executor)
            return [x for x in res if isinstance(x, dict)] if isinstance(res, list) else []

        def _absorb(nodes: list[dict[str, Any]]) -> int:
            added = 0
            for item in nodes:
                sig = f"{item.get('key', '')}|{item.get('text', '')}"
                if sig in seen:
                    continue
                seen.add(sig)
                collected.append(item)
                added += 1
            return added

        _absorb(_snap())
        stagnant = 0
        for _ in range(rounds):
            move_js = (
                f"const c = __findOne({json.dumps(c_sel)});"
                "if (!c) return false;"
                "const before = c.scrollTop;"
                f"c.scrollTop = before + {step};"
                "return c.scrollTop > before;"
            )
            moved = bool(_eval_js(browser_obj, move_js, frame_url_match=frame_url_match, js_executor=js_executor))
            if interval > 0:
                time.sleep(interval)
            added = _absorb(_snap())
            if not moved and added == 0:
                stagnant += 1
                if stagnant >= 2:
                    break
            else:
                stagnant = 0

        if restore_top:
            _eval_js(
                browser_obj,
                f"const c = __findOne({json.dumps(c_sel)}); if (c) c.scrollTop = 0; return true;",
                frame_url_match=frame_url_match,
                js_executor=js_executor,
            )

        return collected
