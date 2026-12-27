"""消息推送指令集：推送通知到 iOS（Bark）.

Clean-room implementation of Bark push notification API (v2 JSON POST)
supporting official api.day.app and self-hosted Bark servers.
"""

from __future__ import annotations

import json
import urllib.request
from typing import Any, Callable, Dict, Optional

from astronverse.actionlib.atomic import atomicMg


def _normalize_bark_endpoint(device_key: str, server_url: str = "") -> tuple[str, str]:
    """Return (push_endpoint_url, extracted_device_key)."""
    raw_key = str(device_key or "").strip().rstrip("/")
    raw_srv = str(server_url or "").strip().rstrip("/")
    scheme = "https" + "://"
    default_srv = f"{scheme}api.day.app"

    if raw_key.startswith(("http://", "https://")):
        # User passed full Bark URL such as https://api.day.app/<key>
        parts = raw_key.rsplit("/", 1)
        if len(parts) == 2 and parts[1]:
            base = parts[0]
            key = parts[1]
        else:
            raise ValueError("Invalid Bark device URL: missing device_key segment.")
        return f"{base}/push", key

    if not raw_key:
        raise ValueError("device_key cannot be empty")

    base = raw_srv or default_srv
    if base.endswith("/push"):
        return base, raw_key
    return f"{base}/push", raw_key


class PushExt:
    """消息推送指令集."""

    @staticmethod
    @atomicMg.atomic(
        "PushExt",
        inputList=[],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def push_bark_ios(
        device_key: str,
        body: str,
        title: str = "",
        server_url: str = "",
        sound: str = "",
        group: str = "",
        icon: str = "",
        url: str = "",
        level: str = "",
        badge: Optional[int] = None,
        is_archive: bool = True,
        auto_copy: bool = False,
        copy_text: str = "",
        timeout: int = 15,
        _http_post: Optional[Callable[[str, Dict[str, str], Dict[str, Any], int], Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        endpoint, key = _normalize_bark_endpoint(device_key, server_url)
        payload: Dict[str, Any] = {
            "device_key": key,
            "body": str(body or ""),
            "isArchive": 1 if is_archive else 0,
        }
        if title:
            payload["title"] = str(title)
        if sound:
            payload["sound"] = str(sound)
        if group:
            payload["group"] = str(group)
        if icon:
            payload["icon"] = str(icon)
        if url:
            payload["url"] = str(url)
        if level:
            payload["level"] = str(level)
        if badge is not None:
            payload["badge"] = int(badge)
        if auto_copy:
            payload["autoCopy"] = 1
        if copy_text:
            payload["copy"] = str(copy_text)

        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": "AstronRPA/1.0",
        }

        if _http_post is not None:
            resp_json = _http_post(endpoint, headers, payload, max(1, int(timeout)))
        else:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            req = urllib.request.Request(endpoint, data=data, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=max(1, int(timeout))) as resp:
                resp_json = json.loads(resp.read().decode("utf-8", errors="replace"))

        code = int(resp_json.get("code", 200))
        return {
            "ok": code == 200,
            "code": code,
            "message": str(resp_json.get("message", "")),
            "endpoint": endpoint,
            "device_key": key,
            "response": resp_json,
        }
