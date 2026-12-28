"""Phase 22: Browser HITL Takeover & Download Watcher, PPTX Template Renderer, and HTML/DOCX Report Exporter tests."""

from __future__ import annotations

import hashlib
import threading
import time
from pathlib import Path

from pptx import Presentation
from pptx.util import Inches

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPONENTS_DIR = REPO_ROOT / "engine" / "components"


def test_browser_takeover_handoff_and_download_watcher(tmp_path: Path):
    from astronverse.browser.browser_takeover_ext import BrowserTakeoverExt, list_takeover_sessions

    # 1. Non-blocking takeover + list
    s1 = BrowserTakeoverExt.request_human_takeover(
        session_id="sess-nb-1",
        reason="需要人工登录企业网银",
        wait_for_resume=False,
    )
    assert s1["status"] == "human_control"
    assert any(item["session_id"] == "sess-nb-1" for item in list_takeover_sessions())

    # 2. Blocking takeover woken up by resume_agent_control from another thread
    result_holder: dict[str, object] = {}

    def _worker() -> None:
        result_holder["state"] = BrowserTakeoverExt.request_human_takeover(
            session_id="sess-block-2",
            reason="等待人工完成安全确认",
            wait_for_resume=True,
            timeout_seconds=5.0,
        )

    t = threading.Thread(target=_worker, daemon=True)
    t.start()
    time.sleep(0.12)
    resumed = BrowserTakeoverExt.resume_agent_control(session_id="sess-block-2", note="已人工确认放行")
    t.join(timeout=3.0)

    assert not t.is_alive()
    assert resumed["status"] == "agent_control"
    assert result_holder["state"]["status"] == "agent_control"
    assert result_holder["state"]["resume_note"] == "已人工确认放行"

    # 3. Download completion watcher ignores incomplete suffixes and verifies sha256
    dl_dir = tmp_path / "downloads"
    dl_dir.mkdir()
    (dl_dir / "report_2026.pdf.crdownload").write_bytes(b"partial-data")
    (dl_dir / "temp.tmp").write_bytes(b"ignore-me")

    payload = b"PDF-FINAL-CONTENT-2026"

    def _finish_download() -> None:
        time.sleep(0.1)
        (dl_dir / "report_2026.pdf").write_bytes(payload)

    dl_thread = threading.Thread(target=_finish_download, daemon=True)
    dl_thread.start()
    info = BrowserTakeoverExt.wait_for_download_complete(
        download_dir=str(dl_dir),
        filename_pattern="report_*.pdf",
        timeout_seconds=5.0,
        stable_ms=80,
    )
    dl_thread.join(timeout=2.0)

    assert info["completed"] is True
    assert info["file_name"] == "report_2026.pdf"
    assert info["bytes"] == len(payload)
    assert info["sha256"] == hashlib.sha256(payload).hexdigest()


def test_ppt_template_render_notes_and_extract(tmp_path: Path):
    from astronverse.ppt.ppt_template_ext import PptTemplateExt

    tpl_path = tmp_path / "deck_tpl.pptx"
    out_path = tmp_path / "deck_rendered.pptx"

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    slide.shapes.title.text = "Q4 经营复盘 - {{title}}"

    # Simulate PowerPoint splitting a placeholder across multiple runs
    body_tf = slide.placeholders[1].text_frame
    p = body_tf.paragraphs[0]
    r1 = p.add_run()
    r1.text = "核心增长率：{{"
    r2 = p.add_run()
    r2.text = "metric"
    r3 = p.add_run()
    r3.text = "}}"

    # Table cell placeholder
    tbl_shape = slide.shapes.add_table(2, 2, Inches(1), Inches(3.5), Inches(5), Inches(1.5))
    tbl_shape.table.cell(0, 0).text = "部门"
    tbl_shape.table.cell(0, 1).text = "负责人"
    tbl_shape.table.cell(1, 0).text = "{{dept}}"
    tbl_shape.table.cell(1, 1).text = "{{owner}}"

    # Notes placeholder
    slide.notes_slide.notes_text_frame.text = "汇报人：{{owner}}"
    prs.save(str(tpl_path))

    rep = PptTemplateExt.render_pptx_template(
        template_path=str(tpl_path),
        output_path=str(out_path),
        variables={"title": "华东区", "metric": "+32.5%", "dept": "金融自动化部", "owner": "张明"},
    )
    assert out_path.is_file()
    assert rep["slide_count"] == 1
    assert rep["slides_touched"] == 1
    assert rep["replacements"] == 5

    notes_before = PptTemplateExt.get_slide_notes(file_path=str(out_path))
    assert notes_before == [{"slide_index": 1, "notes": "汇报人：张明"}]

    updated = PptTemplateExt.set_slide_notes(
        file_path=str(out_path),
        slide_index=1,
        notes_text="已补充高层关注要点",
    )
    assert updated["slide_index"] == 1

    struct = PptTemplateExt.extract_pptx_structure(file_path=str(out_path))
    assert struct["slide_count"] == 1
    s0 = struct["slides"][0]
    assert s0["title"] == "Q4 经营复盘 - 华东区"
    assert any("+32.5%" in t for t in s0["texts"])
    assert s0["tables"][0][1] == ["金融自动化部", "张明"]
    assert s0["notes"] == "已补充高层关注要点"


def test_report_export_html_and_docx_validated(tmp_path: Path):
    from astronverse.dataprocess.ooxml_validator_ext import OoxmlValidatorExt
    from astronverse.report.report_export_ext import ReportExportExt

    kpis = [
        {"label": "处理单据", "value": "1,284", "delta": "+18%"},
        {"label": "自动化率", "value": "96.4%", "delta": "+4.1%"},
    ]
    sections = [
        {"heading": "执行摘要", "body": "本周零人工干预完成对账。\n安全转义测试：<script>alert(1)</script>"},
    ]
    tables = [
        {"title": "渠道明细", "headers": ["渠道", "成功数"], "rows": [["网银", 640], ["ERP", 644]]},
    ]

    html_out = tmp_path / "deliverable.html"
    h_res = ReportExportExt.export_html_report(
        title="周度交付报告",
        output_path=str(html_out),
        subtitle="财务自动化专项",
        kpis=kpis,
        sections=sections,
        tables=tables,
    )
    assert h_res["format"] == "html" and h_res["kpi_count"] == 2 and h_res["table_count"] == 1
    content = html_out.read_text(encoding="utf-8")
    assert "1,284" in content and "<td>ERP</td>" in content
    assert "<script>alert(1)</script>" not in content
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in content
    assert "http://" not in content and "https://" not in content

    docx_out = tmp_path / "deliverable.docx"
    d_res = ReportExportExt.export_docx_report(
        title="周度交付报告",
        output_path=str(docx_out),
        subtitle="财务自动化专项",
        kpis=kpis,
        sections=sections,
        tables=tables,
    )
    assert d_res["format"] == "docx" and docx_out.is_file()
    check = OoxmlValidatorExt.validate_ooxml_file(file_path=str(docx_out))
    assert check["valid"] is True


def test_phase22_local_api_and_mcp_tools(tmp_path: Path):
    from astronverse.local_mcp.catalog import AtomicCatalogBuilder
    from astronverse.local_mcp.server import LocalMCPServer
    from astronverse.runner.api import create_standalone_app
    from fastapi.testclient import TestClient

    catalog = AtomicCatalogBuilder(COMPONENTS_DIR).build()
    assert catalog.total_count >= 1650

    app = create_standalone_app(workspace_dir=tmp_path / "ws", catalog=catalog, api_token="p22-tok")
    client = TestClient(app)
    hdrs = {"x-astron-token": "p22-tok"}

    # Browser takeover routes
    r1 = client.post("/local-api/v1/browser/takeover/request", headers=hdrs, json={"session_id": "api-s1", "reason": "核验单号"})
    assert r1.status_code == 200 and r1.json()["status"] == "human_control"
    r2 = client.get("/local-api/v1/browser/takeover/list", headers=hdrs)
    assert r2.status_code == 200 and r2.json()["count"] >= 1
    r3 = client.post("/local-api/v1/browser/takeover/resume", headers=hdrs, json={"session_id": "api-s1", "note": "done"})
    assert r3.status_code == 200 and r3.json()["status"] == "agent_control"

    # PPT template route
    tpl = tmp_path / "api_tpl.pptx"
    out_ppt = tmp_path / "api_out.pptx"
    prs = Presentation()
    s = prs.slides.add_slide(prs.slide_layouts[0])
    s.shapes.title.text = "Hello {{name}}"
    prs.save(str(tpl))

    p_render = client.post(
        "/local-api/v1/ppt/template",
        headers=hdrs,
        json={"action": "render", "template_path": str(tpl), "output_path": str(out_ppt), "variables": {"name": "Astron"}},
    )
    assert p_render.status_code == 200 and p_render.json()["replacements"] == 1
    p_ext = client.post("/local-api/v1/ppt/template", headers=hdrs, json={"action": "extract", "file_path": str(out_ppt)})
    assert p_ext.status_code == 200 and p_ext.json()["slides"][0]["title"] == "Hello Astron"

    # Report export route
    rep_html = tmp_path / "api_rep.html"
    rep_res = client.post(
        "/local-api/v1/report/export",
        headers=hdrs,
        json={"format": "html", "title": "API 报告", "output_path": str(rep_html), "kpis": [{"label": "SLA", "value": "99.9%"}]},
    )
    assert rep_res.status_code == 200 and rep_html.is_file()

    # MCP tools registration & execution
    mcp = LocalMCPServer(catalog=catalog)
    tools = {t["name"] for t in mcp.handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]}
    for expected in ("astron_browser_takeover", "astron_ppt_template", "astron_report_export"):
        assert expected in tools

    m1 = mcp.call_tool("astron_browser_takeover", {"action": "list"})
    assert m1["isError"] is False and m1["structuredContent"]["count"] >= 1

    m2 = mcp.call_tool("astron_ppt_template", {"action": "extract", "file_path": str(out_ppt)})
    assert m2["isError"] is False and m2["structuredContent"]["slides"][0]["title"] == "Hello Astron"

    mcp_docx = tmp_path / "mcp_rep.docx"
    m3 = mcp.call_tool(
        "astron_report_export",
        {"format": "docx", "title": "MCP 报告", "output_path": str(mcp_docx), "sections": [{"heading": "结论", "body": "通过"}]},
    )
    assert m3["isError"] is False and mcp_docx.is_file()
