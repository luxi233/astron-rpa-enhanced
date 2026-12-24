"""Cloud spreadsheet connectors for Google Sheets API v4 and Tencent Docs OpenAPI."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

import requests
from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta, AtomicLevel, AtomicOption
from astronverse.actionlib.atomic import atomicMg

_GOOGLE_VALUE_INPUT_OPTIONS = [
    AtomicOption(label="按用户输入解析（支持公式/日期）", value="USER_ENTERED"),
    AtomicOption(label="原始纯文本 (RAW)", value="RAW"),
]


GOOGLE_SHEETS_BASE = "https://sheets.googleapis.com/v4/spreadsheets"
TENCENT_DOCS_BASE = "https://docs.qq.com/openapi"

_GOOGLE_ID_RE = re.compile(r"/spreadsheets/d/([a-zA-Z0-9-_]+)")
_TENCENT_ID_RE = re.compile(r"/sheet/([a-zA-Z0-9-_]+)")


def extract_google_spreadsheet_id(spreadsheet_id_or_url: str) -> str:
    """Accept either a raw Google Spreadsheet ID or a full docs.google.com URL."""
    raw = spreadsheet_id_or_url.strip()
    match = _GOOGLE_ID_RE.search(raw)
    return match.group(1) if match else raw


def extract_tencent_file_id(file_id_or_url: str) -> str:
    """Accept either a raw Tencent Docs file ID or a full docs.qq.com/sheet/... URL."""
    raw = file_id_or_url.strip()
    match = _TENCENT_ID_RE.search(raw)
    return match.group(1) if match else raw


def _check_response(resp: requests.Response, provider: str) -> dict[str, Any]:
    resp.raise_for_status()
    payload = resp.json()
    ret = payload.get("ret")
    if isinstance(ret, int) and ret != 0:
        msg = payload.get("msg") or payload.get("message") or "API error"
        raise RuntimeError(f"{provider} error (ret={ret}): {msg}")
    return payload


class CloudSheet:
    """Google Sheets API v4 and Tencent Docs OpenAPI atomic operations."""

    # ------------------------------------------------------------------
    # Google Sheets API v4
    # ------------------------------------------------------------------

    @staticmethod
    @atomicMg.atomic(
        "CloudSheet",
        inputList=[
            atomicMg.param(
                "access_token", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.DEFAULTPASSWORD.value)
            ),
            atomicMg.param(
                "spreadsheet_id_or_url",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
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
    def google_read_range(
        access_token: str,
        spreadsheet_id_or_url: str,
        cell_range: str,
        base_url: str = GOOGLE_SHEETS_BASE,
        timeout: int = 20,
    ) -> list[list[Any]]:
        """Read an A1 range from Google Sheets API v4."""
        sid = extract_google_spreadsheet_id(spreadsheet_id_or_url)
        encoded_range = quote(cell_range, safe="!:,'")
        url = f"{base_url.rstrip('/')}/{sid}/values/{encoded_range}"
        resp = requests.get(url, headers={"Authorization": f"Bearer {access_token}"}, timeout=timeout)
        data = _check_response(resp, "Google Sheets")
        return list(data.get("values", []))

    @staticmethod
    @atomicMg.atomic(
        "CloudSheet",
        inputList=[
            atomicMg.param(
                "access_token", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.DEFAULTPASSWORD.value)
            ),
            atomicMg.param(
                "spreadsheet_id_or_url",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "cell_range", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "values", types="List", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "value_input_option",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.SELECT.value),
                options=_GOOGLE_VALUE_INPUT_OPTIONS,
                level=AtomicLevel.ADVANCED.value,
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
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def google_write_range(
        access_token: str,
        spreadsheet_id_or_url: str,
        cell_range: str,
        values: list[list[Any]],
        value_input_option: str = "USER_ENTERED",
        base_url: str = GOOGLE_SHEETS_BASE,
        timeout: int = 20,
    ) -> dict[str, Any]:
        """Write a 2D array to an A1 range via Google Sheets API v4."""
        sid = extract_google_spreadsheet_id(spreadsheet_id_or_url)
        encoded_range = quote(cell_range, safe="!:,'")
        url = f"{base_url.rstrip('/')}/{sid}/values/{encoded_range}"
        resp = requests.put(
            url,
            headers={"Authorization": f"Bearer {access_token}"},
            params={"valueInputOption": value_input_option},
            json={"range": cell_range, "majorDimension": "ROWS", "values": values},
            timeout=timeout,
        )
        return _check_response(resp, "Google Sheets")

    @staticmethod
    @atomicMg.atomic(
        "CloudSheet",
        inputList=[
            atomicMg.param(
                "access_token", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.DEFAULTPASSWORD.value)
            ),
            atomicMg.param(
                "spreadsheet_id_or_url",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "cell_range", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "rows", types="List", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "value_input_option",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.SELECT.value),
                options=_GOOGLE_VALUE_INPUT_OPTIONS,
                level=AtomicLevel.ADVANCED.value,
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
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def google_append_rows(
        access_token: str,
        spreadsheet_id_or_url: str,
        cell_range: str,
        rows: list[list[Any]],
        value_input_option: str = "USER_ENTERED",
        base_url: str = GOOGLE_SHEETS_BASE,
        timeout: int = 20,
    ) -> dict[str, Any]:
        """Append rows to a Google Sheets table."""
        sid = extract_google_spreadsheet_id(spreadsheet_id_or_url)
        encoded_range = quote(cell_range, safe="!:,'")
        url = f"{base_url.rstrip('/')}/{sid}/values/{encoded_range}:append"
        resp = requests.post(
            url,
            headers={"Authorization": f"Bearer {access_token}"},
            params={"valueInputOption": value_input_option, "insertDataOption": "INSERT_ROWS"},
            json={"values": rows},
            timeout=timeout,
        )
        return _check_response(resp, "Google Sheets")

    @staticmethod
    @atomicMg.atomic(
        "CloudSheet",
        inputList=[
            atomicMg.param(
                "access_token", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.DEFAULTPASSWORD.value)
            ),
            atomicMg.param(
                "spreadsheet_id_or_url",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "ranges", types="List", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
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
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def google_batch_clear(
        access_token: str,
        spreadsheet_id_or_url: str,
        ranges: list[str],
        base_url: str = GOOGLE_SHEETS_BASE,
        timeout: int = 20,
    ) -> dict[str, Any]:
        """Batch clear one or more A1 ranges in Google Sheets."""
        sid = extract_google_spreadsheet_id(spreadsheet_id_or_url)
        url = f"{base_url.rstrip('/')}/{sid}/values:batchClear"
        resp = requests.post(
            url,
            headers={"Authorization": f"Bearer {access_token}"},
            json={"ranges": list(ranges)},
            timeout=timeout,
        )
        return _check_response(resp, "Google Sheets")

    @staticmethod
    @atomicMg.atomic(
        "CloudSheet",
        inputList=[
            atomicMg.param(
                "access_token", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.DEFAULTPASSWORD.value)
            ),
            atomicMg.param(
                "spreadsheet_id_or_url",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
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
            atomicMg.param("sheets", types="List", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def google_list_sheets(
        access_token: str,
        spreadsheet_id_or_url: str,
        base_url: str = GOOGLE_SHEETS_BASE,
        timeout: int = 20,
    ) -> list[dict[str, Any]]:
        """List all worksheets (title, sheetId, rowCount, columnCount) in a Google Spreadsheet."""
        sid = extract_google_spreadsheet_id(spreadsheet_id_or_url)
        url = f"{base_url.rstrip('/')}/{sid}"
        resp = requests.get(
            url,
            headers={"Authorization": f"Bearer {access_token}"},
            params={"fields": "sheets.properties"},
            timeout=timeout,
        )
        data = _check_response(resp, "Google Sheets")
        sheets: list[dict[str, Any]] = []
        for item in data.get("sheets", []):
            props = item.get("properties", {})
            grid = props.get("gridProperties", {})
            sheets.append(
                {
                    "sheet_id": props.get("sheetId"),
                    "title": props.get("title", ""),
                    "row_count": grid.get("rowCount", 0),
                    "column_count": grid.get("columnCount", 0),
                }
            )
        return sheets

    # ------------------------------------------------------------------
    # Tencent Docs OpenAPI (腾讯文档在线表格)
    # ------------------------------------------------------------------

    @staticmethod
    @atomicMg.atomic(
        "CloudSheet",
        inputList=[
            atomicMg.param(
                "access_token", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.DEFAULTPASSWORD.value)
            ),
            atomicMg.param(
                "client_id", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "open_id", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "file_id_or_url",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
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
    def tencent_read_range(
        access_token: str,
        client_id: str,
        open_id: str,
        file_id_or_url: str,
        sheet_id: str,
        cell_range: str,
        base_url: str = TENCENT_DOCS_BASE,
        timeout: int = 20,
    ) -> list[list[Any]]:
        """Read a range from a Tencent Docs online spreadsheet."""
        fid = extract_tencent_file_id(file_id_or_url)
        url = (
            f"{base_url.rstrip('/')}/sheet/v2/spreadsheets/{fid}/values/{quote(f'{sheet_id}!{cell_range}', safe='!:,')}"
        )
        headers = {
            "Access-Token": access_token,
            "Client-Id": client_id,
            "Open-Id": open_id,
        }
        resp = requests.get(url, headers=headers, timeout=timeout)
        data = _check_response(resp, "Tencent Docs").get("data", {})
        return list(data.get("values", []))

    @staticmethod
    @atomicMg.atomic(
        "CloudSheet",
        inputList=[
            atomicMg.param(
                "access_token", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.DEFAULTPASSWORD.value)
            ),
            atomicMg.param(
                "client_id", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "open_id", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "file_id_or_url",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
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
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def tencent_write_range(
        access_token: str,
        client_id: str,
        open_id: str,
        file_id_or_url: str,
        sheet_id: str,
        cell_range: str,
        values: list[list[Any]],
        base_url: str = TENCENT_DOCS_BASE,
        timeout: int = 20,
    ) -> dict[str, Any]:
        """Write a 2D array to a Tencent Docs online spreadsheet."""
        fid = extract_tencent_file_id(file_id_or_url)
        url = (
            f"{base_url.rstrip('/')}/sheet/v2/spreadsheets/{fid}/values/{quote(f'{sheet_id}!{cell_range}', safe='!:,')}"
        )
        headers = {
            "Access-Token": access_token,
            "Client-Id": client_id,
            "Open-Id": open_id,
        }
        resp = requests.put(url, headers=headers, json={"values": values}, timeout=timeout)
        return dict(_check_response(resp, "Tencent Docs").get("data", {}))

    @staticmethod
    @atomicMg.atomic(
        "CloudSheet",
        inputList=[
            atomicMg.param(
                "access_token", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.DEFAULTPASSWORD.value)
            ),
            atomicMg.param(
                "client_id", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "open_id", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "file_id_or_url",
                types="Str",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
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
            atomicMg.param("sheets", types="List", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def tencent_list_sheets(
        access_token: str,
        client_id: str,
        open_id: str,
        file_id_or_url: str,
        base_url: str = TENCENT_DOCS_BASE,
        timeout: int = 20,
    ) -> list[dict[str, Any]]:
        """List worksheets in a Tencent Docs online spreadsheet."""
        fid = extract_tencent_file_id(file_id_or_url)
        url = f"{base_url.rstrip('/')}/sheet/v2/spreadsheets/{fid}"
        headers = {
            "Access-Token": access_token,
            "Client-Id": client_id,
            "Open-Id": open_id,
        }
        resp = requests.get(url, headers=headers, timeout=timeout)
        data = _check_response(resp, "Tencent Docs").get("data", {})
        return list(data.get("sheets", []))
