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
