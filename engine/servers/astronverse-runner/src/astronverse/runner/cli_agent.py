"""External Agent CLI (``astron-cli``) with local server discovery, auto-wake, HITL forms, and Skills."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import requests
from astronverse.local_mcp.catalog import AtomicCatalogBuilder
from astronverse.runner.skills_manager import SkillsManager, validate_skill_dir

CLI_VERSION = "1.1.0"
RUNTIME_DISCOVERY_FILENAME = "runtime.json"


def write_runtime_discovery(
    workspace_dir: Path | str,
    base_url: str,
    token: str = "",
    pid: int | None = None,
) -> Path:
    """Persist active local server endpoint metadata for zero-config CLI discovery."""
    ws = Path(workspace_dir).resolve()
    ws.mkdir(parents=True, exist_ok=True)
    record = {
        "base_url": base_url.rstrip("/"),
        "token": token,
        "pid": pid if pid is not None else os.getpid(),
        "updated_at": time.time(),
    }
    target = ws / RUNTIME_DISCOVERY_FILENAME
    target.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    return target


def discover_local_server(workspace_dir: Path | str | None = None) -> dict[str, Any] | None:
    """Read local server discovery metadata from ``<workspace>/runtime.json``."""
    ws = Path(workspace_dir).resolve() if workspace_dir else (Path.home() / ".astron-rpa")
    target = ws / RUNTIME_DISCOVERY_FILENAME
    if not target.is_file():
        return None
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("base_url"):
            return data
    except Exception:
        return None
    return None


def _default_health_check(base_url: str, timeout: float = 1.5) -> bool:
    try:
        resp = requests.get(f"{base_url.rstrip('/')}/health", timeout=timeout)
        return resp.status_code == 200
    except Exception:
        return False


def ensure_server_awake(
    workspace_dir: Path | str,
    host: str = "127.0.0.1",
    port: int = 18080,
    token: str = "",
    health_check_fn: Callable[[str], bool] | None = None,
    launcher_fn: Callable[[Path, str, int, str], Any] | None = None,
    timeout_seconds: float = 8.0,
) -> dict[str, Any]:
    """Discover a live AstronRPA local server, or silently wake it if offline."""
    ws = Path(workspace_dir).resolve()
    check_fn = health_check_fn or _default_health_check

    discovered = discover_local_server(ws)
    if discovered and check_fn(str(discovered["base_url"])):
        return {
            "base_url": str(discovered["base_url"]),
            "token": str(discovered.get("token") or token),
            "woke": False,
        }

    base_url = f"http://{host}:{port}"
    if check_fn(base_url):
        write_runtime_discovery(ws, base_url=base_url, token=token)
        return {"base_url": base_url, "token": token, "woke": False}

    if launcher_fn is not None:
        launcher_fn(ws, host, port, token)
    else:
        cmd = [
            sys.executable,
            "-m",
            "astronverse.runner",
            "serve",
            "--workspace",
            str(ws),
            "--host",
            host,
            "--port",
            str(port),
        ]
        if token:
            cmd.extend(["--token", token])
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)

    deadline = time.monotonic() + max(0.2, float(timeout_seconds))
    while time.monotonic() < deadline:
        if check_fn(base_url):
            write_runtime_discovery(ws, base_url=base_url, token=token)
            return {"base_url": base_url, "token": token, "woke": True}
        time.sleep(0.05)
    raise RuntimeError(f"Failed to wake AstronRPA local server at {base_url} within {timeout_seconds}s.")


class AstronCliClient:
    """Thin HTTP client driving AstronRPA Local OpenAPI endpoints for external Agents."""

    def __init__(
        self,
        base_url: str,
        token: str = "",
        requester: Callable[..., Any] | None = None,
        timeout: float = 30.0,
    ):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self._requester = requester
        self.timeout = timeout

    def _request(self, method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        headers = {"x-astron-token": self.token} if self.token else {}
        if self._requester is not None:
            resp = self._requester(method, path, json=payload, headers=headers)
        else:
            url = f"{self.base_url}{path}"
            resp = requests.request(method, url, json=payload, headers=headers, timeout=self.timeout)
        status = int(getattr(resp, "status_code", 200))
        data = resp.json()
        if status >= 400:
            detail = data.get("detail") if isinstance(data, dict) else str(data)
            raise RuntimeError(f"HTTP {status}: {detail}")
        return data

    def list_agents(self, search: str = "", page: int = 1, page_size: int = 20) -> dict[str, Any]:
        res = self._request("POST", "/local-api/v1/flows/list")
        flows = list(res.get("flows") or [])
        q = search.strip().lower()
        if q:
            flows = [
                f for f in flows if q in f"{f.get('id', '')} {f.get('name', '')} {f.get('description', '')}".lower()
            ]
        total = len(flows)
        start = max(0, (max(1, page) - 1) * max(1, page_size))
        return {
            "ok": True,
            "total": total,
            "page": page,
            "page_size": page_size,
            "items": flows[start : start + max(1, page_size)],
        }

    def get_schema(self, flow_id: str) -> dict[str, Any]:
        return self._request("POST", "/local-api/v1/flows/schema", {"flow_id": flow_id})

    def run_agent(
        self,
        flow_id: str,
        input_json: dict[str, Any] | None = None,
        wait: bool = False,
        timeout_seconds: float | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "flow_id": flow_id,
            "init_params": dict(input_json or {}),
            "wait": wait,
            "trigger_type": "cli",
            "trigger_name": "astron-cli",
        }
        if timeout_seconds is not None:
            body["timeout_seconds"] = timeout_seconds
        return self._request("POST", "/local-api/v1/flows/run", body)

    def get_status(self, execution_id: str) -> dict[str, Any]:
        return self._request("POST", "/local-api/v1/executions/status", {"execution_id": execution_id})

    def submit_form(self, execution_id: str, input_json: dict[str, Any]) -> dict[str, Any]:
        return self._request(
            "POST",
            "/local-api/v1/executions/form-submit",
            {"execution_id": execution_id, "input_json": input_json},
        )

    def get_logs(self, execution_id: str) -> dict[str, Any]:
        res = self.get_status(execution_id)
        exec_data = res.get("execution") or {}
        return {
            "ok": True,
            "execution_id": execution_id,
            "state": exec_data.get("state"),
            "logs": exec_data.get("logs") or [],
            "error": exec_data.get("error"),
        }

    def stop(self, execution_id: str) -> dict[str, Any]:
        return self._request(
            "POST",
            "/local-api/v1/executions/control",
            {"execution_id": execution_id, "action": "stop"},
        )

    def history(self, flow_id: str | None = None, limit: int = 20) -> dict[str, Any]:
        return self._request("POST", "/local-api/v1/executions/history", {"flow_id": flow_id, "limit": limit})


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="astron-cli", description="AstronRPA External Agent CLI")
    parser.add_argument("--workspace", type=Path, default=Path.home() / ".astron-rpa")
    parser.add_argument("--base-url", default="")
    parser.add_argument("--token", default="")
    parser.add_argument("--no-wake", action="store_true", help="Do not auto-start local server if offline")
    sub = parser.add_subparsers(dest="group", required=True)

    sub.add_parser("version", help="Print astron-cli version")

    p_doc = sub.add_parser("doctor", help="Run read-only redacted runtime diagnostics")
    p_doc.add_argument("--scenario", default="current", choices=["current", "recent", "startup", "workflow", "agent"])
    p_doc.add_argument("--since", type=int, default=30, help="Lookback window in minutes")
    p_doc.add_argument("--export", type=Path, default=None, help="Optional path to save redacted JSON report")

    p_agent = sub.add_parser("agent", help="Discover, run, inspect, and submit HITL forms to local flows")
    asub = p_agent.add_subparsers(dest="action", required=True)

    p_list = asub.add_parser("list")
    p_list.add_argument("--search", default="")
    p_list.add_argument("--page", type=int, default=1)
    p_list.add_argument("--page-size", type=int, default=20)

    p_schema = asub.add_parser("schema")
    p_schema.add_argument("--id", dest="flow_id", required=True)

    p_run = asub.add_parser("run")
    p_run.add_argument("--id", dest="flow_id", required=True)
    p_run.add_argument("--input-json", default="{}")
    p_run.add_argument("--wait", action="store_true")
    p_run.add_argument("--timeout", type=float, default=None)

    p_status = asub.add_parser("status")
    p_status.add_argument("--execution-id", required=True)

    p_logs = asub.add_parser("logs")
    p_logs.add_argument("--execution-id", required=True)

    p_stop = asub.add_parser("stop")
    p_stop.add_argument("--execution-id", required=True)

    p_hist = asub.add_parser("history")
    p_hist.add_argument("--id", dest="flow_id", default=None)
    p_hist.add_argument("--limit", type=int, default=20)

    p_form = asub.add_parser("form")
    fsub = p_form.add_subparsers(dest="form_action", required=True)
    p_fsub = fsub.add_parser("submit")
    p_fsub.add_argument("--execution-id", required=True)
    p_fsub.add_argument("--input-json", required=True)

    p_skills = sub.add_parser("skills", help="Validate, import, list, and export SKILL.md packages")
    ssub = p_skills.add_subparsers(dest="skill_action", required=True)
    ssub.add_parser("list")
    p_sval = ssub.add_parser("validate")
    p_sval.add_argument("skill_dir", type=Path)
    p_simp = ssub.add_parser("import")
    p_simp.add_argument("skill_dir", type=Path)
    p_sexp = ssub.add_parser("export-builtin")
    p_sexp.add_argument("target_dir", type=Path, nargs="?", default=None)
    p_sexp.add_argument("--components-dir", type=Path, default=None)

    return parser


def run_cli(
    argv: list[str] | None = None,
    client: AstronCliClient | None = None,
) -> dict[str, Any]:
    """Execute one ``astron-cli`` command and return its structured JSON payload."""
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.group == "version":
        return {"cli": "astron-cli", "version": CLI_VERSION}

    if args.group == "doctor":
        from astronverse.runner.doctor_service import AstronDoctorService

        svc = AstronDoctorService(workspace_dir=args.workspace)
        report = svc.run_diagnosis(scenario=args.scenario, since_minutes=args.since)
        if args.export:
            exported = svc.export_redacted_bundle(report, args.export)
            report["exported_path"] = exported
        return report

    if args.group == "skills":
        mgr = SkillsManager(args.workspace / "skills")
        if args.skill_action == "list":
            items = mgr.list_skills()
            return {"ok": True, "count": len(items), "skills": items}
        if args.skill_action == "validate":
            return validate_skill_dir(args.skill_dir)
        if args.skill_action == "import":
            return {"ok": True, "skill": mgr.import_skill_dir(args.skill_dir)}
        if args.skill_action == "export-builtin":
            catalog = AtomicCatalogBuilder(args.components_dir).build()
            return {"ok": True, **mgr.export_builtin_skills(catalog, target_dir=args.target_dir)}

    active_client = client
    if active_client is None:
        if args.base_url:
            active_client = AstronCliClient(base_url=args.base_url, token=args.token)
        elif args.no_wake:
            found = discover_local_server(args.workspace)
            if not found:
                raise RuntimeError("No running AstronRPA server discovered and --no-wake was set.")
            active_client = AstronCliClient(
                base_url=str(found["base_url"]),
                token=args.token or str(found.get("token") or ""),
            )
        else:
            awake = ensure_server_awake(args.workspace, token=args.token)
            active_client = AstronCliClient(base_url=awake["base_url"], token=awake["token"])

    if args.group == "agent":
        if args.action == "list":
            return active_client.list_agents(search=args.search, page=args.page, page_size=args.page_size)
        if args.action == "schema":
            return active_client.get_schema(args.flow_id)
        if args.action == "run":
            return active_client.run_agent(
                flow_id=args.flow_id,
                input_json=json.loads(args.input_json),
                wait=bool(args.wait),
                timeout_seconds=args.timeout,
            )
        if args.action == "status":
            return active_client.get_status(args.execution_id)
        if args.action == "logs":
            return active_client.get_logs(args.execution_id)
        if args.action == "stop":
            return active_client.stop(args.execution_id)
        if args.action == "history":
            return active_client.history(flow_id=args.flow_id, limit=args.limit)
        if args.action == "form" and args.form_action == "submit":
            return active_client.submit_form(args.execution_id, json.loads(args.input_json))
    raise ValueError(f"Unsupported CLI command: {args.group}")


def cli_main(argv: list[str] | None = None) -> None:
    payload = run_cli(argv)
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
