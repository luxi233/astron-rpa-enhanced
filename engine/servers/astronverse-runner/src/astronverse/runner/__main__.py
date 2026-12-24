"""CLI entrypoint for AstronRPA standalone offline runner and bundler."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import uvicorn
from astronverse.runner.api import create_standalone_app
from astronverse.runner.cli_agent import write_runtime_discovery
from astronverse.runner.runtime import LocalExecutionManager, LocalFlowRepository, pack_standalone_bundle


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="AstronRPA Standalone Offline Runner CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="Run a local flow synchronously without Docker server")
    p_run.add_argument("flow_id", help="Flow identifier inside workspace/flows")
    p_run.add_argument("--workspace", type=Path, default=Path.home() / ".astron-rpa")
    p_run.add_argument("--params", default="{}", help="JSON object of initial variables")
    p_run.add_argument("--timeout", type=float, default=None)

    p_serve = sub.add_parser("serve", help="Start standalone Local HTTP OpenAPI + MCP server")
    p_serve.add_argument("--workspace", type=Path, default=Path.home() / ".astron-rpa")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=18080)
    p_serve.add_argument("--token", default="")

    p_pack = sub.add_parser("pack", help="Package a flow directory into a standalone runnable bundle")
    p_pack.add_argument("flow_dir", type=Path)
    p_pack.add_argument("--output", type=Path, required=True)

    args = parser.parse_args(argv)
    if args.command == "run":
        repo = LocalFlowRepository(args.workspace / "flows")
        mgr = LocalExecutionManager(repo=repo, log_dir=args.workspace / "executions")
        rec = mgr.start(
            flow_id=args.flow_id,
            init_params=json.loads(args.params),
            wait=True,
            timeout_seconds=args.timeout,
        )
        sys.stdout.write(json.dumps(rec.to_dict(), ensure_ascii=False, indent=2) + "\n")
    elif args.command == "serve":
        write_runtime_discovery(args.workspace, f"http://{args.host}:{args.port}", token=args.token)
        app = create_standalone_app(workspace_dir=args.workspace, api_token=args.token)
        uvicorn.run(app, host=args.host, port=args.port, workers=1)
    elif args.command == "pack":
        info = pack_standalone_bundle(args.flow_dir, args.output)
        sys.stdout.write(json.dumps(info, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
