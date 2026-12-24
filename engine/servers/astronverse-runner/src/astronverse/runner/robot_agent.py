"""Embedded Local AI Agent Chat & IM Robot Agent Gateway for AstronRPA.

Provides a built-in local conversational agent bridge (supporting both zero-key
local MCP command execution and OpenAI-compatible LLM chat) plus IM bot gateway
endpoints for app listing, triggering, status control, and attachment sandboxes.
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import requests
from astronverse.local_mcp.server import LocalMCPServer
from astronverse.runner.runtime import ControlAction, LocalExecutionManager, LocalFileSandbox, LocalFlowRepository
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field


@dataclass
class AgentMessage:
    role: str
    content: str
    ts: float = field(default_factory=time.time)
    tool_result: dict[str, Any] | None = None


@dataclass
class AgentSession:
    session_id: str
    title: str
    created_at: float = field(default_factory=time.time)
    messages: list[AgentMessage] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "title": self.title,
            "created_at": self.created_at,
            "message_count": len(self.messages),
            "messages": [asdict(m) for m in self.messages],
        }


class AgentChatRequest(BaseModel):
    session_id: str | None = None
    message: str
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = ""


class AgentRunAppRequest(BaseModel):
    flow_id: str
    init_params: dict[str, Any] = Field(default_factory=dict)
    wait: bool = False
    trigger_name: str = "robot_agent"


class AgentControlRequest(BaseModel):
    execution_id: str
    action: ControlAction


class AgentPermissionRequest(BaseModel):
    flow_id: str
    allowed: bool


class ElementStabilityRecordRequest(BaseModel):
    flow_id: str
    selector: str
    outcome: str  # hit | repaired | failed
    repaired_selector: str = ""
    elapsed_ms: float = 0.0


class LocalRobotAgentGateway:
    """Unified embedded AI Agent & IM Robot Gateway bound to local MCP and execution runtime."""

    def __init__(
        self,
        mcp_server: LocalMCPServer,
        manager: LocalExecutionManager,
        repo: LocalFlowRepository,
        sandbox: LocalFileSandbox,
        http_post: Callable[..., Any] | None = None,
    ):
        self.mcp = mcp_server
        self.manager = manager
        self.repo = repo
        self.sandbox = sandbox
        self._http_post = http_post
        self._sessions: dict[str, AgentSession] = {}
        self._app_permissions: dict[str, bool] = {}
        self._element_stats: dict[tuple[str, str], dict[str, Any]] = {}

    def set_app_permission(self, flow_id: str, allowed: bool) -> dict[str, Any]:
        self._app_permissions[flow_id] = bool(allowed)
        return {"flow_id": flow_id, "allowed": bool(allowed)}

    def is_app_allowed(self, flow_id: str) -> bool:
        return self._app_permissions.get(flow_id, True)

    def list_app_permissions(self) -> dict[str, bool]:
        return dict(self._app_permissions)

    def record_element_outcome(
        self,
        flow_id: str,
        selector: str,
        outcome: str,
        repaired_selector: str = "",
        elapsed_ms: float = 0.0,
    ) -> dict[str, Any]:
        norm = outcome.strip().lower()
        if norm not in {"hit", "repaired", "failed"}:
            raise ValueError(f"Unsupported element outcome '{outcome}'; expected hit/repaired/failed.")
        key = (flow_id.strip(), selector.strip())
        entry = self._element_stats.setdefault(
            key,
            {
                "flow_id": key[0],
                "selector": key[1],
                "hits": 0,
                "repaired": 0,
                "failed": 0,
                "total": 0,
                "total_elapsed_ms": 0.0,
                "last_repaired_selector": "",
                "updated_at": 0.0,
            },
        )
        if norm == "hit":
            entry["hits"] += 1
        elif norm == "repaired":
            entry["repaired"] += 1
            if repaired_selector:
                entry["last_repaired_selector"] = repaired_selector
        else:
            entry["failed"] += 1
        entry["total"] += 1
        entry["total_elapsed_ms"] += max(0.0, float(elapsed_ms))
        entry["updated_at"] = time.time()
        return self._format_stability_entry(entry)

    @staticmethod
    def _format_stability_entry(entry: dict[str, Any]) -> dict[str, Any]:
        total = max(1, int(entry["total"]))
        succeeded = int(entry["hits"]) + int(entry["repaired"])
        return {
            "flow_id": entry["flow_id"],
            "selector": entry["selector"],
            "hits": int(entry["hits"]),
            "repaired": int(entry["repaired"]),
            "failed": int(entry["failed"]),
            "total": int(entry["total"]),
            "direct_hit_rate": round(int(entry["hits"]) / total, 4),
            "effective_success_rate": round(succeeded / total, 4),
            "avg_elapsed_ms": round(float(entry["total_elapsed_ms"]) / total, 2),
            "last_repaired_selector": entry["last_repaired_selector"],
            "updated_at": entry["updated_at"],
        }

    def get_element_stability_report(self, flow_id: str | None = None) -> dict[str, Any]:
        items = [
            self._format_stability_entry(v)
            for (fid, _sel), v in self._element_stats.items()
            if not flow_id or fid == flow_id
        ]
        items.sort(key=lambda x: (x["effective_success_rate"], -x["total"]))
        total_events = sum(i["total"] for i in items)
        total_hits = sum(i["hits"] for i in items)
        total_repaired = sum(i["repaired"] for i in items)
        total_failed = sum(i["failed"] for i in items)
        denom = max(1, total_events)
        return {
            "summary": {
                "tracked_selectors": len(items),
                "total_events": total_events,
                "hits": total_hits,
                "repaired": total_repaired,
                "failed": total_failed,
                "direct_hit_rate": round(total_hits / denom, 4) if total_events else 1.0,
                "effective_success_rate": round((total_hits + total_repaired) / denom, 4) if total_events else 1.0,
            },
            "selectors": items,
        }

    def create_session(self, title: str = "新对话") -> AgentSession:
        sid = f"agent_{uuid.uuid4().hex[:10]}"
        sess = AgentSession(session_id=sid, title=title)
        self._sessions[sid] = sess
        return sess

    def list_sessions(self) -> list[dict[str, Any]]:
        return [s.to_dict() for s in self._sessions.values()]

    def get_attachment_directory(self) -> Path:
        return self.sandbox.upload_root

    def _run_local_intent(self, prompt: str) -> tuple[str, dict[str, Any] | None]:
        text = prompt.strip()
        if text.startswith("tool:"):
            parts = text[5:].strip().split(None, 1)
            tool_name = parts[0]
            args = json.loads(parts[1]) if len(parts) > 1 else {}
            res = self.mcp.call_tool(tool_name, args)
            return f"已调用 MCP 工具 `{tool_name}`。", res

        lower = text.lower()
        if any(k in lower for k in ("诊断", "diagnose", "health")):
            res = self.mcp.call_tool("astron_diagnose_chain", {})
            info = res.get("structuredContent") or {}
            atomics_n = info.get("atomic_count", 0)
            flows_n = info.get("stored_flows", 0)
            return f"链路正常：已索引 {atomics_n} 个原子能力，本地流程 {flows_n} 个。", res
        if any(k in lower for k in ("列出流程", "应用列表", "list flows")):
            flows = self.repo.list_flows()
            names = ", ".join(f"{f['name']}({f['id']})" for f in flows) or "暂无流程"
            return f"当前本地流程共 {len(flows)} 个：{names}", {"flows": flows}
        if text.startswith(("搜索", "查找", "search ")):
            kw = text.split(None, 1)[1] if " " in text else text[2:].strip()
            res = self.mcp.call_tool("astron_catalog_list", {"query": kw, "limit": 8})
            items = (res.get("structuredContent") or {}).get("items", [])
            summary = ", ".join(i["id"] for i in items) or "未匹配到原子能力"
            return f"检索 `{kw}` 命中 {len(items)} 个原子：{summary}", res
        if text.startswith(("运行 ", "执行 ", "run ")):
            flow_id = text.split(None, 1)[1].strip()
            if not self.is_app_allowed(flow_id):
                return f"权限拒绝：应用 `{flow_id}` 已被管理员禁止 AI Agent 调用。", {"allowed": False}
            rec = self.manager.start(flow_id=flow_id, wait=True, trigger_type="agent", trigger_name="embedded_agent")
            return f"流程 `{flow_id}` 执行完成，状态：{rec.state.value}", rec.to_dict()

        compact = self.mcp.call_tool("astron_catalog_list", {"query": text[:40], "limit": 5})
        return (
            "本地内置 Agent 已就绪。支持指令：`诊断`、`列出流程`、`搜索 <关键词>`、`运行 <flow_id>`、"
            "`tool:<mcp_tool> <json>`，或配置 OpenAI 兼容模型接口进行多轮规划。",
            compact,
        )

    def chat(
        self,
        message: str,
        session_id: str | None = None,
        llm_base_url: str = "",
        llm_api_key: str = "",
        llm_model: str = "",
    ) -> dict[str, Any]:
        sess = self._sessions.get(session_id or "")
        if sess is None:
            sess = self.create_session(title=message[:24] or "新对话")
        sess.messages.append(AgentMessage(role="user", content=message))

        if llm_base_url.strip() and llm_api_key.strip() and llm_model.strip():
            post_fn = self._http_post if self._http_post is not None else requests.post
            catalog_hint = self.mcp.catalog.compact_prompt(query=message[:60], max_chars=4000)
            payload = {
                "model": llm_model.strip(),
                "messages": [
                    {
                        "role": "system",
                        "content": (
                            "You are AstronRPA Embedded Agent. Use these available atomics to answer or emit "
                            f"```astron-canvas-patch``` JSON arrays:\n{catalog_hint}"
                        ),
                    },
                    *[{"role": m.role, "content": m.content} for m in sess.messages[-12:]],
                ],
            }
            resp = post_fn(
                f"{llm_base_url.rstrip('/')}/chat/completions",
                headers={"Authorization": f"Bearer {llm_api_key.strip()}"},
                json=payload,
                timeout=30,
            )
            if hasattr(resp, "raise_for_status"):
                resp.raise_for_status()
            data = resp.json()
            reply_text = str(data["choices"][0]["message"]["content"])
            assistant_msg = AgentMessage(role="assistant", content=reply_text)
        else:
            reply_text, tool_res = self._run_local_intent(message)
            assistant_msg = AgentMessage(role="assistant", content=reply_text, tool_result=tool_res)

        sess.messages.append(assistant_msg)
        return {
            "session_id": sess.session_id,
            "reply": assistant_msg.content,
            "tool_result": assistant_msg.tool_result,
            "message_count": len(sess.messages),
        }


def create_robot_agent_router(gateway: LocalRobotAgentGateway) -> APIRouter:
    """Create FastAPI router exposing embedded AI Agent chat and IM Robot Agent endpoints."""
    router = APIRouter()

    @router.post("/sessions/new")
    def new_session(payload: dict[str, Any] | None = None) -> dict[str, Any]:
        title = str((payload or {}).get("title") or "新对话")
        return {"ok": True, "session": gateway.create_session(title=title).to_dict()}

    @router.get("/sessions")
    def list_sessions() -> dict[str, Any]:
        items = gateway.list_sessions()
        return {"ok": True, "count": len(items), "sessions": items}

    @router.post("/chat")
    def chat(req: AgentChatRequest) -> dict[str, Any]:
        try:
            res = gateway.chat(
                message=req.message,
                session_id=req.session_id,
                llm_base_url=req.llm_base_url,
                llm_api_key=req.llm_api_key,
                llm_model=req.llm_model,
            )
            return {"ok": True, **res}
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/apps/list")
    def agent_list_apps() -> dict[str, Any]:
        flows = gateway.repo.list_flows()
        return {"ok": True, "count": len(flows), "apps": flows}

    @router.post("/apps/run")
    def agent_run_app(req: AgentRunAppRequest) -> dict[str, Any]:
        if not gateway.is_app_allowed(req.flow_id):
            raise HTTPException(status_code=403, detail=f"App '{req.flow_id}' is disabled for AI Agent invocation.")
        try:
            rec = gateway.manager.start(
                flow_id=req.flow_id,
                init_params=req.init_params,
                wait=req.wait,
                trigger_type="robot_agent",
                trigger_name=req.trigger_name,
            )
            return {"ok": True, "execution": rec.to_dict()}
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @router.get("/permissions")
    def agent_list_permissions() -> dict[str, Any]:
        perms = gateway.list_app_permissions()
        return {"ok": True, "permissions": perms}

    @router.post("/permissions/set")
    def agent_set_permission(req: AgentPermissionRequest) -> dict[str, Any]:
        return {"ok": True, **gateway.set_app_permission(req.flow_id, req.allowed)}

    @router.post("/stability/record")
    def agent_record_stability(req: ElementStabilityRecordRequest) -> dict[str, Any]:
        try:
            entry = gateway.record_element_outcome(
                flow_id=req.flow_id,
                selector=req.selector,
                outcome=req.outcome,
                repaired_selector=req.repaired_selector,
                elapsed_ms=req.elapsed_ms,
            )
            return {"ok": True, "entry": entry}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.get("/stability")
    def agent_get_stability(flow_id: str | None = None) -> dict[str, Any]:
        return {"ok": True, **gateway.get_element_stability_report(flow_id=flow_id)}

    @router.post("/apps/running")
    def agent_running_apps() -> dict[str, Any]:
        items = gateway.manager.list_running()
        return {"ok": True, "count": len(items), "executions": items}

    @router.post("/apps/status")
    def agent_control_app(req: AgentControlRequest) -> dict[str, Any]:
        try:
            rec = gateway.manager.control(req.execution_id, req.action)
            return {"ok": True, "execution": rec.to_dict()}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @router.get("/attachments/directory")
    def attachment_dir() -> dict[str, Any]:
        return {"ok": True, "directory": str(gateway.get_attachment_directory())}

    return router
