"""Feishu (Lark) long-connection WebSocket event router and atomic helpers.

Uses the official ``lark-oapi`` WebSocket client (no public IP or webhook URL
required) to receive IM messages and interactive card callback events.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from typing import Any

from astronverse.actionlib.atomic import atomicMg

logger = logging.getLogger(__name__)


def parse_feishu_im_message_event(event_payload: dict[str, Any]) -> dict[str, Any]:
    """Normalize a Feishu ``im.message.receive_v1`` event payload."""
    event = event_payload.get("event") if isinstance(event_payload.get("event"), dict) else event_payload
    message = event.get("message") if isinstance(event.get("message"), dict) else {}
    sender = event.get("sender") if isinstance(event.get("sender"), dict) else {}
    sender_id = sender.get("sender_id") if isinstance(sender.get("sender_id"), dict) else {}

    raw_content = message.get("content", "")
    text = ""
    if isinstance(raw_content, str):
        try:
            parsed = json.loads(raw_content)
            text = str(parsed.get("text", "") if isinstance(parsed, dict) else raw_content)
        except Exception:
            text = raw_content
    elif isinstance(raw_content, dict):
        text = str(raw_content.get("text", ""))

    mentions = message.get("mentions") if isinstance(message.get("mentions"), list) else []
    mention_names = [str(m.get("name", "")) for m in mentions if isinstance(m, dict)]

    return {
        "message_id": str(message.get("message_id") or ""),
        "chat_id": str(message.get("chat_id") or ""),
        "chat_type": str(message.get("chat_type") or ""),
        "msg_type": str(message.get("message_type") or ""),
        "sender_open_id": str(sender_id.get("open_id") or ""),
        "sender_user_id": str(sender_id.get("user_id") or ""),
        "text": text.strip(),
        "mentions": mention_names,
        "raw": event_payload,
    }


def parse_feishu_card_action_event(event_payload: dict[str, Any]) -> dict[str, Any]:
    """Normalize a Feishu ``card.action.trigger`` interactive button event."""
    event = event_payload.get("event") if isinstance(event_payload.get("event"), dict) else event_payload
    action = event.get("action") if isinstance(event.get("action"), dict) else {}
    operator = event.get("operator") if isinstance(event.get("operator"), dict) else {}
    context = event.get("context") if isinstance(event.get("context"), dict) else {}
    return {
        "open_message_id": str(context.get("open_message_id") or event.get("open_message_id") or ""),
        "open_chat_id": str(context.get("open_chat_id") or event.get("open_chat_id") or ""),
        "operator_open_id": str(operator.get("open_id") or ""),
        "action_tag": str(action.get("tag") or ""),
        "action_value": action.get("value") if isinstance(action.get("value"), dict) else {"value": action.get("value")},
        "raw": event_payload,
    }


class FeishuStreamRouter:
    """Routes Feishu long-connection events to registered RPA flow callbacks."""

    def __init__(self) -> None:
        self._handlers: dict[str, list[Callable[[dict[str, Any]], Any]]] = {}

    def on(self, event_type: str, handler: Callable[[dict[str, Any]], Any]) -> None:
        self._handlers.setdefault(event_type, []).append(handler)

    def dispatch(self, event_type: str, payload: dict[str, Any]) -> list[dict[str, Any]]:
        if event_type == "im.message.receive_v1":
            normalized = parse_feishu_im_message_event(payload)
        elif event_type == "card.action.trigger":
            normalized = parse_feishu_card_action_event(payload)
        else:
            normalized = dict(payload)

        handlers = self._handlers.get(event_type, []) + self._handlers.get("*", [])
        outcomes: list[dict[str, Any]] = []
        for fn in handlers:
            try:
                outcomes.append({"ok": True, "event_type": event_type, "result": fn(normalized)})
            except Exception as exc:
                logger.exception("Feishu long-connection handler failed for %s", event_type)
                outcomes.append({"ok": False, "event_type": event_type, "error": str(exc)})
        return outcomes


def start_feishu_long_connection(
    app_id: str,
    app_secret: str,
    router: FeishuStreamRouter,
    encrypt_key: str = "",
    verification_token: str = "",
) -> None:
    """Start a blocking Feishu long-connection client (requires ``lark-oapi``)."""
    try:
        import lark_oapi as lark
    except ImportError as exc:
        raise RuntimeError("飞书长连接依赖未安装，请执行 `pip install lark-oapi`。") from exc

    def _on_im_message(data: Any) -> None:
        raw = json.loads(lark.JSON.marshal(data)) if hasattr(lark, "JSON") else {}
        router.dispatch("im.message.receive_v1", raw)

    builder = lark.EventDispatcherHandler.builder(encrypt_key, verification_token)
    builder = builder.register_p2_im_message_receive_v1(_on_im_message)
    event_handler = builder.build()

    ws_client = lark.ws.Client(
        app_id,
        app_secret,
        event_handler=event_handler,
        log_level=lark.LogLevel.INFO,
    )
    ws_client.start()


class FeishuStream:
    """Atomic helpers for Feishu long-connection bot events."""

    @staticmethod
    @atomicMg.atomic(
        "FeishuStream",
        inputList=[atomicMg.param("event_payload", types="Dict")],
        outputList=[atomicMg.param("normalized_event", types="Dict")],
    )
    def parse_im_message_event(event_payload: dict[str, Any]) -> dict[str, Any]:
        """Parse sender, chat, mentions, and text from a Feishu IM message event."""
        return parse_feishu_im_message_event(event_payload)

    @staticmethod
    @atomicMg.atomic(
        "FeishuStream",
        inputList=[atomicMg.param("event_payload", types="Dict")],
        outputList=[atomicMg.param("normalized_card_event", types="Dict")],
    )
    def parse_card_action_event(event_payload: dict[str, Any]) -> dict[str, Any]:
        """Parse button action value and operator from a Feishu card callback event."""
        return parse_feishu_card_action_event(event_payload)
