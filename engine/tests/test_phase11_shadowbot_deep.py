"""Phase 11 ShadowBot deep-analysis clean-room tests:
- Built-in multi-sheet DataBook (SQLite CRUD + CSV/JSON/Excel export)
- DataTrim safe large-object truncation/secret redaction & batch record normalization
- Email Provider IMAP/SMTP auto-discovery presets + Exchange EWS SOAP FindItem/CreateItem
- Embedded CEF / Electron / WebView2 CDP discovery, launch args & page attachment
- Unified multi-framework SmartDatePicker planner (AntD/ElementUI/Layui/Flatpickr)
- ExecutionStuckWatchdog heartbeat monitoring & all-thread Python stack dump
- Copilot /spec & /explain workflows + MCP (66 tools) & 10 new REST routes end-to-end
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from fastapi.testclient import TestClient

from astronverse.browser.cef_attach_ext import CefBridgeExt
from astronverse.browser.smart_datepicker_ext import SmartDatePickerExt
from astronverse.datatable.databook_ext import DataBookExt, DataBookStore
from astronverse.email.email_discovery_ews_ext import EmailEnterpriseExt
from astronverse.local_mcp.catalog import AtomicCatalogBuilder
from astronverse.local_mcp.copilot_workflows import explain_flow_spec, generate_rpa_spec
from astronverse.local_mcp.server import LocalMCPServer
from astronverse.runner.api import create_standalone_app
from astronverse.runner.stuck_watchdog import ExecutionStuckWatchdog, capture_all_thread_stacks
from astronverse.system.data_trim_ext import DataTrimExt


def test_databook_multisheet_and_export(tmp_path: Path) -> None:
    db = str(tmp_path / "book.sqlite3")
    c = DataBookExt.create_sheet(sheet_name="Orders", headers=["OrderNo", "Amount"], db_path=db)
    assert c["ok"] is True and c["created"] is True

    DataBookExt.append_row(sheet_name="Orders", values=["ORD-1", 120.5], db_path=db)
    DataBookExt.append_row(sheet_name="Orders", values={"OrderNo": "ORD-2", "Amount": 350.0, "Status": "PAID"}, db_path=db)
    DataBookExt.set_cell(sheet_name="Orders", row_num=1, col_ref="Status", value="PENDING", db_path=db)

    assert DataBookExt.get_cell(sheet_name="Orders", row_num=1, col_ref="A", db_path=db) == "ORD-1"
    assert DataBookExt.get_cell(sheet_name="Orders", row_num=1, col_ref="Status", db_path=db) == "PENDING"
    assert DataBookExt.get_cell(sheet_name="Orders", row_num=2, col_ref=2, db_path=db) == 350.0

    sheets = DataBookExt.list_sheets(db_path=db)
    assert len(sheets) == 1 and sheets[0]["row_count"] == 2

    data = DataBookExt.read_sheet(sheet_name="Orders", db_path=db)
    assert data["total_rows"] == 2 and "Status" in data["headers"]

    csv_out = tmp_path / "orders.csv"
    json_out = tmp_path / "orders.json"
    xlsx_out = tmp_path / "orders.xlsx"
    assert DataBookExt.export_sheet(sheet_name="Orders", output_path=str(csv_out), db_path=db)["ok"] is True
    assert DataBookExt.export_sheet(sheet_name="Orders", output_path=str(json_out), db_path=db)["ok"] is True
    assert DataBookExt.export_sheet(sheet_name="Orders", output_path=str(xlsx_out), db_path=db)["ok"] is True
    assert csv_out.is_file() and json_out.is_file() and xlsx_out.is_file()
    assert len(json.loads(json_out.read_text(encoding="utf-8"))) == 2

    store = DataBookStore(db)
    assert store.remove_row("Orders", 1)["row_count"] == 1


def test_data_trim_and_batch_normalize() -> None:
    huge = {
        "api_key": "sk-secret-123456",
        "password": "my-password",
        "long_text": "A" * 500,
        "big_list": list(range(100)),
        "nested": {"a": {"b": {"c": {"d": {"e": {"f": "deep"}}}}}},
    }
    res = DataTrimExt.safe_truncate(data=huge, max_str_len=40, max_items=5, max_depth=4, redact_secrets=True)
    assert res["ok"] is True
    assert res["redacted_secrets"] == 2
    assert res["truncated_fields"] >= 3
    assert res["data"]["api_key"] == "***REDACTED***"
    assert res["data"]["password"] == "***REDACTED***"
    assert "truncated" in res["data"]["long_text"]
    assert len(res["data"]["big_list"]) == 6  # 5 items + summary marker

    cleaned = DataTrimExt.batch_normalize_records(
        records=[
            {" name ": "  Alice  ", "phone": "13812345678", "date": "2026/3/5"},
            {"name": "Alice", "phone": "13812345678", "date": "2026.03.05"},
        ],
        trim_whitespace=True,
        deduplicate=True,
        normalize_dates=True,
        mask_phones=True,
    )
    assert cleaned["output_count"] == 1
    assert cleaned["removed_duplicates"] == 1
    assert cleaned["records"][0] == {"name": "Alice", "phone": "138****5678", "date": "2026-03-05"}


def test_email_discovery_and_ews_soap() -> None:
    qq = EmailEnterpriseExt.discover_email_settings(email_address="finance@qq.com")
    assert qq["matched"] is True and qq["imap_host"] == "imap.qq.com" and qq["smtp_port"] == 465

    mx = EmailEnterpriseExt.discover_email_settings(email_address="ops@acme.com", mx_host="mxbiz1.qq.com")
    assert mx["matched"] is True and mx["imap_host"] == "imap.exmail.qq.com"

    custom = EmailEnterpriseExt.discover_email_settings(email_address="bot@internal.corp")
    assert custom["matched"] is False and custom["imap_host"] == "imap.internal.corp"

    fake_ews_resp = """<?xml version="1.0" encoding="utf-8"?>
    <s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"
                xmlns:t="http://schemas.microsoft.com/exchange/services/2006/types">
      <s:Body><m:FindItemResponse xmlns:m="http://schemas.microsoft.com/exchange/services/2006/messages">
        <m:ResponseMessages><m:FindItemResponseMessage ResponseClass="Success">
          <m:RootFolder><t:Items><t:Message>
            <t:ItemId Id="AAMk123"/>
            <t:Subject>Monthly Report</t:Subject>
            <t:DateTimeReceived>2026-12-28T09:00:00Z</t:DateTimeReceived>
            <t:From><t:Mailbox><t:EmailAddress>cfo@corp.local</t:EmailAddress></t:Mailbox></t:From>
            <t:IsRead>false</t:IsRead>
          </t:Message></t:Items></m:RootFolder>
        </m:FindItemResponseMessage></m:ResponseMessages>
      </m:FindItemResponse></s:Body>
    </s:Envelope>"""
    listed = EmailEnterpriseExt.ews_list_messages(
        ews_url="https://mail.corp.local/EWS/Exchange.asmx",
        username="corp\\bot",
        password="pwd",
        _http_post=lambda _u, _b, _h: (200, fake_ews_resp),
    )
    assert listed["ok"] is True and listed["count"] == 1
    assert listed["messages"][0]["subject"] == "Monthly Report"
    assert listed["messages"][0]["from"] == "cfo@corp.local"

    sent = EmailEnterpriseExt.ews_send_email(
        ews_url="https://mail.corp.local/EWS/Exchange.asmx",
        username="corp\\bot",
        password="pwd",
        to_list=["cfo@corp.local"],
        subject="Done",
        body="<p>OK</p>",
        body_type="HTML",
        _http_post=lambda _u, _b, _h: (200, '<ResponseMessage ResponseClass="Success"/>'),
    )
    assert sent["ok"] is True


def test_cef_bridge_and_smart_datepicker() -> None:
    spec = CefBridgeExt.build_cef_launch_args(exe_path=r"C:\Apps\Qianniu\AliWorkbench.exe", debug_port=9229)
    assert "--remote-debugging-port=9229" in spec["args"]
    assert "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS" in spec["env"]

    def _fake_cdp(url: str, _timeout: float) -> tuple[int, str]:
        if url.endswith("/json/version"):
            return 200, json.dumps({"Browser": "Chrome/124.0 CEF", "webSocketDebuggerUrl": "ws://127.0.0.1:9229/devtools/browser/1"})
        if url.endswith("/json/list"):
            return 200, json.dumps([
                {"id": "p1", "type": "page", "title": "千牛订单管理", "url": "https://trade.taobao.com/orders", "webSocketDebuggerUrl": "ws://127.0.0.1:9229/devtools/page/p1"}
            ])
        return 404, ""

    disc = CefBridgeExt.discover_cef_targets(ports=[9229], _http_get=_fake_cdp)
    assert disc["endpoint_count"] == 1 and disc["endpoints"][0]["page_count"] == 1

    att = CefBridgeExt.attach_cef_page(debug_port=9229, title_contains="千牛", _http_get=_fake_cdp)
    assert att["ok"] is True and att["matched"] is True and att["target"]["id"] == "p1"

    nav = SmartDatePickerExt.plan_calendar_navigation(
        current_year=2026, current_month=12, target_date="2025-09-15", framework="antd"
    )
    assert nav["year_delta"] == -1 and nav["month_delta"] == -3
    assert nav["steps"][-1]["text"] == "15"

    range_plan = SmartDatePickerExt.select_smart_date(
        target_date="2026-12-01", range_end_date="2026-12-31", framework="element-ui", current_ym="2026-12"
    )
    assert range_plan["mode"] == "range"
    assert "2026-12-01 ~ 2026-12-31" in range_plan["js_fast_path"]


def test_stuck_watchdog_and_copilot_spec_explain(tmp_path: Path) -> None:
    stacks = capture_all_thread_stacks(max_frames=10)
    assert len(stacks) >= 1

    wd = ExecutionStuckWatchdog(dump_dir=tmp_path / "dumps", default_threshold_sec=5.0)
    t0 = time.time()
    wd.heartbeat("exec_hung", step_name="WaitForERP", threshold_sec=5.0, now=t0)
    assert wd.scan_stuck(now=t0 + 2.0)["stuck_count"] == 0
    res = wd.scan_stuck(now=t0 + 10.0, save_dump=True)
    assert res["stuck_count"] == 1
    assert Path(res["stuck"][0]["dump_path"]).is_file()
    assert wd.finish("exec_hung") is True

    components_dir = Path(__file__).resolve().parents[1] / "components"
    catalog = AtomicCatalogBuilder(components_dir).build()
    spec = generate_rpa_spec("每天从千牛网页抓取订单写入表格，再通过企业邮箱发日报给财务", catalog=catalog)
    assert spec["ok"] is True
    assert len(spec["domains"]) >= 2
    assert len(spec["recommended_atomics"]) >= 1
    assert "/spec" in spec["markdown"]

    exp = explain_flow_spec(
        {
            "name": "DailyFinanceSync",
            "variables": {"date": "2026-12-28"},
            "steps": [
                {"atomic": "DataBookExt.create_sheet", "inputs": {"sheet_name": "Daily"}},
                {"atomic": "EmailEnterpriseExt.ews_send_email", "inputs": {"subject": "Report"}},
            ],
        },
        catalog=catalog,
    )
    assert exp["ok"] is True and exp["step_count"] == 2
    assert "DataBookExt" in exp["components"]
    assert len(exp["external_interactions"]) == 1


def test_phase11_mcp_tools_and_rest_api_end_to_end(tmp_path: Path) -> None:
    components_dir = Path(__file__).resolve().parents[1] / "components"
    catalog = AtomicCatalogBuilder(components_dir).build()
    for atomic_id in (
        "DataBookExt.create_sheet",
        "DataBookExt.append_row",
        "DataBookExt.export_sheet",
        "DataTrimExt.safe_truncate",
        "DataTrimExt.batch_normalize_records",
        "EmailEnterpriseExt.discover_email_settings",
        "EmailEnterpriseExt.ews_list_messages",
        "EmailEnterpriseExt.ews_send_email",
        "CefBridgeExt.discover_cef_targets",
        "CefBridgeExt.build_cef_launch_args",
        "CefBridgeExt.attach_cef_page",
        "SmartDatePickerExt.plan_calendar_navigation",
        "SmartDatePickerExt.select_smart_date",
    ):
        assert catalog.get(atomic_id) is not None, f"Missing atomic: {atomic_id}"

    mcp = LocalMCPServer(catalog=catalog, experience_db=tmp_path / "exp.sqlite3")
    tools_resp = mcp.handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    tools_list = tools_resp["result"]["tools"]
    tool_names = {t["name"] for t in tools_list}
    assert len(tool_names) == len(tools_list)  # zero duplicate MCP tool definitions
    assert len(tool_names) >= 64
    assert {
        "astron_copilot_spec",
        "astron_copilot_explain",
        "astron_databook_manage",
        "astron_watchdog_stack_dump",
    }.issubset(tool_names)

    db_path = str(tmp_path / "mcp_db.sqlite3")
    db_r = mcp.call_tool(
        "astron_databook_manage",
        {"action": "create", "sheet_name": "Ledger", "headers": ["ID", "Amt"], "db_path": db_path},
    )["structuredContent"]
    assert db_r["ok"] is True
    wd_r = mcp.call_tool("astron_watchdog_stack_dump", {"max_frames": 8})["structuredContent"]
    assert wd_r["ok"] is True and wd_r["thread_count"] >= 1

    # Verify all 10 new FastAPI REST routes
    app = create_standalone_app(tmp_path / "ws", components_dir=components_dir, catalog=catalog)
    client = TestClient(app)

    assert client.post("/local-api/v1/databook/create", json={"sheet_name": "S1", "headers": ["K", "V"]}).status_code == 200
    assert client.post("/local-api/v1/databook/append", json={"sheet_name": "S1", "values": ["a", 1]}).status_code == 200
    assert client.get("/local-api/v1/databook/sheets").json()["count"] == 1
    assert client.post("/local-api/v1/databook/read", json={"sheet_name": "S1"}).json()["total_rows"] == 1
    assert client.post("/local-api/v1/databook/export", json={"sheet_name": "S1", "fmt": "csv"}).json()["ok"] is True

    assert client.post("/local-api/v1/watchdog/heartbeat", json={"execution_id": "e1", "step_name": "Step1", "threshold_sec": 60}).status_code == 200
    assert client.get("/local-api/v1/watchdog/status").json()["ok"] is True
    assert client.post("/local-api/v1/watchdog/scan", json={"save_dump": False}).json()["ok"] is True

    assert client.post("/local-api/v1/copilot/spec", json={"requirement_text": "抓取网页订单写入表格"}).json()["ok"] is True
    assert client.post("/local-api/v1/copilot/explain", json={"flow_spec": {"name": "F1", "steps": []}}).json()["ok"] is True
