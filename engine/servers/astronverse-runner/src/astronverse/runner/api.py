"""Standard local HTTP OpenAPI router for AstronRPA standalone and scheduler modes."""

from __future__ import annotations

from contextlib import asynccontextmanager
import json
import logging
import secrets
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any

from astronverse.local_mcp.agent_governance import (
    SessionPermissionManager,
    compact_conversation_history,
    create_custom_python_instruction,
    list_custom_python_instructions,
)
from astronverse.local_mcp.catalog import AtomicCatalog, AtomicCatalogBuilder
from astronverse.local_mcp.flow_schema import FlowSpec
from astronverse.local_mcp.server import LocalMCPServer, create_mcp_router
from astronverse.runner.action_recorder import ActionRecorderManager
from astronverse.runner.console_html import CONSOLE_HTML
from astronverse.runner.copilot_closed_loop import ClosedLoopCopilot
from astronverse.runner.enterprise_ops import (
    WorkQueueService,
    collect_robot_health_telemetry,
    create_crash_diagnostic_bundle,
    dispatch_mobile_touch,
    search_execution_logs,
)
from astronverse.runner.execution_control_ops import (
    ExecutionPauseController,
    WindowEventTriggerRegistry,
)
from astronverse.runner.agent_guard_journal import AgentHardDenyGuard, AgentSessionJournal
from astronverse.runner.alarm_engine import OpsAlarmEngine
from astronverse.runner.authoring_session import FlowAuthoringSessionManager
from astronverse.runner.flow_migrator import FlowSchemaMigrator
from astronverse.runner.integration_hub import DynamicMcpFlowRegistry, LocalApiKeyManager, StudioDevKit
from astronverse.runner.package_resolver import RpaPackageDependencyResolver
from astronverse.runner.studio_productivity import FlowParameterCacheStore, StudioFavoritesPresetsStore
from astronverse.runner.shadow_finale_ops import ExecutionVideoRecorder, UrlProtocolSecurityGate
from astronverse.runner.stuck_watchdog import ExecutionStuckWatchdog
from astronverse.runner.studio_governance import (
    DiskCacheGovernance,
    FlowVersionStore,
    RuntimeDiagnosticsEngine,
)
from astronverse.runner.event_triggers import EventTriggerManager
from astronverse.runner.form_designer import compile_form_to_atomic_and_html, validate_form_submission
from astronverse.runner.im_bot_triggers import IMBotTriggerManager
from astronverse.runner.lan_cluster import LanClusterHub
from astronverse.runner.scenario_templates import instantiate_scenario_template, list_scenario_templates
from astronverse.runner.scrape_wizard import (
    generate_pagination_scrape_flow,
    infer_similar_selector,
    scrape_paginated_live_cdp,
    start_live_cdp_scrape_picker,
)
from astronverse.runner.ipaas_vault import IPaaSCredentialVault
from astronverse.runner.llm_hub import create_llm_hub_router
from astronverse.runner.offline_designer import OfflineDesignerStore, create_offline_designer_router
from astronverse.runner.offline_store import (
    OfflineWorkspaceStore,
    extract_mapped_params,
    verify_webhook_signature,
)
from astronverse.runner.orchestration_ops import (
    MissedScheduleCatchupEngine,
    ResourceMutexManager,
    SubWorkflowCaller,
    ThinkingLogStream,
)
from astronverse.runner.polish_ops import (
    AIChatSessionStore,
    ResourceTransactionManager,
    WorkspaceSettingsStore,
    estimate_text_tokens,
    test_llm_model_connectivity,
)
from astronverse.runner.packager import (
    build_standalone_exe_bundle,
    export_share_archive,
    preflight_package_check,
    verify_package_sigstore,
)
from astronverse.runner.robot_agent import LocalRobotAgentGateway, create_robot_agent_router
from astronverse.runner.runtime import (
    ControlAction,
    ExistAction,
    LocalExecutionManager,
    LocalFileSandbox,
    LocalFlowRepository,
)
from astronverse.runner.runtime_ops import (
    build_artifact_context,
    read_or_export_execution_logs,
    safe_install_python_package,
    verify_runtime_output,
)
from astronverse.runner.skills_manager import SkillsManager, validate_skill_dir
from astronverse.runner.system_ops import (
    AutoRunManager,
    GlobalHotkeyManager,
    ProjectDependencyManager,
    preview_or_edit_datatable,
)
from astronverse.runner.task_capture import TaskCaptureExporter, TaskCaptureExportRequest
from astronverse.runner.updater import StandaloneAutoUpdater
from astronverse.runner.uv_runtime import UvRuntimeManager
from fastapi import APIRouter, Body, Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)


class BackgroundRunnerDaemon:
    """In-process background daemon polling file triggers, missed schedules, and stuck watchdog."""

    def __init__(
        self,
        *,
        event_triggers: EventTriggerManager,
        catchup_engine: MissedScheduleCatchupEngine,
        stuck_watchdog: ExecutionStuckWatchdog,
        execution_manager: LocalExecutionManager,
        poll_interval_seconds: float = 5.0,
    ) -> None:
        self.event_triggers = event_triggers
        self.catchup_engine = catchup_engine
        self.stuck_watchdog = stuck_watchdog
        self.execution_manager = execution_manager
        self.poll_interval_seconds = max(0.2, float(poll_interval_seconds))
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._ticks = 0
        self._last_tick_at: float | None = None
        self._last_summary: dict[str, Any] = {}

    def tick_once(self) -> dict[str, Any]:
        file_fired = self.event_triggers.poll_file_triggers()
        email_fired = self.event_triggers.poll_email_triggers()
        missed = self.catchup_engine.evaluate_missed_runs(mark_dispatched=True)
        dispatched_missed: list[str] = []
        for item in missed.get("due_schedules", []):
            fid = str(item.get("flow_id") or "").strip()
            if not fid:
                continue
            try:
                self.execution_manager.start(
                    flow_id=fid,
                    init_params=dict(item.get("init_params") or {}),
                    wait=False,
                    trigger_type="missed_schedule_catchup",
                    trigger_name=str(item.get("name") or item.get("schedule_id") or fid),
                )
                dispatched_missed.append(fid)
            except Exception as exc:
                logger.warning("Missed schedule catchup failed for flow %s: %s", fid, exc)
        stuck = self.stuck_watchdog.scan_stuck(save_dump=True)
        for inc in stuck.get("stuck", []):
            try:
                self.execution_manager.alarm_engine.evaluate_event(
                    event_type="flow_stuck",
                    flow_id=str(inc.get("execution_id") or "unknown"),
                    message=f"Execution stuck on step {inc.get('step_name')} for {inc.get('idle_sec')}s",
                    details=inc,
                    dispatch=True,
                )
            except Exception:
                pass
        self._ticks += 1
        self._last_tick_at = time.time()
        self._last_summary = {
            "ticks": self._ticks,
            "last_tick_at": self._last_tick_at,
            "file_triggers_fired": len(file_fired),
            "email_triggers_fired": len(email_fired),
            "missed_schedules_dispatched": len(dispatched_missed),
            "stuck_detected": int(stuck.get("stuck_count", 0)),
        }
        return dict(self._last_summary)

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()

        def _loop() -> None:
            while not self._stop_event.is_set():
                try:
                    self.tick_once()
                except Exception:
                    logger.debug("BackgroundRunnerDaemon tick error", exc_info=True)
                self._stop_event.wait(timeout=self.poll_interval_seconds)

        self._thread = threading.Thread(target=_loop, name="astron-bg-daemon", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def status(self) -> dict[str, Any]:
        return {
            "running": bool(self._thread is not None and self._thread.is_alive()),
            "poll_interval_seconds": self.poll_interval_seconds,
            "ticks": self._ticks,
            "last_tick_at": self._last_tick_at,
            "last_summary": dict(self._last_summary),
        }


class RunFlowRequest(BaseModel):
    flow_id: str
    init_params: dict[str, Any] = Field(default_factory=dict)
    wait: bool = False
    timeout_seconds: float | None = Field(default=None, gt=0, le=3600)
    multi_run: bool = True
    queue_mode: bool = False
    callback_url: str = ""
    return_params: list[str] | None = None
    use_virtual_desktop: bool = False
    trigger_type: str = "api"
    trigger_name: str = ""
    token: str | None = None


class ImportFlowRequest(BaseModel):
    flow: FlowSpec | None = None
    flow_id: str | None = None
    name: str | None = None
    source_code: str | None = None
    description: str = ""
    overwrite: bool = True
    token: str | None = None


class DeleteFlowRequest(BaseModel):
    flow_id: str
    token: str | None = None


class ExecutionStatusRequest(BaseModel):
    execution_id: str
    token: str | None = None


class ExecutionControlRequest(BaseModel):
    execution_id: str
    action: ControlAction
    token: str | None = None


class FormSubmitRequest(BaseModel):
    execution_id: str
    input_json: dict[str, Any] = Field(default_factory=dict)
    token: str | None = None


class ExecutionHistoryRequest(BaseModel):
    flow_id: str | None = None
    limit: int = Field(default=20, ge=1, le=200)
    token: str | None = None


class SkillDirRequest(BaseModel):
    skill_dir: str
    overwrite: bool = True
    token: str | None = None


class ExportBuiltinSkillsRequest(BaseModel):
    target_dir: str | None = None
    token: str | None = None


class CreateWebhookTriggerRequest(BaseModel):
    flow_id: str
    name: str
    secret: str | None = None
    param_mapping: dict[str, str] = Field(default_factory=dict)
    enabled: bool = True
    token: str | None = None


class DeleteWebhookTriggerRequest(BaseModel):
    trigger_id: str
    token: str | None = None


class WebhookAuditQueryRequest(BaseModel):
    trigger_id: str | None = None
    limit: int = Field(default=50, ge=1, le=200)
    token: str | None = None


class UpsertConnectorRequest(BaseModel):
    connector_id: str
    provider: str
    name: str
    config: dict[str, Any] = Field(default_factory=dict)
    token: str | None = None


class DeleteConnectorRequest(BaseModel):
    connector_id: str
    token: str | None = None


class DeleteFileRequest(BaseModel):
    path: str
    token: str | None = None


class CreateScheduleRequest(BaseModel):
    flow_id: str
    name: str
    interval_seconds: int = Field(default=60, ge=5, le=86400 * 30)
    init_params: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True
    weekdays: list[int] = Field(default_factory=list)
    run_hours: list[int] = Field(default_factory=list)
    must_run: bool = False
    use_virtual_desktop: bool = False
    notify_webhook_url: str = ""
    token: str | None = None


class DeleteScheduleRequest(BaseModel):
    schedule_id: str
    token: str | None = None


class PackageFlowRequest(BaseModel):
    flow_id: str
    app_name: str | None = None
    port: int = Field(default=18080, ge=1024, le=65535)
    compile_exe: bool = False
    run_as_admin: bool = False
    auto_run: bool = False
    delay_seconds: int = Field(default=0, ge=0, le=3600)
    finish_exit: bool = False
    update_url: str = ""
    include_browser: bool | None = None
    bundle_runtime: bool = False
    single_file: bool = True
    hide_source: bool = False
    token: str | None = None


class BindHotkeyRequest(BaseModel):
    hotkey: str
    flow_id: str
    description: str = ""
    enabled: bool = True
    token: str | None = None


class DeleteHotkeyRequest(BaseModel):
    hotkey: str
    token: str | None = None


class AutostartConfigRequest(BaseModel):
    enabled: bool
    delay_seconds: int = Field(default=0, ge=0, le=3600)
    token: str | None = None


class ShareExportRequest(BaseModel):
    flow_id: str
    hide_source: bool = False
    token: str | None = None


class CheckUpdateRequest(BaseModel):
    manifest_url: str
    dry_run: bool = False
    token: str | None = None


class UvMcpCommandRequest(BaseModel):
    package_name: str
    extra_args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    python_version: str = "3.13"
    with_packages: list[str] = Field(default_factory=list)
    token: str | None = None


class CreateFileTriggerRequest(BaseModel):
    flow_id: str
    name: str
    watch_dir: str
    pattern: str = "*"
    events: list[str] = Field(default_factory=lambda: ["created", "modified"])
    token: str | None = None


class PollFileTriggerRequest(BaseModel):
    trigger_id: str | None = None
    token: str | None = None


class CreateEmailTriggerRequest(BaseModel):
    flow_id: str
    name: str
    sender_contains: str = ""
    subject_contains: str = ""
    require_attachment: bool = False
    token: str | None = None


class EvaluateEmailTriggerRequest(BaseModel):
    message: dict[str, Any]
    token: str | None = None


class DeleteEventTriggerRequest(BaseModel):
    trigger_id: str
    token: str | None = None


def _verify_token(
    request: Request,
    expected_token_fn: Callable[[], str] | None,
    body_token: str | None = None,
) -> None:
    if expected_token_fn is None:
        return
    expected = expected_token_fn()
    if not expected:
        return
    supplied = request.headers.get("x-astron-token") or request.headers.get("x-scheduler-token") or body_token or ""
    if not secrets.compare_digest(supplied, expected):
        raise HTTPException(status_code=401, detail="Invalid or missing API token.")


def create_local_api_router(
    manager: LocalExecutionManager,
    repo: LocalFlowRepository,
    sandbox: LocalFileSandbox,
    token_provider: Callable[[], str] | None = None,
    offline_store: OfflineWorkspaceStore | None = None,
    bundle_root: Path | None = None,
    catalog: AtomicCatalog | None = None,
    mcp_server: LocalMCPServer | None = None,
) -> APIRouter:
    """Create a FastAPI APIRouter exposing AstronRPA local execution and file OpenAPI."""
    router = APIRouter()

    def _guard_header(request: Request) -> None:
        _verify_token(request, token_provider)

    @router.post("/flows/list", dependencies=[Depends(_guard_header)])
    def list_flows() -> dict[str, Any]:
        flows = list(repo.list_flows())
        existing_ids = {f.get("flow_id") for f in flows}
        if offline_store is not None:
            designer_store = OfflineDesignerStore(offline_store.db_path)
            for proj in designer_store.list_projects():
                rid = proj["robotId"]
                if rid not in existing_ids:
                    flows.append(
                        {
                            "flow_id": rid,
                            "name": proj["name"],
                            "description": proj.get("description", ""),
                            "source": "offline_designer",
                            "updated_at": proj.get("updatedAt", 0),
                        }
                    )
        return {"ok": True, "count": len(flows), "flows": flows}

    @router.post("/flows/import")
    def import_flow(req: ImportFlowRequest, request: Request) -> dict[str, Any]:
        _verify_token(request, token_provider, req.token)
        try:
            if req.flow is not None:
                meta = repo.import_flow_spec(req.flow, overwrite=req.overwrite)
            elif req.flow_id and req.source_code is not None:
                meta = repo.import_python_flow(
                    flow_id=req.flow_id,
                    name=req.name or req.flow_id,
                    source_code=req.source_code,
                    description=req.description,
                    overwrite=req.overwrite,
                )
            else:
                raise HTTPException(status_code=422, detail="Provide either 'flow' or ('flow_id' + 'source_code').")
            return {"ok": True, "flow": meta}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/flows/delete")
    def delete_flow(req: DeleteFlowRequest, request: Request) -> dict[str, Any]:
        _verify_token(request, token_provider, req.token)
        try:
            repo.delete_flow(req.flow_id)
            return {"ok": True, "flow_id": req.flow_id}
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except (ValueError, PermissionError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/flows/schema")
    def flow_schema(req: DeleteFlowRequest, request: Request) -> dict[str, Any]:
        _verify_token(request, token_provider, req.token)
        try:
            return {"ok": True, "schema": repo.get_flow_schema(req.flow_id)}
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/flows/run")
    def run_flow(req: RunFlowRequest, request: Request) -> dict[str, Any]:
        _verify_token(request, token_provider, req.token)
        try:
            rec = manager.start(
                flow_id=req.flow_id,
                init_params=req.init_params,
                wait=req.wait,
                timeout_seconds=req.timeout_seconds,
                multi_run=req.multi_run,
                queue_mode=req.queue_mode,
                callback_url=req.callback_url,
                return_params=req.return_params,
                use_virtual_desktop=req.use_virtual_desktop,
                trigger_type=req.trigger_type,
                trigger_name=req.trigger_name,
            )
            return {"ok": True, "execution": rec.to_dict()}
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/executions/running", dependencies=[Depends(_guard_header)])
    def running_executions() -> dict[str, Any]:
        items = manager.list_running()
        return {"ok": True, "count": len(items), "executions": items}

    @router.post("/executions/status")
    def execution_status(req: ExecutionStatusRequest, request: Request) -> dict[str, Any]:
        _verify_token(request, token_provider, req.token)
        try:
            rec = manager.get_status(req.execution_id)
            return {"ok": True, "execution": rec.to_dict()}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @router.post("/executions/control")
    def execution_control(req: ExecutionControlRequest, request: Request) -> dict[str, Any]:
        _verify_token(request, token_provider, req.token)
        try:
            rec = manager.control(req.execution_id, req.action)
            return {"ok": True, "execution": rec.to_dict()}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @router.post("/executions/form-submit")
    def execution_form_submit(req: FormSubmitRequest, request: Request) -> dict[str, Any]:
        _verify_token(request, token_provider, req.token)
        try:
            res = manager.submit_form(req.execution_id, req.input_json)
            return {"ok": True, **res}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/executions/history")
    def execution_history(req: ExecutionHistoryRequest, request: Request) -> dict[str, Any]:
        _verify_token(request, token_provider, req.token)
        items = manager.list_history(flow_id=req.flow_id, limit=req.limit)
        return {"ok": True, "count": len(items), "executions": items}

    skills_mgr = SkillsManager((bundle_root or repo.root_dir.parent) / "skills")

    @router.get("/skills/list", dependencies=[Depends(_guard_header)])
    def skills_list() -> dict[str, Any]:
        items = skills_mgr.list_skills()
        return {"ok": True, "count": len(items), "skills": items}

    @router.post("/skills/validate")
    def skills_validate(req: SkillDirRequest, request: Request) -> dict[str, Any]:
        _verify_token(request, token_provider, req.token)
        return {"ok": True, **validate_skill_dir(req.skill_dir)}

    @router.post("/skills/import")
    def skills_import(req: SkillDirRequest, request: Request) -> dict[str, Any]:
        _verify_token(request, token_provider, req.token)
        try:
            skill = skills_mgr.import_skill_dir(req.skill_dir, overwrite=req.overwrite)
            return {"ok": True, "skill": skill}
        except (ValueError, FileExistsError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/skills/export-builtin")
    def skills_export_builtin(req: ExportBuiltinSkillsRequest, request: Request) -> dict[str, Any]:
        _verify_token(request, token_provider, req.token)
        active_cat = catalog if catalog is not None else manager.catalog
        return {"ok": True, **skills_mgr.export_builtin_skills(active_cat, target_dir=req.target_dir)}

    @router.post("/webhooks/list", dependencies=[Depends(_guard_header)])
    def webhooks_list() -> dict[str, Any]:
        if offline_store is None:
            return {"ok": True, "count": 0, "webhooks": []}
        items = [w.to_dict(include_secret=False) for w in offline_store.list_webhook_triggers()]
        return {"ok": True, "count": len(items), "webhooks": items}

    @router.post("/webhooks/create")
    def webhooks_create(req: CreateWebhookTriggerRequest, request: Request) -> dict[str, Any]:
        _verify_token(request, token_provider, req.token)
        if offline_store is None:
            raise HTTPException(status_code=503, detail="Offline store is not configured.")
        trig = offline_store.create_webhook_trigger(
            flow_id=req.flow_id,
            name=req.name,
            secret=req.secret,
            param_mapping=req.param_mapping,
            enabled=req.enabled,
        )
        return {
            "ok": True,
            "webhook": trig.to_dict(include_secret=True),
            "trigger_path": f"/local-api/v1/webhooks/trigger/{trig.trigger_id}",
        }

    @router.post("/webhooks/delete")
    def webhooks_delete(req: DeleteWebhookTriggerRequest, request: Request) -> dict[str, Any]:
        _verify_token(request, token_provider, req.token)
        if offline_store is None:
            raise HTTPException(status_code=503, detail="Offline store is not configured.")
        if not offline_store.delete_webhook_trigger(req.trigger_id):
            raise HTTPException(status_code=404, detail=f"Webhook trigger '{req.trigger_id}' not found.")
        return {"ok": True, "trigger_id": req.trigger_id}

    @router.post("/webhooks/audits")
    def webhooks_audits(req: WebhookAuditQueryRequest, request: Request) -> dict[str, Any]:
        _verify_token(request, token_provider, req.token)
        if offline_store is None:
            return {"ok": True, "count": 0, "audits": []}
        audits = offline_store.list_webhook_audits(trigger_id=req.trigger_id, limit=req.limit)
        return {"ok": True, "count": len(audits), "audits": audits}

    @router.post("/webhooks/trigger/{trigger_id}")
    async def webhooks_trigger(trigger_id: str, request: Request, wait: bool = False) -> dict[str, Any]:
        if offline_store is None:
            raise HTTPException(status_code=503, detail="Offline store is not configured.")
        trig = offline_store.get_webhook_trigger(trigger_id)
        if trig is None:
            raise HTTPException(status_code=404, detail=f"Webhook trigger '{trigger_id}' not found.")
        if not trig.enabled:
            offline_store.record_webhook_audit(trigger_id, trig.flow_id, status="rejected", detail="trigger_disabled")
            raise HTTPException(status_code=403, detail=f"Webhook trigger '{trigger_id}' is disabled.")

        raw_body = await request.body()
        sig = request.headers.get("x-astron-signature") or request.headers.get("x-hub-signature-256") or ""
        if not verify_webhook_signature(trig.secret, raw_body, sig):
            offline_store.record_webhook_audit(trigger_id, trig.flow_id, status="rejected", detail="invalid_signature")
            raise HTTPException(status_code=401, detail="Invalid webhook HMAC-SHA256 signature.")

        try:
            payload = await request.json() if raw_body else {}
        except Exception:
            payload = {}
        mapped = extract_mapped_params(payload if isinstance(payload, dict) else {}, trig.param_mapping)
        try:
            rec = manager.start(
                flow_id=trig.flow_id,
                init_params=mapped,
                wait=wait,
                trigger_type="webhook",
                trigger_name=trig.name,
            )
            audit = offline_store.record_webhook_audit(
                trigger_id,
                trig.flow_id,
                status="triggered",
                execution_id=rec.execution_id,
                detail=f"mapped_keys={sorted(mapped.keys())}",
            )
            return {"ok": True, "execution": rec.to_dict(), "audit": audit}
        except Exception as exc:
            offline_store.record_webhook_audit(trigger_id, trig.flow_id, status="error", detail=str(exc))
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/capture/export")
    def capture_export(req: TaskCaptureExportRequest, request: Request) -> dict[str, Any]:
        _verify_token(request, token_provider, req.token)
        dsl_draft = TaskCaptureExporter.generate_dsl_draft(
            flow_id=req.flow_id,
            name=req.title,
            events=req.events,
            description=req.description,
        )
        sop_info: dict[str, Any] | None = None
        if req.export_docx:
            out_dir = (bundle_root or repo.root_dir.parent) / "captures"
            sop_info = TaskCaptureExporter.generate_sop_docx(
                title=req.title,
                events=req.events,
                output_docx_path=out_dir / f"{req.flow_id}_sop.docx",
                author=req.author,
                description=req.description,
            )
        return {"ok": True, "dsl_draft": dsl_draft, "sop": sop_info}

    ipaas_vault = IPaaSCredentialVault((bundle_root or repo.root_dir.parent) / "ipaas_vault.sqlite3")

    @router.get("/ipaas/connectors/list", dependencies=[Depends(_guard_header)])
    def ipaas_list_connectors(provider: str | None = None) -> dict[str, Any]:
        items = [c.to_dict(mask_secrets=True) for c in ipaas_vault.list_connectors(provider=provider)]
        return {"ok": True, "count": len(items), "connectors": items}

    @router.post("/ipaas/connectors/upsert")
    def ipaas_upsert_connector(req: UpsertConnectorRequest, request: Request) -> dict[str, Any]:
        _verify_token(request, token_provider, req.token)
        prof = ipaas_vault.upsert_connector(req.connector_id, req.provider, req.name, req.config)
        return {"ok": True, "connector": prof.to_dict(mask_secrets=True)}

    @router.post("/ipaas/connectors/delete")
    def ipaas_delete_connector(req: DeleteConnectorRequest, request: Request) -> dict[str, Any]:
        _verify_token(request, token_provider, req.token)
        if not ipaas_vault.delete_connector(req.connector_id):
            raise HTTPException(status_code=404, detail=f"Connector '{req.connector_id}' not found.")
        return {"ok": True, "connector_id": req.connector_id}

    @router.post("/files/upload")
    async def upload_file(
        request: Request,
        file: Annotated[UploadFile, File(...)],
        exist_action: Annotated[ExistAction, Form()] = ExistAction.RENAME,
        token: Annotated[str | None, Form()] = None,
    ) -> dict[str, Any]:
        _verify_token(request, token_provider, token)
        content = await file.read()
        try:
            info = sandbox.upload(file.filename or "upload.bin", content, exist_action=exist_action)
            return {"ok": True, "file": info}
        except FileExistsError as exc:
            raise HTTPException(status_code=409, detail=str(exc))
        except (ValueError, PermissionError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/files/delete")
    def delete_file(req: DeleteFileRequest, request: Request) -> dict[str, Any]:
        _verify_token(request, token_provider, req.token)
        try:
            sandbox.delete(req.path)
            return {"ok": True, "path": req.path}
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc))

    @router.post("/schedules/list", dependencies=[Depends(_guard_header)])
    def list_schedules() -> dict[str, Any]:
        if offline_store is None:
            return {"ok": True, "count": 0, "schedules": []}
        items = [s.to_dict() for s in offline_store.list_schedules()]
        return {"ok": True, "count": len(items), "schedules": items}

    @router.post("/schedules/create")
    def create_schedule(req: CreateScheduleRequest, request: Request) -> dict[str, Any]:
        _verify_token(request, token_provider, req.token)
        if offline_store is None:
            raise HTTPException(status_code=503, detail="Offline schedule store is not configured.")
        try:
            sched = offline_store.create_schedule(
                flow_id=req.flow_id,
                name=req.name,
                interval_seconds=req.interval_seconds,
                init_params=req.init_params,
                enabled=req.enabled,
                weekdays=req.weekdays,
                run_hours=req.run_hours,
                must_run=req.must_run,
                use_virtual_desktop=req.use_virtual_desktop,
                notify_webhook_url=req.notify_webhook_url,
            )
            return {"ok": True, "schedule": sched.to_dict()}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/schedules/delete")
    def delete_schedule(req: DeleteScheduleRequest, request: Request) -> dict[str, Any]:
        _verify_token(request, token_provider, req.token)
        if offline_store is None:
            raise HTTPException(status_code=503, detail="Offline schedule store is not configured.")
        deleted = offline_store.delete_schedule(req.schedule_id)
        if not deleted:
            raise HTTPException(status_code=404, detail=f"Schedule '{req.schedule_id}' not found.")
        return {"ok": True, "schedule_id": req.schedule_id}

    @router.post("/flows/package/preflight")
    def package_flow_preflight(req: DeleteFlowRequest, request: Request) -> dict[str, Any]:
        _verify_token(request, token_provider, req.token)
        try:
            flow_dir = repo.get_flow_dir(req.flow_id)
        except (FileNotFoundError, ValueError) as exc:
            if offline_store is not None and str(req.flow_id).startswith("local_"):
                designer_store = OfflineDesignerStore(offline_store.db_path)
                staging_dir = (bundle_root or repo.root_dir.parent) / "exported_flows" / req.flow_id
                try:
                    flow_dir = designer_store.materialize_flow_dir(req.flow_id, staging_dir)
                except FileNotFoundError as exc2:
                    raise HTTPException(status_code=404, detail=str(exc2))
            else:
                raise HTTPException(status_code=404, detail=str(exc))
        return {"ok": True, "preflight": preflight_package_check(flow_dir)}

    @router.post("/flows/package")
    def package_flow(req: PackageFlowRequest, request: Request) -> dict[str, Any]:
        _verify_token(request, token_provider, req.token)
        try:
            flow_dir = repo.get_flow_dir(req.flow_id)
        except (FileNotFoundError, ValueError) as exc:
            if offline_store is not None and str(req.flow_id).startswith("local_"):
                designer_store = OfflineDesignerStore(offline_store.db_path)
                staging_dir = (bundle_root or repo.root_dir.parent) / "exported_flows" / req.flow_id
                try:
                    flow_dir = designer_store.materialize_flow_dir(req.flow_id, staging_dir)
                except FileNotFoundError as exc2:
                    raise HTTPException(status_code=404, detail=str(exc2))
            else:
                raise HTTPException(status_code=404, detail=str(exc))
        dist_root = (bundle_root or repo.root_dir.parent) / "packages"
        safe_name = (req.app_name or req.flow_id).strip()
        if not safe_name or "/" in safe_name or "\\" in safe_name or ".." in safe_name:
            raise HTTPException(status_code=400, detail="Invalid app_name for packaging.")
        try:
            result = build_standalone_exe_bundle(
                flow_dir=flow_dir,
                output_dir=dist_root if req.single_file else (dist_root / safe_name),
                app_name=safe_name,
                port=req.port,
                compile_exe=req.compile_exe,
                run_as_admin=req.run_as_admin,
                auto_run=req.auto_run,
                delay_seconds=req.delay_seconds,
                finish_exit=req.finish_exit,
                update_url=req.update_url,
                include_browser=req.include_browser,
                bundle_runtime=req.bundle_runtime,
                single_file=req.single_file,
                hide_source=req.hide_source,
            )
            return {"ok": True, "package": result}
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/hotkeys/list", dependencies=[Depends(_guard_header)])
    def list_hotkeys() -> dict[str, Any]:
        if offline_store is None:
            return {"ok": True, "count": 0, "hotkeys": []}
        items = offline_store.list_hotkeys()
        return {"ok": True, "count": len(items), "hotkeys": items}

    @router.post("/hotkeys/bind")
    def bind_hotkey(req: BindHotkeyRequest, request: Request) -> dict[str, Any]:
        _verify_token(request, token_provider, req.token)
        if offline_store is None:
            raise HTTPException(status_code=503, detail="Offline store is not configured.")
        try:
            item = offline_store.bind_hotkey(req.hotkey, req.flow_id, req.description, req.enabled)
            return {"ok": True, "hotkey": item}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/hotkeys/delete")
    def delete_hotkey(req: DeleteHotkeyRequest, request: Request) -> dict[str, Any]:
        _verify_token(request, token_provider, req.token)
        if offline_store is None:
            raise HTTPException(status_code=503, detail="Offline store is not configured.")
        if not offline_store.delete_hotkey(req.hotkey):
            raise HTTPException(status_code=404, detail=f"Hotkey '{req.hotkey}' not found.")
        return {"ok": True, "hotkey": req.hotkey}

    @router.get("/settings/autostart", dependencies=[Depends(_guard_header)])
    def get_autostart() -> dict[str, Any]:
        cfg = offline_store.get_setting("autostart", {"enabled": False, "delay_seconds": 0}) if offline_store else {}
        return {"ok": True, "autostart": cfg}

    @router.post("/settings/autostart")
    def set_autostart(req: AutostartConfigRequest, request: Request) -> dict[str, Any]:
        _verify_token(request, token_provider, req.token)
        if offline_store is None:
            raise HTTPException(status_code=503, detail="Offline store is not configured.")
        cfg = {"enabled": bool(req.enabled), "delay_seconds": int(req.delay_seconds)}
        offline_store.set_setting("autostart", cfg)
        return {"ok": True, "autostart": cfg}

    @router.post("/flows/share/export")
    def share_export(req: ShareExportRequest, request: Request) -> dict[str, Any]:
        _verify_token(request, token_provider, req.token)
        try:
            flow_dir = repo.get_flow_dir(req.flow_id)
        except (FileNotFoundError, ValueError) as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        share_root = (bundle_root or repo.root_dir.parent) / "shares"
        out_path = share_root / f"{req.flow_id}.astron"
        return {"ok": True, "share": export_share_archive(flow_dir, out_path, hide_source=req.hide_source)}

    @router.post("/system/check-update")
    def check_update(req: CheckUpdateRequest, request: Request) -> dict[str, Any]:
        _verify_token(request, token_provider, req.token)
        updater = StandaloneAutoUpdater(
            bundle_dir=bundle_root or repo.root_dir.parent,
            is_busy_fn=lambda: len(manager.list_running()) > 0,
        )
        try:
            return {"ok": True, "update": updater.check_and_apply(req.manifest_url, dry_run=req.dry_run)}
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    uv_mgr = UvRuntimeManager(bundle_dir=bundle_root or repo.root_dir.parent)

    @router.get("/runtime/uv/status", dependencies=[Depends(_guard_header)])
    def uv_runtime_status() -> dict[str, Any]:
        return {"ok": True, "runtime": uv_mgr.get_runtime_status()}

    @router.post("/runtime/uv/mcp-command")
    def uv_runtime_mcp_command(req: UvMcpCommandRequest, request: Request) -> dict[str, Any]:
        _verify_token(request, token_provider, req.token)
        try:
            spec = uv_mgr.build_mcp_launch_command(
                package_name=req.package_name,
                extra_args=req.extra_args,
                env=req.env,
                python_version=req.python_version,
                with_packages=req.with_packages,
            )
            return {"ok": True, **spec}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    def _dispatch_event_trigger(flow_id: str, payload: dict[str, Any], trigger_type: str) -> dict[str, Any]:
        rec = manager.start(
            flow_id=flow_id,
            init_params=payload,
            wait=True,
            trigger_type=trigger_type,
            trigger_name=str(payload.get("trigger_name", "")),
        )
        return rec.to_dict()

    event_triggers = EventTriggerManager(dispatch_fn=_dispatch_event_trigger)

    @router.post("/triggers/file/create")
    def create_file_trigger(req: CreateFileTriggerRequest, request: Request) -> dict[str, Any]:
        _verify_token(request, token_provider, req.token)
        trig = event_triggers.create_file_trigger(
            flow_id=req.flow_id,
            name=req.name,
            watch_dir=req.watch_dir,
            pattern=req.pattern,
            events=req.events,
        )
        return {"ok": True, "trigger": trig}

    @router.post("/triggers/file/poll")
    def poll_file_triggers(req: PollFileTriggerRequest, request: Request) -> dict[str, Any]:
        _verify_token(request, token_provider, req.token)
        fired = event_triggers.poll_file_triggers(trigger_id=req.trigger_id)
        return {"ok": True, "fired_count": len(fired), "fired": fired}

    @router.post("/triggers/email/create")
    def create_email_trigger(req: CreateEmailTriggerRequest, request: Request) -> dict[str, Any]:
        _verify_token(request, token_provider, req.token)
        trig = event_triggers.create_email_trigger(
            flow_id=req.flow_id,
            name=req.name,
            sender_contains=req.sender_contains,
            subject_contains=req.subject_contains,
            require_attachment=req.require_attachment,
        )
        return {"ok": True, "trigger": trig}

    @router.post("/triggers/email/evaluate")
    def evaluate_email_trigger(req: EvaluateEmailTriggerRequest, request: Request) -> dict[str, Any]:
        _verify_token(request, token_provider, req.token)
        matched = event_triggers.evaluate_email_message(req.message)
        return {"ok": True, "matched_count": len(matched), "matched": matched}

    @router.get("/triggers/list", dependencies=[Depends(_guard_header)])
    def list_event_triggers() -> dict[str, Any]:
        items = event_triggers.list_triggers()
        return {"ok": True, "count": len(items), "triggers": items}

    @router.post("/triggers/delete")
    def delete_event_trigger(req: DeleteEventTriggerRequest, request: Request) -> dict[str, Any]:
        _verify_token(request, token_provider, req.token)
        if not event_triggers.delete_trigger(req.trigger_id):
            raise HTTPException(status_code=404, detail=f"Event trigger '{req.trigger_id}' not found.")
        return {"ok": True, "trigger_id": req.trigger_id}

    im_bots = IMBotTriggerManager(dispatch_fn=_dispatch_event_trigger)

    @router.get("/triggers/im-bots/list", dependencies=[Depends(_guard_header)])
    def list_im_bot_triggers() -> dict[str, Any]:
        items = im_bots.list_bots()
        return {"ok": True, "count": len(items), "bots": items}

    @router.post("/triggers/im-bots/create")
    def create_im_bot_trigger(payload: dict[str, Any] = Body(default_factory=dict), request: Request = None) -> dict[str, Any]:
        if request is not None:
            _verify_token(request, token_provider, payload.get("token"))
        try:
            bot = im_bots.create_bot(
                platform=str(payload.get("platform") or ""),
                name=str(payload.get("name") or ""),
                flow_id=str(payload.get("flow_id") or ""),
                app_id=str(payload.get("app_id") or ""),
                app_secret=str(payload.get("app_secret") or ""),
                keyword_prefix=str(payload.get("keyword_prefix") or ""),
                reply_mode=str(payload.get("reply_mode") or "stream"),
            )
            return {"ok": True, "bot": bot}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/triggers/im-bots/start")
    def start_im_bot_trigger(payload: dict[str, Any] = Body(default_factory=dict), request: Request = None) -> dict[str, Any]:
        if request is not None:
            _verify_token(request, token_provider, payload.get("token"))
        bid = str(payload.get("bot_trigger_id") or "")
        try:
            return {"ok": True, "bot": im_bots.start_bot(bid)}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @router.post("/triggers/im-bots/stop")
    def stop_im_bot_trigger(payload: dict[str, Any] = Body(default_factory=dict), request: Request = None) -> dict[str, Any]:
        if request is not None:
            _verify_token(request, token_provider, payload.get("token"))
        bid = str(payload.get("bot_trigger_id") or "")
        bot = im_bots.stop_bot(bid)
        if bot is None:
            raise HTTPException(status_code=404, detail=f"IM bot trigger '{bid}' not found.")
        return {"ok": True, "bot": bot}

    @router.post("/triggers/im-bots/delete")
    def delete_im_bot_trigger(payload: dict[str, Any] = Body(default_factory=dict), request: Request = None) -> dict[str, Any]:
        if request is not None:
            _verify_token(request, token_provider, payload.get("token"))
        bid = str(payload.get("bot_trigger_id") or "")
        if not im_bots.delete_bot(bid):
            raise HTTPException(status_code=404, detail=f"IM bot trigger '{bid}' not found.")
        return {"ok": True, "bot_trigger_id": bid}

    @router.post("/triggers/im-bots/test")
    def test_im_bot_trigger(payload: dict[str, Any] = Body(default_factory=dict), request: Request = None) -> dict[str, Any]:
        if request is not None:
            _verify_token(request, token_provider, payload.get("token"))
        bid = str(payload.get("bot_trigger_id") or "")
        raw_event = payload.get("event") if isinstance(payload.get("event"), dict) else {"text": str(payload.get("text") or "")}
        try:
            res = im_bots.handle_incoming_event(bid, raw_event)
            return {"ok": True, "dispatch": res}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @router.post("/copilot/magic-step")
    def copilot_magic_step(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        desc = str(payload.get("description") or "").strip()
        if not desc:
            raise HTTPException(status_code=400, detail="description must not be empty")
        from astronverse.ai.screen_agent import ScreenAgent

        res = ScreenAgent.magic_generate_step(
            description=desc,
            input_schema=payload.get("input_schema"),
            custom_code=str(payload.get("custom_code") or ""),
        )
        return {"ok": True, "magic_step": res}

    @router.post("/copilot/review")
    def copilot_review(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        project_id = str(payload.get("project_id") or "").strip()
        issues: list[dict[str, Any]] = []
        node_count = 0
        if offline_store is not None and project_id:
            designer = OfflineDesignerStore(offline_store.db_path)
            procs = designer.list_processes(project_id)
            for p in procs:
                for idx, node in enumerate(p.get("nodes") or []):
                    node_count += 1
                    if not isinstance(node, dict):
                        continue
                    key = str(node.get("key") or node.get("atomic_id") or "")
                    if key and "." in key and not key.startswith("Code.") and catalog.get(key) is None:
                        issues.append({"severity": "error", "process": p["name"], "step": idx + 1, "msg": f"未知原子指令: {key}"})
                    raw_str = json.dumps(node, ensure_ascii=False)
                    if any(sec in raw_str.lower() for sec in ("sk-", "password", "secret_key")) and "var" not in raw_str.lower():
                        issues.append({"severity": "warning", "process": p["name"], "step": idx + 1, "msg": "疑似硬编码敏感凭据，建议改用凭据库或变量"})
        score = max(0, 100 - sum(15 if i["severity"] == "error" else 5 for i in issues))
        return {
            "ok": True,
            "project_id": project_id,
            "node_count": node_count,
            "score": score,
            "issue_count": len(issues),
            "issues": issues,
        }

    active_mcp = mcp_server if mcp_server is not None else LocalMCPServer(catalog=catalog)
    closed_loop_copilot = ClosedLoopCopilot(active_mcp)
    recorder_mgr = ActionRecorderManager()

    @router.post("/copilot/chat-loop")
    def copilot_chat_loop(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            return closed_loop_copilot.chat_plan_and_generate(
                prompt=str(payload.get("prompt") or ""),
                project_id=str(payload.get("project_id") or ""),
                probe_excel_path=str(payload.get("probe_excel_path") or ""),
                current_nodes=payload.get("current_nodes"),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/copilot/diagnose-repair")
    def copilot_diagnose_repair(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return closed_loop_copilot.diagnose_and_repair(
            error_message=str(payload.get("error_message") or ""),
            failed_step_index=int(payload.get("failed_step_index", 0) or 0),
            nodes=list(payload.get("nodes") or []),
            flow_id=str(payload.get("flow_id") or ""),
        )

    @router.post("/recorder/start")
    def recorder_start(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {"ok": True, **recorder_mgr.start_session(
            mode=str(payload.get("mode") or "web"),
            start_url=str(payload.get("start_url") or ""),
            browser_session_id=str(payload.get("browser_session_id") or ""),
            attach_os_hook=bool(payload.get("attach_os_hook", False)),
        )}

    @router.post("/recorder/record-event")
    def recorder_record_event(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        sid = str(payload.get("session_id") or "")
        ev = payload.get("event") if isinstance(payload.get("event"), dict) else payload
        try:
            return {"ok": True, **recorder_mgr.record_event(sid, ev)}
        except (KeyError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/recorder/stop-compile")
    def recorder_stop_compile(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        sid = str(payload.get("session_id") or "")
        try:
            return {"ok": True, **recorder_mgr.stop_and_compile(sid)}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @router.get("/recorder/status")
    def recorder_status(session_id: str = "") -> dict[str, Any]:
        try:
            return {"ok": True, **recorder_mgr.get_status(session_id)}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @router.post("/scraper-wizard/infer")
    def scraper_wizard_infer(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            bsid = str(payload.get("browser_session_id") or "").strip()
            if bsid and not payload.get("sample_selectors"):
                return start_live_cdp_scrape_picker(bsid)
            return {"ok": True, **infer_similar_selector(list(payload.get("sample_selectors") or []))}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/scraper-wizard/generate")
    def scraper_wizard_generate(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            bsid = str(payload.get("browser_session_id") or "").strip()
            if bool(payload.get("execute_live")) and bsid:
                return scrape_paginated_live_cdp(
                    browser_session_id=bsid,
                    fields=list(payload.get("fields") or []),
                    container_selector=str(payload.get("container_selector") or ""),
                    next_page_selector=str(payload.get("next_page_selector") or ""),
                    max_pages=int(payload.get("max_pages", 5) or 5),
                )
            return {
                "ok": True,
                **generate_pagination_scrape_flow(
                    url=str(payload.get("url") or ""),
                    fields=list(payload.get("fields") or []),
                    container_selector=str(payload.get("container_selector") or ""),
                    next_page_selector=str(payload.get("next_page_selector") or ""),
                    max_pages=int(payload.get("max_pages", 10) or 10),
                    scroll_load=bool(payload.get("scroll_load", False)),
                    output_excel=str(payload.get("output_excel") or "scraped_data.xlsx"),
                ),
            }
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/form-designer/validate")
    def form_designer_validate(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {"ok": True, **validate_form_submission(dict(payload.get("schema") or {}), dict(payload.get("values") or {}))}

    @router.post("/form-designer/compile")
    def form_designer_compile(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {
            "ok": True,
            **compile_form_to_atomic_and_html(
                dict(payload.get("schema") or {}),
                output_var=str(payload.get("output_var") or "form_data"),
            ),
        }

    cluster_hub = LanClusterHub()

    @router.get("/cluster/workers")
    def cluster_list_workers() -> dict[str, Any]:
        items = cluster_hub.list_workers()
        return {"ok": True, "count": len(items), "workers": items}

    @router.post("/cluster/workers/register")
    def cluster_register_worker(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            w = cluster_hub.register_worker(
                worker_id=str(payload.get("worker_id") or ""),
                name=str(payload.get("name") or ""),
                base_url=str(payload.get("base_url") or ""),
                tags=payload.get("tags"),
                max_concurrency=int(payload.get("max_concurrency", 2) or 2),
            )
            return {"ok": True, "worker": w}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/cluster/workers/heartbeat")
    def cluster_worker_heartbeat(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            w = cluster_hub.heartbeat(
                worker_id=str(payload.get("worker_id") or ""),
                active_jobs=int(payload.get("active_jobs", 0) or 0),
                cpu_pct=float(payload.get("cpu_pct", 0.0) or 0.0),
                mem_pct=float(payload.get("mem_pct", 0.0) or 0.0),
            )
            return {"ok": True, "worker": w}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @router.post("/cluster/workers/remove")
    def cluster_remove_worker(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        wid = str(payload.get("worker_id") or "")
        if not cluster_hub.remove_worker(wid):
            raise HTTPException(status_code=404, detail=f"Worker '{wid}' not found")
        return {"ok": True, "worker_id": wid}

    @router.post("/cluster/dispatch")
    def cluster_dispatch(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            job = cluster_hub.dispatch_task(
                flow_id=str(payload.get("flow_id") or ""),
                init_params=payload.get("init_params"),
                target_tag=str(payload.get("target_tag") or ""),
                dry_run=bool(payload.get("dry_run", False)),
                token=str(payload.get("token") or ""),
            )
            return {"ok": True, "job": job}
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.get("/cluster/jobs")
    def cluster_list_jobs(limit: int = 50) -> dict[str, Any]:
        items = cluster_hub.list_jobs(limit=limit)
        return {"ok": True, "count": len(items), "jobs": items}

    @router.get("/templates/list")
    def templates_list(category: str = "", query: str = "") -> dict[str, Any]:
        return {"ok": True, **list_scenario_templates(category=category, query=query)}

    @router.post("/templates/instantiate")
    def templates_instantiate(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            return {
                "ok": True,
                **instantiate_scenario_template(
                    template_id=str(payload.get("template_id") or ""),
                    params=payload.get("params"),
                ),
            }
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @router.post("/runtime/verify")
    def runtime_verify(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        actual = payload.get("actual", payload.get("result"))
        assertions = list(payload.get("assertions") or [])
        return verify_runtime_output(actual_result=actual, assertions=assertions)

    @router.post("/runtime/artifact-context")
    def runtime_artifact_context(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        paths = list(payload.get("paths") or [])
        max_chars = int(payload.get("max_preview_chars", 2000) or 2000)
        return {"ok": True, **build_artifact_context(paths=paths, max_preview_chars=max_chars)}

    @router.post("/runtime/packages/install")
    def runtime_packages_install(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            return safe_install_python_package(
                package_spec=str(payload.get("package_spec") or payload.get("package") or ""),
                dry_run=bool(payload.get("dry_run", False)),
                index_url=str(payload.get("index_url") or ""),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/apps/log/read")
    def apps_log_read(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        log_root = getattr(manager, "log_dir", None) or (
            (Path(bundle_root) / "executions") if bundle_root is not None else (Path.home() / ".astron-rpa" / "executions")
        )
        return read_or_export_execution_logs(
            log_dir=log_root,
            execution_id=str(payload.get("execution_id") or ""),
            tail_lines=int(payload.get("tail_lines", 100) or 100),
            export_path=str(payload.get("export_path") or ""),
        )

    sys_root = Path(bundle_root).resolve() if bundle_root is not None else (Path.home() / ".astron-rpa")
    hotkey_mgr = GlobalHotkeyManager(sys_root / "global_hotkeys.sqlite3")
    autorun_mgr = AutoRunManager(sys_root / "autorun_state.json")
    dep_mgr = ProjectDependencyManager(sys_root / "dep_cache.sqlite3")

    @router.get("/triggers/hotkeys/list")
    def hotkeys_list() -> dict[str, Any]:
        items = hotkey_mgr.list_hotkeys()
        return {"ok": True, "count": len(items), "hotkeys": items}

    @router.post("/triggers/hotkeys/bind")
    def hotkeys_bind(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            binding = hotkey_mgr.bind_hotkey(
                hotkey=str(payload.get("hotkey") or ""),
                flow_id=str(payload.get("flow_id") or ""),
                name=str(payload.get("name") or ""),
                action=str(payload.get("action") or "run_flow"),
                init_params=payload.get("init_params"),
                enabled=bool(payload.get("enabled", True)),
                overwrite=bool(payload.get("overwrite", False)),
            )
            return {"ok": True, "binding": binding}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/triggers/hotkeys/delete")
    def hotkeys_delete(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            deleted = hotkey_mgr.delete_hotkey(str(payload.get("hotkey") or ""))
            return {"ok": True, "deleted": deleted}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/triggers/hotkeys/trigger")
    def hotkeys_trigger(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            res = hotkey_mgr.resolve_trigger(str(payload.get("hotkey") or ""))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        if not res["matched"]:
            return {"ok": True, **res, "execution": None}
        binding = res["binding"]
        if bool(payload.get("dry_run", False)) or binding.get("action") != "run_flow":
            return {"ok": True, **res, "execution": None}
        try:
            rec = manager.start(
                flow_id=str(binding["flow_id"]),
                init_params=dict(binding.get("init_params") or {}),
                wait=False,
                trigger_type="hotkey",
                trigger_name=str(binding["hotkey"]),
            )
            return {"ok": True, **res, "execution": rec.to_dict()}
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.get("/system/autorun/status")
    def system_autorun_status() -> dict[str, Any]:
        return {"ok": True, **autorun_mgr.get_status()}

    @router.post("/system/autorun/configure")
    def system_autorun_configure(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        res = autorun_mgr.configure(
            enabled=bool(payload.get("enabled", False)),
            boot_flows=payload.get("boot_flows"),
            executable=str(payload.get("executable") or ""),
            apply_os_registration=bool(payload.get("apply_os_registration", False)),
            autostart_dir=payload.get("autostart_dir"),
        )
        return {"ok": True, **res}

    @router.post("/project/deps/analyze")
    def project_deps_analyze(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            return {
                "ok": True,
                **dep_mgr.analyze_project(
                    project_dir=str(payload.get("project_dir") or ""),
                    force_refresh=bool(payload.get("force_refresh", False)),
                ),
            }
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @router.post("/project/deps/validate-requirements")
    def project_deps_validate_requirements(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {
            "ok": True,
            **dep_mgr.validate_requirements(
                requirements_text=str(payload.get("requirements_text") or ""),
                mirror=str(payload.get("mirror") or "tsinghua"),
            ),
        }

    @router.post("/datatable/preview-edit")
    def datatable_preview_edit(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            return preview_or_edit_datatable(
                file_path=str(payload.get("file_path") or ""),
                edits=payload.get("edits"),
                max_rows=int(payload.get("max_rows", 50) or 50),
                save=bool(payload.get("save", False)),
            )
        except (FileNotFoundError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    mutex_mgr = ResourceMutexManager(sys_root / "resource_locks.sqlite3")
    catchup_engine = MissedScheduleCatchupEngine(sys_root / "must_run_schedules.sqlite3")
    thinking_stream = ThinkingLogStream()
    permission_mgr = SessionPermissionManager()

    def _run_subworkflow(fid: str, params: dict[str, Any]) -> dict[str, Any]:
        rec = manager.start(
            flow_id=fid,
            init_params=params,
            wait=True,
            timeout_seconds=120.0,
            trigger_type="workflow_call",
            trigger_name=fid,
        )
        return rec.to_dict()

    subworkflow_caller = SubWorkflowCaller(_run_subworkflow)

    @router.post("/locks/acquire")
    def locks_acquire(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            return mutex_mgr.acquire(
                resource_key=str(payload.get("resource_key") or ""),
                owner_id=str(payload.get("owner_id") or ""),
                ttl_seconds=float(payload.get("ttl_seconds", 60.0) or 60.0),
                metadata=payload.get("metadata"),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/locks/unlock")
    def locks_unlock(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return mutex_mgr.unlock(
            resource_key=str(payload.get("resource_key") or ""),
            owner_id=str(payload.get("owner_id") or ""),
            force=bool(payload.get("force", False)),
        )

    @router.get("/locks/list")
    def locks_list() -> dict[str, Any]:
        items = mutex_mgr.list_locks()
        return {"ok": True, "count": len(items), "locks": items}

    @router.post("/schedules/must-run/upsert")
    def schedules_must_run_upsert(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        import time as _time

        try:
            sched = catchup_engine.upsert_schedule(
                schedule_id=str(payload.get("schedule_id") or ""),
                flow_id=str(payload.get("flow_id") or ""),
                next_due_at=float(payload.get("next_due_at") or _time.time()),
                interval_minutes=int(payload.get("interval_minutes", 60) or 60),
                must_run=bool(payload.get("must_run", True)),
                catchup_window_minutes=int(payload.get("catchup_window_minutes", 720) or 720),
                name=str(payload.get("name") or ""),
                enabled=bool(payload.get("enabled", True)),
            )
            return {"ok": True, "schedule": sched}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/schedules/must-run/evaluate")
    def schedules_must_run_evaluate(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {
            "ok": True,
            **catchup_engine.evaluate_missed_runs(
                now=payload.get("now"),
                mark_dispatched=bool(payload.get("mark_dispatched", True)),
            ),
        }

    @router.post("/workflows/call")
    def workflows_call(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            if bool(payload.get("dry_run", False)):
                dry_caller = SubWorkflowCaller(lambda fid, p: {"flow_id": fid, "echo": p})
                return dry_caller.call(
                    flow_id=str(payload.get("flow_id") or ""),
                    init_params=payload.get("init_params"),
                    return_params=payload.get("return_params"),
                    call_stack=payload.get("call_stack"),
                )
            return subworkflow_caller.call(
                flow_id=str(payload.get("flow_id") or ""),
                init_params=payload.get("init_params"),
                return_params=payload.get("return_params"),
                call_stack=payload.get("call_stack"),
            )
        except (ValueError, FileNotFoundError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/executions/thinking/push")
    def executions_thinking_push(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        ev = thinking_stream.push(
            execution_id=str(payload.get("execution_id") or "default"),
            stage=str(payload.get("stage") or "step"),
            message=str(payload.get("message") or ""),
            progress_pct=payload.get("progress_pct"),
            metadata=payload.get("metadata"),
        )
        return {"ok": True, "event": ev}

    @router.post("/executions/thinking/read")
    def executions_thinking_read(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {
            "ok": True,
            **thinking_stream.read(
                execution_id=str(payload.get("execution_id") or "default"),
                since_seq=int(payload.get("since_seq", 0) or 0),
            ),
        }

    @router.post("/custom-instructions/create")
    def custom_instructions_create(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            return create_custom_python_instruction(
                workspace_dir=sys_root,
                name=str(payload.get("name") or ""),
                title=str(payload.get("title") or ""),
                description=str(payload.get("description") or ""),
                params=list(payload.get("params") or []),
                body_code=str(payload.get("body_code") or "return None"),
                output_name=str(payload.get("output_name") or "result"),
                overwrite=bool(payload.get("overwrite", True)),
            )
        except (ValueError, FileExistsError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.get("/custom-instructions/list")
    def custom_instructions_list() -> dict[str, Any]:
        items = list_custom_python_instructions(sys_root)
        return {"ok": True, "count": len(items), "instructions": items}

    @router.post("/agent/permission/request")
    def agent_permission_request(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        if payload.get("set_auto_approve") is not None:
            return {
                "ok": True,
                **permission_mgr.set_auto_approve(
                    session_id=str(payload.get("session_id") or "default"),
                    enabled=bool(payload.get("set_auto_approve")),
                ),
            }
        return {
            "ok": True,
            **permission_mgr.request_permission(
                session_id=str(payload.get("session_id") or "default"),
                tool_name=str(payload.get("tool_name") or ""),
                action=str(payload.get("action") or "execute"),
                risk_level=str(payload.get("risk_level") or "medium"),
                path_or_scope=str(payload.get("path_or_scope") or ""),
                params=payload.get("params"),
                description=str(payload.get("description") or ""),
            ),
        }

    @router.post("/agent/permission/decide")
    def agent_permission_decide(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            return {
                "ok": True,
                **permission_mgr.decide(
                    permission_id=str(payload.get("permission_id") or ""),
                    decision=str(payload.get("decision") or ""),
                ),
            }
        except (KeyError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/agent/history/compact")
    def agent_history_compact(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {
            "ok": True,
            **compact_conversation_history(
                messages=list(payload.get("messages") or []),
                keep_recent=int(payload.get("keep_recent", 6) or 6),
                max_summary_chars=int(payload.get("max_summary_chars", 2000) or 2000),
            ),
        }

    @router.post("/elements/heal")
    def elements_heal(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.browser.element_healer import ElementHealer

        if payload.get("session_id"):
            fp = payload.get("fingerprint") or ElementHealer.make_element_fingerprint(
                element_info=dict(payload.get("element_info") or {})
            )
            return {
                "ok": True,
                **ElementHealer.rescan_and_heal_on_page(
                    str(payload["session_id"]),
                    fingerprint=dict(fp),
                    min_score=float(payload.get("min_score", 0.55) or 0.55),
                ),
            }
        if payload.get("candidates") is not None:
            fp = payload.get("fingerprint") or ElementHealer.make_element_fingerprint(
                element_info=dict(payload.get("element_info") or {})
            )
            return {
                "ok": True,
                **ElementHealer.heal_element_selector(
                    fingerprint=dict(fp),
                    candidates=list(payload.get("candidates") or []),
                    min_score=float(payload.get("min_score", 0.55) or 0.55),
                ),
            }
        return {
            "ok": True,
            "fingerprint": ElementHealer.make_element_fingerprint(
                element_info=dict(payload.get("element_info") or {})
            ),
        }

    tx_mgr = ResourceTransactionManager(sys_root / "tx_resources")
    ws_settings = WorkspaceSettingsStore(sys_root / "workspace_settings.json")
    ai_sessions = AIChatSessionStore(sys_root / "ai_sessions.sqlite3")

    @router.post("/resources/tx/begin")
    def resources_tx_begin(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {"ok": True, **tx_mgr.begin(label=str(payload.get("label") or ""))}

    @router.post("/resources/tx/stage")
    def resources_tx_stage(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            return tx_mgr.stage_write(
                transaction_id=str(payload.get("transaction_id") or ""),
                relative_path=str(payload.get("relative_path") or ""),
                content=str(payload.get("content") or ""),
            )
        except (KeyError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/resources/tx/commit")
    def resources_tx_commit(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            return tx_mgr.commit(transaction_id=str(payload.get("transaction_id") or ""))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @router.post("/resources/tx/rollback")
    def resources_tx_rollback(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            return tx_mgr.rollback(transaction_id=str(payload.get("transaction_id") or ""))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @router.get("/settings/workspace")
    def settings_workspace_get() -> dict[str, Any]:
        return {"ok": True, "settings": ws_settings.get()}

    @router.post("/settings/workspace")
    def settings_workspace_update(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {"ok": True, "settings": ws_settings.update(payload)}

    @router.post("/settings/data-path/preflight")
    def settings_data_path_preflight(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {"ok": True, **ws_settings.preflight_data_path(str(payload.get("target_path") or ""))}

    @router.post("/llm/model-test")
    def llm_model_test(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            return test_llm_model_connectivity(
                base_url=str(payload.get("base_url") or ""),
                api_key=str(payload.get("api_key") or ""),
                model=str(payload.get("model") or ""),
                timeout_seconds=float(payload.get("timeout_seconds", 5.0) or 5.0),
                dry_run=bool(payload.get("dry_run", False)),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/llm/text/count")
    def llm_text_count(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {
            "ok": True,
            **estimate_text_tokens(
                text=str(payload.get("text") or ""),
                model=str(payload.get("model") or "gpt-4o"),
            ),
        }

    @router.get("/ai/sessions/list")
    def ai_sessions_list(limit: int = 50) -> dict[str, Any]:
        items = ai_sessions.list_sessions(limit=limit)
        return {"ok": True, "count": len(items), "sessions": items}

    @router.post("/ai/sessions/create")
    def ai_sessions_create(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        sess = ai_sessions.create(
            title=str(payload.get("title") or "新对话"),
            model=str(payload.get("model") or ""),
            session_id=str(payload.get("session_id") or ""),
        )
        return {"ok": True, "session": sess}

    @router.post("/ai/sessions/rename")
    def ai_sessions_rename(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            sess = ai_sessions.rename(
                session_id=str(payload.get("session_id") or ""),
                new_title=str(payload.get("title") or ""),
            )
            return {"ok": True, "session": sess}
        except (KeyError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/ai/sessions/delete")
    def ai_sessions_delete(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        deleted = ai_sessions.delete(str(payload.get("session_id") or ""))
        return {"ok": True, "deleted": deleted}

    work_queue_svc = WorkQueueService(sys_root / "work_queues.sqlite3")

    @router.get("/queues/list")
    def queues_list() -> dict[str, Any]:
        items = work_queue_svc.list_queues()
        return {"ok": True, "count": len(items), "queues": items}

    @router.post("/queues/enqueue")
    def queues_enqueue(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {
            "ok": True,
            **work_queue_svc.enqueue(
                queue_name=str(payload.get("queue_name") or "default"),
                payload=payload.get("payload", {}),
                priority=int(payload.get("priority", 0) or 0),
                dedupe_key=str(payload.get("dedupe_key") or ""),
                max_retries=int(payload.get("max_retries", 3) or 3),
            ),
        }

    @router.post("/queues/dequeue")
    def queues_dequeue(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return {
            "ok": True,
            **work_queue_svc.dequeue(
                queue_name=str(payload.get("queue_name") or "default"),
                worker_id=str(payload.get("worker_id") or "worker"),
            ),
        }

    @router.post("/queues/reenqueue")
    def queues_reenqueue(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return work_queue_svc.reenqueue(
            queue_name=str(payload.get("queue_name") or ""),
            item_ids=payload.get("item_ids"),
        )

    @router.post("/apps/log/search")
    def apps_log_search(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        log_root = getattr(manager, "log_dir", None) or (sys_root / "executions")
        return {
            "ok": True,
            **search_execution_logs(
                log_dir=log_root,
                query=str(payload.get("query") or ""),
                max_hits=int(payload.get("max_hits", 100) or 100),
                use_regex=bool(payload.get("use_regex", False)),
            ),
        }

    @router.post("/capture/export-docx")
    def capture_export_docx(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        title = str(payload.get("title") or "AstronRPA_PDD").strip()
        events = list(payload.get("events") or payload.get("steps") or [])
        out_path = str(payload.get("output_path") or (sys_root / "pdd_exports" / f"{title}.docx"))
        res = TaskCaptureExporter.generate_sop_docx(
            title=title,
            events=events,
            output_docx_path=out_path,
            author=str(payload.get("author") or "AstronRPA"),
            description=str(payload.get("description") or ""),
        )
        return {"ok": True, **res}

    @router.get("/system/health/telemetry")
    def system_health_telemetry(warn_mem_mb: float = 1500.0) -> dict[str, Any]:
        return {"ok": True, **collect_robot_health_telemetry(warn_mem_mb=warn_mem_mb)}

    @router.post("/system/diagnostics/crash-bundle")
    def system_diagnostics_crash_bundle(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        log_root = getattr(manager, "log_dir", None) or (sys_root / "executions")
        return create_crash_diagnostic_bundle(
            output_dir=str(payload.get("output_dir") or (sys_root / "diagnostics")),
            error_message=str(payload.get("error_message") or ""),
            traceback_text=str(payload.get("traceback") or ""),
            log_dir=log_root,
        )

    @router.post("/mobile/control")
    def mobile_control(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            return dispatch_mobile_touch(
                serial=str(payload.get("serial") or ""),
                action=str(payload.get("action") or "tap"),
                x=int(payload.get("x", 0) or 0),
                y=int(payload.get("y", 0) or 0),
                x2=int(payload.get("x2", 0) or 0),
                y2=int(payload.get("y2", 0) or 0),
                text=str(payload.get("text") or ""),
                duration_ms=int(payload.get("duration_ms", 300) or 300),
                dry_run=bool(payload.get("dry_run", False)),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/browser/use/snapshot")
    def browser_use_snapshot(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.browser.browser_use_snapshot import BrowserUseBridge

        return BrowserUseBridge.capture_accessibility_snapshot(
            session_id=str(payload.get("session_id") or ""),
            max_elements=int(payload.get("max_elements", 150) or 150),
        )

    @router.get("/pip/status")
    def pip_status() -> dict[str, Any]:
        import os
        import sys

        candidates = []
        if os.environ.get("ASTRON_PIP_HOST_EXE"):
            candidates.append(Path(os.environ["ASTRON_PIP_HOST_EXE"]))
        if os.environ.get("ASTRON_RESOURCE_DIR"):
            candidates.append(Path(os.environ["ASTRON_RESOURCE_DIR"]) / "astron_pip_host.exe")
        candidates.append(Path(sys.executable).resolve().parent / "astron_pip_host.exe")
        host_path = next((str(p.resolve()) for p in candidates if p.is_file()), "")
        return {
            "ok": True,
            "platform": sys.platform,
            "host_ready": bool(host_path),
            "host_path": host_path,
        }

    @router.get("/browser/builtin-status")
    def browser_builtin_status() -> dict[str, Any]:
        from astronverse.browser.core.cdp_backend import ControlledBrowser

        return {"ok": True, **ControlledBrowser.get_builtin_browser_info()}

    @router.get("/mobile/devices")
    def mobile_devices() -> dict[str, Any]:
        try:
            from astronverse.mobile.mobile import MobileDevice

            devs = MobileDevice.list_devices()
            return {"ok": True, "devices": devs}
        except Exception as exc:
            return {"ok": False, "devices": [], "error": str(exc)}

    @router.post("/mobile/inspect")
    def mobile_inspect(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        import base64
        import tempfile
        import xml.etree.ElementTree as ET

        serial = str(payload.get("serial") or "").strip()
        if not serial:
            raise HTTPException(status_code=400, detail="serial is required")
        from astronverse.mobile.mobile import MobileDevice

        with tempfile.TemporaryDirectory(prefix="astron_mob_inspect_") as td:
            shot_path = Path(td) / "screen.png"
            MobileDevice.take_screenshot(serial=serial, output_path=str(shot_path))
            shot_b64 = base64.b64encode(shot_path.read_bytes()).decode("ascii") if shot_path.is_file() else ""
            hierarchy = MobileDevice.dump_ui_hierarchy(serial=serial)
            xml_text = str(hierarchy.get("xml") or "") if isinstance(hierarchy, dict) else str(hierarchy or "")
            nodes: list[dict[str, Any]] = []
            if xml_text.strip():
                try:
                    root_el = ET.fromstring(xml_text)
                    import re as _re

                    for elem in root_el.iter("node"):
                        text = elem.attrib.get("text", "").strip()
                        rid = elem.attrib.get("resource-id", "").strip()
                        cls = elem.attrib.get("class", "").strip()
                        bounds = elem.attrib.get("bounds", "")
                        if not text and not rid:
                            continue
                        m = _re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", bounds)
                        center = {"x": (int(m.group(1)) + int(m.group(3))) // 2, "y": (int(m.group(2)) + int(m.group(4))) // 2} if m else None
                        if rid:
                            xpath = f"//*[@resource-id='{rid}']"
                        elif text:
                            xpath = f"//*[@text='{text}']"
                        else:
                            xpath = f"//{cls}"
                        nodes.append({
                            "text": text,
                            "resource_id": rid,
                            "class_name": cls,
                            "bounds": bounds,
                            "center": center,
                            "xpath": xpath,
                        })
                except Exception:
                    pass
            return {"ok": True, "serial": serial, "screenshot_b64": shot_b64, "nodes": nodes[:150]}

    asset_store_db = sys_root / "global_assets.sqlite3"
    url_gate = UrlProtocolSecurityGate(secret_key="astron-local-url-gate")
    video_recorder = getattr(manager, "video_recorder", None) or ExecutionVideoRecorder(max_frames=30)

    @router.get("/assets/list")
    def assets_list(env: str = "") -> dict[str, Any]:
        from astronverse.system.asset_store import EnterpriseAssetStore

        store = EnterpriseAssetStore(db_path=asset_store_db)
        items = store.list_assets(env=env, mask_secrets=True)
        return {"ok": True, "count": len(items), "assets": items}

    @router.post("/assets/set")
    def assets_set(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.system.asset_store import EnterpriseAssetStore

        store = EnterpriseAssetStore(db_path=asset_store_db)
        try:
            rec = store.set_asset(
                name=str(payload.get("name") or ""),
                value=payload.get("value"),
                value_type=str(payload.get("value_type") or "str"),
                env=str(payload.get("env") or "prod"),
                description=str(payload.get("description") or ""),
            )
            return {"ok": True, "asset": rec}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/assets/get")
    def assets_get(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.system.asset_store import EnterpriseAssetStore

        store = EnterpriseAssetStore(db_path=asset_store_db)
        rec = store.get_asset(
            name=str(payload.get("name") or ""),
            env=str(payload.get("env") or "prod"),
            fallback_default=payload.get("default_value"),
            mask_secret=bool(payload.get("mask_secret", True)),
        )
        return {"ok": True, "asset": rec}

    @router.post("/assets/delete")
    def assets_delete(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.system.asset_store import EnterpriseAssetStore

        store = EnterpriseAssetStore(db_path=asset_store_db)
        deleted = store.delete_asset(
            name=str(payload.get("name") or ""),
            env=str(payload.get("env") or "prod"),
        )
        return {"ok": True, "deleted": deleted}

    @router.post("/url-protocol/sign")
    def url_protocol_sign(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            gate = (
                UrlProtocolSecurityGate(secret_key=str(payload["secret_key"]))
                if payload.get("secret_key")
                else url_gate
            )
            link = gate.build_signed_link(
                flow_id=str(payload.get("flow_id") or ""),
                params=dict(payload.get("params") or {}),
                action=str(payload.get("action") or "run"),
            )
            reg_script = gate.render_windows_reg_script(
                str(payload.get("executable_path") or r"C:\Program Files\AstronRPA\AstronRPA.exe")
            )
            return {"ok": True, "url": link, "reg_script": reg_script}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/url-protocol/verify")
    def url_protocol_verify(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        gate = (
            UrlProtocolSecurityGate(
                secret_key=str(payload["secret_key"]),
                allowed_flows=payload.get("allowed_flows"),
            )
            if payload.get("secret_key") or payload.get("allowed_flows")
            else url_gate
        )
        return gate.verify_and_parse(
            url=str(payload.get("url") or ""),
            require_signature=bool(payload.get("require_signature", True)),
            max_age_seconds=int(payload.get("max_age_seconds", 300) or 300),
        )

    @router.post("/executions/video/push-frame")
    def executions_video_push_frame(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        import base64

        eid = str(payload.get("execution_id") or "default").strip()
        if payload.get("image_b64"):
            raw = base64.b64decode(str(payload["image_b64"]))
            return video_recorder.push_frame_bytes(execution_id=eid, image_bytes=raw)
        if payload.get("image_path"):
            try:
                return video_recorder.push_frame_file(execution_id=eid, image_path=str(payload["image_path"]))
            except FileNotFoundError as exc:
                raise HTTPException(status_code=404, detail=str(exc))
        raise HTTPException(status_code=400, detail="image_b64 or image_path is required")

    @router.post("/executions/video/export-gif")
    def executions_video_export_gif(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        eid = str(payload.get("execution_id") or "default").strip()
        out_path = str(payload.get("output_path") or (sys_root / "video_replays" / f"{eid}.gif"))
        return video_recorder.export_replay_gif(
            execution_id=eid,
            output_path=out_path,
            frame_duration_ms=int(payload.get("frame_duration_ms", 400) or 400),
            max_width=int(payload.get("max_width", 960) or 960),
        )

    databook_db = sys_root / "databook.sqlite3"
    stuck_watchdog = getattr(manager, "stuck_watchdog", None) or ExecutionStuckWatchdog(
        dump_dir=sys_root / "stuck_dumps"
    )

    @router.get("/databook/sheets")
    def databook_sheets() -> dict[str, Any]:
        from astronverse.datatable.databook_ext import DataBookStore

        sheets = DataBookStore(db_path=databook_db).list_sheets()
        return {"ok": True, "count": len(sheets), "sheets": sheets}

    @router.post("/databook/create")
    def databook_create(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.datatable.databook_ext import DataBookStore

        return DataBookStore(db_path=databook_db).create_sheet(
            sheet_name=str(payload.get("sheet_name") or "Sheet1"),
            headers=payload.get("headers"),
            overwrite=bool(payload.get("overwrite", False)),
        )

    @router.post("/databook/append")
    def databook_append(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.datatable.databook_ext import DataBookStore

        return DataBookStore(db_path=databook_db).append_row(
            sheet_name=str(payload.get("sheet_name") or "Sheet1"),
            values=payload.get("values") or [],
        )

    @router.post("/databook/read")
    def databook_read(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.datatable.databook_ext import DataBookStore

        return DataBookStore(db_path=databook_db).read_sheet(
            sheet_name=str(payload.get("sheet_name") or "Sheet1"),
            limit=int(payload.get("limit", 200) or 200),
            offset=int(payload.get("offset", 0) or 0),
        )

    @router.post("/databook/export")
    def databook_export(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.datatable.databook_ext import DataBookStore

        sname = str(payload.get("sheet_name") or "Sheet1")
        out_path = str(payload.get("output_path") or (sys_root / "databook_exports" / f"{sname}.csv"))
        try:
            return DataBookStore(db_path=databook_db).export_sheet(
                sheet_name=sname,
                output_path=out_path,
                fmt=str(payload.get("fmt") or "auto"),
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @router.post("/watchdog/heartbeat")
    def watchdog_heartbeat(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            return stuck_watchdog.heartbeat(
                execution_id=str(payload.get("execution_id") or ""),
                step_name=str(payload.get("step_name") or ""),
                threshold_sec=payload.get("threshold_sec"),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/watchdog/scan")
    def watchdog_scan(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return stuck_watchdog.scan_stuck(save_dump=bool(payload.get("save_dump", True)))

    @router.get("/watchdog/status")
    def watchdog_status() -> dict[str, Any]:
        return stuck_watchdog.status()

    @router.post("/copilot/spec")
    def copilot_spec(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.local_mcp.copilot_workflows import generate_rpa_spec

        try:
            return generate_rpa_spec(str(payload.get("requirement_text") or ""), catalog=catalog)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/copilot/explain")
    def copilot_explain(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.local_mcp.copilot_workflows import explain_flow_spec

        return explain_flow_spec(dict(payload.get("flow_spec") or {}), catalog=catalog)

    diag_engine = getattr(manager, "diagnostics_engine", None) or RuntimeDiagnosticsEngine(
        sys_root / "diagnostics.sqlite3"
    )
    version_store = FlowVersionStore(sys_root / "flow_versions.sqlite3")

    @router.post("/diagnostics/capture")
    def diagnostics_capture(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return diag_engine.capture_error_snapshot(
            execution_id=str(payload.get("execution_id") or ""),
            flow_id=str(payload.get("flow_id") or ""),
            step_id=str(payload.get("step_id") or ""),
            error_message=str(payload.get("error_message") or ""),
            variables=dict(payload.get("variables") or {}),
            dom_context=str(payload.get("dom_context") or ""),
        )

    @router.get("/diagnostics/list")
    def diagnostics_list(limit: int = 30) -> dict[str, Any]:
        items = diag_engine.list_records(limit=limit)
        return {"ok": True, "count": len(items), "records": items}

    @router.post("/diagnostics/resolve")
    def diagnostics_resolve(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return diag_engine.mark_resolved(
            record_id=str(payload.get("record_id") or ""),
            resolution_note=str(payload.get("resolution_note") or ""),
        )

    @router.post("/flow-tools/search")
    def flow_tools_search(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.local_mcp.flow_inspector import search_flow_blocks

        flows = dict(payload.get("flows") or {})
        if not flows and payload.get("flow_spec"):
            flows = {"current": dict(payload["flow_spec"])}
        try:
            return search_flow_blocks(flows, str(payload.get("query") or ""), scope=str(payload.get("scope") or "all"))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/flow-tools/references")
    def flow_tools_references(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.local_mcp.flow_inspector import find_references

        try:
            return find_references(dict(payload.get("flow_spec") or {}), str(payload.get("symbol_name") or ""))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/flow-tools/orphans")
    def flow_tools_orphans(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.local_mcp.flow_inspector import find_orphan_resources

        return find_orphan_resources(dict(payload.get("flow_spec") or {}), clean=bool(payload.get("clean", False)))

    @router.post("/versions/publish")
    def versions_publish(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            return version_store.publish_snapshot(
                flow_id=str(payload.get("flow_id") or ""),
                flow_spec=dict(payload.get("flow_spec") or {}),
                version=str(payload.get("version") or ""),
                changelog=str(payload.get("changelog") or ""),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.get("/versions/list")
    def versions_list(flow_id: str = "") -> dict[str, Any]:
        items = version_store.list_versions(flow_id=flow_id)
        return {"ok": True, "count": len(items), "versions": items}

    @router.post("/versions/diff")
    def versions_diff(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            return version_store.diff_versions(
                flow_id=str(payload.get("flow_id") or ""),
                from_version=str(payload.get("from_version") or ""),
                to_version=str(payload.get("to_version") or ""),
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @router.post("/system/cache/clean")
    def system_cache_clean(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return DiskCacheGovernance.scan_and_clean(
            workspace_root=sys_root,
            categories=payload.get("categories"),
            keep_days=float(payload.get("keep_days", 7.0)),
            dry_run=bool(payload.get("dry_run", True)),
        )

    @router.post("/flows/share/verify-sigstore")
    def flows_share_verify_sigstore(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        pkg_dir = str(payload.get("package_dir") or "").strip()
        if not pkg_dir:
            raise HTTPException(status_code=400, detail="package_dir is required")
        return verify_package_sigstore(
            package_dir=pkg_dir,
            signing_key=str(payload.get("signing_key") or ""),
        )

    kb_db = sys_root / "local_kb.sqlite3"
    roi_db = sys_root / "business_roi.sqlite3"
    pause_ctrl = getattr(manager, "pause_controller", None) or ExecutionPauseController()
    win_triggers = WindowEventTriggerRegistry()

    @router.post("/kb/ingest")
    def kb_ingest(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.ai.agent_brain_ext import LocalKnowledgeBase

        return LocalKnowledgeBase(kb_db).ingest_document(
            kb_name=str(payload.get("kb_name") or "default"),
            doc_id=str(payload.get("doc_id") or "doc"),
            content=str(payload.get("content") or ""),
            source=str(payload.get("source") or ""),
            chunk_size=int(payload.get("chunk_size", 400) or 400),
        )

    @router.post("/kb/search")
    def kb_search(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.ai.agent_brain_ext import LocalKnowledgeBase

        return LocalKnowledgeBase(kb_db).search(
            kb_name=str(payload.get("kb_name") or "default"),
            query=str(payload.get("query") or ""),
            top_k=int(payload.get("top_k", 5) or 5),
        )

    @router.post("/roi/record")
    def roi_record(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.system.usbhub_roi_ext import BusinessRoiStore

        return BusinessRoiStore(roi_db).record(
            flow_id=str(payload.get("flow_id") or "default_flow"),
            order_count=int(payload.get("order_count", 1) or 1),
            manual_minutes_per_order=float(payload.get("manual_minutes_per_order", 5.0) or 5.0),
            label=str(payload.get("label") or ""),
        )

    @router.get("/roi/summary")
    def roi_summary(flow_id: str = "", hourly_wage_cny: float = 60.0) -> dict[str, Any]:
        from astronverse.system.usbhub_roi_ext import BusinessRoiStore

        return BusinessRoiStore(roi_db).summary(flow_id=flow_id, hourly_wage_cny=hourly_wage_cny)

    @router.post("/executions/pause")
    def executions_pause(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            return pause_ctrl.pause(
                execution_id=str(payload.get("execution_id") or ""),
                reason=str(payload.get("reason") or "manual_pause"),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/executions/resume")
    def executions_resume(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            return pause_ctrl.resume(execution_id=str(payload.get("execution_id") or ""))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.get("/executions/pause-states")
    def executions_pause_states() -> dict[str, Any]:
        states = pause_ctrl.list_states()
        return {"ok": True, "count": len(states), "states": states}

    @router.post("/triggers/window/create")
    def triggers_window_create(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            res = win_triggers.register(
                flow_id=str(payload.get("flow_id") or ""),
                event_type=str(payload.get("event_type") or "window_created"),
                title_contains=str(payload.get("title_contains") or ""),
                process_name=str(payload.get("process_name") or ""),
                name=str(payload.get("name") or ""),
            )
            if bool(payload.get("auto_start_monitor", True)):
                win_triggers.start_native_monitor(dispatch_fn=_dispatch_event_trigger)
            return res
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.get("/triggers/window/list")
    def triggers_window_list() -> dict[str, Any]:
        items = win_triggers.list_triggers()
        return {"ok": True, "count": len(items), "triggers": items, "monitor": win_triggers.monitor_status()}

    @router.post("/triggers/window/evaluate")
    def triggers_window_evaluate(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return win_triggers.evaluate_event(
            event_type=str(payload.get("event_type") or "window_created"),
            window_title=str(payload.get("window_title") or ""),
            process_name=str(payload.get("process_name") or ""),
        )

    alarm_engine = getattr(manager, "alarm_engine", None) or OpsAlarmEngine(sys_root / "ops_alarms.json")
    flow_migrator = FlowSchemaMigrator(backup_dir=sys_root / "migration_backups")
    agent_guard = AgentHardDenyGuard()
    session_journal = AgentSessionJournal(sys_root / "agent_journals")
    api_key_mgr = LocalApiKeyManager(sys_root / "api_keys.json")
    mcp_flow_reg = DynamicMcpFlowRegistry(sys_root / "mcp_flow_tools.json")
    proxy_pool_file = sys_root / "proxy_pool.json"
    bloom_store_file = sys_root / "default_bloom.json"

    @router.post("/alarms/rules/upsert")
    def alarms_rules_upsert(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            return alarm_engine.upsert_rule(
                name=str(payload.get("name") or ""),
                event_types=payload.get("event_types") or ["flow_failed"],
                channels=payload.get("channels"),
                threshold=int(payload.get("threshold", 1) or 1),
                cooldown_seconds=int(payload.get("cooldown_seconds", 300) or 0),
                flow_id=str(payload.get("flow_id") or ""),
                template=str(payload.get("template") or ""),
                enabled=bool(payload.get("enabled", True)),
                rule_id=str(payload.get("rule_id") or ""),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.get("/alarms/rules/list")
    def alarms_rules_list() -> dict[str, Any]:
        rules = alarm_engine.list_rules()
        return {"ok": True, "count": len(rules), "rules": rules}

    @router.post("/alarms/rules/delete")
    def alarms_rules_delete(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return alarm_engine.delete_rule(str(payload.get("rule_id") or ""))

    @router.post("/alarms/evaluate")
    def alarms_evaluate(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return alarm_engine.evaluate_event(
            event_type=str(payload.get("event_type") or "flow_failed"),
            flow_id=str(payload.get("flow_id") or "default_flow"),
            message=str(payload.get("message") or ""),
            details=payload.get("details") if isinstance(payload.get("details"), dict) else None,
            dispatch=bool(payload.get("dispatch", False)),
        )

    @router.get("/alarms/history")
    def alarms_history(limit: int = 50) -> dict[str, Any]:
        hist = alarm_engine.list_history(limit=limit)
        return {"ok": True, "count": len(hist), "history": hist}

    @router.post("/proxy/policy/evaluate")
    def proxy_policy_evaluate(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.network.proxy_policy_ext import ProxyPolicyExt

        return ProxyPolicyExt.proxy_export_adapters(
            proxy_url=str(payload.get("proxy_url") or ""),
            bypass_rules=str(payload.get("bypass_rules") or "localhost,127.0.0.1,::1,10.0.0.0/8,*.local"),
            target_url=str(payload.get("target_url") or ""),
        )

    @router.post("/proxy/pool/manage")
    def proxy_pool_manage(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.network.proxy_policy_ext import ProxyPolicyExt

        try:
            return ProxyPolicyExt.proxy_pool_select(
                pool_config_path=str(payload.get("pool_config_path") or proxy_pool_file),
                action=str(payload.get("action") or "list"),
                proxy_entries=payload.get("proxy_entries") or "",
                strategy=str(payload.get("strategy") or "round_robin"),
                proxy_url=str(payload.get("proxy_url") or ""),
                mark_failed=bool(payload.get("mark_failed", False)),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/flows/migrate/analyze")
    def flows_migrate_analyze(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            return flow_migrator.analyze_flow(
                flow_payload=payload.get("flow_payload") or {},
                custom_mappings=payload.get("custom_mappings"),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/flows/migrate/apply")
    def flows_migrate_apply(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            return flow_migrator.migrate_flow(
                flow_payload=payload.get("flow_payload") or {},
                custom_mappings=payload.get("custom_mappings"),
                flow_id=str(payload.get("flow_id") or ""),
                dry_run=bool(payload.get("dry_run", False)),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/flows/migrate/rollback")
    def flows_migrate_rollback(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            return flow_migrator.rollback_migration(str(payload.get("backup_path") or ""))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/agent/guard/evaluate")
    def agent_guard_evaluate(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        kind = str(payload.get("kind") or "command").strip().lower()
        if kind == "file":
            return agent_guard.evaluate_file_mutation(
                target_path=str(payload.get("target_path") or ""),
                operation=str(payload.get("operation") or "write"),
                workspace_root=str(payload.get("workspace_root") or ""),
            )
        return agent_guard.evaluate_command(
            command=str(payload.get("command") or ""),
            policy_mode=str(payload.get("policy_mode") or "balanced"),
        )

    @router.post("/agent/journal/append")
    def agent_journal_append(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            return session_journal.append_event(
                session_id=str(payload.get("session_id") or "default"),
                event_type=str(payload.get("event_type") or "message_appended"),
                payload=payload.get("payload") if isinstance(payload.get("payload"), dict) else {},
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.get("/agent/journal/project")
    def agent_journal_project(session_id: str = "default") -> dict[str, Any]:
        return session_journal.project_state(session_id=session_id)

    @router.post("/agent/journal/repair")
    def agent_journal_repair(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return session_journal.repair_journal(session_id=str(payload.get("session_id") or "default"))

    @router.post("/integrations/api-keys/create")
    def integrations_api_keys_create(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            res = api_key_mgr.create_key(
                name=str(payload.get("name") or ""),
                scopes=payload.get("scopes"),
                expires_in_days=int(payload.get("expires_in_days", 90) or 90),
            )
            res["examples"] = api_key_mgr.generate_call_examples(token_placeholder=res["prefix"])
            return res
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.get("/integrations/api-keys/list")
    def integrations_api_keys_list() -> dict[str, Any]:
        keys = api_key_mgr.list_keys()
        return {"ok": True, "count": len(keys), "keys": keys}

    @router.post("/integrations/api-keys/revoke")
    def integrations_api_keys_revoke(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            return api_key_mgr.revoke_key(str(payload.get("key_id") or ""))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/integrations/api-keys/verify")
    def integrations_api_keys_verify(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return api_key_mgr.verify_key(
            raw_token=str(payload.get("raw_token") or ""),
            required_scope=str(payload.get("required_scope") or ""),
        )

    @router.post("/integrations/mcp-flows/register")
    def integrations_mcp_flows_register(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            return mcp_flow_reg.register_flow_tool(
                flow_id=str(payload.get("flow_id") or ""),
                tool_name=str(payload.get("tool_name") or ""),
                description=str(payload.get("description") or ""),
                input_params=payload.get("input_params"),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.get("/integrations/mcp-flows/list")
    def integrations_mcp_flows_list() -> dict[str, Any]:
        tools = mcp_flow_reg.list_tools()
        return {"ok": True, "count": len(tools), "tools": tools}

    @router.post("/integrations/mcp-flows/unregister")
    def integrations_mcp_flows_unregister(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return mcp_flow_reg.unregister_tool(str(payload.get("tool_name") or ""))

    @router.post("/devkit/regex/test")
    def devkit_regex_test(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        return StudioDevKit.test_regex(
            pattern=str(payload.get("pattern") or ""),
            text=str(payload.get("text") or ""),
            flags=str(payload.get("flags") or ""),
            replacement=payload.get("replacement"),
        )

    @router.post("/devkit/cookies/convert")
    def devkit_cookies_convert(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            return StudioDevKit.convert_cookies(
                raw_cookies=payload.get("raw_cookies") or "",
                input_format=str(payload.get("input_format") or "auto"),
                output_format=str(payload.get("output_format") or "json"),
                redact_values=bool(payload.get("redact_values", False)),
                default_domain=str(payload.get("default_domain") or "example.com"),
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/devkit/bloom/manage")
    def devkit_bloom_manage(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.dataprocess.bloom_extract_ext import BloomExtractExt

        try:
            return BloomExtractExt.bloom_filter_manage(
                store_path=str(payload.get("store_path") or bloom_store_file),
                action=str(payload.get("action") or "add_and_check"),
                items=payload.get("items") or [],
                capacity=int(payload.get("capacity", 100000) or 100000),
                error_rate=float(payload.get("error_rate", 0.001) or 0.001),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    authoring_mgr = FlowAuthoringSessionManager(sys_root / "authoring_sessions.json")
    param_cache_store = FlowParameterCacheStore(sys_root / "flow_param_cache.json")
    studio_fav_store = StudioFavoritesPresetsStore(sys_root / "studio_favorites_prompts.json")

    @router.post("/authoring/session/open")
    def authoring_session_open(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            return authoring_mgr.open_session(
                flow_id=str(payload.get("flow_id") or ""),
                flow_payload=payload.get("flow_payload") if isinstance(payload.get("flow_payload"), dict) else None,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.get("/authoring/session/state")
    def authoring_session_state(flow_id: str = "demo_flow") -> dict[str, Any]:
        return authoring_mgr.get_session(flow_id=flow_id)

    @router.post("/authoring/session/commit")
    def authoring_session_commit(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            return authoring_mgr.commit_batch(
                flow_id=str(payload.get("flow_id") or ""),
                base_version=int(payload.get("base_version", 1) or 1),
                edits=payload.get("edits") or [],
                origin=str(payload.get("origin") or "user"),
                summary=str(payload.get("summary") or ""),
                require_review=bool(payload.get("require_review", False)),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/authoring/session/review")
    def authoring_session_review(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            return authoring_mgr.review_change(
                flow_id=str(payload.get("flow_id") or ""),
                review_id=str(payload.get("review_id") or ""),
                decision=str(payload.get("decision") or "accept"),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/authoring/session/undo")
    def authoring_session_undo(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            return authoring_mgr.undo(flow_id=str(payload.get("flow_id") or ""))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/authoring/session/redo")
    def authoring_session_redo(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            return authoring_mgr.redo(flow_id=str(payload.get("flow_id") or ""))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/authoring/subflow/extract")
    def authoring_subflow_extract(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            return authoring_mgr.extract_subflow(
                flow_payload=payload.get("flow_payload") or {},
                start_index=int(payload.get("start_index", 0) or 0),
                end_index=int(payload.get("end_index", 0) or 0),
                subflow_name=str(payload.get("subflow_name") or "extracted_subflow"),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/packages/dependencies/resolve")
    def packages_dependencies_resolve(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            return RpaPackageDependencyResolver.resolve(
                root_dependencies=payload.get("root_dependencies") or {},
                registry_packages=payload.get("registry_packages") or [],
                client_version=str(payload.get("client_version") or "1.1.8"),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/flows/params/cache/save")
    def flows_params_cache_save(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            return param_cache_store.save_last_params(
                flow_id=str(payload.get("flow_id") or ""),
                params=payload.get("params") if isinstance(payload.get("params"), dict) else {},
                remember=bool(payload.get("remember", True)),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.get("/flows/params/cache/get")
    def flows_params_cache_get(flow_id: str = "demo_flow") -> dict[str, Any]:
        return param_cache_store.get_last_params(flow_id=flow_id)

    @router.post("/flows/params/presets/save")
    def flows_params_presets_save(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            return param_cache_store.save_preset(
                flow_id=str(payload.get("flow_id") or ""),
                preset_name=str(payload.get("preset_name") or ""),
                params=payload.get("params") if isinstance(payload.get("params"), dict) else {},
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.get("/flows/params/presets/list")
    def flows_params_presets_list(flow_id: str = "demo_flow") -> dict[str, Any]:
        items = param_cache_store.list_presets(flow_id=flow_id)
        return {"ok": True, "count": len(items), "presets": items}

    @router.post("/studio/favorites/toggle")
    def studio_favorites_toggle(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            return studio_fav_store.toggle_favorite(
                atomic_key=str(payload.get("atomic_key") or ""),
                label=str(payload.get("label") or ""),
                group=str(payload.get("group") or "常用"),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.get("/studio/favorites/list")
    def studio_favorites_list(group: str = "") -> dict[str, Any]:
        items = studio_fav_store.list_favorites(group=group)
        return {"ok": True, "count": len(items), "favorites": items}

    @router.post("/studio/prompts/upsert")
    def studio_prompts_upsert(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        try:
            return studio_fav_store.upsert_prompt_preset(
                title=str(payload.get("title") or ""),
                prompt_template=str(payload.get("prompt_template") or ""),
                category=str(payload.get("category") or "general"),
                tags=payload.get("tags"),
                preset_id=str(payload.get("preset_id") or ""),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.get("/studio/prompts/list")
    def studio_prompts_list(category: str = "", keyword: str = "") -> dict[str, Any]:
        items = studio_fav_store.list_prompt_presets(category=category, keyword=keyword)
        return {"ok": True, "count": len(items), "presets": items}

    @router.post("/devkit/sql/build")
    def devkit_sql_build(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.database.sql_builder_ext import SqlBuilderExt

        try:
            kind = str(payload.get("kind") or "select").strip().lower()
            if kind == "batch_insert":
                return SqlBuilderExt.build_batch_insert_sql(
                    table_name=str(payload.get("table_name") or ""),
                    rows=payload.get("rows") or [],
                    conflict_columns=payload.get("conflict_columns") or "",
                    mode=str(payload.get("mode") or "insert"),
                    dialect=str(payload.get("dialect") or "mysql"),
                )
            return SqlBuilderExt.build_select_sql(
                table_name=str(payload.get("table_name") or ""),
                columns=payload.get("columns") or "*",
                conditions=payload.get("conditions") or "",
                order_by=payload.get("order_by") or "",
                limit=int(payload.get("limit", 0) or 0),
                offset=int(payload.get("offset", 0) or 0),
                dialect=str(payload.get("dialect") or "mysql"),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/devkit/html/clean")
    def devkit_html_clean(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.dataprocess.html_clean_ext import HtmlCleanExt

        action = str(payload.get("action") or "clean").strip().lower()
        if action == "extract_tables":
            return HtmlCleanExt.extract_html_tables(html_content=str(payload.get("html_content") or ""))
        kw: dict[str, Any] = {
            "html_content": str(payload.get("html_content") or ""),
            "mode": str(payload.get("mode") or "sanitize"),
        }
        if payload.get("allowed_tags"):
            kw["allowed_tags"] = str(payload["allowed_tags"])
        return HtmlCleanExt.clean_html(**kw)

    # ── Phase 20: AstronCowork-inspired APA, Doctor, OOXML, Browser Batch, Virtual Desktop & Digest Plugins ──
    from astronverse.runner.apa_synthesis import ApaSynthesisEngine
    from astronverse.runner.cowork_runtime import DigestPluginRegistry, VirtualDesktopStrategySelector
    from astronverse.runner.doctor_service import AstronDoctorService, RedactEngine

    apa_engine = ApaSynthesisEngine()
    doctor_svc = AstronDoctorService(
        workspace_dir=bundle_root,
        store=offline_store,
    )
    digest_plugin_dir = (Path(bundle_root) if bundle_root else Path.home() / ".astron-rpa") / "digest_plugins"
    digest_registry = DigestPluginRegistry(digest_plugin_dir)

    @router.post("/apa/inspect-har")
    def apa_inspect_har(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        har_input = payload.get("har") if "har" in payload else payload.get("har_path")
        if har_input is None:
            raise HTTPException(status_code=400, detail="Missing 'har' or 'har_path'")
        try:
            return apa_engine.inspect_har(har_input)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/apa/scaffold")
    def apa_scaffold(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        inspection = payload.get("inspection")
        if not isinstance(inspection, dict):
            har_input = payload.get("har")
            if har_input is None:
                raise HTTPException(status_code=400, detail="Provide 'inspection' or 'har'")
            inspection = apa_engine.inspect_har(har_input)
        try:
            return apa_engine.scaffold_apa_flow(
                inspection,
                flow_name=str(payload.get("flow_name") or "apa_generated_flow"),
                selected_endpoint_ids=payload.get("selected_endpoint_ids"),
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/apa/validate")
    def apa_validate(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        manifest = payload.get("manifest")
        if not isinstance(manifest, dict):
            raise HTTPException(status_code=400, detail="Missing 'manifest' object")
        return apa_engine.validate_apa_contract(
            manifest,
            replay_observations=payload.get("replay_observations"),
        )

    @router.get("/doctor/diagnose")
    def doctor_diagnose(scenario: str = "current", since_minutes: int = 30) -> dict[str, Any]:
        return doctor_svc.run_diagnosis(scenario=scenario, since_minutes=since_minutes)

    @router.post("/doctor/redact")
    def doctor_redact(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        if "text" in payload and isinstance(payload["text"], str):
            return {"redacted_text": RedactEngine.redact_text(payload["text"])}
        return {"redacted": RedactEngine.redact_obj(payload.get("data", payload))}

    @router.post("/ooxml/validate")
    def ooxml_validate(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.dataprocess.ooxml_validator_ext import OoxmlValidatorExt

        file_path = str(payload.get("file_path") or "").strip()
        if not file_path:
            raise HTTPException(status_code=400, detail="Missing 'file_path'")
        try:
            if payload.get("repair") and payload.get("output_path"):
                return OoxmlValidatorExt.repair_ooxml_archive(
                    input_path=file_path,
                    output_path=str(payload["output_path"]),
                )
            return OoxmlValidatorExt.validate_ooxml_file(file_path=file_path)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/browser/batch-plan")
    def browser_batch_plan(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.browser.browser_batch_ext import UnifiedBrowserBatchExt

        return UnifiedBrowserBatchExt.validate_browser_batch_plan(
            backend=str(payload.get("backend") or "builtin"),
            steps=payload.get("steps") or [],
        )

    @router.get("/virtual-desktop/strategy")
    def virtual_desktop_strategy(prefer_mode: str = "auto") -> dict[str, Any]:
        return VirtualDesktopStrategySelector.detect_strategy(prefer_mode=prefer_mode)

    @router.get("/plugins/digest-index")
    def plugins_digest_index() -> dict[str, Any]:
        return digest_registry.load_index()

    @router.post("/plugins/digest-install")
    def plugins_digest_install(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        plugin_id = str(payload.get("plugin_id") or "").strip()
        source_path = str(payload.get("source_path") or "").strip()
        if not plugin_id or not source_path:
            raise HTTPException(status_code=400, detail="plugin_id and source_path are required")
        try:
            return digest_registry.install_or_upgrade(
                plugin_id=plugin_id,
                source_path=source_path,
                version=str(payload.get("version") or "1.0.0"),
                expected_digest=payload.get("expected_digest"),
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/plugins/digest-verify")
    def plugins_digest_verify() -> dict[str, Any]:
        return digest_registry.verify_all_installed()

    @router.delete("/plugins/digest/{plugin_id}")
    def plugins_digest_uninstall(plugin_id: str) -> dict[str, Any]:
        return digest_registry.uninstall(plugin_id)

    # ── Phase 21: Excel Audit, Email Safety Gate, Humanizer-ZH, Data Analytics, Applet Host & Skill Promote ──
    from astronverse.runner.applet_runtime import AppletRuntimeService

    applet_host = AppletRuntimeService((Path(bundle_root) if bundle_root else Path.home() / ".astron-rpa") / "applets")

    @router.post("/excel/audit-formulas")
    def excel_audit_formulas(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.excel.excel_audit_ext import ExcelAuditExt

        action = str(payload.get("action") or "audit").strip().lower()
        try:
            if action == "diff":
                return ExcelAuditExt.diff_workbooks(
                    before_path=str(payload.get("before_path") or ""),
                    after_path=str(payload.get("after_path") or ""),
                    max_diffs=int(payload.get("max_diffs", 500) or 500),
                )
            if action == "profile":
                return ExcelAuditExt.workbook_profile(file_path=str(payload.get("file_path") or ""))
            return ExcelAuditExt.audit_workbook_formulas(file_path=str(payload.get("file_path") or ""))
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/email/safe-draft")
    def email_safe_draft(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.email.email_safety_ext import EmailSafetyExt

        action = str(payload.get("action") or "prepare").strip().lower()
        if action == "verify":
            ok = EmailSafetyExt.verify_email_send_token(
                draft_core=payload.get("draft_core") or {},
                confirm_token=str(payload.get("confirm_token") or ""),
            )
            return {"verified": ok}
        if action == "search_eml":
            try:
                return EmailSafetyExt.search_local_eml_archive(
                    folder_path=str(payload.get("folder_path") or ""),
                    query=str(payload.get("query") or ""),
                    sender=str(payload.get("sender") or ""),
                    extract_attachments_dir=str(payload.get("extract_attachments_dir") or ""),
                )
            except FileNotFoundError as exc:
                raise HTTPException(status_code=404, detail=str(exc))
        return EmailSafetyExt.prepare_safe_email_draft(
            to_list=payload.get("to_list") or [],
            subject=str(payload.get("subject") or ""),
            body=str(payload.get("body") or ""),
            internal_domains=str(payload.get("internal_domains") or ""),
            cc_list=payload.get("cc_list") or "",
            attachment_paths=payload.get("attachment_paths") or "",
            max_attachment_mb=float(payload.get("max_attachment_mb", 25.0) or 25.0),
        )

    @router.post("/ai/humanize-zh")
    def ai_humanize_zh(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.ai.humanizer_zh_ext import HumanizerZhExt

        mode = str(payload.get("mode") or "humanize").strip().lower()
        text = str(payload.get("text") or "")
        if mode == "score":
            return HumanizerZhExt.score_ai_style_zh(text=text)
        return HumanizerZhExt.humanize_text_zh(
            text=text,
            preserve_facts=bool(payload.get("preserve_facts", True)),
        )

    @router.post("/analytics/run")
    def analytics_run(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.datatable.data_analysis_ext import DataAnalysisExt

        kind = str(payload.get("kind") or "profile").strip().lower()
        try:
            if kind == "funnel":
                return DataAnalysisExt.analyze_funnel(
                    events=payload.get("events") or [],
                    steps=payload.get("steps") or [],
                    user_key=str(payload.get("user_key") or "user_id"),
                    step_key=str(payload.get("step_key") or "step"),
                )
            if kind == "cohort":
                return DataAnalysisExt.analyze_cohort_retention(
                    events=payload.get("events") or [],
                    user_key=str(payload.get("user_key") or "user_id"),
                    period_key=str(payload.get("period_key") or "period"),
                )
            if kind == "attribution":
                return DataAnalysisExt.analyze_dimension_attribution(
                    before_rows=payload.get("before_rows") or [],
                    after_rows=payload.get("after_rows") or [],
                    dimension_key=str(payload.get("dimension_key") or ""),
                    metric_key=str(payload.get("metric_key") or ""),
                )
            return DataAnalysisExt.profile_dataset(rows=payload.get("rows") or [])
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.get("/applets/list")
    def applets_list() -> dict[str, Any]:
        items = applet_host.list_applets()
        return {"count": len(items), "applets": items}

    @router.post("/applets/register")
    def applets_register(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        manifest = payload.get("manifest") if isinstance(payload.get("manifest"), dict) else payload
        try:
            return applet_host.register_applet(manifest)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/applets/kv")
    def applets_kv(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        op = str(payload.get("op") or "get").strip().lower()
        aid = str(payload.get("applet_id") or "")
        binding = str(payload.get("binding") or "items")
        key = str(payload.get("key") or "")
        try:
            if op == "set":
                return applet_host.kv_set(aid, binding, key, payload.get("value"))
            if op == "list":
                return applet_host.kv_list(aid, binding, prefix=str(payload.get("prefix") or ""))
            if op == "delete":
                return applet_host.kv_delete(aid, binding, key)
            return applet_host.kv_get(aid, binding, key)
        except (KeyError, PermissionError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/applets/db")
    def applets_db(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        op = str(payload.get("op") or "query").strip().lower()
        aid = str(payload.get("applet_id") or "")
        binding = str(payload.get("binding") or "records")
        try:
            if op == "insert":
                return applet_host.db_insert(aid, binding, payload.get("doc") or {})
            if op == "delete":
                return applet_host.db_delete(aid, binding, str(payload.get("doc_id") or ""))
            return applet_host.db_query(
                aid,
                binding,
                equals_filter=payload.get("filter"),
                limit=int(payload.get("limit", 100) or 100),
            )
        except (KeyError, PermissionError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.delete("/applets/{applet_id}")
    def applets_delete(applet_id: str) -> dict[str, Any]:
        return applet_host.delete_applet(applet_id)

    @router.post("/skills/stage-promote")
    def skills_stage_promote(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        working_dir = str(payload.get("working_dir") or "").strip()
        if not working_dir:
            raise HTTPException(status_code=400, detail="working_dir is required")
        try:
            return skills_mgr.stage_and_promote_skill(working_dir)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    # ── Phase 22: Browser Human Takeover / Download Watcher, PPTX Template & Report Exporter ──
    @router.post("/browser/takeover/request")
    def browser_takeover_request(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.browser.browser_takeover_ext import BrowserTakeoverExt

        try:
            return BrowserTakeoverExt.request_human_takeover(
                session_id=str(payload.get("session_id") or ""),
                reason=str(payload.get("reason") or "等待人工核对"),
                wait_for_resume=False,
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/browser/takeover/resume")
    def browser_takeover_resume(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.browser.browser_takeover_ext import BrowserTakeoverExt

        try:
            return BrowserTakeoverExt.resume_agent_control(
                session_id=str(payload.get("session_id") or ""),
                note=str(payload.get("note") or ""),
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.get("/browser/takeover/list")
    def browser_takeover_list() -> dict[str, Any]:
        from astronverse.browser.browser_takeover_ext import list_takeover_sessions

        items = list_takeover_sessions()
        return {"count": len(items), "sessions": items}

    @router.post("/ppt/template")
    def ppt_template_ops(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.ppt.ppt_template_ext import PptTemplateExt

        action = str(payload.get("action") or "extract").strip().lower()
        try:
            if action == "render":
                return PptTemplateExt.render_pptx_template(
                    template_path=str(payload.get("template_path") or ""),
                    output_path=str(payload.get("output_path") or ""),
                    variables=payload.get("variables") or {},
                )
            if action == "get_notes":
                notes = PptTemplateExt.get_slide_notes(file_path=str(payload.get("file_path") or ""))
                return {"count": len(notes), "notes": notes}
            if action == "set_notes":
                return PptTemplateExt.set_slide_notes(
                    file_path=str(payload.get("file_path") or ""),
                    slide_index=int(payload.get("slide_index", 1) or 1),
                    notes_text=str(payload.get("notes_text") or ""),
                    output_path=str(payload.get("output_path") or ""),
                )
            return PptTemplateExt.extract_pptx_structure(file_path=str(payload.get("file_path") or ""))
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/report/export")
    def report_export(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.report.report_export_ext import ReportExportExt

        fmt = str(payload.get("format") or "html").strip().lower()
        title = str(payload.get("title") or "AstronRPA 自动化报告")
        output_path = str(payload.get("output_path") or "").strip()
        if not output_path:
            raise HTTPException(status_code=400, detail="output_path is required")
        try:
            if fmt == "docx":
                return ReportExportExt.export_docx_report(
                    title=title,
                    output_path=output_path,
                    subtitle=str(payload.get("subtitle") or ""),
                    kpis=payload.get("kpis"),
                    sections=payload.get("sections"),
                    tables=payload.get("tables"),
                )
            return ReportExportExt.export_html_report(
                title=title,
                output_path=output_path,
                subtitle=str(payload.get("subtitle") or ""),
                kpis=payload.get("kpis"),
                sections=payload.get("sections"),
                tables=payload.get("tables"),
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    # ── Phase 23: Keyring Diagnostics, Desktop Readiness, Native OCR, Excel Session, Memory/Review/WorkRecord & Scope ──
    @router.get("/credentials/diagnose")
    def credentials_diagnose() -> dict[str, Any]:
        from astronverse.actionlib.credential_store import diagnose_keyring

        base = Path(bundle_root) if bundle_root else (Path.home() / ".astron-rpa")
        return diagnose_keyring(store_dir=base / "credentials")

    @router.post("/desktop/readiness")
    def desktop_readiness_probe(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        import base64

        from astronverse.runner.cowork_runtime import DesktopReadinessProbe, VirtualDesktopLauncher

        action = str(payload.get("action") or "probe").strip().lower()
        if action == "launch_offscreen":
            return VirtualDesktopLauncher.launch_offscreen_desktop_process(
                command_line=str(payload.get("command_line") or ""),
                desktop_name=str(payload.get("desktop_name") or "AstronHiddenDesktop"),
            )
        if action == "close_offscreen":
            return VirtualDesktopLauncher.close_offscreen_desktop(
                desktop_name=str(payload.get("desktop_name") or "AstronHiddenDesktop"),
                terminate_process=bool(payload.get("terminate_process", True)),
            )
        if action == "launch_child_session":
            return VirtualDesktopLauncher.enable_and_launch_child_session(
                host_exe=str(payload.get("host_exe") or ""),
                width=int(payload.get("width", 1280) or 1280),
                height=int(payload.get("height", 800) or 800),
            )
        img_b64 = str(payload.get("image_base64") or "").strip()
        img_bytes = base64.b64decode(img_b64) if img_b64 else None
        return DesktopReadinessProbe.probe_once(
            image_bytes=img_bytes,
            min_non_black_pct=float(payload.get("min_non_black_pct", 1.5) or 1.5),
        )

    @router.post("/vision/native-ocr")
    def vision_native_ocr(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.vision.native_ocr_ext import NativeSystemOcrExt

        action = str(payload.get("action") or "recognize").strip().lower()
        try:
            if action == "languages":
                return NativeSystemOcrExt.list_native_ocr_languages()
            return NativeSystemOcrExt.recognize_image_native(
                image_path=str(payload.get("image_path") or ""),
                language=str(payload.get("language") or "zh-Hans"),
                max_dimension=int(payload.get("max_dimension", 2560) or 2560),
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/excel/session")
    def excel_session_ops(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.excel.excel_session_ext import (
            ExcelSessionExt,
            cancel_workbook_request,
            list_workbook_sessions,
        )

        action = str(payload.get("action") or "list").strip().lower()
        try:
            if action == "open":
                return ExcelSessionExt.open_workbook_session(
                    file_path=str(payload.get("file_path") or ""),
                    read_only=bool(payload.get("read_only", True)),
                    data_only=bool(payload.get("data_only", False)),
                )
            if action == "read_range":
                return ExcelSessionExt.read_range_window(
                    session_id=str(payload.get("session_id") or ""),
                    sheet_name=str(payload.get("sheet_name") or ""),
                    start_row=int(payload.get("start_row", 1) or 1),
                    end_row=int(payload.get("end_row", 100) or 100),
                    start_col=int(payload.get("start_col", 1) or 1),
                    end_col=int(payload.get("end_col", 20) or 20),
                )
            if action == "formulas":
                return ExcelSessionExt.read_formula_cells(
                    session_id=str(payload.get("session_id") or ""),
                    sheet_name=str(payload.get("sheet_name") or ""),
                    max_items=int(payload.get("max_items", 500) or 500),
                )
            if action == "outline":
                return ExcelSessionExt.read_row_outline(
                    file_path=str(payload.get("file_path") or ""),
                    sheet_name=str(payload.get("sheet_name") or ""),
                )
            if action == "search":
                return ExcelSessionExt.search_workbook_cells(
                    session_id=str(payload.get("session_id") or ""),
                    query=str(payload.get("query") or ""),
                    sheet_name=str(payload.get("sheet_name") or ""),
                    match_case=bool(payload.get("match_case", False)),
                    match_entire_cell=bool(payload.get("match_entire_cell", False)),
                    max_hits=int(payload.get("max_hits", 200) or 200),
                    request_id=str(payload.get("request_id") or ""),
                )
            if action == "media":
                return ExcelSessionExt.extract_workbook_media(
                    file_path=str(payload.get("file_path") or ""),
                    output_dir=str(payload.get("output_dir") or ""),
                )
            if action == "cancel":
                return cancel_workbook_request(str(payload.get("request_id") or ""))
            if action == "close":
                return ExcelSessionExt.close_workbook_session(session_id=str(payload.get("session_id") or ""))
            items = list_workbook_sessions()
            return {"count": len(items), "sessions": items}
        except (FileNotFoundError, KeyError) as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/agent/memory")
    def agent_memory_ops(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.runner.agent_intelligence import AgentMemoryStore

        store = getattr(manager, "memory_store", None)
        if store is None:
            base = Path(bundle_root) if bundle_root else (Path.home() / ".astron-rpa")
            store = AgentMemoryStore(base / "agent_memory.sqlite3")
        action = str(payload.get("action") or "recall").strip().lower()
        try:
            if action == "remember":
                return store.remember(
                    key=str(payload.get("key") or ""),
                    value=str(payload.get("value") or ""),
                    category=str(payload.get("category") or "preference"),
                    tags=payload.get("tags"),
                    ttl_days=payload.get("ttl_days"),
                )
            if action == "extract":
                return store.extract_from_transcript(str(payload.get("text") or ""))
            if action == "forget":
                return store.forget(str(payload.get("memory_id") or ""))
            if action == "profile":
                return store.profile_summary()
            return store.recall(
                query=str(payload.get("query") or ""),
                category=str(payload.get("category") or ""),
                limit=int(payload.get("limit", 20) or 20),
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/agent/auto-review")
    def agent_auto_review(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.runner.agent_intelligence import AutoReviewEngine

        return AutoReviewEngine.review_delivery(
            task_goal=str(payload.get("task_goal") or "自动化任务交付"),
            expected_artifacts=payload.get("expected_artifacts"),
            actual_artifacts=payload.get("actual_artifacts"),
            execution_log=str(payload.get("execution_log") or ""),
            warnings=payload.get("warnings"),
        )

    @router.post("/agent/work-record")
    def agent_work_record(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.runner.agent_intelligence import WorkRecordReporter

        base = Path(bundle_root) if bundle_root else (Path.home() / ".astron-rpa")
        rep = WorkRecordReporter(base / "work_records.sqlite3")
        action = str(payload.get("action") or "summary").strip().lower()
        if action == "record":
            return rep.record_task(
                task_name=str(payload.get("task_name") or "unnamed_task"),
                status=str(payload.get("status") or "success"),
                duration_sec=float(payload.get("duration_sec", 0.0) or 0.0),
                saved_minutes=float(payload.get("saved_minutes", 0.0) or 0.0),
                tokens_used=int(payload.get("tokens_used", 0) or 0),
                artifacts=payload.get("artifacts"),
                review_score=payload.get("review_score"),
            )
        return rep.generate_summary(days=int(payload.get("days", 7) or 7))

    @router.post("/governance/scope-check")
    def governance_scope_check(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.runner.applet_runtime import AppletRuntimeService
        from astronverse.runner.work_scope import HttpScope, WorkScope

        base = Path(bundle_root) if bundle_root else (Path.home() / ".astron-rpa")
        kind = str(payload.get("kind") or "path").strip().lower()
        try:
            if kind == "http":
                hs = HttpScope(
                    allowed_domains=payload.get("allowed_domains"),
                    allow_private_ips=bool(payload.get("allow_private_ips", False)),
                )
                return hs.check_url(str(payload.get("url") or ""))
            if kind == "applet_snapshot_export":
                svc = AppletRuntimeService(base / "applets")
                return svc.export_applet_snapshot(str(payload.get("applet_id") or ""), str(payload.get("output_zip") or ""))
            if kind == "applet_snapshot_restore":
                svc = AppletRuntimeService(base / "applets")
                return svc.restore_applet_snapshot(str(payload.get("snapshot_zip") or ""))
            roots = payload.get("allowed_roots") or [str(base)]
            ws = WorkScope(roots)
            return ws.check_path(str(payload.get("target_path") or ""), mode=str(payload.get("mode") or "read"))
        except (FileNotFoundError, KeyError) as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    # ── Phase 24: Local Knowledge Base Citations, Turn Ledger, File Watch Trigger, Screen Condition & Keep-Alive ──
    _file_watch_trackers: dict[str, Any] = {}

    @router.post("/knowledge/ops")
    def knowledge_base_ops(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.runner.knowledge_base import LocalKnowledgeBase

        base = Path(bundle_root) if bundle_root else (Path.home() / ".astron-rpa")
        kb = LocalKnowledgeBase(base / "knowledge_base.sqlite3")
        action = str(payload.get("action") or "list").strip().lower()
        try:
            if action == "index_file":
                return kb.index_file(
                    str(payload.get("file_path") or ""),
                    tags=payload.get("tags"),
                    chunk_size=int(payload.get("chunk_size", 450) or 450),
                )
            if action == "index_text":
                return kb.index_text(
                    title=str(payload.get("title") or "Untitled"),
                    text=str(payload.get("text") or ""),
                    source_path=str(payload.get("source_path") or ""),
                    tags=payload.get("tags"),
                    chunk_size=int(payload.get("chunk_size", 450) or 450),
                )
            if action == "search":
                return kb.search(
                    str(payload.get("query") or ""),
                    top_k=int(payload.get("top_k", 5) or 5),
                    tag=str(payload.get("tag") or ""),
                )
            if action == "delete":
                return kb.delete_document(str(payload.get("doc_id") or ""))
            return kb.list_documents()
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/agent/turns")
    def agent_turn_ledger_ops(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.runner.turn_ledger import CanonicalTurnLedger, ErrorEnvelope

        ledger = getattr(manager, "turn_ledger", None)
        if ledger is None:
            base = Path(bundle_root) if bundle_root else (Path.home() / ".astron-rpa")
            ledger = CanonicalTurnLedger(base / "turn_ledger.sqlite3")
        action = str(payload.get("action") or "list").strip().lower()
        try:
            if action == "start":
                return ledger.start_turn(
                    session_id=str(payload.get("session_id") or "default"),
                    prompt=str(payload.get("prompt") or ""),
                    turn_id=str(payload.get("turn_id") or ""),
                )
            if action == "event":
                return ledger.append_event(
                    str(payload.get("turn_id") or ""),
                    event_type=str(payload.get("event_type") or "reasoning"),
                    title=str(payload.get("title") or ""),
                    payload=payload.get("event_payload") or {},
                    duration_ms=float(payload.get("duration_ms", 0.0) or 0.0),
                )
            if action == "cancel":
                return ledger.cancel_turn(str(payload.get("turn_id") or ""), reason=str(payload.get("reason") or "user_cancelled"))
            if action == "finish":
                return ledger.finish_turn(
                    str(payload.get("turn_id") or ""),
                    status=str(payload.get("status") or "completed"),
                    error_envelope=payload.get("error_envelope"),
                )
            if action == "get":
                return ledger.get_turn(str(payload.get("turn_id") or ""))
            if action == "classify_error":
                return ErrorEnvelope.build(
                    error_code=str(payload.get("error_code") or "E_RUNTIME"),
                    category=str(payload.get("category") or "runtime"),
                    message=str(payload.get("message") or ""),
                    retryable=bool(payload.get("retryable", False)),
                    remediation=str(payload.get("remediation") or ""),
                )
            return ledger.list_turns(
                session_id=str(payload.get("session_id") or ""),
                limit=int(payload.get("limit", 30) or 30),
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/triggers/files/poll")
    def triggers_files_poll(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.runner.file_watch_trigger import ModifiedFilesTracker

        watch_dir = str(payload.get("watch_dir") or "").strip()
        if not watch_dir:
            raise HTTPException(status_code=400, detail="watch_dir is required")
        pattern = str(payload.get("pattern") or "*")
        recursive = bool(payload.get("recursive", False))
        key = f"{Path(watch_dir).expanduser().resolve()}|{pattern}|{recursive}"
        tracker = _file_watch_trackers.get(key)
        if tracker is None:
            tracker = ModifiedFilesTracker(
                watch_dir,
                pattern=pattern,
                recursive=recursive,
                debounce_ms=int(payload.get("debounce_ms", 0) or 0),
            )
            _file_watch_trackers[key] = tracker
        return tracker.poll_changes(emit_initial=bool(payload.get("emit_initial", False)))

    @router.post("/vision/screen-condition")
    def vision_screen_condition(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.vision.screen_condition_ext import ScreenConditionExt

        action = str(payload.get("action") or "check").strip().lower()
        try:
            if action == "color":
                return ScreenConditionExt.assert_region_color(
                    image_path=str(payload.get("image_path") or ""),
                    target_rgb=payload.get("target_rgb") or [255, 255, 255],
                    region=payload.get("region"),
                    tolerance=int(payload.get("tolerance", 20) or 20),
                )
            return ScreenConditionExt.check_screen_condition(
                image_path=str(payload.get("image_path") or ""),
                condition_type=str(payload.get("condition_type") or "non_black"),
                expected_text=str(payload.get("expected_text") or ""),
                template_path=str(payload.get("template_path") or ""),
                threshold=float(payload.get("threshold", 0.85) or 0.85),
                region=payload.get("region"),
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/system/keepalive")
    def system_screen_keepalive(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.system.screen_keepalive_ext import ScreenKeepAliveExt

        action = str(payload.get("action") or "lock_state").strip().lower()
        if action == "enable":
            return ScreenKeepAliveExt.enable_screen_keep_alive(keep_display=bool(payload.get("keep_display", True)))
        if action == "disable":
            return ScreenKeepAliveExt.disable_screen_keep_alive()
        return ScreenKeepAliveExt.detect_screen_lock_state()

    # ── Phase 25: Physical PDF Redaction & Sensitive Text Audit ──
    @router.post("/pdf/redact")
    def pdf_redaction_ops(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.pdf.pdf_redaction_ext import PdfRedactionExt

        action = str(payload.get("action") or "audit").strip().lower()
        try:
            if action == "redact":
                return PdfRedactionExt.redact_pdf_patterns(
                    pdf_path=str(payload.get("pdf_path") or ""),
                    output_path=str(payload.get("output_path") or ""),
                    keywords=payload.get("keywords") or "",
                    preset_rules=payload.get("preset_rules") or "cn_id,cn_phone,email,bank_card",
                    regex_patterns=payload.get("regex_patterns") or "",
                    fill_color=str(payload.get("fill_color") or "black"),
                )
            return PdfRedactionExt.audit_pdf_sensitive_text(
                pdf_path=str(payload.get("pdf_path") or ""),
                preset_rules=payload.get("preset_rules") or "cn_id,cn_phone,email,bank_card",
                keywords=payload.get("keywords") or "",
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    # ── Phase 26: Financial Trading Calendar, SM2 Crypto, Input Method Switcher, Error Translator & OSD Banner ──
    @router.post("/finance/trading-calendar")
    def finance_trading_calendar(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.dataprocess.trading_calendar_ext import TradingCalendarExt

        action = str(payload.get("action") or "is_trading_day").strip().lower()
        try:
            if action == "offset":
                return TradingCalendarExt.get_offset_trading_day(
                    date_value=str(payload.get("date_value") or ""),
                    offset_days=int(payload.get("offset_days", 1)),
                    market=str(payload.get("market") or "CN_A"),
                    extra_holidays=payload.get("extra_holidays"),
                    extra_workdays=payload.get("extra_workdays"),
                )
            if action == "count":
                return TradingCalendarExt.count_trading_days(
                    start_date=str(payload.get("start_date") or ""),
                    end_date=str(payload.get("end_date") or ""),
                    market=str(payload.get("market") or "CN_A"),
                    extra_holidays=payload.get("extra_holidays"),
                    extra_workdays=payload.get("extra_workdays"),
                )
            if action == "special":
                return TradingCalendarExt.get_n_special_days_later(
                    date_value=str(payload.get("date_value") or ""),
                    special_days=payload.get("special_days") or [],
                    n=int(payload.get("n", 1)),
                )
            return TradingCalendarExt.is_trading_day(
                date_value=str(payload.get("date_value") or ""),
                market=str(payload.get("market") or "CN_A"),
                extra_holidays=payload.get("extra_holidays"),
                extra_workdays=payload.get("extra_workdays"),
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/crypto/sm2")
    def crypto_sm2_ops(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.encrypt.gm_crypto_ext import GmCryptoExt

        action = str(payload.get("action") or "keygen").strip().lower()
        try:
            if action == "sign":
                return GmCryptoExt.sm2_sign(
                    message=str(payload.get("message") or ""),
                    private_key_hex=str(payload.get("private_key_hex") or ""),
                    user_id=str(payload.get("user_id") or "1234567812345678"),
                )
            if action == "verify":
                return GmCryptoExt.sm2_verify(
                    message=str(payload.get("message") or ""),
                    signature_hex=str(payload.get("signature_hex") or ""),
                    public_key_hex=str(payload.get("public_key_hex") or ""),
                    user_id=str(payload.get("user_id") or "1234567812345678"),
                )
            return GmCryptoExt.sm2_generate_keypair()
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/input/ime")
    def input_ime_ops(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.input.input_method_ext import InputMethodExt

        action = str(payload.get("action") or "current").strip().lower()
        if action == "list":
            return InputMethodExt.list_input_methods()
        if action == "switch_english":
            return InputMethodExt.switch_to_english_ime(layout_id=str(payload.get("layout_id") or "00000409"))
        return InputMethodExt.get_current_input_method()

    @router.post("/diagnostics/translate-error")
    def diagnostics_translate_error(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.runner.error_translator import ErrorTranslator

        return ErrorTranslator.translate(
            str(payload.get("error_text") or ""),
            lang=str(payload.get("lang") or "zh_CN"),
        )

    @router.post("/runtime/status-banner")
    def runtime_status_banner(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.runner.error_translator import StatusBannerState

        action = str(payload.get("action") or "get").strip().lower()
        if action == "update":
            return StatusBannerState.update(
                title=str(payload.get("title") or ""),
                subtitle=str(payload.get("subtitle") or ""),
                level=str(payload.get("level") or "info"),
                progress_pct=payload.get("progress_pct"),
                visible=bool(payload.get("visible", True)),
            )
        if action == "clear":
            return StatusBannerState.clear()
        return StatusBannerState.get()

    # ── Phase 27: Enterprise Web (Semantic Table, Shadow DOM Piercing, SAP Fiori/Salesforce Selectors & Tab Entrancy Lock) ──
    @router.post("/browser/enterprise-web")
    def browser_enterprise_web_ops(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        from astronverse.browser.enterprise_web_ext import EnterpriseWebExt

        action = str(payload.get("action") or "tab_lock").strip().lower()
        try:
            if action == "semantic_table":
                return EnterpriseWebExt.locate_semantic_table_cell(
                    html=str(payload.get("html") or ""),
                    row_name=str(payload.get("row_name") or ""),
                    col_name=str(payload.get("col_name") or ""),
                    table_index=int(payload.get("table_index", 0) or 0),
                    exact_match=bool(payload.get("exact_match", False)),
                )
            if action == "shadow_js":
                return EnterpriseWebExt.build_shadow_piercing_js(
                    selector_chain=payload.get("selector_chain") or "",
                    action=str(payload.get("op") or "query"),
                    value=str(payload.get("value") or ""),
                )
            if action == "shadow_exec":
                return EnterpriseWebExt.execute_shadow_piercing_action(
                    session_id=str(payload.get("session_id") or ""),
                    selector_chain=payload.get("selector_chain") or "",
                    action=str(payload.get("op") or "query"),
                    value=str(payload.get("value") or ""),
                    owner=str(payload.get("owner") or "rpa"),
                )
            if action == "enterprise_selector":
                return EnterpriseWebExt.build_enterprise_selector(
                    framework=str(payload.get("framework") or "sap_fiori"),
                    element_attrs=payload.get("element_attrs") or {},
                )
            return EnterpriseWebExt.manage_tab_entrancy_lock(
                tab_id=str(payload.get("tab_id") or ""),
                action=str(payload.get("lock_action") or "status"),
                owner=str(payload.get("owner") or "rpa"),
                ttl_seconds=float(payload.get("ttl_seconds", 30.0) or 30.0),
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    if mcp_server is not None:
        gateway = LocalRobotAgentGateway(mcp_server=mcp_server, manager=manager, repo=repo, sandbox=sandbox)
        router.include_router(create_robot_agent_router(gateway), prefix="/agent", tags=["robot-agent"])

    router.include_router(
        create_llm_hub_router(offline_store=offline_store),
        prefix="/llm",
        tags=["llm-hub"],
    )

    if offline_store is not None:
        router.include_router(
            create_offline_designer_router(offline_store.db_path, catalog=catalog, bundle_root=bundle_root),
            prefix="/offline",
            tags=["offline-designer"],
        )

    router._astron_services = {  # type: ignore[attr-defined]
        "event_triggers": event_triggers,
        "catchup_engine": catchup_engine,
        "stuck_watchdog": stuck_watchdog,
        "api_key_mgr": api_key_mgr,
        "hotkey_mgr": hotkey_mgr,
        "mcp_flow_reg": mcp_flow_reg,
        "agent_guard": agent_guard,
        "win_triggers": win_triggers,
    }
    return router


def create_standalone_app(
    workspace_dir: Path | str,
    components_dir: Path | str | None = None,
    api_token: str = "",
    catalog: AtomicCatalog | None = None,
    require_api_key: bool = False,
    enable_background_daemon: bool = True,
    daemon_poll_interval: float = 5.0,
    work_scope: Any = None,
    http_scope: Any = None,
) -> FastAPI:
    """Create a complete standalone FastAPI app bundling Local OpenAPI + Local MCP + background daemon."""
    root = Path(workspace_dir).resolve()
    repo = LocalFlowRepository(root / "flows")
    sandbox = LocalFileSandbox(root / "uploads")
    active_catalog = catalog if catalog is not None else AtomicCatalogBuilder(components_dir).build()
    manager = LocalExecutionManager(repo=repo, catalog=active_catalog, log_dir=root / "executions")
    mcp_server = LocalMCPServer(
        catalog=active_catalog,
        experience_db=root / "experience.sqlite3",
        execution_manager=manager,
        flow_repo=repo,
        dynamic_flow_registry_path=root / "mcp_flow_tools.json",
        work_scope=work_scope,
        http_scope=http_scope,
    )

    token_fn = (lambda: api_token) if api_token else None
    offline_store = OfflineWorkspaceStore(root / "astron_local.sqlite3")
    local_router = create_local_api_router(
        manager,
        repo,
        sandbox,
        token_provider=token_fn,
        offline_store=offline_store,
        bundle_root=root,
        catalog=active_catalog,
        mcp_server=mcp_server,
    )
    services = getattr(local_router, "_astron_services", {})
    bg_daemon = BackgroundRunnerDaemon(
        event_triggers=services["event_triggers"],
        catchup_engine=services["catchup_engine"],
        stuck_watchdog=services["stuck_watchdog"],
        execution_manager=manager,
        poll_interval_seconds=daemon_poll_interval,
    )

    @asynccontextmanager
    async def _lifespan(_app: FastAPI):
        if enable_background_daemon:
            bg_daemon.start()
        try:
            yield
        finally:
            bg_daemon.stop()
            wt = services.get("win_triggers")
            if wt is not None:
                wt.stop_native_monitor()

    app = FastAPI(title="AstronRPA Local Runner & MCP", version="1.0.1", lifespan=_lifespan)
    app.state.offline_store = offline_store
    app.state.background_daemon = bg_daemon
    app.state.api_key_mgr = services["api_key_mgr"]

    @app.middleware("http")
    async def _api_key_auth_middleware(request: Request, call_next: Callable[..., Any]):
        path = request.url.path
        if path.startswith("/local-api/v1/") and not path.startswith("/local-api/v1/integrations/api-keys/"):
            auth_header = (request.headers.get("authorization") or "").strip()
            if auth_header.lower().startswith("bearer "):
                raw_key = auth_header[7:].strip()
                if raw_key.startswith("astk_") or require_api_key:
                    ver = services["api_key_mgr"].verify_key(raw_key)
                    if not ver.get("valid", False):
                        return JSONResponse(
                            status_code=401,
                            content={"detail": f"Invalid or revoked API key: {ver.get('reason', 'unauthorized')}"},
                        )
            elif require_api_key:
                hdr_tok = request.headers.get("x-astron-token") or request.headers.get("x-scheduler-token") or ""
                if not (api_token and secrets.compare_digest(hdr_tok, api_token)):
                    return JSONResponse(status_code=401, content={"detail": "Missing Authorization Bearer API key."})
        return await call_next(request)

    app.include_router(local_router, prefix="/local-api/v1", tags=["local-api"])
    app.include_router(create_mcp_router(mcp_server), prefix="/mcp", tags=["local-mcp"])

    @app.get("/local-api/v1/daemon/scheduler/status")
    def daemon_scheduler_status() -> dict[str, Any]:
        return {"ok": True, **bg_daemon.status()}

    @app.post("/local-api/v1/daemon/scheduler/tick")
    def daemon_scheduler_tick() -> dict[str, Any]:
        return {"ok": True, "summary": bg_daemon.tick_once()}

    @app.get("/console", response_class=HTMLResponse)
    def local_console() -> HTMLResponse:
        return HTMLResponse(content=CONSOLE_HTML)

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "mode": "offline-standalone",
            "flows": len(repo.list_flows()),
            "running": len(manager.list_running()),
            "schedules": len(offline_store.list_schedules()),
            "atomics": active_catalog.total_count,
            "daemon_running": bg_daemon.status()["running"],
        }

    return app
