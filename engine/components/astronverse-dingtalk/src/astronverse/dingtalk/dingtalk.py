"""DingTalk group webhook bot and enterprise Open API atomic operations."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import time
import urllib.parse
from typing import Any

import requests
from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta
from astronverse.actionlib.atomic import atomicMg

DINGTALK_OAPI_BASE = "https://oapi.dingtalk.com"
DINGTALK_NEW_API_BASE = "https://api.dingtalk.com"
DINGTALK_OTO_BATCH_LIMIT = 20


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


def _normalize_user_ids(user_ids: Any) -> list[str]:
    """将单个 userId、逗号/分号/换行分隔字符串或列表标准化为去重后的 userId 列表。"""
    raw_items: list[str] = []
    if isinstance(user_ids, (list, tuple, set)):
        for item in user_ids:
            raw_items.extend(re.split(r"[,;\n\r]+", str(item or "")))
    elif user_ids is not None:
        raw_items.extend(re.split(r"[,;\n\r]+", str(user_ids)))

    result: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        uid = item.strip()
        if uid and uid not in seen:
            seen.add(uid)
            result.append(uid)
    return result


def _request_robot_access_token(
    app_key: str,
    app_secret: str,
    base_url: str = DINGTALK_NEW_API_BASE,
    oapi_base_url: str = DINGTALK_OAPI_BASE,
    timeout: int = 15,
) -> tuple[str, int]:
    """优先通过新版 /v1.0/oauth2/accessToken 获取令牌，失败时自动降级旧版 /gettoken。"""
    new_url = f"{base_url.rstrip('/')}/v1.0/oauth2/accessToken"
    try:
        resp = requests.post(
            new_url,
            json={"appKey": app_key, "appSecret": app_secret},
            timeout=timeout,
        )
        resp.raise_for_status()
        data = resp.json()
        token = str(data.get("accessToken") or "").strip()
        if token:
            expire_in = int(data.get("expireIn") or 7200)
            return token, expire_in
    except Exception:
        pass

    legacy_url = f"{oapi_base_url.rstrip('/')}/gettoken"
    legacy_resp = requests.get(
        legacy_url,
        params={"appkey": app_key, "appsecret": app_secret},
        timeout=timeout,
    )
    legacy_data = _check_dingtalk_response(legacy_resp)
    token = str(legacy_data.get("access_token") or "").strip()
    if not token:
        raise RuntimeError("DingTalk failed to return access_token")
    expire_in = int(legacy_data.get("expires_in") or 7200)
    return token, expire_in


def _ensure_robot_token(ding_robot: dict[str, Any], timeout: int = 15) -> str:
    """校验机器人连接对象并在令牌临期时自动刷新。"""
    if not isinstance(ding_robot, dict):
        raise ValueError("ding_robot 必须是「建立钉钉机器人连接」返回的字典对象")
    token = str(ding_robot.get("access_token") or "").strip()
    expires_at = float(ding_robot.get("expires_at") or 0)
    app_key = str(ding_robot.get("app_key") or "").strip()
    app_secret = str(ding_robot.get("app_secret") or "").strip()

    if (not token or (expires_at > 0 and time.time() >= expires_at - 60)) and app_key and app_secret:
        token, expire_in = _request_robot_access_token(
            app_key=app_key,
            app_secret=app_secret,
            base_url=str(ding_robot.get("base_url") or DINGTALK_NEW_API_BASE),
            oapi_base_url=str(ding_robot.get("oapi_base_url") or DINGTALK_OAPI_BASE),
            timeout=timeout,
        )
        ding_robot["access_token"] = token
        ding_robot["expires_at"] = time.time() + expire_in

    if not token:
        raise ValueError("钉钉机器人连接对象缺少有效的 access_token")
    return token


def _upload_dingtalk_media(
    access_token: str,
    file_path: str,
    media_type: str = "image",
    oapi_base_url: str = DINGTALK_OAPI_BASE,
    timeout: int = 30,
) -> str:
    """上传本地图片或文件到钉钉媒体接口，返回 media_id。"""
    url = f"{oapi_base_url.rstrip('/')}/media/upload"
    filename = os.path.basename(file_path)
    with open(file_path, "rb") as fp:
        resp = requests.post(
            url,
            params={"access_token": access_token, "type": media_type},
            files={"media": (filename, fp)},
            timeout=timeout,
        )
    data = _check_dingtalk_response(resp)
    media_id = str(data.get("media_id") or "").strip()
    if not media_id:
        raise RuntimeError(f"DingTalk media upload did not return media_id: {data}")
    return media_id


def _build_robot_msg_payload(
    msg_type: str,
    content: str,
    title: str,
    pic_url: str,
    message_url: str,
    single_title: str,
    msg_key: str,
    access_token: str,
    oapi_base_url: str,
    timeout: int,
) -> tuple[str, dict[str, Any]]:
    """根据消息类型构造钉钉官方单聊机器人 (msgKey, msgParam)。"""
    mtype = str(msg_type or "text").strip().lower()

    if mtype in ("text", "sampletext"):
        return "sampleText", {"content": content}

    if mtype in ("markdown", "samplemarkdown"):
        resolved_title = title or (content.splitlines()[0][:30] if content else "通知")
        return "sampleMarkdown", {"title": resolved_title, "text": content}

    if mtype in ("image", "sampleimagemsg"):
        photo_ref = str(content or pic_url).strip()
        if not photo_ref:
            raise ValueError("图片消息必须在 content 或 pic_url 中提供本地图片路径、图片 URL 或 mediaId")
        if os.path.isfile(photo_ref):
            photo_ref = _upload_dingtalk_media(
                access_token=access_token,
                file_path=photo_ref,
                media_type="image",
                oapi_base_url=oapi_base_url,
                timeout=max(timeout, 30),
            )
        return "sampleImageMsg", {"photoURL": photo_ref}

    if mtype in ("link", "samplelink"):
        return "sampleLink", {
            "text": content,
            "title": title or "链接消息",
            "picUrl": pic_url,
            "messageUrl": message_url,
        }

    if mtype in ("action_card", "actioncard", "sampleactioncard"):
        return "sampleActionCard", {
            "title": title or "卡片消息",
            "text": content,
            "singleTitle": single_title or "查看详情",
            "singleURL": message_url,
        }

    if mtype in ("file", "samplefile"):
        file_ref = str(content or "").strip()
        if not file_ref:
            raise ValueError("文件消息必须在 content 中提供本地文件路径或已上传的 mediaId")
        if os.path.isfile(file_ref):
            file_name = title or os.path.basename(file_ref)
            ext = os.path.splitext(file_name)[1].lstrip(".").lower() or "file"
            media_id = _upload_dingtalk_media(
                access_token=access_token,
                file_path=file_ref,
                media_type="file",
                oapi_base_url=oapi_base_url,
                timeout=max(timeout, 30),
            )
        else:
            media_id = file_ref
            file_name = title or "file"
            ext = os.path.splitext(file_name)[1].lstrip(".").lower() or "file"
        return "sampleFile", {"mediaId": media_id, "fileName": file_name, "fileType": ext}

    if mtype == "raw":
        if not msg_key:
            raise ValueError("msg_type='raw' 时必须提供 msg_key")
        parsed = (
            json.loads(content)
            if isinstance(content, str) and content.strip()
            else (content if isinstance(content, dict) else {})
        )
        return msg_key, parsed

    raise ValueError(f"不支持的钉钉机器人单聊消息类型: {msg_type}")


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

    @staticmethod
    @atomicMg.atomic(
        "DingTalk",
        inputList=[
            atomicMg.param("app_key", types="Str"),
            atomicMg.param(
                "app_secret",
                types="Str",
                formType=AtomicFormTypeMeta(AtomicFormType.DEFAULTPASSWORD.value),
            ),
            atomicMg.param("robot_code", types="Str", required=False),
            atomicMg.param("base_url", types="Str", required=False),
            atomicMg.param("oapi_base_url", types="Str", required=False),
            atomicMg.param("timeout", types="Int", required=False),
        ],
        outputList=[atomicMg.param("ding_robot", types="Dict")],
    )
    def connect_robot(
        app_key: str,
        app_secret: str,
        robot_code: str = "",
        base_url: str = DINGTALK_NEW_API_BASE,
        oapi_base_url: str = DINGTALK_OAPI_BASE,
        timeout: int = 15,
    ) -> dict[str, Any]:
        """建立钉钉企业内部应用机器人连接，返回可复用的机器人连接对象（支持令牌自动刷新）。"""
        app_key_clean = str(app_key or "").strip()
        app_secret_clean = str(app_secret or "").strip()
        if not app_key_clean or not app_secret_clean:
            raise ValueError("app_key 与 app_secret 不能为空")

        token, expire_in = _request_robot_access_token(
            app_key=app_key_clean,
            app_secret=app_secret_clean,
            base_url=base_url,
            oapi_base_url=oapi_base_url,
            timeout=timeout,
        )
        return {
            "app_key": app_key_clean,
            "app_secret": app_secret_clean,
            "robot_code": str(robot_code or "").strip() or app_key_clean,
            "access_token": token,
            "expires_at": time.time() + expire_in,
            "base_url": base_url.rstrip("/"),
            "oapi_base_url": oapi_base_url.rstrip("/"),
            "timeout": int(timeout),
        }

    @staticmethod
    @atomicMg.atomic(
        "DingTalk",
        inputList=[
            atomicMg.param("ding_robot", types="Dict"),
            atomicMg.param("user_ids", types="Any"),
            atomicMg.param(
                "msg_type",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.SELECT.value,
                    params={
                        "filters": [
                            {"label": "文本 (text)", "value": "text"},
                            {"label": "Markdown (markdown)", "value": "markdown"},
                            {"label": "图片 (image)", "value": "image"},
                            {"label": "链接 (link)", "value": "link"},
                            {"label": "卡片消息 (action_card)", "value": "action_card"},
                            {"label": "文件 (file)", "value": "file"},
                            {"label": "自定义模板 (raw)", "value": "raw"},
                        ]
                    },
                ),
                required=False,
            ),
            atomicMg.param("content", types="Str", required=False),
            atomicMg.param("title", types="Str", required=False),
            atomicMg.param("pic_url", types="Str", required=False),
            atomicMg.param("message_url", types="Str", required=False),
            atomicMg.param("single_title", types="Str", required=False),
            atomicMg.param("msg_key", types="Str", required=False),
            atomicMg.param("timeout", types="Int", required=False),
        ],
        outputList=[atomicMg.param("response", types="Dict")],
    )
    def send_robot_single_chat(
        ding_robot: dict[str, Any],
        user_ids: Any,
        msg_type: str = "text",
        content: str = "",
        title: str = "",
        pic_url: str = "",
        message_url: str = "",
        single_title: str = "查看详情",
        msg_key: str = "",
        timeout: int = 15,
    ) -> dict[str, Any]:
        """使用钉钉企业内部应用机器人向指定员工批量发送单聊消息（自动按每批20人分片）。"""
        normalized_users = _normalize_user_ids(user_ids)
        if not normalized_users:
            raise ValueError("user_ids 不能为空，请提供至少一个钉钉员工 userId")

        effective_timeout = int(timeout or ding_robot.get("timeout") or 15)
        access_token = _ensure_robot_token(ding_robot, timeout=effective_timeout)
        robot_code = str(ding_robot.get("robot_code") or ding_robot.get("app_key") or "").strip()
        if not robot_code:
            raise ValueError("钉钉机器人连接对象缺少 robot_code / app_key")

        base_url = str(ding_robot.get("base_url") or DINGTALK_NEW_API_BASE).rstrip("/")
        oapi_base_url = str(ding_robot.get("oapi_base_url") or DINGTALK_OAPI_BASE).rstrip("/")

        resolved_key, msg_param = _build_robot_msg_payload(
            msg_type=msg_type,
            content=content,
            title=title,
            pic_url=pic_url,
            message_url=message_url,
            single_title=single_title,
            msg_key=msg_key,
            access_token=access_token,
            oapi_base_url=oapi_base_url,
            timeout=effective_timeout,
        )

        url = f"{base_url}/v1.0/robot/oToMessages/batchSend"
        headers = {
            "x-acs-dingtalk-access-token": access_token,
            "Content-Type": "application/json",
        }
        msg_param_str = json.dumps(msg_param, ensure_ascii=False)

        query_keys: list[str] = []
        invalid_staff_ids: list[str] = []
        flow_controlled_ids: list[str] = []

        for i in range(0, len(normalized_users), DINGTALK_OTO_BATCH_LIMIT):
            batch = normalized_users[i : i + DINGTALK_OTO_BATCH_LIMIT]
            body = {
                "robotCode": robot_code,
                "userIds": batch,
                "msgKey": resolved_key,
                "msgParam": msg_param_str,
            }
            resp = requests.post(url, headers=headers, json=body, timeout=effective_timeout)
            resp.raise_for_status()
            data = resp.json()
            if data.get("processQueryKey"):
                query_keys.append(str(data["processQueryKey"]))
            invalid_staff_ids.extend(data.get("invalidStaffIdList") or [])
            flow_controlled_ids.extend(data.get("flowControlledStaffIdList") or [])

        return {
            "processQueryKey": query_keys[0] if query_keys else "",
            "processQueryKeys": query_keys,
            "invalidStaffIdList": invalid_staff_ids,
            "flowControlledStaffIdList": flow_controlled_ids,
            "sentUserCount": len(normalized_users) - len(invalid_staff_ids) - len(flow_controlled_ids),
            "msgKey": resolved_key,
        }
