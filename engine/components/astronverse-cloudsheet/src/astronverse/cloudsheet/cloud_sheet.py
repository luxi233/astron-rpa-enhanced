"""Cloud spreadsheet connectors for Google Sheets API v4 and Tencent Docs OpenAPI."""

from __future__ import annotations

import json
import os
import re
import time
from typing import Any
from urllib.parse import quote

import requests
from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta, AtomicLevel, AtomicOption
from astronverse.actionlib.atomic import atomicMg

_GOOGLE_VALUE_INPUT_OPTIONS = [
    AtomicOption(label="按用户输入解析（支持公式/日期）", value="USER_ENTERED"),
    AtomicOption(label="原始纯文本 (RAW)", value="RAW"),
]

_GOOGLE_AUTH_MODE_OPTIONS = [
    AtomicOption(label="OAuth 刷新令牌 (refresh_token)", value="oauth_refresh"),
    AtomicOption(label="服务账号 JSON (Service Account)", value="service_account"),
    AtomicOption(label="直接访问令牌 (Access Token)", value="access_token"),
]


GOOGLE_SHEETS_BASE = "https://sheets.googleapis.com/v4/spreadsheets"
GOOGLE_OAUTH_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_SHEETS_SCOPE = "https://www.googleapis.com/auth/spreadsheets"
TENCENT_DOCS_BASE = "https://docs.qq.com/openapi"

_GOOGLE_ID_RE = re.compile(r"/spreadsheets/d/([a-zA-Z0-9-_]+)")
_TENCENT_ID_RE = re.compile(r"/sheet/([a-zA-Z0-9-_]+)")


def extract_google_spreadsheet_id(spreadsheet_id_or_url: str) -> str:
    """Accept either a raw Google Spreadsheet ID or a full docs.google.com URL."""
    raw = str(spreadsheet_id_or_url or "").strip()
    match = _GOOGLE_ID_RE.search(raw)
    return match.group(1) if match else raw


def extract_tencent_file_id(file_id_or_url: str) -> str:
    """Accept either a raw Tencent Docs file ID or a full docs.qq.com/sheet/... URL."""
    raw = str(file_id_or_url or "").strip()
    match = _TENCENT_ID_RE.search(raw)
    return match.group(1) if match else raw


def _load_json_or_path(json_or_path: Any) -> dict[str, Any]:
    """Load a JSON dict from a dict, a file path, or a raw JSON string."""
    if not json_or_path:
        return {}
    if isinstance(json_or_path, dict):
        return dict(json_or_path)
    raw = str(json_or_path).strip()
    if not raw:
        return {}
    if os.path.isfile(raw):
        with open(raw, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            raise ValueError("Credentials JSON file must contain a JSON object")
        return data
    if raw.startswith("{"):
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("Credentials JSON string must be a JSON object")
        return data
    raise FileNotFoundError(f"Credentials JSON file not found: {raw}")


def _resolve_google_auth(
    access_token_or_client: Any,
    spreadsheet_id_or_url: str = "",
    base_url: str = GOOGLE_SHEETS_BASE,
) -> tuple[str, str, str]:
    """Resolve (bearer_token, spreadsheet_id, base_url) from either a raw token or a client/credentials dict."""
    token = ""
    bound_sid = ""
    resolved_base = base_url or GOOGLE_SHEETS_BASE

    if isinstance(access_token_or_client, dict):
        token = str(access_token_or_client.get("access_token") or "").strip()
        bound_sid = str(access_token_or_client.get("spreadsheet_id") or "").strip()
        if (not base_url or base_url == GOOGLE_SHEETS_BASE) and access_token_or_client.get("base_url"):
            resolved_base = str(access_token_or_client["base_url"]).strip()
    else:
        token = str(access_token_or_client or "").strip()

    if not token:
        raise ValueError("Google Sheets access_token is required (pass a Bearer token or client/credentials dict)")

    sid = extract_google_spreadsheet_id(spreadsheet_id_or_url) if spreadsheet_id_or_url else bound_sid
    if not sid:
        raise ValueError("Google Spreadsheet ID or URL is required")

    return token, sid, resolved_base.rstrip("/")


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
                "auth_mode",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.SELECT.value),
                options=_GOOGLE_AUTH_MODE_OPTIONS,
            ),
            atomicMg.param(
                "credentials_json_or_path",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "client_id",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "client_secret",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.DEFAULTPASSWORD.value),
            ),
            atomicMg.param(
                "refresh_token",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.DEFAULTPASSWORD.value),
            ),
            atomicMg.param(
                "access_token",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.DEFAULTPASSWORD.value),
            ),
            atomicMg.param(
                "scopes",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "token_url",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[
            atomicMg.param("credentials", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def google_get_credentials(
        auth_mode: str = "oauth_refresh",
        credentials_json_or_path: Any = "",
        client_id: str = "",
        client_secret: str = "",
        refresh_token: str = "",
        access_token: str = "",
        scopes: str = GOOGLE_SHEETS_SCOPE,
        token_url: str = GOOGLE_OAUTH_TOKEN_URL,
        timeout: int = 20,
    ) -> dict[str, Any]:
        """Obtain a Google Sheets API access token via OAuth refresh, Service Account JSON, or direct token."""
        mode = (auth_mode or "oauth_refresh").strip().lower()
        cred_info = _load_json_or_path(credentials_json_or_path)
        scope_list = [s.strip() for s in str(scopes or GOOGLE_SHEETS_SCOPE).split(",") if s.strip()]
        if not scope_list:
            scope_list = [GOOGLE_SHEETS_SCOPE]

        if mode == "access_token":
            token = str(access_token or cred_info.get("access_token") or "").strip()
            if not token:
                raise ValueError("access_token is required when auth_mode='access_token'")
            return {
                "access_token": token,
                "token_type": "Bearer",
                "expires_in": int(cred_info.get("expires_in", 3600) or 3600),
                "expires_at": int(time.time()) + int(cred_info.get("expires_in", 3600) or 3600),
                "auth_mode": "access_token",
                "scopes": scope_list,
                "client_email": str(cred_info.get("client_email") or ""),
            }

        if mode == "oauth_refresh":
            oauth_block = cred_info.get("installed") or cred_info.get("web") or cred_info
            cid = str(client_id or oauth_block.get("client_id") or "").strip()
            csec = str(client_secret or oauth_block.get("client_secret") or "").strip()
            rtok = str(refresh_token or cred_info.get("refresh_token") or oauth_block.get("refresh_token") or "").strip()
            turl = str(token_url or oauth_block.get("token_uri") or GOOGLE_OAUTH_TOKEN_URL).strip()
            if not (cid and csec and rtok):
                raise ValueError("client_id, client_secret, and refresh_token are required for oauth_refresh")
            resp = requests.post(
                turl,
                data={
                    "client_id": cid,
                    "client_secret": csec,
                    "refresh_token": rtok,
                    "grant_type": "refresh_token",
                },
                timeout=timeout,
            )
            data = _check_response(resp, "Google OAuth")
            token = str(data.get("access_token") or "").strip()
            if not token:
                raise RuntimeError("Google OAuth response did not include access_token")
            expires_in = int(data.get("expires_in", 3600) or 3600)
            return {
                "access_token": token,
                "token_type": str(data.get("token_type") or "Bearer"),
                "expires_in": expires_in,
                "expires_at": int(time.time()) + expires_in,
                "auth_mode": "oauth_refresh",
                "scopes": str(data.get("scope") or " ".join(scope_list)).split(),
                "client_email": "",
            }

        if mode == "service_account":
            if not cred_info:
                raise ValueError("credentials_json_or_path is required for service_account auth_mode")
            client_email = str(cred_info.get("client_email") or "").strip()
            private_key = str(cred_info.get("private_key") or "").strip()
            turl = str(cred_info.get("token_uri") or token_url or GOOGLE_OAUTH_TOKEN_URL).strip()
            if not (client_email and private_key):
                raise ValueError("Service account JSON must include client_email and private_key")

            try:
                from google.auth.transport.requests import Request as GoogleAuthRequest
                from google.oauth2 import service_account as google_sa

                creds = google_sa.Credentials.from_service_account_info(cred_info, scopes=scope_list)
                creds.refresh(GoogleAuthRequest())
                expiry_ts = int(creds.expiry.timestamp()) if getattr(creds, "expiry", None) else int(time.time()) + 3600
                return {
                    "access_token": str(creds.token),
                    "token_type": "Bearer",
                    "expires_in": max(0, expiry_ts - int(time.time())),
                    "expires_at": expiry_ts,
                    "auth_mode": "service_account",
                    "scopes": scope_list,
                    "client_email": client_email,
                }
            except ImportError:
                pass

            try:
                import jwt as pyjwt
            except ImportError as exc:
                raise RuntimeError(
                    "Service account authentication requires 'google-auth' or 'PyJWT[crypto]' to be installed"
                ) from exc

            now = int(time.time())
            assertion = pyjwt.encode(
                {
                    "iss": client_email,
                    "scope": " ".join(scope_list),
                    "aud": turl,
                    "iat": now,
                    "exp": now + 3600,
                },
                private_key,
                algorithm="RS256",
            )
            resp = requests.post(
                turl,
                data={
                    "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                    "assertion": assertion,
                },
                timeout=timeout,
            )
            data = _check_response(resp, "Google Service Account OAuth")
            token = str(data.get("access_token") or "").strip()
            if not token:
                raise RuntimeError("Google Service Account token exchange did not return access_token")
            expires_in = int(data.get("expires_in", 3600) or 3600)
            return {
                "access_token": token,
                "token_type": str(data.get("token_type") or "Bearer"),
                "expires_in": expires_in,
                "expires_at": int(time.time()) + expires_in,
                "auth_mode": "service_account",
                "scopes": scope_list,
                "client_email": client_email,
            }

        raise ValueError(f"Unsupported Google auth_mode: {auth_mode}")

    @staticmethod
    @atomicMg.atomic(
        "CloudSheet",
        inputList=[
            atomicMg.param(
                "credentials_or_token",
                types="Any",
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "spreadsheet_id_or_url",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "verify",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.SWITCH.value),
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
            atomicMg.param("client", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def google_get_client(
        credentials_or_token: Any,
        spreadsheet_id_or_url: str = "",
        verify: bool = False,
        base_url: str = GOOGLE_SHEETS_BASE,
        timeout: int = 20,
    ) -> dict[str, Any]:
        """Create a reusable Google Sheets API client handle from credentials or a Bearer token."""
        if isinstance(credentials_or_token, dict):
            token = str(credentials_or_token.get("access_token") or "").strip()
            auth_mode = str(credentials_or_token.get("auth_mode") or "credentials")
            bound_sid = str(credentials_or_token.get("spreadsheet_id") or "").strip()
        else:
            token = str(credentials_or_token or "").strip()
            auth_mode = "access_token"
            bound_sid = ""

        if not token:
            raise ValueError("credentials_or_token must contain a valid access_token")

        sid = extract_google_spreadsheet_id(spreadsheet_id_or_url) if spreadsheet_id_or_url else bound_sid
        resolved_base = (base_url or GOOGLE_SHEETS_BASE).rstrip("/")
        client: dict[str, Any] = {
            "provider": "google_sheets",
            "access_token": token,
            "spreadsheet_id": sid,
            "base_url": resolved_base,
            "auth_mode": auth_mode,
            "verified": False,
            "title": "",
            "sheets": [],
        }

        if verify:
            if not sid:
                raise ValueError("spreadsheet_id_or_url is required when verify=True")
            url = f"{resolved_base}/{sid}"
            resp = requests.get(
                url,
                headers={"Authorization": f"Bearer {token}"},
                params={"fields": "properties.title,sheets.properties"},
                timeout=timeout,
            )
            data = _check_response(resp, "Google Sheets")
            client["verified"] = True
            client["title"] = str((data.get("properties") or {}).get("title") or "")
            client["sheets"] = [
                {
                    "sheet_id": (item.get("properties") or {}).get("sheetId"),
                    "title": (item.get("properties") or {}).get("title", ""),
                }
                for item in data.get("sheets", [])
            ]

        return client

    @staticmethod
    @atomicMg.atomic(
        "CloudSheet",
        inputList=[
            atomicMg.param(
                "access_token", types="Any", formType=AtomicFormTypeMeta(type=AtomicFormType.DEFAULTPASSWORD.value)
            ),
            atomicMg.param(
                "spreadsheet_id_or_url",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "sheet_name",
                types="Str",
                required=False,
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
            atomicMg.param("dimensions", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def google_get_used_dimensions(
        access_token: Any,
        spreadsheet_id_or_url: str = "",
        sheet_name: str = "",
        base_url: str = GOOGLE_SHEETS_BASE,
        timeout: int = 20,
    ) -> dict[str, Any]:
        """Return used row count, used column count, and non-empty cell count of a Google Sheets worksheet."""
        token, sid, resolved_base = _resolve_google_auth(access_token, spreadsheet_id_or_url, base_url)
        target_sheet = str(sheet_name or "").strip()
        if not target_sheet:
            sheets = CloudSheet.google_list_sheets(token, sid, base_url=resolved_base, timeout=timeout)
            if not sheets:
                return {"sheet_name": "", "used_rows": 0, "used_cols": 0, "non_empty_cells": 0}
            target_sheet = str(sheets[0].get("title") or "")

        encoded_range = quote(target_sheet, safe="!:,'")
        url = f"{resolved_base}/{sid}/values/{encoded_range}"
        resp = requests.get(url, headers={"Authorization": f"Bearer {token}"}, timeout=timeout)
        data = _check_response(resp, "Google Sheets")
        rows = list(data.get("values", []))

        used_rows = 0
        used_cols = 0
        non_empty_cells = 0
        for r_idx, row in enumerate(rows, start=1):
            row_has_value = False
            for c_idx, cell in enumerate(row, start=1):
                if cell is not None and str(cell) != "":
                    row_has_value = True
                    non_empty_cells += 1
                    if c_idx > used_cols:
                        used_cols = c_idx
            if row_has_value:
                used_rows = r_idx

        return {
            "sheet_name": target_sheet,
            "used_rows": used_rows,
            "used_cols": used_cols,
            "non_empty_cells": non_empty_cells,
        }

    @staticmethod
    @atomicMg.atomic(
        "CloudSheet",
        inputList=[
            atomicMg.param(
                "access_token", types="Any", formType=AtomicFormTypeMeta(type=AtomicFormType.DEFAULTPASSWORD.value)
            ),
            atomicMg.param(
                "spreadsheet_id_or_url",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "title", types="Str", formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value)
            ),
            atomicMg.param(
                "row_count",
                types="Int",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "column_count",
                types="Int",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "index",
                types="Int",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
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
            atomicMg.param("sheet", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def google_add_sheet(
        access_token: Any,
        spreadsheet_id_or_url: str = "",
        title: str = "",
        row_count: int = 1000,
        column_count: int = 26,
        index: int = -1,
        base_url: str = GOOGLE_SHEETS_BASE,
        timeout: int = 20,
    ) -> dict[str, Any]:
        """Add a new worksheet tab to a Google Spreadsheet via batchUpdate addSheet."""
        token, sid, resolved_base = _resolve_google_auth(access_token, spreadsheet_id_or_url, base_url)
        sheet_title = str(title or "").strip()
        if not sheet_title:
            raise ValueError("Worksheet title is required")

        props: dict[str, Any] = {
            "title": sheet_title,
            "gridProperties": {
                "rowCount": max(1, int(row_count or 1000)),
                "columnCount": max(1, int(column_count or 26)),
            },
        }
        if index is not None and int(index) >= 0:
            props["index"] = int(index)

        url = f"{resolved_base}/{sid}:batchUpdate"
        resp = requests.post(
            url,
            headers={"Authorization": f"Bearer {token}"},
            json={"requests": [{"addSheet": {"properties": props}}]},
            timeout=timeout,
        )
        data = _check_response(resp, "Google Sheets")
        replies = data.get("replies") or []
        added_props = ((replies[0].get("addSheet") or {}).get("properties") or {}) if replies else {}
        grid = added_props.get("gridProperties") or {}
        return {
            "sheet_id": added_props.get("sheetId"),
            "title": added_props.get("title", sheet_title),
            "index": added_props.get("index"),
            "row_count": grid.get("rowCount", props["gridProperties"]["rowCount"]),
            "column_count": grid.get("columnCount", props["gridProperties"]["columnCount"]),
            "spreadsheet_id": data.get("spreadsheetId", sid),
        }

    @staticmethod
    @atomicMg.atomic(
        "CloudSheet",
        inputList=[
            atomicMg.param(
                "access_token", types="Any", formType=AtomicFormTypeMeta(type=AtomicFormType.DEFAULTPASSWORD.value)
            ),
            atomicMg.param(
                "spreadsheet_id_or_url",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(type=AtomicFormType.INPUT_VARIABLE_PYTHON.value),
            ),
            atomicMg.param(
                "sheet_name_or_id",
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
            atomicMg.param("result", types="Dict", formType=AtomicFormTypeMeta(type=AtomicFormType.RESULT.value))
        ],
    )
    def google_delete_sheet(
        access_token: Any,
        spreadsheet_id_or_url: str = "",
        sheet_name_or_id: Any = "",
        base_url: str = GOOGLE_SHEETS_BASE,
        timeout: int = 20,
    ) -> dict[str, Any]:
        """Delete a worksheet tab by title or numeric sheetId via batchUpdate deleteSheet."""
        token, sid, resolved_base = _resolve_google_auth(access_token, spreadsheet_id_or_url, base_url)
        if sheet_name_or_id is None or str(sheet_name_or_id).strip() == "":
            raise ValueError("sheet_name_or_id is required")

        resolved_sheet_id: int | None = None
        resolved_title = ""
        if isinstance(sheet_name_or_id, int) and not isinstance(sheet_name_or_id, bool):
            resolved_sheet_id = sheet_name_or_id
        else:
            raw_target = str(sheet_name_or_id).strip()
            sheets = CloudSheet.google_list_sheets(token, sid, base_url=resolved_base, timeout=timeout)
            for item in sheets:
                if str(item.get("title") or "") == raw_target:
                    resolved_sheet_id = int(item["sheet_id"])
                    resolved_title = str(item.get("title") or "")
                    break
            if resolved_sheet_id is None and raw_target.isdigit():
                for item in sheets:
                    if str(item.get("sheet_id")) == raw_target:
                        resolved_sheet_id = int(item["sheet_id"])
                        resolved_title = str(item.get("title") or "")
                        break
                if resolved_sheet_id is None:
                    resolved_sheet_id = int(raw_target)
            if resolved_sheet_id is None:
                raise ValueError(f"Worksheet not found in Google Spreadsheet: {raw_target}")

        url = f"{resolved_base}/{sid}:batchUpdate"
        resp = requests.post(
            url,
            headers={"Authorization": f"Bearer {token}"},
            json={"requests": [{"deleteSheet": {"sheetId": resolved_sheet_id}}]},
            timeout=timeout,
        )
        data = _check_response(resp, "Google Sheets")
        return {
            "deleted": True,
            "sheet_id": resolved_sheet_id,
            "title": resolved_title,
            "spreadsheet_id": data.get("spreadsheetId", sid),
        }

    @staticmethod
    @atomicMg.atomic(
        "CloudSheet",
        inputList=[
            atomicMg.param(
                "access_token", types="Any", formType=AtomicFormTypeMeta(type=AtomicFormType.DEFAULTPASSWORD.value)
            ),
            atomicMg.param(
                "spreadsheet_id_or_url",
                types="Str",
                required=False,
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
        access_token: Any,
        spreadsheet_id_or_url: str = "",
        cell_range: str = "",
        base_url: str = GOOGLE_SHEETS_BASE,
        timeout: int = 20,
    ) -> list[list[Any]]:
        """Read an A1 range from Google Sheets API v4."""
        token, sid, resolved_base = _resolve_google_auth(access_token, spreadsheet_id_or_url, base_url)
        encoded_range = quote(cell_range, safe="!:,'")
        url = f"{resolved_base}/{sid}/values/{encoded_range}"
        resp = requests.get(url, headers={"Authorization": f"Bearer {token}"}, timeout=timeout)
        data = _check_response(resp, "Google Sheets")
        return list(data.get("values", []))

    @staticmethod
    @atomicMg.atomic(
        "CloudSheet",
        inputList=[
            atomicMg.param(
                "access_token", types="Any", formType=AtomicFormTypeMeta(type=AtomicFormType.DEFAULTPASSWORD.value)
            ),
            atomicMg.param(
                "spreadsheet_id_or_url",
                types="Str",
                required=False,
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
        access_token: Any,
        spreadsheet_id_or_url: str = "",
        cell_range: str = "",
        values: list[list[Any]] | None = None,
        value_input_option: str = "USER_ENTERED",
        base_url: str = GOOGLE_SHEETS_BASE,
        timeout: int = 20,
    ) -> dict[str, Any]:
        """Write a 2D array to an A1 range via Google Sheets API v4."""
        token, sid, resolved_base = _resolve_google_auth(access_token, spreadsheet_id_or_url, base_url)
        encoded_range = quote(cell_range, safe="!:,'")
        url = f"{resolved_base}/{sid}/values/{encoded_range}"
        resp = requests.put(
            url,
            headers={"Authorization": f"Bearer {token}"},
            params={"valueInputOption": value_input_option},
            json={"range": cell_range, "majorDimension": "ROWS", "values": list(values or [])},
            timeout=timeout,
        )
        return _check_response(resp, "Google Sheets")

    @staticmethod
    @atomicMg.atomic(
        "CloudSheet",
        inputList=[
            atomicMg.param(
                "access_token", types="Any", formType=AtomicFormTypeMeta(type=AtomicFormType.DEFAULTPASSWORD.value)
            ),
            atomicMg.param(
                "spreadsheet_id_or_url",
                types="Str",
                required=False,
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
        access_token: Any,
        spreadsheet_id_or_url: str = "",
        cell_range: str = "",
        rows: list[list[Any]] | None = None,
        value_input_option: str = "USER_ENTERED",
        base_url: str = GOOGLE_SHEETS_BASE,
        timeout: int = 20,
    ) -> dict[str, Any]:
        """Append rows to a Google Sheets table."""
        token, sid, resolved_base = _resolve_google_auth(access_token, spreadsheet_id_or_url, base_url)
        encoded_range = quote(cell_range, safe="!:,'")
        url = f"{resolved_base}/{sid}/values/{encoded_range}:append"
        resp = requests.post(
            url,
            headers={"Authorization": f"Bearer {token}"},
            params={"valueInputOption": value_input_option, "insertDataOption": "INSERT_ROWS"},
            json={"values": list(rows or [])},
            timeout=timeout,
        )
        return _check_response(resp, "Google Sheets")

    @staticmethod
    @atomicMg.atomic(
        "CloudSheet",
        inputList=[
            atomicMg.param(
                "access_token", types="Any", formType=AtomicFormTypeMeta(type=AtomicFormType.DEFAULTPASSWORD.value)
            ),
            atomicMg.param(
                "spreadsheet_id_or_url",
                types="Str",
                required=False,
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
        access_token: Any,
        spreadsheet_id_or_url: str = "",
        ranges: list[str] | None = None,
        base_url: str = GOOGLE_SHEETS_BASE,
        timeout: int = 20,
    ) -> dict[str, Any]:
        """Batch clear one or more A1 ranges in Google Sheets."""
        token, sid, resolved_base = _resolve_google_auth(access_token, spreadsheet_id_or_url, base_url)
        url = f"{resolved_base}/{sid}/values:batchClear"
        resp = requests.post(
            url,
            headers={"Authorization": f"Bearer {token}"},
            json={"ranges": list(ranges or [])},
            timeout=timeout,
        )
        return _check_response(resp, "Google Sheets")

    @staticmethod
    @atomicMg.atomic(
        "CloudSheet",
        inputList=[
            atomicMg.param(
                "access_token", types="Any", formType=AtomicFormTypeMeta(type=AtomicFormType.DEFAULTPASSWORD.value)
            ),
            atomicMg.param(
                "spreadsheet_id_or_url",
                types="Str",
                required=False,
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
        access_token: Any,
        spreadsheet_id_or_url: str = "",
        base_url: str = GOOGLE_SHEETS_BASE,
        timeout: int = 20,
    ) -> list[dict[str, Any]]:
        """List all worksheets (title, sheetId, rowCount, columnCount) in a Google Spreadsheet."""
        token, sid, resolved_base = _resolve_google_auth(access_token, spreadsheet_id_or_url, base_url)
        url = f"{resolved_base}/{sid}"
        resp = requests.get(
            url,
            headers={"Authorization": f"Bearer {token}"},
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
