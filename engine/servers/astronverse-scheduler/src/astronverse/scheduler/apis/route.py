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
        from astronverse.runner.api import create_local_api_router
        from astronverse.runner.offline_store import OfflineWorkspaceStore
        from astronverse.runner.runtime import LocalExecutionManager, LocalFileSandbox, LocalFlowRepository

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
        )

        def _token_provider() -> str:
            cfg = get_svc().config
            return str(getattr(cfg, "scheduler_api_token", "") or "") if cfg else ""

        app.include_router(
            create_local_api_router(
                manager,
                repo,
                sandbox,
                token_provider=_token_provider,
                offline_store=offline_store,
                bundle_root=local_root,
                catalog=catalog,
                mcp_server=mcp_server,
            ),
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
