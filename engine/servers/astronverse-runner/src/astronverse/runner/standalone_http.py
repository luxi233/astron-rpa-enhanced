"""Self-contained zero-dependency local HTTP microservice for exported AstronRPA EXEs.

Exposes 5 enterprise endpoints for invoking and controlling an exported standalone
flow bundle over HTTP (no FastAPI/uvicorn required inside minimal portable bundles):
- ``POST /script/run`` (supports ``initparam``, ``mutirun``, ``waitfinish``, ``retparam``, ``callbackurl``)
- ``POST /file/upload`` (``multipart/form-data`` or base64 JSON, ``exist_action``: error|overwrite|rename)
- ``POST /file/delete``
- ``POST /script/status``
- ``POST /script/set`` (stop / pause / resume)
- ``GET /`` & ``GET /api_document.html`` (built-in interactive Chinese API reference)
"""

from __future__ import annotations

import base64
import datetime
import email.parser
import email.policy
import html
import importlib.util
import json
import os
import queue
import runpy
import secrets
import shutil
import sys
import tempfile
import threading
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any


def _now_str() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _normalize_init_params(raw: Any) -> dict[str, Any]:
    """Accept either a dict or a list of single/multi-key dicts."""
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, list):
        merged: dict[str, Any] = {}
        for item in raw:
            if isinstance(item, dict):
                merged.update(item)
        return merged
    return {}


def _safe_filename(name: str) -> str:
    cleaned = Path(name).name.replace("\x00", "").strip()
    if not cleaned or cleaned in {".", ".."}:
        raise ValueError("Invalid filename")
    return cleaned


def _safe_json_value(val: Any) -> Any:
    if val is None or isinstance(val, (bool, int, float, str)):
        return val
    if isinstance(val, (list, tuple)):
        return [_safe_json_value(v) for v in val]
    if isinstance(val, dict):
        return {str(k): _safe_json_value(v) for k, v in val.items()}
    return str(val)


@dataclass
class StandaloneRunRecord:
    identify: str
    app_name: str
    init_params: dict[str, Any] = field(default_factory=dict)
    ret_param_names: list[str] = field(default_factory=list)
    multi_run: bool = False
    queue_mode: bool = False
    timeout_seconds: float | None = None
    callback_url: str = ""
    status_code: int = 0  # 0=running, 1=success, 2=failed, 3=stopped, 4=paused, 5=queued
    run_result: str = "运行中"
    error: str = ""
    runtime: str = field(default_factory=_now_str)
    endtime: str = ""
    extracted_params: dict[str, Any] = field(default_factory=dict)
    current_step: str = ""
    step_index: int = 0
    total_steps: int = 0
    logs: list[dict[str, Any]] = field(default_factory=list)
    done_event: threading.Event = field(default_factory=threading.Event)
    pause_event: threading.Event = field(default_factory=lambda: _set_event())
    stop_event: threading.Event = field(default_factory=threading.Event)

    def append_log(self, level: str, msg: str, step: str | None = None, atomic: str | None = None) -> None:
        self.logs.append(
            {
                "time": _now_str(),
                "level": str(level or "INFO").upper(),
                "msg": str(msg or ""),
                "step": str(step or ""),
                "atomic": str(atomic or ""),
            }
        )
        if len(self.logs) > 500:
            del self.logs[: len(self.logs) - 500]

    def to_status_dict(self) -> dict[str, Any]:
        return {
            "identify": self.identify,
            "name": self.app_name,
            "status_code": self.status_code,
            "runresult": self.run_result,
            "runtime": self.runtime,
            "endtime": self.endtime,
            "error": self.error,
            "current_step": self.current_step,
            "step_index": self.step_index,
            "total_steps": self.total_steps,
            "trigger": "API接口触发",
        }


def _set_event() -> threading.Event:
    ev = threading.Event()
    ev.set()
    return ev


class StandaloneExecutionService:
    """Thread-safe execution & file upload controller for a single exported flow bundle."""

    def __init__(self, bundle_root: Path | str, app_name: str = "AstronFlow", token: str = "") -> None:
        self.bundle_root = Path(bundle_root).resolve()
        self.app_name = app_name
        self.token = token.strip()
        self.upload_dir = self.bundle_root / "upload_file"
        self.upload_dir.mkdir(parents=True, exist_ok=True)
        self._records: dict[str, StandaloneRunRecord] = {}
        self._lock = threading.Lock()
        self._fifo_queue: queue.Queue[StandaloneRunRecord] = queue.Queue()
        self._fifo_worker: threading.Thread | None = None

    def _ensure_fifo_worker(self) -> None:
        if self._fifo_worker is None or not self._fifo_worker.is_alive():
            self._fifo_worker = threading.Thread(
                target=self._fifo_loop,
                name="standalone-fifo-worker",
                daemon=True,
            )
            self._fifo_worker.start()

    def _fifo_loop(self) -> None:
        while True:
            rec = self._fifo_queue.get()
            try:
                if rec.stop_event.is_set():
                    rec.status_code = 3
                    rec.run_result = "已停止"
                    rec.endtime = _now_str()
                    rec.done_event.set()
                else:
                    rec.status_code = 0
                    rec.run_result = "运行中"
                    self._run_worker(rec)
            finally:
                self._fifo_queue.task_done()

    def check_token(self, provided: str | None) -> bool:
        if not self.token:
            return True
        return secrets.compare_digest(str(provided or "").strip(), self.token)

    def _has_running(self) -> bool:
        return any(r.status_code in {0, 4, 5} for r in self._records.values())

    def start_run(
        self,
        init_params: Any = None,
        multi_run: bool = False,
        wait_finish: bool = False,
        ret_params: list[str] | None = None,
        callback_url: str = "",
        timeout_seconds: float | None = None,
        queue_mode: bool = False,
    ) -> dict[str, Any]:
        resolved_timeout: float | None = None
        if timeout_seconds is not None and str(timeout_seconds).strip() != "":
            try:
                val = float(timeout_seconds)
                if val > 0:
                    resolved_timeout = val
            except (TypeError, ValueError):
                resolved_timeout = None

        with self._lock:
            if not multi_run and not queue_mode and self._has_running():
                return {
                    "code": 10002,
                    "result": False,
                    "msg": "已有实例正在运行，如需并发请设置 mutirun=true 或开启 queuemodle=true 排队执行",
                }
            identify = secrets.token_urlsafe(6).replace("-", "A").replace("_", "B")[:8]
            rec = StandaloneRunRecord(
                identify=identify,
                app_name=self.app_name,
                init_params=_normalize_init_params(init_params),
                ret_param_names=[str(x) for x in (ret_params or []) if str(x).strip()],
                multi_run=bool(multi_run),
                queue_mode=bool(queue_mode),
                timeout_seconds=resolved_timeout,
                callback_url=str(callback_url or "").strip(),
                status_code=5 if queue_mode else 0,
                run_result="排队中" if queue_mode else "运行中",
            )
            self._records[identify] = rec

        if queue_mode:
            self._ensure_fifo_worker()
            self._fifo_queue.put(rec)
        else:
            worker = threading.Thread(target=self._run_worker, args=(rec,), name=f"standalone-{identify}", daemon=True)
            worker.start()

        if wait_finish:
            wait_limit = resolved_timeout
            finished = rec.done_event.wait(timeout=wait_limit)
            if not finished:
                rec.stop_event.set()
                rec.pause_event.set()
                return {
                    "code": 10004,
                    "result": False,
                    "identify": identify,
                    "msg": "等待流程执行超时",
                    "data": rec.to_status_dict(),
                }
            resp: dict[str, Any] = {
                "code": 0 if rec.status_code == 1 else 10001,
                "result": rec.status_code == 1,
                "identify": identify,
                "msg": rec.run_result,
                "data": rec.to_status_dict(),
            }
            if rec.ret_param_names:
                resp["retparam"] = {"result": rec.status_code == 1, "retparam": rec.extracted_params}
            return resp

        return {
            "code": 0,
            "result": True,
            "identify": identify,
            "queued": bool(queue_mode),
            "msg": "已入队等待执行" if queue_mode else "成功",
        }

    def _run_worker(self, rec: StandaloneRunRecord) -> None:
        main_py = self.bundle_root / "main.py"
        main_pyc = self.bundle_root / "main.pyc"
        temp_profile: str | None = None
        prev_env: dict[str, str | None] = {}
        watchdog: threading.Timer | None = None
        timed_out = threading.Event()
        if rec.timeout_seconds and rec.timeout_seconds > 0:
            def _on_timeout() -> None:
                timed_out.set()
                rec.stop_event.set()
                rec.pause_event.set()

            watchdog = threading.Timer(rec.timeout_seconds, _on_timeout)
            watchdog.daemon = True
            watchdog.start()
        try:
            if not main_py.is_file() and not main_pyc.is_file():
                raise FileNotFoundError(f"未找到流程入口文件: {main_py}")

            rec.append_log("INFO", f"正在启动应用「{self.app_name}」(运行标识: {rec.identify})")

            if str(self.bundle_root) not in sys.path:
                sys.path.insert(0, str(self.bundle_root))
            mod_dir = self.bundle_root / "modules"
            if mod_dir.is_dir() and str(mod_dir) not in sys.path:
                sys.path.insert(0, str(mod_dir))

            env_updates = {
                "ASTRON_FLOW_BUNDLE_DIR": str(self.bundle_root),
                "ASTRON_INIT_PARAMS": json.dumps(rec.init_params, ensure_ascii=False),
                "ASTRON_RUN_IDENTIFY": rec.identify,
            }
            if rec.multi_run:
                temp_profile = tempfile.mkdtemp(prefix=f"astron_browser_{rec.identify}_")
                env_updates["ASTRON_BROWSER_USER_DATA_DIR"] = temp_profile

            for k, v in env_updates.items():
                prev_env[k] = os.environ.get(k)
                os.environ[k] = v

            def _log_hook(level: str, msg: str, step: str | None = None, atomic: str | None = None) -> None:
                rec.append_log(level, msg, step=step, atomic=atomic)

            def _step_hook(step_id: str, step_title: str, idx: int = 0, total: int = 0) -> None:
                rec.current_step = str(step_title or step_id)
                if idx > 0:
                    rec.step_index = int(idx)
                if total > 0:
                    rec.total_steps = int(total)

            init_globals = dict(rec.init_params)
            init_globals["_astron_stop_event"] = rec.stop_event
            init_globals["_astron_pause_event"] = rec.pause_event
            init_globals["_astron_init_params"] = dict(rec.init_params)
            init_globals["_astron_log_hook"] = _log_hook

            if main_py.is_file():
                ns = runpy.run_path(str(main_py), init_globals=init_globals, run_name="__astron_bundle__")
                fn = ns.get("run_flow") or ns.get("main")
            else:
                spec = importlib.util.spec_from_file_location("__astron_bundle__", str(main_pyc))
                if spec is None or spec.loader is None:
                    raise RuntimeError("无法加载编译后的 main.pyc")
                mod = importlib.util.module_from_spec(spec)
                for k, v in init_globals.items():
                    setattr(mod, k, v)
                spec.loader.exec_module(mod)
                ns = vars(mod)
                fn = getattr(mod, "run_flow", None) or getattr(mod, "main", None)

            ret_val = None
            if callable(fn):
                try:
                    ret_val = fn(rec.init_params, step_hook=_step_hook)
                except TypeError:
                    try:
                        ret_val = fn(rec.init_params)
                    except TypeError:
                        ret_val = fn()

            if timed_out.is_set():
                rec.status_code = 3
                rec.run_result = "执行超时自动停止"
                rec.error = f"Execution exceeded timeout ({rec.timeout_seconds}s)"
                rec.append_log("ERROR", rec.error)
            elif rec.stop_event.is_set():
                rec.status_code = 3
                rec.run_result = "已停止"
                rec.append_log("WARN", "流程已停止")
            else:
                rec.status_code = 1
                rec.run_result = "成功"
                if isinstance(ret_val, dict) and isinstance(ret_val.get("executed_steps"), list):
                    cnt = len(ret_val["executed_steps"])
                    rec.append_log("SUCCESS", f"运行成功（已执行 {cnt} 个步骤）")
                else:
                    rec.append_log("SUCCESS", "运行成功")

            # Extract requested retparam keys from return dict or module globals
            merged_scope: dict[str, Any] = dict(ns)
            if isinstance(ret_val, dict):
                merged_scope.update(ret_val)
            merged_scope.setdefault("_run_result", True if rec.status_code == 1 else False)
            if ret_val is not None:
                merged_scope.setdefault("result", ret_val)
            for key in rec.ret_param_names:
                rec.extracted_params[key] = _safe_json_value(merged_scope.get(key))
        except Exception as exc:
            rec.status_code = 2
            rec.run_result = "失败"
            rec.error = str(exc)
            rec.append_log("ERROR", f"执行异常: {exc}")
        finally:
            if watchdog is not None:
                watchdog.cancel()
            rec.endtime = _now_str()
            for k, old_v in prev_env.items():
                if old_v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = old_v
            if temp_profile:
                shutil.rmtree(temp_profile, ignore_errors=True)
            rec.done_event.set()
            if rec.callback_url:
                self._post_callback(rec)

    def _post_callback(self, rec: StandaloneRunRecord) -> None:
        payload = {
            "code": 0 if rec.status_code == 1 else 10001,
            "result": rec.status_code == 1,
            "identify": rec.identify,
            "msg": rec.run_result,
            "data": rec.to_status_dict(),
            "retparam": rec.extracted_params,
        }
        try:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            req = urllib.request.Request(
                rec.callback_url,
                data=body,
                headers={"Content-Type": "application/json; charset=utf-8"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10):
                pass
        except Exception:
            pass

    def get_app_info(self) -> dict[str, Any]:
        meta: dict[str, Any] = {}
        for mf in ("project_meta.json", "meta.json"):
            p = self.bundle_root / mf
            if p.is_file():
                try:
                    data = json.loads(p.read_text(encoding="utf-8"))
                    if isinstance(data, dict):
                        meta.update(data)
                except Exception:
                    pass
        step_count = 0
        procs_file = self.bundle_root / "processes.json"
        if procs_file.is_file():
            try:
                procs = json.loads(procs_file.read_text(encoding="utf-8"))
                if isinstance(procs, list):
                    for pr in procs:
                        step_count += sum(
                            1 for n in (pr.get("nodes") or []) if isinstance(n, dict) and not n.get("disabled")
                        )
            except Exception:
                pass
        flow_file = self.bundle_root / "flow.json"
        params: list[dict[str, Any]] = []
        for p in meta.get("params") or []:
            if isinstance(p, dict):
                name = str(p.get("varName") or p.get("name") or "").strip()
                if name:
                    params.append(
                        {
                            "name": name,
                            "type": str(p.get("varType") or p.get("type") or "Str"),
                            "default": p.get("varValue", p.get("defaultValue", "")),
                            "desc": str(p.get("varDescribe") or p.get("description") or ""),
                        }
                    )
        if not params and flow_file.is_file():
            try:
                fdata = json.loads(flow_file.read_text(encoding="utf-8"))
                step_count = step_count or len(fdata.get("steps") or [])
                for v in fdata.get("variables") or []:
                    if isinstance(v, dict) and v.get("name"):
                        params.append(
                            {
                                "name": str(v["name"]),
                                "type": str(v.get("type") or "str"),
                                "default": v.get("default", ""),
                                "desc": str(v.get("description") or ""),
                            }
                        )
            except Exception:
                pass
        return {
            "app_name": self.app_name,
            "flow_id": str(meta.get("flow_id") or meta.get("id") or ""),
            "description": str(meta.get("description") or ""),
            "step_count": step_count,
            "params": params,
            "runs": self.list_runs(),
        }

    def list_runs(self) -> list[dict[str, Any]]:
        with self._lock:
            recs = list(self._records.values())
        return [r.to_status_dict() for r in reversed(recs[-20:])]

    def get_logs(self, identify: str = "") -> dict[str, Any]:
        with self._lock:
            rec = self._records.get(identify) if identify else (list(self._records.values())[-1] if self._records else None)
            runs = [r.to_status_dict() for r in reversed(list(self._records.values())[-20:])]
        if rec is None:
            return {"code": 0, "result": True, "active": None, "logs": [], "runs": runs}
        return {
            "code": 0,
            "result": True,
            "active": rec.to_status_dict(),
            "logs": list(rec.logs),
            "runs": runs,
        }

    def get_status(self, identify: str) -> dict[str, Any]:
        rec = self._records.get(identify)
        if rec is None:
            return {"code": 10003, "result": False, "msg": f"未找到运行标识: {identify}"}
        resp: dict[str, Any] = {
            "code": 0,
            "result": True,
            "msg": "获取成功",
            "data": rec.to_status_dict(),
        }
        if rec.ret_param_names:
            resp["retparam"] = rec.extracted_params
        return resp

    def set_status(self, identify: str, action: str) -> dict[str, Any]:
        rec = self._records.get(identify)
        if rec is None:
            return {"code": 10003, "result": False, "msg": f"未找到运行标识: {identify}"}
        act = str(action or "").strip().lower()
        if act in {"stop", "0", "kill"}:
            rec.stop_event.set()
            rec.pause_event.set()
            if rec.status_code in {0, 4}:
                rec.status_code = 3
                rec.run_result = "已停止"
            return {"code": 0, "result": True, "msg": "已发送停止信号", "data": rec.to_status_dict()}
        if act in {"pause", "1"}:
            rec.pause_event.clear()
            if rec.status_code == 0:
                rec.status_code = 4
                rec.run_result = "已暂停"
            return {"code": 0, "result": True, "msg": "已暂停", "data": rec.to_status_dict()}
        if act in {"resume", "continue", "2"}:
            rec.pause_event.set()
            if rec.status_code == 4:
                rec.status_code = 0
                rec.run_result = "运行中"
            return {"code": 0, "result": True, "msg": "已恢复运行", "data": rec.to_status_dict()}
        return {"code": 10005, "result": False, "msg": f"不支持的控制动作: {action}"}

    def save_uploaded_file(self, filename: str, content: bytes, exist_action: str = "rename") -> dict[str, Any]:
        safe_name = _safe_filename(filename)
        action = str(exist_action or "rename").strip().lower()
        if action not in {"error", "overwrite", "rename"}:
            action = "rename"

        target = self.upload_dir / safe_name
        if target.exists():
            if action == "error":
                return {"code": 10011, "result": False, "msg": f"同名文件已存在: {safe_name}"}
            if action == "rename":
                stem = target.stem
                suffix = target.suffix
                idx = 1
                while target.exists():
                    target = self.upload_dir / f"{stem} ({idx}){suffix}"
                    idx += 1

        target.write_bytes(content)
        return {
            "code": 0,
            "result": True,
            "msg": "上传成功",
            "data": {
                "filename": target.name,
                "path": str(target.resolve()),
                "size": len(content),
            },
        }

    def delete_uploaded_file(self, filename_or_path: str) -> dict[str, Any]:
        safe_name = _safe_filename(filename_or_path)
        target = (self.upload_dir / safe_name).resolve()
        if self.upload_dir.resolve() not in target.parents:
            return {"code": 10012, "result": False, "msg": "非法文件路径"}
        if not target.is_file():
            return {"code": 10013, "result": False, "msg": f"文件不存在: {safe_name}"}
        target.unlink()
        return {"code": 0, "result": True, "msg": "删除成功", "data": {"filename": safe_name}}


def render_standalone_api_doc_html(app_name: str, default_port: int) -> str:
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <title>{app_name} — 星辰 RPA 独立 EXE 本地 API 文档</title>
  <style>
    body {{ font-family: -apple-system, BlinkMacSystemFont, "Microsoft YaHei", sans-serif; max-width: 980px; margin: 32px auto; padding: 0 20px; color: #1f2937; line-height: 1.65; background: #f8fafc; }}
    h1 {{ color: #165dff; border-bottom: 2px solid #e5e7eb; padding-bottom: 10px; }}
    h2 {{ margin-top: 8px; color: #111827; font-size: 18px; }}
    code {{ background: #eef2ff; padding: 2px 6px; border-radius: 4px; font-family: Consolas, monospace; }}
    pre {{ background: #0f172a; color: #e2e8f0; padding: 14px 16px; border-radius: 8px; overflow-x: auto; position: relative; margin: 8px 0 0; }}
    pre code {{ background: transparent; padding: 0; color: inherit; }}
    .card {{ border: 1px solid #e5e7eb; border-radius: 10px; padding: 16px 20px; margin: 16px 0; background: #fff; box-shadow: 0 1px 2px rgba(15,23,42,.04); }}
    .lang-tabs {{ display: flex; flex-wrap: wrap; gap: 6px; margin-top: 10px; align-items: center; }}
    .lang-tab {{ border: 1px solid #cbd5e1; background: #f8fafc; color: #334155; padding: 4px 10px; border-radius: 6px; cursor: pointer; font-size: 12px; }}
    .lang-tab.active {{ background: #165dff; color: #fff; border-color: #165dff; }}
    .copy-btn {{ margin-left: auto; border: 1px solid #165dff; background: #fff; color: #165dff; padding: 4px 10px; border-radius: 6px; cursor: pointer; font-size: 12px; }}
    .code-panel {{ display: none; }}
    .code-panel.active {{ display: block; }}
  </style>
</head>
<body>
  <h1>{app_name} — 星辰 RPA 独立 EXE 接口文档</h1>
  <p>Base URL：<code>http://127.0.0.1:{default_port}</code>（启用 <code>--token</code> 时请在请求体 <code>token</code> 或 Header <code>X-Astron-Token</code> 中传入）</p>

  <div class="card" data-endpoint="run">
    <h2>1. 执行应用：<code>POST /script/run</code></h2>
    <p>参数：<code>initparam</code>（注参）、<code>mutirun</code>（多开隔离浏览器）、<code>queuemodle</code>（FIFO 串行排队）、<code>timeout</code>（超时秒数自动停止）、<code>waitfinish</code>（同步等待）、<code>retparam</code>（回传变量名列表）、<code>callbackurl</code>（完成回调 URL）。</p>
  </div>
  <div class="card" data-endpoint="upload">
    <h2>2. 上传文件：<code>POST /file/upload</code></h2>
    <p>支持 <code>multipart/form-data</code>（字段 <code>file</code>、<code>exist_action=error|overwrite|rename</code>、<code>token</code>），返回可直接传给 <code>initparam</code> 的绝对路径。</p>
  </div>
  <div class="card" data-endpoint="delete">
    <h2>3. 删除上传文件：<code>POST /file/delete</code></h2>
    <p>JSON 请求体：<code>{{"filename": "data.xlsx"}}</code></p>
  </div>
  <div class="card" data-endpoint="status">
    <h2>4. 查询执行状态：<code>POST /script/status</code></h2>
    <p>JSON 请求体：<code>{{"identify": "运行标识"}}</code>（status_code: 0=运行中, 1=成功, 2=失败, 3=已停止, 4=已暂停, 5=排队中）</p>
  </div>
  <div class="card" data-endpoint="set">
    <h2>5. 控制执行状态：<code>POST /script/set</code></h2>
    <p>JSON 请求体：<code>{{"identify": "运行标识", "action": "stop|pause|resume"}}</code></p>
  </div>

  <script>
  (function() {{
    const BASE = "http://127.0.0.1:{default_port}";
    const LANGS = [["curl","cURL"],["python","Python"],["javascript","JavaScript"],["java","Java"],["csharp","C#"],["php","PHP"],["go","Go"]];
    const SPECS = {{
      run: {{ path: "/script/run", json: {{ initparam: [{{ input_file: "C:\\\\data.xlsx" }}], queuemodle: true, timeout: 120, waitfinish: true, retparam: ["_run_result"], token: "YOUR_TOKEN" }} }},
      upload: {{ path: "/file/upload", multipart: true, fields: {{ exist_action: "rename", token: "YOUR_TOKEN" }} }},
      delete: {{ path: "/file/delete", json: {{ filename: "data.xlsx", token: "YOUR_TOKEN" }} }},
      status: {{ path: "/script/status", json: {{ identify: "RUN_ID", token: "YOUR_TOKEN" }} }},
      set: {{ path: "/script/set", json: {{ identify: "RUN_ID", action: "stop", token: "YOUR_TOKEN" }} }}
    }};
    function genJson(spec) {{
      const u = BASE + spec.path;
      const p = JSON.stringify(spec.json, null, 2);
      const c = JSON.stringify(spec.json);
      const esc = c.replace(/\\\\/g, "\\\\\\\\").replace(/"/g, '\\\\"');
      return {{
        curl: `curl -X POST "${{u}}" \\\\\\n  -H "Content-Type: application/json" \\\\\\n  -d '${{p}}'`,
        python: `import requests\\nresp = requests.post("${{u}}", json=${{p}}, timeout=120)\\nprint(resp.json())`,
        javascript: `const res = await fetch("${{u}}", {{\\n  method: "POST",\\n  headers: {{ "Content-Type": "application/json" }},\\n  body: JSON.stringify(${{p}})\\n}});\\nconsole.log(await res.json());`,
        java: `var req = java.net.http.HttpRequest.newBuilder(java.net.URI.create("${{u}}"))\\n  .header("Content-Type", "application/json")\\n  .POST(java.net.http.HttpRequest.BodyPublishers.ofString("${{esc}}")).build();\\nvar res = java.net.http.HttpClient.newHttpClient().send(req, java.net.http.HttpResponse.BodyHandlers.ofString());\\nSystem.out.println(res.body());`,
        csharp: `using var client = new System.Net.Http.HttpClient();\\nvar content = new System.Net.Http.StringContent(@"${{p.replace(/"/g, '""')}}", System.Text.Encoding.UTF8, "application/json");\\nvar res = await client.PostAsync("${{u}}", content);\\nConsole.WriteLine(await res.Content.ReadAsStringAsync());`,
        php: `<?php\\n$ch = curl_init("${{u}}");\\ncurl_setopt_array($ch, [CURLOPT_POST => true, CURLOPT_HTTPHEADER => ["Content-Type: application/json"], CURLOPT_POSTFIELDS => '${{c}}', CURLOPT_RETURNTRANSFER => true]);\\necho curl_exec($ch);`,
        go: `body := []byte(${{JSON.stringify(c)}})\\nresp, _ := http.Post("${{u}}", "application/json", bytes.NewReader(body))\\ndefer resp.Body.Close()`
      }};
    }}
    function genMultipart(spec) {{
      const u = BASE + spec.path;
      return {{
        curl: `curl -X POST "${{u}}" -F "file=@data.xlsx" -F "exist_action=rename" -F "token=YOUR_TOKEN"`,
        python: `import requests\\nwith open("data.xlsx", "rb") as f:\\n    r = requests.post("${{u}}", files={{"file": f}}, data={{"exist_action": "rename", "token": "YOUR_TOKEN"}})\\nprint(r.json())`,
        javascript: `const fd = new FormData();\\nfd.append("file", fileBlob, "data.xlsx");\\nfd.append("exist_action", "rename");\\nfd.append("token", "YOUR_TOKEN");\\nconst res = await fetch("${{u}}", {{ method: "POST", body: fd }});`,
        java: `// OkHttp multipart upload to ${{u}} with file=data.xlsx, exist_action=rename`,
        csharp: `using var form = new System.Net.Http.MultipartFormDataContent();\\nform.Add(new System.Net.Http.StreamContent(File.OpenRead("data.xlsx")), "file", "data.xlsx");`,
        php: `<?php\\n$ch = curl_init("${{u}}");\\ncurl_setopt_array($ch, [CURLOPT_POST => true, CURLOPT_POSTFIELDS => ["file" => new CURLFile("data.xlsx"), "exist_action" => "rename"], CURLOPT_RETURNTRANSFER => true]);\\necho curl_exec($ch);`,
        go: `// mime/multipart POST to ${{u}} with form file field "file"`
      }};
    }}
    document.querySelectorAll(".card[data-endpoint]").forEach((card) => {{
      const spec = SPECS[card.dataset.endpoint];
      if (!spec) return;
      const snippets = spec.multipart ? genMultipart(spec) : genJson(spec);
      const bar = document.createElement("div");
      bar.className = "lang-tabs";
      const copyBtn = document.createElement("button");
      copyBtn.className = "copy-btn";
      copyBtn.textContent = "复制代码";
      let activeLang = "curl";
      LANGS.forEach(([key, label], i) => {{
        const btn = document.createElement("button");
        btn.className = "lang-tab" + (i === 0 ? " active" : "");
        btn.textContent = label;
        btn.onclick = () => {{
          activeLang = key;
          bar.querySelectorAll(".lang-tab").forEach((b) => b.classList.toggle("active", b === btn));
          card.querySelectorAll(".code-panel").forEach((p) => p.classList.toggle("active", p.dataset.lang === key));
        }};
        bar.appendChild(btn);
      }});
      copyBtn.onclick = () => {{
        navigator.clipboard && navigator.clipboard.writeText(snippets[activeLang] || "");
        copyBtn.textContent = "已复制";
        setTimeout(() => (copyBtn.textContent = "复制代码"), 1200);
      }};
      bar.appendChild(copyBtn);
      card.appendChild(bar);
      LANGS.forEach(([key], i) => {{
        const panel = document.createElement("div");
        panel.className = "code-panel" + (i === 0 ? " active" : "");
        panel.dataset.lang = key;
        const pre = document.createElement("pre");
        const code = document.createElement("code");
        code.textContent = snippets[key];
        pre.appendChild(code);
        panel.appendChild(pre);
        card.appendChild(panel);
      }});
    }});
  }})();
  </script>
</body>
</html>
"""


def _parse_multipart(content_type: str, body: bytes) -> tuple[dict[str, str], dict[str, tuple[str, bytes]]]:
    raw_msg = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8") + body
    msg = email.parser.BytesParser(policy=email.policy.default).parsebytes(raw_msg)
    fields: dict[str, str] = {}
    files: dict[str, tuple[str, bytes]] = {}
    if msg.is_multipart():
        for part in msg.iter_parts():
            name = part.get_param("name", header="content-disposition")
            if not name:
                continue
            filename = part.get_filename()
            payload = part.get_payload(decode=True) or b""
            if filename:
                files[str(name)] = (str(filename), payload)
            else:
                fields[str(name)] = payload.decode("utf-8", errors="replace")
    return fields, files


def render_standalone_runner_ui_html(app_name: str, default_port: int = 18080) -> str:
    """Render a clean ShadowBot-inspired desktop runner GUI for exported standalone EXEs."""
    safe_title = html.escape(app_name or "星辰RPA 独立应用")
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{safe_title}</title>
  <style>
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{
      font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'PingFang SC', 'Segoe UI', 'Microsoft YaHei', sans-serif;
      background: #f5f6f8; color: #1d2129; font-size: 13px; line-height: 1.5;
      height: 100vh; display: flex; flex-direction: column; overflow: hidden;
      font-variant-numeric: tabular-nums;
    }}
    header {{
      height: 52px; background: #ffffff; border-bottom: 1px solid #eceef2;
      display: flex; align-items: center; justify-content: space-between; padding: 0 20px; flex-shrink: 0;
    }}
    .brand {{ display: flex; align-items: center; gap: 10px; }}
    .logo {{
      width: 30px; height: 30px; border-radius: 8px; background: #fff1f0; color: #ef4b4b;
      display: flex; align-items: center; justify-content: center; font-weight: 700; font-size: 14px;
    }}
    .app-title {{ font-size: 15px; font-weight: 600; color: #1d2129; }}
    .badge {{
      font-size: 11px; padding: 2px 8px; border-radius: 999px;
      background: #f5f6f8; color: #646a73; border: 1px solid #eceef2;
    }}
    .header-actions {{ display: flex; align-items: center; gap: 8px; }}
    .link-btn {{
      height: 30px; padding: 0 12px; border-radius: 7px; border: 1px solid #eceef2;
      background: #ffffff; color: #4e5969; font-size: 12px; cursor: pointer; text-decoration: none;
      display: inline-flex; align-items: center; gap: 4px;
    }}
    .link-btn:hover {{ background: #f5f6f8; color: #1d2129; }}
    .link-btn.danger:hover {{ background: #fff1f0; color: #ef4b4b; border-color: rgba(239,75,75,0.3); }}
    main {{
      flex: 1; display: grid; grid-template-columns: 310px 1fr; gap: 14px; padding: 14px 18px; min-height: 0;
    }}
    .card {{
      background: #ffffff; border: 1px solid #eceef2; border-radius: 12px;
      box-shadow: 0 2px 12px -6px rgba(15, 23, 42, 0.05);
      display: flex; flex-direction: column; overflow: hidden; min-height: 0;
    }}
    .card-hd {{
      padding: 12px 16px; border-bottom: 1px solid #f1f3f6;
      display: flex; align-items: center; justify-content: space-between; font-weight: 600; font-size: 13px;
    }}
    .card-bd {{ flex: 1; padding: 14px 16px; overflow-y: auto; display: flex; flex-direction: column; gap: 12px; }}
    .field label {{ display: block; font-size: 12px; color: #4e5969; font-weight: 500; margin-bottom: 4px; }}
    .field input {{
      width: 100%; height: 34px; padding: 0 10px; border-radius: 7px;
      border: 1px solid #e6e8ee; background: #f7f8fa; color: #1d2129; font-size: 12.5px; outline: none;
    }}
    .field input:focus {{ background: #fff; border-color: #ef4b4b; box-shadow: 0 0 0 2px rgba(239,75,75,0.12); }}
    .ctrl-bar {{ display: flex; gap: 8px; padding: 12px 16px; border-top: 1px solid #f1f3f6; background: #fafbfc; }}
    .btn-primary {{
      flex: 1; height: 36px; border-radius: 8px; border: none; background: #ef4b4b; color: #fff;
      font-size: 13px; font-weight: 600; cursor: pointer; box-shadow: 0 3px 10px -2px rgba(239,75,75,0.35);
    }}
    .btn-primary:hover {{ background: #f46464; }}
    .btn-primary:disabled {{ opacity: 0.55; cursor: not-allowed; }}
    .btn-sub {{
      height: 36px; padding: 0 14px; border-radius: 8px; border: 1px solid #e6e8ee;
      background: #ffffff; color: #1d2129; font-size: 12.5px; font-weight: 500; cursor: pointer;
    }}
    .btn-sub:hover {{ background: #f5f6f8; }}
    .btn-stop {{ border-color: rgba(239,75,75,0.32); color: #ef4b4b; }}
    .status-strip {{
      padding: 12px 16px; background: #fafbfc; border-bottom: 1px solid #f1f3f6;
      display: flex; align-items: center; justify-content: space-between; gap: 12px;
    }}
    .dot {{ width: 9px; height: 9px; border-radius: 50%; background: #9ca3af; display: inline-block; margin-right: 6px; }}
    .dot.running {{ background: #10b981; box-shadow: 0 0 0 3px rgba(16,185,129,0.2); }}
    .dot.paused {{ background: #f59e0b; }}
    .dot.failed {{ background: #ef4b4b; }}
    .dot.success {{ background: #10b981; }}
    .prog-track {{ height: 4px; background: #eef0f4; border-radius: 999px; overflow: hidden; margin-top: 6px; }}
    .prog-fill {{ height: 100%; width: 0%; background: linear-gradient(90deg, #ef4b4b, #f97316); transition: width 0.25s ease; }}
    .log-list {{
      flex: 1; overflow-y: auto; padding: 10px 14px; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      font-size: 12px; display: flex; flex-direction: column; gap: 6px; background: #ffffff;
    }}
    .log-row {{ display: flex; gap: 8px; padding: 5px 8px; border-radius: 6px; background: #f8f9fb; align-items: flex-start; }}
    .log-row.ERROR {{ background: #fff1f0; color: #cf1322; }}
    .log-row.SUCCESS {{ background: #ecfdf5; color: #047857; }}
    .log-row.WARN {{ background: #fffbeb; color: #b45309; }}
    .log-time {{ color: #9aa1ae; flex-shrink: 0; font-size: 11px; }}
    .empty {{ flex: 1; display: flex; align-items: center; justify-content: center; color: #9aa1ae; font-size: 12.5px; }}
    .run-hist {{ border-top: 1px solid #f1f3f6; padding: 10px 14px; max-height: 120px; overflow-y: auto; background: #fafbfc; }}
    .hist-item {{ display: flex; justify-content: space-between; font-size: 11.5px; padding: 3px 6px; border-radius: 5px; cursor: pointer; }}
    .hist-item:hover {{ background: #eef0f4; }}
  </style>
</head>
<body>
  <header>
    <div class="brand">
      <div class="logo">星</div>
      <div>
        <div class="app-title" id="app-title">{safe_title}</div>
      </div>
      <span class="badge" id="step-badge">加载中...</span>
      <span class="badge">端口 {int(default_port)}</span>
    </div>
    <div class="header-actions">
      <a class="link-btn" href="/api_document.html" target="_blank">API 接口文档</a>
      <button class="link-btn danger" onclick="shutdownApp()">退出应用</button>
    </div>
  </header>

  <main>
    <section class="card">
      <div class="card-hd">
        <span>运行配置</span>
        <span style="font-size:11px;font-weight:400;color:#86909c;" id="flow-id-label"></span>
      </div>
      <div class="card-bd" id="params-container">
        <div class="empty">当前流程无需外部输入参数，点击下方按钮即可运行。</div>
      </div>
      <div class="ctrl-bar">
        <button id="btn-run" class="btn-primary" onclick="startRun()">▶ 开始运行</button>
        <button id="btn-pause" class="btn-sub" style="display:none;" onclick="togglePause()">⏸ 暂停</button>
        <button id="btn-stop" class="btn-sub btn-stop" style="display:none;" onclick="stopRun()">⏹ 停止</button>
      </div>
    </section>

    <section class="card">
      <div class="status-strip">
        <div style="flex:1;min-width:0;">
          <div style="display:flex;align-items:center;justify-content:space-between;">
            <div>
              <span id="status-dot" class="dot"></span>
              <strong id="status-text">就绪</strong>
              <span id="step-text" style="color:#646a73;margin-left:8px;font-size:12px;"></span>
            </div>
            <span id="progress-label" style="font-size:11.5px;color:#86909c;"></span>
          </div>
          <div class="prog-track"><div id="prog-fill" class="prog-fill"></div></div>
        </div>
      </div>
      <div id="log-list" class="log-list">
        <div class="empty">等待执行，运行日志将实时显示在此处...</div>
      </div>
      <div class="run-hist" id="run-hist" style="display:none;"></div>
    </section>
  </main>

  <script>
    let currentIdentify = '';
    let currentStatus = -1;
    let paramDefs = [];

    async function loadAppInfo() {{
      try {{
        const res = await fetch('/app/info');
        const info = await res.json();
        document.getElementById('app-title').textContent = info.app_name || '{safe_title}';
        document.title = info.app_name || '{safe_title}';
        document.getElementById('step-badge').textContent = (info.step_count || 0) + ' 个步骤';
        document.getElementById('flow-id-label').textContent = info.flow_id || '';
        paramDefs = info.params || [];
        const box = document.getElementById('params-container');
        if (paramDefs.length > 0) {{
          box.innerHTML = '';
          paramDefs.forEach(p => {{
            const div = document.createElement('div');
            div.className = 'field';
            div.innerHTML = `<label>${{p.name}}${{p.desc ? ' · ' + p.desc : ''}}</label><input id="param_${{p.name}}" value="${{p.default ?? ''}}" placeholder="请输入 ${{p.name}}" />`;
            box.appendChild(div);
          }});
        }}
        if (info.runs && info.runs.length > 0 && !currentIdentify) {{
          currentIdentify = info.runs[0].identify;
        }}
      }} catch (e) {{}}
    }}

    async function startRun() {{
      const initparam = {{}};
      paramDefs.forEach(p => {{
        const el = document.getElementById('param_' + p.name);
        if (el) initparam[p.name] = el.value;
      }});
      const btn = document.getElementById('btn-run');
      btn.disabled = true;
      try {{
        const res = await fetch('/script/run', {{
          method: 'POST',
          headers: {{ 'Content-Type': 'application/json' }},
          body: JSON.stringify({{ initparam }})
        }});
        const data = await res.json();
        if (data.identify) {{
          currentIdentify = data.identify;
          await pollLogs();
        }} else if (data.msg) {{
          alert(data.msg);
        }}
      }} catch (e) {{
        alert('启动失败: ' + e);
      }} finally {{
        btn.disabled = false;
      }}
    }}

    async function togglePause() {{
      if (!currentIdentify) return;
      const action = currentStatus === 4 ? 'resume' : 'pause';
      await fetch('/script/set', {{
        method: 'POST',
        headers: {{ 'Content-Type': 'application/json' }},
        body: JSON.stringify({{ identify: currentIdentify, action }})
      }});
      await pollLogs();
    }}

    async function stopRun() {{
      if (!currentIdentify) return;
      await fetch('/script/set', {{
        method: 'POST',
        headers: {{ 'Content-Type': 'application/json' }},
        body: JSON.stringify({{ identify: currentIdentify, action: 'stop' }})
      }});
      await pollLogs();
    }}

    async function shutdownApp() {{
      try {{ await fetch('/system/shutdown', {{ method: 'POST', body: '{{}}' }}); }} catch (e) {{}}
      window.close();
    }}

    async function pollLogs() {{
      try {{
        const url = currentIdentify ? `/script/logs?identify=${{encodeURIComponent(currentIdentify)}}` : '/script/logs';
        const res = await fetch(url);
        const data = await res.json();
        const act = data.active;
        const dot = document.getElementById('status-dot');
        const stText = document.getElementById('status-text');
        const stepText = document.getElementById('step-text');
        const progLabel = document.getElementById('progress-label');
        const progFill = document.getElementById('prog-fill');
        const btnRun = document.getElementById('btn-run');
        const btnPause = document.getElementById('btn-pause');
        const btnStop = document.getElementById('btn-stop');

        if (act) {{
          currentIdentify = act.identify;
          currentStatus = act.status_code;
          const isRunning = act.status_code === 0 || act.status_code === 5;
          const isPaused = act.status_code === 4;
          dot.className = 'dot ' + (isRunning ? 'running' : isPaused ? 'paused' : act.status_code === 1 ? 'success' : 'failed');
          stText.textContent = act.runresult || '运行中';
          stepText.textContent = act.current_step ? ('当前步骤：' + act.current_step) : (act.error ? ('错误：' + act.error) : '');
          if (act.total_steps > 0) {{
            const pct = act.status_code === 1 ? 100 : Math.min(100, Math.round((act.step_index / act.total_steps) * 100));
            progFill.style.width = pct + '%';
            progLabel.textContent = `${{act.step_index}}/${{act.total_steps}} (${{pct}}%)`;
          }} else if (act.status_code === 1) {{
            progFill.style.width = '100%';
            progLabel.textContent = '100%';
          }}
          btnRun.style.display = (isRunning || isPaused) ? 'none' : 'inline-block';
          btnPause.style.display = (isRunning || isPaused) ? 'inline-block' : 'none';
          btnPause.textContent = isPaused ? '▶ 继续' : '⏸ 暂停';
          btnStop.style.display = (isRunning || isPaused) ? 'inline-block' : 'none';
        }}

        const logList = document.getElementById('log-list');
        if (data.logs && data.logs.length > 0) {{
          logList.innerHTML = data.logs.map(l =>
            `<div class="log-row ${{l.level}}"><span class="log-time">${{l.time.slice(11)}}</span><span><b>[${{l.level}}]</b> ${{l.msg.replace(/</g,'&lt;')}}</span></div>`
          ).join('');
          logList.scrollTop = logList.scrollHeight;
        }}

        const hist = document.getElementById('run-hist');
        if (data.runs && data.runs.length > 0) {{
          hist.style.display = 'block';
          hist.innerHTML = '<div style="font-size:11px;color:#86909c;margin-bottom:4px;">最近运行记录</div>' + data.runs.slice(0, 6).map(r =>
            `<div class="hist-item" onclick="currentIdentify='${{r.identify}}';pollLogs();"><span>${{r.runtime}} · #${{r.identify}}</span><span>${{r.runresult}}</span></div>`
          ).join('');
        }}
      }} catch (e) {{}}
    }}

    loadAppInfo().then(pollLogs);
    setInterval(pollLogs, 700);
  </script>
</body>
</html>
"""


def create_standalone_http_server(
    service: StandaloneExecutionService,
    host: str = "127.0.0.1",
    port: int = 18080,
) -> ThreadingHTTPServer:
    """Create a multi-threaded stdlib HTTP server backed by ``StandaloneExecutionService``."""
    doc_html = render_standalone_api_doc_html(service.app_name, port).encode("utf-8")
    ui_html = render_standalone_runner_ui_html(service.app_name, port).encode("utf-8")

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_json(self, payload: dict[str, Any], status: int = HTTPStatus.OK) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _header_token(self) -> str:
            auth = self.headers.get("Authorization", "")
            if auth.lower().startswith("bearer "):
                return auth[7:].strip()
            return self.headers.get("X-Astron-Token", "").strip()

        def _read_body(self) -> bytes:
            length = int(self.headers.get("Content-Length") or "0")
            return self.rfile.read(length) if length > 0 else b""

        def do_GET(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)
            if path in {"/", "/ui"}:
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(ui_html)))
                self.end_headers()
                self.wfile.write(ui_html)
                return
            if path in {"/api_document.html", "/docs"}:
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(doc_html)))
                self.end_headers()
                self.wfile.write(doc_html)
                return
            if path == "/app/info":
                self._send_json(service.get_app_info())
                return
            if path == "/script/logs":
                ident = (qs.get("identify") or [""])[0]
                self._send_json(service.get_logs(ident))
                return
            if path == "/health":
                self._send_json({"ok": True, "app": service.app_name})
                return
            self._send_json({"code": 404, "result": False, "msg": "Not Found"}, HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:
            path = self.path.split("?", 1)[0].rstrip("/")
            ctype = self.headers.get("Content-Type", "")
            raw_body = self._read_body()

            if path == "/file/upload":
                if "multipart/form-data" in ctype.lower():
                    fields, files = _parse_multipart(ctype, raw_body)
                    tok = fields.get("token") or self._header_token()
                    if not service.check_token(tok):
                        self._send_json({"code": 401, "result": False, "msg": "Token 验证失败"}, HTTPStatus.UNAUTHORIZED)
                        return
                    file_entry = files.get("file") or (next(iter(files.values())) if files else None)
                    if not file_entry:
                        self._send_json({"code": 400, "result": False, "msg": "缺少上传文件字段 file"}, HTTPStatus.BAD_REQUEST)
                        return
                    fname, fbytes = file_entry
                    res = service.save_uploaded_file(fname, fbytes, exist_action=fields.get("exist_action", "rename"))
                    self._send_json(res)
                    return
                try:
                    data = json.loads(raw_body.decode("utf-8") or "{}")
                except Exception:
                    self._send_json({"code": 400, "result": False, "msg": "无效 JSON"}, HTTPStatus.BAD_REQUEST)
                    return
                if not service.check_token(data.get("token") or self._header_token()):
                    self._send_json({"code": 401, "result": False, "msg": "Token 验证失败"}, HTTPStatus.UNAUTHORIZED)
                    return
                fname = str(data.get("filename") or "")
                b64 = str(data.get("content_b64") or "")
                if not fname:
                    self._send_json({"code": 400, "result": False, "msg": "filename 必填"}, HTTPStatus.BAD_REQUEST)
                    return
                res = service.save_uploaded_file(
                    fname,
                    base64.b64decode(b64) if b64 else b"",
                    exist_action=str(data.get("exist_action") or "rename"),
                )
                self._send_json(res)
                return

            try:
                data = json.loads(raw_body.decode("utf-8") or "{}")
            except Exception:
                self._send_json({"code": 400, "result": False, "msg": "无效 JSON 请求体"}, HTTPStatus.BAD_REQUEST)
                return

            if not service.check_token(data.get("token") or self._header_token()):
                self._send_json({"code": 401, "result": False, "msg": "Token 验证失败"}, HTTPStatus.UNAUTHORIZED)
                return

            if path in {"/script/run", "/api/v1/run"}:
                res = service.start_run(
                    init_params=data.get("initparam", data.get("init_params")),
                    multi_run=bool(data.get("mutirun", data.get("multi_run", False))),
                    wait_finish=bool(data.get("waitfinish", data.get("wait_finish", False))),
                    ret_params=data.get("retparam", data.get("ret_params")),
                    callback_url=str(data.get("callbackurl", data.get("callback_url", "")) or ""),
                    timeout_seconds=data.get("timeout", data.get("timeout_seconds")),
                    queue_mode=bool(data.get("queuemodle", data.get("queue_mode", False))),
                )
                self._send_json(res)
                return
            if path == "/file/delete":
                target = str(data.get("filename") or data.get("path") or "")
                self._send_json(service.delete_uploaded_file(target))
                return
            if path == "/script/status":
                self._send_json(service.get_status(str(data.get("identify") or "")))
                return
            if path == "/script/set":
                self._send_json(
                    service.set_status(
                        str(data.get("identify") or ""),
                        str(data.get("action") or data.get("status") or ""),
                    )
                )
                return

            if path == "/system/shutdown":
                self._send_json({"code": 0, "result": True, "msg": "正在退出应用"})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return

            self._send_json({"code": 404, "result": False, "msg": f"未知接口: {path}"}, HTTPStatus.NOT_FOUND)

    return ThreadingHTTPServer((host, int(port)), _Handler)
