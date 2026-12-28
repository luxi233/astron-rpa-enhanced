"""Multi-attribute UI element fingerprinting and self-healing selector matcher (Web DOM + Desktop UIA/MSAA)."""

from __future__ import annotations

import hashlib
import json
import math
import re
from typing import Any

from astronverse.actionlib.atomic import atomicMg


def _norm_text(val: Any) -> str:
    return re.sub(r"\s+", " ", str(val or "").strip()).lower()


def _class_tokens(val: Any) -> list[str]:
    if isinstance(val, (list, tuple, set)):
        raw = " ".join(str(x) for x in val)
    else:
        raw = str(val or "")
    # Filter out volatile CSS-in-JS hashes like css-1a2b3c4 or sc-abcdef
    toks = [t for t in re.split(r"[\s,]+", raw.strip()) if t and not re.match(r"^(?:css|sc|jsx)-[a-zA-Z0-9]{5,}$", t)]
    return sorted(set(toks))


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a and not b:
        return 0.0
    union = a | b
    return len(a & b) / float(len(union)) if union else 0.0


def _text_similarity(a: str, b: str) -> float:
    na, nb = _norm_text(a), _norm_text(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    if na in nb or nb in na:
        return min(len(na), len(nb)) / float(max(len(na), len(nb)))
    # Character bigram Jaccard works cleanly for both Chinese and English labels
    bigrams_a = {na[i : i + 2] for i in range(max(1, len(na) - 1))}
    bigrams_b = {nb[i : i + 2] for i in range(max(1, len(nb) - 1))}
    return _jaccard(bigrams_a, bigrams_b)


def _bbox_similarity(a: Any, b: Any) -> float:
    if not (isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)) and len(a) >= 4 and len(b) >= 4):
        return 0.0
    try:
        ax, ay, aw, ah = float(a[0]), float(a[1]), max(1.0, float(a[2])), max(1.0, float(a[3]))
        bx, by, bw, bh = float(b[0]), float(b[1]), max(1.0, float(b[2])), max(1.0, float(b[3]))
    except (TypeError, ValueError):
        return 0.0
    dist = math.hypot((ax + aw / 2.0) - (bx + bw / 2.0), (ay + ah / 2.0) - (by + bh / 2.0))
    pos_score = max(0.0, 1.0 - dist / 600.0)
    size_score = min(aw, bw) / max(aw, bw) * 0.5 + min(ah, bh) / max(ah, bh) * 0.5
    return 0.6 * pos_score + 0.4 * size_score


class ElementHealer:
    """Create structural element fingerprints and heal broken web/desktop selectors via weighted similarity."""

    @staticmethod
    @atomicMg.atomic(
        "ElementHealer",
        inputList=[
            atomicMg.param("element_info", types="Dict"),
        ],
        outputList=[atomicMg.param("fingerprint", types="Dict")],
    )
    def make_element_fingerprint(element_info: dict[str, Any]) -> dict[str, Any]:
        """Extract a normalized multi-attribute fingerprint and SHA-256 signature for a web or desktop UI element."""
        info = dict(element_info or {})
        fp = {
            "tag": _norm_text(info.get("tag") or info.get("control_type") or ""),
            "id": str(info.get("id") or info.get("automation_id") or "").strip(),
            "name": str(info.get("name") or "").strip(),
            "role": _norm_text(info.get("role") or ""),
            "aria_label": str(info.get("aria_label") or info.get("aria-label") or "").strip(),
            "text": str(info.get("text") or info.get("innerText") or "").strip()[:160],
            "placeholder": str(info.get("placeholder") or "").strip(),
            "classes": _class_tokens(info.get("classes") or info.get("class") or info.get("class_name") or ""),
            "neighbor_text": str(info.get("neighbor_text") or info.get("label") or "").strip()[:120],
            "selector": str(info.get("css_selector") or info.get("selector") or info.get("xpath") or "").strip(),
            "bbox": list(info.get("bbox") or info.get("bounds") or [])[:4],
        }
        canonical = json.dumps({k: v for k, v in fp.items() if k != "bbox"}, sort_keys=True, ensure_ascii=False)
        fp["signature"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]
        return fp

    @staticmethod
    @atomicMg.atomic(
        "ElementHealer",
        inputList=[
            atomicMg.param("fingerprint", types="Dict"),
            atomicMg.param("candidates", types="List"),
            atomicMg.param("min_score", types="Float", required=False),
        ],
        outputList=[atomicMg.param("heal_result", types="Dict")],
    )
    def heal_element_selector(
        fingerprint: dict[str, Any],
        candidates: list[dict[str, Any]],
        min_score: float = 0.55,
    ) -> dict[str, Any]:
        """Score candidate DOM/desktop nodes against a saved element fingerprint and return the best self-healed target."""
        ref = ElementHealer.make_element_fingerprint(fingerprint) if "signature" not in (fingerprint or {}) else dict(fingerprint)
        weights = {
            "id": 0.28,
            "name": 0.16,
            "aria_label": 0.14,
            "text": 0.16,
            "tag": 0.08,
            "role": 0.06,
            "classes": 0.06,
            "neighbor_text": 0.03,
            "bbox": 0.03,
        }

        ranked: list[dict[str, Any]] = []
        for idx, raw_cand in enumerate(candidates or []):
            if not isinstance(raw_cand, dict):
                continue
            cand = ElementHealer.make_element_fingerprint(raw_cand)
            active_weight = 0.0
            earned = 0.0
            breakdown: dict[str, float] = {}

            if ref.get("id"):
                active_weight += weights["id"]
                s = 1.0 if cand["id"] == ref["id"] else (_text_similarity(ref["id"], cand["id"]) * 0.5)
                earned += weights["id"] * s
                breakdown["id"] = round(s, 3)

            if ref.get("name"):
                active_weight += weights["name"]
                s = 1.0 if cand["name"] == ref["name"] else _text_similarity(ref["name"], cand["name"])
                earned += weights["name"] * s
                breakdown["name"] = round(s, 3)

            if ref.get("aria_label"):
                active_weight += weights["aria_label"]
                s = _text_similarity(ref["aria_label"], cand["aria_label"])
                earned += weights["aria_label"] * s
                breakdown["aria_label"] = round(s, 3)

            if ref.get("text"):
                active_weight += weights["text"]
                s = _text_similarity(ref["text"], cand["text"])
                earned += weights["text"] * s
                breakdown["text"] = round(s, 3)

            if ref.get("tag"):
                active_weight += weights["tag"]
                s = 1.0 if cand["tag"] == ref["tag"] else 0.0
                earned += weights["tag"] * s
                breakdown["tag"] = round(s, 3)

            if ref.get("role"):
                active_weight += weights["role"]
                s = 1.0 if cand["role"] == ref["role"] else 0.0
                earned += weights["role"] * s
                breakdown["role"] = round(s, 3)

            if ref.get("classes"):
                active_weight += weights["classes"]
                s = _jaccard(set(ref["classes"]), set(cand["classes"]))
                earned += weights["classes"] * s
                breakdown["classes"] = round(s, 3)

            if ref.get("neighbor_text"):
                active_weight += weights["neighbor_text"]
                s = _text_similarity(ref["neighbor_text"], cand["neighbor_text"])
                earned += weights["neighbor_text"] * s
                breakdown["neighbor_text"] = round(s, 3)

            if ref.get("bbox") and cand.get("bbox"):
                active_weight += weights["bbox"]
                s = _bbox_similarity(ref["bbox"], cand["bbox"])
                earned += weights["bbox"] * s
                breakdown["bbox"] = round(s, 3)

            score = round(earned / active_weight, 4) if active_weight > 0 else 0.0
            ranked.append(
                {
                    "index": idx,
                    "score": score,
                    "selector": cand.get("selector") or raw_cand.get("css_selector") or raw_cand.get("xpath") or "",
                    "candidate": raw_cand,
                    "breakdown": breakdown,
                }
            )

        ranked.sort(key=lambda x: -x["score"])
        best = ranked[0] if ranked else None
        threshold = float(min_score)
        healed = bool(best is not None and best["score"] >= threshold)
        return {
            "healed": healed,
            "min_score": threshold,
            "best_score": best["score"] if best else 0.0,
            "healed_selector": best["selector"] if healed and best else "",
            "best_match": best if healed else None,
            "top_candidates": ranked[:5],
        }

    @staticmethod
    def build_dom_candidate_scan_js(max_candidates: int = 250) -> str:
        """Return a self-contained browser JS function that scans visible DOM candidates with stable CSS paths."""
        limit = max(20, min(int(max_candidates), 600))
        return (
            f"(() => {{\n"
            f"  const limit = {limit};\n"
            "  const esc = (s) => (window.CSS && CSS.escape) ? CSS.escape(s) : String(s).replace(/([ #;?%&,.+*~':\"!^$\\[\\]()=>|\\/\\\\@])/g, '\\\\$1');\n"
            "  const cssPath = (el) => {\n"
            "    if (!el || el.nodeType !== 1) return '';\n"
            "    if (el.id && !/^\\d+$/.test(el.id)) return '#' + esc(el.id);\n"
            "    const parts = [];\n"
            "    let cur = el;\n"
            "    while (cur && cur.nodeType === 1 && parts.length < 6) {\n"
            "      let seg = cur.tagName.toLowerCase();\n"
            "      const nm = cur.getAttribute && cur.getAttribute('name');\n"
            "      if (nm) { seg += '[name=\"' + nm.replace(/\"/g, '\\\\\"') + '\"]'; parts.unshift(seg); break; }\n"
            "      let idx = 1, sib = cur.previousElementSibling;\n"
            "      while (sib) { if (sib.tagName === cur.tagName) idx++; sib = sib.previousElementSibling; }\n"
            "      seg += ':nth-of-type(' + idx + ')';\n"
            "      parts.unshift(seg);\n"
            "      cur = cur.parentElement;\n"
            "    }\n"
            "    return parts.join(' > ');\n"
            "  };\n"
            "  const nodes = document.querySelectorAll('a,button,input,select,textarea,[role],[onclick],[tabindex],label,td,th,span,div');\n"
            "  const out = [];\n"
            "  for (const el of nodes) {\n"
            "    if (out.length >= limit) break;\n"
            "    const r = el.getBoundingClientRect ? el.getBoundingClientRect() : null;\n"
            "    if (!r || (r.width <= 0 && r.height <= 0)) continue;\n"
            "    const txt = (el.innerText || el.textContent || el.value || '').trim().slice(0, 120);\n"
            "    const tag = el.tagName.toLowerCase();\n"
            "    if ((tag === 'div' || tag === 'span') && !el.id && !el.getAttribute('role') && !el.onclick && (!txt || txt.length > 80)) continue;\n"
            "    const prev = el.previousElementSibling;\n"
            "    const neighbor = prev ? (prev.innerText || prev.textContent || '').trim().slice(0, 80) : '';\n"
            "    out.push({\n"
            "      tag,\n"
            "      id: el.id || '',\n"
            "      name: el.getAttribute('name') || '',\n"
            "      role: el.getAttribute('role') || '',\n"
            "      aria_label: el.getAttribute('aria-label') || '',\n"
            "      placeholder: el.getAttribute('placeholder') || '',\n"
            "      text: txt,\n"
            "      classes: typeof el.className === 'string' ? el.className : '',\n"
            "      neighbor_text: neighbor,\n"
            "      css_selector: cssPath(el),\n"
            "      bbox: [Math.round(r.x), Math.round(r.y), Math.round(r.width), Math.round(r.height)]\n"
            "    });\n"
            "  }\n"
            "  return out;\n"
            "})()"
        )

    @staticmethod
    def rescan_and_heal_on_page(
        page_or_session_id: Any,
        fingerprint: dict[str, Any],
        min_score: float = 0.6,
        max_candidates: int = 250,
    ) -> dict[str, Any]:
        """Scan live DOM candidates on a Playwright page or ControlledBrowser session_id and heal a broken selector."""
        page = page_or_session_id
        if isinstance(page_or_session_id, str):
            from astronverse.browser.core.cdp_backend import _DEFAULT_MANAGER

            page = _DEFAULT_MANAGER.get(page_or_session_id).page
        js = ElementHealer.build_dom_candidate_scan_js(max_candidates=max_candidates)
        raw_candidates = page.evaluate(js) or []
        candidates = list(raw_candidates) if isinstance(raw_candidates, list) else []
        res = ElementHealer.heal_element_selector(
            fingerprint=fingerprint,
            candidates=candidates,
            min_score=min_score,
        )
        return {"live": True, "scanned_count": len(candidates), **res}

    @staticmethod
    @atomicMg.atomic(
        "ElementHealer",
        inputList=[
            atomicMg.param("session_id", types="Str"),
            atomicMg.param("selector", types="Str"),
            atomicMg.param("fingerprint", types="Dict", required=False),
            atomicMg.param("action", types="Str", required=False),
            atomicMg.param("value", types="Str", required=False),
            atomicMg.param("min_score", types="Float", required=False),
        ],
        outputList=[atomicMg.param("action_result", types="Dict")],
    )
    def locate_with_auto_heal(
        session_id: str,
        selector: str,
        fingerprint: dict[str, Any] | None = None,
        action: str = "locate",
        value: str = "",
        min_score: float = 0.6,
    ) -> dict[str, Any]:
        """Locate or interact with a live CDP element; on selector miss, auto-rescan DOM and self-heal."""
        from astronverse.browser.core.cdp_backend import _DEFAULT_MANAGER

        sess = _DEFAULT_MANAGER.get(session_id)
        page = sess.page
        used_selector = str(selector or "").strip()
        healed = False
        heal_score = 1.0

        count = page.locator(used_selector).count() if used_selector else 0
        if count == 0:
            if not fingerprint:
                raise LookupError(f"Element '{used_selector}' not found and no fingerprint provided for auto-healing.")
            heal = ElementHealer.rescan_and_heal_on_page(page, fingerprint=fingerprint, min_score=min_score)
            if not heal.get("healed") or not heal.get("healed_selector"):
                raise LookupError(
                    f"Element '{used_selector}' not found and auto-heal failed "
                    f"(best_score={heal.get('best_score', 0)}, scanned={heal.get('scanned_count', 0)})."
                )
            used_selector = str(heal["healed_selector"])
            healed = True
            heal_score = float(heal.get("best_score", 0.0))

        act = str(action or "locate").strip().lower()
        loc = page.locator(used_selector).first
        action_out: Any = {"matched": True}
        if act == "click":
            loc.click()
            action_out = {"clicked": True}
        elif act == "fill":
            loc.fill(str(value or ""))
            action_out = {"filled": True, "length": len(str(value or ""))}
        elif act == "extract_text":
            action_out = {"text": loc.inner_text()}

        return {
            "ok": True,
            "live": True,
            "healed": healed,
            "original_selector": selector,
            "selector_used": used_selector,
            "heal_score": heal_score,
            "action": act,
            "result": action_out,
        }
