"""WPS Online / WPS 365 Cloud Docs & Sheets REST atomic operations."""

from __future__ import annotations

from typing import Any

import requests
from astronverse.actionlib.atomic import atomicMg

WPS_OPENAPI_BASE = "https://openapi.wps.cn"


def _check_wps_response(resp: requests.Response) -> dict[str, Any]:
    resp.raise_for_status()
    data = resp.json()
    code = data.get("code", 0)
    if code not in (0, "0", None):
        raise RuntimeError(f"WPS OpenAPI error ({code}): {data.get('msg') or data.get('message') or data}")
    return data


class WpsOnline:
    """Atomic operations for WPS Online / WPS 365 cloud documents and spreadsheets."""

    @staticmethod
    @atomicMg.atomic(
        "WpsOnline",
        inputList=[
            atomicMg.param("app_id", types="Str"),
            atomicMg.param("app_secret", types="Str"),
            atomicMg.param("base_url", types="Str", required=False),
        ],
        outputList=[atomicMg.param("access_token", types="Str")],
    )
    def get_access_token(
        app_id: str,
        app_secret: str,
        base_url: str = WPS_OPENAPI_BASE,
        timeout: int = 15,
    ) -> str:
        """Obtain a WPS 365 OpenAPI application access token."""
        url = f"{base_url.rstrip('/')}/oauth2/token"
        resp = requests.post(
            url,
            data={"grant_type": "client_credentials", "client_id": app_id, "client_secret": app_secret},
            timeout=timeout,
        )
        data = _check_wps_response(resp)
        token = data.get("access_token") or (data.get("data") or {}).get("access_token") or ""
        if not token:
            raise RuntimeError(f"WPS OpenAPI returned no access_token: {data}")
        return str(token)

    @staticmethod
    @atomicMg.atomic(
        "WpsOnline",
        inputList=[
            atomicMg.param("access_token", types="Str"),
            atomicMg.param("file_id", types="Str"),
            atomicMg.param("base_url", types="Str", required=False),
        ],
        outputList=[atomicMg.param("file_meta", types="Dict")],
    )
    def get_file_meta(
        access_token: str,
        file_id: str,
        base_url: str = WPS_OPENAPI_BASE,
        timeout: int = 15,
    ) -> dict[str, Any]:
        """Fetch metadata of a WPS Online cloud document."""
        url = f"{base_url.rstrip('/')}/v7/files/{file_id}/meta"
        resp = requests.get(url, headers={"Authorization": f"Bearer {access_token}"}, timeout=timeout)
        data = _check_wps_response(resp)
        return dict(data.get("data") or data)

    @staticmethod
    @atomicMg.atomic(
        "WpsOnline",
        inputList=[
            atomicMg.param("access_token", types="Str"),
            atomicMg.param("file_id", types="Str"),
            atomicMg.param("sheet_id", types="Str"),
            atomicMg.param("cell_range", types="Str"),
            atomicMg.param("base_url", types="Str", required=False),
        ],
        outputList=[atomicMg.param("values", types="List")],
    )
    def read_sheet_values(
        access_token: str,
        file_id: str,
        sheet_id: str,
        cell_range: str,
        base_url: str = WPS_OPENAPI_BASE,
        timeout: int = 15,
    ) -> list[list[Any]]:
        """Read a 2D cell range from a WPS Online spreadsheet."""
        url = f"{base_url.rstrip('/')}/v7/spreadsheets/{file_id}/sheets/{sheet_id}/values/{cell_range}"
        resp = requests.get(url, headers={"Authorization": f"Bearer {access_token}"}, timeout=timeout)
        data = _check_wps_response(resp)
        payload = data.get("data") or data
        return list(payload.get("values") or [])

    @staticmethod
    @atomicMg.atomic(
        "WpsOnline",
        inputList=[
            atomicMg.param("access_token", types="Str"),
            atomicMg.param("file_id", types="Str"),
            atomicMg.param("sheet_id", types="Str"),
            atomicMg.param("cell_range", types="Str"),
            atomicMg.param("values", types="List"),
            atomicMg.param("base_url", types="Str", required=False),
        ],
        outputList=[atomicMg.param("write_result", types="Dict")],
    )
    def write_sheet_values(
        access_token: str,
        file_id: str,
        sheet_id: str,
        cell_range: str,
        values: list[list[Any]],
        base_url: str = WPS_OPENAPI_BASE,
        timeout: int = 15,
    ) -> dict[str, Any]:
        """Write a 2D cell matrix into a WPS Online spreadsheet range."""
        url = f"{base_url.rstrip('/')}/v7/spreadsheets/{file_id}/sheets/{sheet_id}/values/{cell_range}"
        resp = requests.put(
            url,
            headers={"Authorization": f"Bearer {access_token}"},
            json={"values": values},
            timeout=timeout,
        )
        return _check_wps_response(resp)

    @staticmethod
    @atomicMg.atomic(
        "WpsOnline",
        inputList=[
            atomicMg.param("access_token", types="Str"),
            atomicMg.param("file_id", types="Str"),
            atomicMg.param("base_url", types="Str", required=False),
        ],
        outputList=[atomicMg.param("export_info", types="Dict")],
    )
    def export_document_pdf(
        access_token: str,
        file_id: str,
        base_url: str = WPS_OPENAPI_BASE,
        timeout: int = 30,
    ) -> dict[str, Any]:
        """Request PDF export task/download URL for a WPS Online document."""
        url = f"{base_url.rstrip('/')}/v7/files/{file_id}/export/pdf"
        resp = requests.post(url, headers={"Authorization": f"Bearer {access_token}"}, json={}, timeout=timeout)
        data = _check_wps_response(resp)
        return dict(data.get("data") or data)
