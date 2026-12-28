"""Phase 23: OS Keyring Store, Desktop Readiness Probe, Native OS OCR, Excel Streaming Session, Agent Memory/Review/WorkRecord & WorkScope tests."""

from __future__ import annotations

import base64
import io
import json
import zipfile
from pathlib import Path

import openpyxl
import pytest
from PIL import Image, ImageDraw

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPONENTS_DIR = REPO_ROOT / "engine" / "components"


def _make_png_bytes(color: tuple[int, int, int], text: str = "") -> bytes:
    img = Image.new("RGB", (320, 120), color=color)
    if text:
        draw = ImageDraw.Draw(img)
        draw.text((20, 45), text, fill=(0, 0, 0))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_keyring_credential_store_tamper_and_doctor(tmp_path: Path):
    from astronverse.actionlib.credential_store import CredentialStore, diagnose_keyring
    from astronverse.runner.doctor_service import AstronDoctorService

    store = CredentialStore(tmp_path / "creds", master_key="test-master-key-23", prefer_os_keyring=False)
    res = store.set_secret("erp_admin", "s3cr3t-pass-99")
    assert res["ok"] is True and res["backend"] == "encrypted_file"
    assert store.get_secret("erp_admin") == "s3cr3t-pass-99"

    store.bind_scope("flow_invoice_01", "erp_login", "erp_admin")
    assert store.resolve_scope_secret("flow_invoice_01", "erp_login") == "s3cr3t-pass-99"

    # Tamper detection via HMAC verification
    enc_path = tmp_path / "creds" / "credentials.enc.json"
    raw = json.loads(enc_path.read_text(encoding="utf-8"))
    raw["secrets"]["astron-rpa::erp_admin"]["sealed"]["tag"] = "0" * 64
    enc_path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ValueError, match="HMAC"):
        store.get_secret("erp_admin")

    # Restore valid secret & delete
    store.set_secret("erp_admin", "clean-pass")
    assert store.delete_secret("erp_admin")["deleted"] is True
    assert store.get_secret("erp_admin") is None

    diag = diagnose_keyring(store_dir=tmp_path / "creds")
    assert diag["status"] in ("ok", "warn")
    assert diag["recommended_backend"] in ("os_keyring", "encrypted_file")

    doc = AstronDoctorService(workspace_dir=tmp_path).run_diagnosis(scenario="current")
    assert "keyring" in doc and doc["keyring"]["platform"] == diag["platform"]


def test_desktop_readiness_probe_and_native_ocr(tmp_path: Path):
    from astronverse.runner.cowork_runtime import DesktopReadinessProbe
    from astronverse.vision.native_ocr_ext import NativeSystemOcrExt

    black_png = _make_png_bytes((0, 0, 0))
    bright_png = _make_png_bytes((245, 248, 255), text="AstronRPA 2026")

    p_black = DesktopReadinessProbe.probe_once(image_bytes=black_png, min_non_black_pct=1.5)
    assert p_black["non_black_pct"] == 0.0
    assert p_black["ready"] is False

    p_ok = DesktopReadinessProbe.probe_once(image_bytes=bright_png, min_non_black_pct=1.5)
    assert p_ok["non_black_pct"] > 90.0
    assert p_ok["ready"] is True

    frames = iter([black_png, bright_png])
    waited = DesktopReadinessProbe.wait_until_ready(
        timeout_seconds=3.0,
        poll_interval=0.03,
        frame_provider=lambda: next(frames, bright_png),
    )
    assert waited["ready"] is True and waited["probes"] == 2

    langs = NativeSystemOcrExt.list_native_ocr_languages()
    assert langs["languages"]

    img_file = tmp_path / "ocr_sample.png"
    img_file.write_bytes(bright_png)
    ocr = NativeSystemOcrExt.recognize_image_native(image_path=str(img_file), language="en-US")
    assert ocr["width"] == 320 and ocr["height"] == 120
    assert "engine" in ocr and isinstance(ocr["lines"], list)


def test_excel_streaming_session_formulas_outline_search_and_media(tmp_path: Path):
    from astronverse.excel.excel_session_ext import (
        ExcelSessionExt,
        cancel_workbook_request,
        list_workbook_sessions,
    )

    xlsx_path = tmp_path / "large_book.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Orders"
    ws.append(["OrderID", "Region", "Amount"])
    ws.append(["ORD-001", "East", 100])
    ws.append(["ORD-002", "West", 250])
    ws.append(["TOTAL", "", "=SUM(C2:C3)"])
    ws.row_dimensions[2].outlineLevel = 1
    ws.row_dimensions[3].outlineLevel = 1
    ws.row_dimensions[3].hidden = True
    wb.save(xlsx_path)

    # Inject an embedded image into xl/media/ to verify media extraction
    with zipfile.ZipFile(xlsx_path, "a") as zf:
        zf.writestr("xl/media/chart_logo.png", _make_png_bytes((37, 99, 235)))

    sess = ExcelSessionExt.open_workbook_session(file_path=str(xlsx_path), read_only=True)
    sid = sess["session_id"]
    assert sess["sheet_count"] == 1
    assert any(s["session_id"] == sid for s in list_workbook_sessions())

    win = ExcelSessionExt.read_range_window(session_id=sid, sheet_name="Orders", start_row=1, end_row=3, start_col=1, end_col=3)
    assert win["row_count"] == 3 and win["rows"][1] == ["ORD-001", "East", 100]

    formulas = ExcelSessionExt.read_formula_cells(session_id=sid, sheet_name="Orders")
    assert formulas["count"] == 1 and formulas["formulas"][0]["formula"] == "=SUM(C2:C3)"

    outline = ExcelSessionExt.read_row_outline(file_path=str(xlsx_path), sheet_name="Orders")
    assert outline["max_outline_level"] == 1 and outline["outlined_row_count"] == 2

    hits = ExcelSessionExt.search_workbook_cells(session_id=sid, query="ORD-002", match_entire_cell=True)
    assert hits["count"] == 1 and hits["hits"][0]["row"] == 3

    # Cancellation token test
    cancel_workbook_request("req-cancel-9")
    canceled = ExcelSessionExt.search_workbook_cells(session_id=sid, query="ORD", request_id="req-cancel-9")
    assert canceled["cancelled"] is True

    media = ExcelSessionExt.extract_workbook_media(file_path=str(xlsx_path), output_dir=str(tmp_path / "media_out"))
    assert media["count"] == 1 and Path(media["files"][0]["path"]).is_file()

    closed = ExcelSessionExt.close_workbook_session(session_id=sid)
    assert closed["closed"] is True


def test_agent_memory_auto_review_work_record_and_scope_governance(tmp_path: Path):
    from astronverse.runner.agent_intelligence import AgentMemoryStore, AutoReviewEngine, WorkRecordReporter
    from astronverse.runner.applet_runtime import AppletRuntimeService
    from astronverse.runner.cli import run_cli
    from astronverse.runner.work_scope import ContextBudgetTracker, HttpScope, WorkScope

    # 1. Agent Long-Term Memory
    mem = AgentMemoryStore(tmp_path / "memory.sqlite3")
    r1 = mem.remember("export_format", "docx", category="preference", tags=["report"])
    assert r1["action"] == "created"
    ext = mem.extract_from_transcript("以后一律使用 1.1.8 版本覆盖发布。默认输出目录 /Users/luxi/Downloads/reports")
    assert ext["extracted_count"] >= 2
    recalled = mem.recall(query="1.1.8")
    assert recalled["count"] >= 1
    prof = mem.profile_summary()
    assert prof["total_memories"] >= 3
    assert mem.forget(r1["memory_id"])["deleted"] is True

    # 2. Auto Review Engine
    ok_file = tmp_path / "final_report.html"
    ok_file.write_text("<h1>OK</h1>", encoding="utf-8")
    rev_ok = AutoReviewEngine.review_delivery(
        task_goal="导出周报",
        expected_artifacts=[str(ok_file)],
        actual_artifacts=[str(ok_file)],
        execution_log="Step 1 done\nStep 2 done",
    )
    assert rev_ok["passed"] is True and rev_ok["score"] == 100

    rev_bad = AutoReviewEngine.review_delivery(
        task_goal="导出周报",
        expected_artifacts=[str(tmp_path / "missing.pdf")],
        execution_log="Traceback (most recent call last):\nFileNotFoundError: missing.pdf",
    )
    assert rev_bad["passed"] is False and rev_bad["score"] < 75

    # 3. Work Record Reporter
    wr = WorkRecordReporter(tmp_path / "work.sqlite3")
    wr.record_task(task_name="财务对账", status="success", duration_sec=12.5, saved_minutes=30.0, tokens_used=1200, review_score=98)
    summary = wr.generate_summary(days=7)
    assert summary["total_tasks"] == 1 and summary["total_saved_minutes"] == 30.0
    assert "工作台账汇总" in summary["markdown"]

    # 4. WorkScope + HttpScope + ContextBudgetTracker
    ws_dir = tmp_path / "sandbox_ws"
    ws_dir.mkdir()
    scope = WorkScope([ws_dir])
    assert scope.check_path(ws_dir / "data.csv")["allowed"] is True
    assert scope.check_path(tmp_path / "outside.txt")["allowed"] is False
    assert scope.check_path(ws_dir / ".ssh" / "id_rsa")["allowed"] is False

    hscope = HttpScope(allowed_domains=["api.example.com", "*.trusted.org"])
    assert hscope.check_url("https://api.example.com/v1/items")["allowed"] is True
    assert hscope.check_url("http://127.0.0.1:8080/admin")["allowed"] is False
    assert hscope.check_url("http://169.254.169.254/latest/meta-data")["allowed"] is False
    assert hscope.check_url("file:///etc/passwd")["allowed"] is False
    assert hscope.check_url("https://evil.com/leak")["allowed"] is False

    budget = ContextBudgetTracker(max_tokens=1000, max_tool_calls=5, warn_ratio=0.8)
    assert budget.record_usage(tokens=500, tool_calls=2)["state"] == "ok"
    assert budget.record_usage(tokens=350, tool_calls=2)["state"] == "warning"
    snap = budget.record_usage(tokens=200, tool_calls=2)
    assert snap["state"] == "exceeded" and snap["circuit_open"] is True

    # 5. Applet Snapshot Export / Restore
    app_svc = AppletRuntimeService(tmp_path / "applets")
    app_svc.register_applet(
        {
            "appletId": "snap-demo",
            "name": "快照测试",
            "entry": "index.html",
            "resources": {
                "cfg": {"type": "kv", "access": ["read", "write"]},
                "rows": {"type": "db", "access": ["read", "write"]},
                "blob": {"type": "bucket", "access": ["read", "write"]},
            },
        }
    )
    app_svc.kv_set("snap-demo", "cfg", "theme", "dark")
    app_svc.db_insert("snap-demo", "rows", {"item": "invoice-1"})
    app_svc.bucket_put("snap-demo", "blob", "docs/note.txt", b"snapshot-payload")
    snap_zip = tmp_path / "snap_demo.zip"
    exp_res = app_svc.export_applet_snapshot("snap-demo", snap_zip)
    assert exp_res["kv_count"] == 1 and exp_res["doc_count"] == 1 and exp_res["bucket_files"] == 1

    app_svc.delete_applet("snap-demo")
    assert app_svc.list_applets() == []
    res_snap = app_svc.restore_applet_snapshot(snap_zip)
    assert res_snap["restored"] is True and res_snap["bucket_files_restored"] == 1
    assert app_svc.kv_get("snap-demo", "cfg", "theme")["value"] == "dark"
    assert app_svc.bucket_get("snap-demo", "blob", "docs/note.txt") == b"snapshot-payload"

    # 6. CLI daemon init/status/stop & doctor
    cli_ws = tmp_path / "cli_ws"
    d_init = run_cli(["daemon", "init", "--port", "19091"], workspace_dir=cli_ws)
    assert d_init["route_port"] == 19091
    d_stat = run_cli(["daemon", "status"], workspace_dir=cli_ws)
    assert d_stat["initialized"] is True and d_stat["running"] is True
    d_stop = run_cli(["daemon", "stop"], workspace_dir=cli_ws)
    assert d_stop["stopped"] is True
    d_doc = run_cli(["doctor", "--scenario", "current"], workspace_dir=cli_ws)
    assert "keyring" in d_doc and d_doc["redacted"] is True


def test_phase23_local_api_and_mcp_tools(tmp_path: Path):
    from astronverse.local_mcp.catalog import AtomicCatalogBuilder
    from astronverse.local_mcp.server import LocalMCPServer
    from astronverse.runner.api import create_standalone_app
    from fastapi.testclient import TestClient

    catalog = AtomicCatalogBuilder(COMPONENTS_DIR).build()
    assert catalog.total_count >= 1660

    app = create_standalone_app(workspace_dir=tmp_path / "ws", catalog=catalog, api_token="p23-tok")
    client = TestClient(app)
    hdrs = {"x-astron-token": "p23-tok"}

    assert client.get("/local-api/v1/credentials/diagnose", headers=hdrs).status_code == 200
    bright_b64 = base64.b64encode(_make_png_bytes((255, 255, 255))).decode("ascii")
    r_desk = client.post("/local-api/v1/desktop/readiness", headers=hdrs, json={"image_base64": bright_b64})
    assert r_desk.status_code == 200 and r_desk.json()["ready"] is True

    assert client.post("/local-api/v1/vision/native-ocr", headers=hdrs, json={"action": "languages"}).status_code == 200
    assert client.post("/local-api/v1/excel/session", headers=hdrs, json={"action": "list"}).status_code == 200
    assert client.post("/local-api/v1/agent/memory", headers=hdrs, json={"action": "remember", "key": "k1", "value": "v1"}).status_code == 200
    assert client.post("/local-api/v1/agent/auto-review", headers=hdrs, json={"task_goal": "t1"}).status_code == 200
    assert client.post("/local-api/v1/agent/work-record", headers=hdrs, json={"action": "record", "task_name": "api_job"}).status_code == 200
    r_http = client.post("/local-api/v1/governance/scope-check", headers=hdrs, json={"kind": "http", "url": "http://127.0.0.1/secret"})
    assert r_http.status_code == 200 and r_http.json()["allowed"] is False

    mcp = LocalMCPServer(catalog=catalog, experience_db=tmp_path / "ws" / "experience.sqlite3")
    tools = {t["name"] for t in mcp.handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]}
    for expected in (
        "astron_keyring_diagnose",
        "astron_desktop_readiness",
        "astron_native_ocr",
        "astron_excel_session",
        "astron_agent_memory_review",
        "astron_work_scope_check",
    ):
        assert expected in tools

    assert mcp.call_tool("astron_keyring_diagnose", {})["isError"] is False
    assert mcp.call_tool("astron_desktop_readiness", {"image_base64": bright_b64})["structuredContent"]["ready"] is True
    assert mcp.call_tool("astron_work_scope_check", {"kind": "http", "url": "http://127.0.0.1/x"})["structuredContent"]["allowed"] is False
