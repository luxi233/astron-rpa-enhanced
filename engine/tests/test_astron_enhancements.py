"""End-to-end automated tests for AstronRPA Phases 1-5 enhancements."""

from __future__ import annotations

import importlib.util
import json
import sys
import threading
import time
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

ENGINE_ROOT = Path(__file__).resolve().parents[1]
COMPONENTS_DIR = ENGINE_ROOT / "components"

# Ensure workspace source trees are importable even without editable install
for src_dir in [
    ENGINE_ROOT / "shared" / "astronverse-actionlib" / "src",
    ENGINE_ROOT / "shared" / "astronverse-baseline" / "src",
    ENGINE_ROOT / "servers" / "astronverse-local-mcp" / "src",
    ENGINE_ROOT / "servers" / "astronverse-runner" / "src",
    ENGINE_ROOT / "servers" / "astronverse-scheduler" / "src",
    ENGINE_ROOT / "servers" / "astronverse-executor" / "src",
    COMPONENTS_DIR / "astronverse-ai" / "src",
    COMPONENTS_DIR / "astronverse-archive" / "src",
    COMPONENTS_DIR / "astronverse-vision" / "src",
    COMPONENTS_DIR / "astronverse-browser" / "src",
    COMPONENTS_DIR / "astronverse-cloudsheet" / "src",
    COMPONENTS_DIR / "astronverse-control" / "src",
    COMPONENTS_DIR / "astronverse-database" / "src",
    COMPONENTS_DIR / "astronverse-dataprocess" / "src",
    COMPONENTS_DIR / "astronverse-datatable" / "src",
    COMPONENTS_DIR / "astronverse-desktop-probe" / "src",
    COMPONENTS_DIR / "astronverse-dialog" / "src",
    COMPONENTS_DIR / "astronverse-ecommerce" / "src",
    COMPONENTS_DIR / "astronverse-excel" / "src",
    COMPONENTS_DIR / "astronverse-feishu" / "src",
    COMPONENTS_DIR / "astronverse-finance" / "src",
    COMPONENTS_DIR / "astronverse-ftp" / "src",
    COMPONENTS_DIR / "astronverse-im-desktop" / "src",
    COMPONENTS_DIR / "astronverse-dingtalk" / "src",
    COMPONENTS_DIR / "astronverse-mobile" / "src",
    COMPONENTS_DIR / "astronverse-network" / "src",
    COMPONENTS_DIR / "astronverse-photoshop" / "src",
    COMPONENTS_DIR / "astronverse-ppt" / "src",
    COMPONENTS_DIR / "astronverse-report" / "src",
    COMPONENTS_DIR / "astronverse-sap" / "src",
    COMPONENTS_DIR / "astronverse-script" / "src",
    COMPONENTS_DIR / "astronverse-system" / "src",
    COMPONENTS_DIR / "astronverse-wecom" / "src",
    COMPONENTS_DIR / "astronverse-window" / "src",
    COMPONENTS_DIR / "astronverse-winelement" / "src",
    COMPONENTS_DIR / "astronverse-word" / "src",
    COMPONENTS_DIR / "astronverse-wpsonline" / "src",
]:
    if str(src_dir) not in sys.path:
        sys.path.insert(0, str(src_dir))


# ---------------------------------------------------------------------------
# Phase 1: Local MCP, Catalog, Flow Schema/Builder/Validator, ExperienceStore
# ---------------------------------------------------------------------------


def test_phase1_catalog_discovers_all_components_and_new_atomics():
    from astronverse.local_mcp.catalog import AtomicCatalogBuilder

    catalog = AtomicCatalogBuilder(COMPONENTS_DIR).build()
    comps = {c["component"] for c in catalog.list_components()}

    assert catalog.total_count >= 150
    assert "astronverse-vision" in comps
    assert "astronverse-database" in comps
    assert "astronverse-feishu" in comps
    assert "astronverse-dingtalk" in comps
    assert catalog.get("ColorVision.find_color") is not None
    assert catalog.get("OfflineOCR.recognize_image") is not None
    assert catalog.get("ControlledBrowser.launch_browser") is not None
    assert catalog.get("Concurrency.parallel_map") is not None
    assert catalog.get("Feishu.bitable_create_record") is not None
    assert catalog.get("DingTalk.send_webhook_text") is not None
    assert catalog.get("WordTemplate.render_docx_template") is not None

    compact = catalog.compact_prompt(components=["astronverse-feishu", "astronverse-dingtalk"], max_chars=8000)
    assert "Feishu.bitable_create_record" in compact
    assert "DingTalk.send_webhook_text" in compact


def test_phase1_flow_validator_and_builder():
    from astronverse.local_mcp.catalog import AtomicCatalogBuilder
    from astronverse.local_mcp.flow_schema import FlowBuilder, FlowSpec, FlowStep, FlowValidator, FlowVariable

    catalog = AtomicCatalogBuilder(COMPONENTS_DIR).build()
    validator = FlowValidator(catalog)
    builder = FlowBuilder(catalog)

    valid_flow = FlowSpec(
        id="demo_feishu_notify",
        name="Feishu Webhook Notify",
        variables=[FlowVariable(name="msg", type="Str", default="hello")],
        steps=[
            FlowStep(
                id="s1",
                atomic_id="Feishu.send_webhook_message",
                args={"webhook_url": "https://example.invalid/hook", "text": "${msg}"},
                output_var="resp",
                on_error="retry",
                retries=2,
            )
        ],
        return_vars=["resp"],
    )
    res = validator.validate(valid_flow)
    assert res.valid is True
    assert "astronverse-feishu" in res.used_components

    code = builder.build_python(valid_flow)
    assert "from astronverse.feishu.feishu import Feishu" in code
    assert "def run_flow(" in code
    assert "Feishu.send_webhook_message(" in code

    bad_flow = FlowSpec(
        id="bad_flow",
        name="Bad Flow",
        steps=[
            FlowStep(id="s1", atomic_id="NonExistent.op", args={}),
            FlowStep(id="s2", atomic_id="Feishu.send_webhook_message", args={"webhook_url": "${missing_var}"}),
        ],
    )
    bad_res = validator.validate(bad_flow)
    assert bad_res.valid is False
    codes = {i.code for i in bad_res.issues}
    assert "UNKNOWN_ATOMIC" in codes
    assert "MISSING_REQUIRED_ARG" in codes
    assert "UNDEFINED_VAR_REF" in codes


def test_phase1_mcp_jsonrpc_and_experience(tmp_path):
    from astronverse.local_mcp.server import LocalMCPServer

    srv = LocalMCPServer(components_dir=COMPONENTS_DIR, experience_db=tmp_path / "exp.sqlite3")

    init_resp = srv.handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert init_resp["result"]["serverInfo"]["name"] == "astron-rpa-local-mcp"

    tools_resp = srv.handle_jsonrpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    tool_names = {t["name"] for t in tools_resp["result"]["tools"]}
    assert {"astron_catalog_list", "astron_flow_validate", "astron_flow_build", "astron_deps_scan"} <= tool_names

    # Record and query experience
    rec = srv.call_tool(
        "astron_experience_record",
        {
            "component": "astronverse-browser",
            "atomic_id": "ControlledBrowser.validate_locator",
            "symptom": "dynamic class name mismatch",
            "remedy": "use data-testid attribute selector",
            "tags": ["browser", "selector"],
        },
    )
    assert rec["isError"] is False
    assert rec["structuredContent"]["hits"] == 1

    # Duplicate record increments hits
    rec2 = srv.call_tool(
        "astron_experience_record",
        {
            "component": "astronverse-browser",
            "atomic_id": "ControlledBrowser.validate_locator",
            "symptom": "dynamic class name mismatch",
            "remedy": "use data-testid attribute selector",
        },
    )
    assert rec2["structuredContent"]["hits"] == 2

    q = srv.call_tool("astron_experience_query", {"keyword": "testid"})
    assert q["structuredContent"]["count"] == 1

    # Resources
    rlist = srv.handle_jsonrpc({"jsonrpc": "2.0", "id": 3, "method": "resources/list"})
    uris = {r["uri"] for r in rlist["result"]["resources"]}
    assert "astron://schema/flow-v1" in uris


# ---------------------------------------------------------------------------
# Phase 2: Local HTTP OpenAPI, Pause/Resume/Stop, File Sandbox, Bundler
# ---------------------------------------------------------------------------


def test_phase2_local_api_pause_resume_stop_files_and_bundle(tmp_path):
    from astronverse.runner.api import create_standalone_app
    from astronverse.runner.runtime import pack_standalone_bundle
    from fastapi.testclient import TestClient

    app = create_standalone_app(workspace_dir=tmp_path, components_dir=COMPONENTS_DIR, api_token="secret-tok")
    client = TestClient(app)

    # Auth enforcement
    assert client.post("/local-api/v1/flows/list").status_code == 401
    headers = {"X-Astron-Token": "secret-tok"}

    # Import a multi-step Python flow with pause checkpoints
    flow_code = (
        "import time\n"
        "def run_flow(init_params=None, step_hook=None):\n"
        "    params = init_params or {}\n"
        "    out = []\n"
        "    for i in range(4):\n"
        "        if step_hook:\n"
        "            step_hook(f'step_{i}', 'Demo.tick')\n"
        "        out.append(params.get('prefix', 'v') + str(i))\n"
        "        time.sleep(0.03)\n"
        "    return {'items': out}\n"
    )
    imp = client.post(
        "/local-api/v1/flows/import",
        headers=headers,
        json={"flow_id": "tick_flow", "name": "Tick Flow", "source_code": flow_code},
    )
    assert imp.status_code == 200

    # Sync run with init_params
    run_sync = client.post(
        "/local-api/v1/flows/run",
        headers=headers,
        json={"flow_id": "tick_flow", "init_params": {"prefix": "ok_"}, "wait": True, "timeout_seconds": 10},
    )
    assert run_sync.status_code == 200
    ex = run_sync.json()["execution"]
    assert ex["state"] == "succeeded"
    assert ex["result"] == {"items": ["ok_0", "ok_1", "ok_2", "ok_3"]}

    # Async run + pause -> resume -> finish
    run_async = client.post(
        "/local-api/v1/flows/run",
        headers=headers,
        json={"flow_id": "tick_flow", "wait": False},
    )
    eid = run_async.json()["execution"]["execution_id"]
    p = client.post(
        "/local-api/v1/executions/control",
        headers=headers,
        json={"execution_id": eid, "action": "pause"},
    )
    assert p.status_code == 200
    r = client.post(
        "/local-api/v1/executions/control",
        headers=headers,
        json={"execution_id": eid, "action": "resume"},
    )
    assert r.status_code == 200
    for _ in range(50):
        st = client.post("/local-api/v1/executions/status", headers=headers, json={"execution_id": eid}).json()
        if st["execution"]["terminal"]:
            break
        time.sleep(0.05)
    assert st["execution"]["state"] == "succeeded"

    # File upload + rename conflict + safe delete + traversal rejection
    u1 = client.post(
        "/local-api/v1/files/upload",
        headers=headers,
        files={"file": ("report.txt", b"hello-astron", "text/plain")},
        data={"exist_action": "rename"},
    )
    assert u1.status_code == 200
    u2 = client.post(
        "/local-api/v1/files/upload",
        headers=headers,
        files={"file": ("report.txt", b"hello-astron-2", "text/plain")},
        data={"exist_action": "rename"},
    )
    assert u2.status_code == 200
    assert u2.json()["file"]["file_name"] == "report(1).txt"

    u_err = client.post(
        "/local-api/v1/files/upload",
        headers=headers,
        files={"file": ("report.txt", b"dup", "text/plain")},
        data={"exist_action": "error"},
    )
    assert u_err.status_code == 409

    # Path traversal blocked
    del_bad = client.post("/local-api/v1/files/delete", headers=headers, json={"path": "../flows/tick_flow/main.py"})
    assert del_bad.status_code == 403

    del_ok = client.post("/local-api/v1/files/delete", headers=headers, json={"path": u1.json()["file"]["path"]})
    assert del_ok.status_code == 200

    # Standalone bundle packager
    bundle = pack_standalone_bundle(tmp_path / "flows" / "tick_flow", tmp_path / "dist" / "tick_bundle")
    assert "main.py" in bundle["files"]
    assert "serve.py" in bundle["files"]
    assert "requirements.txt" in bundle["files"]

    # Local MCP mounted on standalone app works over HTTP
    mcp_resp = client.post("/mcp/", json={"jsonrpc": "2.0", "id": 9, "method": "ping"})
    assert mcp_resp.status_code == 200
    assert mcp_resp.json()["result"] == {}


# ---------------------------------------------------------------------------
# Phase 3: ColorVision, OfflineOCR, CDP Browser, Dependency Scanner, Concurrency
# ---------------------------------------------------------------------------


def test_phase3_color_vision_and_offline_ocr(tmp_path):
    from astronverse.vision.color import ColorVision
    from astronverse.vision.offline_ocr import OfflineOCR
    from PIL import Image

    img_path = tmp_path / "sample.png"
    img = Image.new("RGB", (60, 60), color=(255, 255, 255))
    # Paint a 10x10 red square at (10..19, 15..24) and a blue pixel at (13, 18)
    for x in range(10, 20):
        for y in range(15, 25):
            img.putpixel((x, y), (220, 20, 30))
    img.putpixel((13, 18), (10, 40, 230))
    img.save(img_path)

    px = ColorVision.get_pixel_color(image_path=str(img_path), x=10, y=15)
    assert px["hex"] == "#DC141E"

    found = ColorVision.find_color(image_path=str(img_path), target_hex="#DC141E", tolerance=5)
    assert found is not None
    assert (found["x"], found["y"]) == (10, 15)

    anchor = ColorVision.find_multi_color(
        image_path=str(img_path),
        first_hex="#DC141E",
        offsets=[[3, 3, "#0A28E6"]],
        tolerance=5,
    )
    assert anchor is not None
    assert (anchor["x"], anchor["y"]) == (10, 15)

    regions = ColorVision.find_color_regions(image_path=str(img_path), target_hex="#DC141E", tolerance=5, min_area=20)
    assert len(regions) == 1
    assert regions[0]["area"] == 99  # 10*10 minus 1 blue pixel

    # OfflineOCR with mocked RapidOCR engine
    def fake_ocr(_input):
        return (
            [
                ([[10, 20], [90, 20], [90, 45], [10, 45]], "登录系统", 0.98),
                ([[10, 60], [80, 60], [80, 80], [10, 80]], "noise", 0.20),
            ],
            None,
        )

    ocr_res = OfflineOCR.recognize_image(image_path=str(img_path), min_score=0.5, _engine=fake_ocr)
    assert ocr_res["count"] == 1
    assert ocr_res["text"] == "登录系统"
    pos = OfflineOCR.find_text_position(image_path=str(img_path), target_text="登录", _engine=fake_ocr)
    assert pos is not None
    assert pos["center"] == {"x": 50, "y": 32}


def test_phase3_dependency_scanner_and_concurrency():
    from astronverse.control.concurrency import Concurrency
    from astronverse.scheduler.utils.dependency_scanner import scan_dependencies

    code = (
        "import os\n"
        "import json\n"
        "from astronverse.feishu import Feishu\n"
        "import nonexistent_pkg_xyz_999\n"
        "import dmPython\n"
    )
    report = scan_dependencies(source_code=code)
    assert "os" in report["stdlib_imports"]
    assert "astronverse" in report["astron_imports"]
    assert "nonexistent_pkg_xyz_999" in report["missing_modules"]
    assert "dmPython" in report["missing_packages"]

    mapped = Concurrency.parallel_map(items=[1, 2, 3, 4], worker=lambda n: n * n, max_workers=2)
    assert [m["result"] for m in mapped] == [1, 4, 9, 16]
    assert all(m["ok"] for m in mapped)


def test_phase3_cdp_browser_manager_with_mock():
    from astronverse.browser.core.cdp_backend import ControlledBrowserManager

    fake_page = MagicMock()
    fake_page.url = "https://example.com"
    fake_page.title.return_value = "Example"
    fake_page.frames = [MagicMock(), MagicMock()]
    fake_page.evaluate.return_value = 42

    fake_ctx = MagicMock()
    fake_ctx.new_page.return_value = fake_page
    fake_browser = MagicMock()
    fake_browser.new_context.return_value = fake_ctx
    fake_pw = MagicMock()
    fake_pw.chromium.launch.return_value = fake_browser

    class FakeFactory:
        def start(self):
            return fake_pw

    mgr = ControlledBrowserManager()
    sid = mgr.launch(headless=True, disable_images=True, mute_audio=True, _playwright_factory=FakeFactory)
    assert len(mgr.list_sessions()) == 1
    assert mgr.get(sid).page.evaluate("21 * 2") == 42
    assert mgr.close(sid) is True
    assert mgr.list_sessions() == []


# ---------------------------------------------------------------------------
# Phase 4: DM Database, Feishu, DingTalk, WordTemplate
# ---------------------------------------------------------------------------


def test_phase4_database_sqlite_and_dm_enum(tmp_path):
    from astronverse.database import DatabaseType
    from astronverse.database.database import Database

    assert DatabaseType.DM.value == "DM"

    db_file = tmp_path / "test.db"
    conn = Database.connect_database(connect_info={"sqlite_path": str(db_file)}, db_type=DatabaseType.SQLite)
    try:
        Database.execute_sql(database_obj=conn, sql="CREATE TABLE items (id INT, name TEXT)")
        Database.execute_sql(database_obj=conn, sql="INSERT INTO items VALUES (1, 'astron')")
        rows = json.loads(Database.query_sql(database_obj=conn, sql="SELECT id, name FROM items"))
        assert rows == [{"id": 1, "name": "astron"}]
    finally:
        Database.disconnect_database(database_obj=conn)

    with pytest.raises(RuntimeError, match="dmPython"):
        Database.connect_database(
            connect_info={"host": "127.0.0.1", "user": "SYSDBA", "password": "x"},
            db_type=DatabaseType.DM,
        )


def test_phase4_feishu_dingtalk_and_docx_template(tmp_path):
    from astronverse.dingtalk.dingtalk import DingTalk, sign_dingtalk_webhook_url
    from astronverse.feishu.feishu import Feishu, compute_feishu_webhook_sign
    from astronverse.word.wps_compat import WordTemplate

    assert len(compute_feishu_webhook_sign("1700000000", "sec")) > 20
    signed = sign_dingtalk_webhook_url("https://oapi.dingtalk.com/robot/send?access_token=abc", "sec", 1700000000000)
    assert "timestamp=1700000000000" in signed
    assert "sign=" in signed

    mock_resp = MagicMock()
    mock_resp.raise_for_status.return_value = None
    mock_resp.json.return_value = {"code": 0, "data": {"record": {"record_id": "rec_1"}}}
    with patch("astronverse.feishu.feishu.requests.post", return_value=mock_resp):
        created = Feishu.bitable_create_record(
            tenant_access_token="tok",
            app_token="app1",
            table_id="tbl1",
            fields={"Title": "RPA"},
        )
        assert created["record_id"] == "rec_1"

    mock_dt = MagicMock()
    mock_dt.raise_for_status.return_value = None
    mock_dt.json.return_value = {"errcode": 0, "errmsg": "ok"}
    with patch("astronverse.dingtalk.dingtalk.requests.post", return_value=mock_dt):
        dt_res = DingTalk.send_webhook_text(
            webhook_url="https://oapi.dingtalk.com/robot/send?access_token=x",
            content="hi",
            secret="s",
        )
        assert dt_res["errcode"] == 0

    # Minimal DOCX zip template test
    tpl = tmp_path / "tpl.docx"
    out = tmp_path / "out.docx"
    with zipfile.ZipFile(tpl, "w") as zf:
        zf.writestr("word/document.xml", "<w:document><w:body>Hello {{user}} &amp; {{project}}</w:body></w:document>")
    WordTemplate.render_docx_template(
        template_path=str(tpl),
        output_path=str(out),
        replacements={"user": "Alice", "project": "Astron<RPA>"},
    )
    with zipfile.ZipFile(out, "r") as zf:
        xml = zf.read("word/document.xml").decode("utf-8")
    assert "Hello Alice &amp; Astron&lt;RPA&gt;" in xml


# ---------------------------------------------------------------------------
# Phase 5: Open-Source Virtual Desktop Engine Protocol
# ---------------------------------------------------------------------------


def test_phase5_virtual_engine_http_protocol():
    from fastapi.testclient import TestClient

    ve_path = ENGINE_ROOT / "native" / "win-virtual-desktop" / "virtual_engine.py"
    spec = importlib.util.spec_from_file_location("astron_virtual_engine", str(ve_path))
    assert spec is not None
    assert spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    app = mod.create_virtual_engine_app(allowed_python=sys.executable)
    client = TestClient(app)

    alive0 = client.get("/is_alive").json()
    assert alive0["data"]["current_process"]["has_running_process"] is False

    # Reject unauthorized binary
    bad = client.post("/run", json={"exec_python": "/bin/sh", "args": ["-c", "echo hi"]})
    assert bad.status_code == 403

    # Start and kill an allowed Python child process
    started = client.post("/run", json={"args": ["-c", "import time; time.sleep(5)"]})
    assert started.status_code == 200
    assert started.json()["data"]["started"] is True
    assert client.get("/is_alive").json()["data"]["current_process"]["has_running_process"] is True

    killed = client.post("/kill")
    assert killed.status_code == 200
    assert killed.json()["data"]["killed"] is True
    assert client.get("/is_alive").json()["data"]["current_process"]["has_running_process"] is False


# ---------------------------------------------------------------------------
# Milestones 1-3: Offline Store/Console/EXE Packager, AI Canvas Patch, Photoshop, Feishu Docs
# ---------------------------------------------------------------------------


def test_milestone2_offline_store_console_and_exe_packager(tmp_path):
    from astronverse.runner.api import create_standalone_app
    from astronverse.runner.offline_store import LocalScheduleTicker, OfflineWorkspaceStore
    from astronverse.runner.packager import build_standalone_exe_bundle
    from fastapi.testclient import TestClient

    store = OfflineWorkspaceStore(tmp_path / "local.sqlite3")
    sched = store.create_schedule("demo_flow", "Every 10s", interval_seconds=10, init_params={"k": "v"})
    assert len(store.list_schedules()) == 1

    triggered: list[str] = []
    ticker = LocalScheduleTicker(store, lambda s: triggered.append(s.flow_id))
    assert ticker.tick_once(now=sched.next_run_at + 1.0) == 1
    assert triggered == ["demo_flow"]

    store.set_setting("offline_mode", True)
    assert store.get_setting("offline_mode") is True

    app = create_standalone_app(workspace_dir=tmp_path, components_dir=COMPONENTS_DIR)
    client = TestClient(app)
    console = client.get("/console")
    assert console.status_code == 200
    assert "AstronRPA 离线单机控制台" in console.text

    flow_dir = tmp_path / "src_flow"
    flow_dir.mkdir()
    (flow_dir / "main.py").write_text(
        "def run_flow(init_params=None, step_hook=None):\n    return {'ok': True}\n", encoding="utf-8"
    )
    exe_bundle = build_standalone_exe_bundle(flow_dir, tmp_path / "exe_out", app_name="demo_bot", port=18099)
    assert "demo_bot.spec" in exe_bundle["files"]
    assert "build_exe.bat" in exe_bundle["files"]
    assert "serve.py" in exe_bundle["files"]


def test_milestone3_ai_canvas_patch_photoshop_and_feishu_docs(tmp_path):
    from astronverse.feishu.feishu import Feishu
    from astronverse.local_mcp.server import LocalMCPServer
    from astronverse.photoshop.photoshop import Photoshop

    srv = LocalMCPServer(components_dir=COMPONENTS_DIR, experience_db=tmp_path / "exp2.sqlite3")
    assert srv.catalog.get("Photoshop.replace_text_layer") is not None
    assert srv.catalog.get("Feishu.docx_get_raw_content") is not None
    assert srv.catalog.get("Feishu.sheets_write_range") is not None

    # AI canvas semantics + atomic patch
    patch_res = srv.call_tool(
        "astron_canvas_patch",
        {
            "nodes": [],
            "ops": [
                {
                    "action": "add",
                    "node_id": "n1",
                    "atomic_id": "Feishu.docx_get_raw_content",
                    "alias": "读取飞书文档",
                    "args": {"document_id": "doc_123"},
                },
                {
                    "action": "add",
                    "node_id": "n2",
                    "atomic_id": "Photoshop.replace_text_layer",
                    "alias": "替换标题图层",
                    "args": {"layer_name": "Title", "new_text": "Hello"},
                },
                {"action": "toggle", "node_id": "n2", "enabled": False},
                {"action": "move", "node_id": "n2", "index": 0},
            ],
        },
    )
    assert patch_res["isError"] is False
    nodes = patch_res["structuredContent"]["nodes"]
    assert [n["id"] for n in nodes] == ["n2", "n1"]
    assert nodes[0]["disabled"] is True

    # Photoshop mocked document test
    layer = MagicMock()
    layer.name = "Headline"
    layer.visible = True
    layer.textItem = MagicMock(contents="Old")
    fake_doc = MagicMock(artLayers=[layer], layerSets=[])
    assert Photoshop.replace_text_layer(doc=fake_doc, layer_name="Headline", new_text="New") is True
    assert layer.textItem.contents == "New"
    assert Photoshop.toggle_layer_visibility(doc=fake_doc, layer_name="Headline", visible=False) is False
    exported = Photoshop.export_image(doc=fake_doc, output_path=str(tmp_path / "banner.png"), image_format="png")
    assert exported.endswith("banner.png")

    # Feishu Docx & Sheets mocked API test
    mock_get = MagicMock()
    mock_get.raise_for_status.return_value = None
    mock_get.json.return_value = {"code": 0, "data": {"content": "云文档正文", "valueRange": {"values": [["A", "B"]]}}}
    with patch("astronverse.feishu.feishu.requests.get", return_value=mock_get):
        assert Feishu.docx_get_raw_content(tenant_access_token="t", document_id="d1") == "云文档正文"
        assert Feishu.sheets_read_range(tenant_access_token="t", spreadsheet_token="s1", cell_range="Sheet1!A1:B1") == [
            ["A", "B"]
        ]


def test_last_mile_mcp_runtime_schedules_packager_and_browser_inspect(tmp_path):
    from astronverse.browser.core.cdp_backend import ControlledBrowserManager
    from astronverse.local_mcp.catalog import AtomicCatalogBuilder
    from astronverse.local_mcp.server import LocalMCPServer
    from astronverse.runner.api import create_standalone_app
    from fastapi.testclient import TestClient

    catalog = AtomicCatalogBuilder(COMPONENTS_DIR).build()
    app = create_standalone_app(workspace_dir=tmp_path / "ws", catalog=catalog, api_token="tok99")
    client = TestClient(app)
    headers = {"x-astron-token": "tok99"}

    # Import python flow, run via MCP tool `astron_local_run`, check status via `astron_local_status`
    imp = client.post(
        "/local-api/v1/flows/import",
        headers=headers,
        json={
            "flow_id": "mcp-demo",
            "name": "MCP Demo",
            "source_code": (
                "def run_flow(init_params=None, step_hook=None):\n"
                "    return {'echo': (init_params or {}).get('msg', 'ok')}\n"
            ),
        },
    )
    assert imp.status_code == 200

    run_rpc = client.post(
        "/mcp/",
        json={
            "jsonrpc": "2.0",
            "id": 10,
            "method": "tools/call",
            "params": {
                "name": "astron_local_run",
                "arguments": {"flow_id": "mcp-demo", "init_params": {"msg": "hello-mcp"}, "wait": True},
            },
        },
    )
    assert run_rpc.status_code == 200
    run_res = run_rpc.json()["result"]
    assert run_res["isError"] is False
    exec_info = run_res["structuredContent"]
    assert exec_info["state"] == "succeeded"
    assert exec_info["result"] == {"echo": "hello-mcp"}

    status_rpc = client.post(
        "/mcp/",
        json={
            "jsonrpc": "2.0",
            "id": 11,
            "method": "tools/call",
            "params": {
                "name": "astron_local_status",
                "arguments": {"execution_id": exec_info["execution_id"]},
            },
        },
    )
    assert status_rpc.json()["result"]["structuredContent"]["state"] == "succeeded"

    # Offline schedules API CRUD
    c_sched = client.post(
        "/local-api/v1/schedules/create",
        headers=headers,
        json={"flow_id": "mcp-demo", "name": "Every 10s", "interval_seconds": 10},
    )
    assert c_sched.status_code == 200
    sched_id = c_sched.json()["schedule"]["schedule_id"]
    assert client.post("/local-api/v1/schedules/list", headers=headers).json()["count"] == 1
    assert (
        client.post("/local-api/v1/schedules/delete", headers=headers, json={"schedule_id": sched_id}).status_code
        == 200
    )

    # Standalone EXE bundle export API
    pkg_res = client.post(
        "/local-api/v1/flows/package",
        headers=headers,
        json={"flow_id": "mcp-demo", "app_name": "mcp_demo_app", "port": 18099, "compile_exe": False},
    )
    assert pkg_res.status_code == 200
    pkg = pkg_res.json()["package"]
    assert Path(pkg["spec_file"]).is_file()
    assert Path(pkg["build_script"]).is_file()

    # Controlled browser inspect via MCP
    fake_loc = MagicMock()
    fake_loc.count.return_value = 2
    fake_page = MagicMock()
    fake_page.url = "https://astron.local"
    fake_page.frames = [MagicMock(), MagicMock(), MagicMock()]
    fake_page.locator.return_value = fake_loc
    fake_page.evaluate.return_value = "AstronOK"
    fake_ctx = MagicMock()
    fake_ctx.new_page.return_value = fake_page
    fake_browser = MagicMock()
    fake_browser.new_context.return_value = fake_ctx
    fake_pw = MagicMock()
    fake_pw.chromium.launch.return_value = fake_browser

    class _FakePW:
        def start(self):
            return fake_pw

    bmgr = ControlledBrowserManager()
    sid = bmgr.launch(headless=True, _playwright_factory=_FakePW)
    mcp_srv = LocalMCPServer(catalog=catalog, experience_db=tmp_path / "exp3.sqlite3", browser_manager=bmgr)
    assert mcp_srv.call_tool("astron_browser_inspect", {"action": "list"})["structuredContent"]["count"] == 1
    loc_r = mcp_srv.call_tool(
        "astron_browser_inspect", {"action": "validate_locator", "session_id": sid, "selector": ".btn"}
    )["structuredContent"]
    assert loc_r["valid"] is True
    assert loc_r["count"] == 2
    assert (
        mcp_srv.call_tool("astron_browser_inspect", {"action": "count_iframes", "session_id": sid})[
            "structuredContent"
        ]["iframe_count"]
        == 2
    )
    assert (
        mcp_srv.call_tool("astron_browser_inspect", {"action": "eval_js", "session_id": sid, "script": "1+1"})[
            "structuredContent"
        ]["result"]
        == "AstronOK"
    )
    bmgr.close(sid)


def test_offline_designer_dingtalk_stream_wps_online_and_executor_pause(tmp_path):
    from astronverse.dingtalk.stream_trigger import DingTalkStream, DingTalkStreamRouter
    from astronverse.executor.debug.bdb import CustomBdb
    from astronverse.local_mcp.catalog import AtomicCatalogBuilder
    from astronverse.runner.api import create_standalone_app
    from astronverse.word.wps_online import WpsOnline
    from fastapi.testclient import TestClient

    catalog = AtomicCatalogBuilder(COMPONENTS_DIR).build()
    assert catalog.get("DingTalkStream.parse_bot_message_event") is not None
    assert catalog.get("WpsOnline.read_sheet_values") is not None

    # 1. Zero-Docker Offline Designer API (projects & processes CRUD in SQLite)
    app = create_standalone_app(workspace_dir=tmp_path / "offline_ws", catalog=catalog)
    client = TestClient(app)

    cfg = client.get("/local-api/v1/offline/config").json()
    assert cfg["code"] == "0000"
    assert cfg["data"]["offline_standalone_mode"] is True

    created = client.post(
        "/local-api/v1/offline/projects/create",
        json={"name": "离线财务对账", "description": "无需Docker"},
    ).json()["data"]
    robot_id = created["robotId"]

    saved = client.post(
        f"/local-api/v1/offline/projects/{robot_id}/process/save",
        json={"processId": "main", "name": "主流程", "nodes": [{"id": "n1", "key": "WpsOnline.get_file_meta"}]},
    ).json()
    assert saved["data"]["nodeCount"] == 1

    procs = client.get(f"/local-api/v1/offline/projects/{robot_id}/processes").json()["data"]
    assert len(procs) == 1
    assert procs[0]["nodes"][0]["key"] == "WpsOnline.get_file_meta"

    assert (
        client.post(
            "/local-api/v1/offline/projects/rename", json={"robotId": robot_id, "newName": "已重命名"}
        ).status_code
        == 200
    )
    listed = client.post("/local-api/v1/offline/projects/list", json={"name": "重命名"}).json()["data"]
    assert listed["total"] == 1
    assert client.post("/local-api/v1/offline/projects/delete", json={"robotId": robot_id}).status_code == 200

    # 2. DingTalk Stream router & event normalization
    received = []
    router = DingTalkStreamRouter()
    router.on("/v1.0/im/bot/messages/get", lambda ev: received.append(ev) or "handled")
    out = router.dispatch("/v1.0/im/bot/messages/get", {"text": {"content": " 触发日报 "}, "senderNick": "张三"})
    assert out[0]["ok"] is True
    assert len(received) == 1
    norm = DingTalkStream.parse_bot_message_event(
        event_payload={"msgId": "m1", "conversationId": "c1", "senderNick": "张三", "text": {"content": " 触发日报 "}}
    )
    assert norm["text"] == "触发日报"
    assert norm["sender_nick"] == "张三"

    # 3. WPS Online mocked OpenAPI
    mock_get = MagicMock()
    mock_get.raise_for_status.return_value = None
    mock_get.json.return_value = {"code": 0, "data": {"name": "Q4预算.xlsx", "values": [["项目", "金额"]]}}
    with patch("astronverse.word.wps_online.requests.get", return_value=mock_get):
        meta = WpsOnline.get_file_meta(access_token="tok", file_id="f1")
        assert meta["name"] == "Q4预算.xlsx"
        vals = WpsOnline.read_sheet_values(access_token="tok", file_id="f1", sheet_id="s1", cell_range="A1:B1")
        assert vals == [["项目", "金额"]]

    # 4. Original astronverse-executor CustomBdb runtime pause/resume checkpoint
    proj_dir = tmp_path / "exec_proj"
    proj_dir.mkdir()
    bdb_inst = CustomBdb(project_dir=str(proj_dir), ext_dir=str(proj_dir), notify=lambda *a, **k: None, err_handler=str)
    bdb_inst.cmd_pause()
    assert bdb_inst.paused is True
    resumed_flag = []

    def _worker():
        bdb_inst.pause_checkpoint()
        resumed_flag.append(True)

    t = threading.Thread(target=_worker, daemon=True)
    t.start()
    time.sleep(0.05)
    assert resumed_flag == []
    bdb_inst.cmd_continue()
    t.join(timeout=2.0)
    assert resumed_flag == [True]
    assert bdb_inst.paused is False


def test_deep_water_cdp_mcp_repair_captcha_verticals_and_schedule_alerts(tmp_path):
    from astronverse.browser.core.cdp_backend import ControlledBrowser, ControlledBrowserManager
    from astronverse.dingtalk.dingtalk import DingTalk
    from astronverse.feishu.feishu import Feishu
    from astronverse.local_mcp.catalog import AtomicCatalogBuilder
    from astronverse.local_mcp.server import LocalMCPServer
    from astronverse.photoshop.photoshop import Photoshop
    from astronverse.runner.offline_store import LocalScheduleTicker, OfflineWorkspaceStore
    from astronverse.runner.runtime import LocalExecutionManager, LocalFlowRepository
    from astronverse.vision.offline_ocr import OfflineOCR
    from astronverse.word.wps_online import WpsOnline
    from PIL import Image

    # 1. Deep CDP browser features (response capture, redirect/mock, init script, emulation, human click)
    captured_handlers = {}
    fake_page = MagicMock()
    fake_page.url = "https://shop.local"
    fake_page.on.side_effect = lambda ev, fn: captured_handlers.__setitem__(ev, fn)
    fake_page.locator.return_value.first.bounding_box.return_value = {"x": 100, "y": 200, "width": 80, "height": 40}
    fake_ctx = MagicMock()
    fake_ctx.new_page.return_value = fake_page
    fake_browser = MagicMock()
    fake_browser.new_context.return_value = fake_ctx
    fake_pw = MagicMock()
    fake_pw.chromium.launch.return_value = fake_browser

    class _FakePW:
        def start(self):
            return fake_pw

    mgr = ControlledBrowserManager()
    sid = mgr.launch(
        headless=True,
        user_agent="AstronBot/1.0",
        init_script="Object.defineProperty(navigator,'webdriver',{get:()=>false})",
        _playwright_factory=_FakePW,
    )
    assert fake_ctx.add_init_script.called
    mgr.enable_response_capture(sid, url_pattern="/api/live")
    fake_resp = MagicMock(url="https://shop.local/api/live/chat", status=200)
    fake_resp.text.return_value = '{"user":"u1","msg":"hi"}'
    captured_handlers["response"](fake_resp)
    popped = mgr.pop_captured_responses(sid, clear=True)
    assert len(popped) == 1
    assert popped[0]["status"] == 200
    assert mgr.add_url_redirect(sid, "**/ad.js", mock_body="/*blocked*/")["mode"] == "mock"

    with patch("astronverse.browser.core.cdp_backend._DEFAULT_MANAGER", mgr):
        dev = ControlledBrowser.emulate_device(session_id=sid, width=390, height=844, latitude=31.23, longitude=121.47)
        assert dev["geolocation"]["latitude"] == 31.23
        pt = ControlledBrowser.human_click(session_id=sid, selector="#buy", jitter_px=3, move_steps=5)
        assert 137.0 <= pt["x"] <= 143.0
        assert 217.0 <= pt["y"] <= 223.0
    mgr.close(sid)

    # 2. Deep MCP tools (diagnose_chain, latest_failure, repair_step, variables, visual_validate, truncation guard)
    catalog = AtomicCatalogBuilder(COMPONENTS_DIR).build()
    repo = LocalFlowRepository(tmp_path / "flows")
    repo.import_python_flow(
        flow_id="boom",
        name="Boom",
        source_code="def run_flow(init_params=None, step_hook=None):\n    raise RuntimeError('selector timeout')\n",
    )
    exec_mgr = LocalExecutionManager(repo=repo, catalog=catalog, log_dir=tmp_path / "logs")
    exec_mgr.start("boom", wait=True)

    srv = LocalMCPServer(
        catalog=catalog,
        experience_db=tmp_path / "exp_deep.sqlite3",
        execution_manager=exec_mgr,
        flow_repo=repo,
        max_response_bytes=4096,
    )
    diag = srv.call_tool("astron_diagnose_chain")["structuredContent"]
    assert diag["status"] == "ok"
    assert diag["stored_flows"] == 1

    fail_info = srv.call_tool("astron_execution_latest_failure")["structuredContent"]
    assert fail_info["found"] is True
    assert "selector timeout" in fail_info["failure"]["error"]

    repaired = srv.call_tool(
        "astron_canvas_repair_step",
        {
            "nodes": [{"id": "s1", "atomic_id": "ControlledBrowser.human_click", "args": {"selector": "#old"}}],
            "failed_node_id": "s1",
            "replacement_args": {"selector": "#new"},
            "record_symptom": "selector timeout",
            "record_remedy": "use #new selector",
        },
    )["structuredContent"]
    assert repaired["after"]["args"]["selector"] == "#new"
    assert len(srv.experience.query(keyword="selector timeout")) == 1

    vars_r = srv.call_tool(
        "astron_flow_variables",
        {
            "variables": [{"name": "url", "type": "Str", "default": "a"}],
            "action": "rename",
            "name": "url",
            "new_name": "target_url",
        },
    )["structuredContent"]
    assert vars_r["renamed"] is True
    assert vars_r["variables"][0]["name"] == "target_url"

    img_path = tmp_path / "dot.png"
    img = Image.new("RGB", (20, 20), (0, 0, 0))
    img.putpixel((5, 7), (255, 0, 0))
    img.save(img_path)
    vis = srv.call_tool("astron_visual_validate", {"image_path": str(img_path), "target_hex": "#FF0000"})[
        "structuredContent"
    ]
    assert vis["matched"] is True
    assert vis["location"]["x"] == 5

    # 3. Offline captcha OCR + WeChat local OCR (with RapidOCR fallback) + expanded vertical office atomics
    cap_txt = OfflineOCR.recognize_captcha(image_path=str(img_path), _classifier=lambda b: " 7K9P ")
    assert cap_txt == "7K9P"

    wx_ocr = OfflineOCR.recognize_wechat_ocr(
        image_path=str(img_path),
        _wechat_runner=lambda p, o, w: {
            "ocrResult": [
                {
                    "text": "发票金额 1280.00",
                    "rate": 0.99,
                    "location": {"left": 10, "top": 20, "right": 90, "bottom": 40},
                }
            ]
        },
    )
    assert wx_ocr["engine"] == "wechat_ocr"
    assert wx_ocr["text"] == "发票金额 1280.00"
    assert wx_ocr["blocks"][0]["center"] == {"x": 50, "y": 30}

    wx_fb = OfflineOCR.recognize_wechat_ocr(
        image_path=str(img_path),
        fallback_to_rapidocr=True,
        _rapid_engine=lambda _img: ([[[[0, 0], [10, 0], [10, 10], [0, 10]], "FallbackOK", 0.95]], None),
    )
    assert wx_fb["engine"] == "rapidocr_fallback"
    assert wx_fb["text"] == "FallbackOK"

    mock_ok = MagicMock()
    mock_ok.raise_for_status.return_value = None
    mock_ok.json.return_value = {
        "code": 0,
        "errcode": 0,
        "data": {"deleted": True, "url": "https://wps.cn/pdf/1"},
        "result": {"userid": "u_88"},
        "process_instance": {"status": "COMPLETED"},
    }
    with (
        patch("astronverse.feishu.feishu.requests.delete", return_value=mock_ok),
        patch("astronverse.feishu.feishu.requests.post", return_value=mock_ok),
        patch("astronverse.dingtalk.dingtalk.requests.post", return_value=mock_ok),
        patch("astronverse.word.wps_online.requests.post", return_value=mock_ok),
    ):
        assert (
            Feishu.bitable_delete_record(tenant_access_token="t", app_token="a", table_id="tb", record_id="r1") is True
        )
        assert Feishu.send_interactive_card(webhook_url="https://open.feishu.cn/hook", card={"header": {}})["code"] == 0
        assert DingTalk.get_user_by_mobile(access_token="t", mobile="13800000000") == "u_88"
        assert DingTalk.get_approval_instance(access_token="t", process_instance_id="pi1")["status"] == "COMPLETED"
        assert WpsOnline.export_document_pdf(access_token="t", file_id="f1")["url"].endswith("/pdf/1")

    layer = MagicMock()
    layer.name = "Title"
    layer.textItem = MagicMock(contents="")
    fake_ps_doc = MagicMock(artLayers=[layer], layerSets=[])
    outs = Photoshop.batch_render_templates(
        doc=fake_ps_doc,
        rows=[{"filename": "p1", "Title": "Sale 1"}, {"filename": "p2", "Title": "Sale 2"}],
        output_dir=str(tmp_path / "ps_out"),
    )
    assert len(outs) == 2

    # 4. Schedule window / catch-up / webhook failure alert
    store = OfflineWorkspaceStore(tmp_path / "sched.sqlite3")
    sched = store.create_schedule(
        flow_id="boom",
        name="日报定时",
        interval_seconds=10,
        weekdays=[1, 2, 3, 4, 5],
        run_hours=[9],
        must_run=True,
        use_virtual_desktop=True,
        notify_webhook_url="https://open.feishu.cn/open-apis/bot/v2/hook/demo",
    )
    assert sched.use_virtual_desktop is True
    alerts = []

    def _fake_post(url, json=None, timeout=10):
        alerts.append((url, json))
        return MagicMock(status_code=200)

    ticker = LocalScheduleTicker(
        store,
        trigger_fn=lambda s: (_ for _ in ()).throw(RuntimeError("boom-err")),
        http_post=_fake_post,
    )
    fired = ticker.tick_once(now=sched.next_run_at + 15)
    assert fired == 1
    assert len(alerts) == 1
    assert "boom-err" in alerts[0][1]["content"]["text"]


def test_full_parity_queue_callback_ui_designer_cdp_cookies_preflight_hotkeys(tmp_path):
    from astronverse.browser.core.cdp_backend import ControlledBrowser, ControlledBrowserManager
    from astronverse.local_mcp.catalog import AtomicCatalogBuilder
    from astronverse.local_mcp.server import LocalMCPServer
    from astronverse.runner.api import create_standalone_app
    from astronverse.runner.packager import build_standalone_exe_bundle, preflight_package_check
    from astronverse.runner.runtime import LocalExecutionManager, LocalFlowRepository
    from astronverse.scheduler.utils.dependency_scanner import scan_dependencies
    from fastapi.testclient import TestClient

    catalog = AtomicCatalogBuilder(COMPONENTS_DIR).build()

    # 1. Queue mode, return_params filtering, callback_url, multi_run=False, trigger metadata
    callbacks = []

    def _fake_cb(url, json=None, timeout=15):
        callbacks.append((url, json))
        return MagicMock(status_code=200)

    repo = LocalFlowRepository(tmp_path / "flows")
    repo.import_python_flow(
        flow_id="queued-flow",
        name="Queued Flow",
        source_code=(
            "import time\n"
            "def run_flow(init_params=None, step_hook=None):\n"
            "    time.sleep(float((init_params or {}).get('delay', 0.05)))\n"
            "    return {'keep': (init_params or {}).get('tag'), 'secret': 'hidden'}\n"
        ),
    )
    mgr = LocalExecutionManager(repo=repo, catalog=catalog, log_dir=tmp_path / "logs", http_post=_fake_cb)

    r1 = mgr.start(
        "queued-flow",
        init_params={"delay": 0.12, "tag": "first"},
        wait=False,
        multi_run=False,
        queue_mode=False,
        callback_url="https://biz.local/cb",
        return_params=["keep"],
        use_virtual_desktop=True,
        trigger_type="hotkey",
        trigger_name="ALT+F5",
    )
    with pytest.raises(RuntimeError, match="multi_run"):
        mgr.start("queued-flow", init_params={"tag": "dup"}, multi_run=False, queue_mode=False)

    r2 = mgr.start(
        "queued-flow",
        init_params={"delay": 0.02, "tag": "second"},
        wait=True,
        multi_run=False,
        queue_mode=True,
        return_params=["keep"],
    )
    assert r2.queued is True
    assert r2.result == {"keep": "second"}
    assert "secret" not in r2.result
    assert r1.use_virtual_desktop is True
    assert r1.trigger_type == "hotkey"
    assert len(callbacks) == 1
    assert callbacks[0][0] == "https://biz.local/cb"

    # 2. AI Custom Dialog UI Designer + Desktop Inspect + Packager Preflight MCP tools (24 tools total)
    mcp = LocalMCPServer(
        catalog=catalog,
        experience_db=tmp_path / "exp_full.sqlite3",
        flow_repo=repo,
        desktop_provider=lambda: [{"handle": 101, "title": "记事本 - demo.txt", "class_name": "Notepad"}],
    )
    tools_list = mcp.handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
    assert len(tools_list) >= 24

    assert mcp.call_tool("astron_ui_catalog")["structuredContent"]["count"] >= 10
    ui_res = mcp.call_tool(
        "astron_ui_patch",
        {
            "ops": [
                {"action": "set_window", "title": "登录表单", "width": 480},
                {"action": "create", "id": "u", "type": "input", "label": "用户名", "bind": "username"},
                {"action": "create", "id": "p", "type": "password", "label": "密码", "bind": "password"},
                {"action": "align", "mode": "stack_vertical", "gap": 16},
            ]
        },
    )["structuredContent"]
    assert ui_res["spec"]["window"]["title"] == "登录表单"
    assert len(ui_res["spec"]["components"]) == 2
    snap = mcp.call_tool("astron_ui_snapshot", {"spec": ui_res["spec"], "query": "密码"})["structuredContent"]
    assert snap["matched_count"] == 1

    desk = mcp.call_tool("astron_desktop_inspect", {"title_contains": "记事本"})["structuredContent"]
    assert desk["count"] == 1
    assert desk["windows"][0]["class_name"] == "Notepad"

    # 3. Controlled Browser dialog, popup, cookie, highlight atomics
    events = {}
    fake_page = MagicMock()
    fake_page.on.side_effect = lambda ev, fn: events.__setitem__(ev, fn)
    fake_page.evaluate.return_value = 3
    fake_ctx = MagicMock()
    fake_ctx.new_page.return_value = fake_page
    fake_ctx.cookies.return_value = [{"name": "sid", "value": "123"}]
    fake_browser = MagicMock()
    fake_browser.new_context.return_value = fake_ctx
    fake_pw = MagicMock()
    fake_pw.chromium.launch.return_value = fake_browser

    class _FakePW2:
        def start(self):
            return fake_pw

    bmgr = ControlledBrowserManager()
    sid = bmgr.launch(headless=True, _playwright_factory=_FakePW2)
    with patch("astronverse.browser.core.cdp_backend._DEFAULT_MANAGER", bmgr):
        ControlledBrowser.handle_js_dialog(session_id=sid, accept=True, prompt_text="ok")
        fake_dlg = MagicMock()
        events["dialog"](fake_dlg)
        fake_dlg.accept.assert_called_once_with("ok")

        ControlledBrowser.set_popup_policy(session_id=sid, allow_popups=False)
        fake_pop = MagicMock()
        events["popup"](fake_pop)
        fake_pop.close.assert_called_once()

        assert ControlledBrowser.manage_cookies(session_id=sid, action="get")[0]["name"] == "sid"
        assert ControlledBrowser.manage_cookies(session_id=sid, action="clear")["cleared"] is True
        assert ControlledBrowser.highlight_selector(session_id=sid, selector=".item") == 3
    bmgr.close(sid)

    # 4. Dependency incremental hash cache + Packager preflight & fast host-reuse + Hotkeys & Autostart API
    scan_dir = tmp_path / "proj_scan"
    scan_dir.mkdir()
    (scan_dir / "main.py").write_text("import playwright\nimport os\n", encoding="utf-8")
    s1 = scan_dependencies(target_path=scan_dir)
    s2 = scan_dependencies(target_path=scan_dir)
    assert s1["cache_hit"] is False
    assert s2["cache_hit"] is True

    pf = preflight_package_check(scan_dir)
    assert pf["uses_browser"] is True

    fake_host = tmp_path / "astron_runner_host.exe"
    fake_host.write_bytes(b"MZ-DUMMY-HOST")
    pkg = build_standalone_exe_bundle(
        flow_dir=repo.get_flow_dir("queued-flow"),
        output_dir=tmp_path / "fast_pkg",
        app_name="fast_app",
        run_as_admin=True,
        auto_run=True,
        delay_seconds=5,
        finish_exit=True,
        prebuilt_host_exe=fake_host,
    )
    assert pkg["packaging_mode"] == "prebuilt_host_reuse"
    assert Path(pkg["compiled_output"]).is_file()
    assert "run_as_admin=true" in Path(pkg["start_ini"]).read_text(encoding="utf-8")

    app = create_standalone_app(workspace_dir=tmp_path / "full_ws", catalog=catalog)
    client = TestClient(app)
    assert (
        client.post("/local-api/v1/hotkeys/bind", json={"hotkey": "alt+f5", "flow_id": "queued-flow"}).status_code
        == 200
    )
    assert client.post("/local-api/v1/hotkeys/list").json()["hotkeys"][0]["hotkey"] == "ALT+F5"
    assert client.post("/local-api/v1/hotkeys/delete", json={"hotkey": "ALT+F5"}).status_code == 200
    assert (
        client.post("/local-api/v1/settings/autostart", json={"enabled": True, "delay_seconds": 10}).status_code == 200
    )
    assert client.get("/local-api/v1/settings/autostart").json()["autostart"]["enabled"] is True


def test_100_percent_updater_retention_robot_agent_share_and_browser_polish(tmp_path):
    import hashlib

    from astronverse.browser.core.cdp_backend import ControlledBrowser, ControlledBrowserManager
    from astronverse.local_mcp.catalog import AtomicCatalogBuilder
    from astronverse.runner.api import create_standalone_app
    from astronverse.runner.packager import export_share_archive, import_share_archive
    from astronverse.runner.runtime import LocalExecutionManager, LocalFlowRepository
    from astronverse.runner.updater import StandaloneAutoUpdater
    from fastapi.testclient import TestClient

    # 1. StandaloneAutoUpdater: delta update + SHA-256 mismatch atomic rollback
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "main.py").write_bytes(b"v1-original")
    new_bytes = b"v2-updated-script"
    new_sha = hashlib.sha256(new_bytes).hexdigest()

    def _mock_get(url, timeout=20):
        resp = MagicMock()
        if url.endswith("/bad_manifest.json"):
            resp.json.return_value = {
                "version": "2.0.1",
                "files": [{"path": "main.py", "sha256": "0" * 64, "url": "https://cdn.local/main.py"}],
            }
        elif url.endswith("/manifest.json"):
            resp.json.return_value = {
                "version": "2.0.0",
                "files": [{"path": "main.py", "sha256": new_sha, "url": "https://cdn.local/main.py"}],
            }
        else:
            resp.content = new_bytes
        return resp

    updater = StandaloneAutoUpdater(bundle, http_get=_mock_get)
    up_res = updater.check_and_apply("https://cdn.local/manifest.json")
    assert up_res["updated_files"] == ["main.py"]
    assert (bundle / "main.py").read_bytes() == new_bytes

    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        updater.check_and_apply("https://cdn.local/bad_manifest.json")
    assert (bundle / "main.py").read_bytes() == new_bytes

    # 2. Execution log retention policy (keep latest N records)
    catalog = AtomicCatalogBuilder(COMPONENTS_DIR).build()
    repo = LocalFlowRepository(tmp_path / "ret_flows")
    repo.import_python_flow(
        flow_id="quick",
        name="Quick",
        source_code="def run_flow(init_params=None, step_hook=None):\n    return {'ok': True}\n",
    )
    log_dir = tmp_path / "ret_logs"
    exec_mgr = LocalExecutionManager(repo=repo, catalog=catalog, log_dir=log_dir, max_log_records=2)
    for _ in range(4):
        exec_mgr.start("quick", wait=True)
        time.sleep(0.02)
    assert len(list(log_dir.glob("*.json"))) == 2

    # 3. Portable .astron share archive (with hide_source=True bytecode-only export)
    share_zip = tmp_path / "quick.astron"
    exported = export_share_archive(repo.get_flow_dir("quick"), share_zip, hide_source=True)
    assert "main.pyc" in exported["files"]
    assert "main.py" not in exported["files"]
    imported = import_share_archive(share_zip, tmp_path / "quick_restored")
    assert "main.pyc" in imported["files"]

    # 4. Embedded Local AI Agent & IM Robot Gateway endpoints
    app = create_standalone_app(workspace_dir=tmp_path / "agent_ws", catalog=catalog)
    client = TestClient(app)
    client.post(
        "/local-api/v1/flows/import",
        json={
            "flow_id": "bot-flow",
            "name": "Bot Flow",
            "source_code": "def run_flow(init_params=None, step_hook=None):\n    return {'hi': 1}\n",
        },
    )
    diag_chat = client.post("/local-api/v1/agent/chat", json={"message": "诊断"}).json()
    assert diag_chat["ok"] is True
    assert "链路正常" in diag_chat["reply"]

    run_chat = client.post(
        "/local-api/v1/agent/chat",
        json={"session_id": diag_chat["session_id"], "message": "运行 bot-flow"},
    ).json()
    assert "succeeded" in run_chat["reply"]
    assert client.post("/local-api/v1/agent/apps/list").json()["count"] == 1
    assert client.get("/local-api/v1/agent/attachments/directory").json()["ok"] is True
    assert (
        client.post("/local-api/v1/flows/share/export", json={"flow_id": "bot-flow", "hide_source": False}).status_code
        == 200
    )

    # 5. Browser polish atomics (disable_context_menu & save_html_page)
    fake_page = MagicMock()
    fake_page.content.return_value = "<html><body>Astron100</body></html>"
    fake_ctx = MagicMock()
    fake_ctx.new_page.return_value = fake_page
    fake_browser = MagicMock()
    fake_browser.new_context.return_value = fake_ctx
    fake_pw = MagicMock()
    fake_pw.chromium.launch.return_value = fake_browser

    class _FakePW3:
        def start(self):
            return fake_pw

    bmgr = ControlledBrowserManager()
    sid = bmgr.launch(headless=True, _playwright_factory=_FakePW3)
    with patch("astronverse.browser.core.cdp_backend._DEFAULT_MANAGER", bmgr):
        assert ControlledBrowser.disable_context_menu(session_id=sid) is True
        saved_html = ControlledBrowser.save_html_page(session_id=sid, output_path=str(tmp_path / "page.html"))
        assert "Astron100" in Path(saved_html).read_text(encoding="utf-8")
    bmgr.close(sid)

    # 6. WeCom (企业微信) 30th component package
    from astronverse.wecom.wecom import WeCom

    assert catalog.get("WeCom.send_webhook_text") is not None
    assert catalog.get("WeCom.get_approval_detail") is not None
    assert len(catalog.list_components()) >= 30

    mock_wx = MagicMock()
    mock_wx.raise_for_status.return_value = None
    mock_wx.json.return_value = {
        "errcode": 0,
        "errmsg": "ok",
        "access_token": "wx_tok_1",
        "userid": "zhangsan",
        "info": {"sp_status": 2},
    }
    with (
        patch("astronverse.wecom.wecom.requests.get", return_value=mock_wx),
        patch("astronverse.wecom.wecom.requests.post", return_value=mock_wx),
    ):
        assert WeCom.get_access_token(corp_id="c1", corp_secret="s1") == "wx_tok_1"
        assert (
            WeCom.send_webhook_text(webhook_url="https://qyapi.weixin.qq.com/cgi-bin/webhook/send", content="hi")[
                "errcode"
            ]
            == 0
        )
        assert (
            WeCom.send_webhook_markdown(
                webhook_url="https://qyapi.weixin.qq.com/cgi-bin/webhook/send", markdown_content="# ok"
            )["errcode"]
            == 0
        )
        assert WeCom.send_app_message(access_token="wx_tok_1", agent_id=1001, content="hello")["errcode"] == 0
        assert WeCom.get_userid_by_mobile(access_token="wx_tok_1", mobile="13800000000") == "zhangsan"
        assert WeCom.get_approval_detail(access_token="wx_tok_1", sp_no="202612230001")["sp_status"] == 2


# ---------------------------------------------------------------------------
# Wave 1 (P0-1): Workflow DSL, Static Checker, Copilot Commands, Approval Policy, Wiki DB
# ---------------------------------------------------------------------------


def test_wave1_dsl_compiler_static_checker_and_copilot_commands(tmp_path):
    from astronverse.local_mcp.approval_policy import (
        ApprovalDecision,
        BoundedOutputCapture,
        FileMutationGuard,
        RiskTier,
        ToolApprovalPolicy,
    )
    from astronverse.local_mcp.server import LocalMCPServer

    srv = LocalMCPServer(
        components_dir=COMPONENTS_DIR,
        experience_db=tmp_path / "exp_w1.sqlite3",
        wiki_db=tmp_path / "wiki_w1.db",
    )

    # 1. Verify tools/list exposes all 33 tools and new astron://dsl/guide resource
    tools_reply = srv.handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert tools_reply is not None
    tool_names = {t["name"] for t in tools_reply["result"]["tools"]}
    assert len(tool_names) >= 33
    assert "astron_dsl_guide" in tool_names
    assert "astron_dsl_compile" in tool_names
    assert "astron_copilot_appreview" in tool_names
    assert "astron_wiki_search" in tool_names
    assert "astron_policy_evaluate" in tool_names

    dsl_guide_res = srv.read_resource("astron://dsl/guide")
    assert "Workflow DSL v1.0 Guide" in dsl_guide_res["contents"][0]["text"]

    # 2. Workflow DSL guide + compile + decompile round-trip
    guide_res = srv.call_tool("astron_dsl_guide", {"components": ["astronverse-feishu"], "max_chars": 4000})
    assert guide_res["isError"] is False
    assert "Feishu.docx_get_raw_content" in guide_res["content"][0]["text"]

    good_dsl = """
version: "1.0"
id: feishu_sync_demo
name: 飞书文档同步示例
vars:
  feishu_token:
    type: Str
    secret: true
  doc_id:
    type: Str
    default: doc_001
steps:
  - id: s1
    name: 读取云文档
    use: Feishu.docx_get_raw_content
    with:
      tenant_access_token: "${feishu_token}"
      document_id: "${doc_id}"
    out: doc_text
    on_error: retry
    retries: 2
returns:
  - doc_text
"""
    comp_res = srv.call_tool("astron_dsl_compile", {"dsl_text": good_dsl, "emit_python": True})
    assert comp_res["isError"] is False
    compiled = comp_res["structuredContent"]
    assert compiled["valid"] is True
    assert "Feishu.docx_get_raw_content" in compiled["code"]
    assert len(compiled["canvas_nodes"]) == 1

    decomp_res = srv.call_tool("astron_dsl_decompile", {"flow": compiled["flow"]})
    assert decomp_res["isError"] is False
    assert "use: Feishu.docx_get_raw_content" in decomp_res["structuredContent"]["dsl"]

    # 3. Static flow checker & Copilot appreview: catch hardcoded secrets + missing retries
    insecure_dsl = """
version: "1.0"
id: bad_flow
name: 不安全流程
vars:
  unused_var: hello
steps:
  - id: s1
    use: Feishu.docx_get_raw_content
    with:
      tenant_access_token: "cli_hardcoded_secret_999"
      document_id: "doc_002"
    out: body
"""
    bad_review = srv.call_tool("astron_copilot_appreview", {"dsl_text": insecure_dsl})
    assert bad_review["isError"] is False
    bad_payload = bad_review["structuredContent"]
    assert bad_payload["approved_for_release"] is False
    sec_codes = {f["code"] for f in bad_payload["report"]["security_findings"]}
    rel_codes = {f["code"] for f in bad_payload["report"]["reliability_findings"]}
    assert "HARDCODED_SECRET_ARG" in sec_codes
    assert "MISSING_ERROR_RECOVERY" in rel_codes

    good_review = srv.call_tool("astron_copilot_appreview", {"dsl_text": good_dsl})
    assert good_review["isError"] is False
    assert good_review["structuredContent"]["approved_for_release"] is True
    assert good_review["structuredContent"]["report"]["grade"] == "A"

    # 4. Copilot spec & explain
    spec_res = srv.call_tool("astron_copilot_spec", {"requirement": "读取飞书多维表并发送企业微信通知"})
    assert spec_res["isError"] is False
    spec_data = spec_res["structuredContent"]
    assert "astronverse-feishu" in spec_data["recommended_components"]
    assert "astronverse-wecom" in spec_data["recommended_components"]
    assert "steps:" in spec_data["dsl_skeleton"]

    explain_res = srv.call_tool("astron_copilot_explain", {"dsl_text": good_dsl})
    assert explain_res["isError"] is False
    exp_data = explain_res["structuredContent"]
    assert exp_data["step_count"] == 1
    assert "s1:Feishu.docx_get_raw_content" in exp_data["external_effects"]
    assert "飞书文档同步示例" in exp_data["markdown"]

    # 5. Offline SQLite FTS5 wiki.db search (guides + atomics)
    wiki_res = srv.call_tool("astron_wiki_search", {"query": "kwargs BizException", "category": "guide"})
    assert wiki_res["isError"] is False
    wiki_data = wiki_res["structuredContent"]
    assert wiki_data["count"] >= 1
    assert wiki_data["stats"]["total_docs"] > 380

    wiki_atomic = srv.call_tool("astron_wiki_search", {"query": "docx_get_raw_content", "category": "atomic"})
    assert wiki_atomic["isError"] is False
    assert wiki_atomic["structuredContent"]["count"] >= 1

    # 6. Tiered ToolApprovalPolicy + FileMutationGuard + BoundedOutputCapture
    allowed_dir = tmp_path / "safe_ws"
    allowed_dir.mkdir()
    strict_policy = ToolApprovalPolicy.strict_default(allowed_roots=[allowed_dir])
    strict_srv = LocalMCPServer(
        catalog=srv.catalog,
        experience_db=tmp_path / "exp_strict.sqlite3",
        wiki_db=tmp_path / "wiki_strict.db",
        approval_policy=strict_policy,
    )

    # Read-only tool allowed
    ro_eval = strict_srv.call_tool("astron_policy_evaluate", {"tool_name": "astron_catalog_list"})
    assert ro_eval["structuredContent"]["decision"] == ApprovalDecision.ALLOW.value
    assert ro_eval["structuredContent"]["risk_tier"] == RiskTier.READ_ONLY.value

    # Live flow execution blocked without _approved=True under strict policy
    blocked_run = strict_srv.call_tool("astron_local_run", {"flow_id": "demo"})
    assert blocked_run["isError"] is True
    assert blocked_run["structuredContent"]["approval"]["decision"] == ApprovalDecision.REQUIRE_APPROVAL.value

    # FileMutationGuard blocks workspace escape & sensitive files
    guard = FileMutationGuard([allowed_dir])
    ok_inside, _ = guard.check_path(allowed_dir / "flow.yaml")
    ok_escape, _ = guard.check_path(tmp_path / "outside.yaml")
    ok_secret, _ = guard.check_path(allowed_dir / ".env")
    assert ok_inside is True
    assert ok_escape is False
    assert ok_secret is False

    # BoundedOutputCapture preserves both head and tail
    cap = BoundedOutputCapture(max_bytes=400, max_lines=20)
    big_text = "\n".join(f"line_{i:03d}: payload_content_here" for i in range(100))
    bounded = cap.capture(big_text)
    assert bounded.truncated is True
    assert "line_000" in bounded.text
    assert "line_099" in bounded.text
    assert bounded.kept_bytes <= 400


# ---------------------------------------------------------------------------
# Wave 2 (P0-2): HITL pending_form, astron-cli discover/wake, SKILL.md Manager
# ---------------------------------------------------------------------------


def test_wave2_hitl_pending_form_cli_agent_and_skills(tmp_path):
    from astronverse.local_mcp.catalog import AtomicCatalogBuilder
    from astronverse.runner.api import create_standalone_app
    from astronverse.runner.cli_agent import (
        AstronCliClient,
        discover_local_server,
        ensure_server_awake,
        run_cli,
        write_runtime_discovery,
    )
    from fastapi.testclient import TestClient

    ws = tmp_path / "ws_w2"
    catalog = AtomicCatalogBuilder(COMPONENTS_DIR).build()
    app = create_standalone_app(workspace_dir=ws, catalog=catalog, api_token="cli-tok-2")
    client = TestClient(app)

    def _requester(method: str, path: str, json: dict | None = None, headers: dict | None = None):
        return client.request(method, path, json=json, headers=headers)

    cli_client = AstronCliClient(base_url="http://testserver", token="cli-tok-2", requester=_requester)

    # 1. Import a flow that requests a HITL form mid-execution
    hitl_code = (
        "from astronverse.runner.hitl_form import request_human_form\n"
        "def run_flow(init_params=None, step_hook=None):\n"
        "    if step_hook:\n"
        "        step_hook('s1', 'HITL.ask')\n"
        "    ans = request_human_form(\n"
        "        title='审批确认',\n"
        "        fields={'approved': {'type': 'boolean'}, 'remark': {'type': 'string'}},\n"
        "        required=['approved'],\n"
        "        timeout_seconds=10.0,\n"
        "    )\n"
        "    return {'order_id': (init_params or {}).get('order_id'), **ans}\n"
    )
    imp = client.post(
        "/local-api/v1/flows/import",
        headers={"x-astron-token": "cli-tok-2"},
        json={"flow_id": "hitl-approval", "name": "审批挂起流程", "source_code": hitl_code},
    )
    assert imp.status_code == 200

    # Verify CLI version, list, schema
    assert run_cli(["version"])["cli"] == "astron-cli"
    listed = run_cli(["agent", "list", "--search", "hitl"], client=cli_client)
    assert listed["total"] == 1
    schema_res = run_cli(["agent", "schema", "--id", "hitl-approval"], client=cli_client)
    assert schema_res["schema"]["flow_id"] == "hitl-approval"

    # Start async execution and wait until it suspends in pending_form
    started = run_cli(
        ["agent", "run", "--id", "hitl-approval", "--input-json", '{"order_id": "ORD-88"}'],
        client=cli_client,
    )
    exec_id = started["execution"]["execution_id"]

    deadline = time.monotonic() + 5.0
    status_data: dict = {}
    while time.monotonic() < deadline:
        status_data = run_cli(["agent", "status", "--execution-id", exec_id], client=cli_client)["execution"]
        if status_data["state"] == "pending_form":
            break
        time.sleep(0.03)
    assert status_data["state"] == "pending_form"
    assert status_data["pending_form"]["title"] == "审批确认"
    assert "approved" in status_data["pending_form"]["json_schema"]["required"]

    # Invalid submission missing required field must fail with 400
    bad_sub = client.post(
        "/local-api/v1/executions/form-submit",
        headers={"x-astron-token": "cli-tok-2"},
        json={"execution_id": exec_id, "input_json": {"remark": "missing approved"}},
    )
    assert bad_sub.status_code == 400

    # Valid submission via astron-cli wakes and completes the flow
    sub_res = run_cli(
        [
            "agent",
            "form",
            "submit",
            "--execution-id",
            exec_id,
            "--input-json",
            '{"approved": true, "remark": "LGTM"}',
        ],
        client=cli_client,
    )
    assert sub_res["ok"] is True

    deadline = time.monotonic() + 5.0
    final_data: dict = {}
    while time.monotonic() < deadline:
        final_data = run_cli(["agent", "status", "--execution-id", exec_id], client=cli_client)["execution"]
        if final_data["terminal"]:
            break
        time.sleep(0.03)
    assert final_data["state"] == "succeeded"
    assert final_data["result"] == {"order_id": "ORD-88", "approved": True, "remark": "LGTM"}

    logs_res = run_cli(["agent", "logs", "--execution-id", exec_id], client=cli_client)
    assert len(logs_res["logs"]) >= 2
    hist_res = run_cli(["agent", "history", "--id", "hitl-approval"], client=cli_client)
    assert hist_res["count"] >= 1

    # 2. Runtime discovery + auto-wake verification
    wake_ws = tmp_path / "wake_ws"
    awake_flag = {"up": False}

    def _fake_health(_url: str) -> bool:
        return awake_flag["up"]

    def _fake_launcher(_ws: Path, _host: str, _port: int, _tok: str) -> None:
        awake_flag["up"] = True

    wake_res = ensure_server_awake(
        wake_ws,
        port=18991,
        token="wake-tok",
        health_check_fn=_fake_health,
        launcher_fn=_fake_launcher,
        timeout_seconds=2.0,
    )
    assert wake_res["woke"] is True
    assert wake_res["base_url"] == "http://127.0.0.1:18991"
    discovered = discover_local_server(wake_ws)
    assert discovered is not None
    assert discovered["token"] == "wake-tok"
    write_runtime_discovery(wake_ws, "http://127.0.0.1:18992", token="t2")
    assert discover_local_server(wake_ws)["base_url"] == "http://127.0.0.1:18992"

    # 3. SKILL.md validation, built-in 3 Skills export, REST & MCP integration (36 tools)
    exp_resp = client.post(
        "/local-api/v1/skills/export-builtin",
        headers={"x-astron-token": "cli-tok-2"},
        json={},
    )
    assert exp_resp.status_code == 200
    exp_json = exp_resp.json()
    assert exp_json["count"] == 3
    exported_names = {s["name"] for s in exp_json["skills"]}
    assert exported_names == {"web-automation", "astron-builtins", "astron-sdk"}

    bad_skill_dir = tmp_path / "bad_skill"
    bad_skill_dir.mkdir()
    (bad_skill_dir / "SKILL.md").write_text("---\nname: only-name\n---\nbody\n", encoding="utf-8")
    bad_check = run_cli(["--workspace", str(ws), "skills", "validate", str(bad_skill_dir)])
    assert bad_check["valid"] is False

    good_skill_dir = tmp_path / "custom_skill"
    good_skill_dir.mkdir()
    (good_skill_dir / "SKILL.md").write_text(
        "---\nname: invoice-helper\ndescription: Extract invoice fields.\n---\n# Steps\nUse OCR.\n",
        encoding="utf-8",
    )
    imp_skill = run_cli(["--workspace", str(ws), "skills", "import", str(good_skill_dir)])
    assert imp_skill["ok"] is True
    assert imp_skill["skill"]["name"] == "invoice-helper"

    # MCP tools/list >= 36 & astron_skills_list returns 4 skills
    mcp_tools = client.post("/mcp/", json={"jsonrpc": "2.0", "id": 20, "method": "tools/list"}).json()
    assert len(mcp_tools["result"]["tools"]) >= 36
    mcp_skills = client.post(
        "/mcp/",
        json={"jsonrpc": "2.0", "id": 21, "method": "tools/call", "params": {"name": "astron_skills_list"}},
    ).json()["result"]
    assert mcp_skills["isError"] is False
    assert mcp_skills["structuredContent"]["count"] == 4


# ---------------------------------------------------------------------------
# Wave 3 (P1-1 + P1-2): SmartLocator AI Repair/DatePicker, Tri-mode WpsOnlineSheet, Cloud Sheets
# ---------------------------------------------------------------------------


def test_wave3_smart_locator_wpsonline_and_cloud_sheets(tmp_path):
    from astronverse.browser.core.cdp_backend import ControlledBrowserManager
    from astronverse.browser.core.smart_locator import SmartLocator, compute_box_iou
    from astronverse.dingtalk.dingtalk import DingTalk
    from astronverse.feishu.feishu import Feishu
    from astronverse.local_mcp.catalog import AtomicCatalogBuilder
    from astronverse.local_mcp.experience import ExperienceStore
    from astronverse.wpsonline.wps_online_sheet import WpsOnlineSheet, rows_to_tsv, tsv_to_rows

    # 1. Verify catalog now discovers 31 components & >= 410 atomics
    catalog = AtomicCatalogBuilder(COMPONENTS_DIR).build()
    assert len(catalog.list_components()) >= 31
    assert catalog.total_count >= 410
    assert catalog.get("SmartLocator.smart_locate_or_repair") is not None
    assert catalog.get("SmartLocator.select_date_picker") is not None
    assert catalog.get("WpsOnlineSheet.web_read_range") is not None
    assert catalog.get("WpsOnlineSheet.airscript_append_rows") is not None
    assert catalog.get("Feishu.bitable_create_field") is not None
    assert catalog.get("DingTalk.sheets_read_range") is not None

    # 2. SmartLocator: dual selector capture, runtime AI repair on selector miss, and date picker dual-mode
    assert compute_box_iou([0, 0, 100, 50], [0, 0, 100, 50]) == 1.0
    assert compute_box_iou([0, 0, 10, 10], [50, 50, 10, 10]) == 0.0

    fake_page = MagicMock()
    repaired_loc = MagicMock()
    repaired_loc.count.return_value = 1
    missed_loc = MagicMock()
    missed_loc.count.return_value = 0

    header_texts = iter(["2026年10月", "2026年11月", "2026年12月"])
    header_loc = MagicMock()
    header_loc.first.inner_text.side_effect = lambda: next(header_texts)
    next_btn_loc = MagicMock()
    day_loc = MagicMock()

    def _locator_router(sel: str):
        if sel == "#old-submit-btn":
            return missed_loc
        if sel == ".calendar-header":
            return header_loc
        if sel == ".calendar-next":
            return next_btn_loc
        if sel == '[data-date="2026-12-25"]':
            return day_loc
        return repaired_loc

    fake_page.locator.side_effect = _locator_router
    fake_page.evaluate.side_effect = [
        # 1) capture_dual_selector
        {
            "tag": "button",
            "role": "button",
            "text": "提交订单",
            "nearby_labels": ["总计", "提交订单"],
            "attributes": {"aria-label": "提交订单"},
            "bbox": [200, 400, 120, 40],
        },
        # 2) smart_locate_or_repair DOM snapshot
        [
            {
                "tag": "button",
                "role": "button",
                "text": "取消",
                "nearby_labels": ["返回"],
                "attributes": {},
                "bbox": [50, 400, 80, 40],
                "suggested_selector": "#cancel-btn",
            },
            {
                "tag": "button",
                "role": "button",
                "text": "提交订单",
                "nearby_labels": ["总计", "提交订单"],
                "attributes": {"data-testid": "submit-order-v2"},
                "bbox": [205, 402, 118, 40],
                "suggested_selector": 'button[data-testid="submit-order-v2"]',
            },
        ],
        # 3) select_date_picker Mode 1 (direct DOM success)
        {"ok": True, "value": "2026-12-23"},
        # 4) select_date_picker Mode 2 (readonly -> calendar fallback)
        {"ok": False, "reason": "readonly_or_missing"},
    ]

    fake_ctx = MagicMock()
    fake_ctx.new_page.return_value = fake_page
    fake_browser = MagicMock()
    fake_browser.new_context.return_value = fake_ctx
    fake_pw = MagicMock()
    fake_pw.chromium.launch.return_value = fake_browser

    class _FakePW4:
        def start(self):
            return fake_pw

    bmgr = ControlledBrowserManager()
    sid = bmgr.launch(headless=True, _playwright_factory=_FakePW4)
    exp_db = tmp_path / "repair_exp.sqlite3"
    with patch("astronverse.browser.core.smart_locator._DEFAULT_MANAGER", bmgr):
        dual = SmartLocator.capture_dual_selector(session_id=sid, selector="#submit-btn")
        assert dual["smart_anchor"]["text"] == "提交订单"

        repair_res = SmartLocator.smart_locate_or_repair(
            session_id=sid,
            selector="#old-submit-btn",
            anchor_text="提交订单",
            nearby_labels=["总计", "提交订单"],
            role="button",
            tag="button",
            expected_bbox=[200, 400, 120, 40],
            click_after=True,
            experience_db=str(exp_db),
        )
        assert repair_res["found"] is True
        assert repair_res["repaired"] is True
        assert repair_res["selector"] == 'button[data-testid="submit-order-v2"]'
        assert repair_res["score"] >= 0.8

        recorded = ExperienceStore(exp_db).query(keyword="old-submit-btn")
        assert len(recorded) == 1

        d1 = SmartLocator.select_date_picker(session_id=sid, selector="#date-in", target_date="2026-12-23")
        assert d1["mode"] == "dom_direct"

        d2 = SmartLocator.select_date_picker(session_id=sid, selector="#date-ro", target_date="2026-12-25")
        assert d2["mode"] == "calendar_panel"
        assert d2["month_steps"] == 2
        assert day_loc.first.click.called

    # 3. Tri-mode WpsOnlineSheet (Web TSV, AirScript Webhook, Enterprise OpenAPI)
    tsv = rows_to_tsv([["姓名", "金额"], ["张三", 100]])
    assert tsv_to_rows(tsv) == [["姓名", "金额"], ["张三", "100"]]

    wps_page = MagicMock(url="https://www.kdocs.cn/l/demo123")
    wps_page.evaluate.side_effect = [
        "姓名\t金额\n张三\t100",  # web_read_range
        True,  # web_write_range
        ["Sheet1", "汇总"],  # web_list_sheets
        ["Sheet1", "汇总"],  # web_switch_sheet existing
        ["Sheet1", "汇总"],  # web_switch_sheet create_if_missing
    ]
    fake_ctx.new_page.return_value = wps_page
    sid_wps = bmgr.launch(headless=True, _playwright_factory=_FakePW4)
    with patch("astronverse.wpsonline.wps_online_sheet._DEFAULT_MANAGER", bmgr):
        assert "kdocs.cn" in WpsOnlineSheet.web_open_sheet(
            session_id=sid_wps, sheet_url="https://www.kdocs.cn/l/demo123"
        )
        assert WpsOnlineSheet.web_read_range(session_id=sid_wps, cell_range="A1:B2") == [
            ["姓名", "金额"],
            ["张三", "100"],
        ]
        assert WpsOnlineSheet.web_write_range(session_id=sid_wps, cell_range="A1:B1", values=[["K", "V"]]) == 1
        assert WpsOnlineSheet.web_list_sheets(session_id=sid_wps) == ["Sheet1", "汇总"]
        sw1 = WpsOnlineSheet.web_switch_sheet(session_id=sid_wps, sheet_name="汇总")
        assert sw1["created"] is False
        sw2 = WpsOnlineSheet.web_switch_sheet(session_id=sid_wps, sheet_name="新表", create_if_missing=True)
        assert sw2["created"] is True
    bmgr.close(sid)
    bmgr.close(sid_wps)

    mock_wps_http = MagicMock()
    mock_wps_http.raise_for_status.return_value = None
    mock_wps_http.json.return_value = {"code": 0, "data": {"result": {"values": [["r1c1", "r1c2"]]}, "values": [["x"]]}}
    with (
        patch("astronverse.wpsonline.wps_online_sheet.requests.post", return_value=mock_wps_http),
        patch("astronverse.wpsonline.wps_online_sheet.requests.get", return_value=mock_wps_http),
        patch("astronverse.wpsonline.wps_online_sheet.requests.put", return_value=mock_wps_http),
    ):
        assert WpsOnlineSheet.airscript_read_range(
            webhook_url="https://www.kdocs.cn/api/v3/ide/file/abc/script/1/sync_task",
            airscript_token="tok_as",
            sheet_name="Sheet1",
            cell_range="A1:B1",
        ) == [["r1c1", "r1c2"]]
        assert (
            WpsOnlineSheet.airscript_write_range(
                webhook_url="https://www.kdocs.cn/api/v3/ide/file/abc/script/1/sync_task",
                airscript_token="tok_as",
                sheet_name="Sheet1",
                cell_range="A1:B1",
                values=[["a", "b"]],
            )["ok"]
            is True
        )
        assert (
            WpsOnlineSheet.airscript_append_rows(
                webhook_url="https://www.kdocs.cn/api/v3/ide/file/abc/script/1/sync_task",
                airscript_token="tok_as",
                sheet_name="Sheet1",
                rows=[["c", "d"]],
            )["ok"]
            is True
        )
        assert WpsOnlineSheet.openapi_read_range(
            access_token="wps_ent", file_id="f1", sheet_id="s1", cell_range="A1:A1"
        ) == [["x"]]
        assert isinstance(
            WpsOnlineSheet.openapi_write_range(
                access_token="wps_ent", file_id="f1", sheet_id="s1", cell_range="A1:A1", values=[["y"]]
            ),
            dict,
        )

    # 4. Feishu Bitable 4-layer & DingTalk Online Sheets mocked APIs
    mock_fs = MagicMock()
    mock_fs.raise_for_status.return_value = None
    mock_fs.json.return_value = {
        "code": 0,
        "data": {
            "items": [{"table_id": "tbl1", "field_name": "名称", "view_id": "vew1"}],
            "table_id": "tbl2",
            "field": {"field_id": "fld1"},
            "records": [{"record_id": "rec1"}],
        },
    }
    with (
        patch("astronverse.feishu.feishu.requests.get", return_value=mock_fs),
        patch("astronverse.feishu.feishu.requests.post", return_value=mock_fs),
    ):
        assert len(Feishu.bitable_list_tables(tenant_access_token="t", app_token="app1")) == 1
        assert (
            Feishu.bitable_create_table(tenant_access_token="t", app_token="app1", table_name="订单")["table_id"]
            == "tbl2"
        )
        assert len(Feishu.bitable_list_fields(tenant_access_token="t", app_token="app1", table_id="tbl1")) == 1
        assert (
            Feishu.bitable_create_field(
                tenant_access_token="t", app_token="app1", table_id="tbl1", field_name="金额", field_type=2
            )["field_id"]
            == "fld1"
        )
        assert len(Feishu.bitable_list_views(tenant_access_token="t", app_token="app1", table_id="tbl1")) == 1
        assert (
            len(
                Feishu.bitable_batch_create_records(
                    tenant_access_token="t", app_token="app1", table_id="tbl1", records=[{"名称": "A"}]
                )
            )
            == 1
        )

    mock_dt = MagicMock()
    mock_dt.raise_for_status.return_value = None
    mock_dt.json.return_value = {"value": [{"id": "sh1", "name": "Sheet1"}], "id": "sh2", "values": [["A", "B"]]}
    with (
        patch("astronverse.dingtalk.dingtalk.requests.get", return_value=mock_dt),
        patch("astronverse.dingtalk.dingtalk.requests.post", return_value=mock_dt),
        patch("astronverse.dingtalk.dingtalk.requests.put", return_value=mock_dt),
    ):
        assert len(DingTalk.sheets_list_sheets(access_token="dt", workbook_id="wb1", operator_id="u1")) == 1
        assert (
            DingTalk.sheets_create_sheet(access_token="dt", workbook_id="wb1", sheet_name="S2", operator_id="u1")["id"]
            == "sh2"
        )
        assert DingTalk.sheets_read_range(
            access_token="dt", workbook_id="wb1", sheet_id="sh1", range_address="A1:B1", operator_id="u1"
        ) == [["A", "B"]]
        assert "values" in DingTalk.sheets_write_range(
            access_token="dt",
            workbook_id="wb1",
            sheet_id="sh1",
            range_address="A1:B1",
            values=[["1", "2"]],
            operator_id="u1",
        )
        assert "values" in DingTalk.sheets_append_rows(
            access_token="dt", workbook_id="wb1", sheet_id="sh1", rows=[["3", "4"]], operator_id="u1"
        )


# ---------------------------------------------------------------------------
# Wave 4 (P1-3): DataTableOps 2D Table Engine & HTTP Webhook Triggers (HMAC + Audits)
# ---------------------------------------------------------------------------


def test_wave4_bivartable_ops_and_webhook_triggers(tmp_path):
    from astronverse.datatable.bivartable import DataTableOps
    from astronverse.local_mcp.catalog import AtomicCatalogBuilder
    from astronverse.runner.api import create_standalone_app
    from astronverse.runner.offline_store import compute_webhook_signature
    from fastapi.testclient import TestClient

    # 1. Catalog discovers all 14 new DataTableOps atomics (>= 427 total)
    catalog = AtomicCatalogBuilder(COMPONENTS_DIR).build()
    assert catalog.total_count >= 425
    assert catalog.get("DataTableOps.pivot_table") is not None
    assert catalog.get("DataTableOps.join_tables") is not None

    # 2. Full DataTableOps pipeline (create, filter, sort, dedup, fill_missing, compute, group, pivot, join, CSV, MD)
    raw_tbl = DataTableOps.from_records(
        records=[
            {"dept": "销售", "quarter": "Q1", "user": "张三", "amount": 100, "qty": 2},
            {"dept": "销售", "quarter": "Q1", "user": "张三", "amount": 100, "qty": 2},
            {"dept": "销售", "quarter": "Q2", "user": "李四", "amount": None, "qty": 3},
            {"dept": "研发", "quarter": "Q1", "user": "王五", "amount": 300, "qty": 1},
        ]
    )
    deduped = DataTableOps.deduplicate_rows(table=raw_tbl, subset_columns=["dept", "quarter", "user"])
    assert len(deduped["rows"]) == 3

    filled = DataTableOps.fill_missing(table=deduped, column="amount", strategy="mean")
    assert filled["rows"][1][3] == 200.0

    computed = DataTableOps.compute_column(
        table=filled, target_column="total", left_column="amount", operator="*", right="qty"
    )
    assert "total" in computed["columns"]
    assert computed["rows"][0][-1] == 200.0

    filtered = DataTableOps.filter_rows(table=computed, column="total", operator=">=", value=300)
    assert len(filtered["rows"]) == 2

    sorted_tbl = DataTableOps.sort_rows(table=filtered, column="total", descending=True)
    assert sorted_tbl["rows"][0][-1] == 600.0

    grouped = DataTableOps.group_aggregate(table=computed, group_by="dept", agg_column="total", agg_func="sum")
    grp_recs = DataTableOps.to_records(table=grouped)
    assert {r["dept"]: r["total_sum"] for r in grp_recs} == {"销售": 800.0, "研发": 300.0}

    piv = DataTableOps.pivot_table(
        table=computed, index_col="dept", columns_col="quarter", values_col="total", agg_func="sum"
    )
    assert piv["columns"] == ["dept", "Q1", "Q2"]
    assert piv["rows"][0] == ["销售", 200.0, 600.0]

    dept_meta = DataTableOps.create_table(columns=["dept", "manager"], rows=[["销售", "陈总"], ["研发", "赵总"]])
    joined = DataTableOps.join_tables(left_table=grouped, right_table=dept_meta, on_column="dept", how="left")
    assert joined["columns"] == ["dept", "total_sum", "manager"]
    assert joined["rows"][0][2] == "陈总"

    csv_file = tmp_path / "summary.csv"
    written = DataTableOps.write_csv_table(table=joined, csv_path=str(csv_file))
    reloaded = DataTableOps.read_csv_table(csv_path=written)
    assert reloaded["columns"] == ["dept", "total_sum", "manager"]
    assert len(reloaded["rows"]) == 2
    md = DataTableOps.to_markdown(table=joined)
    assert "| 销售 | 800.0 | 陈总 |" in md

    # 3. HTTP Webhook Trigger lifecycle (HMAC-SHA256 verification + dotted param mapping + audits)
    app = create_standalone_app(workspace_dir=tmp_path / "ws_w4", catalog=catalog, api_token="wh-admin")
    client = TestClient(app)
    headers = {"x-astron-token": "wh-admin"}

    imp = client.post(
        "/local-api/v1/flows/import",
        headers=headers,
        json={
            "flow_id": "order-hook",
            "name": "订单回调流",
            "source_code": (
                "def run_flow(init_params=None, step_hook=None):\n"
                "    p = init_params or {}\n"
                "    return {'handled': True, 'order_id': p.get('order_id'), 'amount': p.get('amount')}\n"
            ),
        },
    )
    assert imp.status_code == 200

    created = client.post(
        "/local-api/v1/webhooks/create",
        headers=headers,
        json={
            "flow_id": "order-hook",
            "name": "ERP下单回调",
            "param_mapping": {"order_id": "data.order.id", "amount": "data.order.total"},
        },
    )
    assert created.status_code == 200
    wh_info = created.json()["webhook"]
    trigger_id = wh_info["trigger_id"]
    wh_secret = wh_info["secret"]
    assert len(wh_secret) >= 20

    # Masked secret in list endpoint
    listed = client.post("/local-api/v1/webhooks/list", headers=headers).json()
    assert listed["count"] == 1
    assert listed["webhooks"][0]["secret"] == "***"

    # Bad signature must return 401 and record rejected audit
    payload_bytes = json.dumps({"data": {"order": {"id": "SO-9001", "total": 520}}}).encode("utf-8")
    bad_call = client.post(
        f"/local-api/v1/webhooks/trigger/{trigger_id}?wait=true",
        content=payload_bytes,
        headers={"content-type": "application/json", "x-astron-signature": "sha256=deadbeef"},
    )
    assert bad_call.status_code == 401

    # Valid HMAC-SHA256 triggers flow synchronously with mapped variables
    good_sig = compute_webhook_signature(wh_secret, payload_bytes)
    ok_call = client.post(
        f"/local-api/v1/webhooks/trigger/{trigger_id}?wait=true",
        content=payload_bytes,
        headers={"content-type": "application/json", "x-astron-signature": good_sig},
    )
    assert ok_call.status_code == 200
    ok_json = ok_call.json()
    assert ok_json["execution"]["state"] == "succeeded"
    assert ok_json["execution"]["trigger_type"] == "webhook"
    assert ok_json["execution"]["result"] == {"handled": True, "order_id": "SO-9001", "amount": 520}

    audits = client.post("/local-api/v1/webhooks/audits", headers=headers, json={"trigger_id": trigger_id}).json()
    assert audits["count"] == 2
    assert {a["status"] for a in audits["audits"]} == {"rejected", "triggered"}

    deleted = client.post("/local-api/v1/webhooks/delete", headers=headers, json={"trigger_id": trigger_id})
    assert deleted.status_code == 200


# ---------------------------------------------------------------------------
# Wave 5 (Phase 3 / P2): Task Capture SOP+DSL, Mobile, FTP, iPaaS Vault, Offline UX Polish
# ---------------------------------------------------------------------------


def test_wave5_task_capture_mobile_ftp_ipaas_and_offline_ux(tmp_path):
    from astronverse.ftp.ftp_client import FtpTransfer
    from astronverse.local_mcp.catalog import AtomicCatalogBuilder
    from astronverse.local_mcp.dsl_engine import WorkflowDslEngine
    from astronverse.mobile.mobile import MobileDevice
    from astronverse.runner.api import create_standalone_app
    from astronverse.runner.ipaas_vault import IPaaSCredentialVault, request_with_retry
    from docx import Document
    from fastapi.testclient import TestClient
    from PIL import Image

    # 1. Catalog discovers 33 component packages & >= 443 atomics
    catalog = AtomicCatalogBuilder(COMPONENTS_DIR).build()
    assert len(catalog.list_components()) >= 33
    assert catalog.total_count >= 443
    assert catalog.get("MobileDevice.tap_element_by_text") is not None
    assert catalog.get("FtpTransfer.sync_directory") is not None

    app = create_standalone_app(workspace_dir=tmp_path / "ws_w5", catalog=catalog, api_token="w5-tok")
    client = TestClient(app)
    headers = {"x-astron-token": "w5-tok"}

    # 2. Task Capture -> Word SOP (.docx with embedded screenshot) + compilable Workflow DSL draft
    shot_path = tmp_path / "step1.png"
    Image.new("RGB", (64, 48), color=(30, 144, 255)).save(shot_path)

    cap_resp = client.post(
        "/local-api/v1/capture/export",
        headers=headers,
        json={
            "flow_id": "erp_daily_capture",
            "title": "ERP 每日订单导出 SOP",
            "description": "录制操作自动生成标准 SOP 与流程草稿",
            "events": [
                {
                    "action": "open_url",
                    "title": "打开 ERP 系统",
                    "url": "https://erp.example.com/orders",
                    "screenshot_path": str(shot_path),
                },
                {
                    "action": "select_date",
                    "title": "选择导出日期",
                    "selector": "#export-date",
                    "value": "2026-12-23",
                },
                {
                    "action": "click",
                    "title": "点击导出按钮",
                    "selector": "#btn-export",
                    "anchor_text": "导出订单",
                },
            ],
            "export_docx": True,
        },
    )
    assert cap_resp.status_code == 200
    cap_data = cap_resp.json()
    assert cap_data["sop"]["step_count"] == 3
    assert cap_data["sop"]["embedded_images"] == 1
    sop_doc = Document(cap_data["sop"]["output_path"])
    assert len(sop_doc.tables) == 2
    assert len(sop_doc.inline_shapes) == 1

    # Generated Workflow DSL draft must compile cleanly against live AtomicCatalog
    compiled = WorkflowDslEngine(catalog).compile(cap_data["dsl_draft"], emit_python=True)
    assert compiled["valid"] is True
    assert "SmartLocator.smart_locate_or_repair" in compiled["code"]

    # 3. MobileDevice (ADB + UIAutomator XML tap)
    sample_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<hierarchy>"
        '<node text="登录" resource-id="com.demo:id/login" class="android.widget.Button" '
        'clickable="true" enabled="true" bounds="[100,200][300,280]" />'
        "</hierarchy>"
    )
    fake_adb = MagicMock()
    fake_adb.stdout = "List of devices attached\nEMU-5554 device product:sdk model:Pixel_8\n"

    def _mock_subproc(cmd, **_kwargs):
        joined = " ".join(cmd)
        proc = MagicMock(returncode=0)
        if "devices" in joined:
            proc.stdout = "List of devices attached\nEMU-5554 device product:sdk model:Pixel_8\n"
        elif "cat /sdcard/astron_ui.xml" in joined:
            proc.stdout = sample_xml
        elif "screencap" in joined:
            proc.stdout = b"\x89PNG\r\n\x1a\nfake"
        else:
            proc.stdout = ""
        return proc

    with patch("astronverse.mobile.mobile.subprocess.run", side_effect=_mock_subproc):
        devs = MobileDevice.list_devices()
        assert len(devs) == 1
        assert devs[0]["serial"] == "EMU-5554"
        assert MobileDevice.start_app(serial="EMU-5554", package_name="com.demo") is True
        assert MobileDevice.swipe(serial="EMU-5554", x1=100, y1=500, x2=100, y2=100) is True
        assert MobileDevice.input_text(serial="EMU-5554", text="hello world") is True
        assert MobileDevice.press_key(serial="EMU-5554", keycode="KEYCODE_HOME") is True
        saved_png = MobileDevice.take_screenshot(serial="EMU-5554", output_path=str(tmp_path / "phone.png"))
        assert Path(saved_png).read_bytes().startswith(b"\x89PNG")
        tapped = MobileDevice.tap_element_by_text(serial="EMU-5554", text="登录", exact=True)
        assert tapped["tapped"] == [200, 240]
        assert MobileDevice.stop_app(serial="EMU-5554", package_name="com.demo") is True

    # 4. FtpTransfer (mocked ftplib.FTP)
    fake_ftp = MagicMock()
    fake_ftp.nlst.return_value = ["b.csv", "a.csv"]

    def _fake_retr(_cmd, cb):
        cb(b"col1,col2\n1,2\n")

    fake_ftp.retrbinary.side_effect = _fake_retr
    local_up_dir = tmp_path / "ftp_up"
    local_up_dir.mkdir()
    local_file = local_up_dir / "report.csv"
    local_file.write_text("k,v\nx,1\n", encoding="utf-8")

    with patch("astronverse.ftp.ftp_client.ftplib.FTP", return_value=fake_ftp):
        assert FtpTransfer.list_files(host="ftp.local", username="u", password="p") == ["a.csv", "b.csv"]
        assert FtpTransfer.make_dir(host="ftp.local", username="u", password="p", remote_dir="/out") is True
        up_res = FtpTransfer.upload_file(
            host="ftp.local", username="u", password="p", local_path=str(local_file), remote_path="/out/report.csv"
        )
        assert up_res["ok"] is True
        dl_res = FtpTransfer.download_file(
            host="ftp.local",
            username="u",
            password="p",
            remote_path="/out/report.csv",
            local_path=str(tmp_path / "dl.csv"),
        )
        assert dl_res["size"] > 0
        sync_res = FtpTransfer.sync_directory(
            host="ftp.local", username="u", password="p", local_dir=str(local_up_dir), remote_dir="/out"
        )
        assert sync_res["count"] == 1
        assert (
            FtpTransfer.delete_file(host="ftp.local", username="u", password="p", remote_path="/out/report.csv") is True
        )

    # 5. iPaaS Credential Vault (token cache + expiry refresh + 429 retry + REST masking)
    vault = IPaaSCredentialVault(tmp_path / "vault.sqlite3")
    vault.upsert_connector("feishu_prod", "feishu", "生产飞书", {"app_id": "cli_1", "app_secret": "sec_top"})
    refresh_calls = {"n": 0}

    def _refresh(_cfg):
        refresh_calls["n"] += 1
        return f"tok_{refresh_calls['n']}", 3600.0

    t1 = vault.get_valid_token("feishu_prod", _refresh, now=1000.0)
    t2 = vault.get_valid_token("feishu_prod", _refresh, now=2000.0)
    t3 = vault.get_valid_token("feishu_prod", _refresh, now=5000.0)
    assert t1["cached"] is False
    assert t2["cached"] is True
    assert t2["token"] == "tok_1"
    assert t3["cached"] is False
    assert t3["token"] == "tok_2"

    # Rate-limit 429 retry succeeds on 3rd attempt
    responses = iter([MagicMock(status_code=429), MagicMock(status_code=503), MagicMock(status_code=200)])
    retried = request_with_retry(lambda: next(responses), max_retries=3, base_delay=0.0, sleep_fn=lambda _s: None)
    assert retried.status_code == 200

    up_conn = client.post(
        "/local-api/v1/ipaas/connectors/upsert",
        headers=headers,
        json={"connector_id": "dt_1", "provider": "dingtalk", "name": "钉钉", "config": {"app_secret": "s99"}},
    )
    assert up_conn.status_code == 200
    assert up_conn.json()["connector"]["config"]["app_secret"] == "***"
    assert client.get("/local-api/v1/ipaas/connectors/list", headers=headers).json()["count"] == 1
    assert (
        client.post("/local-api/v1/ipaas/connectors/delete", headers=headers, json={"connector_id": "dt_1"}).status_code
        == 200
    )

    # 6. Single-machine UX polish: classification grouping, recycle bin restore/empty, and agent permission allowlist
    p_fin = client.post(
        "/local-api/v1/offline/projects/create",
        json={"name": "财务对账", "classification": "财务部"},
    ).json()["data"]
    rid = p_fin["robotId"]
    assert (
        client.post("/local-api/v1/offline/projects/list", json={"classification": "财务部"}).json()["data"]["total"]
        == 1
    )
    assert (
        client.post(
            "/local-api/v1/offline/projects/classify", json={"robotId": rid, "classification": "运营部"}
        ).status_code
        == 200
    )
    assert client.post("/local-api/v1/offline/projects/delete", json={"robotId": rid}).status_code == 200
    assert client.post("/local-api/v1/offline/projects/list", json={}).json()["data"]["total"] == 0
    assert client.get("/local-api/v1/offline/projects/recycle/list").json()["data"]["total"] == 1
    assert client.post("/local-api/v1/offline/projects/recycle/restore", json={"robotId": rid}).status_code == 200
    assert client.post("/local-api/v1/offline/projects/list", json={}).json()["data"]["total"] == 1
    assert client.post("/local-api/v1/offline/projects/delete", json={"robotId": rid}).status_code == 200
    assert client.post("/local-api/v1/offline/projects/recycle/empty").json()["data"]["purged"] == 1

    # Agent per-app permission toggle
    client.post(
        "/local-api/v1/flows/import",
        headers=headers,
        json={
            "flow_id": "guarded-flow",
            "name": "受控应用",
            "source_code": "def run_flow(init_params=None, step_hook=None):\n    return {'ok': True}\n",
        },
    )
    assert (
        client.post(
            "/local-api/v1/agent/permissions/set", json={"flow_id": "guarded-flow", "allowed": False}
        ).status_code
        == 200
    )
    assert (
        client.post("/local-api/v1/agent/apps/run", json={"flow_id": "guarded-flow", "wait": True}).status_code == 403
    )
    chat_deny = client.post("/local-api/v1/agent/chat", json={"message": "运行 guarded-flow"}).json()
    assert "权限拒绝" in chat_deny["reply"]
    assert (
        client.post(
            "/local-api/v1/agent/permissions/set", json={"flow_id": "guarded-flow", "allowed": True}
        ).status_code
        == 200
    )
    assert (
        client.post("/local-api/v1/agent/apps/run", json={"flow_id": "guarded-flow", "wait": True}).status_code == 200
    )

    # Runtime element stability statistics
    assert (
        client.post(
            "/local-api/v1/agent/stability/record",
            json={"flow_id": "guarded-flow", "selector": "#btn-submit", "outcome": "hit", "elapsed_ms": 12.5},
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/local-api/v1/agent/stability/record",
            json={
                "flow_id": "guarded-flow",
                "selector": "#btn-submit",
                "outcome": "repaired",
                "repaired_selector": 'button[data-testid="submit"]',
                "elapsed_ms": 47.5,
            },
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/local-api/v1/agent/stability/record",
            json={"flow_id": "guarded-flow", "selector": "#btn-submit", "outcome": "failed", "elapsed_ms": 30.0},
        ).status_code
        == 200
    )
    stab = client.get("/local-api/v1/agent/stability?flow_id=guarded-flow").json()
    assert stab["ok"] is True
    assert stab["summary"]["total_events"] == 3
    assert stab["summary"]["hits"] == 1
    assert stab["summary"]["repaired"] == 1
    assert stab["summary"]["failed"] == 1
    assert stab["selectors"][0]["last_repaired_selector"] == 'button[data-testid="submit"]'


# ---------------------------------------------------------------------------
# Wave 6 (Phase 4 / P3): Embedded uv/uvx, Unattended Unlock, JAB/Qt/UI Explorer Probe
# ---------------------------------------------------------------------------


def test_wave6_uv_runtime_credential_provider_and_desktop_probe(tmp_path):
    from astronverse.desktop_probe.probe import DesktopProbe
    from astronverse.local_mcp.catalog import AtomicCatalogBuilder
    from astronverse.runner.api import create_standalone_app
    from astronverse.runner.uv_runtime import UvRuntimeManager
    from fastapi.testclient import TestClient

    # 1. Catalog discovers 34 component packages & >= 449 atomics
    catalog = AtomicCatalogBuilder(COMPONENTS_DIR).build()
    assert len(catalog.list_components()) >= 34
    assert catalog.total_count >= 449
    assert catalog.get("DesktopProbe.detect_jab_runtime") is not None
    assert catalog.get("DesktopProbe.ui_explorer_search") is not None

    # 2. Embedded uv / uvx runtime manager + bootstrap scripts + REST endpoints
    fake_bundle = tmp_path / "bundle_uv"
    (fake_bundle / "bin").mkdir(parents=True)
    (fake_bundle / "bin" / "uv").write_text("#!/bin/sh\n", encoding="utf-8")
    (fake_bundle / "bin" / "uvx").write_text("#!/bin/sh\n", encoding="utf-8")

    ran_cmds: list[list[str]] = []

    def _fake_runner(cmd, **_kwargs):
        ran_cmds.append(list(cmd))
        proc = MagicMock(returncode=0)
        proc.stdout = "uv 0.13.9\n"
        return proc

    uv_mgr = UvRuntimeManager(bundle_dir=fake_bundle, runner=_fake_runner)
    st = uv_mgr.get_runtime_status()
    assert st["ready"] is True
    assert st["uv_source"] == "bundled"
    assert st["uvx_source"] == "bundled"
    assert "0.13.9" in st["version"]

    mcp_spec = uv_mgr.build_mcp_launch_command("mcp-server-fetch", extra_args=["--timeout", "10"])
    assert mcp_spec["command"].endswith("uvx")
    assert "mcp-server-fetch" in mcp_spec["args"]

    venv_res = uv_mgr.ensure_flow_venv(
        "invoice_flow", requirements=["requests", "pyyaml"], venv_root=tmp_path / "venvs"
    )
    assert venv_res["ok"] is True
    assert len(venv_res["commands"]) == 2

    boot = uv_mgr.generate_bootstrap_scripts(tmp_path / "installer_out")
    assert Path(boot["manifest"]).is_file()
    assert Path(boot["windows_script"]).is_file()
    assert Path(boot["posix_script"]).is_file()

    app = create_standalone_app(workspace_dir=tmp_path / "ws_w6", catalog=catalog, api_token="w6-tok")
    client = TestClient(app)
    headers = {"x-astron-token": "w6-tok"}
    assert client.get("/local-api/v1/runtime/uv/status", headers=headers).status_code == 200
    cmd_resp = client.post(
        "/local-api/v1/runtime/uv/mcp-command",
        headers=headers,
        json={"package_name": "mcp-server-sqlite", "extra_args": ["--db-path", "demo.db"]},
    )
    assert cmd_resp.status_code == 200
    assert "mcp-server-sqlite" in cmd_resp.json()["mcp_config"]

    # 3. Enterprise Windows Credential Provider unattended unlock manager (seal/verify/tamper/revoke)
    unlock_mod_path = ENGINE_ROOT / "native" / "win-credential-provider" / "unattended_unlock.py"
    spec = importlib.util.spec_from_file_location("astron_unattended_unlock", str(unlock_mod_path))
    assert spec is not None
    assert spec.loader is not None
    unlock_mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = unlock_mod
    spec.loader.exec_module(unlock_mod)

    umgr = unlock_mod.UnattendedUnlockManager(tmp_path / "cred_state")
    armed = umgr.arm_credentials(username="rpa_bot", password="SuperSecret!2026", domain="CORP")
    assert armed.enabled is True
    assert armed.credential_armed is True
    raw_blob = (tmp_path / "cred_state" / "unattended_cred.bin").read_bytes()
    assert b"SuperSecret!2026" not in raw_blob

    verified = umgr.verify_armed_payload()
    assert verified["valid"] is True
    assert verified["domain"] == "CORP"
    assert verified["username"] == "rpa_bot"
    assert verified["password_length"] == len("SuperSecret!2026")

    assert umgr.revoke_credentials() is True
    assert umgr.get_status().credential_armed is False
    assert len(umgr.list_audits()) == 2

    # 4. Legacy Desktop Probe (JAB + Qt Accessibility + UI Explorer search & snapshot)
    fake_jre = tmp_path / "jre"
    (fake_jre / "bin").mkdir(parents=True)
    (fake_jre / "conf").mkdir(parents=True)
    (fake_jre / "bin" / "WindowsAccessBridge-64.dll").write_bytes(b"MZ")
    (fake_jre / "conf" / "accessibility.properties").write_text(
        "assistive_technologies=com.sun.java.accessibility.AccessBridge\n", encoding="utf-8"
    )
    jab_st = DesktopProbe.detect_jab_runtime(java_home=str(fake_jre))
    assert jab_st["ready"] is True
    assert jab_st["assistive_enabled"] is True

    jab_tree = DesktopProbe.inspect_jab_tree(
        window_title="SAP ERP Java",
        _bridge=lambda _t: {
            "role": "frame",
            "name": "SAP ERP Java",
            "children": [
                {"role": "panel", "object_name": "toolbar", "children": [{"role": "push_button", "name": "过账"}]}
            ],
        },
    )
    assert jab_tree["node_count"] == 3

    qt_st = DesktopProbe.detect_qt_accessibility(env_map={"QT_ACCESSIBILITY": "1"})
    assert qt_st["ready"] is True

    qt_tree = DesktopProbe.inspect_qt_tree(
        window_title="LegacyQtApp",
        _provider=lambda _t: {
            "role": "QMainWindow",
            "object_name": "mainWin",
            "children": [{"role": "QPushButton", "object_name": "btnSubmit", "name": "提交审批"}],
        },
    )
    hits = DesktopProbe.ui_explorer_search(tree_nodes=qt_tree["nodes"], query="提交审批", role="QPushButton")
    assert len(hits) == 1
    assert "QPushButton#btnSubmit" in hits[0]["selector"]

    snap = DesktopProbe.ui_explorer_export_snapshot(
        tree_nodes=qt_tree["nodes"],
        output_path=str(tmp_path / "ui_snap.json"),
        title="LegacyQtApp Snapshot",
    )
    assert Path(snap["json_path"]).is_file()
    assert Path(snap["markdown_path"]).is_file()
    assert "QPushButton#btnSubmit" in Path(snap["markdown_path"]).read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Wave 7: PowerPoint, Archive, Enhanced WPS Online AirScript, CloudSheet
# ---------------------------------------------------------------------------


def test_wave7_ppt_archive_wpsonline_and_cloudsheet(tmp_path):
    from astronverse.archive.archive import Archive
    from astronverse.cloudsheet.cloud_sheet import (
        CloudSheet,
        extract_google_spreadsheet_id,
        extract_tencent_file_id,
    )
    from astronverse.local_mcp.catalog import AtomicCatalogBuilder
    from astronverse.ppt.ppt import PowerPoint
    from astronverse.wpsonline.wps_online_sheet import WpsOnlineSheet
    from PIL import Image

    # 1. Catalog discovers 37 component packages & >= 477 atomics
    catalog = AtomicCatalogBuilder(COMPONENTS_DIR).build()
    assert len(catalog.list_components()) >= 37
    assert catalog.total_count >= 477
    assert catalog.get("PowerPoint.create_presentation") is not None
    assert catalog.get("Archive.compress_zip") is not None
    assert catalog.get("CloudSheet.google_read_range") is not None
    assert catalog.get("WpsOnlineSheet.generate_airscript_template") is not None

    # 2. PowerPoint (.pptx): create, content/table/image slides, read, mail-merge, merge, markdown
    deck_a = tmp_path / "deck_a.pptx"
    deck_b = tmp_path / "deck_b.pptx"
    merged_deck = tmp_path / "merged.pptx"
    img_path = tmp_path / "chart.png"
    Image.new("RGB", (40, 30), color=(0, 120, 215)).save(img_path)

    c1 = PowerPoint.create_presentation(file_path=str(deck_a), title="{{company}} 年度汇报", subtitle="Q4 总结")
    assert c1["slide_count"] == 1
    PowerPoint.add_slide(
        file_path=str(deck_a), title="核心指标", bullets=["营收增长 {{growth}}", "自动化率 92%"], notes="强调增长"
    )
    PowerPoint.add_table_slide(
        file_path=str(deck_a), title="部门明细", rows=[["部门", "流程数"], ["财务", 18], ["运营", 25]]
    )
    PowerPoint.add_image_slide(file_path=str(deck_a), title="趋势图", image_path=str(img_path), caption="月度执行趋势")

    rep = PowerPoint.replace_placeholders(
        file_path=str(deck_a),
        replacements={"{{company}}": "星辰科技", "{{growth}}": "38%"},
    )
    assert rep["replaced_count"] == 2

    slides = PowerPoint.read_slides_text(file_path=str(deck_a))
    assert len(slides) == 4
    assert slides[0]["title"] == "星辰科技 年度汇报"
    assert "营收增长 38%" in slides[1]["paragraphs"]
    assert slides[1]["notes"] == "强调增长"
    assert slides[2]["tables"][0][1] == ["财务", "18"]

    md = PowerPoint.export_outline_markdown(file_path=str(deck_a))
    assert "## 1. 星辰科技 年度汇报" in md
    assert "| 财务 | 18 |" in md

    PowerPoint.create_presentation(file_path=str(deck_b), title="附录", subtitle="补充材料")
    merged = PowerPoint.merge_presentations(source_files=[str(deck_a), str(deck_b)], output_path=str(merged_deck))
    assert merged["slide_count"] == 5

    # 3. Archive: ZIP & TAR compress/list/verify/extract + Zip Slip protection
    src_dir = tmp_path / "pack_src"
    src_dir.mkdir()
    (src_dir / "keep.txt").write_text("hello-archive", encoding="utf-8")
    (src_dir / "skip.tmp").write_text("ignored", encoding="utf-8")

    zip_out = tmp_path / "bundle.zip"
    z_res = Archive.compress_zip(source_paths=[str(src_dir)], output_zip=str(zip_out), exclude_patterns=["*.tmp"])
    assert z_res["file_count"] == 1
    z_entries = Archive.list_archive(archive_path=str(zip_out))
    assert len(z_entries) == 1
    z_chk = Archive.verify_archive_integrity(archive_path=str(zip_out))
    assert z_chk["valid"] is True
    assert len(z_chk["sha256"]) == 64

    ext_zip = Archive.extract_zip(zip_path=str(zip_out), extract_dir=str(tmp_path / "unzipped"))
    assert ext_zip["extracted_count"] == 1

    # Zip Slip traversal attempt must be rejected
    evil_zip = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil_zip, "w") as zf:
        zf.writestr("../../escape.txt", "bad")
    with pytest.raises(ValueError, match="traversal"):
        Archive.extract_zip(zip_path=str(evil_zip), extract_dir=str(tmp_path / "safe_out"))

    tar_out = tmp_path / "bundle.tar.gz"
    t_res = Archive.compress_tar(source_paths=[str(src_dir)], output_tar=str(tar_out), compression="gz")
    assert t_res["file_count"] == 2
    assert Archive.verify_archive_integrity(archive_path=str(tar_out))["valid"] is True
    assert Archive.extract_tar(tar_path=str(tar_out), extract_dir=str(tmp_path / "untarred"))["extracted_count"] == 2

    # 4. Enhanced WPS Online AirScript atomics + script template
    tpl_js = WpsOnlineSheet.generate_airscript_template()
    assert "insert_rows" in tpl_js
    assert "find_replace" in tpl_js
    mock_wps = MagicMock()
    mock_wps.raise_for_status.return_value = None
    mock_wps.json.return_value = {"code": 0, "data": {"result": {"sheets": ["Sheet1", "汇总"]}}}
    with patch("astronverse.wpsonline.wps_online_sheet.requests.post", return_value=mock_wps):
        assert (
            WpsOnlineSheet.airscript_insert_rows(
                webhook_url="https://kdocs.local/hook",
                airscript_token="t",
                sheet_name="Sheet1",
                row_index=2,
                rows=[["a"]],
            )["ok"]
            is True
        )
        assert (
            WpsOnlineSheet.airscript_delete_rows(
                webhook_url="https://kdocs.local/hook", airscript_token="t", sheet_name="Sheet1", start_row=2, count=1
            )["ok"]
            is True
        )
        assert (
            WpsOnlineSheet.airscript_clear_range(
                webhook_url="https://kdocs.local/hook", airscript_token="t", sheet_name="Sheet1", cell_range="A2:C10"
            )["ok"]
            is True
        )
        assert (
            WpsOnlineSheet.airscript_find_replace(
                webhook_url="https://kdocs.local/hook",
                airscript_token="t",
                sheet_name="Sheet1",
                find_text="旧",
                replace_text="新",
            )["ok"]
            is True
        )
        assert WpsOnlineSheet.airscript_list_sheets(webhook_url="https://kdocs.local/hook", airscript_token="t") == [
            "Sheet1",
            "汇总",
        ]

    # 5. CloudSheet (Google Sheets v4 + Tencent Docs OpenAPI)
    assert extract_google_spreadsheet_id("/spreadsheets/d/1AbC_xYz-99/edit#gid=0") == "1AbC_xYz-99"
    assert extract_tencent_file_id("/sheet/DQk123456?tab=BB08J2") == "DQk123456"

    mock_gs = MagicMock()
    mock_gs.raise_for_status.return_value = None
    mock_gs.json.return_value = {
        "values": [["SKU", "Qty"], ["A01", "12"]],
        "sheets": [
            {"properties": {"sheetId": 0, "title": "Orders", "gridProperties": {"rowCount": 100, "columnCount": 10}}}
        ],
        "updatedCells": 4,
        "clearedRanges": ["Orders!A2:B10"],
    }
    with (
        patch("astronverse.cloudsheet.cloud_sheet.requests.get", return_value=mock_gs),
        patch("astronverse.cloudsheet.cloud_sheet.requests.put", return_value=mock_gs),
        patch("astronverse.cloudsheet.cloud_sheet.requests.post", return_value=mock_gs),
    ):
        assert CloudSheet.google_read_range(
            access_token="g_tok",
            spreadsheet_id_or_url="/spreadsheets/d/1AbC_xYz-99/edit",
            cell_range="Orders!A1:B2",
        ) == [["SKU", "Qty"], ["A01", "12"]]
        assert (
            CloudSheet.google_write_range(
                access_token="g_tok",
                spreadsheet_id_or_url="1AbC_xYz-99",
                cell_range="Orders!A1:B1",
                values=[["K", "V"]],
            )["updatedCells"]
            == 4
        )
        assert (
            CloudSheet.google_append_rows(
                access_token="g_tok", spreadsheet_id_or_url="1AbC_xYz-99", cell_range="Orders!A:B", rows=[["A02", "5"]]
            )["updatedCells"]
            == 4
        )
        assert CloudSheet.google_batch_clear(
            access_token="g_tok", spreadsheet_id_or_url="1AbC_xYz-99", ranges=["Orders!A2:B10"]
        )["clearedRanges"] == ["Orders!A2:B10"]
        gs_sheets = CloudSheet.google_list_sheets(access_token="g_tok", spreadsheet_id_or_url="1AbC_xYz-99")
        assert gs_sheets[0]["title"] == "Orders"

    mock_tx = MagicMock()
    mock_tx.raise_for_status.return_value = None
    mock_tx.json.return_value = {
        "ret": 0,
        "data": {"values": [["客户", "状态"]], "sheets": [{"id": "s1", "title": "日报"}]},
    }
    with (
        patch("astronverse.cloudsheet.cloud_sheet.requests.get", return_value=mock_tx),
        patch("astronverse.cloudsheet.cloud_sheet.requests.put", return_value=mock_tx),
    ):
        assert CloudSheet.tencent_read_range(
            access_token="t",
            client_id="cid",
            open_id="oid",
            file_id_or_url="/sheet/DQk123456",
            sheet_id="s1",
            cell_range="A1:B1",
        ) == [["客户", "状态"]]
        assert "values" in CloudSheet.tencent_write_range(
            access_token="t",
            client_id="cid",
            open_id="oid",
            file_id_or_url="DQk123456",
            sheet_id="s1",
            cell_range="A1:B1",
            values=[["客户", "已跟进"]],
        )
        tx_sheets = CloudSheet.tencent_list_sheets(
            access_token="t", client_id="cid", open_id="oid", file_id_or_url="DQk123456"
        )
        assert tx_sheets[0]["title"] == "日报"


# ---------------------------------------------------------------------------
# Waves 8-11: WebScraper, FinanceOps, EcommerceOps, DesktopIM, Multi-Triggers
# ---------------------------------------------------------------------------


def test_waves_8_to_11_scraper_finance_ecommerce_im_and_triggers(tmp_path):
    from astronverse.browser.core.cdp_backend import ControlledBrowserManager
    from astronverse.browser.core.web_scraper import WebScraper
    from astronverse.ecommerce.ecommerce import EcommerceOps
    from astronverse.finance.finance import FinanceOps
    from astronverse.im_desktop.im_desktop import DesktopIM
    from astronverse.local_mcp.catalog import AtomicCatalogBuilder
    from astronverse.runner.api import create_standalone_app
    from fastapi.testclient import TestClient

    # 1. Catalog discovers 40 component packages & >= 502 atomics
    catalog = AtomicCatalogBuilder(COMPONENTS_DIR).build()
    assert len(catalog.list_components()) >= 40
    assert catalog.total_count >= 502
    assert catalog.get("WebScraper.scrape_paginated_list") is not None
    assert catalog.get("FinanceOps.parse_einvoice_xml_or_ofd") is not None
    assert catalog.get("EcommerceOps.normalize_orders") is not None
    assert catalog.get("DesktopIM.build_broadcast_plan") is not None

    # 2. Wave 8: WebScraper (paginated list, detail pages, export, network JSON, download)
    captured_handlers = {}
    fake_page = MagicMock()
    fake_page.on.side_effect = lambda ev, fn: captured_handlers.__setitem__(ev, fn)
    fake_next = MagicMock()
    fake_next.count.side_effect = [1, 0]
    fake_next.first.is_disabled.return_value = False
    fake_page.locator.return_value = fake_next
    fake_page.evaluate.side_effect = [
        [{"id": "1", "title": "商品A"}, {"id": "2", "title": "商品B"}],
        [{"id": "2", "title": "商品B"}, {"id": "3", "title": "商品C"}],
        {"price": "99.00", "sku": "SKU-1"},
    ]
    fake_dl = MagicMock(suggested_filename="orders.csv")
    fake_dl.save_as.side_effect = lambda p: Path(p).write_text("id,amt\n1,99\n", encoding="utf-8")
    dl_ctx = MagicMock()
    dl_ctx.__enter__.return_value = MagicMock(value=fake_dl)
    dl_ctx.__exit__.return_value = False
    fake_page.expect_download.return_value = dl_ctx

    fake_ctx = MagicMock()
    fake_ctx.new_page.return_value = fake_page
    fake_browser = MagicMock()
    fake_browser.new_context.return_value = fake_ctx
    fake_pw = MagicMock()
    fake_pw.chromium.launch.return_value = fake_browser

    class _FakePW8:
        def start(self):
            return fake_pw

    bmgr = ControlledBrowserManager()
    sid = bmgr.launch(headless=True, _playwright_factory=_FakePW8)
    bmgr.enable_response_capture(sid, url_pattern="/api/orders")
    fake_net_resp = MagicMock(url="https://shop.local/api/orders?page=1", status=200)
    fake_net_resp.text.return_value = json.dumps({"data": {"items": [{"id": "o1"}]}})
    captured_handlers["response"](fake_net_resp)

    with patch("astronverse.browser.core.web_scraper._DEFAULT_MANAGER", bmgr):
        paged = WebScraper.scrape_paginated_list(
            session_id=sid,
            item_selector=".card",
            field_selectors={"id": "@data-id", "title": ".t"},
            next_page_selector=".next",
            max_pages=3,
            deduplicate_key="id",
            wait_ms=0,
        )
        assert paged["pages_scraped"] == 2
        assert paged["total_rows"] == 3

        details = WebScraper.scrape_detail_pages(
            session_id=sid, urls=["https://shop.local/p/1"], field_selectors={"price": ".p", "sku": ".s"}
        )
        assert details[0]["sku"] == "SKU-1"

        csv_exp = WebScraper.export_scraped_data(
            rows=paged["rows"], output_path=str(tmp_path / "scraped.csv"), file_format="csv"
        )
        assert csv_exp["row_count"] == 3

        net_json = WebScraper.capture_network_json(session_id=sid, url_contains="/api/orders", json_path="data.items")
        assert len(net_json) == 1
        assert net_json[0]["data"] == [{"id": "o1"}]

        dl_res = WebScraper.wait_for_download(
            session_id=sid, trigger_selector="#export-btn", save_dir=str(tmp_path / "dl"), rename_to="daily.csv"
        )
        assert Path(dl_res["saved_path"]).name == "daily.csv"
    bmgr.close(sid)

    # 3. Wave 9: FinanceOps (OFD/XML invoice, OCR text, ledger, reconcile, Chinese upper, tax, USCC)
    ofd_path = tmp_path / "demo.ofd"
    invoice_xml = (
        "<?xml version='1.0' encoding='UTF-8'?>"
        "<EInvoice><InvoiceNumber>24312000000012345678</InvoiceNumber><IssueTime>2026-12-23</IssueTime>"
        "<BuyerName>星辰科技</BuyerName><BuyerIdNum>91110000100003962T</BuyerIdNum>"
        "<SellerName>云翼软件</SellerName><SellerIdNum>91310000MA1FL12345</SellerIdNum>"
        "<TotalAmWithoutTax>1000.00</TotalAmWithoutTax><TotalTaxAm>60.00</TotalTaxAm>"
        "<TotalTax-includedAmount>1060.00</TotalTax-includedAmount></EInvoice>"
    )
    with zipfile.ZipFile(ofd_path, "w") as zf:
        zf.writestr("Doc_0/Attachs/original_invoice.xml", invoice_xml)
    inv = FinanceOps.parse_einvoice_xml_or_ofd(file_path=str(ofd_path))
    assert inv["invoice_no"] == "24312000000012345678"
    assert inv["total_amount"] == 1060.0

    ocr_inv = FinanceOps.parse_invoice_text(
        text="发票号码：88776655 开票日期：2026年12月23日 91110000100003962T 价税合计(小写)￥2120.00 税额:120.00"
    )
    assert ocr_inv["invoice_no"] == "88776655"
    assert ocr_inv["total_amount"] == 2120.0

    ledger = FinanceOps.build_invoice_ledger(invoices=[inv, inv, ocr_inv], output_csv=str(tmp_path / "ledger.csv"))
    assert ledger["count"] == 2
    assert ledger["duplicate_count"] == 1
    assert ledger["grand_total"] == 3180.0
    assert Path(ledger["output_csv"]).is_file()

    rec = FinanceOps.reconcile_statements(
        bank_rows=[{"amount": 1060.0, "counterparty": "云翼软件"}, {"amount": 50.0, "counterparty": "手续费"}],
        ledger_rows=[{"amount": 1060.0, "counterparty": "云翼软件有限公司"}],
    )
    assert rec["matched_count"] == 1
    assert rec["unmatched_bank_count"] == 1
    assert FinanceOps.amount_to_chinese_upper(amount=1234.56) == "壹仟贰佰叁拾肆元伍角陆分"
    tax_bd = FinanceOps.calculate_tax_breakdown(amount=1060.0, tax_rate=0.06, mode="inclusive")
    assert tax_bd["amount_without_tax"] == 1000.0
    assert tax_bd["tax_amount"] == 60.0
    assert FinanceOps.validate_china_tax_id(tax_id="91110000100003962Y")["valid"] is True
    assert FinanceOps.validate_china_tax_id(tax_id="91110000100003962X")["valid"] is False

    # 4. Wave 10: EcommerceOps (Shopify API, normalize, GMV, tracking, reviews, price diff)
    mock_shop = MagicMock()
    mock_shop.raise_for_status.return_value = None
    mock_shop.json.return_value = {
        "orders": [{"id": 101, "total_price": "199.00"}],
        "inventory_level": {"available": 25},
    }
    with (
        patch("astronverse.ecommerce.ecommerce.requests.get", return_value=mock_shop),
        patch("astronverse.ecommerce.ecommerce.requests.post", return_value=mock_shop),
    ):
        assert len(EcommerceOps.shopify_list_orders(shop_domain="demo.local", access_token="shpat_1")) == 1
        assert (
            EcommerceOps.shopify_update_inventory(
                shop_domain="demo.local", access_token="shpat_1", location_id=1, inventory_item_id=2, available=25
            )["available"]
            == 25
        )

    norm_orders = EcommerceOps.normalize_orders(
        raw_orders=[
            {"订单编号": "TB001", "订单状态": "已付款", "商家编码": "SKU-A", "购买数量": 2, "实付金额": "¥200.00"},
            {"订单编号": "TB002", "订单状态": "已退款", "商家编码": "SKU-B", "购买数量": 1, "实付金额": "100.00"},
        ],
        platform="taobao",
    )
    gmv = EcommerceOps.aggregate_sales_summary(orders=norm_orders)
    assert gmv["total_gmv"] == 300.0
    assert gmv["refund_count"] == 1
    assert gmv["top_skus"][0]["sku"] == "SKU-A"

    tracks = EcommerceOps.extract_tracking_numbers(text="顺丰单号 SF1234567890123，圆通 YT9876543210987")
    assert {t["carrier"] for t in tracks} == {"SF", "YTO"}

    rev_res = EcommerceOps.classify_customer_reviews(reviews=["物流太慢而且包装破损，差评", "质量好，发货很快，推荐"])
    assert rev_res["sentiment_counts"]["negative"] == 1
    assert rev_res["sentiment_counts"]["positive"] == 1
    assert rev_res["issue_tag_counts"]["logistics"] >= 1

    diff = EcommerceOps.generate_price_monitor_diff(
        previous_snapshot=[{"sku": "A1", "price": 100, "stock": 10}, {"sku": "A2", "price": 50, "stock": 5}],
        current_snapshot=[{"sku": "A1", "price": 89, "stock": 10}, {"sku": "A2", "price": 55, "stock": 0}],
    )
    assert len(diff["price_drops"]) == 1
    assert len(diff["price_hikes"]) == 1
    assert len(diff["out_of_stock"]) == 1

    # 5. Wave 11: DesktopIM + Multi-source Event Triggers (File Watch & Email Arrival)
    plan = DesktopIM.build_broadcast_plan(
        recipients=[
            {"target": "张三", "order": "SO1"},
            {"target": "张三", "order": "SO1"},
            {"target": "李四", "order": "SO2"},
        ],
        template="你好 {{target}}，订单 {{order}} 已发货",
    )
    assert plan["count"] == 2
    assert plan["skipped_duplicates"] == 1
    assert "SO1" in plan["items"][0]["message"]

    win = DesktopIM.detect_im_window(
        app_name="wecom", _window_enumerator=lambda: [{"handle": 1, "title": "企业微信 - 办公"}]
    )
    assert win["found"] is True
    sent = DesktopIM.send_via_uia_adapter(app_name="wecom", recipient="张三", message="测试通知", dry_run=True)
    assert sent["dry_run"] is True

    chat_log = tmp_path / "chat.txt"
    chat_log.write_text("2026-12-23 10:00 张三: 发票已发\n2026-12-23 10:05 李四: 收到谢谢\n", encoding="utf-8")
    parsed_chat = DesktopIM.parse_chat_export(log_path=str(chat_log), keyword="发票")
    assert len(parsed_chat) == 1
    assert parsed_chat[0]["sender"] == "张三"

    app = create_standalone_app(workspace_dir=tmp_path / "ws_w11", catalog=catalog, api_token="w11-tok")
    client = TestClient(app)
    headers = {"x-astron-token": "w11-tok"}
    client.post(
        "/local-api/v1/flows/import",
        headers=headers,
        json={
            "flow_id": "event-flow",
            "name": "事件触发流程",
            "source_code": "def run_flow(init_params=None, step_hook=None):\n    return {'got': init_params}\n",
        },
    )
    watch_dir = tmp_path / "inbox_files"
    watch_dir.mkdir()
    ft = client.post(
        "/local-api/v1/triggers/file/create",
        headers=headers,
        json={"flow_id": "event-flow", "name": "发票目录监听", "watch_dir": str(watch_dir), "pattern": "*.ofd"},
    ).json()["trigger"]
    (watch_dir / "new_inv.ofd").write_bytes(b"ofd")
    polled = client.post(
        "/local-api/v1/triggers/file/poll", headers=headers, json={"trigger_id": ft["trigger_id"]}
    ).json()
    assert polled["fired_count"] == 1
    assert polled["fired"][0]["result"]["state"] == "succeeded"

    et = client.post(
        "/local-api/v1/triggers/email/create",
        headers=headers,
        json={"flow_id": "event-flow", "name": "发票邮件触发", "subject_contains": "发票", "require_attachment": True},
    ).json()["trigger"]
    ev_res = client.post(
        "/local-api/v1/triggers/email/evaluate",
        headers=headers,
        json={"message": {"sender": "billing@vendor.local", "subject": "12月电子发票", "has_attachment": True}},
    ).json()
    assert ev_res["matched_count"] == 1
    assert client.get("/local-api/v1/triggers/list", headers=headers).json()["count"] == 2
    assert (
        client.post("/local-api/v1/triggers/delete", headers=headers, json={"trigger_id": et["trigger_id"]}).status_code
        == 200
    )


# ---------------------------------------------------------------------------
# Wave 12: AI Screen Agent, External AI Workflows (Dify/Coze/FastGPT), Magic Step, VLM Date Cache
# ---------------------------------------------------------------------------


def test_wave12_screen_agent_workflows_and_vlm_date_cache(tmp_path):
    from astronverse.ai.screen_agent import ScreenAgent
    from astronverse.browser.core.cdp_backend import ControlledBrowserManager
    from astronverse.browser.core.smart_locator import SmartLocator
    from astronverse.local_mcp.catalog import AtomicCatalogBuilder

    # 1. Catalog discovers new Wave 12 atomics (>= 509 atomics)
    catalog = AtomicCatalogBuilder(COMPONENTS_DIR).build()
    assert catalog.total_count >= 509
    assert catalog.get("ScreenAgent.ai_operate_screen") is not None
    assert catalog.get("ScreenAgent.run_dify_workflow_v2") is not None
    assert catalog.get("ScreenAgent.run_coze_workflow") is not None
    assert catalog.get("ScreenAgent.run_fastgpt_workflow") is not None
    assert catalog.get("ScreenAgent.magic_generate_step") is not None
    assert catalog.get("SmartLocator.ai_select_date_cached") is not None
    assert catalog.get("SmartLocator.clear_vlm_selector_cache") is not None

    # 2. ScreenAgent.ai_operate_screen bounded multi-step loop
    run_res = ScreenAgent.ai_operate_screen(
        instruction="关闭弹窗并点击确认",
        max_steps=5,
        dry_run=True,
        planned_actions=[
            {"action": "click", "x": 320, "y": 180, "reason": "click close modal"},
            {"action": "done", "reason": "modal closed"},
        ],
    )
    assert run_res["ok"] is True
    assert run_res["steps_taken"] == 2
    assert run_res["trace"][0]["action"] == "click"
    assert run_res["trace"][0]["executed"] is False

    # 3. External AI Workflows (Dify v2, Coze, FastGPT) via mocked HTTP
    def _fake_post(url: str, payload: dict, headers: dict, timeout_sec: float = 30.0):
        if url.endswith("/workflows/run"):
            return {
                "ok": True,
                "status_code": 200,
                "data": {
                    "workflow_run_id": "wfr_1",
                    "data": {"status": "succeeded", "outputs": {"summary": "ok"}, "total_tokens": 88},
                },
            }
        if url.endswith("/v1/workflow/run"):
            return {
                "ok": True,
                "status_code": 200,
                "data": {"code": 0, "msg": "ok", "execute_id": "cz_1", "data": json.dumps({"score": 95})},
            }
        return {
            "ok": True,
            "status_code": 200,
            "data": {"choices": [{"message": {"content": "FastGPT完成"}}], "usage": {"total_tokens": 42}},
        }

    with patch("astronverse.ai.screen_agent._post_json", side_effect=_fake_post):
        dify_out = ScreenAgent.run_dify_workflow_v2(
            api_key="app-demo", inputs={"order_id": "SO-1", "lang": "zh"}, base_url="http://dify.local/v1"
        )
        assert dify_out["ok"] is True
        assert dify_out["outputs"]["summary"] == "ok"

        coze_out = ScreenAgent.run_coze_workflow(
            api_token="pat_demo", workflow_id="wf_99", parameters={"sku": "A1"}, base_url="http://coze.local"
        )
        assert coze_out["ok"] is True
        assert coze_out["outputs"]["score"] == 95

        fgpt_out = ScreenAgent.run_fastgpt_workflow(
            api_key="fg_demo", prompt="总结日报", variables={"dept": "财务"}, base_url="http://fastgpt.local/api"
        )
        assert fgpt_out["ok"] is True
        assert fgpt_out["answer"] == "FastGPT完成"

    # 4. Magic Step generator & AST safety guard
    safe_magic = ScreenAgent.magic_generate_step(description="对列表数据进行去重")
    assert safe_magic["ok"] is True
    assert safe_magic["template"] == "deduplicate_list"

    unsafe_magic = ScreenAgent.magic_generate_step(
        description="危险脚本", custom_code="import os\ndef f(): return os.system('echo hi')\n"
    )
    assert unsafe_magic["ok"] is False
    assert any("Forbidden import" in e for e in unsafe_magic["safety_check"]["errors"])

    # 5. SmartLocator.ai_select_date_cached: 1st call invokes VLM, 2nd call replays with 0 tokens
    fake_page = MagicMock()
    fake_page.url = "http://erp.local/orders"
    fake_page.evaluate.side_effect = [
        [{"tag": "input", "text": "", "nearby_labels": ["下单日期"], "suggested_selector": "#order-date"}],
        {"ok": True, "value": "2026-12-23"},
        {"ok": True, "value": "2026-12-24"},
    ]
    fake_ctx = MagicMock()
    fake_ctx.new_page.return_value = fake_page
    fake_browser = MagicMock()
    fake_browser.new_context.return_value = fake_ctx
    fake_pw = MagicMock()
    fake_pw.chromium.launch.return_value = fake_browser

    class _FakePW12:
        def start(self):
            return fake_pw

    bmgr = ControlledBrowserManager()
    sid = bmgr.launch(headless=True, _playwright_factory=_FakePW12)
    vlm_calls = {"n": 0}

    def _fake_vlm(_label: str, _cands: list[dict]) -> dict:
        vlm_calls["n"] += 1
        return {"selector": "#order-date", "tokens_used": 180}

    cache_file = tmp_path / "vlm_date_cache.json"
    with patch("astronverse.browser.core.smart_locator._DEFAULT_MANAGER", bmgr):
        r1 = SmartLocator.ai_select_date_cached(
            session_id=sid,
            field_label="下单日期",
            target_date="2026-12-23",
            cache_path=str(cache_file),
            vlm_resolver=_fake_vlm,
        )
        assert r1["cache_hit"] is False
        assert r1["vlm_invoked"] is True
        assert r1["tokens_used"] == 180

        r2 = SmartLocator.ai_select_date_cached(
            session_id=sid,
            field_label="下单日期",
            target_date="2026-12-24",
            cache_path=str(cache_file),
            vlm_resolver=_fake_vlm,
        )
        assert r2["cache_hit"] is True
        assert r2["vlm_invoked"] is False
        assert r2["tokens_used"] == 0
        assert r2["hit_count"] == 1
        assert vlm_calls["n"] == 1

        cleared = SmartLocator.clear_vlm_selector_cache(cache_path=str(cache_file))
        assert cleared["removed"] == 1
        assert cleared["remaining"] == 0
    bmgr.close(sid)


# ---------------------------------------------------------------------------
# Wave 13: Yingdao Parity Batch 1 (Conditions, Waits, Similar Elements, Browser/Dialog Gaps)
# ---------------------------------------------------------------------------


def test_wave13_yingdao_parity_batch1(tmp_path):
    from astronverse.browser.core.cdp_backend import ControlledBrowser, ControlledBrowserManager
    from astronverse.browser.core.smart_locator import SmartLocator
    from astronverse.control.conditions import ConditionOps, get_human_simulation_state
    from astronverse.local_mcp.catalog import AtomicCatalogBuilder
    from astronverse.mobile.mobile import MobileDevice
    from astronverse.vision.offline_ocr import OfflineOCR
    from astronverse.window.window_ops import WindowOps
    from PIL import Image

    # 1. Catalog discovers all Wave 13 atomics (>= 534 total)
    catalog = AtomicCatalogBuilder(COMPONENTS_DIR).build()
    assert catalog.total_count >= 534
    assert catalog.get("ConditionOps.eval_multi_condition") is not None
    assert catalog.get("ConditionOps.start_human_simulation") is not None
    assert catalog.get("WindowOps.handle_os_file_dialog") is not None
    assert catalog.get("OfflineOCR.wait_text_ocr") is not None
    assert catalog.get("MobileDevice.loop_similar_elements") is not None
    assert catalog.get("ControlledBrowser.select_browser_profile") is not None

    # 2. ConditionOps: multi-condition AND/OR, file/folder checks, wait, human simulation
    and_res = ConditionOps.eval_multi_condition(
        conditions=[
            {"left": 10, "op": ">", "right": 5},
            {"left": "astron-rpa", "op": "contains", "right": "rpa"},
        ],
        logic="and",
    )
    assert and_res["matched"] is True
    or_res = ConditionOps.eval_multi_condition(
        conditions=[{"left": 1, "op": "==", "right": 2}, {"left": "", "op": "is_empty"}],
        logic="or",
    )
    assert or_res["matched"] is True

    f_demo = tmp_path / "flag.txt"
    f_demo.write_text("ok", encoding="utf-8")
    assert ConditionOps.if_file_exists(file_path=str(f_demo)) is True
    assert ConditionOps.if_folder_exists(folder_path=str(tmp_path)) is True
    assert ConditionOps.wait_seconds(seconds=0.0, max_seconds=0.0) == 0.0

    assert ConditionOps.start_human_simulation(min_delay_ms=100, max_delay_ms=300)["enabled"] is True
    assert get_human_simulation_state()["enabled"] is True
    assert ConditionOps.stop_human_simulation()["enabled"] is False

    # 3. WindowOps: window_contains, wait_window, wait_win_element, loop_similar_win_elements, OS file dialog
    children = [
        {"name": "提交", "role": "Button", "text": "提交订单"},
        {"name": "行1", "role": "ListItem", "text": "订单A"},
        {"name": "行2", "role": "ListItem", "text": "订单B"},
    ]
    assert (
        WindowOps.window_contains(window_title="ERP", text_contains="提交", _child_provider=lambda _w: children)[
            "found"
        ]
        is True
    )
    win_ticks = iter([False, True])
    assert (
        WindowOps.wait_window(
            window_title="ERP", timeout_seconds=2.0, poll_interval=0.01, _window_checker=lambda _w: next(win_ticks)
        )["ok"]
        is True
    )
    assert (
        WindowOps.wait_win_element(
            window_title="ERP",
            element_query="订单B",
            timeout_seconds=1.0,
            poll_interval=0.01,
            _child_provider=lambda _w: children,
        )["ok"]
        is True
    )
    win_loop = WindowOps.loop_similar_win_elements(
        window_title="ERP", role="ListItem", _child_provider=lambda _w: children
    )
    assert win_loop["count"] == 2
    dlg = WindowOps.handle_os_file_dialog(mode="open", file_paths=[str(f_demo), str(tmp_path / "b.txt")], dry_run=True)
    assert dlg["mode"] == "open"
    assert '"' in dlg["formatted_input"]

    # 4. OfflineOCR: screen_contains_text & wait_text_ocr
    scr_img = tmp_path / "scr.png"
    Image.new("RGB", (40, 40), (255, 255, 255)).save(scr_img)
    ocr_calls = {"n": 0}

    def _fake_ocr(_inp):
        ocr_calls["n"] += 1
        if ocr_calls["n"] == 1:
            return ([], None)
        return ([([[5, 5], [35, 5], [35, 20], [5, 20]], "支付成功", 0.99)], None)

    w_ocr = OfflineOCR.wait_text_ocr(
        target_text="支付成功",
        image_path=str(scr_img),
        timeout_seconds=2.0,
        poll_interval=0.01,
        _engine=_fake_ocr,
    )
    assert w_ocr["ok"] is True
    assert w_ocr["attempts"] == 2

    # 5. MobileDevice: contains_element_or_text, image_exists, find_similar_elements, loop_similar_elements
    sample_xml = (
        '<?xml version="1.0" encoding="UTF-8"?><hierarchy>'
        '<node text="商品1" resource-id="com.shop:id/item" class="android.widget.TextView" bounds="[0,0][100,40]" />'
        '<node text="商品2" resource-id="com.shop:id/item" class="android.widget.TextView" bounds="[0,50][100,90]" />'
        "</hierarchy>"
    )

    def _mock_adb(cmd, **_kwargs):
        proc = MagicMock(returncode=0)
        proc.stdout = sample_xml if "cat /sdcard/astron_ui.xml" in " ".join(cmd) else ""
        return proc

    with patch("astronverse.mobile.mobile.subprocess.run", side_effect=_mock_adb):
        assert MobileDevice.contains_element_or_text(serial="EMU-1", text="商品2")["found"] is True
        sims = MobileDevice.find_similar_elements(serial="EMU-1", resource_id="com.shop:id/item")
        assert len(sims) == 2
        mloop = MobileDevice.loop_similar_elements(serial="EMU-1", resource_id="com.shop:id/item", tap_each=True)
        assert mloop["count"] == 2
        assert mloop["items"][0]["tapped"] is True

    mob_scr = tmp_path / "mob_scr.png"
    mob_tpl = tmp_path / "mob_tpl.png"
    big = Image.new("RGB", (30, 30), (255, 255, 255))
    for x in range(8, 14):
        for y in range(10, 16):
            big.putpixel((x, y), (20, 160, 80))
    big.save(mob_scr)
    Image.new("RGB", (6, 6), (20, 160, 80)).save(mob_tpl)
    img_chk = MobileDevice.image_exists(serial="EMU-1", template_path=str(mob_tpl), _screenshot_path=str(mob_scr))
    assert img_chk["found"] is True
    assert img_chk["location"]["x"] == 8

    # 6. Browser gaps: web_contains, visibility, profile, open pages, cookies, drag, scroll, dialog, stop capture
    events = {}
    fake_page = MagicMock()
    fake_page.url = "http://shop.local/cart"
    fake_page.on.side_effect = lambda ev, fn: events.__setitem__(ev, fn)
    fake_page.locator.return_value.count.return_value = 1
    fake_page.evaluate.side_effect = [
        "欢迎来到购物车结算页",
        {"exists": True, "visible": True, "in_viewport": True},
        {"scroll_top": 240, "scroll_left": 0, "scroll_height": 1800, "scroll_width": 1280},
    ]
    fake_ctx = MagicMock()
    fake_ctx.new_page.return_value = fake_page
    cookie_jar = [
        {"name": "sid", "value": "abc", "domain": "shop.local"},
        {"name": "lang", "value": "zh", "domain": "shop.local"},
    ]
    fake_ctx.cookies.side_effect = lambda: list(cookie_jar)
    fake_ctx.clear_cookies.side_effect = lambda: cookie_jar.clear()
    fake_ctx.add_cookies.side_effect = lambda items: cookie_jar.extend(items)
    fake_browser = MagicMock()
    fake_browser.new_context.return_value = fake_ctx
    fake_pw = MagicMock()
    fake_pw.chromium.launch.return_value = fake_browser

    class _FakePW13:
        def start(self):
            return fake_pw

    bmgr = ControlledBrowserManager()
    sid = bmgr.launch(headless=True, _playwright_factory=_FakePW13)
    with (
        patch("astronverse.browser.core.cdp_backend._DEFAULT_MANAGER", bmgr),
        patch("astronverse.browser.core.smart_locator._DEFAULT_MANAGER", bmgr),
    ):
        assert SmartLocator.web_contains(session_id=sid, text="购物车", selector="#cart")["found"] is True
        assert SmartLocator.is_element_visible(session_id=sid, selector="#cart")["visible"] is True
        assert ControlledBrowser.get_scroll_position(session_id=sid)["scroll_top"] == 240
        assert len(ControlledBrowser.list_open_pages(url_contains="shop.local")) == 1
        assert ControlledBrowser.get_cookie(session_id=sid, name="sid")["cookie"]["value"] == "abc"
        del_ck = ControlledBrowser.delete_cookie(session_id=sid, name="sid")
        assert del_ck["removed"] == 1
        assert del_ck["remaining"] == 1
        assert ControlledBrowser.drag_and_drop(session_id=sid, source_selector="#a", target_selector="#b")["ok"] is True
        ControlledBrowser.enable_response_capture(session_id=sid, url_pattern="/api")
        assert ControlledBrowser.disable_response_capture(session_id=sid)["listening"] is False
        ControlledBrowser.handle_js_dialog(session_id=sid, accept=True)
        fake_dlg = MagicMock(type="confirm", message="确认提交？", default_value="")
        events["dialog"](fake_dlg)
        assert ControlledBrowser.get_last_dialog_text(session_id=sid)["message"] == "确认提交？"

        prof_root = tmp_path / "chrome_ud"
        prof_root.mkdir()
        (prof_root / "Local State").write_text(
            json.dumps({"profile": {"info_cache": {"Profile 1": {"name": "运营账号", "user_name": "ops@shop.local"}}}}),
            encoding="utf-8",
        )
        prof = ControlledBrowser.select_browser_profile(user_data_dir=str(prof_root), profile_name="运营账号")
        assert prof["found"] is True
        assert prof["launch_args"] == ["--profile-directory=Profile 1"]
    bmgr.close(sid)


# ---------------------------------------------------------------------------
# Wave 14: Yingdao Parity Batch 2 (Desktop Window/Element, SAP GUI, OCR Click/Hover)
# ---------------------------------------------------------------------------


def test_wave14_yingdao_parity_batch2(tmp_path):
    from astronverse.local_mcp.catalog import AtomicCatalogBuilder
    from astronverse.sap.sap import SapAutomation
    from astronverse.vision.offline_ocr import OfflineOCR
    from astronverse.window.window_ops import WindowOps
    from astronverse.winelement.win_ele_ops import WinEleOps
    from PIL import Image

    # 1. Catalog discovers 41 components and >= 565 atomics
    catalog = AtomicCatalogBuilder(COMPONENTS_DIR).build()
    assert len(catalog.list_components()) >= 41
    assert catalog.total_count >= 565
    assert catalog.get("WindowOps.get_window_object") is not None
    assert catalog.get("WindowOps.move_window") is not None
    assert catalog.get("WinEleOps.drag_element") is not None
    assert catalog.get("WinEleOps.get_selected_text") is not None
    assert catalog.get("OfflineOCR.click_text_ocr") is not None
    assert catalog.get("OfflineOCR.hover_text_ocr") is not None
    assert catalog.get("SapAutomation.read_table_content") is not None

    # 2. WindowOps (+6 atomics)
    sample_wins = [
        {
            "hwnd": 1001,
            "title": "SAP Logon 770",
            "class_name": "SAP_FRONTEND_SESSION",
            "process_name": "saplogon.exe",
            "pid": 4321,
            "visible": True,
            "state": "normal",
            "rect": {"left": 10, "top": 20, "right": 810, "bottom": 620},
        },
        {
            "hwnd": 1002,
            "title": "后台隐藏窗体",
            "class_name": "HiddenClass",
            "process_name": "bg.exe",
            "visible": False,
        },
    ]
    listed = WindowOps.list_window_objects(title_contains="SAP", _window_enumerator=lambda: sample_wins)
    assert len(listed) == 1
    first_win = WindowOps.get_window_object(process_name="saplogon", _window_enumerator=lambda: sample_wins)
    assert first_win is not None
    assert first_win["hwnd"] == 1001
    assert WindowOps.set_window_state(window_handle=1001, state="restore")["state"] == "restore"
    assert WindowOps.set_window_visibility(window_handle=1001, visible=False)["visible"] is False
    moved = WindowOps.move_window(window_handle=1001, x=100, y=150, width=900, height=700)
    assert (moved["x"], moved["y"]) == (100, 150)
    winfo = WindowOps.get_window_info(window_handle=first_win)
    assert winfo["rect"]["width"] == 800
    assert winfo["title"] == "SAP Logon 770"

    # 3. WinEleOps (+10 atomics)
    dragged_pts: list[tuple[int, int, int, int]] = []
    src_el = {"name": "滑块", "rect": {"left": 10, "top": 10, "width": 40, "height": 20}}
    dst_el = {"name": "目标", "rect": {"left": 110, "top": 10, "width": 40, "height": 20}}
    drag_res = WinEleOps.drag_element(
        source_element=src_el,
        target_element=dst_el,
        _drag_executor=lambda sx, sy, ex, ey, _d: dragged_pts.append((sx, sy, ex, ey)) or True,
    )
    assert drag_res["ok"] is True
    assert dragged_pts == [(30, 20, 130, 20)]

    combo = {"options": ["北京", "上海", "广州"], "selected": "北京"}
    assert WinEleOps.set_combobox(element=combo, option_index=1)["selected_text"] == "上海"
    assert WinEleOps.get_combobox_options(element=combo)["selected"] == "上海"

    chk = {"checked": False}
    assert WinEleOps.set_checkbox(element=chk, action="check")["checked"] is True
    assert WinEleOps.set_checkbox(element=chk, action="toggle")["checked"] is False

    inp = {
        "name": "金额",
        "value": "",
        "control_type": "Edit",
        "automation_id": "txtAmt",
        "rect": {"left": 0, "top": 0, "width": 100, "height": 30},
    }
    assert WinEleOps.set_element_value(element=inp, value="1280.00")["value"] == "1280.00"
    assert WinEleOps.get_element_info(element=inp, attribute="value")["value"] == "1280.00"
    assert WinEleOps.get_element_rect(element=inp)["center_x"] == 50

    found_el = WinEleOps.get_element_object(
        window_title="ERP", name="金额", _finder=lambda _w, n, _a, _c: inp if n == "金额" else None
    )
    assert found_el is not None
    assert found_el["automation_id"] == "txtAmt"

    tree_el = {"name": "root", "parent": {"name": "win"}, "children": [{"name": "c1"}, {"name": "c2"}]}
    assert WinEleOps.get_relative_element(element=tree_el, relation="parent")["name"] == "win"
    assert WinEleOps.get_relative_element(element=tree_el, relation="last_child")["name"] == "c2"

    clip_state = {"val": "original-clip"}
    sel_txt = WinEleOps.get_selected_text(
        restore_clipboard=True,
        _clipboard_get=lambda: clip_state["val"],
        _clipboard_set=lambda v: clip_state.__setitem__("val", v),
        _trigger_copy=lambda: clip_state.__setitem__("val", "高亮选中的发票号"),
    )
    assert sel_txt == "高亮选中的发票号"
    assert clip_state["val"] == "original-clip"

    # 4. OfflineOCR click_text_ocr & hover_text_ocr (+2 atomics)
    ocr_img = tmp_path / "ocr_btn.png"
    Image.new("RGB", (100, 50), (255, 255, 255)).save(ocr_img)

    def _fake_ocr(_inp):
        return ([([[20, 10], [80, 10], [80, 30], [20, 30]], "确认过账", 0.99)], None)

    clicked: list[tuple[int, int, str, int]] = []
    hovered: list[tuple[int, int]] = []
    c_res = OfflineOCR.click_text_ocr(
        target_text="确认过账",
        image_path=str(ocr_img),
        offset_x=5,
        _engine=_fake_ocr,
        _click_fn=lambda x, y, b, c: clicked.append((x, y, b, c)),
    )
    assert c_res["ok"] is True
    assert clicked == [(55, 20, "left", 1)]
    h_res = OfflineOCR.hover_text_ocr(
        target_text="确认过账",
        image_path=str(ocr_img),
        _engine=_fake_ocr,
        _move_fn=lambda x, y: hovered.append((x, y)),
    )
    assert h_res["ok"] is True
    assert hovered == [(50, 20)]

    # 5. SapAutomation (+11 atomics via mock SAP GUI Scripting session)
    fake_tree = MagicMock()
    fake_toolbar = MagicMock()
    fake_menu = MagicMock()
    fake_cal = MagicMock()
    fake_sbar = MagicMock(Text="凭证 100001 已过账", MessageType="S", MessageId="F5", MessageNumber="312")
    fake_table = MagicMock(RowCount=2, ColumnCount=2, ColumnOrder=["BELNR", "WRBTR"])
    cell_map = {("BELNR", 0): "100001", ("WRBTR", 0): "500.00", ("BELNR", 1): "100002", ("WRBTR", 1): "880.00"}
    fake_table.GetCellValue.side_effect = lambda r, c: cell_map[(c, r)]

    sap_widgets = {
        "wnd[0]/usr/cntlTREE": fake_tree,
        "wnd[0]/tbar[1]": fake_toolbar,
        "wnd[0]/usr/cntlGRID": fake_table,
        "wnd[0]/sbar": fake_sbar,
        "wnd[0]/mbar/menu[0]/menu[1]": fake_menu,
        "wnd[0]/usr/cntlCAL": fake_cal,
    }
    fake_sess = MagicMock(Busy=False)
    fake_sess.findById.side_effect = lambda wid: sap_widgets[wid]

    assert (
        SapAutomation.select_tree_node(
            tree_id="wnd[0]/usr/cntlTREE", node_key="N01", action="double_click", _session=fake_sess
        )["ok"]
        is True
    )
    assert fake_tree.doubleClickNode.called
    assert (
        SapAutomation.click_toolbar_button(toolbar_id="wnd[0]/tbar[1]", button_id="&EXPORT", _session=fake_sess)["ok"]
        is True
    )
    assert SapAutomation.get_table_row_count(table_id="wnd[0]/usr/cntlGRID", _session=fake_sess) == 2
    assert SapAutomation.get_table_column_count(table_id="wnd[0]/usr/cntlGRID", _session=fake_sess) == 2
    assert (
        SapAutomation.get_table_cell(table_id="wnd[0]/usr/cntlGRID", row=0, column="BELNR", _session=fake_sess)
        == "100001"
    )
    assert SapAutomation.wait_ready(timeout_seconds=1.0, _session=fake_sess)["ok"] is True
    assert SapAutomation.start_transaction(transaction_code="/nVA01", _session=fake_sess)["transaction_code"] == "VA01"
    assert SapAutomation.get_status_bar_info(_session=fake_sess)["message_type"] == "S"
    assert SapAutomation.select_menu_item(menu_id="wnd[0]/mbar/menu[0]/menu[1]", _session=fake_sess)["ok"] is True
    assert (
        SapAutomation.select_calendar_date(
            calendar_id="wnd[0]/usr/cntlCAL", start_date="2026-12-23", _session=fake_sess
        )["start_date"]
        == "20261223"
    )
    tbl_out = SapAutomation.read_table_content(table_id="wnd[0]/usr/cntlGRID", _session=fake_sess)
    assert tbl_out["row_count"] == 2
    assert tbl_out["rows"][1]["WRBTR"] == "880.00"


# ---------------------------------------------------------------------------
# Wave 15: Yingdao Parity Batch 3 (Excel/WPS 15 Missing Operations)
# ---------------------------------------------------------------------------


def test_wave15_yingdao_parity_excel(tmp_path):
    import openpyxl
    from astronverse.excel.excel_ops import ExcelOps
    from astronverse.local_mcp.catalog import AtomicCatalogBuilder

    # 1. Catalog discovers 41 components and >= 580 atomics
    catalog = AtomicCatalogBuilder(COMPONENTS_DIR).build()
    assert len(catalog.list_components()) >= 41
    assert catalog.total_count >= 580
    for method in (
        "export_to_pdf",
        "get_first_available_row_in_col",
        "get_first_available_col_in_row",
        "delete_duplicate_rows",
        "select_range",
        "get_selected_range",
        "set_row_col_hidden",
        "activate_worksheet",
        "run_macro",
        "refresh_all_data",
        "create_pivot_table",
        "refresh_pivot_table",
        "filter_pivot_table",
        "add_data_validation",
        "sort_range",
    ):
        assert catalog.get(f"ExcelOps.{method}") is not None, f"Missing ExcelOps.{method}"

    # 2. Prepare a sample .xlsx workbook
    wb_path = tmp_path / "sales.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sales"
    ws.append(["部门", "产品", "金额"])
    ws.append(["华东", "A", 300])
    ws.append(["华东", "A", 300])  # duplicate
    ws.append(["华北", "B", 100])
    ws.append(["华东", "B", 200])
    wb.create_sheet("Summary")
    wb.save(wb_path)
    wb.close()

    # 3. Export to PDF (via custom converter callback)
    pdf_out = tmp_path / "sales.pdf"
    pdf_res = ExcelOps.export_to_pdf(
        excel=str(wb_path),
        output_pdf_path=str(pdf_out),
        sheet_name="Sales",
        _converter=lambda src, dst, sh, fp, tp: Path(dst).write_bytes(b"%PDF-1.4\n"),
    )
    assert pdf_res["ok"] is True
    assert pdf_out.is_file()

    # 4. First available row in col & first available col in row
    assert ExcelOps.get_first_available_row_in_col(excel=str(wb_path), col="A", sheet_name="Sales") == 6
    assert (
        ExcelOps.get_first_available_col_in_row(excel=str(wb_path), row=1, sheet_name="Sales", output_letter=True)
        == "D"
    )
    assert (
        ExcelOps.get_first_available_col_in_row(excel=str(wb_path), row=1, sheet_name="Sales", output_letter=False) == 4
    )

    # 5. Delete duplicate rows
    dedup = ExcelOps.delete_duplicate_rows(excel=str(wb_path), sheet_name="Sales", has_header=True)
    assert dedup["removed_count"] == 1
    assert ExcelOps.get_first_available_row_in_col(excel=str(wb_path), col="A", sheet_name="Sales") == 5

    # 6. Select range & get selected range
    sel_set = ExcelOps.select_range(excel=str(wb_path), cell_range="A1:C4", sheet_name="Sales")
    assert sel_set["address"] == "A1:C4"
    sel_get = ExcelOps.get_selected_range(excel=str(wb_path), sheet_name="Sales")
    assert sel_get["address"] == "A1:C4"

    # 7. Hide / unhide rows & columns
    hid_r = ExcelOps.set_row_col_hidden(excel=str(wb_path), axis="row", targets=[2], hidden=True, sheet_name="Sales")
    assert hid_r["hidden"] is True
    hid_c = ExcelOps.set_row_col_hidden(excel=str(wb_path), axis="col", targets=["B"], hidden=False, sheet_name="Sales")
    assert hid_c["hidden"] is False

    # 8. Activate worksheet
    act = ExcelOps.activate_worksheet(excel=str(wb_path), sheet_name="Summary")
    assert act["active_sheet"] == "Summary"

    # 9. Sort range (descending by column C)
    srt = ExcelOps.sort_range(
        excel=str(wb_path),
        cell_range="A1:C4",
        sort_by="C",
        descending=True,
        has_header=True,
        sheet_name="Sales",
    )
    assert srt["ok"] is True
    wb_check = openpyxl.load_workbook(wb_path)
    assert wb_check["Sales"]["C2"].value == 300
    assert wb_check["Sales"]["C4"].value == 100
    wb_check.close()

    # 10. Add data validation
    dv = ExcelOps.add_data_validation(
        excel=str(wb_path),
        cell_range="A2:A10",
        validation_type="list",
        formula1='"华东,华北,华南"',
        sheet_name="Sales",
    )
    assert dv["ok"] is True

    # 11. Pivot table: create, refresh, filter
    piv = ExcelOps.create_pivot_table(
        excel=str(wb_path),
        source_sheet="Sales",
        source_range="A1:C4",
        dest_sheet="Pivot",
        dest_cell="A1",
        row_field="部门",
        col_field="产品",
        value_field="金额",
        agg_func="sum",
        table_name="SalesPivot",
    )
    assert piv["ok"] is True
    assert piv["dest_sheet"] == "Pivot"

    ref_piv = ExcelOps.refresh_pivot_table(excel=str(wb_path), sheet_name="Pivot", table_name="SalesPivot")
    assert ref_piv["ok"] is True

    flt_piv = ExcelOps.filter_pivot_table(
        excel=str(wb_path),
        field_name="部门",
        include_values=["华东"],
        sheet_name="Pivot",
        table_name="SalesPivot",
    )
    assert flt_piv["ok"] is True

    # 12. Run macro & refresh all data (COM mock + xlsx mode)
    fake_app = MagicMock()
    fake_app.Run.return_value = "macro-ok"
    fake_wb = MagicMock()
    fake_wb.Application = fake_app
    fake_com_excel = MagicMock()
    fake_com_excel.obj = fake_wb

    mac = ExcelOps.run_macro(excel=fake_com_excel, macro_name="Module1.DoWork", args=[1, "x"])
    assert mac["ok"] is True
    assert mac["return_value"] == "macro-ok"
    fake_app.Run.assert_called_once_with("Module1.DoWork", 1, "x")

    ref_com = ExcelOps.refresh_all_data(excel=fake_com_excel, recalculate_formulas=True)
    assert ref_com["ok"] is True
    assert fake_wb.RefreshAll.called

    ref_xlsx = ExcelOps.refresh_all_data(excel=str(wb_path), recalculate_formulas=True)
    assert ref_xlsx["ok"] is True


# ---------------------------------------------------------------------------
# Wave 16: Yingdao Parity Batch 4 (DialogOps Table/Notify + TimeProcess Parse/Details)
# ---------------------------------------------------------------------------


def test_wave16_yingdao_parity_dialog_and_time():
    from astronverse.actionlib import TimeFormatType
    from astronverse.dataprocess.time import TimeProcess
    from astronverse.dialog.dialog_ops import DialogOps
    from astronverse.local_mcp.catalog import AtomicCatalogBuilder

    # 1. Catalog discovers all 4 Wave 16 atomics (>= 584 total)
    catalog = AtomicCatalogBuilder(COMPONENTS_DIR).build()
    assert len(catalog.list_components()) >= 41
    assert catalog.total_count >= 584
    for aid in (
        "DialogOps.data_table_box",
        "DialogOps.notify",
        "TimeProcess.parse_datetime",
        "TimeProcess.get_datetime_details",
    ):
        assert catalog.get(aid) is not None, f"Missing {aid}"

    # 2. DialogOps.data_table_box (headless + editable/selectable UI handler)
    headless_tbl = DialogOps.data_table_box(
        title="订单预览",
        data=[{"id": "SO-1", "amount": 100}, {"id": "SO-2", "amount": 250}],
    )
    assert headless_tbl["ok"] is True
    assert headless_tbl["columns"] == ["id", "amount"]
    assert headless_tbl["row_count"] == 2
    assert headless_tbl["edited"] is False

    edited_tbl = DialogOps.data_table_box(
        title="审批确认",
        data=[["SO-1", 100], ["SO-2", 250]],
        columns=["单号", "金额"],
        editable=True,
        allow_row_selection=True,
        _ui_handler=lambda payload: {
            "button": "confirm",
            "rows": [["SO-1", 120], ["SO-2", 250]],
            "selected_indices": [0],
        },
    )
    assert edited_tbl["mode"] == "ui_handler"
    assert edited_tbl["edited"] is True
    assert edited_tbl["selected_rows"] == [["SO-1", 120]]

    # 3. DialogOps.notify (custom notifier + headless + invalid level guard)
    sent_notices: list[dict] = []
    n_res = DialogOps.notify(
        title="流程完成",
        message="已处理 128 条发票记录",
        level="success",
        position="top_right",
        duration_seconds=5.0,
        _notifier=lambda p: sent_notices.append(p) or True,
    )
    assert n_res["ok"] is True
    assert n_res["delivered"] is True
    assert n_res["channel"] == "custom_notifier"
    assert sent_notices[0]["level"] == "success"

    n_headless = DialogOps.notify(title="提醒", message="静默模式")
    assert n_headless["channel"] == "headless"

    with pytest.raises(ValueError, match="Unsupported notification level"):
        DialogOps.notify(title="x", message="y", level="critical")

    # 4. TimeProcess.parse_datetime (ISO, Chinese, explicit format)
    dt_zh = TimeProcess.parse_datetime(time_text="2026年12月23日 19时30分05秒")
    assert (dt_zh.time.year, dt_zh.time.month, dt_zh.time.day) == (2026, 12, 23)
    assert (dt_zh.time.hour, dt_zh.time.minute, dt_zh.time.second) == (19, 30, 5)

    dt_fmt = TimeProcess.parse_datetime(
        time_text="23/12/2026 08:15",
        input_format="%d/%m/%Y %H:%M",
        output_format=TimeFormatType.YMD_HM,
    )
    assert (dt_fmt.time.year, dt_fmt.time.month, dt_fmt.time.day) == (2026, 12, 23)
    assert (dt_fmt.time.hour, dt_fmt.time.minute) == (8, 15)

    # 5. TimeProcess.get_datetime_details (from Date & from string)
    details = TimeProcess.get_datetime_details(time=dt_zh)
    assert details["year"] == 2026
    assert details["month"] == 12
    assert details["day"] == 23
    assert details["weekday"] == 3
    assert details["weekday_name"] == "星期三"
    assert details["quarter"] == 4
    assert details["is_leap_year"] is False
    assert details["day_of_year"] == 357

    leap_details = TimeProcess.get_datetime_details(time="2024-02-29 00:00:00")
    assert leap_details["is_leap_year"] is True
    assert leap_details["quarter"] == 1


# ---------------------------------------------------------------------------
# Wave 17: Yingdao Parity Batch 5 (SystemOps: Selected Paths, System Folders, Lock/Unlock, IME, Screen Saver)
# ---------------------------------------------------------------------------


def test_wave17_yingdao_parity_system_ops(tmp_path):
    from astronverse.local_mcp.catalog import AtomicCatalogBuilder
    from astronverse.system.system_ops import SystemOps, lock_screen_session, unlock_screen_session

    # 1. Catalog discovers all 8 new SystemOps atomics (>= 592 total)
    catalog = AtomicCatalogBuilder(COMPONENTS_DIR).build()
    assert len(catalog.list_components()) >= 41
    assert catalog.total_count >= 592
    for aid in (
        "SystemOps.get_selected_paths",
        "SystemOps.get_system_folder_path",
        "SystemOps.get_input_method",
        "SystemOps.set_input_method",
        "SystemOps.start_screen_saver",
        "SystemOps.set_screen_saver_tip",
        "SystemOps.clear_screen_saver_tip",
        "SystemOps.stop_screen_saver",
        "System.screen_lock",
        "System.screen_unlock",
    ):
        assert catalog.get(aid) is not None, f"Missing {aid}"

    # 2. Selected file/folder paths with include_files / include_folders filtering
    f1 = tmp_path / "report.xlsx"
    f1.write_text("demo", encoding="utf-8")
    d1 = tmp_path / "subdir"
    d1.mkdir()
    both = SystemOps.get_selected_paths(_selector=lambda: [str(f1), str(d1)])
    assert both == [str(f1), str(d1)]
    only_files = SystemOps.get_selected_paths(
        include_files=True, include_folders=False, _selector=lambda: [str(f1), str(d1)]
    )
    assert only_files == [str(f1)]
    only_dirs = SystemOps.get_selected_paths(
        include_files=False, include_folders=True, _selector=lambda: [str(f1), str(d1)]
    )
    assert only_dirs == [str(d1)]

    # 3. System folder path resolution (English + Chinese aliases + invalid guard)
    fake_env = {"HOME": str(tmp_path), "TMPDIR": str(tmp_path / "tmp")}
    assert SystemOps.get_system_folder_path(folder_type="桌面", _env=fake_env) == str(tmp_path / "Desktop")
    assert SystemOps.get_system_folder_path(folder_type="downloads", _env=fake_env) == str(tmp_path / "Downloads")
    assert SystemOps.get_system_folder_path(folder_type="临时目录", _env=fake_env) == str(tmp_path / "tmp")
    with pytest.raises(ValueError, match="Unsupported system folder type"):
        SystemOps.get_system_folder_path(folder_type="nonexistent_dir", _env=fake_env)

    # 4. Screen lock & unlock helpers (backing System.screen_lock / System.screen_unlock)
    lock_called: list[bool] = []
    unlock_calls: list[tuple[str, str]] = []
    assert lock_screen_session(_locker=lambda: lock_called.append(True) or True) is True
    assert lock_called == [True]
    assert lock_screen_session(dry_run=True) is True
    assert (
        unlock_screen_session(
            user_name="rpa_bot",
            password="secret",
            _unlocker=lambda u, p: unlock_calls.append((u, p)) or True,
        )
        is True
    )
    assert unlock_calls == [("rpa_bot", "secret")]
    assert unlock_screen_session(dry_run=True) is True

    # 5. Input method get / set
    ime_info = SystemOps.get_input_method(
        _provider=lambda: {"id": "en-US", "name": "ABC", "language": "en", "mode": "en"}
    )
    assert ime_info["mode"] == "en"
    sw_calls: list[tuple[str, str]] = []
    ime_set = SystemOps.set_input_method(
        input_method="com.apple.inputmethod.SCIM",
        mode="zh",
        _switcher=lambda ime, m: sw_calls.append((ime, m)) or True,
    )
    assert ime_set["ok"] is True
    assert ime_set["mode"] == "zh"
    assert sw_calls == [("com.apple.inputmethod.SCIM", "zh")]
    with pytest.raises(ValueError, match="Unsupported IME mode"):
        SystemOps.set_input_method(mode="jp")

    # 6. Screen saver lifecycle (start -> set tip -> clear tip -> stop)
    st1 = SystemOps.start_screen_saver(tip_text="正在执行财务对账", mode="overlay")
    assert st1["ok"] is True
    assert st1["active"] is True
    assert st1["tip_text"] == "正在执行财务对账"

    st2 = SystemOps.set_screen_saver_tip(tip_text="已完成 50%", progress=50.0)
    assert st2["tip_text"] == "已完成 50%"
    assert st2["progress"] == 50.0

    st3 = SystemOps.clear_screen_saver_tip()
    assert st3["tip_text"] == ""
    assert st3["progress"] is None

    st4 = SystemOps.stop_screen_saver()
    assert st4["ok"] is True
    assert st4["active"] is False


# ---------------------------------------------------------------------------
# Wave 18: Yingdao Parity Batch 6 (App/Resource, AI Screen/LLM/NLP, OCR, HTTP Export)
# ---------------------------------------------------------------------------


def test_wave18_yingdao_parity_app_ai_ocr_http(tmp_path):
    from astronverse.ai.ai_ops import AIOps
    from astronverse.ai.screen_agent import ScreenAgent
    from astronverse.local_mcp.catalog import AtomicCatalogBuilder
    from astronverse.network.network import Network
    from astronverse.system.app_ops import AppOps, reset_app_runtime_state, set_runtime_app_params
    from astronverse.vision.offline_ocr import OfflineOCR
    from PIL import Image

    # 1. Catalog discovers all 25 new Wave 18 atomics (>= 617 total)
    catalog = AtomicCatalogBuilder(COMPONENTS_DIR).build()
    assert len(catalog.list_components()) >= 41
    assert catalog.total_count >= 617
    for aid in (
        "AppOps.get_app_params",
        "AppOps.terminate_app",
        "AppOps.save_custom_data",
        "AppOps.read_custom_data",
        "AppOps.get_resource_path",
        "AppOps.read_resource_file",
        "AppOps.copy_resource_file",
        "AppOps.copy_resource_to_clipboard",
        "ScreenAgent.ai_select_dropdown",
        "ScreenAgent.ai_screen_condition",
        "ScreenAgent.ai_extract_screen_data",
        "ScreenAgent.ai_fill_form",
        "AIOps.create_ai_engine",
        "AIOps.extract_from_text",
        "AIOps.translate_text",
        "AIOps.analyze_text",
        "AIOps.polish_text",
        "AIOps.segment_text",
        "AIOps.extract_entities",
        "AIOps.analyze_sentiment",
        "AIOps.text_similarity",
        "OfflineOCR.recognize_table",
        "OfflineOCR.recognize_card",
        "OfflineOCR.recognize_receipt",
        "Network.http_export_message",
    ):
        assert catalog.get(aid) is not None, f"Missing {aid}"

    # 2. AppOps (Group 38 应用 + Group 39 资源文件)
    reset_app_runtime_state()
    set_runtime_app_params({"env": "prod", "batch_id": 42})
    assert AppOps.get_app_params(param_name="env") == "prod"
    assert AppOps.get_app_params()["batch_id"] == 42

    term_res = AppOps.terminate_app(reason="done", exit_code=0, raise_exit=False)
    assert term_res["terminated"] is True

    store_dir = tmp_path / "custom_store"
    AppOps.save_custom_data(data_key="cursor", value={"page": 3}, namespace="erp", store_dir=str(store_dir))
    assert AppOps.read_custom_data(data_key="cursor", namespace="erp", store_dir=str(store_dir)) == {"page": 3}
    assert AppOps.read_custom_data(data_key="missing", default="fallback", store_dir=str(store_dir)) == "fallback"

    res_dir = tmp_path / "resources"
    res_dir.mkdir()
    (res_dir / "template.txt").write_text("hello resource", encoding="utf-8")
    rpath = AppOps.get_resource_path(resource_name="template.txt", resource_dir=str(res_dir))
    assert Path(rpath).name == "template.txt"
    assert AppOps.read_resource_file(resource_name="template.txt", resource_dir=str(res_dir)) == "hello resource"
    copied = AppOps.copy_resource_file(
        resource_name="template.txt", target_path=str(tmp_path / "copied.txt"), resource_dir=str(res_dir)
    )
    assert Path(copied).read_text(encoding="utf-8") == "hello resource"
    clip_buf: list[str] = []
    clip_res = AppOps.copy_resource_to_clipboard(
        resource_name="template.txt",
        resource_dir=str(res_dir),
        _clipboard_fn=lambda path: clip_buf.append(str(path)) or True,
    )
    assert clip_res["ok"] is True
    assert len(clip_buf) == 1

    # 3. ScreenAgent AI screen operations (Group 40)
    dd = ScreenAgent.ai_select_dropdown(dropdown_label="城市", option_text="上海", options=["北京", "上海", "深圳"])
    assert dd["ok"] is True
    assert dd["selected_option"] == "上海"

    cond = ScreenAgent.ai_screen_condition(condition="页面包含 支付成功", screen_text="订单状态：支付成功")
    assert cond["satisfied"] is True

    ext_scr = ScreenAgent.ai_extract_screen_data(
        instruction="提取订单信息",
        fields=["订单号", "金额"],
        screen_text="订单号：SO-202601\n金额：1280.00\n备注：忽略",
    )
    assert ext_scr["data"] == {"订单号": "SO-202601", "金额": "1280.00"}

    filled = ScreenAgent.ai_fill_form(
        form_data={"姓名": "张三", "电话": "13800138000"},
        submit_label="提交",
        dry_run=True,
    )
    assert filled["ok"] is True
    assert filled["filled_count"] == 2

    # 4. AIOps: AI Engine + LLM + NLP (Groups 41, 42, 44)
    eng = AIOps.create_ai_engine(provider="openai", model="gpt-4o-mini", base_url="http://llm.local/v1")
    assert eng["ok"] is True
    assert eng["model"] == "gpt-4o-mini"

    ext_llm = AIOps.extract_from_text(
        text="联系人：李四\n邮箱：lisi@demo.local\n金额：¥580.00",
        fields=["联系人", "邮箱"],
    )
    assert ext_llm["data"]["联系人"] == "李四"

    tr = AIOps.translate_text(text="Hello", target_language="zh", _llm_caller=lambda _s, _u, _m: "你好")
    assert tr["translated_text"] == "你好"

    ana = AIOps.analyze_text(text="服务很好，效率提升显著！")
    assert ana["ok"] is True
    assert ana["analysis"]["sentiment"]["label"] == "positive"

    pol = AIOps.polish_text(text="  这个   方案  很好  ", style="formal")
    assert pol["polished_text"] == "这个 方案 很好"

    segs = AIOps.segment_text(text="AstronRPA 自动化引擎 2026", mode="standard")
    assert segs["count"] >= 3

    ents = AIOps.extract_entities(text="请于 2026-12-23 联系 13800138000 或 ops@demo.local，支付 ¥1200.00")
    assert "13800138000" in ents["entities"]["phone"]
    assert "ops@demo.local" in ents["entities"]["email"]
    assert "2026-12-23" in ents["entities"]["date"]

    sent = AIOps.analyze_sentiment(text="产品非常好用，满意推荐")
    assert sent["label"] == "positive"

    sim = AIOps.text_similarity(text_a="星辰RPA自动化平台", text_b="星辰RPA智能自动化平台")
    assert sim["score"] > 0.7

    # 5. OfflineOCR: table, card, receipt (Group 43)
    ocr_img = tmp_path / "doc.png"
    Image.new("RGB", (200, 120), (255, 255, 255)).save(ocr_img)

    def _table_ocr(_inp):
        return (
            [
                ([[10, 10], [60, 10], [60, 30], [10, 30]], "品名", 0.99),
                ([[100, 10], [150, 10], [150, 30], [100, 30]], "金额", 0.99),
                ([[10, 50], [60, 50], [60, 70], [10, 70]], "键盘", 0.98),
                ([[100, 50], [150, 50], [150, 70], [100, 70]], "299", 0.98),
            ],
            None,
        )

    tbl_ocr = OfflineOCR.recognize_table(image_path=str(ocr_img), _engine=_table_ocr)
    assert tbl_ocr["row_count"] == 2
    assert tbl_ocr["rows"][1] == ["键盘", "299"]

    def _card_ocr(_inp):
        return (
            [
                ([[10, 10], [150, 10], [150, 30], [10, 30]], "姓名：王五", 0.99),
                ([[10, 40], [190, 40], [190, 60], [10, 60]], "公民身份号码 110101199001011234", 0.99),
            ],
            None,
        )

    card_ocr = OfflineOCR.recognize_card(image_path=str(ocr_img), card_type="id_card", _engine=_card_ocr)
    assert card_ocr["fields"]["name"] == "王五"
    assert card_ocr["fields"]["id_number"] == "110101199001011234"

    def _receipt_ocr(_inp):
        return (
            [
                ([[10, 10], [180, 10], [180, 30], [10, 30]], "发票号码：2431200088", 0.99),
                ([[10, 40], [180, 40], [180, 60], [10, 60]], "开票日期：2026-12-23", 0.99),
                ([[10, 70], [180, 70], [180, 90], [10, 90]], "价税合计：¥1060.00", 0.99),
            ],
            None,
        )

    rcpt_ocr = OfflineOCR.recognize_receipt(image_path=str(ocr_img), _engine=_receipt_ocr)
    assert rcpt_ocr["fields"]["invoice_number"] == "2431200088"
    assert rcpt_ocr["fields"]["total_amount"] == "1060.00"

    # 6. Network.http_export_message (Group 45)
    raw_export = Network.http_export_message(
        url="http://api.local/v1/orders",
        output_path=str(tmp_path / "http_msg.txt"),
        method="POST",
        headers={"X-Trace": "t-1"},
        body='{"order_id": "SO-1"}',
        export_format="txt",
        _response_data={
            "status_code": 200,
            "reason": "OK",
            "headers": {"Content-Type": "application/json"},
            "body": '{"ok": true}',
        },
    )
    assert raw_export["ok"] is True
    assert "POST http://api.local/v1/orders HTTP/1.1" in Path(raw_export["output_path"]).read_text(encoding="utf-8")
    assert Path(raw_export["output_path"]).is_file()

    har_export = Network.http_export_message(
        url="http://api.local/v1/orders",
        output_path=str(tmp_path / "http_msg.har"),
        method="GET",
        export_format="har",
        _response_data={"status_code": 200, "reason": "OK", "headers": {}, "body": "ok"},
    )
    assert har_export["ok"] is True
    assert Path(har_export["output_path"]).is_file()


# ---------------------------------------------------------------------------
# Wave 19: Yingdao Parity Batch 7 (WorkQueue, Log Export, Python Snippet, DB Batch, Raise, Mobile 16)
# ---------------------------------------------------------------------------


def test_wave19_yingdao_parity_queue_log_db_raise_mobile(tmp_path):
    import sqlite3

    from astronverse.control.control import Code
    from astronverse.database.database import Database
    from astronverse.local_mcp.catalog import AtomicCatalogBuilder
    from astronverse.mobile.mobile import MobileDevice
    from astronverse.report.report import Report
    from astronverse.script.script import Script
    from astronverse.system.work_queue import WorkQueue
    from PIL import Image

    # 1. Catalog discovers all 24 new Wave 19 atomics (>= 641 total)
    catalog = AtomicCatalogBuilder(COMPONENTS_DIR).build()
    assert len(catalog.list_components()) >= 41
    assert catalog.total_count >= 641
    for aid in (
        "WorkQueue.add_queue_item",
        "WorkQueue.fetch_queue_items",
        "WorkQueue.update_queue_item",
        "WorkQueue.requeue_item",
        "Report.export_logs",
        "Script.run_python_snippet",
        "Database.batch_insert",
        "Code.Raise",
        "MobileDevice.connect_device",
        "MobileDevice.disconnect_device",
        "MobileDevice.wait_image",
        "MobileDevice.wait_element",
        "MobileDevice.get_element",
        "MobileDevice.get_element_info",
        "MobileDevice.screenshot_element",
        "MobileDevice.list_users",
        "MobileDevice.get_clipboard",
        "MobileDevice.set_clipboard",
        "MobileDevice.get_screen_orientation",
        "MobileDevice.set_screen_orientation",
        "MobileDevice.set_screen_lock",
        "MobileDevice.push_file",
        "MobileDevice.pull_file",
        "MobileDevice.get_device_info",
    ):
        assert catalog.get(aid) is not None, f"Missing {aid}"

    # 2. WorkQueue (Group 48)
    qdb = str(tmp_path / "wq.db")
    it1 = WorkQueue.add_queue_item(
        queue_name="orders", payload={"order_id": "SO-1"}, priority=1, dedup_key="SO-1", max_retries=1, db_path=qdb
    )
    it1_dup = WorkQueue.add_queue_item(
        queue_name="orders", payload={"order_id": "SO-1"}, priority=1, dedup_key="SO-1", max_retries=1, db_path=qdb
    )
    assert it1["duplicated"] is False
    assert it1_dup["duplicated"] is True
    assert it1_dup["item_id"] == it1["item_id"]

    it2 = WorkQueue.add_queue_item(queue_name="orders", payload={"order_id": "SO-2"}, priority=10, db_path=qdb)
    fetched = WorkQueue.fetch_queue_items(queue_name="orders", max_items=2, lock_items=True, db_path=qdb)
    assert [x["item_id"] for x in fetched] == [it2["item_id"], it1["item_id"]]
    assert fetched[0]["status"] == "in_progress"

    upd = WorkQueue.update_queue_item(
        item_id=it2["item_id"], status="completed", output_data={"invoice": "INV-2"}, db_path=qdb
    )
    assert upd["status"] == "completed"
    assert upd["output_data"] == {"invoice": "INV-2"}

    rq1 = WorkQueue.requeue_item(item_id=it1["item_id"], error_message="temp timeout", db_path=qdb)
    assert rq1["requeued"] is True
    assert rq1["status"] == "pending"
    assert rq1["retry_count"] == 1
    rq2 = WorkQueue.requeue_item(item_id=it1["item_id"], error_message="still failing", db_path=qdb)
    assert rq2["requeued"] is False
    assert rq2["status"] == "failed"

    # 3. Report.export_logs & Script.run_python_snippet (Group 49)
    Report.clear_log_buffer()
    Report.record_log_entry(level="INFO", message="step started", process_id="p1", line=10)
    Report.record_log_entry(level="ERROR", message="timeout", process_id="p1", line=25)
    log_json = Report.export_logs(output_path=str(tmp_path / "logs.json"), export_format="json", level_filter="ERROR")
    assert log_json["count"] == 1
    assert json.loads(Path(log_json["path"]).read_text(encoding="utf-8"))[0]["message"] == "timeout"
    log_csv = Report.export_logs(output_path=str(tmp_path / "logs.csv"), export_format="csv")
    assert log_csv["count"] == 2
    log_txt = Report.export_logs(output_path=str(tmp_path / "logs.txt"), export_format="txt")
    assert "step started" in Path(log_txt["path"]).read_text(encoding="utf-8")

    snip = Script.run_python_snippet(
        code="print('hi', name)\nresult = {'total': a + b}",
        inputs={"name": "Astron", "a": 19, "b": 23},
    )
    assert snip["ok"] is True
    assert snip["result"] == {"total": 42}
    assert "hi Astron" in snip["stdout"]

    # 4. Database.batch_insert (Group 50)
    conn = sqlite3.connect(str(tmp_path / "batch.db"))
    try:
        conn.execute("CREATE TABLE orders (id INT, customer TEXT, amount REAL)")
        ins = Database.batch_insert(
            database_obj=conn,
            table_name="orders",
            rows=[
                {"id": 1, "customer": "Alice", "amount": 100.5},
                {"id": 2, "customer": "Bob", "amount": 250.0},
                {"id": 3, "customer": "Carol", "amount": 88.0},
            ],
            batch_size=2,
        )
        assert ins["inserted"] == 3
        assert ins["batches"] == 2
        assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 3
    finally:
        conn.close()

    # 5. Code.Raise (Group 53)
    with pytest.raises(ValueError, match=r"\[E400\] invalid order"):
        Code.Raise(message="invalid order", error_type="ValueError", error_code="E400")

    # 6. MobileDevice 16 new atomics (Groups 54 & 55)
    sample_xml = (
        '<?xml version="1.0" encoding="UTF-8"?><hierarchy>'
        '<node text="立即购买" content-desc="buy_btn" resource-id="com.shop:id/buy" '
        'class="android.widget.Button" clickable="true" enabled="true" bounds="[10,12][26,24]" />'
        "</hierarchy>"
    )
    adb_cmds: list[list[str]] = []

    def _mock_adb(cmd, **_kwargs):
        adb_cmds.append(list(cmd))
        joined = " ".join(cmd)
        proc = MagicMock(returncode=0)
        if "connect " in joined and "disconnect" not in joined:
            proc.stdout = "connected to 192.168.1.88:5555"
        elif "disconnect" in joined:
            proc.stdout = "disconnected 192.168.1.88:5555"
        elif "devices -l" in joined:
            proc.stdout = "List of devices attached\nEMU-9 device model:Pixel_9\n"
        elif "cat /sdcard/astron_ui.xml" in joined:
            proc.stdout = sample_xml
        elif "pm list users" in joined:
            proc.stdout = "Users:\n\tUserInfo{0:Owner:c13} running\n\tUserInfo{10:Work:1030}\n"
        elif "cmd clipboard get" in joined:
            proc.stdout = "copied-otp-8899\n"
        elif "dumpsys input" in joined:
            proc.stdout = "  SurfaceOrientation: 1\n"
        elif "getprop ro.product.model" in joined:
            proc.stdout = "Pixel 9\n"
        elif "getprop ro.product.brand" in joined:
            proc.stdout = "google\n"
        elif "getprop ro.build.version.release" in joined:
            proc.stdout = "15\n"
        elif "getprop ro.build.version.sdk" in joined:
            proc.stdout = "35\n"
        elif "wm size" in joined:
            proc.stdout = "Physical size: 1080x2400\n"
        elif "push " in joined or "pull " in joined:
            proc.stdout = "1 file transferred"
        else:
            proc.stdout = ""
        return proc

    mob_scr = tmp_path / "mob_full.png"
    mob_tpl = tmp_path / "mob_tpl.png"
    img = Image.new("RGB", (40, 40), (255, 255, 255))
    for x in range(10, 26):
        for y in range(12, 24):
            img.putpixel((x, y), (30, 144, 255))
    img.save(mob_scr)
    Image.new("RGB", (6, 6), (30, 144, 255)).save(mob_tpl)

    local_push = tmp_path / "upload.txt"
    local_push.write_text("payload", encoding="utf-8")

    with patch("astronverse.mobile.mobile.subprocess.run", side_effect=_mock_adb):
        assert MobileDevice.connect_device(target="192.168.1.88:5555")["ok"] is True
        assert MobileDevice.connect_device(target="EMU-9")["mode"] == "usb"
        assert MobileDevice.disconnect_device(target="192.168.1.88:5555")["ok"] is True

        w_img = MobileDevice.wait_image(
            serial="EMU-9", template_path=str(mob_tpl), timeout_seconds=1.0, _screenshot_path=str(mob_scr)
        )
        assert w_img["matched"] is True
        w_el = MobileDevice.wait_element(serial="EMU-9", text="立即购买", timeout_seconds=1.0)
        assert w_el["matched"] is True

        elem = MobileDevice.get_element(serial="EMU-9", resource_id="com.shop:id/buy")
        assert elem["text"] == "立即购买"
        info_all = MobileDevice.get_element_info(element=elem)
        assert info_all["clickable"] is True
        assert MobileDevice.get_element_info(element=elem, attribute="content_desc")["value"] == "buy_btn"

        crop_res = MobileDevice.screenshot_element(
            serial="EMU-9", element=elem, output_path=str(tmp_path / "elem.png"), _screenshot_path=str(mob_scr)
        )
        assert crop_res["ok"] is True
        with Image.open(crop_res["path"]) as cropped_img:
            assert cropped_img.size == (16, 12)

        users = MobileDevice.list_users(serial="EMU-9")
        assert len(users) == 2
        assert users[0]["running"] is True

        assert MobileDevice.set_clipboard(serial="EMU-9", text="hello") is True
        assert MobileDevice.get_clipboard(serial="EMU-9") == "copied-otp-8899"

        ori = MobileDevice.get_screen_orientation(serial="EMU-9")
        assert ori["orientation"] == "landscape"
        assert ori["degrees"] == 90
        rot = MobileDevice.set_screen_orientation(serial="EMU-9", orientation="portrait")
        assert rot["user_rotation"] == 0

        assert MobileDevice.set_screen_lock(serial="EMU-9", action="lock")["action"] == "lock"
        assert MobileDevice.set_screen_lock(serial="EMU-9", action="unlock", pin="1234")["pin_used"] is True

        assert MobileDevice.push_file(serial="EMU-9", local_path=str(local_push), remote_path="/sdcard/u.txt")["ok"]
        assert MobileDevice.pull_file(
            serial="EMU-9", remote_path="/sdcard/u.txt", local_path=str(tmp_path / "pulled.txt")
        )["ok"]

        dinfo = MobileDevice.get_device_info(serial="EMU-9")
        assert dinfo["model"] == "Pixel 9"
        assert dinfo["screen_size"] == [1080, 2400]
