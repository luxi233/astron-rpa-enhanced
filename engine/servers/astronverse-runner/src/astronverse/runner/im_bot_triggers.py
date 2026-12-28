"""Unified 3-platform IM long-connection bot trigger manager (WeCom / DingTalk / Feishu).

No public IP or webhook reverse proxy is required:
- WeCom: connects via WebSocket to ``wss://openws.work.weixin.qq.com``
- DingTalk: connects via ``dingtalk-stream`` Stream SDK
- Feishu: connects via ``lark-oapi`` WebSocket long connection
"""

from __future__ import annotations

import asyncio
import logging
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

SUPPORTED_IM_PLATFORMS = {"wecom", "dingtalk", "feishu"}


@dataclass
class IMBotTrigger:
    bot_trigger_id: str
    platform: str  # wecom | dingtalk | feishu
    name: str
    flow_id: str
    app_id: str
    app_secret: str
    keyword_prefix: str = ""
    reply_mode: str = "stream"  # stream | text | card
    status: str = "stopped"  # stopped | running | error
    last_error: str = ""
    trigger_count: int = 0

    def to_dict(self, mask_secret: bool = True) -> dict[str, Any]:
        secret_preview = (
            f"{self.app_secret[:3]}***{self.app_secret[-2:]}"
            if mask_secret and len(self.app_secret) > 6
            else ("***" if mask_secret and self.app_secret else self.app_secret)
        )
        return {
            "bot_trigger_id": self.bot_trigger_id,
            "platform": self.platform,
            "name": self.name,
            "flow_id": self.flow_id,
            "app_id": self.app_id,
            "app_secret_masked": secret_preview,
            "keyword_prefix": self.keyword_prefix,
            "reply_mode": self.reply_mode,
            "status": self.status,
            "last_error": self.last_error,
            "trigger_count": self.trigger_count,
        }


class IMBotTriggerManager:
    """Manages lifecycle & event dispatch for WeCom/DingTalk/Feishu long-connection bots."""

    def __init__(self, dispatch_fn: Callable[[str, dict[str, Any], str], Any] | None = None) -> None:
        self._bots: dict[str, IMBotTrigger] = {}
        self._threads: dict[str, threading.Thread] = {}
        self._stop_flags: dict[str, threading.Event] = {}
        self._dispatch_fn = dispatch_fn
        self._lock = threading.Lock()

    def create_bot(
        self,
        platform: str,
        name: str,
        flow_id: str,
        app_id: str,
        app_secret: str,
        keyword_prefix: str = "",
        reply_mode: str = "stream",
    ) -> dict[str, Any]:
        plat = platform.strip().lower()
        if plat not in SUPPORTED_IM_PLATFORMS:
            raise ValueError(f"Unsupported platform '{platform}'. Expected one of {sorted(SUPPORTED_IM_PLATFORMS)}")
        if not flow_id.strip():
            raise ValueError("flow_id is required")
        if not app_id.strip() or not app_secret.strip():
            raise ValueError("app_id and app_secret are required")

        bid = f"im_{plat}_{uuid.uuid4().hex[:8]}"
        bot = IMBotTrigger(
            bot_trigger_id=bid,
            platform=plat,
            name=name.strip() or f"{plat}_bot",
            flow_id=flow_id.strip(),
            app_id=app_id.strip(),
            app_secret=app_secret.strip(),
            keyword_prefix=keyword_prefix.strip(),
            reply_mode=reply_mode.strip() or "stream",
        )
        with self._lock:
            self._bots[bid] = bot
        return bot.to_dict()

    def list_bots(self) -> list[dict[str, Any]]:
        with self._lock:
            return [b.to_dict() for b in self._bots.values()]

    def delete_bot(self, bot_trigger_id: str) -> bool:
        self.stop_bot(bot_trigger_id)
        with self._lock:
            return self._bots.pop(bot_trigger_id, None) is not None

    def _normalize_payload(self, platform: str, raw_event: dict[str, Any]) -> dict[str, Any]:
        if platform == "wecom":
            from astronverse.wecom.aibot_ws import parse_aibot_frame

            if "cmd" in raw_event or "body" in raw_event:
                return parse_aibot_frame(raw_event)
            return {
                "sender_id": str(raw_event.get("sender_id") or ""),
                "chat_id": str(raw_event.get("chat_id") or ""),
                "text": str(raw_event.get("text") or "").strip(),
                "raw": raw_event,
            }
        if platform == "dingtalk":
            from astronverse.dingtalk.stream_trigger import DingTalkStream

            if "text" in raw_event and isinstance(raw_event["text"], dict):
                return DingTalkStream.parse_bot_message_event(raw_event)
            return {
                "sender_id": str(raw_event.get("sender_staff_id") or raw_event.get("sender_id") or ""),
                "chat_id": str(raw_event.get("conversation_id") or raw_event.get("chat_id") or ""),
                "text": str(raw_event.get("text") or "").strip(),
                "raw": raw_event,
            }
        from astronverse.feishu.ws_trigger import parse_feishu_im_message_event

        if "event" in raw_event or "message" in raw_event:
            return parse_feishu_im_message_event(raw_event)
        return {
            "sender_id": str(raw_event.get("sender_open_id") or raw_event.get("sender_id") or ""),
            "chat_id": str(raw_event.get("chat_id") or ""),
            "text": str(raw_event.get("text") or "").strip(),
            "raw": raw_event,
        }

    def handle_incoming_event(self, bot_trigger_id: str, raw_event: dict[str, Any]) -> dict[str, Any]:
        bot = self._bots.get(bot_trigger_id)
        if bot is None:
            raise KeyError(f"IM bot trigger '{bot_trigger_id}' not found")

        normalized = self._normalize_payload(bot.platform, raw_event)
        text = str(normalized.get("text") or "").strip()
        if bot.keyword_prefix and not text.startswith(bot.keyword_prefix):
            return {"matched": False, "reason": "keyword_prefix_mismatch", "text": text}

        command_arg = text[len(bot.keyword_prefix) :].strip() if bot.keyword_prefix else text
        init_params = {
            "im_platform": bot.platform,
            "im_bot_name": bot.name,
            "im_message_text": text,
            "im_command_arg": command_arg,
            "im_event": normalized,
            "trigger_name": bot.name,
        }
        bot.trigger_count += 1
        exec_res: Any = None
        if self._dispatch_fn is not None:
            exec_res = self._dispatch_fn(bot.flow_id, init_params, f"im_{bot.platform}")

        status_label = exec_res.get("status", "triggered") if isinstance(exec_res, dict) else "triggered"
        reply_md = f"**[{bot.name}]** 流程 `{bot.flow_id}` 执行状态：`{status_label}`"
        return {
            "matched": True,
            "platform": bot.platform,
            "flow_id": bot.flow_id,
            "command_arg": command_arg,
            "execution": exec_res,
            "stream_content": reply_md,
        }

    def start_bot(self, bot_trigger_id: str) -> dict[str, Any]:
        bot = self._bots.get(bot_trigger_id)
        if bot is None:
            raise KeyError(f"IM bot trigger '{bot_trigger_id}' not found")
        if bot.status == "running" and bot_trigger_id in self._threads and self._threads[bot_trigger_id].is_alive():
            return bot.to_dict()

        stop_ev = threading.Event()
        self._stop_flags[bot_trigger_id] = stop_ev
        bot.status = "running"
        bot.last_error = ""

        def _worker() -> None:
            try:
                if bot.platform == "wecom":
                    from astronverse.wecom.aibot_ws import (
                        WeComBotWsClient,
                        WeComBotWsOptions,
                        WeComBotWsRouter,
                    )

                    router = WeComBotWsRouter()
                    router.on("*", lambda ev: self.handle_incoming_event(bot.bot_trigger_id, ev.get("raw") or ev))
                    client = WeComBotWsClient(
                        WeComBotWsOptions(bot_id=bot.app_id, secret=bot.app_secret),
                        router=router,
                    )
                    asyncio.run(client.run_forever(stop_flag=stop_ev.is_set))
                elif bot.platform == "dingtalk":
                    from astronverse.dingtalk.stream_trigger import (
                        DingTalkStreamRouter,
                        start_dingtalk_stream_client,
                    )

                    router = DingTalkStreamRouter()
                    router.on("*", lambda payload: self.handle_incoming_event(bot.bot_trigger_id, payload))
                    start_dingtalk_stream_client(bot.app_id, bot.app_secret, router)
                else:
                    from astronverse.feishu.ws_trigger import (
                        FeishuStreamRouter,
                        start_feishu_long_connection,
                    )

                    router = FeishuStreamRouter()
                    router.on("*", lambda payload: self.handle_incoming_event(bot.bot_trigger_id, payload))
                    start_feishu_long_connection(bot.app_id, bot.app_secret, router)
            except Exception as exc:
                bot.status = "error"
                bot.last_error = str(exc)
                logger.warning("IM bot '%s' (%s) stopped with error: %s", bot.name, bot.platform, exc)
            finally:
                if bot.status == "running":
                    bot.status = "stopped"

        t = threading.Thread(target=_worker, name=f"im-bot-{bot.bot_trigger_id}", daemon=True)
        self._threads[bot_trigger_id] = t
        t.start()
        return bot.to_dict()

    def stop_bot(self, bot_trigger_id: str) -> dict[str, Any] | None:
        bot = self._bots.get(bot_trigger_id)
        if bot is None:
            return None
        ev = self._stop_flags.get(bot_trigger_id)
        if ev is not None:
            ev.set()
        bot.status = "stopped"
        return bot.to_dict()
