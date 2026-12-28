"""Octopus-style visual web data scraper wizard: similar-element selector inference & pagination flow generator."""

from __future__ import annotations

import re
from typing import Any

_NTH_RE = re.compile(r":nth-(?:of-type|child)\(\d+\)")
_XPATH_IDX_RE = re.compile(r"\[\d+\]")


def infer_similar_selector(sample_selectors: list[str]) -> dict[str, Any]:
    """Infer a generalized repeating list selector from 2+ clicked element CSS/XPath samples."""
    cleaned = [str(s or "").strip() for s in (sample_selectors or []) if str(s or "").strip()]
    if not cleaned:
        raise ValueError("Provide at least 1 sample selector")

    is_xpath = cleaned[0].startswith("/") or cleaned[0].startswith("(")
    if len(cleaned) == 1:
        gen = _XPATH_IDX_RE.sub("", cleaned[0]) if is_xpath else _NTH_RE.sub("", cleaned[0])
        return {"selector_type": "xpath" if is_xpath else "css", "generalized_selector": gen, "container_selector": gen, "relative_selector": "."}

    if is_xpath:
        parts_list = [s.split("/") for s in cleaned]
        min_len = min(len(p) for p in parts_list)
        merged: list[str] = []
        split_at = -1
        for i in range(min_len):
            seg_set = {p[i] for p in parts_list}
            if len(seg_set) == 1:
                merged.append(parts_list[0][i])
            else:
                stripped = {_XPATH_IDX_RE.sub("", seg) for seg in seg_set}
                if len(stripped) == 1:
                    merged.append(next(iter(stripped)))
                    if split_at == -1:
                        split_at = i
                else:
                    merged.append("*")
        generalized = "/".join(merged)
        container = "/".join(merged[: split_at + 1]) if split_at >= 0 else generalized
        relative = "/".join(merged[split_at + 1 :]) if split_at >= 0 and split_at + 1 < len(merged) else "."
        return {
            "selector_type": "xpath",
            "generalized_selector": generalized,
            "container_selector": container,
            "relative_selector": relative,
        }

    # CSS selector path inference
    parts_list = [[seg.strip() for seg in s.split(">")] for s in cleaned]
    min_len = min(len(p) for p in parts_list)
    merged_css: list[str] = []
    split_at = -1
    for i in range(min_len):
        seg_set = {p[i] for p in parts_list}
        if len(seg_set) == 1:
            merged_css.append(parts_list[0][i])
        else:
            stripped = {_NTH_RE.sub("", seg) for seg in seg_set}
            if len(stripped) == 1:
                merged_css.append(next(iter(stripped)))
                if split_at == -1:
                    split_at = i
            else:
                # Keep common tag prefix if possible
                tags = {seg.split(".", 1)[0].split("#", 1)[0].split(":", 1)[0] for seg in seg_set}
                merged_css.append(next(iter(tags)) if len(tags) == 1 else "*")

    generalized_css = " > ".join(merged_css)
    container_css = " > ".join(merged_css[: split_at + 1]) if split_at >= 0 else generalized_css
    relative_css = " > ".join(merged_css[split_at + 1 :]) if split_at >= 0 and split_at + 1 < len(merged_css) else ":scope"
    return {
        "selector_type": "css",
        "generalized_selector": generalized_css,
        "container_selector": container_css,
        "relative_selector": relative_css,
    }


def generate_pagination_scrape_flow(
    url: str,
    fields: list[dict[str, Any]],
    container_selector: str = "",
    next_page_selector: str = "",
    max_pages: int = 10,
    scroll_load: bool = False,
    output_excel: str = "scraped_data.xlsx",
) -> dict[str, Any]:
    """Generate a complete multi-page web data scraping flow from wizard configuration."""
    if not url.strip():
        raise ValueError("url is required")
    if not fields:
        raise ValueError("At least one extraction field is required")

    norm_fields = [
        {
            "name": str(f.get("name") or f"col_{idx + 1}"),
            "selector": str(f.get("selector") or ""),
            "attr": str(f.get("attr") or "text"),
        }
        for idx, f in enumerate(fields)
        if isinstance(f, dict)
    ]

    nodes: list[dict[str, Any]] = [
        {
            "id": "scrape_1",
            "atomic_id": "BrowserSoftware.browser_open",
            "title": f"打开采集网址 {url[:40]}",
            "params": {"url": url.strip(), "browser_type": "chromium"},
            "output": "browser_obj",
        },
        {
            "id": "scrape_2",
            "atomic_id": "WebScraper.scrape_paginated_list",
            "title": f"批量跨页抓取（最多 {int(max_pages)} 页）",
            "params": {
                "browser_obj": "{{browser_obj}}",
                "container_selector": container_selector.strip(),
                "fields": norm_fields,
                "next_page_selector": next_page_selector.strip(),
                "max_pages": max(1, int(max_pages)),
                "scroll_load": bool(scroll_load),
            },
            "output": "scraped_rows",
        },
        {
            "id": "scrape_3",
            "atomic_id": "DataTableOps.write_csv_table" if output_excel.lower().endswith(".csv") else "Excel.create_excel",
            "title": f"导出抓取结果至 {output_excel}",
            "params": {"file_path": output_excel, "data": "{{scraped_rows}}"},
            "output": "export_result",
        },
    ]

    return {
        "url": url.strip(),
        "field_count": len(norm_fields),
        "fields": norm_fields,
        "max_pages": max(1, int(max_pages)),
        "pagination_mode": "scroll" if scroll_load else ("next_button" if next_page_selector.strip() else "single_page"),
        "nodes": nodes,
    }


LIVE_SCRAPE_PICKER_JS = r"""
(() => {
  if (window.__astronScrapePickerInstalled) return { installed: true };
  window.__astronScrapePickerInstalled = true;
  const box = document.createElement('div');
  box.id = 'astron-scrape-highlight';
  box.style.cssText = 'position:fixed;pointer-events:none;z-index:2147483646;border:2px solid #10b981;background:rgba(16,185,129,0.12);transition:all 60ms;';
  document.documentElement.appendChild(box);
  const cssPath = (el) => {
    const parts = [];
    let cur = el;
    while (cur && cur.nodeType === 1 && parts.length < 6) {
      let seg = cur.tagName.toLowerCase();
      let idx = 1, sib = cur.previousElementSibling;
      while (sib) { if (sib.tagName === cur.tagName) idx++; sib = sib.previousElementSibling; }
      seg += ':nth-of-type(' + idx + ')';
      parts.unshift(seg);
      cur = cur.parentElement;
    }
    return parts.join(' > ');
  };
  document.addEventListener('mousemove', (e) => {
    const r = e.target && e.target.getBoundingClientRect ? e.target.getBoundingClientRect() : null;
    if (!r) return;
    box.style.left = r.left + 'px'; box.style.top = r.top + 'px';
    box.style.width = r.width + 'px'; box.style.height = r.height + 'px';
  }, true);
  document.addEventListener('click', (e) => {
    e.preventDefault(); e.stopPropagation();
    const sel = cssPath(e.target);
    const txt = (e.target.innerText || e.target.textContent || '').trim().slice(0, 120);
    if (typeof window.__astronScrapePick === 'function') {
      window.__astronScrapePick({ selector: sel, text: txt, tag: e.target.tagName.toLowerCase() });
    }
  }, true);
  return { installed: true };
})()
"""


def start_live_cdp_scrape_picker(browser_session_id: str) -> dict[str, Any]:
    """Inject an interactive green highlight-and-click element picker into a live ControlledBrowser CDP page."""
    from astronverse.browser.core.cdp_backend import _DEFAULT_MANAGER

    sess = _DEFAULT_MANAGER.get(browser_session_id)
    page = sess.page
    picks: list[dict[str, Any]] = []

    def _on_pick(item: dict[str, Any]) -> dict[str, Any]:
        picks.append(dict(item or {}))
        inferred = infer_similar_selector([p["selector"] for p in picks if p.get("selector")])
        return {"pick_count": len(picks), "inferred": inferred}

    if hasattr(page, "expose_function"):
        try:
            page.expose_function("__astronScrapePick", _on_pick)
        except Exception:
            pass
    page.evaluate(LIVE_SCRAPE_PICKER_JS)
    return {"ok": True, "live": True, "browser_session_id": browser_session_id, "picks": picks}


def scrape_paginated_live_cdp(
    browser_session_id: str,
    fields: list[dict[str, Any]],
    container_selector: str = "",
    next_page_selector: str = "",
    max_pages: int = 5,
) -> dict[str, Any]:
    """Execute live multi-page structured data scraping directly on a ControlledBrowser CDP session."""
    import json as _json
    from astronverse.browser.core.cdp_backend import _DEFAULT_MANAGER

    sess = _DEFAULT_MANAGER.get(browser_session_id)
    page = sess.page
    all_rows: list[dict[str, Any]] = []
    pages_scraped = 0
    cap = max(1, min(int(max_pages), 50))

    extract_js = (
        "(() => {\n"
        f"  const containerSel = {_json.dumps(container_selector)};\n"
        f"  const fields = {_json.dumps(fields, ensure_ascii=False)};\n"
        "  const roots = containerSel ? Array.from(document.querySelectorAll(containerSel)) : [document];\n"
        "  if (containerSel) {\n"
        "    return roots.map(root => {\n"
        "      const row = {};\n"
        "      for (const f of fields) {\n"
        "        const el = f.selector ? root.querySelector(f.selector) : root;\n"
        "        row[f.name] = el ? (f.attr && f.attr !== 'text' ? (el.getAttribute(f.attr) || '') : (el.innerText || el.textContent || '').trim()) : '';\n"
        "      }\n"
        "      return row;\n"
        "    });\n"
        "  }\n"
        "  const cols = fields.map(f => Array.from(document.querySelectorAll(f.selector)).map(el => (f.attr && f.attr !== 'text' ? (el.getAttribute(f.attr) || '') : (el.innerText || el.textContent || '').trim())));\n"
        "  const maxLen = Math.max(0, ...cols.map(c => c.length));\n"
        "  const rows = [];\n"
        "  for (let i = 0; i < maxLen; i++) {\n"
        "    const row = {};\n"
        "    fields.forEach((f, idx) => { row[f.name] = cols[idx][i] || ''; });\n"
        "    rows.push(row);\n"
        "  }\n"
        "  return rows;\n"
        "})()"
    )

    for _ in range(cap):
        batch = page.evaluate(extract_js) or []
        if isinstance(batch, list):
            all_rows.extend(batch)
        pages_scraped += 1
        if not next_page_selector.strip() or pages_scraped >= cap:
            break
        nxt = page.locator(next_page_selector.strip())
        if nxt.count() == 0:
            break
        nxt.first.click()

    return {
        "ok": True,
        "live": True,
        "pages_scraped": pages_scraped,
        "row_count": len(all_rows),
        "rows": all_rows,
    }
