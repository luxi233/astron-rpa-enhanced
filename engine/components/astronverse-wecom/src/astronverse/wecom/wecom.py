"""WeCom (企业微信) Open API & group webhook bot atomics for AstronRPA."""

from __future__ import annotations

from typing import Any

import requests
from astronverse.actionlib.atomic import atomicMg

WECOM_API_BASE = "https://qyapi.weixin.qq.com/cgi-bin"


def _check_wecom_response(resp: requests.Response) -> dict[str, Any]:
    resp.raise_for_status()
    payload = resp.json()
    errcode = payload.get("errcode", 0)
    if errcode not in {0, None}:
        raise RuntimeError(f"WeCom API error (errcode={errcode}): {payload.get('errmsg', payload)}")
    return payload


class WeCom:
    """WeCom (企业微信) enterprise messaging, webhook bot, contacts, and approval atomics."""

    @staticmethod
    @atomicMg.atomic(
        "WeCom",
        inputList=[
            atomicMg.param("corp_id", types="Str"),
            atomicMg.param("corp_secret", types="Str"),
            atomicMg.param("base_url", types="Str", required=False),
        ],
        outputList=[atomicMg.param("access_token", types="Str")],
    )
    def get_access_token(
        corp_id: str,
        corp_secret: str,
        base_url: str = WECOM_API_BASE,
        timeout: int = 15,
    ) -> str:
        """Obtain a WeCom enterprise application ``access_token``."""
        url = f"{base_url.rstrip('/')}/gettoken"
        resp = requests.get(url, params={"corpid": corp_id, "corpsecret": corp_secret}, timeout=timeout)
        return str(_check_wecom_response(resp)["access_token"])

    @staticmethod
    @atomicMg.atomic(
        "WeCom",
        inputList=[
            atomicMg.param("webhook_url", types="Str"),
            atomicMg.param("content", types="Str"),
            atomicMg.param("mentioned_list", types="List", required=False),
            atomicMg.param("mentioned_mobile_list", types="List", required=False),
        ],
        outputList=[atomicMg.param("response", types="Dict")],
    )
    def send_webhook_text(
        webhook_url: str,
        content: str,
        mentioned_list: list[str] | None = None,
        mentioned_mobile_list: list[str] | None = None,
        timeout: int = 15,
    ) -> dict[str, Any]:
        """Send a plain-text message via a WeCom group robot webhook."""
        text_obj: dict[str, Any] = {"content": content}
        if mentioned_list:
            text_obj["mentioned_list"] = list(mentioned_list)
        if mentioned_mobile_list:
            text_obj["mentioned_mobile_list"] = list(mentioned_mobile_list)
        resp = requests.post(webhook_url, json={"msgtype": "text", "text": text_obj}, timeout=timeout)
        return _check_wecom_response(resp)

    @staticmethod
    @atomicMg.atomic(
        "WeCom",
        inputList=[
            atomicMg.param("webhook_url", types="Str"),
            atomicMg.param("markdown_content", types="Str"),
        ],
        outputList=[atomicMg.param("response", types="Dict")],
    )
    def send_webhook_markdown(
        webhook_url: str,
        markdown_content: str,
        timeout: int = 15,
    ) -> dict[str, Any]:
        """Send a Markdown message via a WeCom group robot webhook."""
        body = {"msgtype": "markdown", "markdown": {"content": markdown_content}}
        resp = requests.post(webhook_url, json=body, timeout=timeout)
        return _check_wecom_response(resp)

    @staticmethod
    @atomicMg.atomic(
        "WeCom",
        inputList=[
            atomicMg.param("access_token", types="Str"),
            atomicMg.param("agent_id", types="Int"),
            atomicMg.param("content", types="Str"),
            atomicMg.param("touser", types="Str", required=False),
            atomicMg.param("toparty", types="Str", required=False),
            atomicMg.param("msg_type", types="Str", required=False),
        ],
        outputList=[atomicMg.param("send_result", types="Dict")],
    )
    def send_app_message(
        access_token: str,
        agent_id: int,
        content: str,
        touser: str = "@all",
        toparty: str = "",
        msg_type: str = "text",
        base_url: str = WECOM_API_BASE,
        timeout: int = 15,
    ) -> dict[str, Any]:
        """Send an enterprise application message to users or departments."""
        url = f"{base_url.rstrip('/')}/message/send"
        body: dict[str, Any] = {
            "touser": touser,
            "toparty": toparty,
            "msgtype": msg_type,
            "agentid": int(agent_id),
            msg_type: {"content": content},
        }
        resp = requests.post(url, params={"access_token": access_token}, json=body, timeout=timeout)
        return _check_wecom_response(resp)

    @staticmethod
    @atomicMg.atomic(
        "WeCom",
        inputList=[
            atomicMg.param("access_token", types="Str"),
            atomicMg.param("mobile", types="Str"),
        ],
        outputList=[atomicMg.param("userid", types="Str")],
    )
    def get_userid_by_mobile(
        access_token: str,
        mobile: str,
        base_url: str = WECOM_API_BASE,
        timeout: int = 15,
    ) -> str:
        """Look up a WeCom enterprise user ID by mobile number."""
        url = f"{base_url.rstrip('/')}/user/getuserid"
        resp = requests.post(url, params={"access_token": access_token}, json={"mobile": mobile}, timeout=timeout)
        return str(_check_wecom_response(resp).get("userid", ""))

    @staticmethod
    @atomicMg.atomic(
        "WeCom",
        inputList=[
            atomicMg.param("access_token", types="Str"),
            atomicMg.param("sp_no", types="Str"),
        ],
        outputList=[atomicMg.param("approval_info", types="Dict")],
    )
    def get_approval_detail(
        access_token: str,
        sp_no: str,
        base_url: str = WECOM_API_BASE,
        timeout: int = 15,
    ) -> dict[str, Any]:
        """Fetch details of a WeCom OA approval request by approval number (``sp_no``)."""
        url = f"{base_url.rstrip('/')}/oa/getapprovaldetail"
        resp = requests.post(url, params={"access_token": access_token}, json={"sp_no": sp_no}, timeout=timeout)
        return dict(_check_wecom_response(resp).get("info", {}))
