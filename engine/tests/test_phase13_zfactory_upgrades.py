"""Phase 13 Z-Factory (Shizai RPA 7.3.9) clean-room upgrade tests:
- Agent-Brain workflow operators (Local offline RAG BM25 + citations, intent classifier, schema parameter extractor, variable aggregator)
- Chinese National Cryptography (SM3 digest + SM4-CBC/ECB encrypt/decrypt)
- JSONPath query, INI config manager, natural sort (natsort), Cron next-N schedule preview
- Programmable Serial/Network USB-Hub port switcher & Business ROI order volume metrics
- Android Unicode input via ADBKeyboard Base64 broadcast
- Cooperative Execution Pause/Resume & Window Lifecycle Event Trigger Registry
- MCP (72 unique tools) & 10 new FastAPI REST routes end-to-end
"""

from __future__ import annotations

import base64
from pathlib import Path

from fastapi.testclient import TestClient

from astronverse.ai.agent_brain_ext import AgentBrainExt
from astronverse.dataprocess.query_ini_cron_ext import DataToolsExt
from astronverse.encrypt.gm_crypto_ext import GmCryptoExt
from astronverse.local_mcp.catalog import AtomicCatalogBuilder
from astronverse.local_mcp.server import LocalMCPServer
from astronverse.mobile.adb_unicode_ext import AdbUnicodeExt
from astronverse.runner.api import create_standalone_app
from astronverse.runner.execution_control_ops import (
    ExecutionPauseController,
    WindowEventTriggerRegistry,
)
from astronverse.system.usbhub_roi_ext import BusinessMetricsExt, UsbHubExt


def test_agent_brain_rag_classifier_extractor_aggregator(tmp_path: Path) -> None:
    kb_db = str(tmp_path / "kb.sqlite3")
    ing = AgentBrainExt.kb_ingest_document(
        kb_name="finance",
        doc_id="policy_v1",
        content="差旅报销规范：高铁二等座实报实销，一线城市住宿上限 600 元/晚，需附增值税电子普通发票。",
        source="finance_handbook.pdf",
        db_path=kb_db,
    )
    assert ing["ok"] is True and ing["chunk_count"] >= 1

    ret = AgentBrainExt.kb_retrieve(kb_name="finance", query="一线城市住宿上限和发票要求", top_k=3, db_path=kb_db)
    assert ret["ok"] is True and ret["hit_count"] >= 1
    assert ret["hits"][0]["source"] == "finance_handbook.pdf"

    cls = AgentBrainExt.classify_intent(
        text="请问我上周提交的报销单发票审核进度到哪一步了？",
        categories={"finance": ["报销", "发票", "付款"], "hr": ["请假", "考勤", "社保"]},
    )
    assert cls["category"] == "finance" and cls["confidence"] > 0.5

    ext = AgentBrainExt.extract_parameters(
        text="客户邮箱: buyer@acme.com，手机号 13912345678，订单金额：2850.5 元，日期 2026-12-28",
        schema=[
            {"name": "email", "type": "email", "required": True},
            {"name": "phone", "type": "phone", "required": True},
            {"name": "amount", "type": "float", "labels": ["订单金额"], "required": True},
            {"name": "order_date", "type": "date"},
        ],
    )
    assert ext["ok"] is True
    assert ext["values"]["email"] == "buyer@acme.com"
    assert ext["values"]["phone"] == "13912345678"
    assert ext["values"]["amount"] == 2850.5
    assert ext["values"]["order_date"] == "2026-12-28"

    assert AgentBrainExt.aggregate_variables(candidates=["", None, "branch_b_val"], strategy="first_non_empty") == "branch_b_val"
    assert AgentBrainExt.aggregate_variables(candidates=[[1, 2], [3]], strategy="merge_list") == [1, 2, 3]
    assert AgentBrainExt.aggregate_variables(candidates=[{"a": 1}, {"b": 2}], strategy="merge_dict") == {"a": 1, "b": 2}


def test_gm_sm3_and_sm4_crypto() -> None:
    # Standard GB/T 32905 SM3("abc") test vector
    digest = GmCryptoExt.sm3_hash(text="abc")
    assert digest == "66c7f0f462eeedd9d1f2d46bdc10e4e24167c4875cf2f7a2297da02b8f4ba8e0"

    cbc = GmCryptoExt.sm4_encrypt(plaintext="星辰RPA国密测试-2026", secret_key="0123456789abcdef", mode="cbc")
    assert cbc["ok"] is True and cbc["algorithm"] == "SM4-CBC"
    assert GmCryptoExt.sm4_decrypt(ciphertext_b64=cbc["ciphertext_b64"], secret_key="0123456789abcdef", mode="cbc", iv_hex=cbc["iv_hex"]) == "星辰RPA国密测试-2026"

    ecb = GmCryptoExt.sm4_encrypt(plaintext="SM4-ECB-Payload", secret_key="my-secret-key", mode="ecb")
    assert GmCryptoExt.sm4_decrypt(ciphertext_b64=ecb["ciphertext_b64"], secret_key="my-secret-key", mode="ecb") == "SM4-ECB-Payload"


def test_jsonpath_ini_natsort_and_cron(tmp_path: Path) -> None:
    payload = {
        "store": {
            "books": [
                {"title": "RPA 101", "price": 45},
                {"title": "AI Agents", "price": 120},
                {"title": "ERP Sync", "price": 60},
            ]
        }
    }
    assert DataToolsExt.jsonpath_query(data=payload, expression="$.store.books[?(@.price<100)].title") == ["RPA 101", "ERP Sync"]
    assert DataToolsExt.jsonpath_query(data=payload, expression="$..price") == [45, 120, 60]

    ini_p = str(tmp_path / "erp.ini")
    assert DataToolsExt.ini_config_manage(file_path=ini_p, action="write", section="ERP", option_key="Host", value="10.0.0.8")["ok"] is True
    assert DataToolsExt.ini_config_manage(file_path=ini_p, action="read", section="ERP", option_key="Host")["value"] == "10.0.0.8"
    assert DataToolsExt.ini_config_manage(file_path=ini_p, action="list_sections")["sections"] == ["ERP"]
    assert DataToolsExt.ini_config_manage(file_path=ini_p, action="delete_key", section="ERP", option_key="Host")["removed"] is True

    assert DataToolsExt.natural_sort(items=["file10.pdf", "file2.pdf", "file1.pdf"]) == ["file1.pdf", "file2.pdf", "file10.pdf"]

    cron = DataToolsExt.cron_next_runs(cron_expr="30 9 * * 1-5", count=3, start_iso="2026-12-28T08:00:00")
    assert cron["ok"] is True and cron["count"] == 3
    assert cron["next_runs"][0] == "2026-12-28T09:30"


def test_usbhub_roi_adb_unicode_pause_and_window_triggers(tmp_path: Path) -> None:
    sent_frames: list[bytes] = []
    sw = UsbHubExt.switch_usb_port(
        port_num=4,
        enable=True,
        transport="serial",
        target="COM3",
        dry_run=False,
        _send_fn=lambda b: (sent_frames.append(b) or b"\x06"),
    )
    assert sw["ok"] is True and sw["command_ascii"] == "USB_PORT 04 ON"
    assert sent_frames == [b"USB_PORT 04 ON\r\n"]

    roi_db = str(tmp_path / "roi.sqlite3")
    BusinessMetricsExt.record_business_order(flow_id="tax_bot", order_count=20, manual_minutes_per_order=6.0, db_path=roi_db)
    summary = BusinessMetricsExt.get_roi_summary(flow_id="tax_bot", hourly_wage_cny=100.0, db_path=roi_db)
    assert summary["total_orders"] == 20 and summary["saved_hours"] == 2.0 and summary["estimated_savings_cny"] == 200.0

    adb_cmds: list[list[str]] = []
    adb_res = AdbUnicodeExt.input_unicode_text(
        serial="emulator-5554",
        text="星辰自动化测试",
        _run_cmd=lambda cmd: (adb_cmds.append(cmd) or (0, "Broadcast completed: result=0")),
    )
    assert adb_res["ok"] is True
    assert base64.b64decode(adb_res["msg_b64"]).decode("utf-8") == "星辰自动化测试"
    assert "ADB_INPUT_B64" in adb_cmds[0]

    pc = ExecutionPauseController()
    pc.pause("ex1")
    assert pc.is_paused("ex1") is True
    assert pc.wait_if_paused("ex1", timeout=0.01) is False
    pc.resume("ex1")
    assert pc.is_paused("ex1") is False and pc.wait_if_paused("ex1", timeout=0.1) is True

    wt = WindowEventTriggerRegistry()
    reg = wt.register(flow_id="popup_handler", event_type="window_created", title_contains="审批")
    assert reg["ok"] is True
    ev = wt.evaluate_event(event_type="window_created", window_title="ERP 费用审批窗口")
    assert ev["matched_count"] == 1


def test_phase13_mcp_tools_and_rest_api_end_to_end(tmp_path: Path) -> None:
    components_dir = Path(__file__).resolve().parents[1] / "components"
    catalog = AtomicCatalogBuilder(components_dir).build()
    for aid in (
        "AgentBrainExt.kb_ingest_document",
        "AgentBrainExt.kb_retrieve",
        "AgentBrainExt.classify_intent",
        "AgentBrainExt.extract_parameters",
        "AgentBrainExt.aggregate_variables",
        "GmCryptoExt.sm3_hash",
        "GmCryptoExt.sm4_encrypt",
        "GmCryptoExt.sm4_decrypt",
        "DataToolsExt.jsonpath_query",
        "DataToolsExt.ini_config_manage",
        "DataToolsExt.natural_sort",
        "DataToolsExt.cron_next_runs",
        "UsbHubExt.switch_usb_port",
        "BusinessMetricsExt.record_business_order",
        "BusinessMetricsExt.get_roi_summary",
        "AdbUnicodeExt.input_unicode_text",
    ):
        assert catalog.get(aid) is not None, f"Missing atomic: {aid}"

    mcp = LocalMCPServer(catalog=catalog, experience_db=tmp_path / "exp.sqlite3")
    tools_list = mcp.handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
    tool_names = {t["name"] for t in tools_list}
    assert len(tool_names) == len(tools_list)  # zero duplicate MCP tools
    assert len(tool_names) >= 72
    assert {"astron_kb_rag", "astron_agent_brain", "astron_roi_metrics", "astron_cron_preview"}.issubset(tool_names)

    cron_r = mcp.call_tool("astron_cron_preview", {"cron_expr": "0 8 * * *", "count": 2, "start_iso": "2026-12-28T07:00:00"})["structuredContent"]
    assert cron_r["count"] == 2

    # Verify all 10 new FastAPI REST routes
    app = create_standalone_app(tmp_path / "ws", components_dir=components_dir, catalog=catalog)
    client = TestClient(app)

    assert client.post("/local-api/v1/kb/ingest", json={"kb_name": "hr", "doc_id": "d1", "content": "年假申请流程需提前3天提交"}).json()["ok"] is True
    assert client.post("/local-api/v1/kb/search", json={"kb_name": "hr", "query": "年假提前几天"}).json()["hit_count"] >= 1

    assert client.post("/local-api/v1/roi/record", json={"flow_id": "f1", "order_count": 5, "manual_minutes_per_order": 12}).json()["ok"] is True
    assert client.get("/local-api/v1/roi/summary").json()["total_orders"] == 5

    assert client.post("/local-api/v1/executions/pause", json={"execution_id": "ex7"}).json()["paused"] is True
    assert client.get("/local-api/v1/executions/pause-states").json()["count"] == 1
    assert client.post("/local-api/v1/executions/resume", json={"execution_id": "ex7"}).json()["paused"] is False

    assert client.post("/local-api/v1/triggers/window/create", json={"flow_id": "f1", "title_contains": "发票"}).status_code == 200
    assert client.get("/local-api/v1/triggers/window/list").json()["count"] == 1
    assert client.post("/local-api/v1/triggers/window/evaluate", json={"event_type": "window_created", "window_title": "增值税发票导入"}).json()["matched_count"] == 1


def test_xml_yaml_safe_math_adb_sms_and_office_to_pdf(tmp_path: Path) -> None:
    from astronverse.system.office_convert_ext import OfficeConvertExt

    # XML XPath query
    xml_str = "<root><item id='1'>Alpha</item><item id='2'>Beta</item></root>"
    xml_hits = DataToolsExt.xml_query_xpath(xml_input=xml_str, xpath=".//item")
    assert len(xml_hits) == 2 and xml_hits[1]["text"] == "Beta" and xml_hits[1]["attrib"]["id"] == "2"

    # YAML read/write
    yml_p = str(tmp_path / "settings.yaml")
    assert DataToolsExt.yaml_read_write(file_path=yml_p, action="write", data={"env": "prod", "ports": [80, 443]})["ok"] is True
    assert DataToolsExt.yaml_read_write(file_path=yml_p, action="read")["data"]["env"] == "prod"

    # Safe Chinese/symbolic math expression evaluator
    calc1 = DataToolsExt.eval_safe_math_expression(expression="12 加 35 乘 2 等于？")
    assert calc1["ok"] is True and calc1["value"] == 82
    calc2 = DataToolsExt.eval_safe_math_expression(expression="(100 - 25) / 5")
    assert calc2["value"] == 15

    # ADB SMS inbox reader & code extraction
    fake_sms_out = (
        "Row: 0 address=10690000, body=【星辰科技】您的登录验证码为 839204，5分钟内有效。, date=1735370000000\n"
        "Row: 1 address=10086, body=本月话费账单已出, date=1735360000000\n"
    )
    sms = AdbUnicodeExt.read_recent_sms(
        serial="dev1",
        keyword="星辰",
        _run_cmd=lambda _cmd: (0, fake_sms_out),
    )
    assert sms["ok"] is True and sms["count"] == 1 and sms["latest_code"] == "839204"

    # Office to PDF dry-run & mocked LibreOffice execution
    doc = tmp_path / "report.docx"
    doc.write_bytes(b"PK\x03\x04dummy")
    conv = OfficeConvertExt.office_to_pdf(
        input_path=str(doc),
        output_dir=str(tmp_path / "pdfs"),
        backend="libreoffice",
        _run_cmd=lambda _cmd: (0, "converted"),
    )
    assert conv["ok"] is True and conv["output_pdf"].endswith("report.pdf")

    # Verify all 5 new atomics registered in catalog
    components_dir = Path(__file__).resolve().parents[1] / "components"
    catalog = AtomicCatalogBuilder(components_dir).build()
    for aid in (
        "DataToolsExt.xml_query_xpath",
        "DataToolsExt.yaml_read_write",
        "DataToolsExt.eval_safe_math_expression",
        "AdbUnicodeExt.read_recent_sms",
        "OfficeConvertExt.office_to_pdf",
    ):
        assert catalog.get(aid) is not None, f"Missing atomic: {aid}"
