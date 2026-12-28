from astronverse.scheduler.apis import meta
from astronverse.scheduler.apis.access_control import ALLOWED_ORIGINS, local_access_guard
from astronverse.scheduler.apis.connector import credential, datatable, executor, picker, terminal, tools, ws
from astronverse.scheduler.core.lsp.routes import router as lsp_router
from astronverse.scheduler.core.svc import get_svc
from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware


def handler(app: FastAPI):
    app.middleware("http")(local_access_guard)

    # 添加全局中间件
    app.add_middleware(
        CORSMiddleware,
        allow_origins=ALLOWED_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # 绑定tools路由
    app.include_router(tools.router, prefix="", tags=["tools"], dependencies=[Depends(get_svc)])

    # 绑定终端
    app.include_router(
        terminal.router,
        prefix="/terminal",
        tags=["terminal"],
        dependencies=[Depends(get_svc)],
    )

    # 绑定执行器路由
    app.include_router(
        executor.router,
        prefix="/executor",
        tags=["executor"],
        dependencies=[Depends(get_svc)],
    )

    # 绑定拾取路由
    app.include_router(
        picker.router,
        prefix="/picker",
        tags=["picker"],
        dependencies=[Depends(get_svc)],
    )

    # 绑定全局ws
    app.include_router(ws.router, prefix="/ws", tags=["ws"], dependencies=[Depends(get_svc)])

    # 绑定lsp路由
    app.include_router(lsp_router, prefix="/lsp", tags=["lsp"], dependencies=[Depends(get_svc)])

    # 绑定数据表格路由
    app.include_router(
        datatable.router,
        prefix="/datatable",
        tags=["datatable"],
        dependencies=[Depends(get_svc)],
    )

    # 绑定凭证管理路由
    app.include_router(
        credential.router,
        prefix="/credential",
        tags=["credential"],
        dependencies=[Depends(get_svc)],
    )

    # 绑定 meta
    app.include_router(
        meta.router,
        prefix="/meta",
        tags=["meta"],
        dependencies=[Depends(get_svc)],
    )

    # 可选挂载本地标准 OpenAPI 与本地 AI-Native MCP 服务
    try:
        from pathlib import Path

        from astronverse.local_mcp.catalog import AtomicCatalogBuilder
        from astronverse.local_mcp.server import LocalMCPServer, create_mcp_router
        from astronverse.runner.api import BackgroundRunnerDaemon, create_local_api_router
        from astronverse.runner.offline_store import OfflineWorkspaceStore
        from astronverse.runner.runtime import LocalExecutionManager, LocalFileSandbox, LocalFlowRepository
        from fastapi.responses import JSONResponse

        local_root = Path.home() / ".astron-rpa"
        catalog = AtomicCatalogBuilder().build()
        repo = LocalFlowRepository(local_root / "flows")
        sandbox = LocalFileSandbox(local_root / "uploads")
        offline_store = OfflineWorkspaceStore(local_root / "astron_local.sqlite3")
        manager = LocalExecutionManager(repo=repo, catalog=catalog, log_dir=local_root / "executions")
        mcp_server = LocalMCPServer(
            catalog=catalog,
            experience_db=local_root / "experience.sqlite3",
            execution_manager=manager,
            flow_repo=repo,
            dynamic_flow_registry_path=local_root / "mcp_flow_tools.json",
        )

        def _token_provider() -> str:
            cfg = get_svc().config
            return str(getattr(cfg, "scheduler_api_token", "") or "") if cfg else ""

        local_router = create_local_api_router(
            manager,
            repo,
            sandbox,
            token_provider=_token_provider,
            offline_store=offline_store,
            bundle_root=local_root,
            catalog=catalog,
            mcp_server=mcp_server,
        )
        services = getattr(local_router, "_astron_services", {})
        bg_daemon = BackgroundRunnerDaemon(
            event_triggers=services["event_triggers"],
            catchup_engine=services["catchup_engine"],
            stuck_watchdog=services["stuck_watchdog"],
            execution_manager=manager,
            poll_interval_seconds=5.0,
        )
        bg_daemon.start()
        app.state.background_daemon = bg_daemon
        app.state.api_key_mgr = services.get("api_key_mgr")

        @app.on_event("shutdown")
        def _stop_local_background_daemon() -> None:
            bg_daemon.stop()
            wt = services.get("win_triggers")
            if wt is not None:
                wt.stop_native_monitor()

        @app.middleware("http")
        async def _scheduler_api_key_middleware(request, call_next):
            p = request.url.path
            if "/local-api/v1/" in p and "/integrations/api-keys/" not in p:
                auth_header = (request.headers.get("authorization") or "").strip()
                if auth_header.lower().startswith("bearer "):
                    raw_key = auth_header[7:].strip()
                    if raw_key.startswith("astk_") and services.get("api_key_mgr") is not None:
                        ver = services["api_key_mgr"].verify_key(raw_key)
                        if not ver.get("valid", False):
                            return JSONResponse(
                                status_code=401,
                                content={"detail": f"Invalid or revoked API key: {ver.get('reason', 'unauthorized')}"},
                            )
            return await call_next(request)

        @local_router.get("/daemon/scheduler/status")
        def _sched_daemon_status():
            return {"ok": True, **bg_daemon.status()}

        @local_router.post("/daemon/scheduler/tick")
        def _sched_daemon_tick():
            return {"ok": True, "summary": bg_daemon.tick_once()}

        app.include_router(
            local_router,
            prefix="/local-api/v1",
            tags=["local-api"],
        )
        app.include_router(
            create_mcp_router(mcp_server),
            prefix="/mcp",
            tags=["local-mcp"],
        )
    except Exception:
        pass
