"""AstronRPA unified developer & operations CLI (``astron-cli``).

Provides command-line management for local flows, work queues (enqueue/dequeue/reenqueue),
log search, health telemetry, PDD Word export, and Local MCP server startup.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from astronverse.runner.enterprise_ops import (
    WorkQueueService,
    collect_robot_health_telemetry,
    search_execution_logs,
)
from astronverse.runner.task_capture import TaskCaptureExporter


def run_cli(argv: list[str] | None = None, workspace_dir: Path | str | None = None) -> dict[str, Any]:
    parser = argparse.ArgumentParser(prog="astron-cli", description="AstronRPA Local Operations CLI")
    parser.add_argument("--workspace", default=str(workspace_dir or (Path.home() / ".astron-rpa")))
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("health", help="Collect 7x24 robot host health telemetry")

    q_parser = sub.add_parser("queue", help="Manage enterprise Work Queues")
    q_sub = q_parser.add_subparsers(dest="queue_action", required=True)
    q_sub.add_parser("list", help="List queues and counts")
    q_enq = q_sub.add_parser("enqueue", help="Enqueue a JSON payload")
    q_enq.add_argument("--queue", required=True)
    q_enq.add_argument("--payload", default="{}")
    q_enq.add_argument("--priority", type=int, default=0)
    q_enq.add_argument("--dedupe-key", default="")
    q_deq = q_sub.add_parser("dequeue", help="Dequeue next item")
    q_deq.add_argument("--queue", required=True)
    q_deq.add_argument("--worker", default="cli")
    q_re = q_sub.add_parser("reenqueue", help="Re-enqueue failed/dead-letter items")
    q_re.add_argument("--queue", default="")

    l_parser = sub.add_parser("logs", help="Search execution logs")
    l_parser.add_argument("query")
    l_parser.add_argument("--limit", type=int, default=50)

    pdd_parser = sub.add_parser("pdd", help="Export captured steps to Word .docx PDD")
    pdd_parser.add_argument("--title", required=True)
    pdd_parser.add_argument("--steps-json", required=True)
    pdd_parser.add_argument("--output", required=True)

    doc_parser = sub.add_parser("doctor", help="Run read-only runtime & keyring diagnostics")
    doc_parser.add_argument("--scenario", default="current")
    doc_parser.add_argument("--since-minutes", type=int, default=30)

    d_parser = sub.add_parser("daemon", help="Manage headless daemon launcher (start / init / status / stop)")
    d_sub = d_parser.add_subparsers(dest="daemon_action", required=True)
    d_start = d_sub.add_parser("start", help="Spawn a detached background Local Runner daemon process")
    d_start.add_argument("--host", default="127.0.0.1")
    d_start.add_argument("--port", type=int, default=18080)
    d_init = d_sub.add_parser("init", help="Initialize daemon launcher state")
    d_init.add_argument("--port", type=int, default=18080)
    d_sub.add_parser("status", help="Inspect daemon state & loopback port health")
    d_stop = d_sub.add_parser("stop", help="Stop daemon state and optionally terminate supervisor PID")
    d_stop.add_argument("--terminate", action="store_true")

    s_parser = sub.add_parser("serve", help="Run the standalone AstronRPA Local Runner + MCP HTTP server")
    s_parser.add_argument("--host", default="127.0.0.1")
    s_parser.add_argument("--port", type=int, default=18080)
    s_parser.add_argument("--api-token", default="")

    args = parser.parse_args(argv)
    ws = Path(args.workspace).expanduser().resolve()

    if args.command == "health":
        return collect_robot_health_telemetry()
    if args.command == "doctor":
        from astronverse.runner.doctor_service import AstronDoctorService

        return AstronDoctorService(workspace_dir=ws).run_diagnosis(scenario=args.scenario, since_minutes=args.since_minutes)
    if args.command == "serve":
        import uvicorn
        from astronverse.runner.api import create_standalone_app

        app = create_standalone_app(workspace_dir=ws, api_token=args.api_token)
        uvicorn.run(app, host=args.host, port=args.port)
        return {"ok": True, "host": args.host, "port": args.port}
    if args.command == "daemon":
        from astronverse.runner.work_scope import DaemonLauncherState

        st = DaemonLauncherState(ws)
        if args.daemon_action == "start":
            return st.start_daemon(host=args.host, port=args.port)
        if args.daemon_action == "init":
            return st.init_state(route_port=args.port)
        if args.daemon_action == "status":
            return st.status()
        if args.daemon_action == "stop":
            return st.stop(terminate_process=bool(args.terminate))
    if args.command == "queue":
        qs = WorkQueueService(ws / "work_queues.sqlite3")
        if args.queue_action == "list":
            items = qs.list_queues()
            return {"ok": True, "queues": items}
        if args.queue_action == "enqueue":
            return qs.enqueue(
                queue_name=args.queue,
                payload=json.loads(args.payload),
                priority=args.priority,
                dedupe_key=args.dedupe_key,
            )
        if args.queue_action == "dequeue":
            return qs.dequeue(queue_name=args.queue, worker_id=args.worker)
        if args.queue_action == "reenqueue":
            return qs.reenqueue(queue_name=args.queue)
    if args.command == "logs":
        return search_execution_logs(ws / "executions", query=args.query, max_hits=args.limit)
    if args.command == "pdd":
        steps = json.loads(Path(args.steps_json).read_text(encoding="utf-8"))
        return TaskCaptureExporter.generate_sop_docx(title=args.title, events=steps, output_docx_path=args.output)
    raise ValueError(f"Unknown command: {args.command}")


def main() -> None:
    res = run_cli(sys.argv[1:])
    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
