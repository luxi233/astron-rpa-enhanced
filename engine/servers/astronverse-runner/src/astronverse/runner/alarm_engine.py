"""Multi-channel operational alarm rules engine with threshold tracking, cooldown suppression, and delivery ledger."""

from __future__ import annotations

import datetime as _dt
import json
import time
import urllib.request
import uuid
from pathlib import Path
from typing import Any


class _SafeFormatDict(dict):
    def __missing__(self, missing_key: str) -> str:
        return "{" + missing_key + "}"


DEFAULT_ALARM_TEMPLATE = (
    "[AstronRPA 告警] 事件={event_type} | 流程={flow_id} | 连续失败={consecutive_failures} | 时间={timestamp} | 详情={message}"
)


class OpsAlarmEngine:
    """Clean-room enterprise ops alarm rule engine supporting multi-channel routing & cooldown suppression."""

    def __init__(self, store_path: Path | str) -> None:
        self.store_path = Path(store_path).expanduser().resolve()
        self.store_path.parent.mkdir(parents=True, exist_ok=True)

    def _load(self) -> dict[str, Any]:
        if not self.store_path.exists():
            return {"rules": {}, "state": {"consecutive_failures": {}, "last_fired": {}}, "history": []}
        try:
            data = json.loads(self.store_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("rules", {})
                data.setdefault("state", {"consecutive_failures": {}, "last_fired": {}})
                data["state"].setdefault("consecutive_failures", {})
                data["state"].setdefault("last_fired", {})
                data.setdefault("history", [])
                return data
        except Exception:
            pass
        return {"rules": {}, "state": {"consecutive_failures": {}, "last_fired": {}}, "history": []}

    def _save(self, data: dict[str, Any]) -> None:
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        # Cap history at 500 records to keep storage bounded
        if len(data.get("history", [])) > 500:
            data["history"] = data["history"][-500:]
        self.store_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def upsert_rule(
        self,
        name: str,
        event_types: list[str] | str,
        channels: list[dict[str, Any]] | None = None,
        threshold: int = 1,
        cooldown_seconds: int = 300,
        flow_id: str = "",
        template: str = "",
        enabled: bool = True,
        rule_id: str = "",
    ) -> dict[str, Any]:
        nm = str(name or "").strip()
        if not nm:
            raise ValueError("Alarm rule name is required")
        if isinstance(event_types, str):
            events = [e.strip().lower() for e in event_types.split(",") if e.strip()]
        else:
            events = [str(e).strip().lower() for e in (event_types or []) if str(e).strip()]
        if not events:
            events = ["flow_failed"]

        normalized_channels = []
        for ch in channels or [{"type": "log", "target": "local_ledger"}]:
            if isinstance(ch, dict):
                normalized_channels.append(
                    {
                        "type": str(ch.get("type") or "log").strip().lower(),
                        "target": str(ch.get("target") or "").strip(),
                        "secret": str(ch.get("secret") or "").strip(),
                    }
                )

        rid = str(rule_id or "").strip() or f"alm_{uuid.uuid4().hex[:10]}"
        data = self._load()
        rule = {
            "rule_id": rid,
            "name": nm,
            "event_types": events,
            "channels": normalized_channels,
            "threshold": max(1, int(threshold)),
            "cooldown_seconds": max(0, int(cooldown_seconds)),
            "flow_id": str(flow_id or "").strip(),
            "template": str(template or "").strip() or DEFAULT_ALARM_TEMPLATE,
            "enabled": bool(enabled),
            "updated_at": _dt.datetime.now(_dt.timezone.utc).isoformat(),
        }
        data["rules"][rid] = rule
        self._save(data)
        return {"ok": True, "rule": rule}

    def list_rules(self) -> list[dict[str, Any]]:
        data = self._load()
        return list(data["rules"].values())

    def delete_rule(self, rule_id: str) -> dict[str, Any]:
        rid = str(rule_id or "").strip()
        data = self._load()
        existed = rid in data["rules"]
        data["rules"].pop(rid, None)
        data["state"]["last_fired"].pop(rid, None)
        self._save(data)
        return {"ok": True, "rule_id": rid, "deleted": existed}

    def _dispatch_channel(self, channel: dict[str, Any], rendered_text: str, dispatch: bool) -> dict[str, Any]:
        ctype = channel.get("type", "log")
        target = channel.get("target", "")
        if not dispatch or ctype in {"log", "email"} or not target.startswith(("http://", "https://")):
            return {
                "channel": ctype,
                "target": target,
                "delivered": True,
                "mode": "recorded" if (not dispatch or ctype == "log") else "queued",
            }
        # Standard webhook payload for Feishu / DingTalk / WeCom / generic Webhook
        if ctype == "feishu":
            body = {"msg_type": "text", "content": {"text": rendered_text}}
        elif ctype in {"dingtalk", "wecom"}:
            body = {"msgtype": "text", "text": {"content": rendered_text}}
        else:
            body = {"text": rendered_text, "source": "astron-rpa-alarms"}
        req = urllib.request.Request(
            target,
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return {"channel": ctype, "target": target, "delivered": 200 <= resp.status < 300, "status": resp.status}
        except Exception as exc:
            return {"channel": ctype, "target": target, "delivered": False, "error": str(exc)}

    def evaluate_event(
        self,
        event_type: str,
        flow_id: str = "default_flow",
        message: str = "",
        details: dict[str, Any] | None = None,
        dispatch: bool = False,
        now_ts: float | None = None,
    ) -> dict[str, Any]:
        ev = str(event_type or "").strip().lower()
        fid = str(flow_id or "default_flow").strip()
        ts = float(now_ts) if now_ts is not None else time.time()
        iso_now = _dt.datetime.fromtimestamp(ts, tz=_dt.timezone.utc).isoformat()
        data = self._load()

        fail_map: dict[str, int] = data["state"]["consecutive_failures"]
        if ev in {"flow_failed", "execution_timeout", "execution_stuck"}:
            fail_map[fid] = int(fail_map.get(fid, 0)) + 1
        elif ev in {"flow_recovered", "flow_succeeded"}:
            fail_map[fid] = 0
        consecutive = int(fail_map.get(fid, 0))

        fired: list[dict[str, Any]] = []
        suppressed: list[dict[str, Any]] = []

        for rid, rule in data["rules"].items():
            if not rule.get("enabled", True):
                continue
            rule_fid = rule.get("flow_id", "")
            if rule_fid and rule_fid != fid:
                continue
            rule_events = set(rule.get("event_types") or [])
            matched_event = ev in rule_events or (
                "consecutive_failures" in rule_events and ev in {"flow_failed", "execution_timeout", "execution_stuck"}
            )
            if not matched_event:
                continue

            threshold = int(rule.get("threshold", 1))
            if ev in {"flow_failed", "execution_timeout", "execution_stuck"} and consecutive < threshold:
                suppressed.append({"rule_id": rid, "name": rule["name"], "reason": f"below_threshold ({consecutive}/{threshold})"})
                continue

            cooldown = int(rule.get("cooldown_seconds", 0))
            last_key = f"{rid}:{fid}"
            last_ts = float(data["state"]["last_fired"].get(last_key, 0.0))
            if cooldown > 0 and last_ts > 0 and (ts - last_ts) < cooldown:
                remaining = round(cooldown - (ts - last_ts), 2)
                suppressed.append({"rule_id": rid, "name": rule["name"], "reason": f"cooldown_active ({remaining}s)"})
                continue

            rendered = str(rule.get("template") or DEFAULT_ALARM_TEMPLATE).format_map(
                _SafeFormatDict(
                    event_type=ev,
                    flow_id=fid,
                    message=message or ev,
                    timestamp=iso_now,
                    consecutive_failures=consecutive,
                    rule_name=rule["name"],
                )
            )
            deliveries = [self._dispatch_channel(ch, rendered, dispatch=dispatch) for ch in rule.get("channels") or []]
            data["state"]["last_fired"][last_key] = ts
            entry = {
                "alarm_id": f"evt_{uuid.uuid4().hex[:10]}",
                "rule_id": rid,
                "rule_name": rule["name"],
                "event_type": ev,
                "flow_id": fid,
                "consecutive_failures": consecutive,
                "rendered_message": rendered,
                "deliveries": deliveries,
                "details": details or {},
                "fired_at": iso_now,
            }
            data["history"].append(entry)
            fired.append(entry)

        self._save(data)
        return {
            "ok": True,
            "event_type": ev,
            "flow_id": fid,
            "consecutive_failures": consecutive,
            "fired_count": len(fired),
            "suppressed_count": len(suppressed),
            "fired": fired,
            "suppressed": suppressed,
        }

    def list_history(self, limit: int = 50) -> list[dict[str, Any]]:
        data = self._load()
        lim = max(1, min(500, int(limit)))
        return list(reversed(data["history"][-lim:]))
