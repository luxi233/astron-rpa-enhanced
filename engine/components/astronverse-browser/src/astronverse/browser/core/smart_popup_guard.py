"""智能侦测弹窗（Web）指令集（SmartPopupGuard）。

提供 3 个原子指令：
1. 开始智能侦测弹窗(web)（start_popup_guard）
2. 停止/移除智能侦测弹窗(web)（stop_popup_guard）
3. 立即关闭当前弹窗(web)（dismiss_popups_now）

核心原理：
- 通过 DOM MutationObserver + 定时轮询实时监听页面浮层变化
- 基于语义属性（role=dialog/aria-modal）、主流 UI 框架特征（AntD/ElementUI/Vant/Bootstrap）
  及 fixed/high-z-index 遮罩特征自动识别弹窗
- 优先精准点击弹窗内关闭按钮（支持自定义额外选择器与白名单排除，避免误关业务弹窗），
  并可选恢复被锁死的 body 滚动条及拦截原生 alert/confirm
"""

from __future__ import annotations

import json
from typing import Any, Callable

from astronverse.actionlib.atomic import atomicMg

_JS_POPUP_ENGINE = r"""
function __makePopupEngine(cfg) {
  const MODAL_SELECTORS = [
    '[role="dialog"]',
    '[aria-modal="true"]',
    '.ant-modal-wrap',
    '.ant-modal',
    '.el-dialog__wrapper',
    '.el-overlay-dialog',
    '.el-message-box__wrapper',
    '.van-popup',
    '.modal.show',
    '.layui-layer',
    '[class*="popup"]',
    '[class*="modal"]',
    '[class*="dialog"]'
  ];
  const CLOSE_SELECTORS = [
    '.ant-modal-close',
    '.el-dialog__headerbtn',
    '.el-message-box__headerbtn',
    '.van-popup__close-icon',
    '.layui-layer-close',
    '.btn-close',
    '[aria-label="Close"]',
    '[aria-label="关闭"]',
    '[title="关闭"]',
    '[class*="close"]'
  ].concat(cfg.extraCloseSelectors || []);
  const CLOSE_TEXT_RE = /^(×|✕|✖|x|关闭|取消|我知道了|知道了|好的|跳过|暂不|以后再说|不再提示|同意并继续|close|dismiss|skip)$/i;
  const IGNORE_SELECTORS = cfg.ignoreSelectors || [];

  function isVisible(el) {
    if (!el || !el.isConnected) return false;
    const st = window.getComputedStyle(el);
    if (!st || st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity || '1') <= 0.01) return false;
    const r = el.getBoundingClientRect();
    return r.width > 1 && r.height > 1;
  }

  function isIgnored(el) {
    for (const sel of IGNORE_SELECTORS) {
      try {
        if (sel && (el.matches(sel) || el.closest(sel))) return true;
      } catch (e) {}
    }
    return false;
  }

  function findCloseButton(container) {
    for (const sel of CLOSE_SELECTORS) {
      try {
        const btn = container.querySelector(sel);
        if (btn && isVisible(btn) && !isIgnored(btn)) return btn;
      } catch (e) {}
    }
    const clickables = container.querySelectorAll('button, a, span, i, div[role="button"]');
    for (const el of clickables) {
      if (!isVisible(el) || isIgnored(el)) continue;
      const txt = String(el.innerText || el.textContent || '').trim();
      const aria = String(el.getAttribute('aria-label') || el.getAttribute('title') || '').trim();
      if ((txt && txt.length <= 8 && CLOSE_TEXT_RE.test(txt)) || (aria && CLOSE_TEXT_RE.test(aria))) {
        return el;
      }
    }
    return null;
  }

  function isBusinessFormModal(el) {
    if (!cfg.skipFormModals) return false;
    try {
      const inputs = el.querySelectorAll('input:not([type="hidden"]):not([type="checkbox"]):not([type="radio"]), textarea, select, [contenteditable="true"]');
      for (const inp of inputs) {
        if (isVisible(inp)) return true;
      }
    } catch (e) {}
    return false;
  }

  function findPopups() {
    const found = new Set();
    for (const sel of MODAL_SELECTORS) {
      let list = [];
      try { list = document.querySelectorAll(sel); } catch (e) {}
      for (const el of list) {
        if (!isVisible(el) || isIgnored(el) || isBusinessFormModal(el)) continue;
        const st = window.getComputedStyle(el);
        const z = parseInt(st.zIndex || '0', 10) || 0;
        const pos = st.position;
        if (pos === 'fixed' || pos === 'absolute' || z >= 100 || el.getAttribute('role') === 'dialog' || el.getAttribute('aria-modal') === 'true') {
          found.add(el);
        }
      }
    }
    return Array.from(found);
  }

  function scanAndDismiss() {
    const closed = [];
    const popups = findPopups();
    for (const popup of popups) {
      if (!isVisible(popup)) continue;
      const btn = findCloseButton(popup);
      if (btn) {
        try {
          btn.click();
          closed.push({ method: 'click_close', tag: String(btn.tagName || '').toLowerCase(), text: String(btn.innerText || btn.getAttribute('aria-label') || '').trim().slice(0, 40) });
          continue;
        } catch (e) {}
      }
      if (cfg.fallbackHideOverlay) {
        try {
          popup.style.setProperty('display', 'none', 'important');
          closed.push({ method: 'hide_overlay', tag: String(popup.tagName || '').toLowerCase(), text: '' });
        } catch (e) {}
      }
    }
    if (closed.length > 0 && cfg.unlockBodyScroll) {
      try {
        if (document.body && document.body.style.overflow === 'hidden') document.body.style.overflow = '';
        if (document.documentElement && document.documentElement.style.overflow === 'hidden') document.documentElement.style.overflow = '';
      } catch (e) {}
    }
    return closed;
  }

  return { scanAndDismiss };
}
"""


def _eval_js(
    browser_obj: Any,
    js_body: str,
    frame_url_match: str = "",
    js_executor: Callable[[str], Any] | None = None,
) -> Any:
    wrapped = f"(() => {{\n{_JS_POPUP_ENGINE}\n{js_body}\n}})()"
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


class SmartPopupGuard:
    """智能侦测弹窗（Web）指令集。"""

    @staticmethod
    @atomicMg.atomic(
        "SmartPopupGuard",
        inputList=[
            atomicMg.param("browser_obj", types="Any"),
            atomicMg.param("extra_close_selectors", types="List", required=False),
            atomicMg.param("ignore_selectors", types="List", required=False),
            atomicMg.param("poll_interval_ms", types="Int", required=False),
            atomicMg.param("fallback_hide_overlay", types="Bool", required=False),
            atomicMg.param("skip_form_modals", types="Bool", required=False),
            atomicMg.param("intercept_native_dialogs", types="Bool", required=False),
            atomicMg.param("unlock_body_scroll", types="Bool", required=False),
            atomicMg.param("frame_url_match", types="Str", required=False),
        ],
        outputList=[atomicMg.param("guard_status", types="Dict")],
    )
    def start_popup_guard(
        browser_obj: Any,
        extra_close_selectors: list[str] | None = None,
        ignore_selectors: list[str] | None = None,
        poll_interval_ms: int = 500,
        fallback_hide_overlay: bool = False,
        skip_form_modals: bool = True,
        intercept_native_dialogs: bool = False,
        unlock_body_scroll: bool = True,
        frame_url_match: str = "",
        js_executor: Callable[[str], Any] | None = None,
    ) -> dict[str, Any]:
        """开始智能侦测弹窗(web)：在页面注入 MutationObserver + 定时守卫，自动识别并关闭各类弹窗。"""
        cfg = {
            "extraCloseSelectors": [str(s) for s in (extra_close_selectors or []) if str(s).strip()],
            "ignoreSelectors": [str(s) for s in (ignore_selectors or []) if str(s).strip()],
            "pollIntervalMs": max(100, int(poll_interval_ms or 500)),
            "fallbackHideOverlay": bool(fallback_hide_overlay),
            "skipFormModals": bool(skip_form_modals),
            "interceptNativeDialogs": bool(intercept_native_dialogs),
            "unlockBodyScroll": bool(unlock_body_scroll),
        }
        js = (
            f"const cfg = {json.dumps(cfg, ensure_ascii=False)};"
            "if (window.__astronPopupGuard && window.__astronPopupGuard.stop) { window.__astronPopupGuard.stop(); }"
            "const engine = __makePopupEngine(cfg);"
            "const state = { active: true, closedCount: 0, logs: [], timer: null, observer: null, origAlert: null, origConfirm: null };"
            "function runScan() {"
            "  const items = engine.scanAndDismiss();"
            "  if (items.length > 0) {"
            "    state.closedCount += items.length;"
            "    state.logs.push(...items.slice(0, 20));"
            "    if (state.logs.length > 100) state.logs = state.logs.slice(-100);"
            "  }"
            "}"
            "let debounceId = null;"
            "state.observer = new MutationObserver(() => {"
            "  if (debounceId) clearTimeout(debounceId);"
            "  debounceId = setTimeout(runScan, 120);"
            "});"
            "if (document.body) { state.observer.observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ['class', 'style', 'aria-hidden'] }); }"
            "state.timer = setInterval(runScan, cfg.pollIntervalMs);"
            "if (cfg.interceptNativeDialogs) {"
            "  state.origAlert = window.alert; state.origConfirm = window.confirm;"
            "  window.alert = (msg) => { state.closedCount += 1; state.logs.push({ method: 'native_alert', text: String(msg || '') }); };"
            "  window.confirm = (msg) => { state.closedCount += 1; state.logs.push({ method: 'native_confirm', text: String(msg || '') }); return true; };"
            "}"
            "runScan();"
            "state.stop = () => {"
            "  state.active = false;"
            "  if (state.observer) { state.observer.disconnect(); state.observer = null; }"
            "  if (state.timer) { clearInterval(state.timer); state.timer = null; }"
            "  if (debounceId) { clearTimeout(debounceId); debounceId = null; }"
            "  if (state.origAlert) { window.alert = state.origAlert; state.origAlert = null; }"
            "  if (state.origConfirm) { window.confirm = state.origConfirm; state.origConfirm = null; }"
            "};"
            "window.__astronPopupGuard = state;"
            "return { active: true, closed_count: state.closedCount, poll_interval_ms: cfg.pollIntervalMs };"
        )
        res = _eval_js(browser_obj, js, frame_url_match=frame_url_match, js_executor=js_executor)
        if isinstance(res, dict):
            return res
        return {"active": True, "closed_count": 0, "poll_interval_ms": cfg["pollIntervalMs"]}

    @staticmethod
    @atomicMg.atomic(
        "SmartPopupGuard",
        inputList=[
            atomicMg.param("browser_obj", types="Any"),
            atomicMg.param("frame_url_match", types="Str", required=False),
        ],
        outputList=[atomicMg.param("stop_result", types="Dict")],
    )
    def stop_popup_guard(
        browser_obj: Any,
        frame_url_match: str = "",
        js_executor: Callable[[str], Any] | None = None,
    ) -> dict[str, Any]:
        """移除智能侦测弹窗(web)：停止并清理页面中正在运行的智能弹窗侦测守卫。"""
        js = (
            "const g = window.__astronPopupGuard;"
            "if (!g) return { stopped: true, was_active: false, closed_count: 0, logs: [] };"
            "const count = g.closedCount || 0;"
            "const logs = Array.isArray(g.logs) ? g.logs.slice() : [];"
            "if (g.stop) g.stop();"
            "delete window.__astronPopupGuard;"
            "return { stopped: true, was_active: true, closed_count: count, logs: logs };"
        )
        res = _eval_js(browser_obj, js, frame_url_match=frame_url_match, js_executor=js_executor)
        if isinstance(res, dict):
            return res
        return {"stopped": True, "was_active": False, "closed_count": 0, "logs": []}

    @staticmethod
    @atomicMg.atomic(
        "SmartPopupGuard",
        inputList=[
            atomicMg.param("browser_obj", types="Any"),
            atomicMg.param("extra_close_selectors", types="List", required=False),
            atomicMg.param("ignore_selectors", types="List", required=False),
            atomicMg.param("fallback_hide_overlay", types="Bool", required=False),
            atomicMg.param("skip_form_modals", types="Bool", required=False),
            atomicMg.param("unlock_body_scroll", types="Bool", required=False),
            atomicMg.param("frame_url_match", types="Str", required=False),
        ],
        outputList=[atomicMg.param("dismiss_result", types="Dict")],
    )
    def dismiss_popups_now(
        browser_obj: Any,
        extra_close_selectors: list[str] | None = None,
        ignore_selectors: list[str] | None = None,
        fallback_hide_overlay: bool = False,
        skip_form_modals: bool = True,
        unlock_body_scroll: bool = True,
        frame_url_match: str = "",
        js_executor: Callable[[str], Any] | None = None,
    ) -> dict[str, Any]:
        """立即关闭当前弹窗(web)：单次扫描当前页面并关闭所有检测到的可见弹窗。"""
        cfg = {
            "extraCloseSelectors": [str(s) for s in (extra_close_selectors or []) if str(s).strip()],
            "ignoreSelectors": [str(s) for s in (ignore_selectors or []) if str(s).strip()],
            "fallbackHideOverlay": bool(fallback_hide_overlay),
            "skipFormModals": bool(skip_form_modals),
            "unlockBodyScroll": bool(unlock_body_scroll),
        }
        js = (
            f"const cfg = {json.dumps(cfg, ensure_ascii=False)};"
            "const engine = __makePopupEngine(cfg);"
            "const closed = engine.scanAndDismiss();"
            "return { closed_count: closed.length, closed_items: closed };"
        )
        res = _eval_js(browser_obj, js, frame_url_match=frame_url_match, js_executor=js_executor)
        if isinstance(res, dict):
            return res
        return {"closed_count": 0, "closed_items": []}
