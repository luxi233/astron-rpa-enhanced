"""Phase 9 ShadowBot-inspired enterprise capabilities tests:
Browser-Use snapshot MCP, COM/Serial atomics, CV Anchor offset, WorkQueue + reenqueue,
astron-cli, Word .docx PDD, 7x24 Health Telemetry + Crash ZIP, Global Log Search & Mobile touch.
"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from astronverse.browser.browser_use_snapshot import (
    BROWSER_USE_ACT_JS,
    BROWSER_USE_SNAPSHOT_JS,
    BrowserUseBridge,
)
from astronverse.local_mcp.catalog import AtomicCatalogBuilder
from astronverse.local_mcp.server import LocalMCPServer
from astronverse.runner.api import create_standalone_app
from astronverse.runner.cli import run_cli
from astronverse.runner.enterprise_ops import (
    WorkQueueService,
    collect_robot_health_telemetry,
    create_crash_diagnostic_bundle,
    dispatch_mobile_touch,
    search_execution_logs,
)
from astronverse.system.com_serial_ext import ComSerialExt
from astronverse.vision.cv_anchor_ext import CvAnchorExt

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPONENTS_DIR = REPO_ROOT / "engine" / "components"


def test_browser_use_snapshot_and_ref_actions():
    assert "data-astron-ref" in BROWSER_USE_SNAPSHOT_JS
    assert "data-astron-ref" in BROWSER_USE_ACT_JS

    def fake_eval(script: str, arg: object):
        if "max_elements" in (arg or {}):
            return {
                "title": "ERP Portal",
                "url": "https://erp.local/orders",
                "element_count": 2,
                "tree_text": '[e1] textbox "订单号"\n[e2] button "查询"',
                "elements": [{"ref": "e1", "role": "textbox"}, {"ref": "e2", "role": "button"}],
            }
        return {"ok": True, "ref_id": arg["ref_id"], "action": arg["action"], "value": arg.get("value", "")}

    snap = BrowserUseBridge.capture_accessibility_snapshot(max_elements=50, page_or_evaluator=fake_eval)
    assert snap["ok"] is True and snap["live"] is True
    assert snap["element_count"] == 2
    assert "[e1]" in snap["tree_text"]

    act = BrowserUseBridge.act_on_element_ref(ref_id="e1", action="fill", value="ORD-99", page_or_evaluator=fake_eval)
    assert act["ok"] is True and act["value"] == "ORD-99"


def test_generic_com_serial_and_cv_anchor_atomics(tmp_path):
    # 1. Generic COM dynamic call/get/set
    class _FakeComObj:
        Version = "2026.1"

        def Add(self, a, b):
            return a + b

    fake = _FakeComObj()
    r_call = ComSerialExt.com_invoke(prog_id="Kingdee.App", member_name="Add", mode="call", args=[12, 30], _com_factory=lambda _p, _a: fake)
    assert r_call["result"] == 42
    r_get = ComSerialExt.com_invoke(prog_id="Kingdee.App", member_name="Version", mode="get", _com_factory=lambda _p, _a: fake)
    assert r_get["result"] == "2026.1"
    ComSerialExt.com_invoke(prog_id="Kingdee.App", member_name="Version", mode="set", value="2026.2", _com_factory=lambda _p, _a: fake)
    assert fake.Version == "2026.2"

    # 2. Industrial Serial Port list & hex/text exchange
    ports = ComSerialExt.list_serial_ports(_port_lister=lambda: [{"device": "COM3", "description": "USB Scale"}])
    assert ports[0]["device"] == "COM3"

    written_buf: list[bytes] = []

    class _FakeSerial:
        def write(self, data: bytes):
            written_buf.append(data)
            return len(data)

        def read(self, _n: int):
            return b"WT:12.35kg\r\n"

        def close(self):
            pass

    sr = ComSerialExt.serial_exchange(
        port="COM3",
        payload="01 03 00 00",
        hex_mode=True,
        _serial_factory=lambda **_kw: _FakeSerial(),
    )
    assert sr["ok"] is True
    assert written_buf[0] == bytes.fromhex("01030000")
    assert "12.35kg" in sr["text"]

    # 3. CV Anchor Offset (synthetic screenshot + distinct template pattern)
    screen = Image.new("RGB", (240, 180), color=(245, 245, 245))
    draw = ImageDraw.Draw(screen)
    # Draw two identical distinctive anchor badges at (40, 30) and (140, 90)
    for ax, ay in [(40, 30), (140, 90)]:
        draw.rectangle([ax, ay, ax + 24, ay + 16], fill=(20, 90, 200))
        draw.rectangle([ax + 5, ay + 4, ax + 18, ay + 11], fill=(255, 210, 0))
    screen_p = tmp_path / "rdp.png"
    tpl_p = tmp_path / "anchor.png"
    screen.save(screen_p)
    screen.crop((40, 30, 65, 47)).save(tpl_p)

    loc = CvAnchorExt.locate_anchor_with_offset(
        screenshot_path=str(screen_p),
        template_path=str(tpl_p),
        offset_x=60,
        offset_y=5,
        min_confidence=0.9,
    )
    assert loc["found"] is True
    assert loc["target_point"]["x"] == loc["anchor"]["center_x"] + 60
    assert loc["target_point"]["y"] == loc["anchor"]["center_y"] + 5

    all_hits = CvAnchorExt.find_all_template_anchors(
        screenshot_path=str(screen_p),
        template_path=str(tpl_p),
        min_confidence=0.9,
    )
    assert all_hits["count"] == 2


def test_work_queue_health_crash_bundle_logs_and_cli(tmp_path, monkeypatch):
    monkeypatch.setenv("ASTRON_TEST_API_SECRET", "top_secret_val_123")
    ws = tmp_path / "ws"
    qs = WorkQueueService(ws / "work_queues.sqlite3")

    e1 = qs.enqueue("invoices", {"id": "A1"}, priority=1, dedupe_key="A1", max_retries=0)
    dup = qs.enqueue("invoices", {"id": "A1"}, priority=1, dedupe_key="A1")
    e2 = qs.enqueue("invoices", {"id": "A2"}, priority=10, dedupe_key="A2", max_retries=0)
    assert e1["enqueued"] is True and dup["duplicate"] is True and e2["enqueued"] is True

    # Priority 10 dequeues first
    d1 = qs.dequeue("invoices", worker_id="w1")
    assert d1["found"] is True and d1["item"]["payload"]["id"] == "A2"
    # Fail -> dead_letter (max_retries=0)
    ack = qs.ack(d1["item"]["item_id"], success=False, error="ERP timeout")
    assert ack["status"] == "dead_letter"
    # Reenqueue dead-letter items
    re_res = qs.reenqueue("invoices")
    assert re_res["reenqueued_count"] == 1
    assert qs.list_queues()[0]["pending"] == 2

    # Health telemetry + Crash diagnostic ZIP (with env redaction)
    tel = collect_robot_health_telemetry()
    assert tel["pid"] > 0 and tel["disk_free_gb"] >= 0
    log_dir = ws / "executions"
    log_dir.mkdir(parents=True, exist_ok=True)
    (log_dir / "run_1.log").write_text("INFO start\nERROR invoice timeout 504\nINFO done\n", encoding="utf-8")

    bundle = create_crash_diagnostic_bundle(ws / "diag", error_message="boom", traceback_text="tb", log_dir=log_dir)
    assert bundle["ok"] is True
    with zipfile.ZipFile(bundle["bundle_path"], "r") as zf:
        diag = json.loads(zf.read("diagnostics.json").decode("utf-8"))
        assert diag["env"]["ASTRON_TEST_API_SECRET"] == "***"
        assert "logs/run_1.log" in zf.namelist()

    # Global log search + Mobile dry-run control
    srch = search_execution_logs(log_dir, "timeout")
    assert srch["hit_count"] == 1 and srch["hits"][0]["line"] == 2
    mob = dispatch_mobile_touch("emulator-5554", "tap", x=120, y=340, dry_run=True)
    assert mob["ok"] is True and "tap" in mob["command"]

    # Unified astron-cli end-to-end
    assert run_cli(["--workspace", str(ws), "health"])["pid"] > 0
    assert run_cli(["--workspace", str(ws), "queue", "list"])["ok"] is True
    assert run_cli(["--workspace", str(ws), "logs", "timeout"])["hit_count"] == 1
    steps_f = tmp_path / "steps.json"
    steps_f.write_text(json.dumps([{"action": "open_url", "title": "打开系统", "url": "https://erp.local"}]), encoding="utf-8")
    pdd_out = tmp_path / "sop.docx"
    pdd = run_cli(["--workspace", str(ws), "pdd", "--title", "财务SOP", "--steps-json", str(steps_f), "--output", str(pdd_out)])
    assert Path(pdd["output_path"]).is_file()


def test_phase9_mcp_tools_and_rest_routes(tmp_path):
    catalog = AtomicCatalogBuilder(COMPONENTS_DIR).build()
    server = LocalMCPServer(catalog=catalog, experience_db=tmp_path / "exp.sqlite3")
    tools = server.handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
    assert len(tools) >= 60

    assert not server.call_tool("astron_browser_use_snapshot", {})["isError"]
    assert not server.call_tool("astron_robot_health", {})["isError"]

    app = create_standalone_app(tmp_path / "ws", components_dir=COMPONENTS_DIR)
    client = TestClient(app)

    assert client.post("/local-api/v1/queues/enqueue", json={"queue_name": "q1", "payload": {"k": 1}}).json()["enqueued"] is True
    assert client.get("/local-api/v1/queues/list").json()["count"] == 1
    assert client.post("/local-api/v1/queues/dequeue", json={"queue_name": "q1"}).json()["found"] is True
    assert client.post("/local-api/v1/queues/reenqueue", json={"queue_name": "q1"}).json()["ok"] is True
    assert client.post("/local-api/v1/apps/log/search", json={"query": "error"}).json()["ok"] is True
    assert client.post("/local-api/v1/capture/export-docx", json={"title": "DemoPDD", "events": [{"action": "click", "title": "提交"}]}).json()["ok"] is True
    assert client.get("/local-api/v1/system/health/telemetry").json()["ok"] is True
    assert client.post("/local-api/v1/system/diagnostics/crash-bundle", json={"error_message": "test"}).json()["ok"] is True
    assert client.post("/local-api/v1/mobile/control", json={"serial": "dev1", "action": "tap", "x": 10, "y": 20, "dry_run": True}).json()["ok"] is True
    assert client.post("/local-api/v1/browser/use/snapshot", json={}).json()["ok"] is True
