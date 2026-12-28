"""Phase 15 tests: Optimistic-concurrency Authoring Session, Package Dependency Resolver, Param Cache/Presets, Studio Favorites/Prompts, SQL Builder & HTML Cleaner."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from astronverse.database.sql_builder_ext import SqlBuilderExt
from astronverse.dataprocess.html_clean_ext import HtmlCleanExt
from astronverse.local_mcp.server import LocalMCPServer
from astronverse.runner.api import create_standalone_app
from astronverse.runner.authoring_session import FlowAuthoringSessionManager
from astronverse.runner.package_resolver import RpaPackageDependencyResolver
from astronverse.runner.studio_productivity import FlowParameterCacheStore, StudioFavoritesPresetsStore


def test_sql_builder_and_html_cleaner() -> None:
    sel = SqlBuilderExt.build_select_sql(
        table_name="orders",
        columns=["id", "amount", "status"],
        conditions=[
            {"column": "status", "op": "=", "value": "PAID"},
            {"column": "region", "op": "IN", "value": ["CN", "US"]},
            {"column": "amount", "op": "BETWEEN", "value": [100, 500]},
        ],
        order_by=[{"column": "amount", "direction": "DESC"}],
        limit=20,
        offset=10,
        dialect="postgres",
    )
    assert sel["sql"].startswith('SELECT "id", "amount", "status" FROM "orders" WHERE')
    assert "$1" in sel["sql"] and "$5" in sel["sql"]
    assert sel["params"] == ["PAID", "CN", "US", 100, 500]

    # Reject SQL injection in identifiers
    with pytest.raises(ValueError):
        SqlBuilderExt.build_select_sql(table_name="orders; DROP TABLE users;--")

    ins = SqlBuilderExt.build_batch_insert_sql(
        table_name="orders",
        rows=[{"id": 1, "amount": 99.5}, {"id": 2, "amount": 150.0}],
        conflict_columns=["id"],
        mode="upsert",
        dialect="mysql",
    )
    assert "ON DUPLICATE KEY UPDATE" in ins["sql"]
    assert ins["params"] == [1, 99.5, 2, 150.0]

    raw_html = (
        '<div><script>evil()</script><style>p{color:red}</style>'
        '<p onclick="hack()">Hello <b>World</b> <a href="javascript:alert(1)">bad</a> '
        '<a href="https://astron.io">good</a></p>'
        "<table><tr><th>Dept</th><th>Amt</th></tr><tr><td>Fin</td><td>500</td></tr></table></div>"
    )
    san = HtmlCleanExt.clean_html(html_content=raw_html, mode="sanitize")
    assert "evil()" not in san["output"]
    assert "onclick" not in san["output"]
    assert "javascript:" not in san["output"]
    assert "https://astron.io" in san["output"]

    txt = HtmlCleanExt.clean_html(html_content=raw_html, mode="text")
    assert "Hello World" in txt["output"]
    assert "evil()" not in txt["output"]

    tbls = HtmlCleanExt.extract_html_tables(html_content=raw_html)
    assert tbls["table_count"] == 1
    assert tbls["tables"][0]["headers"] == ["Dept", "Amt"]
    assert tbls["tables"][0]["rows"] == [["Fin", "500"]]


def test_authoring_session_optimistic_lock_review_undo_redo_and_extract(tmp_path: Path) -> None:
    mgr = FlowAuthoringSessionManager(tmp_path / "sessions.json")
    s = mgr.open_session(
        "f1",
        {
            "id": "f1",
            "steps": [
                {"id": "s1", "atomic": "System.env", "params": {}, "output": "target_url"},
                {"id": "s2", "atomic": "Browser.open_web", "params": {"url": "{{target_url}}"}, "output": "html"},
                {"id": "s3", "atomic": "HtmlCleanExt.clean_html", "params": {"html_content": "{{html}}"}, "output": "txt"},
            ],
        },
    )
    assert s["version"] == 1

    # Optimistic lock conflict on stale base_version
    conflict = mgr.commit_batch("f1", base_version=99, edits=[{"op": "remove_step", "step_id": "s3"}])
    assert conflict["ok"] is False
    assert conflict["status"] == "version_conflict"

    # Stage AI review change
    staged = mgr.commit_batch(
        "f1",
        base_version=1,
        origin="agent",
        summary="AI appends log",
        require_review=True,
        edits=[{"op": "insert_step", "step": {"id": "s4", "atomic": "Logger.info", "params": {"msg": "{{txt}}"}}}],
    )
    assert staged["status"] == "pending_review"
    rid = staged["review_id"]

    # Accept staged review -> version 2
    acc = mgr.review_change("f1", rid, decision="accept")
    assert acc["status"] == "committed"
    assert acc["version"] == 2
    assert len(acc["flow"]["steps"]) == 4

    # Undo -> back to 3 steps, Redo -> back to 4 steps
    undone = mgr.undo("f1")
    assert undone["step_count"] == 3
    redone = mgr.redo("f1")
    assert redone["step_count"] == 4

    # Extract middle step s2 into subflow and verify automatic input/output inference
    ext = mgr.extract_subflow(s["flow"], start_index=1, end_index=1, subflow_name="fetch_page")
    assert ext["inferred_inputs"] == ["target_url"]
    assert ext["inferred_outputs"] == ["html"]
    assert len(ext["rewritten_main_flow"]["steps"]) == 3
    assert ext["rewritten_main_flow"]["steps"][1]["atomic"] == "Subflow.invoke"


def test_package_dependency_resolver_topological_conflict_and_cycle() -> None:
    registry = [
        {"name": "app-finance", "version": "1.2.0", "min_client_version": "1.1.0", "dependencies": {"lib-excel": "^2.0.0", "lib-http": ">=1.0.0"}},
        {"name": "lib-excel", "version": "2.3.1", "min_client_version": "1.0.0", "dependencies": {"lib-core": "~1.4.0"}},
        {"name": "lib-http", "version": "1.5.0", "min_client_version": "1.0.0", "dependencies": {"lib-core": ">=1.4.0,<2.0.0"}},
        {"name": "lib-core", "version": "1.4.5", "min_client_version": "1.0.0", "dependencies": {}},
    ]
    res = RpaPackageDependencyResolver.resolve({"app-finance": "^1.0.0"}, registry, client_version="1.1.8")
    assert res["ok"] is True
    order_names = [x["name"] for x in res["install_order"]]
    assert order_names.index("lib-core") < order_names.index("lib-excel")
    assert order_names.index("lib-excel") < order_names.index("app-finance")

    # Cycle detection
    cyc_reg = [
        {"name": "pkg-a", "version": "1.0.0", "dependencies": {"pkg-b": "*"}},
        {"name": "pkg-b", "version": "1.0.0", "dependencies": {"pkg-a": "*"}},
    ]
    cyc_res = RpaPackageDependencyResolver.resolve({"pkg-a": "*"}, cyc_reg)
    assert cyc_res["ok"] is False
    assert cyc_res["cycle_count"] >= 1
    assert any(e["code"] == "cycle_dependency" for e in cyc_res["errors"])

    # Version conflict detection
    conf_reg = [
        {"name": "top-a", "version": "1.0.0", "dependencies": {"shared": ">=2.0.0"}},
        {"name": "top-b", "version": "1.0.0", "dependencies": {"shared": "<2.0.0"}},
        {"name": "shared", "version": "1.5.0", "dependencies": {}},
        {"name": "shared", "version": "2.1.0", "dependencies": {}},
    ]
    conf_res = RpaPackageDependencyResolver.resolve({"top-a": "*", "top-b": "*"}, conf_reg)
    assert conf_res["ok"] is False
    assert any(e["code"] == "dependency_conflict" for e in conf_res["errors"])


def test_param_cache_and_studio_favorites_prompts(tmp_path: Path) -> None:
    pc = FlowParameterCacheStore(tmp_path / "params.json")
    saved = pc.save_last_params("f1", {"region": "华东", "db_password": "secret", "api_token": "tok"})
    assert "db_password" in saved["excluded_sensitive_keys"]
    assert "db_password" not in saved["saved_params"]
    assert pc.get_last_params("f1")["last_params"] == {"region": "华东"}

    pc.save_preset("f1", "华东月报", {"region": "华东", "month": "2026-12"})
    assert len(pc.list_presets("f1")) == 1
    assert pc.delete_preset("f1", "华东月报")["deleted"] is True

    fav = StudioFavoritesPresetsStore(tmp_path / "favs.json")
    t1 = fav.toggle_favorite("Browser.open_web", label="打开网页", group="高频")
    assert t1["favorited"] is True
    assert len(fav.list_favorites(group="高频")) == 1
    assert fav.toggle_favorite("Browser.open_web")["favorited"] is False

    pr = fav.upsert_prompt_preset("报销审核", "审核 {dept} 的 {month} 报销单", category="finance", tags=["报销"])["preset"]
    assert len(fav.list_prompt_presets(category="finance", keyword="报销")) == 1
    rendered = fav.render_prompt_preset(pr["preset_id"], {"dept": "财务部", "month": "12月"})
    assert rendered["rendered"] == "审核 财务部 的 12月 报销单"


def test_phase15_mcp_and_rest_api(tmp_path: Path) -> None:
    mcp = LocalMCPServer()
    tools = mcp.handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
    names = [t["name"] for t in tools]
    assert len(names) == len(set(names)), "Duplicate MCP tool names detected"
    for expected in (
        "astron_authoring_session",
        "astron_package_resolve",
        "astron_param_presets",
        "astron_sql_html_tools",
    ):
        assert expected in names

    sql_res = mcp.call_tool(
        "astron_sql_html_tools",
        {"action": "build_select", "table_name": "users", "columns": ["id"], "limit": 5},
    )["structuredContent"]
    assert "LIMIT 5" in sql_res["sql"]

    app = create_standalone_app(workspace_dir=tmp_path / "ws")
    client = TestClient(app)

    assert client.post("/local-api/v1/authoring/session/open", json={"flow_id": "f1", "flow_payload": {"id": "f1", "steps": [{"id": "s1", "atomic": "A.b", "params": {}}]}}).status_code == 200
    assert client.get("/local-api/v1/authoring/session/state", params={"flow_id": "f1"}).json()["version"] == 1
    c = client.post(
        "/local-api/v1/authoring/session/commit",
        json={"flow_id": "f1", "base_version": 1, "require_review": True, "edits": [{"op": "insert_step", "step": {"id": "s2", "atomic": "C.d", "params": {}}}]},
    ).json()
    assert c["status"] == "pending_review"
    assert client.post("/local-api/v1/authoring/session/review", json={"flow_id": "f1", "review_id": c["review_id"], "decision": "accept"}).json()["version"] == 2
    assert client.post("/local-api/v1/authoring/session/undo", json={"flow_id": "f1"}).json()["step_count"] == 1
    assert client.post("/local-api/v1/authoring/session/redo", json={"flow_id": "f1"}).json()["step_count"] == 2
    assert client.post("/local-api/v1/authoring/subflow/extract", json={"flow_payload": {"steps": [{"id": "s1", "atomic": "A", "params": {}}]}, "start_index": 0, "end_index": 0}).json()["ok"] is True

    assert client.post(
        "/local-api/v1/packages/dependencies/resolve",
        json={"root_dependencies": {"a": "1.0.0"}, "registry_packages": [{"name": "a", "version": "1.0.0", "dependencies": {}}]},
    ).json()["ok"] is True

    assert client.post("/local-api/v1/flows/params/cache/save", json={"flow_id": "f1", "params": {"city": "SH"}}).json()["ok"] is True
    assert client.get("/local-api/v1/flows/params/cache/get", params={"flow_id": "f1"}).json()["last_params"] == {"city": "SH"}
    assert client.post("/local-api/v1/flows/params/presets/save", json={"flow_id": "f1", "preset_name": "p1", "params": {"city": "BJ"}}).json()["ok"] is True
    assert client.get("/local-api/v1/flows/params/presets/list", params={"flow_id": "f1"}).json()["count"] == 1

    assert client.post("/local-api/v1/studio/favorites/toggle", json={"atomic_key": "Browser.open_web"}).json()["favorited"] is True
    assert client.get("/local-api/v1/studio/favorites/list").json()["count"] == 1
    assert client.post("/local-api/v1/studio/prompts/upsert", json={"title": "t1", "prompt_template": "hello {x}"}).json()["ok"] is True
    assert client.get("/local-api/v1/studio/prompts/list").json()["count"] == 1

    assert client.post("/local-api/v1/devkit/sql/build", json={"table_name": "items", "limit": 10}).json()["ok"] is True
    assert client.post("/local-api/v1/devkit/html/clean", json={"html_content": "<script>x</script><p>ok</p>"}).json()["output"] == "<p>ok</p>"


def test_phase15_polish_browser_tactical_ext(tmp_path: Path) -> None:
    from astronverse.browser.browser_tactical_ext import BrowserTacticalExt

    # 1. Overlay guard & clickable point (mock evaluator + script mode)
    script_only = BrowserTacticalExt.overlay_guard_and_clickable_point(selector="#submit-btn", hide_overlays=True)
    assert script_only["ok"] is True and script_only["executed"] is False
    assert "elementFromPoint" in script_only["script"]

    eval_res = BrowserTacticalExt.overlay_guard_and_clickable_point(
        selector="#submit-btn",
        hide_overlays=True,
        page_or_evaluator=lambda script, arg: {
            "found": True,
            "blocked": False,
            "hidden_count": 1,
            "clickable_point": {"x": 320, "y": 480},
        },
    )
    assert eval_res["executed"] is True
    assert eval_res["hidden_count"] == 1
    assert eval_res["clickable_point"] == {"x": 320, "y": 480}

    # 2. Nearest scrollable container
    scr_res = BrowserTacticalExt.resolve_nearest_scrollable(
        selector=".order-row",
        direction="vertical",
        page_or_evaluator=lambda script, arg: {"found": True, "is_document": False, "container": {"css_selector": "div.scroll-list", "can_scroll_down": True}},
    )
    assert scr_res["container"]["css_selector"] == "div.scroll-list"

    # 3. Chromium Local State profile catalog scanner
    udir = tmp_path / "ChromeUserData"
    udir.mkdir()
    (udir / "Local State").write_text(
        '{"profile":{"last_used":"Profile 1","info_cache":{"Default":{"name":"个人","user_name":"me@example.com"},"Profile 1":{"name":"电商主号","user_name":"shop@example.com"}}}}',
        encoding="utf-8",
    )
    prof = BrowserTacticalExt.discover_chromium_profiles(browser_name="chrome", custom_user_data_dir=str(udir))
    assert prof["profile_count"] == 2
    active = [p for p in prof["profiles"] if p["is_active"]]
    assert len(active) == 1 and active[0]["display_name"] == "电商主号"
    assert any("--profile-directory=Profile 1" in a for a in active[0]["launch_args"])

    # 4. FeiKua & YunBrowser CDP connectors (mocked HTTP)
    fk = BrowserTacticalExt.open_feikua_browser(
        shop_id="shop_88",
        _http_post=lambda url, body: {"code": 0, "data": {"ws": "ws://127.0.0.1:9222/devtools/browser/fk", "debuggingPort": 9222}},
    )
    assert fk["provider"] == "feikua" and fk["http_debug_addr"] == "127.0.0.1:9222"

    yb = BrowserTacticalExt.open_yunbrowser(
        profile_id="yb_01",
        _http_post=lambda url, body: {"code": 200, "data": {"ws": "ws://127.0.0.1:9333/devtools/browser/yb", "debugging_port": 9333}},
    )
    assert yb["provider"] == "yunbrowser" and yb["http_debug_addr"] == "127.0.0.1:9333"

