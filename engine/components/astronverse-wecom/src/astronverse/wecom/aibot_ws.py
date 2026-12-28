"""WeCom (企业微信) AI Bot WebSocket long-connection client and atomic helpers.

Clean-room implementation of WeCom's public AI Bot WebSocket protocol
(``wss://openws.work.weixin.qq.com``), supporting authentication subscribe,
heartbeat ping/pong, exponential backoff reconnect, message/event dispatch,
streaming Markdown replies, and interactive template cards without needing a
public IP or reverse proxy.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests
from astronverse.actionlib.atomic import atomicMg
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

logger = logging.getLogger(__name__)

WECOM_AIBOT_WS_URL = "wss://openws.work.weixin.qq.com"


class WeComWsCmd:
    """WeCom AI Bot WebSocket protocol command names."""

    SUBSCRIBE = "aibot_subscribe"
    PING = "ping"
    RESPOND_MSG = "aibot_respond_msg"
    RESPOND_WELCOME = "aibot_respond_welcome_msg"
    RESPOND_UPDATE = "aibot_respond_update_msg"
    SEND_MSG = "aibot_send_msg"
    MSG_CALLBACK = "aibot_msg_callback"
    EVENT_CALLBACK = "aibot_event_callback"


@dataclass
class WeComBotWsOptions:
    bot_id: str
    secret: str
    ws_url: str = WECOM_AIBOT_WS_URL
    heartbeat_interval: float = 30.0
    reconnect_base_delay: float = 1.5
    max_reconnect_delay: float = 60.0
    max_reconnect_attempts: int = -1


def generate_req_id(prefix: str = "astron") -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


def build_subscribe_frame(bot_id: str, secret: str, req_id: str = "") -> dict[str, Any]:
    """Build the ``aibot_subscribe`` authentication frame."""
    return {
        "cmd": WeComWsCmd.SUBSCRIBE,
        "headers": {"req_id": req_id or generate_req_id("sub")},
        "body": {"bot_id": bot_id, "secret": secret},
    }


def build_stream_reply_body(
    stream_id: str,
    content: str,
    finish: bool = True,
    msg_item: list[dict[str, Any]] | None = None,
    template_card: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a WeCom AI Bot stream (or stream + template_card) reply body."""
    stream_obj: dict[str, Any] = {
        "id": stream_id or generate_req_id("stream"),
        "finish": bool(finish),
        "content": str(content),
    }
    if finish and msg_item:
        stream_obj["msg_item"] = list(msg_item)
    if template_card:
        return {
            "msgtype": "stream_with_template_card",
            "stream": stream_obj,
            "template_card": dict(template_card),
        }
    return {"msgtype": "stream", "stream": stream_obj}


def build_template_card_body(template_card: dict[str, Any]) -> dict[str, Any]:
    """Wrap a WeCom template_card dictionary into a reply body."""
    return {"msgtype": "template_card", "template_card": dict(template_card)}


def build_update_template_card_body(
    template_card: dict[str, Any],
    userids: list[str] | None = None,
) -> dict[str, Any]:
    """Build a WeCom ``aibot_respond_update_msg`` payload to update an already-sent interactive card."""
    body: dict[str, Any] = {
        "response_type": "update_template_card",
        "template_card": dict(template_card),
    }
    if userids:
        body["userids"] = [str(u) for u in userids if str(u).strip()]
    return body


def decrypt_wecom_media_bytes(encrypted_bytes: bytes, aes_key: str) -> bytes:
    """Decrypt WeCom AI Bot AES-256-CBC encrypted image/file media bytes using its base64 ``aeskey``."""
    raw_key_str = str(aes_key or "").strip()
    if not raw_key_str:
        raise ValueError("aes_key is required")
    pad = "=" * ((4 - len(raw_key_str) % 4) % 4)
    key = base64.b64decode(raw_key_str + pad)
    if len(key) != 32:
        raise ValueError(f"Expected 32-byte AES-256 key after base64 decode, got {len(key)} bytes")
    iv = key[:16]
    decryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    plain = decryptor.update(encrypted_bytes) + decryptor.finalize()
    if not plain:
        return b""
    # WeCom media uses PKCS#7 padding (1..32 bytes)
    pad_len = plain[-1]
    if 1 <= pad_len <= 32 and plain[-pad_len:] == bytes([pad_len]) * pad_len:
        return plain[:-pad_len]
    return plain


def parse_aibot_frame(frame: dict[str, Any]) -> dict[str, Any]:
    """Normalize an incoming WeCom AI Bot WebSocket callback frame."""
    cmd = str(frame.get("cmd") or "")
    headers = frame.get("headers") if isinstance(frame.get("headers"), dict) else {}
    body = frame.get("body") if isinstance(frame.get("body"), dict) else {}
    req_id = str(headers.get("req_id") or "")

    msg_type = str(body.get("msgtype") or "")
    text_content = ""
    if msg_type == "text":
        t = body.get("text")
        text_content = str(t.get("content", "") if isinstance(t, dict) else t or "").strip()
    elif msg_type == "mixed":
        items = (body.get("mixed") or {}).get("msg_item") or []
        parts = [str((it.get("text") or {}).get("content", "")) for it in items if isinstance(it, dict) and it.get("msgtype") == "text"]
        text_content = "\n".join(p.strip() for p in parts if p.strip())
    elif msg_type == "voice":
        v = body.get("voice")
        text_content = str(v.get("content", "") if isinstance(v, dict) else "").strip()

    from_info = body.get("from") if isinstance(body.get("from"), dict) else {}
    event_obj = body.get("event") if isinstance(body.get("event"), dict) else {}
    media_attachments: list[dict[str, str]] = []
    for mkey in ("image", "file", "video"):
        mobj = body.get(mkey)
        if isinstance(mobj, dict) and mobj.get("url"):
            media_attachments.append(
                {
                    "type": mkey,
                    "url": str(mobj.get("url") or ""),
                    "aeskey": str(mobj.get("aeskey") or ""),
                    "filename": str(mobj.get("filename") or ""),
                }
            )
    if msg_type == "mixed":
        for it in (body.get("mixed") or {}).get("msg_item") or []:
            if isinstance(it, dict) and it.get("msgtype") in {"image", "file"}:
                sub = it.get(it["msgtype"]) or {}
                if isinstance(sub, dict) and sub.get("url"):
                    media_attachments.append(
                        {
                            "type": str(it["msgtype"]),
                            "url": str(sub.get("url") or ""),
                            "aeskey": str(sub.get("aeskey") or ""),
                            "filename": str(sub.get("filename") or ""),
                        }
                    )

    return {
        "cmd": cmd,
        "req_id": req_id,
        "msg_id": str(body.get("msgid") or ""),
        "chat_id": str(body.get("chatid") or ""),
        "chat_type": str(body.get("chattype") or ""),
        "sender_id": str(from_info.get("userid") or body.get("userid") or ""),
        "msg_type": msg_type,
        "text": text_content,
        "media": media_attachments,
        "event_type": str(event_obj.get("eventtype") or body.get("eventtype") or ""),
        "raw": frame,
    }


class WeComBotWsRouter:
    """Routes normalized WeCom AI Bot WebSocket frames to callbacks."""

    def __init__(self) -> None:
        self._handlers: dict[str, list[Callable[[dict[str, Any]], Any]]] = {}

    def on(self, cmd_or_event: str, handler: Callable[[dict[str, Any]], Any]) -> None:
        self._handlers.setdefault(cmd_or_event, []).append(handler)

    def dispatch(self, frame: dict[str, Any]) -> list[dict[str, Any]]:
        normalized = parse_aibot_frame(frame)
        key = normalized["event_type"] or normalized["cmd"] or "message"
        handlers = (
            self._handlers.get(key, [])
            + (self._handlers.get(normalized["cmd"], []) if key != normalized["cmd"] else [])
            + self._handlers.get("*", [])
        )
        results: list[dict[str, Any]] = []
        for fn in handlers:
            try:
                results.append({"ok": True, "key": key, "result": fn(normalized)})
            except Exception as exc:
                logger.exception("WeCom AI Bot handler failed for %s", key)
                results.append({"ok": False, "key": key, "error": str(exc)})
        return results


class WeComBotWsClient:
    """Async WebSocket long-connection client for WeCom AI Bot."""

    def __init__(self, options: WeComBotWsOptions, router: WeComBotWsRouter | None = None) -> None:
        self.options = options
        self.router = router or WeComBotWsRouter()
        self._ws: Any = None
        self._stop_event: asyncio.Event | None = None

    async def send_frame(self, frame: dict[str, Any]) -> None:
        if self._ws is None:
            raise RuntimeError("WeCom AI Bot WebSocket is not connected.")
        await self._ws.send(json.dumps(frame, ensure_ascii=False))

    async def reply_stream(
        self,
        req_id: str,
        content: str,
        stream_id: str = "",
        finish: bool = True,
        template_card: dict[str, Any] | None = None,
    ) -> None:
        frame = {
            "cmd": WeComWsCmd.RESPOND_MSG,
            "headers": {"req_id": req_id},
            "body": build_stream_reply_body(
                stream_id=stream_id,
                content=content,
                finish=finish,
                template_card=template_card,
            ),
        }
        await self.send_frame(frame)

    async def reply_template_card(self, req_id: str, template_card: dict[str, Any]) -> None:
        frame = {
            "cmd": WeComWsCmd.RESPOND_MSG,
            "headers": {"req_id": req_id},
            "body": build_template_card_body(template_card),
        }
        await self.send_frame(frame)

    async def reply_stream_with_card(
        self,
        req_id: str,
        content: str,
        template_card: dict[str, Any],
        stream_id: str = "",
        finish: bool = True,
    ) -> None:
        """Send a streaming Markdown reply accompanied by an interactive template card."""
        await self.reply_stream(
            req_id=req_id,
            content=content,
            stream_id=stream_id,
            finish=finish,
            template_card=template_card,
        )

    async def update_template_card(
        self,
        req_id: str,
        template_card: dict[str, Any],
        userids: list[str] | None = None,
    ) -> None:
        """Update a previously sent interactive template card in place."""
        frame = {
            "cmd": WeComWsCmd.RESPOND_UPDATE,
            "headers": {"req_id": req_id},
            "body": build_update_template_card_body(template_card, userids=userids),
        }
        await self.send_frame(frame)

    async def reply_welcome(self, req_id: str, content: str) -> None:
        frame = {
            "cmd": WeComWsCmd.RESPOND_WELCOME,
            "headers": {"req_id": req_id},
            "body": {"msgtype": "text", "text": {"content": content}},
        }
        await self.send_frame(frame)

    def stop(self) -> None:
        if self._stop_event is not None:
            self._stop_event.set()

    async def run_forever(self, stop_flag: Callable[[], bool] | None = None) -> None:
        """Connect, subscribe, keep heartbeat alive, and dispatch callbacks until stopped."""
        try:
            import websockets
        except ImportError as exc:
            raise RuntimeError("企业微信智能机器人长连接依赖未安装，请执行 `pip install websockets`。") from exc

        self._stop_event = asyncio.Event()
        attempts = 0

        while not self._stop_event.is_set() and not (stop_flag and stop_flag()):
            try:
                async with websockets.connect(self.options.ws_url, ping_interval=None) as ws:
                    self._ws = ws
                    attempts = 0
                    await self.send_frame(build_subscribe_frame(self.options.bot_id, self.options.secret))

                    async def _heartbeat() -> None:
                        while not self._stop_event.is_set() and not (stop_flag and stop_flag()):
                            await asyncio.sleep(self.options.heartbeat_interval)
                            await self.send_frame(
                                {"cmd": WeComWsCmd.PING, "headers": {"req_id": generate_req_id("ping")}}
                            )

                    hb_task = asyncio.create_task(_heartbeat())
                    try:
                        async for raw_msg in ws:
                            if self._stop_event.is_set() or (stop_flag and stop_flag()):
                                break
                            try:
                                frame = json.loads(raw_msg)
                            except Exception:
                                continue
                            cmd = str(frame.get("cmd") or "")
                            if cmd in {WeComWsCmd.MSG_CALLBACK, WeComWsCmd.EVENT_CALLBACK}:
                                outcomes = self.router.dispatch(frame)
                                req_id = str((frame.get("headers") or {}).get("req_id") or "")
                                for out in outcomes:
                                    reply = out.get("result")
                                    if isinstance(reply, dict) and req_id:
                                        if reply.get("stream_content"):
                                            await self.reply_stream(
                                                req_id=req_id,
                                                content=str(reply["stream_content"]),
                                                finish=True,
                                                template_card=reply.get("template_card"),
                                            )
                                        elif reply.get("template_card"):
                                            await self.reply_template_card(req_id, reply["template_card"])
                    finally:
                        hb_task.cancel()
                        self._ws = None
            except asyncio.CancelledError:
                break
            except Exception as exc:
                attempts += 1
                logger.warning("WeCom AI Bot WS disconnected (attempt %s): %s", attempts, exc)
                if self.options.max_reconnect_attempts >= 0 and attempts > self.options.max_reconnect_attempts:
                    raise
                delay = min(self.options.reconnect_base_delay * (2 ** min(attempts - 1, 5)), self.options.max_reconnect_delay)
                await asyncio.sleep(delay)


class WeComBotStream:
    """Atomic helpers for WeCom AI Bot WebSocket long-connection events and replies."""

    @staticmethod
    @atomicMg.atomic(
        "WeComBotStream",
        inputList=[atomicMg.param("event_frame", types="Dict")],
        outputList=[atomicMg.param("normalized_event", types="Dict")],
    )
    def parse_aibot_event(event_frame: dict[str, Any]) -> dict[str, Any]:
        """Parse and normalize a WeCom AI Bot WebSocket message or event callback frame."""
        return parse_aibot_frame(event_frame)

    @staticmethod
    @atomicMg.atomic(
        "WeComBotStream",
        inputList=[
            atomicMg.param("content", types="Str"),
            atomicMg.param("stream_id", types="Str", required=False),
            atomicMg.param("finish", types="Bool", required=False),
            atomicMg.param("template_card", types="Dict", required=False),
        ],
        outputList=[atomicMg.param("reply_body", types="Dict")],
    )
    def build_stream_reply(
        content: str,
        stream_id: str = "",
        finish: bool = True,
        template_card: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Build a WeCom AI Bot streaming Markdown (and optional template card) reply payload."""
        return build_stream_reply_body(
            stream_id=stream_id,
            content=content,
            finish=finish,
            template_card=template_card,
        )

    @staticmethod
    @atomicMg.atomic(
        "WeComBotStream",
        inputList=[
            atomicMg.param("title", types="Str"),
            atomicMg.param("description", types="Str"),
            atomicMg.param("buttons", types="List", required=False),
            atomicMg.param("card_type", types="Str", required=False),
        ],
        outputList=[atomicMg.param("template_card", types="Dict")],
    )
    def build_template_card(
        title: str,
        description: str,
        buttons: list[dict[str, str]] | None = None,
        card_type: str = "text_notice",
    ) -> dict[str, Any]:
        """Construct a WeCom interactive template_card dictionary."""
        card: dict[str, Any] = {
            "card_type": "button_interaction" if buttons else card_type,
            "main_title": {"title": title, "desc": description},
        }
        if buttons:
            card["button_list"] = [
                {
                    "text": str(b.get("text") or "确认"),
                    "style": int(b.get("style", 1)),
                    "key": str(b.get("key") or f"btn_{idx}"),
                }
                for idx, b in enumerate(buttons)
                if isinstance(b, dict)
            ]
        return card

    @staticmethod
    @atomicMg.atomic(
        "WeComBotStream",
        inputList=[
            atomicMg.param("media_url", types="Str"),
            atomicMg.param("aes_key", types="Str"),
            atomicMg.param("output_path", types="Str"),
        ],
        outputList=[atomicMg.param("download_result", types="Dict")],
    )
    def download_and_decrypt_media(
        media_url: str,
        aes_key: str,
        output_path: str,
        _http_get: Callable[[str], bytes] | None = None,
    ) -> dict[str, Any]:
        """Download and AES-256-CBC decrypt a WeCom AI Bot encrypted image/file attachment."""
        if _http_get is not None:
            encrypted = _http_get(media_url)
        else:
            r = requests.get(media_url, timeout=60)
            r.raise_for_status()
            encrypted = r.content
        plain = decrypt_wecom_media_bytes(encrypted, aes_key=aes_key)
        out = Path(output_path).expanduser().resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(plain)
        return {
            "ok": True,
            "path": str(out),
            "encrypted_bytes": len(encrypted),
            "decrypted_bytes": len(plain),
        }

    @staticmethod
    @atomicMg.atomic(
        "WeComBotStream",
        inputList=[
            atomicMg.param("req_id", types="Str"),
            atomicMg.param("template_card", types="Dict"),
            atomicMg.param("userids", types="List", required=False),
        ],
        outputList=[atomicMg.param("update_frame", types="Dict")],
    )
    def build_update_template_card_frame(
        req_id: str,
        template_card: dict[str, Any],
        userids: list[str] | None = None,
    ) -> dict[str, Any]:
        """Build a WeCom ``aibot_respond_update_msg`` WebSocket frame to refresh an existing card."""
        return {
            "cmd": WeComWsCmd.RESPOND_UPDATE,
            "headers": {"req_id": req_id},
            "body": build_update_template_card_body(template_card=template_card, userids=userids),
        }
