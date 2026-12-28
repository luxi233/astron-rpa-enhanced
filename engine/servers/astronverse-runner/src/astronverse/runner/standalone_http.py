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
import json
import os
import queue
import runpy
import secrets
import shutil
import sys
import tempfile
import threading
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
    done_event: threading.Event = field(default_factory=threading.Event)
    pause_event: threading.Event = field(default_factory=lambda: _set_event())
    stop_event: threading.Event = field(default_factory=threading.Event)

    def to_status_dict(self) -> dict[str, Any]:
        return {
            "identify": self.identify,
            "name": self.app_name,
            "status_code": self.status_code,
            "runresult": self.run_result,
            "runtime": self.runtime,
            "endtime": self.endtime,
            "error": self.error,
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
            if not main_py.is_file():
                raise FileNotFoundError(f"未找到流程入口文件: {main_py}")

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

            init_globals = dict(rec.init_params)
            init_globals["_astron_stop_event"] = rec.stop_event
            init_globals["_astron_pause_event"] = rec.pause_event
            init_globals["_astron_init_params"] = dict(rec.init_params)

            ns = runpy.run_path(str(main_py), init_globals=init_globals, run_name="__astron_bundle__")
            fn = ns.get("main") or ns.get("run_flow")
            ret_val = None
            if callable(fn):
                try:
                    ret_val = fn(rec.init_params)
                except TypeError:
                    ret_val = fn()

            if timed_out.is_set():
                rec.status_code = 3
                rec.run_result = "执行超时自动停止"
                rec.error = f"Execution exceeded timeout ({rec.timeout_seconds}s)"
            elif rec.stop_event.is_set():
                rec.status_code = 3
                rec.run_result = "已停止"
            else:
                rec.status_code = 1
                rec.run_result = "成功"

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


def create_standalone_http_server(
    service: StandaloneExecutionService,
    host: str = "127.0.0.1",
    port: int = 18080,
) -> ThreadingHTTPServer:
    """Create a multi-threaded stdlib HTTP server backed by ``StandaloneExecutionService``."""
    doc_html = render_standalone_api_doc_html(service.app_name, port).encode("utf-8")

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
            path = self.path.split("?", 1)[0]
            if path in {"/", "/api_document.html", "/docs"}:
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(doc_html)))
                self.end_headers()
                self.wfile.write(doc_html)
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

            self._send_json({"code": 404, "result": False, "msg": f"未知接口: {path}"}, HTTPStatus.NOT_FOUND)

    return ThreadingHTTPServer((host, int(port)), _Handler)
