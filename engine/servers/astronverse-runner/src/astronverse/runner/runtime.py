"""Standalone local flow repository, file sandbox, and pause/resume execution manager."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import logging
import os
import re
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

from astronverse.local_mcp.catalog import AtomicCatalog, AtomicCatalogBuilder
from astronverse.local_mcp.flow_schema import FlowBuilder, FlowSpec
from astronverse.runner.agent_intelligence import AgentMemoryStore, AutoReviewEngine
from astronverse.runner.alarm_engine import OpsAlarmEngine
from astronverse.runner.error_translator import ErrorTranslator, StatusBannerState
from astronverse.runner.execution_control_ops import ExecutionPauseController
from astronverse.runner.hitl_form import (
    FormCancelledError,
    HitlFormChannel,
    PendingFormSpec,
    set_current_hitl_channel,
)
from astronverse.runner.shadow_finale_ops import ExecutionVideoRecorder
from astronverse.runner.stuck_watchdog import ExecutionStuckWatchdog
from astronverse.runner.studio_governance import RuntimeDiagnosticsEngine
from astronverse.runner.turn_ledger import CanonicalTurnLedger, ErrorEnvelope

logger = logging.getLogger(__name__)

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


class ExecutionState(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    PAUSED = "paused"
    PENDING_FORM = "pending_form"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    STOPPED = "stopped"


class ControlAction(StrEnum):
    PAUSE = "pause"
    RESUME = "resume"
    STOP = "stop"


class ExistAction(StrEnum):
    ERROR = "error"
    OVERWRITE = "overwrite"
    RENAME = "rename"


class ExecutionStoppedError(RuntimeError):
    """Raised inside a flow step hook when the caller stops the execution."""


class PauseResumeGate:
    """Thread-safe cooperative pause/resume/stop gate checked at every step boundary."""

    def __init__(self) -> None:
        self._resume_event = threading.Event()
        self._resume_event.set()
        self._stop_event = threading.Event()

    def pause(self) -> None:
        self._resume_event.clear()

    def resume(self) -> None:
        self._resume_event.set()

    def stop(self) -> None:
        self._stop_event.set()
        self._resume_event.set()

    @property
    def is_paused(self) -> bool:
        return not self._resume_event.is_set() and not self._stop_event.is_set()

    @property
    def is_stopped(self) -> bool:
        return self._stop_event.is_set()

    def checkpoint(self) -> None:
        """Block while paused; raise ``ExecutionStoppedError`` if stopped."""
        while not self._resume_event.is_set():
            if self._stop_event.is_set():
                raise ExecutionStoppedError("Execution stopped by user request.")
            self._resume_event.wait(timeout=0.1)
        if self._stop_event.is_set():
            raise ExecutionStoppedError("Execution stopped by user request.")


@dataclass
class ExecutionRecord:
    execution_id: str
    flow_id: str
    state: ExecutionState = ExecutionState.PENDING
    current_step: str = ""
    current_atomic: str = ""
    steps_completed: int = 0
    started_at: float = 0.0
    finished_at: float | None = None
    result: dict[str, Any] | None = None
    error: str | None = None
    logs: list[dict[str, Any]] = field(default_factory=list)
    trigger_type: str = "api"
    trigger_name: str = ""
    use_virtual_desktop: bool = False
    queued: bool = False
    callback_status: str | None = None
    pending_form: dict[str, Any] | None = None
    turn_id: str = ""
    friendly_error: dict[str, Any] | None = None
    review_report: dict[str, Any] | None = None
    replay_gif_path: str = ""

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["state"] = self.state.value
        data["terminal"] = self.state in {
            ExecutionState.SUCCEEDED,
            ExecutionState.FAILED,
            ExecutionState.STOPPED,
        }
        return data


def _validate_flow_id(flow_id: str) -> str:
    if not _SAFE_ID_RE.match(flow_id):
        raise ValueError(f"Invalid flow_id '{flow_id}': only [A-Za-z0-9._-] allowed.")
    return flow_id


def _ensure_within(root: Path, target: Path) -> Path:
    resolved_root = root.resolve()
    resolved_target = target.resolve()
    if os.path.commonpath([str(resolved_root), str(resolved_target)]) != str(resolved_root):
        raise PermissionError("Path escapes sandbox root.")
    return resolved_target


class LocalFlowRepository:
    """Manages local declarative ``.json`` or Python ``.py`` flows inside a workspace directory."""

    def __init__(self, root_dir: Path | str):
        self.root_dir = Path(root_dir).resolve()
        self.root_dir.mkdir(parents=True, exist_ok=True)

    def list_flows(self) -> list[dict[str, Any]]:
        flows: list[dict[str, Any]] = []
        for entry in sorted(self.root_dir.iterdir()):
            if not entry.is_dir():
                continue
            meta_file = entry / "meta.json"
            if meta_file.is_file():
                try:
                    meta = json.loads(meta_file.read_text(encoding="utf-8"))
                    flows.append(meta)
                except Exception:
                    logger.warning("Skipping corrupted flow metadata: %s", meta_file)
        return flows

    def import_flow_spec(self, flow: FlowSpec, overwrite: bool = True) -> dict[str, Any]:
        flow_id = _validate_flow_id(flow.id)
        flow_dir = _ensure_within(self.root_dir, self.root_dir / flow_id)
        if flow_dir.exists() and not overwrite:
            flow_id = f"{flow_id}-{uuid.uuid4().hex[:8]}"
            flow_dir = _ensure_within(self.root_dir, self.root_dir / flow_id)
            flow = flow.model_copy(update={"id": flow_id})
        flow_dir.mkdir(parents=True, exist_ok=True)

        spec_path = flow_dir / "flow.json"
        spec_path.write_text(flow.model_dump_json(indent=2), encoding="utf-8")
        meta = {
            "id": flow.id,
            "name": flow.name,
            "description": flow.description,
            "kind": "declarative",
            "variables": [v.model_dump() for v in flow.variables],
            "step_count": len(flow.steps),
            "updated_at": time.time(),
        }
        (flow_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return meta

    def import_python_flow(
        self,
        flow_id: str,
        name: str,
        source_code: str,
        description: str = "",
        overwrite: bool = True,
    ) -> dict[str, Any]:
        flow_id = _validate_flow_id(flow_id)
        flow_dir = _ensure_within(self.root_dir, self.root_dir / flow_id)
        if flow_dir.exists() and not overwrite:
            flow_id = f"{flow_id}-{uuid.uuid4().hex[:8]}"
            flow_dir = _ensure_within(self.root_dir, self.root_dir / flow_id)
        flow_dir.mkdir(parents=True, exist_ok=True)

        (flow_dir / "main.py").write_text(source_code, encoding="utf-8")
        meta = {
            "id": flow_id,
            "name": name,
            "description": description,
            "kind": "python",
            "updated_at": time.time(),
        }
        (flow_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return meta

    def get_flow_dir(self, flow_id: str) -> Path:
        flow_id = _validate_flow_id(flow_id)
        flow_dir = _ensure_within(self.root_dir, self.root_dir / flow_id)
        if not flow_dir.is_dir():
            raise FileNotFoundError(f"Flow '{flow_id}' not found.")
        return flow_dir

    def delete_flow(self, flow_id: str) -> bool:
        import shutil

        flow_dir = self.get_flow_dir(flow_id)
        shutil.rmtree(flow_dir)
        return True

    def get_flow_schema(self, flow_id: str) -> dict[str, Any]:
        """Return input parameter JSON Schema and metadata for a stored local flow."""
        flow_dir = self.get_flow_dir(flow_id)
        meta_path = flow_dir / "meta.json"
        meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.is_file() else {"id": flow_id}
        properties: dict[str, Any] = {}
        required: list[str] = []
        spec_file = flow_dir / "flow.json"
        return_vars: list[str] = []
        if spec_file.is_file():
            flow = FlowSpec.model_validate_json(spec_file.read_text(encoding="utf-8"))
            return_vars = list(flow.return_vars)
            type_map = {
                "str": "string",
                "int": "integer",
                "float": "number",
                "bool": "boolean",
                "list": "array",
                "dict": "object",
            }
            for var in flow.variables:
                prop: dict[str, Any] = {
                    "type": type_map.get(var.type.lower(), "string"),
                    "description": var.description,
                    "secret": var.secret,
                }
                if var.default is not None:
                    prop["default"] = var.default
                elif var.secret:
                    required.append(var.name)
                properties[var.name] = prop
        return {
            "flow_id": str(meta.get("id") or flow_id),
            "name": str(meta.get("name") or flow_id),
            "description": str(meta.get("description") or ""),
            "kind": str(meta.get("kind") or "python"),
            "input_schema": {"type": "object", "properties": properties, "required": required},
            "return_vars": return_vars,
        }


class LocalFileSandbox:
    """Safe upload/delete directory for local HTTP API business files."""

    def __init__(self, upload_root: Path | str, max_file_bytes: int = 50 * 1024 * 1024):
        self.upload_root = Path(upload_root).resolve()
        self.upload_root.mkdir(parents=True, exist_ok=True)
        self.max_file_bytes = max_file_bytes

    def upload(
        self,
        filename: str,
        content: bytes,
        exist_action: ExistAction = ExistAction.RENAME,
    ) -> dict[str, Any]:
        if len(content) > self.max_file_bytes:
            raise ValueError(f"File exceeds maximum allowed size ({self.max_file_bytes} bytes).")

        safe_name = Path(filename).name
        if not safe_name or safe_name in {".", ".."}:
            raise ValueError("Invalid filename.")

        target = _ensure_within(self.upload_root, self.upload_root / safe_name)
        if target.exists():
            if exist_action == ExistAction.ERROR:
                raise FileExistsError(f"File already exists: {safe_name}")
            if exist_action == ExistAction.RENAME:
                stem = target.stem
                suffix = target.suffix
                counter = 1
                while target.exists():
                    target = _ensure_within(self.upload_root, self.upload_root / f"{stem}({counter}){suffix}")
                    counter += 1

        target.write_bytes(content)
        digest = hashlib.sha256(content).hexdigest()
        return {
            "file_name": target.name,
            "path": str(target),
            "size": len(content),
            "sha256": digest,
        }

    def delete(self, file_path: str) -> bool:
        candidate = Path(file_path)
        if not candidate.is_absolute():
            candidate = self.upload_root / candidate
        resolved = _ensure_within(self.upload_root, candidate)
        if resolved == self.upload_root or resolved.is_dir():
            raise PermissionError("Deleting directories is not permitted.")
        if not resolved.is_file():
            raise FileNotFoundError(f"File not found: {resolved.name}")
        resolved.unlink()
        return True


class LocalExecutionManager:
    """Executes local flows with variable injection and pause/resume/stop control."""

    def __init__(
        self,
        repo: LocalFlowRepository,
        catalog: AtomicCatalog | None = None,
        log_dir: Path | str | None = None,
        http_post: Any = None,
        max_log_records: int = 30,
        pause_controller: ExecutionPauseController | None = None,
        stuck_watchdog: ExecutionStuckWatchdog | None = None,
        turn_ledger: CanonicalTurnLedger | None = None,
        diagnostics_engine: RuntimeDiagnosticsEngine | None = None,
        alarm_engine: OpsAlarmEngine | None = None,
        video_recorder: ExecutionVideoRecorder | None = None,
        memory_store: AgentMemoryStore | None = None,
    ):
        self.repo = repo
        self.catalog = catalog if catalog is not None else AtomicCatalogBuilder().build()
        self.builder = FlowBuilder(self.catalog)
        self.log_dir = Path(log_dir).resolve() if log_dir else (repo.root_dir / "_executions")
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.max_log_records = max(1, int(max_log_records))
        self._http_post = http_post
        self.pause_controller = pause_controller if pause_controller is not None else ExecutionPauseController()
        self.stuck_watchdog = (
            stuck_watchdog
            if stuck_watchdog is not None
            else ExecutionStuckWatchdog(dump_dir=self.log_dir / "stuck_dumps")
        )
        self.turn_ledger = (
            turn_ledger
            if turn_ledger is not None
            else CanonicalTurnLedger(self.log_dir / "turn_ledger.sqlite3")
        )
        self.diagnostics_engine = (
            diagnostics_engine
            if diagnostics_engine is not None
            else RuntimeDiagnosticsEngine(self.log_dir / "diagnostics.sqlite3")
        )
        self.alarm_engine = (
            alarm_engine
            if alarm_engine is not None
            else OpsAlarmEngine(self.log_dir / "ops_alarms.json")
        )
        self.video_recorder = (
            video_recorder
            if video_recorder is not None
            else ExecutionVideoRecorder(max_frames=30)
        )
        self.memory_store = (
            memory_store
            if memory_store is not None
            else AgentMemoryStore(self.log_dir / "agent_memory.sqlite3")
        )
        self._lock = threading.Lock()
        self._flow_locks: dict[str, threading.Lock] = {}
        self._records: dict[str, ExecutionRecord] = {}
        self._gates: dict[str, PauseResumeGate] = {}
        self._form_channels: dict[str, HitlFormChannel] = {}
        self._threads: dict[str, threading.Thread] = {}

    def _get_flow_lock(self, flow_id: str) -> threading.Lock:
        with self._lock:
            lock = self._flow_locks.get(flow_id)
            if lock is None:
                lock = threading.Lock()
                self._flow_locks[flow_id] = lock
            return lock

    def _dispatch_callback(self, callback_url: str, record: ExecutionRecord) -> None:
        if not callback_url.strip():
            return
        try:
            post_fn = self._http_post
            if post_fn is None:
                import requests

                post_fn = requests.post
            resp = post_fn(callback_url.strip(), json=record.to_dict(), timeout=15)
            status_code = int(getattr(resp, "status_code", 200))
            with self._lock:
                record.callback_status = f"sent:{status_code}"
        except Exception as exc:
            logger.warning("Execution callback to %s failed: %s", callback_url, exc)
            with self._lock:
                record.callback_status = f"error:{exc}"

    def _prepare_entry_script(self, flow_dir: Path) -> Path:
        py_entry = flow_dir / "main.py"
        spec_file = flow_dir / "flow.json"
        if spec_file.is_file():
            flow = FlowSpec.model_validate_json(spec_file.read_text(encoding="utf-8"))
            compiled = self.builder.build_python(flow)
            py_entry.write_text(compiled, encoding="utf-8")
            return py_entry
        if py_entry.is_file():
            return py_entry
        raise FileNotFoundError(f"No flow.json or main.py found in {flow_dir}")

    def start(
        self,
        flow_id: str,
        init_params: dict[str, Any] | None = None,
        wait: bool = False,
        timeout_seconds: float | None = None,
        multi_run: bool = True,
        queue_mode: bool = False,
        callback_url: str = "",
        return_params: list[str] | None = None,
        use_virtual_desktop: bool = False,
        trigger_type: str = "api",
        trigger_name: str = "",
        record_video: bool = False,
    ) -> ExecutionRecord:
        flow_dir = self.repo.get_flow_dir(flow_id)
        entry_script = self._prepare_entry_script(flow_dir)

        with self._lock:
            has_active = any(
                r.flow_id == flow_id
                and r.state
                in {
                    ExecutionState.PENDING,
                    ExecutionState.RUNNING,
                    ExecutionState.PAUSED,
                    ExecutionState.PENDING_FORM,
                }
                for r in self._records.values()
            )
            if has_active and not multi_run and not queue_mode:
                raise RuntimeError(f"Flow '{flow_id}' is already running and multi_run is disabled.")

        exec_id = uuid.uuid4().hex
        record = ExecutionRecord(
            execution_id=exec_id,
            flow_id=flow_id,
            started_at=time.time(),
            trigger_type=trigger_type,
            trigger_name=trigger_name,
            use_virtual_desktop=use_virtual_desktop,
            queued=bool(queue_mode and has_active),
        )
        gate = PauseResumeGate()

        def _on_form_pending(spec: PendingFormSpec) -> None:
            with self._lock:
                record.state = ExecutionState.PENDING_FORM
                record.pending_form = spec.model_dump()
                record.logs.append({"ts": time.time(), "event": "pending_form", "form_id": spec.form_id})

        def _on_form_resolved() -> None:
            with self._lock:
                record.pending_form = None
                if record.state == ExecutionState.PENDING_FORM:
                    record.state = ExecutionState.RUNNING
                record.logs.append({"ts": time.time(), "event": "form_resolved"})

        form_channel = HitlFormChannel(on_pending=_on_form_pending, on_resolved=_on_form_resolved)
        flow_lock = self._get_flow_lock(flow_id) if (queue_mode or not multi_run) else None

        def _worker() -> None:
            if flow_lock is not None:
                flow_lock.acquire()
            set_current_hitl_channel(form_channel)
            turn_id = ""
            try:
                turn_info = self.turn_ledger.start_turn(
                    session_id=flow_id,
                    prompt=f"flow:{flow_id} ({trigger_type})",
                    turn_id=f"turn_{exec_id[:12]}",
                )
                turn_id = turn_info["turn_id"]
            except Exception:
                logger.debug("Turn ledger start_turn failed for %s", exec_id, exc_info=True)
            try:
                with self._lock:
                    record.state = ExecutionState.RUNNING
                    record.turn_id = turn_id
                try:
                    self.stuck_watchdog.heartbeat(execution_id=exec_id, step_name="init")
                except Exception:
                    pass
                StatusBannerState.update(
                    title=f"正在运行: {flow_id}",
                    subtitle="初始化执行环境...",
                    level="running",
                    progress_pct=0,
                    visible=True,
                )

                def _step_hook(step_id: str, atomic_id: str) -> None:
                    with self._lock:
                        if gate.is_paused or self.pause_controller.is_paused(exec_id):
                            record.state = ExecutionState.PAUSED
                    gate.checkpoint()
                    while self.pause_controller.is_paused(exec_id):
                        if gate.is_stopped:
                            raise ExecutionStoppedError("Execution stopped by user request.")
                        self.pause_controller.wait_if_paused(exec_id, timeout=0.1)
                    gate.checkpoint()
                    with self._lock:
                        record.state = ExecutionState.RUNNING
                        record.current_step = step_id
                        record.current_atomic = atomic_id
                        record.steps_completed += 1
                        step_no = record.steps_completed
                        record.logs.append(
                            {"ts": time.time(), "step_id": step_id, "atomic_id": atomic_id, "event": "step"}
                        )
                    try:
                        self.stuck_watchdog.heartbeat(execution_id=exec_id, step_name=f"{step_id}:{atomic_id}")
                    except Exception:
                        pass
                    if turn_id:
                        try:
                            self.turn_ledger.append_event(
                                turn_id,
                                event_type="step",
                                title=f"{step_id} ({atomic_id})",
                                payload={"step_id": step_id, "atomic_id": atomic_id, "step_no": step_no},
                            )
                        except Exception:
                            pass
                    StatusBannerState.update(
                        title=f"正在运行: {flow_id}",
                        subtitle=f"步骤 {step_no}: {atomic_id or step_id}",
                        level="running",
                        visible=True,
                    )
                    if record_video:
                        self._try_capture_frame(exec_id)

                mod_name = f"_astron_local_flow_{exec_id}"
                spec = importlib.util.spec_from_file_location(mod_name, str(entry_script))
                if spec is None or spec.loader is None:
                    raise RuntimeError(f"Cannot load flow module: {entry_script}")
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                run_fn = getattr(module, "run_flow", None)
                if not callable(run_fn):
                    raise RuntimeError("Flow module must expose a callable 'run_flow(init_params, step_hook)'.")
                gate.checkpoint()
                output = run_fn(init_params=dict(init_params or {}), step_hook=_step_hook)
                gate.checkpoint()
                result_dict = output if isinstance(output, dict) else {"value": output}
                if return_params:
                    result_dict = {k: result_dict.get(k) for k in return_params if k in result_dict}
                with self._lock:
                    record.result = result_dict
                    record.state = ExecutionState.SUCCEEDED
                    record.finished_at = time.time()
                    done_steps = record.steps_completed
                try:
                    review = AutoReviewEngine.review_delivery(
                        task_goal=f"flow:{flow_id}",
                        execution_log=f"completed {done_steps} steps",
                    )
                    with self._lock:
                        record.review_report = review
                except Exception:
                    pass
                try:
                    self.memory_store.remember(
                        f"flow_last_run:{flow_id}",
                        f"succeeded in {done_steps} steps",
                        category="execution",
                        tags=["flow", "succeeded", flow_id],
                    )
                except Exception:
                    pass
                if record_video:
                    self._try_export_replay_gif(exec_id, record)
                if turn_id:
                    try:
                        self.turn_ledger.finish_turn(turn_id, status="completed")
                    except Exception:
                        pass
                StatusBannerState.update(
                    title=f"执行完成: {flow_id}",
                    subtitle=f"共完成 {done_steps} 步",
                    level="success",
                    progress_pct=100,
                    visible=True,
                )
            except (ExecutionStoppedError, FormCancelledError) as exc:
                with self._lock:
                    record.state = ExecutionState.STOPPED
                    record.error = str(exc)
                    record.finished_at = time.time()
                if turn_id:
                    try:
                        self.turn_ledger.cancel_turn(turn_id, reason=str(exc))
                    except Exception:
                        pass
                StatusBannerState.update(
                    title=f"已停止: {flow_id}",
                    subtitle=str(exc),
                    level="warning",
                    visible=True,
                )
            except Exception as exc:
                logger.exception("Local flow execution %s failed", exec_id)
                translated = ErrorTranslator.translate(f"{exc.__class__.__name__}: {exc}")
                envelope = ErrorEnvelope.from_exception_friendly(exc)
                with self._lock:
                    record.state = ExecutionState.FAILED
                    record.error = str(exc)
                    record.friendly_error = translated
                    record.finished_at = time.time()
                    cur_step = record.current_step
                try:
                    self.diagnostics_engine.capture_error_snapshot(
                        execution_id=exec_id,
                        flow_id=flow_id,
                        step_id=cur_step,
                        error_message=f"{exc.__class__.__name__}: {exc}",
                        variables=dict(init_params or {}),
                    )
                except Exception:
                    pass
                try:
                    self.alarm_engine.evaluate_event(
                        event_type="flow_failed",
                        flow_id=flow_id,
                        message=str(translated.get("friendly_message") or exc),
                        details={"execution_id": exec_id, "step_id": cur_step},
                        dispatch=True,
                    )
                except Exception:
                    pass
                try:
                    self.memory_store.remember(
                        f"flow_last_error:{flow_id}",
                        f"step={cur_step} error={exc.__class__.__name__}: {str(exc)[:180]}",
                        category="failure",
                        tags=["flow", "failed", flow_id],
                    )
                except Exception:
                    pass
                if record_video:
                    self._try_capture_frame(exec_id)
                    self._try_export_replay_gif(exec_id, record)
                if turn_id:
                    try:
                        self.turn_ledger.finish_turn(turn_id, status="failed", error_envelope=envelope)
                    except Exception:
                        pass
                StatusBannerState.update(
                    title=f"执行失败: {flow_id}",
                    subtitle=str(translated.get("friendly_message") or exc)[:120],
                    level="error",
                    visible=True,
                )
            finally:
                try:
                    self.stuck_watchdog.finish(exec_id)
                except Exception:
                    pass
                try:
                    self.pause_controller.resume(exec_id)
                except Exception:
                    pass
                set_current_hitl_channel(None)
                if flow_lock is not None:
                    flow_lock.release()
                self._dispatch_callback(callback_url, record)
                self._persist_record(record)

        thread = threading.Thread(target=_worker, name=f"astron-exec-{exec_id[:8]}", daemon=True)
        with self._lock:
            self._records[exec_id] = record
            self._gates[exec_id] = gate
            self._form_channels[exec_id] = form_channel
            self._threads[exec_id] = thread
        thread.start()

        if wait:
            thread.join(timeout=timeout_seconds)
            if thread.is_alive() and timeout_seconds is not None:
                gate.stop()
                thread.join(timeout=2.0)
        return record

    def _try_capture_frame(self, execution_id: str) -> bool:
        """Capture a screenshot frame from an active ControlledBrowser CDP session for execution replay."""
        try:
            from astronverse.browser.core.cdp_backend import _DEFAULT_MANAGER

            with _DEFAULT_MANAGER._lock:
                sessions = list(_DEFAULT_MANAGER._sessions.values())
            if sessions:
                sess = sessions[-1]
                raw = sess.page.screenshot()
                if isinstance(raw, (bytes, bytearray)) and raw:
                    self.video_recorder.push_frame_bytes(execution_id, bytes(raw))
                    return True
        except Exception:
            pass
        return False

    def _try_export_replay_gif(self, execution_id: str, record: ExecutionRecord) -> None:
        try:
            gif_out = self.log_dir / "replays" / f"{execution_id}.gif"
            gif_out.parent.mkdir(parents=True, exist_ok=True)
            res = self.video_recorder.export_replay_gif(execution_id=execution_id, output_path=gif_out)
            if res.get("ok") and res.get("output_path"):
                with self._lock:
                    record.replay_gif_path = str(res["output_path"])
        except Exception:
            pass

    def _persist_record(self, record: ExecutionRecord) -> None:
        try:
            out_file = self.log_dir / f"{record.execution_id}.json"
            out_file.write_text(
                json.dumps(record.to_dict(), ensure_ascii=False, indent=2, default=str),
                encoding="utf-8",
            )
            self._enforce_log_retention()
        except Exception:
            logger.debug("Failed to persist execution record %s", record.execution_id)

    def _enforce_log_retention(self) -> None:
        log_files = sorted(
            (p for p in self.log_dir.glob("*.json") if p.is_file()),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for stale in log_files[self.max_log_records :]:
            try:
                stale.unlink()
            except OSError:
                pass

    def get_status(self, execution_id: str) -> ExecutionRecord:
        with self._lock:
            rec = self._records.get(execution_id)
        if rec is None:
            raise KeyError(f"Execution '{execution_id}' not found.")
        return rec

    def list_running(self) -> list[dict[str, Any]]:
        with self._lock:
            return [
                rec.to_dict()
                for rec in self._records.values()
                if rec.state
                in {
                    ExecutionState.PENDING,
                    ExecutionState.RUNNING,
                    ExecutionState.PAUSED,
                    ExecutionState.PENDING_FORM,
                }
            ]

    def list_history(self, flow_id: str | None = None, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            items = [rec.to_dict() for rec in self._records.values() if not flow_id or rec.flow_id == flow_id]
        items.sort(key=lambda r: float(r.get("started_at") or 0.0), reverse=True)
        return items[: max(1, min(int(limit), 200))]

    def submit_form(self, execution_id: str, input_json: dict[str, Any]) -> dict[str, Any]:
        """Submit validated HITL form inputs to resume a ``pending_form`` execution."""
        with self._lock:
            rec = self._records.get(execution_id)
            channel = self._form_channels.get(execution_id)
        if rec is None or channel is None:
            raise KeyError(f"Execution '{execution_id}' not found.")
        validated = channel.submit(input_json)
        return {
            "execution_id": execution_id,
            "submitted": validated,
            "state": rec.state.value,
        }

    def control(self, execution_id: str, action: ControlAction) -> ExecutionRecord:
        with self._lock:
            rec = self._records.get(execution_id)
            gate = self._gates.get(execution_id)
            channel = self._form_channels.get(execution_id)
            if rec is None or gate is None:
                raise KeyError(f"Execution '{execution_id}' not found.")
            if rec.state in {ExecutionState.SUCCEEDED, ExecutionState.FAILED, ExecutionState.STOPPED}:
                return rec
            if action == ControlAction.PAUSE:
                gate.pause()
                self.pause_controller.pause(execution_id, reason="execution_control")
                rec.state = ExecutionState.PAUSED
            elif action == ControlAction.RESUME:
                gate.resume()
                self.pause_controller.resume(execution_id)
                rec.state = ExecutionState.RUNNING
            elif action == ControlAction.STOP:
                gate.stop()
                self.pause_controller.resume(execution_id)
                if channel is not None:
                    channel.cancel("Execution stopped by user request.")
                rec.state = ExecutionState.STOPPED
                rec.finished_at = time.time()
        return rec


def pack_standalone_bundle(
    flow_dir: Path | str,
    output_dir: Path | str,
    catalog: AtomicCatalog | None = None,
) -> dict[str, Any]:
    """Package a single local flow into a self-contained runnable bundle with HTTP server entrypoint."""
    src_dir = Path(flow_dir).resolve()
    out_dir = Path(output_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    active_catalog = catalog if catalog is not None else AtomicCatalogBuilder().build()
    builder = FlowBuilder(active_catalog)

    spec_file = src_dir / "flow.json"
    py_file = src_dir / "main.py"
    used_declarative = False
    if spec_file.is_file():
        raw_spec = spec_file.read_text(encoding="utf-8")
        try:
            parsed_spec = json.loads(raw_spec)
        except Exception:
            parsed_spec = {}
        if isinstance(parsed_spec, dict) and "id" in parsed_spec and parsed_spec.get("source") != "offline_designer":
            flow = FlowSpec.model_validate(parsed_spec)
            code = builder.build_python(flow)
            (out_dir / "flow.json").write_text(flow.model_dump_json(indent=2), encoding="utf-8")
            (out_dir / "main.py").write_text(code, encoding="utf-8")
            flow_id = flow.id
            flow_name = flow.name
            used_declarative = True

    if not used_declarative:
        if not py_file.is_file():
            raise FileNotFoundError(f"Neither valid FlowSpec flow.json nor main.py found in {src_dir}")
        import shutil

        code = py_file.read_text(encoding="utf-8")
        (out_dir / "main.py").write_text(code, encoding="utf-8")
        flow_id = src_dir.name
        flow_name = src_dir.name
        for extra_name in ("project_meta.json", "processes.json", "atomic_map.json", "elements.json"):
            extra_src = src_dir / extra_name
            if extra_src.is_file():
                shutil.copy2(extra_src, out_dir / extra_name)
                if extra_name == "project_meta.json":
                    try:
                        pmeta = json.loads(extra_src.read_text(encoding="utf-8"))
                        flow_id = str(pmeta.get("flow_id") or flow_id)
                        flow_name = str(pmeta.get("name") or flow_name)
                    except Exception:
                        pass
        mod_src = src_dir / "modules"
        if mod_src.is_dir():
            mod_dst = out_dir / "modules"
            if mod_dst.exists():
                shutil.rmtree(mod_dst)
            shutil.copytree(mod_src, mod_dst)

    meta = {"id": flow_id, "name": flow_name, "kind": "python", "bundled_at": time.time()}
    (out_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    # Detect third-party imports if scanner is available
    detected_deps: list[str] = []
    try:
        from astronverse.scheduler.utils.dependency_scanner import scan_dependencies

        scan = scan_dependencies(source_code=code)
        detected_deps = sorted(scan.get("third_party_packages", []))
    except Exception:
        pass
    (out_dir / "requirements.txt").write_text(
        "\n".join(detected_deps) + ("\n" if detected_deps else ""), encoding="utf-8"
    )

    launcher_code = (
        '"""Standalone HTTP server & CLI entrypoint for bundled AstronRPA flow."""\n\n'
        "from pathlib import Path\n"
        "import uvicorn\n"
        "from astronverse.runner.api import create_standalone_app\n\n"
        'if __name__ == "__main__":\n'
        "    bundle_root = Path(__file__).resolve().parent\n"
        "    app = create_standalone_app(workspace_dir=bundle_root.parent)\n"
        '    uvicorn.run(app, host="127.0.0.1", port=18080, workers=1)\n'
    )
    (out_dir / "serve.py").write_text(launcher_code, encoding="utf-8")
    return {
        "bundle_dir": str(out_dir),
        "flow_id": flow_id,
        "files": sorted(p.name for p in out_dir.iterdir() if p.is_file()),
        "requirements": detected_deps,
    }
