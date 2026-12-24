"""Structured batch web scraping, pagination, network JSON capture, and download handling.

Clean-room CDP-backed scraping utilities complementing ``ControlledBrowser`` and
``SmartLocator`` inside ``astronverse-browser``.
"""

from __future__ import annotations

import csv
import json
import pathlib
from typing import Any

from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta, AtomicLevel, AtomicOption
from astronverse.actionlib.atomic import atomicMg
from astronverse.browser.core.cdp_backend import _DEFAULT_MANAGER


def _resolve_json_path(obj: Any, dotted_path: str) -> Any:
    if not dotted_path:
        return obj
    cur = obj
    for part in dotted_path.split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        elif isinstance(cur, list) and part.isdigit():
            idx = int(part)
            cur = cur[idx] if 0 <= idx < len(cur) else None
        else:
            return None
    return cur


class WebScraper:
    """Batch structured data scraping, pagination, and network JSON capture over CDP."""

    @staticmethod
    @atomicMg.atomic(
        "WebScraper",
        inputList=[
            atomicMg.param("session_id", types="Str"),
            atomicMg.param("item_selector", types="Str"),
            atomicMg.param("field_selectors", types="Dict"),
            atomicMg.param("max_items", types="Int", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("rows", types="List")],
    )
    def extract_structured_list(
        session_id: str,
        item_selector: str,
        field_selectors: dict[str, str],
        max_items: int = 0,
    ) -> list[dict[str, str]]:
        """Extract structured records from repeating DOM elements.

        ``field_selectors`` maps output column names to relative CSS selectors.
        Append ``@attr`` (for example ``a.title@href`` or ``img@src``) to read an
        HTML attribute instead of ``innerText``.
        """
        sess = _DEFAULT_MANAGER.get(session_id)
        extract_js = """
        ([itemSel, fields, limit]) => {
          const items = Array.from(document.querySelectorAll(itemSel));
          const sliced = limit > 0 ? items.slice(0, limit) : items;
          return sliced.map(item => {
            const rec = {};
            for (const [col, spec] of Object.entries(fields)) {
              const parts = String(spec).split('@');
              const sel = parts[0].trim();
              const attr = parts.length > 1 ? parts[1].trim() : '';
              const el = sel ? item.querySelector(sel) : item;
              if (!el) {
                rec[col] = '';
              } else if (attr) {
                rec[col] = (el.getAttribute(attr) || '').trim();
              } else {
                rec[col] = (el.innerText || el.textContent || '').trim();
              }
            }
            return rec;
          });
        }
        """
        rows = sess.page.evaluate(extract_js, [item_selector, dict(field_selectors), max(0, int(max_items))])
        return [dict(r) for r in (rows or [])]

    @staticmethod
    @atomicMg.atomic(
        "WebScraper",
        inputList=[
            atomicMg.param("session_id", types="Str"),
            atomicMg.param("item_selector", types="Str"),
            atomicMg.param("field_selectors", types="Dict"),
            atomicMg.param("next_page_selector", types="Str"),
            atomicMg.param("max_pages", types="Int", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("deduplicate_key", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("wait_ms", types="Int", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def scrape_paginated_list(
        session_id: str,
        item_selector: str,
        field_selectors: dict[str, str],
        next_page_selector: str,
        max_pages: int = 5,
        deduplicate_key: str = "",
        wait_ms: int = 500,
    ) -> dict[str, Any]:
        """Scrape a multi-page list by clicking ``next_page_selector`` until exhausted or ``max_pages``."""
        sess = _DEFAULT_MANAGER.get(session_id)
        all_rows: list[dict[str, str]] = []
        seen_keys: set[str] = set()
        pages_scraped = 0

        for _ in range(max(1, int(max_pages))):
            page_rows = WebScraper.extract_structured_list(
                session_id=session_id,
                item_selector=item_selector,
                field_selectors=field_selectors,
            )
            pages_scraped += 1
            for row in page_rows:
                if deduplicate_key:
                    key_val = str(row.get(deduplicate_key, ""))
                    if key_val and key_val in seen_keys:
                        continue
                    if key_val:
                        seen_keys.add(key_val)
                all_rows.append(row)

            if pages_scraped >= max(1, int(max_pages)):
                break

            next_btn = sess.page.locator(next_page_selector)
            if next_btn.count() == 0:
                break
            first_btn = next_btn.first
            is_disabled = getattr(first_btn, "is_disabled", None)
            if callable(is_disabled) and is_disabled():
                break
            first_btn.click()
            wait_fn = getattr(sess.page, "wait_for_timeout", None)
            if callable(wait_fn) and wait_ms > 0:
                wait_fn(int(wait_ms))

        return {
            "pages_scraped": pages_scraped,
            "total_rows": len(all_rows),
            "rows": all_rows,
        }

    @staticmethod
    @atomicMg.atomic(
        "WebScraper",
        inputList=[
            atomicMg.param("session_id", types="Str"),
            atomicMg.param("urls", types="List"),
            atomicMg.param("field_selectors", types="Dict"),
            atomicMg.param(
                "wait_until",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SELECT.value),
                options=[
                    AtomicOption(label="页面加载完成 (load)", value="load"),
                    AtomicOption(label="DOM 就绪 (domcontentloaded)", value="domcontentloaded"),
                    AtomicOption(label="网络空闲 (networkidle)", value="networkidle"),
                ],
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("records", types="List")],
    )
    def scrape_detail_pages(
        session_id: str,
        urls: list[str],
        field_selectors: dict[str, str],
        wait_until: str = "domcontentloaded",
    ) -> list[dict[str, Any]]:
        """Visit a list of detail-page URLs and extract structured fields from each page."""
        sess = _DEFAULT_MANAGER.get(session_id)
        detail_js = """
        (fields) => {
          const rec = {};
          for (const [col, spec] of Object.entries(fields)) {
            const parts = String(spec).split('@');
            const sel = parts[0].trim();
            const attr = parts.length > 1 ? parts[1].trim() : '';
            const el = document.querySelector(sel);
            if (!el) {
              rec[col] = '';
            } else if (attr) {
              rec[col] = (el.getAttribute(attr) || '').trim();
            } else {
              rec[col] = (el.innerText || el.textContent || '').trim();
            }
          }
          return rec;
        }
        """
        records: list[dict[str, Any]] = []
        for url in urls:
            sess.page.goto(str(url), wait_until=wait_until)
            extracted = sess.page.evaluate(detail_js, dict(field_selectors)) or {}
            rec = {"url": str(url), **dict(extracted)}
            records.append(rec)
        return records

    @staticmethod
    @atomicMg.atomic(
        "WebScraper",
        inputList=[
            atomicMg.param("rows", types="List"),
            atomicMg.param(
                "output_path",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value, params={"file_type": "file"}
                ),
            ),
            atomicMg.param(
                "file_format",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SELECT.value),
                options=[AtomicOption(label="CSV (UTF-8 BOM)", value="csv"), AtomicOption(label="JSON", value="json")],
            ),
        ],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def export_scraped_data(
        rows: list[dict[str, Any]],
        output_path: str,
        file_format: str = "csv",
    ) -> dict[str, Any]:
        """Export scraped list of dictionaries to CSV (UTF-8 BOM) or JSON."""
        target = pathlib.Path(output_path).expanduser().resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        fmt = file_format.strip().lower()

        if fmt == "json":
            target.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
        elif fmt == "csv":
            fieldnames: list[str] = []
            for r in rows:
                for k in r:
                    if k not in fieldnames:
                        fieldnames.append(str(k))
            with target.open("w", encoding="utf-8-sig", newline="") as fp:
                writer = csv.DictWriter(fp, fieldnames=fieldnames)
                if fieldnames:
                    writer.writeheader()
                    writer.writerows(rows)
        else:
            raise ValueError(f"Unsupported export format '{file_format}'. Expected 'csv' or 'json'.")

        return {
            "output_path": str(target),
            "format": fmt,
            "row_count": len(rows),
        }

    @staticmethod
    @atomicMg.atomic(
        "WebScraper",
        inputList=[
            atomicMg.param("session_id", types="Str"),
            atomicMg.param("url_contains", types="Str", required=False),
            atomicMg.param("json_path", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param(
                "clear_buffer",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SWITCH.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("items", types="List")],
    )
    def capture_network_json(
        session_id: str,
        url_contains: str = "",
        json_path: str = "",
        clear_buffer: bool = True,
    ) -> list[dict[str, Any]]:
        """Parse captured CDP network responses as JSON with optional URL filter & dotted path extraction."""
        captured = _DEFAULT_MANAGER.pop_captured_responses(session_id, clear=clear_buffer)
        results: list[dict[str, Any]] = []
        for entry in captured:
            url = str(entry.get("url", ""))
            if url_contains and url_contains not in url:
                continue
            body_text = str(entry.get("body", ""))
            try:
                parsed = json.loads(body_text)
            except json.JSONDecodeError:
                continue
            extracted = _resolve_json_path(parsed, json_path) if json_path else parsed
            results.append(
                {
                    "url": url,
                    "status": entry.get("status", 0),
                    "data": extracted,
                }
            )
        return results

    @staticmethod
    @atomicMg.atomic(
        "WebScraper",
        inputList=[
            atomicMg.param("session_id", types="Str"),
            atomicMg.param("trigger_selector", types="Str"),
            atomicMg.param(
                "save_dir",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value, params={"file_type": "folder"}
                ),
            ),
            atomicMg.param("rename_to", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("timeout_ms", types="Int", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("download", types="Dict")],
    )
    def wait_for_download(
        session_id: str,
        trigger_selector: str,
        save_dir: str,
        rename_to: str = "",
        timeout_ms: int = 30000,
    ) -> dict[str, Any]:
        """Click ``trigger_selector`` and save the resulting browser download into ``save_dir``."""
        sess = _DEFAULT_MANAGER.get(session_id)
        dest_dir = pathlib.Path(save_dir).expanduser().resolve()
        dest_dir.mkdir(parents=True, exist_ok=True)

        with sess.page.expect_download(timeout=int(timeout_ms)) as dl_ctx:
            sess.page.locator(trigger_selector).first.click()

        download = dl_ctx.value
        suggested = str(getattr(download, "suggested_filename", "download.bin"))
        final_name = rename_to.strip() or suggested
        dest_path = dest_dir / final_name
        download.save_as(str(dest_path))
        size_bytes = dest_path.stat().st_size if dest_path.is_file() else 0
        return {
            "saved_path": str(dest_path),
            "suggested_filename": suggested,
            "size_bytes": size_bytes,
        }
