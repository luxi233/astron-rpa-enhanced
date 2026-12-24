"""Tri-mode WPS Online Spreadsheet (KDocs) automation: Web DOM/TSV, AirScript, and OpenAPI.

Design highlights:
1. **Web Mode (Zero Enterprise Qualification)**: Reuses an already-logged-in
   CDP browser session via ``ControlledBrowser``, navigates ranges using the
   spreadsheet Name Box, and transfers multi-cell data via TSV clipboard /
   DataTransfer payloads to bypass Canvas cell-DOM limitations cleanly.
2. **AirScript Mode (Personal Free Account)**: Calls KDocs AirScript Webhooks
   with ``AirScript-Token`` + ``Context.argv`` without opening a browser or
   stealing keyboard/mouse focus.
3. **OpenAPI Mode (Enterprise)**: Standard WPS Open Platform REST range read/write.
"""

from __future__ import annotations

import csv
import io
from enum import StrEnum
from typing import Any

import requests
from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta, AtomicLevel, AtomicOption
from astronverse.actionlib.atomic import atomicMg

_WAIT_UNTIL_OPTIONS = [
    AtomicOption(label="页面加载完成 (load)", value="load"),
    AtomicOption(label="DOM 就绪 (domcontentloaded)", value="domcontentloaded"),
    AtomicOption(label="网络空闲 (networkidle)", value="networkidle"),
]

from astronverse.browser.core.cdp_backend import _DEFAULT_MANAGER

WPS_OPENAPI_BASE = "https://openapi.wps.cn"
DEFAULT_NAME_BOX_SELECTOR = '#name-box, input[data-testid="name-box"], .et-name-box input'
DEFAULT_SHEET_TAB_SELECTOR = '.sheet-tab-item, [data-testid="sheet-tab"], .et-sheet-tab'
DEFAULT_ADD_SHEET_SELECTOR = '.sheet-add-btn, [data-testid="add-sheet-btn"], .et-add-sheet'


class WpsOnlineMode(StrEnum):
    WEB = "web"
    AIRSCRIPT = "airscript"
    OPENAPI = "openapi"


def rows_to_tsv(values: list[list[Any]]) -> str:
    """Serialize a 2D table into clipboard-ready TSV text."""
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter="\t", lineterminator="\n")
    for row in values:
        writer.writerow(["" if cell is None else str(cell) for cell in row])
    return buf.getvalue().rstrip("\n")


def tsv_to_rows(tsv_text: str) -> list[list[str]]:
    """Parse clipboard TSV text returned by a web spreadsheet into a 2D list."""
    if not tsv_text:
        return []
    reader = csv.reader(io.StringIO(tsv_text), delimiter="\t")
    return [list(row) for row in reader]


def _check_json_response(resp: requests.Response, provider: str) -> dict[str, Any]:
    resp.raise_for_status()
    payload = resp.json()
    code = payload.get("code", payload.get("result", 0))
    if isinstance(code, int) and code != 0:
        msg = payload.get("msg") or payload.get("message") or payload.get("error") or "API error"
        raise RuntimeError(f"{provider} error (code={code}): {msg}")
    return payload


class WpsOnlineSheet:
    """Tri-mode WPS Online Spreadsheet / KDocs atomic operations."""

    # ------------------------------------------------------------------
    # Mode 1: Web Browser (Zero Enterprise Qualification, Canvas-safe TSV)
    # ------------------------------------------------------------------

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "session_id", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "sheet_url", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "wait_until",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.SELECT.value),
                options=_WAIT_UNTIL_OPTIONS,
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[
            atomicMg.param("opened_url", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_open_sheet(
        session_id: str,
        sheet_url: str,
        wait_until: str = "domcontentloaded",
    ) -> str:
        """Open a WPS Online / KDocs spreadsheet URL in a controlled CDP browser session."""
        sess = _DEFAULT_MANAGER.get(session_id)
        sess.page.goto(sheet_url, wait_until=wait_until)
        return str(getattr(sess.page, "url", sheet_url))

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "session_id", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "cell_range", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "name_box_selector",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[
            atomicMg.param("selected", types="Bool", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_select_range(
        session_id: str,
        cell_range: str,
        name_box_selector: str = DEFAULT_NAME_BOX_SELECTOR,
    ) -> bool:
        """Select a cell range (e.g. ``A1:C10``) through the spreadsheet Name Box."""
        sess = _DEFAULT_MANAGER.get(session_id)
        box = sess.page.locator(name_box_selector).first
        box.click()
        box.fill(cell_range.strip())
        box.press("Enter")
        return True

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "session_id", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "cell_range", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "name_box_selector",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[
            atomicMg.param("values", types="List", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_read_range(
        session_id: str,
        cell_range: str,
        name_box_selector: str = DEFAULT_NAME_BOX_SELECTOR,
    ) -> list[list[str]]:
        """Read a range from WPS Online Sheet via Name Box selection + TSV clipboard capture."""
        WpsOnlineSheet.web_select_range(
            session_id=session_id,
            cell_range=cell_range,
            name_box_selector=name_box_selector,
        )
        sess = _DEFAULT_MANAGER.get(session_id)
        read_js = """
        async () => {
          document.execCommand && document.execCommand('copy');
          if (navigator.clipboard && navigator.clipboard.readText) {
            return await navigator.clipboard.readText();
          }
          return window.__ASTRON_WPS_CLIPBOARD__ || '';
        }
        """
        raw_tsv = str(sess.page.evaluate(read_js) or "")
        return tsv_to_rows(raw_tsv)

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "session_id", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "cell_range", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "values", types="List", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "name_box_selector",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[
            atomicMg.param("written_rows", types="Int", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_write_range(
        session_id: str,
        cell_range: str,
        values: list[list[Any]],
        name_box_selector: str = DEFAULT_NAME_BOX_SELECTOR,
    ) -> int:
        """Write a 2D table to WPS Online Sheet via Name Box selection + TSV paste dispatch."""
        WpsOnlineSheet.web_select_range(
            session_id=session_id,
            cell_range=cell_range,
            name_box_selector=name_box_selector,
        )
        tsv_text = rows_to_tsv(values)
        sess = _DEFAULT_MANAGER.get(session_id)
        write_js = """
        async (tsv) => {
          window.__ASTRON_WPS_CLIPBOARD__ = tsv;
          if (navigator.clipboard && navigator.clipboard.writeText) {
            try { await navigator.clipboard.writeText(tsv); } catch (e) {}
          }
          const dt = typeof DataTransfer !== 'undefined' ? new DataTransfer() : null;
          if (dt) {
            dt.setData('text/plain', tsv);
            const ev = new ClipboardEvent('paste', {clipboardData: dt, bubbles: true, cancelable: true});
            (document.activeElement || document.body).dispatchEvent(ev);
          }
          return true;
        }
        """
        sess.page.evaluate(write_js, tsv_text)
        return len(values)

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "session_id", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "tab_selector",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[
            atomicMg.param("sheets", types="List", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_list_sheets(
        session_id: str,
        tab_selector: str = DEFAULT_SHEET_TAB_SELECTOR,
    ) -> list[str]:
        """List all visible worksheet tab names in WPS Online Sheet."""
        sess = _DEFAULT_MANAGER.get(session_id)
        list_js = """
        (sel) => Array.from(document.querySelectorAll(sel))
          .map(el => (el.innerText || el.textContent || '').trim())
          .filter(Boolean)
        """
        names = sess.page.evaluate(list_js, tab_selector)
        return [str(n) for n in (names or [])]

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "session_id", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "sheet_name", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "create_if_missing",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.SWITCH.value),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "tab_selector",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "add_button_selector",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def web_switch_sheet(
        session_id: str,
        sheet_name: str,
        create_if_missing: bool = False,
        tab_selector: str = DEFAULT_SHEET_TAB_SELECTOR,
        add_button_selector: str = DEFAULT_ADD_SHEET_SELECTOR,
    ) -> dict[str, Any]:
        """Activate a worksheet tab by name, optionally creating one when absent."""
        sess = _DEFAULT_MANAGER.get(session_id)
        existing = WpsOnlineSheet.web_list_sheets(session_id=session_id, tab_selector=tab_selector)
        if sheet_name in existing:
            sess.page.locator(f'{tab_selector}:has-text("{sheet_name}")').first.click()
            return {"sheet_name": sheet_name, "created": False, "activated": True}
        if not create_if_missing:
            raise LookupError(f"Worksheet tab '{sheet_name}' not found (available: {existing}).")
        sess.page.locator(add_button_selector).first.click()
        return {"sheet_name": sheet_name, "created": True, "activated": True}

    # ------------------------------------------------------------------
    # Mode 2: KDocs AirScript Webhook (Personal Free Account, Headless)
    # ------------------------------------------------------------------

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "webhook_url", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "airscript_token", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.DEFAULTPASSWORD.value)
            ),
            atomicMg.param(
                "argv",
                types="Dict",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def airscript_invoke(
        webhook_url: str,
        airscript_token: str,
        argv: dict[str, Any] | None = None,
        timeout: int = 30,
    ) -> dict[str, Any]:
        """Invoke a KDocs AirScript webhook with ``Context.argv`` payload (no enterprise license needed)."""
        headers = {
            "Content-Type": "application/json",
            "AirScript-Token": airscript_token,
        }
        body = {"Context": {"argv": dict(argv or {})}}
        resp = requests.post(webhook_url, headers=headers, json=body, timeout=timeout)
        payload = _check_json_response(resp, "KDocs AirScript")
        data = payload.get("data")
        if isinstance(data, dict) and "result" in data:
            return {"ok": True, "result": data["result"], "raw": payload}
        return {"ok": True, "result": data if data is not None else payload, "raw": payload}

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "webhook_url", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "airscript_token", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.DEFAULTPASSWORD.value)
            ),
            atomicMg.param(
                "sheet_name", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "cell_range", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
        ],
        outputList=[
            atomicMg.param("values", types="List", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def airscript_read_range(
        webhook_url: str,
        airscript_token: str,
        sheet_name: str,
        cell_range: str,
        timeout: int = 30,
    ) -> list[list[Any]]:
        """Read a range via a KDocs AirScript webhook (action='read_range')."""
        res = WpsOnlineSheet.airscript_invoke(
            webhook_url=webhook_url,
            airscript_token=airscript_token,
            argv={"action": "read_range", "sheet_name": sheet_name, "range": cell_range},
            timeout=timeout,
        )
        inner = res.get("result")
        if isinstance(inner, dict) and "values" in inner:
            return list(inner["values"])
        return list(inner) if isinstance(inner, list) else []

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "webhook_url", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "airscript_token", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.DEFAULTPASSWORD.value)
            ),
            atomicMg.param(
                "sheet_name", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "cell_range", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "values", types="List", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def airscript_write_range(
        webhook_url: str,
        airscript_token: str,
        sheet_name: str,
        cell_range: str,
        values: list[list[Any]],
        timeout: int = 30,
    ) -> dict[str, Any]:
        """Write a 2D array via a KDocs AirScript webhook (action='write_range')."""
        return WpsOnlineSheet.airscript_invoke(
            webhook_url=webhook_url,
            airscript_token=airscript_token,
            argv={
                "action": "write_range",
                "sheet_name": sheet_name,
                "range": cell_range,
                "values": values,
            },
            timeout=timeout,
        )

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "webhook_url", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "airscript_token", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.DEFAULTPASSWORD.value)
            ),
            atomicMg.param(
                "sheet_name", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "rows", types="List", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def airscript_append_rows(
        webhook_url: str,
        airscript_token: str,
        sheet_name: str,
        rows: list[list[Any]],
        timeout: int = 30,
    ) -> dict[str, Any]:
        """Append rows to the bottom of a worksheet via a KDocs AirScript webhook."""
        return WpsOnlineSheet.airscript_invoke(
            webhook_url=webhook_url,
            airscript_token=airscript_token,
            argv={"action": "append_rows", "sheet_name": sheet_name, "rows": rows},
            timeout=timeout,
        )

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "webhook_url", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "airscript_token", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.DEFAULTPASSWORD.value)
            ),
            atomicMg.param(
                "sheet_name", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "row_index", types="Int", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "rows", types="List", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def airscript_insert_rows(
        webhook_url: str,
        airscript_token: str,
        sheet_name: str,
        row_index: int,
        rows: list[list[Any]],
        timeout: int = 30,
    ) -> dict[str, Any]:
        """Insert one or more rows at 1-based ``row_index`` via KDocs AirScript."""
        return WpsOnlineSheet.airscript_invoke(
            webhook_url=webhook_url,
            airscript_token=airscript_token,
            argv={
                "action": "insert_rows",
                "sheet_name": sheet_name,
                "row_index": int(row_index),
                "rows": rows,
            },
            timeout=timeout,
        )

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "webhook_url", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "airscript_token", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.DEFAULTPASSWORD.value)
            ),
            atomicMg.param(
                "sheet_name", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "start_row", types="Int", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "count",
                types="Int",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def airscript_delete_rows(
        webhook_url: str,
        airscript_token: str,
        sheet_name: str,
        start_row: int,
        count: int = 1,
        timeout: int = 30,
    ) -> dict[str, Any]:
        """Delete ``count`` rows starting at 1-based ``start_row`` via KDocs AirScript."""
        return WpsOnlineSheet.airscript_invoke(
            webhook_url=webhook_url,
            airscript_token=airscript_token,
            argv={
                "action": "delete_rows",
                "sheet_name": sheet_name,
                "start_row": int(start_row),
                "count": max(1, int(count)),
            },
            timeout=timeout,
        )

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "webhook_url", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "airscript_token", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.DEFAULTPASSWORD.value)
            ),
            atomicMg.param(
                "sheet_name", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "cell_range", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def airscript_clear_range(
        webhook_url: str,
        airscript_token: str,
        sheet_name: str,
        cell_range: str,
        timeout: int = 30,
    ) -> dict[str, Any]:
        """Clear contents of a cell range via KDocs AirScript."""
        return WpsOnlineSheet.airscript_invoke(
            webhook_url=webhook_url,
            airscript_token=airscript_token,
            argv={"action": "clear_range", "sheet_name": sheet_name, "range": cell_range},
            timeout=timeout,
        )

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "webhook_url", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "airscript_token", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.DEFAULTPASSWORD.value)
            ),
            atomicMg.param(
                "sheet_name", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "find_text", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "replace_text",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
        ],
        outputList=[
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def airscript_find_replace(
        webhook_url: str,
        airscript_token: str,
        sheet_name: str,
        find_text: str,
        replace_text: str,
        timeout: int = 30,
    ) -> dict[str, Any]:
        """Find and replace text inside a worksheet via KDocs AirScript."""
        return WpsOnlineSheet.airscript_invoke(
            webhook_url=webhook_url,
            airscript_token=airscript_token,
            argv={
                "action": "find_replace",
                "sheet_name": sheet_name,
                "find_text": find_text,
                "replace_text": replace_text,
            },
            timeout=timeout,
        )

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "webhook_url", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "airscript_token", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.DEFAULTPASSWORD.value)
            ),
        ],
        outputList=[
            atomicMg.param("sheets", types="List", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def airscript_list_sheets(
        webhook_url: str,
        airscript_token: str,
        timeout: int = 30,
    ) -> list[str]:
        """List all worksheet names in a KDocs workbook via AirScript."""
        res = WpsOnlineSheet.airscript_invoke(
            webhook_url=webhook_url,
            airscript_token=airscript_token,
            argv={"action": "list_sheets"},
            timeout=timeout,
        )
        inner = res.get("result")
        if isinstance(inner, dict) and "sheets" in inner:
            return [str(s) for s in inner["sheets"]]
        return [str(s) for s in inner] if isinstance(inner, list) else []

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[],
        outputList=[
            atomicMg.param("script", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def generate_airscript_template() -> str:
        """Return a ready-to-paste KDocs AirScript router supporting all AstronRPA actions."""
        return (
            "// AstronRPA KDocs AirScript Bridge (paste into KDocs AirScript editor)\n"
            "const argv = Context.argv || {};\n"
            "const action = argv.action || '';\n"
            "if (action === 'list_sheets') {\n"
            "  const names = [];\n"
            "  for (let i = 1; i <= Application.Sheets.Count; i++) {\n"
            "    names.push(Application.Sheets.Item(i).Name);\n"
            "  }\n"
            "  return { sheets: names };\n"
            "}\n"
            "const sheet = argv.sheet_name ? Application.Sheets.Item(argv.sheet_name) : Application.ActiveSheet;\n"
            "if (action === 'read_range') {\n"
            "  return { values: sheet.Range(argv.range).Value2 || [] };\n"
            "}\n"
            "if (action === 'write_range') {\n"
            "  sheet.Range(argv.range).Value2 = argv.values;\n"
            "  return { updated: true };\n"
            "}\n"
            "if (action === 'append_rows') {\n"
            "  const startRow = sheet.UsedRange.Rows.Count + 1;\n"
            "  const rows = argv.rows || [];\n"
            "  if (rows.length > 0) {\n"
            "    const cols = rows[0].length;\n"
            "    sheet.Range(sheet.Cells(startRow, 1), sheet.Cells(startRow + rows.length - 1, cols)).Value2 = rows;\n"
            "  }\n"
            "  return { appended: rows.length, start_row: startRow };\n"
            "}\n"
            "if (action === 'insert_rows') {\n"
            "  const idx = argv.row_index || 1;\n"
            "  const rows = argv.rows || [];\n"
            "  for (let i = 0; i < rows.length; i++) { sheet.Rows(idx).Insert(); }\n"
            "  if (rows.length > 0) {\n"
            "    const cols = rows[0].length;\n"
            "    sheet.Range(sheet.Cells(idx, 1), sheet.Cells(idx + rows.length - 1, cols)).Value2 = rows;\n"
            "  }\n"
            "  return { inserted: rows.length, row_index: idx };\n"
            "}\n"
            "if (action === 'delete_rows') {\n"
            "  const start = argv.start_row || 1;\n"
            "  const cnt = argv.count || 1;\n"
            "  sheet.Range(`${start}:${start + cnt - 1}`).Delete();\n"
            "  return { deleted: cnt, start_row: start };\n"
            "}\n"
            "if (action === 'clear_range') {\n"
            "  sheet.Range(argv.range).ClearContents();\n"
            "  return { cleared: argv.range };\n"
            "}\n"
            "if (action === 'find_replace') {\n"
            "  sheet.UsedRange.Replace(argv.find_text, argv.replace_text);\n"
            "  return { replaced: true };\n"
            "}\n"
            "return { error: 'Unknown action: ' + action };\n"
        )

    # ------------------------------------------------------------------
    # Mode 3: Enterprise WPS Open Platform REST API
    # ------------------------------------------------------------------

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "access_token", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.DEFAULTPASSWORD.value)
            ),
            atomicMg.param(
                "file_id", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "sheet_id", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "cell_range", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "base_url",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[
            atomicMg.param("values", types="List", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def openapi_read_range(
        access_token: str,
        file_id: str,
        sheet_id: str,
        cell_range: str,
        base_url: str = WPS_OPENAPI_BASE,
        timeout: int = 20,
    ) -> list[list[Any]]:
        """Read a range through WPS Enterprise OpenAPI."""
        url = f"{base_url.rstrip('/')}/v7/sheets/{file_id}/worksheets/{sheet_id}/ranges/{cell_range}"
        resp = requests.get(url, headers={"Authorization": f"Bearer {access_token}"}, timeout=timeout)
        data = _check_json_response(resp, "WPS OpenAPI").get("data", {})
        return list(data.get("values", []))

    @staticmethod
    @atomicMg.atomic(
        "WpsOnlineSheet",
        inputList=[
            atomicMg.param(
                "access_token", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.DEFAULTPASSWORD.value)
            ),
            atomicMg.param(
                "file_id", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "sheet_id", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "cell_range", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "values", types="List", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "base_url",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[
            atomicMg.param("update_result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def openapi_write_range(
        access_token: str,
        file_id: str,
        sheet_id: str,
        cell_range: str,
        values: list[list[Any]],
        base_url: str = WPS_OPENAPI_BASE,
        timeout: int = 20,
    ) -> dict[str, Any]:
        """Write a 2D array through WPS Enterprise OpenAPI."""
        url = f"{base_url.rstrip('/')}/v7/sheets/{file_id}/worksheets/{sheet_id}/ranges/{cell_range}"
        resp = requests.put(
            url,
            headers={"Authorization": f"Bearer {access_token}"},
            json={"values": values},
            timeout=timeout,
        )
        return dict(_check_json_response(resp, "WPS OpenAPI").get("data", {}))
