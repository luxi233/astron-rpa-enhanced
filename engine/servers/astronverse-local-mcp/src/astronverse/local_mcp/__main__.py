"""CLI entrypoint for AstronRPA Local MCP Server (stdio or HTTP)."""

from __future__ import annotations

import argparse
from pathlib import Path

import uvicorn
from astronverse.local_mcp.server import LocalMCPServer, create_mcp_app


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="AstronRPA Local MCP Server")
    parser.add_argument("--transport", choices=("stdio", "http"), default="stdio")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=13165)
    parser.add_argument("--components-dir", type=Path, default=None)
    parser.add_argument("--experience-db", type=Path, default=None)
    args = parser.parse_args(argv)

    server = LocalMCPServer(
        components_dir=args.components_dir,
        experience_db=args.experience_db,
    )
    if args.transport == "stdio":
        server.run_stdio()
    else:
        app = create_mcp_app(server)
        uvicorn.run(app, host=args.host, port=args.port, workers=1)


if __name__ == "__main__":
    main()
