"""DingTalk Stream mode long-connection event router and atomic helpers."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from astronverse.actionlib.atomic import atomicMg

logger = logging.getLogger(__name__)


class DingTalkStreamRouter:
    """Routes DingTalk Stream event payloads to registered RPA flow callbacks."""

    def __init__(self) -> None:
        self._handlers: dict[str, list[Callable[[dict[str, Any]], Any]]] = {}

    def on(self, topic: str, handler: Callable[[dict[str, Any]], Any]) -> None:
        self._handlers.setdefault(topic, []).append(handler)

    def dispatch(self, topic: str, payload: dict[str, Any]) -> list[dict[str, Any]]:
        handlers = self._handlers.get(topic, []) + self._handlers.get("*", [])
        outcomes: list[dict[str, Any]] = []
        for fn in handlers:
            try:
                outcomes.append({"ok": True, "topic": topic, "result": fn(payload)})
            except Exception as exc:
                logger.exception("DingTalk stream handler error for topic %s", topic)
                outcomes.append({"ok": False, "topic": topic, "error": str(exc)})
        return outcomes


def start_dingtalk_stream_client(
    client_id: str,
    client_secret: str,
    router: DingTalkStreamRouter,
    topic: str = "/v1.0/im/bot/messages/get",
) -> None:
    """Start a blocking DingTalk Stream WebSocket client (requires ``dingtalk-stream``)."""
    try:
        import dingtalk_stream
    except ImportError as exc:
        raise RuntimeError("钉钉 Stream 长连接依赖未安装，请执行 `pip install dingtalk-stream`。") from exc

    class _CallbackBridge(dingtalk_stream.CallbackHandler):
        async def process(self, callback: Any) -> tuple[Any, str]:
            payload = callback.data if isinstance(callback.data, dict) else {"raw": callback.data}
            router.dispatch(topic, payload)
            return dingtalk_stream.AckMessage.STATUS_OK, "OK"

    credential = dingtalk_stream.Credential(client_id, client_secret)
    client = dingtalk_stream.DingTalkStreamClient(credential)
    client.register_callback_handler(topic, _CallbackBridge())
    client.start_forever()


class DingTalkStream:
    """Atomic helpers for normalizing and routing DingTalk Stream event payloads."""

    @staticmethod
    @atomicMg.atomic(
        "DingTalkStream",
        inputList=[atomicMg.param("event_payload", types="Dict")],
        outputList=[atomicMg.param("normalized_event", types="Dict")],
    )
    def parse_bot_message_event(event_payload: dict[str, Any]) -> dict[str, Any]:
        """Extract sender, conversation, and text content from a DingTalk Stream bot message."""
        text_obj = event_payload.get("text") or {}
        content = text_obj.get("content", "") if isinstance(text_obj, dict) else str(text_obj)
        return {
            "msg_id": str(event_payload.get("msgId") or ""),
            "conversation_id": str(event_payload.get("conversationId") or ""),
            "sender_nick": str(event_payload.get("senderNick") or ""),
            "sender_staff_id": str(event_payload.get("senderStaffId") or ""),
            "text": content.strip(),
            "is_in_at_list": bool(event_payload.get("isInAtList", False)),
        }
