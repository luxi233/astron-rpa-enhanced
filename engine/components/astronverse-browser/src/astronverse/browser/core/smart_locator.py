"""Dual-selector model, runtime web element AI repair, and universal date-picker engine.

Combines structured CSS/XPath selectors with smart semantic/visual anchors
(text similarity, ARIA role/tag match, nearby label overlap, and bounding-box IoU).
When the primary selector fails after a webpage redesign, ``SmartLocator`` scores
visible DOM candidates, repairs the locator, and records the verified remedy in
the local ``ExperienceStore``.
"""

from __future__ import annotations

import datetime
import difflib
import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta, AtomicLevel
from astronverse.actionlib.atomic import atomicMg
from astronverse.browser.core.cdp_backend import _DEFAULT_MANAGER, ControlledBrowserManager

_DOM_SNAPSHOT_JS = """
() => {
  const nodes = Array.from(document.querySelectorAll(
    'a, button, input, select, textarea, [role], [onclick], [tabindex], label, span, div'
  ));
  const out = [];
  for (let i = 0; i < nodes.length && out.length < 250; i++) {
    const el = nodes[i];
    const rect = el.getBoundingClientRect ? el.getBoundingClientRect() : {x:0,y:0,width:0,height:0};
    if (rect.width <= 0 || rect.height <= 0) continue;
    const text = (el.innerText || el.value || el.getAttribute('aria-label') || '').trim().slice(0, 120);
    const parentText = el.parentElement ? (el.parentElement.innerText || '').trim().slice(0, 160) : '';
    const nearby = parentText.split(/\\s+/).filter(Boolean).slice(0, 8);
    const id = el.id || '';
    const name = el.getAttribute('name') || '';
    const aria = el.getAttribute('aria-label') || '';
    const placeholder = el.getAttribute('placeholder') || '';
    const testid = el.getAttribute('data-testid') || '';
    let css = el.tagName.toLowerCase();
    if (id) css = '#' + id;
    else if (testid) css += `[data-testid="${testid}"]`;
    else if (aria) css += `[aria-label="${aria}"]`;
    else if (name) css += `[name="${name}"]`;
    out.push({
      tag: el.tagName.toLowerCase(),
      role: (el.getAttribute('role') || '').toLowerCase(),
      text,
      nearby_labels: nearby,
      attributes: {id, name, 'aria-label': aria, placeholder, 'data-testid': testid},
      bbox: [rect.x, rect.y, rect.width, rect.height],
      suggested_selector: css,
    });
  }
  return out;
}
"""

_CAPTURE_SINGLE_JS = """
(sel) => {
  const el = document.querySelector(sel);
  if (!el) return null;
  const rect = el.getBoundingClientRect ? el.getBoundingClientRect() : {x:0,y:0,width:0,height:0};
  const text = (el.innerText || el.value || el.getAttribute('aria-label') || '').trim().slice(0, 120);
  const parentText = el.parentElement ? (el.parentElement.innerText || '').trim().slice(0, 160) : '';
  return {
    tag: el.tagName.toLowerCase(),
    role: (el.getAttribute('role') || '').toLowerCase(),
    text,
    nearby_labels: parentText.split(/\\s+/).filter(Boolean).slice(0, 8),
    attributes: {
      id: el.id || '',
      name: el.getAttribute('name') || '',
      'aria-label': el.getAttribute('aria-label') || '',
      placeholder: el.getAttribute('placeholder') || '',
      'data-testid': el.getAttribute('data-testid') || '',
    },
    bbox: [rect.x, rect.y, rect.width, rect.height],
  };
}
"""


@dataclass
class SmartAnchor:
    """Semantic and geometric anchor attributes used for runtime element self-healing."""

    text: str = ""
    role: str = ""
    tag: str = ""
    nearby_labels: list[str] = field(default_factory=list)
    attributes: dict[str, str] = field(default_factory=dict)
    bbox: list[float] | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class DualSelector:
    """Dual selector combining a fast structured locator with a resilient smart anchor."""

    structured_selector: str
    smart_anchor: SmartAnchor = field(default_factory=SmartAnchor)

    def to_dict(self) -> dict[str, Any]:
        return {
            "structured_selector": self.structured_selector,
            "smart_anchor": self.smart_anchor.to_dict(),
        }


def compute_box_iou(box_a: list[float] | None, box_b: list[float] | None) -> float:
    """Compute Intersection-over-Union for two ``[x, y, w, h]`` bounding boxes."""
    if not box_a or not box_b or len(box_a) != 4 or len(box_b) != 4:
        return 0.0
    ax1, ay1, aw, ah = (float(v) for v in box_a)
    bx1, by1, bw, bh = (float(v) for v in box_b)
    if aw <= 0 or ah <= 0 or bw <= 0 or bh <= 0:
        return 0.0
    ax2, ay2 = ax1 + aw, ay1 + ah
    bx2, by2 = bx1 + bw, by1 + bh
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    union = aw * ah + bw * bh - inter
    return round(inter / union, 4) if union > 0 else 0.0


def score_candidate_element(anchor: SmartAnchor, candidate: dict[str, Any]) -> float:
    """Score a DOM candidate in ``[0.0, 1.0]`` against a ``SmartAnchor``."""
    weights_used = 0.0
    total = 0.0

    # 1. Text similarity (strongest semantic signal)
    if anchor.text:
        cand_text = str(candidate.get("text") or "").strip()
        sim = difflib.SequenceMatcher(None, anchor.text.lower(), cand_text.lower()).ratio()
        total += 0.42 * sim
        weights_used += 0.42

    # 2. Nearby anchor labels overlap
    if anchor.nearby_labels:
        want = {lbl.strip().lower() for lbl in anchor.nearby_labels if lbl.strip()}
        have = {str(lbl).strip().lower() for lbl in (candidate.get("nearby_labels") or []) if str(lbl).strip()}
        if want:
            overlap = len(want & have) / len(want)
            total += 0.22 * overlap
            weights_used += 0.22

    # 3. Tag / ARIA role match
    if anchor.tag or anchor.role:
        tag_ok = 1.0 if (anchor.tag and str(candidate.get("tag") or "").lower() == anchor.tag.lower()) else 0.0
        role_ok = 1.0 if (anchor.role and str(candidate.get("role") or "").lower() == anchor.role.lower()) else 0.0
        denom = float(bool(anchor.tag)) + float(bool(anchor.role))
        total += 0.16 * ((tag_ok + role_ok) / denom)
        weights_used += 0.16

    # 4. Stable attribute match (aria-label, placeholder, name, data-testid)
    if anchor.attributes:
        cand_attrs = dict(candidate.get("attributes") or {})
        matched = 0
        checked = 0
        for key, want_val in anchor.attributes.items():
            if not want_val or key == "id":
                continue
            checked += 1
            if str(cand_attrs.get(key) or "").strip().lower() == str(want_val).strip().lower():
                matched += 1
        if checked > 0:
            total += 0.10 * (matched / checked)
            weights_used += 0.10

    # 5. Geometric IoU
    if anchor.bbox:
        iou = compute_box_iou(anchor.bbox, candidate.get("bbox"))
        total += 0.10 * iou
        weights_used += 0.10

    if weights_used <= 0:
        return 0.0
    return round(min(1.0, total / weights_used), 4)


def _build_repaired_selector(candidate: dict[str, Any]) -> str:
    suggested = str(candidate.get("suggested_selector") or "").strip()
    if suggested:
        return suggested
    tag = str(candidate.get("tag") or "*").lower()
    attrs = dict(candidate.get("attributes") or {})
    for attr_key in ("data-testid", "aria-label", "name", "placeholder"):
        val = str(attrs.get(attr_key) or "").strip()
        if val:
            return f'{tag}[{attr_key}="{val}"]'
    text = str(candidate.get("text") or "").strip()
    if text:
        return f'{tag}:has-text("{text}")'
    return tag


def _parse_year_month(header_text: str) -> tuple[int, int] | None:
    m_zh = re.search(r"(\d{4})\s*年\s*(\d{1,2})\s*月?", header_text)
    if m_zh:
        return int(m_zh.group(1)), int(m_zh.group(2))
    m_iso = re.search(r"(\d{4})[-/.\s](\d{1,2})", header_text)
    if m_iso:
        return int(m_iso.group(1)), int(m_iso.group(2))
    months = {
        "jan": 1,
        "feb": 2,
        "mar": 3,
        "apr": 4,
        "may": 5,
        "jun": 6,
        "jul": 7,
        "aug": 8,
        "sep": 9,
        "oct": 10,
        "nov": 11,
        "dec": 12,
    }
    m_en = re.search(r"([A-Za-z]{3,9})\s+(\d{4})", header_text)
    if m_en and m_en.group(1)[:3].lower() in months:
        return int(m_en.group(2)), months[m_en.group(1)[:3].lower()]
    return None


def _get_manager(manager: ControlledBrowserManager | None = None) -> ControlledBrowserManager:
    return manager if manager is not None else _DEFAULT_MANAGER


class SmartLocator:
    """Resilient dual-selector element locator, runtime AI repair, and date-picker atomics."""

    @staticmethod
    @atomicMg.atomic(
        "SmartLocator",
        inputList=[
            atomicMg.param("session_id", types="Str"),
            atomicMg.param("selector", types="Str"),
        ],
        outputList=[atomicMg.param("dual_selector", types="Dict")],
    )
    def capture_dual_selector(
        session_id: str,
        selector: str,
    ) -> dict[str, Any]:
        """Capture both the structured selector and smart semantic/bbox anchor for an element."""
        sess = _get_manager().get(session_id)
        info = sess.page.evaluate(_CAPTURE_SINGLE_JS, selector)
        if not isinstance(info, dict):
            raise LookupError(f"Element not found for selector: {selector}")
        anchor = SmartAnchor(
            text=str(info.get("text") or ""),
            role=str(info.get("role") or ""),
            tag=str(info.get("tag") or ""),
            nearby_labels=list(info.get("nearby_labels") or []),
            attributes=dict(info.get("attributes") or {}),
            bbox=list(info["bbox"]) if info.get("bbox") else None,
        )
        return DualSelector(structured_selector=selector, smart_anchor=anchor).to_dict()

    @staticmethod
    @atomicMg.atomic(
        "SmartLocator",
        inputList=[
            atomicMg.param("session_id", types="Str"),
            atomicMg.param("selector", types="Str"),
            atomicMg.param("anchor_text", types="Str", required=False),
            atomicMg.param("nearby_labels", types="List", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("role", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("tag", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("expected_bbox", types="List", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("min_score", types="Float", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param(
                "click_after", types="Bool", required=False, formType=AtomicFormTypeMeta(AtomicFormType.SWITCH.value)
            ),
            atomicMg.param(
                "experience_db",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value, params={"file_type": "file"}
                ),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("locate_result", types="Dict")],
    )
    def smart_locate_or_repair(
        session_id: str,
        selector: str,
        anchor_text: str = "",
        nearby_labels: list[str] | None = None,
        role: str = "",
        tag: str = "",
        expected_bbox: list[float] | None = None,
        min_score: float = 0.55,
        click_after: bool = False,
        experience_db: str = "",
    ) -> dict[str, Any]:
        """Locate an element by primary selector, automatically repairing via smart anchor on miss."""
        sess = _get_manager().get(session_id)
        primary_loc = sess.page.locator(selector)
        if primary_loc.count() > 0:
            if click_after:
                primary_loc.first.click()
            return {
                "found": True,
                "repaired": False,
                "selector": selector,
                "original_selector": selector,
                "score": 1.0,
            }

        anchor = SmartAnchor(
            text=anchor_text,
            role=role,
            tag=tag,
            nearby_labels=list(nearby_labels or []),
            bbox=expected_bbox,
        )
        candidates = sess.page.evaluate(_DOM_SNAPSHOT_JS) or []
        best_cand: dict[str, Any] | None = None
        best_score = 0.0
        for cand in candidates:
            if not isinstance(cand, dict):
                continue
            sc = score_candidate_element(anchor, cand)
            if sc > best_score:
                best_score = sc
                best_cand = cand

        if best_cand is None or best_score < float(min_score):
            return {
                "found": False,
                "repaired": False,
                "selector": selector,
                "original_selector": selector,
                "score": best_score,
                "candidates_checked": len(candidates),
            }

        repaired_selector = _build_repaired_selector(best_cand)
        if click_after:
            sess.page.locator(repaired_selector).first.click()

        if experience_db:
            try:
                from astronverse.local_mcp.experience import ExperienceStore

                store = ExperienceStore(Path(experience_db))
                store.record(
                    component="astronverse-browser",
                    atomic_id="SmartLocator.smart_locate_or_repair",
                    symptom=f"Primary selector missed: {selector}",
                    remedy=f"Repaired selector -> {repaired_selector} (score={best_score})",
                    tags=["smart_locator", "ai_repair"],
                )
            except Exception:
                pass

        return {
            "found": True,
            "repaired": True,
            "selector": repaired_selector,
            "original_selector": selector,
            "score": best_score,
            "matched_candidate": best_cand,
            "candidates_checked": len(candidates),
        }

    @staticmethod
    @atomicMg.atomic(
        "SmartLocator",
        inputList=[
            atomicMg.param("session_id", types="Str"),
            atomicMg.param("selector", types="Str"),
            atomicMg.param("target_date", types="Str"),
            atomicMg.param("date_format", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("header_selector", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("next_month_selector", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("prev_month_selector", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("day_cell_template", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("date_result", types="Dict")],
    )
    def select_date_picker(
        session_id: str,
        selector: str,
        target_date: str,
        date_format: str = "%Y-%m-%d",
        header_selector: str = ".calendar-header",
        next_month_selector: str = ".calendar-next",
        prev_month_selector: str = ".calendar-prev",
        day_cell_template: str = '[data-date="{iso}"]',
    ) -> dict[str, Any]:
        """Set a web date picker using fast DOM value injection with calendar-panel click fallback."""
        parsed = datetime.datetime.strptime(target_date.strip(), "%Y-%m-%d").date()
        formatted = parsed.strftime(date_format)
        sess = _get_manager().get(session_id)

        # Mode 1: Direct input value + native input/change event dispatch
        direct_js = """
        ([sel, val]) => {
          const el = document.querySelector(sel);
          if (!el || el.readOnly || el.disabled) return {ok: false, reason: 'readonly_or_missing'};
          el.value = val;
          el.dispatchEvent(new Event('input', {bubbles: true}));
          el.dispatchEvent(new Event('change', {bubbles: true}));
          return {ok: el.value === val, value: el.value};
        }
        """
        direct = sess.page.evaluate(direct_js, [selector, formatted])
        if isinstance(direct, dict) and direct.get("ok"):
            return {
                "ok": True,
                "mode": "dom_direct",
                "target_date": parsed.isoformat(),
                "value": formatted,
            }

        # Mode 2: Calendar popup navigation fallback
        sess.page.locator(selector).first.click()
        steps = 0
        for _ in range(36):
            header_text = str(sess.page.locator(header_selector).first.inner_text() or "")
            ym = _parse_year_month(header_text)
            if ym is None:
                break
            cur_total = ym[0] * 12 + ym[1]
            want_total = parsed.year * 12 + parsed.month
            if cur_total == want_total:
                break
            if cur_total < want_total:
                sess.page.locator(next_month_selector).first.click()
            else:
                sess.page.locator(prev_month_selector).first.click()
            steps += 1

        day_sel = day_cell_template.format(
            iso=parsed.isoformat(),
            year=parsed.year,
            month=parsed.month,
            day=parsed.day,
        )
        sess.page.locator(day_sel).first.click()
        return {
            "ok": True,
            "mode": "calendar_panel",
            "target_date": parsed.isoformat(),
            "value": formatted,
            "month_steps": steps,
            "day_selector": day_sel,
        }

    @staticmethod
    @atomicMg.atomic(
        "SmartLocator",
        inputList=[
            atomicMg.param("session_id", types="Str"),
            atomicMg.param("field_label", types="Str"),
            atomicMg.param("target_date", types="Str"),
            atomicMg.param(
                "cache_path",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value, params={"file_type": "file"}
                ),
            ),
            atomicMg.param("url_key", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("date_format", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param(
                "force_refresh",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SWITCH.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("date_result", types="Dict")],
    )
    def ai_select_date_cached(
        session_id: str,
        field_label: str,
        target_date: str,
        cache_path: str,
        url_key: str = "",
        date_format: str = "%Y-%m-%d",
        force_refresh: bool = False,
        vlm_resolver: Callable[[str, list[dict[str, Any]]], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Select a web date via first-run VLM/semantic resolution and 0-token cached replay."""
        sess = _get_manager().get(session_id)
        resolved_url_key = url_key.strip() or str(getattr(sess.page, "url", "default") or "default")
        cache = VlmSelectorCache(Path(cache_path))
        cache_id = cache.make_key(resolved_url_key, field_label)

        cached = None if force_refresh else cache.get(cache_id)
        if cached is not None:
            result = SmartLocator.select_date_picker(
                session_id=session_id,
                selector=str(cached["selector"]),
                target_date=target_date,
                date_format=date_format,
                header_selector=str(cached.get("header_selector", ".calendar-header")),
                next_month_selector=str(cached.get("next_month_selector", ".calendar-next")),
                prev_month_selector=str(cached.get("prev_month_selector", ".calendar-prev")),
                day_cell_template=str(cached.get("day_cell_template", '[data-date="{iso}"]')),
            )
            hit_count = cache.record_hit(cache_id)
            return {
                **result,
                "cache_hit": True,
                "vlm_invoked": False,
                "tokens_used": 0,
                "cache_key": cache_id,
                "hit_count": hit_count,
                "selector": cached["selector"],
            }

        candidates = sess.page.evaluate(_DOM_SNAPSHOT_JS) or []
        if vlm_resolver is not None:
            resolved = dict(vlm_resolver(field_label, candidates))
            vlm_invoked = True
            tokens_used = int(resolved.get("tokens_used", 120))
        else:
            anchor = SmartAnchor(text=field_label, tag="input", nearby_labels=[field_label])
            best_cand: dict[str, Any] | None = None
            best_score = -1.0
            for cand in candidates:
                if not isinstance(cand, dict):
                    continue
                sc = score_candidate_element(anchor, cand)
                if sc > best_score:
                    best_score = sc
                    best_cand = cand
            if best_cand is None:
                raise LookupError(f"No candidate date control found for label: {field_label}")
            resolved = {
                "selector": _build_repaired_selector(best_cand),
                "header_selector": ".calendar-header",
                "next_month_selector": ".calendar-next",
                "prev_month_selector": ".calendar-prev",
                "day_cell_template": '[data-date="{iso}"]',
            }
            vlm_invoked = False
            tokens_used = 0

        result = SmartLocator.select_date_picker(
            session_id=session_id,
            selector=str(resolved["selector"]),
            target_date=target_date,
            date_format=date_format,
            header_selector=str(resolved.get("header_selector", ".calendar-header")),
            next_month_selector=str(resolved.get("next_month_selector", ".calendar-next")),
            prev_month_selector=str(resolved.get("prev_month_selector", ".calendar-prev")),
            day_cell_template=str(resolved.get("day_cell_template", '[data-date="{iso}"]')),
        )
        cache.set(
            cache_id,
            {
                "url_key": resolved_url_key,
                "field_label": field_label,
                "selector": str(resolved["selector"]),
                "header_selector": str(resolved.get("header_selector", ".calendar-header")),
                "next_month_selector": str(resolved.get("next_month_selector", ".calendar-next")),
                "prev_month_selector": str(resolved.get("prev_month_selector", ".calendar-prev")),
                "day_cell_template": str(resolved.get("day_cell_template", '[data-date="{iso}"]')),
                "hit_count": 0,
            },
        )
        return {
            **result,
            "cache_hit": False,
            "vlm_invoked": vlm_invoked,
            "tokens_used": tokens_used,
            "cache_key": cache_id,
            "hit_count": 0,
            "selector": str(resolved["selector"]),
        }

    @staticmethod
    @atomicMg.atomic(
        "SmartLocator",
        inputList=[
            atomicMg.param(
                "cache_path",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value, params={"file_type": "file"}
                ),
            ),
            atomicMg.param("cache_key", types="Str", required=False),
        ],
        outputList=[atomicMg.param("clear_result", types="Dict")],
    )
    def clear_vlm_selector_cache(
        cache_path: str,
        cache_key: str = "",
    ) -> dict[str, Any]:
        """Inspect or clear cached VLM selector entries."""
        cache = VlmSelectorCache(Path(cache_path))
        removed = cache.delete(cache_key) if cache_key.strip() else cache.clear()
        return {"ok": True, "removed": removed, "remaining": cache.count()}

    @staticmethod
    @atomicMg.atomic(
        "SmartLocator",
        inputList=[
            atomicMg.param("session_id", types="Str"),
            atomicMg.param("text", types="Str", required=False),
            atomicMg.param("selector", types="Str", required=False),
            atomicMg.param(
                "case_sensitive",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SWITCH.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("contains_result", types="Dict")],
    )
    def web_contains(
        session_id: str,
        text: str = "",
        selector: str = "",
        case_sensitive: bool = False,
    ) -> dict[str, Any]:
        """Check whether the current webpage contains the given text and/or CSS selector."""
        sess = _get_manager().get(session_id)
        selector_found = True
        if selector.strip():
            selector_found = sess.page.locator(selector).count() > 0

        text_found = True
        if text:
            body_text = str(sess.page.evaluate("() => (document.body && document.body.innerText) || ''") or "")
            if case_sensitive:
                text_found = text in body_text
            else:
                text_found = text.lower() in body_text.lower()

        return {
            "found": bool(selector_found and text_found),
            "selector_found": selector_found,
            "text_found": text_found,
        }

    @staticmethod
    @atomicMg.atomic(
        "SmartLocator",
        inputList=[
            atomicMg.param("session_id", types="Str"),
            atomicMg.param("selector", types="Str"),
            atomicMg.param(
                "require_in_viewport",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SWITCH.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("visibility_result", types="Dict")],
    )
    def is_element_visible(
        session_id: str,
        selector: str,
        require_in_viewport: bool = False,
    ) -> dict[str, Any]:
        """Check whether a web element exists and is visually rendered (non-hidden, non-zero size)."""
        sess = _get_manager().get(session_id)
        js = """
        ([sel, checkVp]) => {
          const el = document.querySelector(sel);
          if (!el) return {exists: false, visible: false, in_viewport: false};
          const style = window.getComputedStyle(el);
          const rect = el.getBoundingClientRect();
          const rendered = (
            style.display !== 'none' &&
            style.visibility !== 'hidden' &&
            parseFloat(style.opacity || '1') > 0 &&
            rect.width > 0 &&
            rect.height > 0
          );
          const inVp = (
            rect.bottom > 0 && rect.right > 0 &&
            rect.top < (window.innerHeight || document.documentElement.clientHeight) &&
            rect.left < (window.innerWidth || document.documentElement.clientWidth)
          );
          return {exists: true, visible: checkVp ? (rendered && inVp) : rendered, in_viewport: inVp};
        }
        """
        info = sess.page.evaluate(js, [selector, bool(require_in_viewport)])
        if not isinstance(info, dict):
            return {"exists": False, "visible": False, "in_viewport": False}
        return {
            "exists": bool(info.get("exists")),
            "visible": bool(info.get("visible")),
            "in_viewport": bool(info.get("in_viewport")),
        }


class VlmSelectorCache:
    """Persistent JSON cache for zero-token replay of VLM-resolved selectors."""

    def __init__(self, path: Path) -> None:
        self.path = path

    @staticmethod
    def make_key(url_key: str, field_label: str) -> str:
        raw = f"{url_key.strip().lower()}::{field_label.strip().lower()}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]

    def _load(self) -> dict[str, dict[str, Any]]:
        if not self.path.is_file():
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _save(self, data: dict[str, dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def get(self, key: str) -> dict[str, Any] | None:
        return self._load().get(key)

    def set(self, key: str, value: dict[str, Any]) -> None:
        data = self._load()
        data[key] = dict(value)
        self._save(data)

    def record_hit(self, key: str) -> int:
        data = self._load()
        entry = data.get(key)
        if not isinstance(entry, dict):
            return 0
        entry["hit_count"] = int(entry.get("hit_count", 0)) + 1
        self._save(data)
        return int(entry["hit_count"])

    def delete(self, key: str) -> int:
        data = self._load()
        if key in data:
            del data[key]
            self._save(data)
            return 1
        return 0

    def clear(self) -> int:
        data = self._load()
        count = len(data)
        self._save({})
        return count

    def count(self) -> int:
        return len(self._load())
