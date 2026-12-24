"""DingTalk group webhook bot and enterprise Open API atomic operations."""

from __future__ import annotations

import base64
import hashlib
import hmac
import time
import urllib.parse
from typing import Any

import requests
from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta
from astronverse.actionlib.atomic import atomicMg

DINGTALK_OAPI_BASE = "https://oapi.dingtalk.com"
DINGTALK_NEW_API_BASE = "https://api.dingtalk.com"


def sign_dingtalk_webhook_url(webhook_url: str, secret: str, timestamp_ms: int | None = None) -> str:
    """Append DingTalk HMAC-SHA256 ``timestamp`` and ``sign`` query parameters."""
    ts = str(timestamp_ms if timestamp_ms is not None else int(round(time.time() * 1000)))
    string_to_sign = f"{ts}\n{secret}".encode()
    hmac_code = hmac.new(secret.encode("utf-8"), string_to_sign, digestmod=hashlib.sha256).digest()
    sign = urllib.parse.quote_plus(base64.b64encode(hmac_code))
    sep = "&" if "?" in webhook_url else "?"
    return f"{webhook_url}{sep}timestamp={ts}&sign={sign}"


def _check_dingtalk_response(resp: requests.Response) -> dict[str, Any]:
    resp.raise_for_status()
    payload = resp.json()
    errcode = payload.get("errcode", 0)
    if errcode != 0:
        raise RuntimeError(f"DingTalk API error (errcode={errcode}): {payload.get('errmsg', 'Unknown error')}")
    return payload


class DingTalk:
    """DingTalk webhook and enterprise messaging atomic operations."""

    @staticmethod
    @atomicMg.atomic(
        "DingTalk",
        inputList=[
            atomicMg.param("webhook_url", types="Str"),
            atomicMg.param("content", types="Str"),
            atomicMg.param("secret", types="Str", required=False),
            atomicMg.param("at_mobiles", types="List", required=False),
            atomicMg.param("is_at_all", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("response", types="Dict")],
    )
    def send_webhook_text(
        webhook_url: str,
        content: str,
        secret: str = "",
        at_mobiles: list[str] | None = None,
        is_at_all: bool = False,
        timeout: int = 15,
    ) -> dict[str, Any]:
        """Send a plain text message via a DingTalk custom robot webhook."""
        url = sign_dingtalk_webhook_url(webhook_url, secret) if secret else webhook_url
        body = {
            "msgtype": "text",
            "text": {"content": content},
            "at": {"atMobiles": at_mobiles or [], "isAtAll": bool(is_at_all)},
        }
        return _check_dingtalk_response(requests.post(url, json=body, timeout=timeout))

    @staticmethod
    @atomicMg.atomic(
        "DingTalk",
        inputList=[
            atomicMg.param("webhook_url", types="Str"),
            atomicMg.param("title", types="Str"),
            atomicMg.param("markdown_text", types="Str"),
            atomicMg.param("secret", types="Str", required=False),
            atomicMg.param("is_at_all", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("response", types="Dict")],
    )
    def send_webhook_markdown(
        webhook_url: str,
        title: str,
        markdown_text: str,
        secret: str = "",
        is_at_all: bool = False,
        timeout: int = 15,
    ) -> dict[str, Any]:
        """Send a Markdown notification via a DingTalk custom robot webhook."""
        url = sign_dingtalk_webhook_url(webhook_url, secret) if secret else webhook_url
        body = {
            "msgtype": "markdown",
            "markdown": {"title": title, "text": markdown_text},
            "at": {"isAtAll": bool(is_at_all)},
        }
        return _check_dingtalk_response(requests.post(url, json=body, timeout=timeout))

    @staticmethod
    @atomicMg.atomic(
        "DingTalk",
        inputList=[
            atomicMg.param("app_key", types="Str"),
            atomicMg.param("app_secret", types="Str"),
        ],
        outputList=[atomicMg.param("access_token", types="Str")],
    )
    def get_access_token(
        app_key: str,
        app_secret: str,
        base_url: str = DINGTALK_OAPI_BASE,
        timeout: int = 15,
    ) -> str:
        """Obtain a DingTalk enterprise app ``access_token``."""
        url = f"{base_url.rstrip('/')}/gettoken"
        resp = requests.get(url, params={"appkey": app_key, "appsecret": app_secret}, timeout=timeout)
        return str(_check_dingtalk_response(resp)["access_token"])

    @staticmethod
    @atomicMg.atomic(
        "DingTalk",
        inputList=[
            atomicMg.param("access_token", types="Str"),
            atomicMg.param("agent_id", types="Int"),
            atomicMg.param("user_id_list", types="Str"),
            atomicMg.param("msg", types="Dict"),
        ],
        outputList=[atomicMg.param("task_id", types="Int")],
    )
    def send_work_notice(
        access_token: str,
        agent_id: int,
        user_id_list: str,
        msg: dict[str, Any],
        base_url: str = DINGTALK_OAPI_BASE,
        timeout: int = 15,
    ) -> int:
        """Send a DingTalk enterprise work notification asynchronously."""
        url = f"{base_url.rstrip('/')}/topapi/message/corpconversation/asyncsend_v2"
        resp = requests.post(
            url,
            params={"access_token": access_token},
            json={"agent_id": int(agent_id), "userid_list": user_id_list, "msg": msg},
            timeout=timeout,
        )
        return int(_check_dingtalk_response(resp).get("task_id", 0))

    @staticmethod
    @atomicMg.atomic(
        "DingTalk",
        inputList=[
            atomicMg.param("access_token", types="Str"),
            atomicMg.param("mobile", types="Str"),
        ],
        outputList=[atomicMg.param("userid", types="Str")],
    )
    def get_user_by_mobile(
        access_token: str,
        mobile: str,
        base_url: str = DINGTALK_OAPI_BASE,
        timeout: int = 15,
    ) -> str:
        """Look up a DingTalk enterprise user ID by mobile number."""
        url = f"{base_url.rstrip('/')}/topapi/v2/user/getbymobile"
        resp = requests.post(url, params={"access_token": access_token}, json={"mobile": mobile}, timeout=timeout)
        return str(_check_dingtalk_response(resp).get("result", {}).get("userid", ""))

    @staticmethod
    @atomicMg.atomic(
        "DingTalk",
        inputList=[
            atomicMg.param("access_token", types="Str"),
            atomicMg.param("process_instance_id", types="Str"),
        ],
        outputList=[atomicMg.param("approval_instance", types="Dict")],
    )
    def get_approval_instance(
        access_token: str,
        process_instance_id: str,
        base_url: str = DINGTALK_OAPI_BASE,
        timeout: int = 15,
    ) -> dict[str, Any]:
        """Fetch details and status of a DingTalk approval workflow instance."""
        url = f"{base_url.rstrip('/')}/topapi/processinstance/get"
        resp = requests.post(
            url,
            params={"access_token": access_token},
            json={"process_instance_id": process_instance_id},
            timeout=timeout,
        )
        return dict(_check_dingtalk_response(resp).get("process_instance", {}))

    @staticmethod
    @atomicMg.atomic(
        "DingTalk",
        inputList=[
            atomicMg.param(
                "access_token", types="Str", formType=AtomicFormTypeMeta(AtomicFormType.DEFAULTPASSWORD.value)
            ),
            atomicMg.param("workbook_id", types="Str"),
            atomicMg.param("operator_id", types="Str"),
        ],
        outputList=[atomicMg.param("sheets", types="List")],
    )
    def sheets_list_sheets(
        access_token: str,
        workbook_id: str,
        operator_id: str,
        base_url: str = DINGTALK_NEW_API_BASE,
        timeout: int = 15,
    ) -> list[dict[str, Any]]:
        """List all worksheets inside a DingTalk online workbook."""
        url = f"{base_url.rstrip('/')}/v1.0/doc/workbooks/{workbook_id}/sheets"
        resp = requests.get(
            url,
            params={"operatorId": operator_id},
            headers={"x-acs-dingtalk-access-token": access_token},
            timeout=timeout,
        )
        resp.raise_for_status()
        return list(resp.json().get("value", []))

    @staticmethod
    @atomicMg.atomic(
        "DingTalk",
        inputList=[
            atomicMg.param(
                "access_token", types="Str", formType=AtomicFormTypeMeta(AtomicFormType.DEFAULTPASSWORD.value)
            ),
            atomicMg.param("workbook_id", types="Str"),
            atomicMg.param("sheet_name", types="Str"),
            atomicMg.param("operator_id", types="Str"),
        ],
        outputList=[atomicMg.param("sheet", types="Dict")],
    )
    def sheets_create_sheet(
        access_token: str,
        workbook_id: str,
        sheet_name: str,
        operator_id: str,
        base_url: str = DINGTALK_NEW_API_BASE,
        timeout: int = 15,
    ) -> dict[str, Any]:
        """Create a new worksheet inside a DingTalk online workbook."""
        url = f"{base_url.rstrip('/')}/v1.0/doc/workbooks/{workbook_id}/sheets"
        resp = requests.post(
            url,
            params={"operatorId": operator_id},
            headers={"x-acs-dingtalk-access-token": access_token},
            json={"name": sheet_name},
            timeout=timeout,
        )
        resp.raise_for_status()
        return dict(resp.json())

    @staticmethod
    @atomicMg.atomic(
        "DingTalk",
        inputList=[
            atomicMg.param(
                "access_token", types="Str", formType=AtomicFormTypeMeta(AtomicFormType.DEFAULTPASSWORD.value)
            ),
            atomicMg.param("workbook_id", types="Str"),
            atomicMg.param("sheet_id", types="Str"),
            atomicMg.param("range_address", types="Str"),
            atomicMg.param("operator_id", types="Str"),
        ],
        outputList=[atomicMg.param("values", types="List")],
    )
    def sheets_read_range(
        access_token: str,
        workbook_id: str,
        sheet_id: str,
        range_address: str,
        operator_id: str,
        base_url: str = DINGTALK_NEW_API_BASE,
        timeout: int = 15,
    ) -> list[list[Any]]:
        """Read cell values from a DingTalk online spreadsheet range (e.g. ``A1:C10``)."""
        url = f"{base_url.rstrip('/')}/v1.0/doc/workbooks/{workbook_id}/sheets/{sheet_id}/ranges/{range_address}"
        resp = requests.get(
            url,
            params={"operatorId": operator_id},
            headers={"x-acs-dingtalk-access-token": access_token},
            timeout=timeout,
        )
        resp.raise_for_status()
        return list(resp.json().get("values", []))

    @staticmethod
    @atomicMg.atomic(
        "DingTalk",
        inputList=[
            atomicMg.param(
                "access_token", types="Str", formType=AtomicFormTypeMeta(AtomicFormType.DEFAULTPASSWORD.value)
            ),
            atomicMg.param("workbook_id", types="Str"),
            atomicMg.param("sheet_id", types="Str"),
            atomicMg.param("range_address", types="Str"),
            atomicMg.param(
                "values",
                types="List",
                formType=AtomicFormTypeMeta(AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
            ),
            atomicMg.param("operator_id", types="Str"),
        ],
        outputList=[atomicMg.param("update_result", types="Dict")],
    )
    def sheets_write_range(
        access_token: str,
        workbook_id: str,
        sheet_id: str,
        range_address: str,
        values: list[list[Any]],
        operator_id: str,
        base_url: str = DINGTALK_NEW_API_BASE,
        timeout: int = 15,
    ) -> dict[str, Any]:
        """Write a 2D list of values into a DingTalk online spreadsheet range."""
        url = f"{base_url.rstrip('/')}/v1.0/doc/workbooks/{workbook_id}/sheets/{sheet_id}/ranges/{range_address}"
        resp = requests.put(
            url,
            params={"operatorId": operator_id},
            headers={"x-acs-dingtalk-access-token": access_token},
            json={"values": values},
            timeout=timeout,
        )
        resp.raise_for_status()
        return dict(resp.json())

    @staticmethod
    @atomicMg.atomic(
        "DingTalk",
        inputList=[
            atomicMg.param(
                "access_token", types="Str", formType=AtomicFormTypeMeta(AtomicFormType.DEFAULTPASSWORD.value)
            ),
            atomicMg.param("workbook_id", types="Str"),
            atomicMg.param("sheet_id", types="Str"),
            atomicMg.param(
                "rows",
                types="List",
                formType=AtomicFormTypeMeta(AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
            ),
            atomicMg.param("operator_id", types="Str"),
        ],
        outputList=[atomicMg.param("append_result", types="Dict")],
    )
    def sheets_append_rows(
        access_token: str,
        workbook_id: str,
        sheet_id: str,
        rows: list[list[Any]],
        operator_id: str,
        base_url: str = DINGTALK_NEW_API_BASE,
        timeout: int = 15,
    ) -> dict[str, Any]:
        """Append rows to a DingTalk online worksheet."""
        url = f"{base_url.rstrip('/')}/v1.0/doc/workbooks/{workbook_id}/sheets/{sheet_id}/rows/append"
        resp = requests.post(
            url,
            params={"operatorId": operator_id},
            headers={"x-acs-dingtalk-access-token": access_token},
            json={"values": rows},
            timeout=timeout,
        )
        resp.raise_for_status()
        return dict(resp.json())
