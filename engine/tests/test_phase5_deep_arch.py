"""Phase 5 deep architectural upgrades unit tests (all 8 upgrades)."""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from astronverse.browser.core.cdp_backend import (
    UNATTENDED_CHROMIUM_FLAGS,
    ControlledBrowserManager,
    build_builtin_chromium_args,
)
from astronverse.browser.fingerprint_browser import (
    IFRAME_COUNT_JS,
    VISUAL_TO_DOM_RESOLVER_JS,
    FingerprintBrowser,
)
from astronverse.local_mcp.catalog import AtomicCatalogBuilder
from astronverse.local_mcp.server import LocalMCPServer
from astronverse.runner.api import create_standalone_app
from astronverse.runner.ipaas_vault import IPaaSCredentialVault
from astronverse.runner.runtime_ops import (
    build_artifact_context,
    read_or_export_execution_logs,
    safe_install_python_package,
    verify_runtime_output,
)
from astronverse.runner.standalone_http import StandaloneExecutionService

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPONENTS_DIR = REPO_ROOT / "engine" / "components"


def test_unattended_chromium_flags_and_optional_switches(tmp_path, monkeypatch):
    monkeypatch.setenv("ASTRON_APP_WORK_PATH", str(tmp_path))
    args = build_builtin_chromium_args(
        open_args="",
        load_extension=False,
        disable_images=True,
        mute_audio=True,
        ignore_cert_errors=True,
        proxy_server="socks5://127.0.0.1:1080",
    )
    for flag in UNATTENDED_CHROMIUM_FLAGS:
        assert flag in args
    assert "--blink-settings=imagesEnabled=false" in args
    assert "--mute-audio" in args
    assert "--ignore-certificate-errors" in args
    assert '--proxy-server="socks5://127.0.0.1:1080"' in args

    captured: dict = {}

    class _FakePage:
        url = "about:blank"

    class _FakeCtx:
        pages = [_FakePage()]

        def new_page(self):
            return _FakePage()

        def route(self, *_a, **_kw):
            pass

        def close(self):
            pass

    class _FakeBrowser:
        def new_context(self, **kw):
            return _FakeCtx()

    class _FakeChromium:
        def launch(self, **kw):
            captured.update(kw)
            return _FakeBrowser()

    class _FakePW:
        chromium = _FakeChromium()

        def start(self):
            return self

        def stop(self):
            pass

    mgr = ControlledBrowserManager()
    sid = mgr.launch(
        headless=True,
        disable_images=True,
        mute_audio=True,
        ignore_https_errors=True,
        _playwright_factory=lambda: _FakePW(),
    )
    for flag in (
        "--disable-background-timer-throttling",
        "--disable-backgrounding-occluded-windows",
        "--disable-renderer-backgrounding",
        "--hide-crash-restore-bubble",
        "--disable-popup-blocking",
        "--disable-prompt-on-repost",
        "--disable-component-update",
        "--remote-allow-origins=*",
        "--blink-settings=imagesEnabled=false",
        "--mute-audio",
        "--ignore-certificate-errors",
    ):
        assert flag in captured["args"]
    mgr.close(sid)


def test_netscape_cookies_roundtrip_and_proxy_auth_extension(tmp_path):
    cookies = [
        {
            "domain": ".example.com",
            "path": "/",
            "secure": True,
            "httpOnly": True,
            "expires": 1893456000,
            "name": "session_id",
            "value": "abc=123",
        },
        {
            "domain": "shop.local",
            "path": "/admin",
            "secure": False,
            "httpOnly": False,
            "expires": 0,
            "name": "theme",
            "value": "dark",
        },
    ]
    cookie_file = tmp_path / "cookies.txt"
    exp = FingerprintBrowser.export_netscape_cookies(cookies=cookies, output_path=str(cookie_file))
    assert exp["ok"] is True
    assert exp["count"] == 2
    assert "#HttpOnly_.example.com" in cookie_file.read_text(encoding="utf-8")

    loaded = FingerprintBrowser.import_netscape_cookies(cookie_file_path=str(cookie_file))
    assert len(loaded) == 2
    assert loaded[0]["name"] == "session_id"
    assert loaded[0]["httpOnly"] is True
    assert loaded[0]["secure"] is True
    assert loaded[1]["name"] == "theme"
    assert loaded[1]["httpOnly"] is False

    ext = FingerprintBrowser.build_proxy_auth_extension(
        proxy_host="proxy.internal",
        proxy_port=8080,
        username="bot_user",
        password="bot_pass_secret",
        output_dir=str(tmp_path / "proxy_ext"),
        scheme="socks5",
    )
    assert ext["ok"] is True
    assert ext["has_auth"] is True
    manifest = json.loads(Path(ext["manifest_path"]).read_text(encoding="utf-8"))
    assert manifest["manifest_version"] == 3
    assert "webRequestAuthProvider" in manifest["permissions"]
    bg = Path(ext["background_path"]).read_text(encoding="utf-8")
    assert "socks5" in bg and "bot_user" in bg and "bot_pass_secret" in bg


def test_visual_point_to_dom_resolver_and_iframe_counter():
    assert "elementFromPoint" in VISUAL_TO_DOM_RESOLVER_JS
    assert "querySelectorAll('iframe, frame')" in IFRAME_COUNT_JS

    seen: list[tuple[str, object]] = []

    def fake_eval(script: str, arg: object):
        seen.append((script, arg))
        if arg is not None:
            return {
                "resolved": True,
                "tag": "button",
                "css_selector": "#submit-order",
                "xpath": '//*[@id="submit-order"]',
                "frame_chain": [{"selector": "#pay-frame", "src": "/pay"}],
            }
        return {"count": 2, "cross_origin_count": 1, "iframes": [{"depth": 0}, {"depth": 1}]}

    dom = FingerprintBrowser.resolve_visual_point_to_dom(x=320.5, y=410.0, page_or_evaluator=fake_eval)
    assert dom["resolved"] is True
    assert dom["css_selector"] == "#submit-order"
    assert len(dom["frame_chain"]) == 1

    iframes = FingerprintBrowser.count_page_iframes(page_or_evaluator=fake_eval)
    assert iframes["count"] == 2
    assert iframes["cross_origin_count"] == 1
    assert len(seen) == 2


def test_mcp_seven_new_surgical_tools(tmp_path):
    catalog = AtomicCatalogBuilder(COMPONENTS_DIR).build()
    server = LocalMCPServer(catalog=catalog, experience_db=tmp_path / "exp.sqlite3")
    tools = server.handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
    tool_names = {t["name"] for t in tools}
    assert len(tools) >= 46
    for expected in (
        "astron_flow_outline",
        "astron_flow_segment",
        "astron_flow_search",
        "astron_patch_preview",
        "astron_variable_rename",
        "astron_windows_validate",
        "astron_browser_visual_resolve",
    ):
        assert expected in tool_names

    sample_nodes = [
        {"id": "n1", "atomic_id": "Excel.read", "title": "Read orders", "output": "order_rows", "params": {"path": "a.xlsx"}},
        {"id": "n2", "atomic_id": "Control.for_loop", "title": "Loop orders", "params": {"items": "{{order_rows}}"}},
        {"id": "n3", "atomic_id": "Web.fill", "title": "Fill form", "params": {"val": "{{order_rows[0]}}"}},
    ]

    r_out = server.call_tool("astron_flow_outline", {"nodes": sample_nodes, "mode": "outline"})
    assert not r_out["isError"]
    assert r_out["structuredContent"]["total_steps"] == 3

    r_struct = server.call_tool("astron_flow_outline", {"nodes": sample_nodes, "mode": "structure"})
    assert r_struct["structuredContent"]["control_block_count"] == 1

    r_seg = server.call_tool("astron_flow_segment", {"nodes": sample_nodes, "start_index": 1, "count": 1})
    assert len(r_seg["structuredContent"]["nodes"]) == 1
    assert r_seg["structuredContent"]["has_more"] is True

    r_search = server.call_tool("astron_flow_search", {"nodes": sample_nodes, "query": "order_rows"})
    assert r_search["structuredContent"]["match_count"] == 3

    r_prev = server.call_tool(
        "astron_patch_preview",
        {
            "nodes": sample_nodes,
            "patch_ops": [{"op": "update_params", "index": 0, "params": {"sheet": "Sheet1"}}],
            "apply": False,
        },
    )
    assert r_prev["structuredContent"]["mode"] == "preview"
    assert r_prev["structuredContent"]["change_count"] == 1
    assert "sheet" not in r_prev["structuredContent"]["nodes"][0]["params"]
    assert r_prev["structuredContent"]["preview_nodes"][0]["params"]["sheet"] == "Sheet1"

    r_ren = server.call_tool(
        "astron_variable_rename",
        {
            "nodes": sample_nodes,
            "old_name": "order_rows",
            "new_name": "orders_list",
            "variables": {"order_rows": []},
        },
    )
    assert r_ren["structuredContent"]["renamed"] is True
    assert r_ren["structuredContent"]["replacements"] == 4
    assert r_ren["structuredContent"]["nodes"][0]["output"] == "orders_list"
    assert "{{orders_list}}" in r_ren["structuredContent"]["nodes"][1]["params"]["items"]

    r_win = server.call_tool(
        "astron_windows_validate",
        {
            "windows": [
                {"title": "SAP ERP - Invoice", "class_name": "SAP_FRONTEND_SESSION", "process_name": "saplogon.exe"},
                {"title": "Notepad", "class_name": "Notepad", "process_name": "notepad.exe"},
            ],
            "title_regex": "SAP ERP",
        },
    )
    assert r_win["structuredContent"]["is_unique"] is True
    assert r_win["structuredContent"]["match_count"] == 1

    r_vis = server.call_tool("astron_browser_visual_resolve", {"x": 100, "y": 200})
    assert not r_vis["isError"]
    assert "elementFromPoint" in r_vis["structuredContent"]["script"]


def test_standalone_http_fifo_queue_and_timeout(tmp_path):
    # 1. FIFO queue mode executes sequentially in order
    order_file = tmp_path / "order.txt"
    (tmp_path / "main.py").write_text(
        "import time\n"
        "from pathlib import Path\n"
        "def main(params):\n"
        "    time.sleep(0.08)\n"
        f"    with open({str(order_file)!r}, 'a', encoding='utf-8') as f:\n"
        "        f.write(str(params.get('seq')) + ',')\n"
        "    return {'seq': params.get('seq')}\n",
        encoding="utf-8",
    )
    svc = StandaloneExecutionService(tmp_path, app_name="QueueApp")
    r1 = svc.start_run(init_params={"seq": 1}, queue_mode=True, wait_finish=False)
    r2 = svc.start_run(init_params={"seq": 2}, queue_mode=True, wait_finish=False)
    r3 = svc.start_run(init_params={"seq": 3}, queue_mode=True, wait_finish=True, ret_params=["seq"])
    assert r1["queued"] is True and r2["queued"] is True
    assert r3["result"] is True
    assert r3["retparam"]["retparam"]["seq"] == 3
    assert order_file.read_text(encoding="utf-8") == "1,2,3,"

    # 2. Per-run timeout sets stop_event and marks execution timed out
    tdir = tmp_path / "timeout_bundle"
    tdir.mkdir()
    (tdir / "main.py").write_text(
        "import time\n"
        "def main(params):\n"
        "    for _ in range(50):\n"
        "        if _astron_stop_event.is_set():\n"
        "            return {'stopped': True}\n"
        "        time.sleep(0.02)\n"
        "    return {'stopped': False}\n",
        encoding="utf-8",
    )
    tsvc = StandaloneExecutionService(tdir, app_name="TimeoutApp")
    tr = tsvc.start_run(wait_finish=True, timeout_seconds=0.12)
    # Either wait_finish timed out (10004) or worker watchdog marked status_code=3
    assert tr["result"] is False
    time.sleep(0.08)
    st = tsvc.get_status(tr["identify"])
    assert st["data"]["status_code"] == 3


def test_runtime_ops_and_api_routes(tmp_path):
    csv_file = tmp_path / "orders.csv"
    csv_file.write_text("order_id,amount\nA001,199.5\nA002,320.0\n", encoding="utf-8")
    json_file = tmp_path / "summary.json"
    json_file.write_text(json.dumps({"total": 519.5, "status": "ok"}), encoding="utf-8")

    vr = verify_runtime_output(
        actual_result={"status": "ok", "count": 5, "msg": "INV-2026-001", "file": str(csv_file)},
        assertions=[
            {"op": "equals", "field": "status", "expected": "ok"},
            {"op": "gt", "field": "count", "expected": 2},
            {"op": "regex", "field": "msg", "expected": r"^INV-\d{4}-\d+$"},
            {"op": "file_exists", "field": "file"},
        ],
    )
    assert vr["ok"] is True and vr["passed"] == 4

    ctx = build_artifact_context([str(csv_file), str(json_file)])
    assert ctx["count"] == 2
    assert ctx["artifacts"][0]["kind"] == "csv"
    assert ctx["artifacts"][0]["row_count"] == 2
    assert ctx["artifacts"][1]["kind"] == "json"

    dry = safe_install_python_package("openpyxl>=3.1.0", dry_run=True)
    assert dry["ok"] is True and dry["dry_run"] is True
    with pytest.raises(ValueError):
        safe_install_python_package("requests; rm -rf /", dry_run=True)
    with pytest.raises(ValueError):
        safe_install_python_package("--extra-index-url=http://evil", dry_run=True)

    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    (log_dir / "exec_42.log").write_text("line1\nline2\nline3\n", encoding="utf-8")
    export_file = tmp_path / "exported.log"
    lr = read_or_export_execution_logs(log_dir, execution_id="exec_42", tail_lines=2, export_path=str(export_file))
    assert lr["found"] is True
    assert lr["lines"] == ["line2", "line3"]
    assert export_file.read_text(encoding="utf-8") == "line2\nline3\n"

    # End-to-end FastAPI route verification
    app = create_standalone_app(tmp_path / "ws", components_dir=COMPONENTS_DIR)
    client = TestClient(app)
    assert client.post("/local-api/v1/runtime/verify", json={"actual": {"a": 1}, "assertions": [{"op": "equals", "field": "a", "expected": 1}]}).json()["ok"] is True
    assert client.post("/local-api/v1/runtime/artifact-context", json={"paths": [str(json_file)]}).json()["count"] == 1
    assert client.post("/local-api/v1/runtime/packages/install", json={"package_spec": "pydantic>=2.0", "dry_run": True}).json()["ok"] is True
    assert client.post("/local-api/v1/runtime/packages/install", json={"package_spec": "bad && echo hi", "dry_run": True}).status_code == 400
    assert client.post("/local-api/v1/apps/log/read", json={"tail_lines": 10}).json()["ok"] is True


def test_ipaas_vault_aes256_gcm_encryption_at_rest_and_legacy_compat(tmp_path):
    db_path = tmp_path / "vault.sqlite3"
    vault = IPaaSCredentialVault(db_path, master_key="phase5-test-master-key")
    vault.upsert_connector(
        connector_id="erp_prod",
        provider="feishu",
        name="ERP Connector",
        config={"app_id": "cli_123", "app_secret": "super_secret_999"},
    )
    tok = vault.get_valid_token("erp_prod", lambda cfg: (f"tok_{cfg['app_secret']}", 3600.0))
    assert tok["token"] == "tok_super_secret_999"

    # Raw SQLite file must store AES-256-GCM ciphertext, NOT plaintext secrets!
    conn = sqlite3.connect(str(db_path))
    row = conn.execute("SELECT config_json, cached_token FROM ipaas_connectors WHERE connector_id = 'erp_prod'").fetchone()
    conn.close()
    assert row[0].startswith("enc:v1:")
    assert row[1].startswith("enc:v1:")
    assert "super_secret_999" not in row[0]
    assert "tok_super_secret_999" not in row[1]

    # Roundtrip read & cached token decryption
    profile = vault.get_connector("erp_prod")
    assert profile.config["app_secret"] == "super_secret_999"
    assert profile.to_dict(mask_secrets=True)["config"]["app_secret"] == "***"
    cached = vault.get_valid_token("erp_prod", lambda cfg: ("should_not_refresh", 3600.0))
    assert cached["cached"] is True and cached["token"] == "tok_super_secret_999"

    # Backward compatibility with legacy plaintext rows
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        "INSERT INTO ipaas_connectors (connector_id, provider, name, config_json, cached_token, token_expires_at, updated_at) "
        "VALUES ('legacy_1', 'custom', 'Legacy', '{\"token\":\"plain_tok\"}', 'legacy_cached', ?, ?)",
        (time.time() + 3600, time.time()),
    )
    conn.commit()
    conn.close()
    legacy = vault.get_connector("legacy_1")
    assert legacy.config["token"] == "plain_tok"
    legacy_tok = vault.get_valid_token("legacy_1", lambda cfg: ("new", 3600.0))
    assert legacy_tok["cached"] is True and legacy_tok["token"] == "legacy_cached"
