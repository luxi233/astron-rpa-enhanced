"""Email provider IMAP/SMTP auto-discovery presets + clean-room Exchange Web Services (EWS) SOAP client."""

from __future__ import annotations

import base64
import xml.etree.ElementTree as ET
from collections.abc import Callable
from typing import Any
from xml.sax.saxutils import escape

import requests
from astronverse.actionlib.atomic import atomicMg

EMAIL_PROVIDER_PRESETS: dict[str, dict[str, Any]] = {
    "qq.com": {"provider": "QQ Mail", "imap_host": "imap.qq.com", "imap_port": 993, "smtp_host": "smtp.qq.com", "smtp_port": 465, "ssl": True},
    "foxmail.com": {"provider": "Foxmail (QQ)", "imap_host": "imap.qq.com", "imap_port": 993, "smtp_host": "smtp.qq.com", "smtp_port": 465, "ssl": True},
    "exmail.qq.com": {"provider": "WeCom / Tencent Exmail", "imap_host": "imap.exmail.qq.com", "imap_port": 993, "smtp_host": "smtp.exmail.qq.com", "smtp_port": 465, "ssl": True},
    "163.com": {"provider": "NetEase 163", "imap_host": "imap.163.com", "imap_port": 993, "smtp_host": "smtp.163.com", "smtp_port": 465, "ssl": True},
    "126.com": {"provider": "NetEase 126", "imap_host": "imap.126.com", "imap_port": 993, "smtp_host": "smtp.126.com", "smtp_port": 465, "ssl": True},
    "yeah.net": {"provider": "NetEase Yeah", "imap_host": "imap.yeah.net", "imap_port": 993, "smtp_host": "smtp.yeah.net", "smtp_port": 465, "ssl": True},
    "qiye.163.com": {"provider": "NetEase Enterprise Mail", "imap_host": "imaphz.qiye.163.com", "imap_port": 993, "smtp_host": "smtphz.qiye.163.com", "smtp_port": 465, "ssl": True},
    "aliyun.com": {"provider": "Aliyun Mail", "imap_host": "imap.aliyun.com", "imap_port": 993, "smtp_host": "smtp.aliyun.com", "smtp_port": 465, "ssl": True},
    "qiye.aliyun.com": {"provider": "Alimail Enterprise", "imap_host": "imap.qiye.aliyun.com", "imap_port": 993, "smtp_host": "smtp.qiye.aliyun.com", "smtp_port": 465, "ssl": True},
    "feishu.cn": {"provider": "Feishu Mail", "imap_host": "imap.feishu.cn", "imap_port": 993, "smtp_host": "smtp.feishu.cn", "smtp_port": 465, "ssl": True},
    "dingtalk.com": {"provider": "DingTalk Mail", "imap_host": "imap.qiye.aliyun.com", "imap_port": 993, "smtp_host": "smtp.qiye.aliyun.com", "smtp_port": 465, "ssl": True},
    "sina.com": {"provider": "Sina Mail", "imap_host": "imap.sina.com", "imap_port": 993, "smtp_host": "smtp.sina.com", "smtp_port": 465, "ssl": True},
    "sohu.com": {"provider": "Sohu Mail", "imap_host": "imap.sohu.com", "imap_port": 993, "smtp_host": "smtp.sohu.com", "smtp_port": 465, "ssl": True},
    "139.com": {"provider": "China Mobile 139", "imap_host": "imap.139.com", "imap_port": 993, "smtp_host": "smtp.139.com", "smtp_port": 465, "ssl": True},
    "189.cn": {"provider": "China Telecom 189", "imap_host": "imap.189.cn", "imap_port": 993, "smtp_host": "smtp.189.cn", "smtp_port": 465, "ssl": True},
    "gmail.com": {"provider": "Gmail", "imap_host": "imap.gmail.com", "imap_port": 993, "smtp_host": "smtp.gmail.com", "smtp_port": 465, "ssl": True},
    "outlook.com": {"provider": "Outlook / Microsoft 365", "imap_host": "outlook.office365.com", "imap_port": 993, "smtp_host": "smtp.office365.com", "smtp_port": 587, "ssl": False, "starttls": True},
    "hotmail.com": {"provider": "Hotmail / Microsoft 365", "imap_host": "outlook.office365.com", "imap_port": 993, "smtp_host": "smtp.office365.com", "smtp_port": 587, "ssl": False, "starttls": True},
    "icloud.com": {"provider": "Apple iCloud", "imap_host": "imap.mail.me.com", "imap_port": 993, "smtp_host": "smtp.mail.me.com", "smtp_port": 587, "ssl": False, "starttls": True},
    "yahoo.com": {"provider": "Yahoo Mail", "imap_host": "imap.mail.yahoo.com", "imap_port": 993, "smtp_host": "smtp.mail.yahoo.com", "smtp_port": 465, "ssl": True},
    "zoho.com": {"provider": "Zoho Mail", "imap_host": "imap.zoho.com", "imap_port": 993, "smtp_host": "smtp.zoho.com", "smtp_port": 465, "ssl": True},
}

_MX_PATTERN_MAP: list[tuple[str, str]] = [
    ("mxbiz", "exmail.qq.com"),
    ("qiye.aliyun", "qiye.aliyun.com"),
    ("feishu.cn", "feishu.cn"),
    ("qiye.163.com", "qiye.163.com"),
    ("mxmail.netease", "163.com"),
    ("google.com", "gmail.com"),
    ("outlook.com", "outlook.com"),
]


def _strip_ns(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _ews_basic_headers(username: str, password: str) -> dict[str, str]:
    token = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
    return {
        "Content-Type": "text/xml; charset=utf-8",
        "Authorization": f"Basic {token}",
    }


class EmailEnterpriseExt:
    """Zero-config email server auto-discovery and enterprise Exchange Web Services (EWS) atomics."""

    @staticmethod
    @atomicMg.atomic(
        "EmailEnterpriseExt",
        inputList=[
            atomicMg.param("email_address", types="Str"),
            atomicMg.param("mx_host", types="Str", required=False),
        ],
        outputList=[atomicMg.param("mail_config", types="Dict")],
    )
    def discover_email_settings(email_address: str, mx_host: str = "") -> dict[str, Any]:
        """Auto-discover IMAP/SMTP host, ports, and SSL/TLS settings from an email address or MX record."""
        addr = str(email_address or "").strip().lower()
        domain = addr.split("@", 1)[-1] if "@" in addr else addr
        mx = str(mx_host or "").strip().lower()

        if domain in EMAIL_PROVIDER_PRESETS:
            return {"matched": True, "source": "domain_preset", "domain": domain, **EMAIL_PROVIDER_PRESETS[domain]}
        for needle, preset_key in _MX_PATTERN_MAP:
            if (mx and needle in mx) or (domain and needle in domain):
                return {"matched": True, "source": "mx_pattern", "domain": domain, **EMAIL_PROVIDER_PRESETS[preset_key]}
        if domain:
            return {
                "matched": False,
                "source": "heuristic_fallback",
                "domain": domain,
                "provider": f"Custom ({domain})",
                "imap_host": f"imap.{domain}",
                "imap_port": 993,
                "smtp_host": f"smtp.{domain}",
                "smtp_port": 465,
                "ssl": True,
            }
        raise ValueError("email_address is required")

    @staticmethod
    @atomicMg.atomic(
        "EmailEnterpriseExt",
        inputList=[
            atomicMg.param("ews_url", types="Str"),
            atomicMg.param("username", types="Str"),
            atomicMg.param("password", types="Str"),
            atomicMg.param("folder", types="Str", required=False),
            atomicMg.param("max_count", types="Int", required=False),
            atomicMg.param("timeout", types="Float", required=False),
        ],
        outputList=[atomicMg.param("messages_result", types="Dict")],
    )
    def ews_list_messages(
        ews_url: str,
        username: str,
        password: str,
        folder: str = "inbox",
        max_count: int = 20,
        timeout: float = 30.0,
        _http_post: Callable[[str, bytes, dict[str, str]], tuple[int, str]] | None = None,
    ) -> dict[str, Any]:
        """Fetch messages from an enterprise Microsoft Exchange Server via standard EWS SOAP FindItem."""
        limit = max(1, min(int(max_count), 200))
        fid = escape(str(folder or "inbox").strip().lower())
        xml_body = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/" '
            'xmlns:t="http://schemas.microsoft.com/exchange/services/2006/types" '
            'xmlns:m="http://schemas.microsoft.com/exchange/services/2006/messages">'
            "<soap:Body>"
            '<m:FindItem Traversal="Shallow">'
            "<m:ItemShape><t:BaseShape>Default</t:BaseShape></m:ItemShape>"
            f'<m:IndexedPageItemView MaxEntriesReturned="{limit}" Offset="0" BasePoint="Beginning"/>'
            f'<m:ParentFolderIds><t:DistinguishedFolderId Id="{fid}"/></m:ParentFolderIds>'
            "</m:FindItem>"
            "</soap:Body></soap:Envelope>"
        )
        headers = _ews_basic_headers(username, password)
        if _http_post is not None:
            status, raw = _http_post(ews_url, xml_body.encode("utf-8"), headers)
        else:
            resp = requests.post(ews_url, data=xml_body.encode("utf-8"), headers=headers, timeout=float(timeout))
            status, raw = int(resp.status_code), resp.text

        messages: list[dict[str, Any]] = []
        if raw.strip():
            root = ET.fromstring(raw)
            for elem in root.iter():
                if _strip_ns(elem.tag) == "Message":
                    msg: dict[str, Any] = {"item_id": "", "subject": "", "from": "", "date_received": "", "is_read": False}
                    for ch in elem:
                        tag = _strip_ns(ch.tag)
                        if tag == "ItemId":
                            msg["item_id"] = ch.attrib.get("Id", "")
                        elif tag == "Subject":
                            msg["subject"] = (ch.text or "").strip()
                        elif tag == "DateTimeReceived":
                            msg["date_received"] = (ch.text or "").strip()
                        elif tag == "IsRead":
                            msg["is_read"] = (ch.text or "").strip().lower() == "true"
                        elif tag == "From":
                            for sub in ch.iter():
                                if _strip_ns(sub.tag) == "EmailAddress":
                                    msg["from"] = (sub.text or "").strip()
                    messages.append(msg)
        return {"ok": 200 <= status < 300, "status_code": status, "count": len(messages), "messages": messages}

    @staticmethod
    @atomicMg.atomic(
        "EmailEnterpriseExt",
        inputList=[
            atomicMg.param("ews_url", types="Str"),
            atomicMg.param("username", types="Str"),
            atomicMg.param("password", types="Str"),
            atomicMg.param("to_list", types="List"),
            atomicMg.param("subject", types="Str"),
            atomicMg.param("body", types="Str"),
            atomicMg.param("body_type", types="Str", required=False),
            atomicMg.param("timeout", types="Float", required=False),
        ],
        outputList=[atomicMg.param("send_result", types="Dict")],
    )
    def ews_send_email(
        ews_url: str,
        username: str,
        password: str,
        to_list: list[str],
        subject: str,
        body: str,
        body_type: str = "Text",
        timeout: float = 30.0,
        _http_post: Callable[[str, bytes, dict[str, str]], tuple[int, str]] | None = None,
    ) -> dict[str, Any]:
        """Send an email through Microsoft Exchange Server via standard EWS SOAP CreateItem."""
        recipients = [str(r).strip() for r in (to_list or []) if str(r).strip()]
        if not recipients:
            raise ValueError("to_list must contain at least one recipient")
        rcpt_xml = "".join(
            f"<t:Mailbox><t:EmailAddress>{escape(r)}</t:EmailAddress></t:Mailbox>" for r in recipients
        )
        bt = "HTML" if str(body_type).strip().upper() == "HTML" else "Text"
        xml_body = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/" '
            'xmlns:t="http://schemas.microsoft.com/exchange/services/2006/types" '
            'xmlns:m="http://schemas.microsoft.com/exchange/services/2006/messages">'
            "<soap:Body>"
            '<m:CreateItem MessageDisposition="SendAndSaveCopy">'
            "<m:Items><t:Message>"
            f"<t:Subject>{escape(str(subject or ''))}</t:Subject>"
            f'<t:Body BodyType="{bt}">{escape(str(body or ""))}</t:Body>'
            f"<t:ToRecipients>{rcpt_xml}</t:ToRecipients>"
            "</t:Message></m:Items>"
            "</m:CreateItem>"
            "</soap:Body></soap:Envelope>"
        )
        headers = _ews_basic_headers(username, password)
        if _http_post is not None:
            status, raw = _http_post(ews_url, xml_body.encode("utf-8"), headers)
        else:
            resp = requests.post(ews_url, data=xml_body.encode("utf-8"), headers=headers, timeout=float(timeout))
            status, raw = int(resp.status_code), resp.text
        ok = (200 <= status < 300) and ('ResponseClass="Error"' not in raw)
        return {"ok": ok, "status_code": status, "recipients": recipients, "raw_xml": raw[:500]}
