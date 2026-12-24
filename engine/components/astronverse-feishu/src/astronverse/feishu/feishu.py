"""Feishu (Lark) messaging, custom webhook bot, Bitable, Docx, and Sheets atomics."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Any

import requests
from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta, AtomicLevel, AtomicOption
from astronverse.actionlib.atomic import atomicMg

FEISHU_API_BASE = "https://open.feishu.cn/open-apis"


def compute_feishu_webhook_sign(timestamp: str, secret: str) -> str:
    """Compute official Feishu custom bot HMAC-SHA256 signature."""
    string_to_sign = f"{timestamp}\n{secret}".encode()
    hmac_code = hmac.new(string_to_sign, digestmod=hashlib.sha256).digest()
    return base64.b64encode(hmac_code).decode("utf-8")


def _check_feishu_response(resp: requests.Response) -> dict[str, Any]:
    resp.raise_for_status()
    payload = resp.json()
    code = payload.get("code", payload.get("StatusCode", 0))
    if code not in {0, None}:
        msg = payload.get("msg", payload.get("StatusMessage", "Unknown Feishu API error"))
        raise RuntimeError(f"Feishu API error (code={code}): {msg}")
    return payload


class Feishu:
    """Feishu / Lark Open API atomic capabilities."""

    @staticmethod
    @atomicMg.atomic(
        "Feishu",
        inputList=[
            atomicMg.param("app_id", types="Str"),
            atomicMg.param("app_secret", types="Str"),
            atomicMg.param("base_url", types="Str", required=False),
        ],
        outputList=[atomicMg.param("tenant_access_token", types="Str")],
    )
    def get_tenant_access_token(
        app_id: str,
        app_secret: str,
        base_url: str = FEISHU_API_BASE,
        timeout: int = 15,
    ) -> str:
        """Fetch an internal Feishu ``tenant_access_token``."""
        url = f"{base_url.rstrip('/')}/auth/v3/tenant_access_token/internal"
        resp = requests.post(url, json={"app_id": app_id, "app_secret": app_secret}, timeout=timeout)
        data = _check_feishu_response(resp)
        return str(data["tenant_access_token"])

    @staticmethod
    @atomicMg.atomic(
        "Feishu",
        inputList=[
            atomicMg.param("webhook_url", types="Str"),
            atomicMg.param("text", types="Str"),
            atomicMg.param("secret", types="Str", required=False),
        ],
        outputList=[atomicMg.param("response", types="Dict")],
    )
    def send_webhook_message(
        webhook_url: str,
        text: str,
        secret: str = "",
        timeout: int = 15,
    ) -> dict[str, Any]:
        """Send a text message to a Feishu group custom webhook bot."""
        body: dict[str, Any] = {"msg_type": "text", "content": {"text": text}}
        if secret:
            ts = str(int(time.time()))
            body["timestamp"] = ts
            body["sign"] = compute_feishu_webhook_sign(ts, secret)
        resp = requests.post(webhook_url, json=body, timeout=timeout)
        return _check_feishu_response(resp)

    @staticmethod
    @atomicMg.atomic(
        "Feishu",
        inputList=[
            atomicMg.param("webhook_url", types="Str"),
            atomicMg.param("card", types="Dict"),
            atomicMg.param("secret", types="Str", required=False),
        ],
        outputList=[atomicMg.param("response", types="Dict")],
    )
    def send_interactive_card(
        webhook_url: str,
        card: dict[str, Any],
        secret: str = "",
        timeout: int = 15,
    ) -> dict[str, Any]:
        """Send an interactive card message to a Feishu group webhook."""
        body: dict[str, Any] = {"msg_type": "interactive", "card": card}
        if secret:
            ts = str(int(time.time()))
            body["timestamp"] = ts
            body["sign"] = compute_feishu_webhook_sign(ts, secret)
        resp = requests.post(webhook_url, json=body, timeout=timeout)
        return _check_feishu_response(resp)

    @staticmethod
    @atomicMg.atomic(
        "Feishu",
        inputList=[
            atomicMg.param("tenant_access_token", types="Str"),
            atomicMg.param("receive_id", types="Str"),
            atomicMg.param("content", types="Any"),
            atomicMg.param("receive_id_type", types="Str", required=False),
            atomicMg.param("msg_type", types="Str", required=False),
        ],
        outputList=[atomicMg.param("message_result", types="Dict")],
    )
    def send_message(
        tenant_access_token: str,
        receive_id: str,
        content: Any,
        receive_id_type: str = "open_id",
        msg_type: str = "text",
        base_url: str = FEISHU_API_BASE,
        timeout: int = 15,
    ) -> dict[str, Any]:
        """Send an IM message to a Feishu user or chat."""
        url = f"{base_url.rstrip('/')}/im/v1/messages"
        content_str = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
        if msg_type == "text" and isinstance(content, str) and not content.lstrip().startswith("{"):
            content_str = json.dumps({"text": content}, ensure_ascii=False)
        resp = requests.post(
            url,
            params={"receive_id_type": receive_id_type},
            headers={"Authorization": f"Bearer {tenant_access_token}"},
            json={"receive_id": receive_id, "msg_type": msg_type, "content": content_str},
            timeout=timeout,
        )
        return _check_feishu_response(resp).get("data", {})

    @staticmethod
    @atomicMg.atomic(
        "Feishu",
        inputList=[
            atomicMg.param("tenant_access_token", types="Str"),
            atomicMg.param("app_token", types="Str"),
            atomicMg.param("table_id", types="Str"),
            atomicMg.param("page_size", types="Int", required=False),
            atomicMg.param("filter_expr", types="Str", required=False),
        ],
        outputList=[atomicMg.param("records", types="List")],
    )
    def bitable_list_records(
        tenant_access_token: str,
        app_token: str,
        table_id: str,
        page_size: int = 100,
        filter_expr: str = "",
        base_url: str = FEISHU_API_BASE,
        timeout: int = 15,
    ) -> list[dict[str, Any]]:
        """Query records from a Feishu Bitable (多维表格) table."""
        url = f"{base_url.rstrip('/')}/bitable/v1/apps/{app_token}/tables/{table_id}/records"
        params: dict[str, Any] = {"page_size": max(1, min(int(page_size), 500))}
        if filter_expr:
            params["filter"] = filter_expr
        resp = requests.get(
            url,
            params=params,
            headers={"Authorization": f"Bearer {tenant_access_token}"},
            timeout=timeout,
        )
        return list(_check_feishu_response(resp).get("data", {}).get("items", []))

    @staticmethod
    @atomicMg.atomic(
        "Feishu",
        inputList=[
            atomicMg.param("tenant_access_token", types="Str"),
            atomicMg.param("app_token", types="Str"),
            atomicMg.param("table_id", types="Str"),
            atomicMg.param("fields", types="Dict"),
        ],
        outputList=[atomicMg.param("record", types="Dict")],
    )
    def bitable_create_record(
        tenant_access_token: str,
        app_token: str,
        table_id: str,
        fields: dict[str, Any],
        base_url: str = FEISHU_API_BASE,
        timeout: int = 15,
    ) -> dict[str, Any]:
        """Insert a new record into a Feishu Bitable table."""
        url = f"{base_url.rstrip('/')}/bitable/v1/apps/{app_token}/tables/{table_id}/records"
        resp = requests.post(
            url,
            headers={"Authorization": f"Bearer {tenant_access_token}"},
            json={"fields": fields},
            timeout=timeout,
        )
        return _check_feishu_response(resp).get("data", {}).get("record", {})

    @staticmethod
    @atomicMg.atomic(
        "Feishu",
        inputList=[
            atomicMg.param("tenant_access_token", types="Str"),
            atomicMg.param("app_token", types="Str"),
            atomicMg.param("table_id", types="Str"),
            atomicMg.param("record_id", types="Str"),
            atomicMg.param("fields", types="Dict"),
        ],
        outputList=[atomicMg.param("record", types="Dict")],
    )
    def bitable_update_record(
        tenant_access_token: str,
        app_token: str,
        table_id: str,
        record_id: str,
        fields: dict[str, Any],
        base_url: str = FEISHU_API_BASE,
        timeout: int = 15,
    ) -> dict[str, Any]:
        """Update an existing record in a Feishu Bitable table."""
        url = f"{base_url.rstrip('/')}/bitable/v1/apps/{app_token}/tables/{table_id}/records/{record_id}"
        resp = requests.put(
            url,
            headers={"Authorization": f"Bearer {tenant_access_token}"},
            json={"fields": fields},
            timeout=timeout,
        )
        return _check_feishu_response(resp).get("data", {}).get("record", {})

    @staticmethod
    @atomicMg.atomic(
        "Feishu",
        inputList=[
            atomicMg.param("tenant_access_token", types="Str"),
            atomicMg.param("app_token", types="Str"),
            atomicMg.param("table_id", types="Str"),
            atomicMg.param("record_id", types="Str"),
        ],
        outputList=[atomicMg.param("deleted", types="Bool")],
    )
    def bitable_delete_record(
        tenant_access_token: str,
        app_token: str,
        table_id: str,
        record_id: str,
        base_url: str = FEISHU_API_BASE,
        timeout: int = 15,
    ) -> bool:
        """Delete a record from a Feishu Bitable table."""
        url = f"{base_url.rstrip('/')}/bitable/v1/apps/{app_token}/tables/{table_id}/records/{record_id}"
        resp = requests.delete(url, headers={"Authorization": f"Bearer {tenant_access_token}"}, timeout=timeout)
        return bool(_check_feishu_response(resp).get("data", {}).get("deleted", True))

    @staticmethod
    @atomicMg.atomic(
        "Feishu",
        inputList=[
            atomicMg.param("tenant_access_token", types="Str"),
            atomicMg.param("document_id", types="Str"),
        ],
        outputList=[atomicMg.param("raw_content", types="Str")],
    )
    def docx_get_raw_content(
        tenant_access_token: str,
        document_id: str,
        base_url: str = FEISHU_API_BASE,
        timeout: int = 15,
    ) -> str:
        """Read plain-text content from a Feishu Cloud Doc (云文档)."""
        url = f"{base_url.rstrip('/')}/docx/v1/documents/{document_id}/raw_content"
        resp = requests.get(
            url,
            headers={"Authorization": f"Bearer {tenant_access_token}"},
            timeout=timeout,
        )
        return str(_check_feishu_response(resp).get("data", {}).get("content", ""))

    @staticmethod
    @atomicMg.atomic(
        "Feishu",
        inputList=[
            atomicMg.param("tenant_access_token", types="Str"),
            atomicMg.param("spreadsheet_token", types="Str"),
            atomicMg.param("cell_range", types="Str"),
        ],
        outputList=[atomicMg.param("values", types="List")],
    )
    def sheets_read_range(
        tenant_access_token: str,
        spreadsheet_token: str,
        cell_range: str,
        base_url: str = FEISHU_API_BASE,
        timeout: int = 15,
    ) -> list[list[Any]]:
        """Read a cell range (e.g. ``Sheet1!A1:C10``) from a Feishu Spreadsheet."""
        url = f"{base_url.rstrip('/')}/sheets/v2/spreadsheets/{spreadsheet_token}/values/{cell_range}"
        resp = requests.get(
            url,
            headers={"Authorization": f"Bearer {tenant_access_token}"},
            timeout=timeout,
        )
        return list(_check_feishu_response(resp).get("data", {}).get("valueRange", {}).get("values", []))

    @staticmethod
    @atomicMg.atomic(
        "Feishu",
        inputList=[
            atomicMg.param("tenant_access_token", types="Str"),
            atomicMg.param("spreadsheet_token", types="Str"),
            atomicMg.param("cell_range", types="Str"),
            atomicMg.param("values", types="List"),
        ],
        outputList=[atomicMg.param("update_result", types="Dict")],
    )
    def sheets_write_range(
        tenant_access_token: str,
        spreadsheet_token: str,
        cell_range: str,
        values: list[list[Any]],
        base_url: str = FEISHU_API_BASE,
        timeout: int = 15,
    ) -> dict[str, Any]:
        """Write a 2D list of values to a Feishu Spreadsheet cell range."""
        url = f"{base_url.rstrip('/')}/sheets/v2/spreadsheets/{spreadsheet_token}/values"
        resp = requests.put(
            url,
            headers={"Authorization": f"Bearer {tenant_access_token}"},
            json={"valueRange": {"range": cell_range, "values": values}},
            timeout=timeout,
        )
        return _check_feishu_response(resp).get("data", {})

    @staticmethod
    @atomicMg.atomic(
        "Feishu",
        inputList=[
            atomicMg.param(
                "tenant_access_token", types="Str", formType=AtomicFormTypeMeta(AtomicFormType.DEFAULTPASSWORD.value)
            ),
            atomicMg.param("app_token", types="Str"),
            atomicMg.param("page_size", types="Int", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("tables", types="List")],
    )
    def bitable_list_tables(
        tenant_access_token: str,
        app_token: str,
        page_size: int = 100,
        base_url: str = FEISHU_API_BASE,
        timeout: int = 15,
    ) -> list[dict[str, Any]]:
        """List data tables inside a Feishu Bitable app."""
        url = f"{base_url.rstrip('/')}/bitable/v1/apps/{app_token}/tables"
        resp = requests.get(
            url,
            params={"page_size": max(1, min(int(page_size), 100))},
            headers={"Authorization": f"Bearer {tenant_access_token}"},
            timeout=timeout,
        )
        return list(_check_feishu_response(resp).get("data", {}).get("items", []))

    @staticmethod
    @atomicMg.atomic(
        "Feishu",
        inputList=[
            atomicMg.param(
                "tenant_access_token", types="Str", formType=AtomicFormTypeMeta(AtomicFormType.DEFAULTPASSWORD.value)
            ),
            atomicMg.param("app_token", types="Str"),
            atomicMg.param("table_name", types="Str"),
            atomicMg.param(
                "fields",
                types="List",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("table", types="Dict")],
    )
    def bitable_create_table(
        tenant_access_token: str,
        app_token: str,
        table_name: str,
        fields: list[dict[str, Any]] | None = None,
        base_url: str = FEISHU_API_BASE,
        timeout: int = 15,
    ) -> dict[str, Any]:
        """Create a new data table inside a Feishu Bitable app."""
        url = f"{base_url.rstrip('/')}/bitable/v1/apps/{app_token}/tables"
        table_body: dict[str, Any] = {"name": table_name}
        if fields:
            table_body["fields"] = fields
        resp = requests.post(
            url,
            headers={"Authorization": f"Bearer {tenant_access_token}"},
            json={"table": table_body},
            timeout=timeout,
        )
        return dict(_check_feishu_response(resp).get("data", {}))

    @staticmethod
    @atomicMg.atomic(
        "Feishu",
        inputList=[
            atomicMg.param(
                "tenant_access_token", types="Str", formType=AtomicFormTypeMeta(AtomicFormType.DEFAULTPASSWORD.value)
            ),
            atomicMg.param("app_token", types="Str"),
            atomicMg.param("table_id", types="Str"),
        ],
        outputList=[atomicMg.param("fields", types="List")],
    )
    def bitable_list_fields(
        tenant_access_token: str,
        app_token: str,
        table_id: str,
        base_url: str = FEISHU_API_BASE,
        timeout: int = 15,
    ) -> list[dict[str, Any]]:
        """List field definitions of a Feishu Bitable table."""
        url = f"{base_url.rstrip('/')}/bitable/v1/apps/{app_token}/tables/{table_id}/fields"
        resp = requests.get(
            url,
            headers={"Authorization": f"Bearer {tenant_access_token}"},
            timeout=timeout,
        )
        return list(_check_feishu_response(resp).get("data", {}).get("items", []))

    @staticmethod
    @atomicMg.atomic(
        "Feishu",
        inputList=[
            atomicMg.param(
                "tenant_access_token", types="Str", formType=AtomicFormTypeMeta(AtomicFormType.DEFAULTPASSWORD.value)
            ),
            atomicMg.param("app_token", types="Str"),
            atomicMg.param("table_id", types="Str"),
            atomicMg.param("field_name", types="Str"),
            atomicMg.param(
                "field_type",
                types="Int",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SELECT.value),
                options=[
                    AtomicOption(label="文本 (1)", value=1),
                    AtomicOption(label="数字 (2)", value=2),
                    AtomicOption(label="单选 (3)", value=3),
                    AtomicOption(label="多选 (4)", value=4),
                    AtomicOption(label="日期 (5)", value=5),
                    AtomicOption(label="复选框 (7)", value=7),
                    AtomicOption(label="人员 (11)", value=11),
                    AtomicOption(label="超链接 (15)", value=15),
                ],
            ),
        ],
        outputList=[atomicMg.param("field", types="Dict")],
    )
    def bitable_create_field(
        tenant_access_token: str,
        app_token: str,
        table_id: str,
        field_name: str,
        field_type: int = 1,
        base_url: str = FEISHU_API_BASE,
        timeout: int = 15,
    ) -> dict[str, Any]:
        """Create a new column field inside a Feishu Bitable table (type 1=Text, 2=Number)."""
        url = f"{base_url.rstrip('/')}/bitable/v1/apps/{app_token}/tables/{table_id}/fields"
        resp = requests.post(
            url,
            headers={"Authorization": f"Bearer {tenant_access_token}"},
            json={"field_name": field_name, "type": int(field_type)},
            timeout=timeout,
        )
        return dict(_check_feishu_response(resp).get("data", {}).get("field", {}))

    @staticmethod
    @atomicMg.atomic(
        "Feishu",
        inputList=[
            atomicMg.param(
                "tenant_access_token", types="Str", formType=AtomicFormTypeMeta(AtomicFormType.DEFAULTPASSWORD.value)
            ),
            atomicMg.param("app_token", types="Str"),
            atomicMg.param("table_id", types="Str"),
        ],
        outputList=[atomicMg.param("views", types="List")],
    )
    def bitable_list_views(
        tenant_access_token: str,
        app_token: str,
        table_id: str,
        base_url: str = FEISHU_API_BASE,
        timeout: int = 15,
    ) -> list[dict[str, Any]]:
        """List views configured on a Feishu Bitable table."""
        url = f"{base_url.rstrip('/')}/bitable/v1/apps/{app_token}/tables/{table_id}/views"
        resp = requests.get(
            url,
            headers={"Authorization": f"Bearer {tenant_access_token}"},
            timeout=timeout,
        )
        return list(_check_feishu_response(resp).get("data", {}).get("items", []))

    @staticmethod
    @atomicMg.atomic(
        "Feishu",
        inputList=[
            atomicMg.param(
                "tenant_access_token", types="Str", formType=AtomicFormTypeMeta(AtomicFormType.DEFAULTPASSWORD.value)
            ),
            atomicMg.param("app_token", types="Str"),
            atomicMg.param("table_id", types="Str"),
            atomicMg.param(
                "records",
                types="List",
                formType=AtomicFormTypeMeta(AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
            ),
        ],
        outputList=[atomicMg.param("created_records", types="List")],
    )
    def bitable_batch_create_records(
        tenant_access_token: str,
        app_token: str,
        table_id: str,
        records: list[dict[str, Any]],
        base_url: str = FEISHU_API_BASE,
        timeout: int = 20,
    ) -> list[dict[str, Any]]:
        """Batch-insert multiple records into a Feishu Bitable table."""
        url = f"{base_url.rstrip('/')}/bitable/v1/apps/{app_token}/tables/{table_id}/records/batch_create"
        payload_records = [{"fields": r["fields"]} if "fields" in r else {"fields": r} for r in records]
        resp = requests.post(
            url,
            headers={"Authorization": f"Bearer {tenant_access_token}"},
            json={"records": payload_records},
            timeout=timeout,
        )
        return list(_check_feishu_response(resp).get("data", {}).get("records", []))
