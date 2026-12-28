"""Browser-Use accessibility snapshot engine with compact numbered element refs ([e1], [e2]...).

Compresses live web pages into a concise, token-efficient interactive element tree so AI agents
can inspect and act on web pages via short ref IDs instead of raw HTML.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from astronverse.actionlib.atomic import atomicMg

BROWSER_USE_SNAPSHOT_JS = r"""(opts) => {
  const maxEl = Math.max(10, Math.min(Number(opts && opts.max_elements || 150), 500));
  const selector = [
    'a[href]', 'button', 'input:not([type="hidden"])', 'select', 'textarea',
    '[role="button"]', '[role="link"]', '[role="textbox"]', '[role="combobox"]',
    '[role="checkbox"]', '[role="radio"]', '[role="tab"]', '[role="menuitem"]',
    '[contenteditable="true"]'
  ].join(',');

  const nodes = Array.from(document.querySelectorAll(selector));
  const items = [];
  let idx = 1;
  for (const el of nodes) {
    if (items.length >= maxEl) break;
    const rect = el.getBoundingClientRect();
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || rect.width < 2 || rect.height < 2) {
      continue;
    }
    const ref = `e${idx++}`;
    el.setAttribute('data-astron-ref', ref);
    const tag = el.tagName.toLowerCase();
    const role = el.getAttribute('role') || (tag === 'a' ? 'link' : tag === 'input' ? (el.type || 'textbox') : tag);
    const label = (
      el.getAttribute('aria-label') ||
      el.getAttribute('placeholder') ||
      el.innerText ||
      el.getAttribute('title') ||
      el.getAttribute('name') ||
      ''
    ).replace(/\s+/g, ' ').trim().slice(0, 80);
    const val = (tag === 'input' || tag === 'textarea' || tag === 'select') ? String(el.value || '').slice(0, 60) : '';
    items.push({
      ref,
      role,
      tag,
      label,
      value: val,
      href: tag === 'a' ? (el.getAttribute('href') || '').slice(0, 120) : '',
      rect: { x: Math.round(rect.left), y: Math.round(rect.top), width: Math.round(rect.width), height: Math.round(rect.height) },
    });
  }
  const lines = items.map((it) => {
    let line = `[${it.ref}] ${it.role}`;
    if (it.label) line += ` "${it.label}"`;
    if (it.value) line += ` value="${it.value}"`;
    return line;
  });
  return {
    title: document.title || '',
    url: location.href || '',
    element_count: items.length,
    tree_text: lines.join('\n'),
    elements: items,
  };
}"""

BROWSER_USE_ACT_JS = r"""(cmd) => {
  const el = document.querySelector(`[data-astron-ref="${String(cmd.ref_id || '').replace(/"/g, '')}"]`);
  if (!el) return { ok: false, error: `Element ref not found: ${cmd.ref_id}` };
  el.scrollIntoView({ block: 'center', inline: 'center' });
  const action = String(cmd.action || 'click').toLowerCase();
  if (action === 'click') {
    el.click();
    return { ok: true, ref_id: cmd.ref_id, action };
  }
  if (action === 'fill') {
    el.focus();
    el.value = String(cmd.value ?? '');
    el.dispatchEvent(new Event('input', { bubbles: true }));
    el.dispatchEvent(new Event('change', { bubbles: true }));
    return { ok: true, ref_id: cmd.ref_id, action, value: el.value };
  }
  if (action === 'select') {
    el.value = String(cmd.value ?? '');
    el.dispatchEvent(new Event('change', { bubbles: true }));
    return { ok: true, ref_id: cmd.ref_id, action, value: el.value };
  }
  if (action === 'hover') {
    el.dispatchEvent(new MouseEvent('mouseover', { bubbles: true }));
    return { ok: true, ref_id: cmd.ref_id, action };
  }
  if (action === 'get_text') {
    return { ok: true, ref_id: cmd.ref_id, action, text: (el.innerText || el.value || '').trim() };
  }
  return { ok: false, error: `Unsupported action: ${action}` };
}"""


def _resolve_evaluator(session_id: str = "", page_or_evaluator: Any = None) -> Callable[[str, Any], Any] | None:
    if callable(page_or_evaluator):
        return page_or_evaluator
    if page_or_evaluator is not None and hasattr(page_or_evaluator, "evaluate"):
        return lambda script, arg: page_or_evaluator.evaluate(script, arg)
    if session_id.strip():
        from astronverse.browser.core.cdp_backend import _DEFAULT_MANAGER

        sess = _DEFAULT_MANAGER.get(session_id.strip())
        return lambda script, arg: sess.page.evaluate(script, arg)
    return None


class BrowserUseBridge:
    """Compact accessibility snapshot and ref-based interaction bridge for AI browser automation."""

    @staticmethod
    @atomicMg.atomic(
        "BrowserUseBridge",
        inputList=[
            atomicMg.param("session_id", types="Str", required=False),
            atomicMg.param("max_elements", types="Int", required=False),
        ],
        outputList=[atomicMg.param("snapshot", types="Dict")],
    )
    def capture_accessibility_snapshot(
        session_id: str = "",
        max_elements: int = 150,
        page_or_evaluator: Any = None,
    ) -> dict[str, Any]:
        """Capture a compact numbered accessibility tree ([e1], [e2]...) for AI browser-use control."""
        ev = _resolve_evaluator(session_id=session_id, page_or_evaluator=page_or_evaluator)
        if ev is None:
            return {
                "ok": True,
                "live": False,
                "element_count": 0,
                "tree_text": "",
                "elements": [],
                "script": BROWSER_USE_SNAPSHOT_JS,
            }
        res = ev(BROWSER_USE_SNAPSHOT_JS, {"max_elements": int(max_elements)})
        return {"ok": True, "live": True, **(res if isinstance(res, dict) else {"raw": res})}

    @staticmethod
    @atomicMg.atomic(
        "BrowserUseBridge",
        inputList=[
            atomicMg.param("ref_id", types="Str"),
            atomicMg.param("action", types="Str", required=False),
            atomicMg.param("value", types="Str", required=False),
            atomicMg.param("session_id", types="Str", required=False),
        ],
        outputList=[atomicMg.param("action_result", types="Dict")],
    )
    def act_on_element_ref(
        ref_id: str,
        action: str = "click",
        value: str = "",
        session_id: str = "",
        page_or_evaluator: Any = None,
    ) -> dict[str, Any]:
        """Execute click/fill/select/hover/get_text directly on a numbered snapshot ref (e.g. ``e12``)."""
        ev = _resolve_evaluator(session_id=session_id, page_or_evaluator=page_or_evaluator)
        if ev is None:
            return {
                "ok": False,
                "live": False,
                "ref_id": ref_id,
                "action": action,
                "script": BROWSER_USE_ACT_JS,
                "reason": "No active CDP session or evaluator supplied.",
            }
        res = ev(BROWSER_USE_ACT_JS, {"ref_id": ref_id, "action": action, "value": value})
        return res if isinstance(res, dict) else {"ok": bool(res), "raw": res}
