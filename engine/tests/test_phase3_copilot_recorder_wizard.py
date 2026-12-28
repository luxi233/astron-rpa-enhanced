"""Unit & API tests for Phase 3: Closed-Loop AI Copilot, Action Recorder, Web Scraper Wizard, Custom Form Designer."""

from __future__ import annotations

from pathlib import Path

import openpyxl


def test_closed_loop_copilot_plan_probe_and_diagnose_repair(tmp_path: Path) -> None:
    from astronverse.local_mcp.server import LocalMCPServer
    from astronverse.runner.copilot_closed_loop import ClosedLoopCopilot

    xlsx = tmp_path / "invoices.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "发票汇总"
    ws.append(["发票号", "金额"])
    ws.append(["2631001", 1000])
    wb.save(xlsx)

    srv = LocalMCPServer(experience_db=tmp_path / "exp.sqlite3")
    copilot = ClosedLoopCopilot(srv)

    plan = copilot.chat_plan_and_generate(
        prompt="批量 PDF 发票解析并汇总写入 Excel",
        project_id="proj_1",
        probe_excel_path=str(xlsx),
    )
    assert plan["ok"] is True
    assert len(plan["generated_nodes"]) >= 2
    assert plan["excel_probe"]["active_sheet"] == "发票汇总"

    repaired = copilot.diagnose_and_repair(
        error_message="Element not found: #btn-submit",
        failed_step_index=1,
        nodes=plan["generated_nodes"],
        flow_id="proj_1",
    )
    assert repaired["ok"] is True
    assert len(repaired["repaired_nodes"]) == len(plan["generated_nodes"]) + 1
    assert repaired["patch_actions"][0]["op"] == "insert_before"

    repaired_timeout = copilot.diagnose_and_repair(
        error_message="Timeout waiting for response",
        failed_step_index=0,
        nodes=plan["generated_nodes"],
        flow_id="proj_1",
    )
    assert repaired_timeout["patch_actions"][0]["op"] == "update_params"


def test_action_recorder_web_and_desktop() -> None:
    from astronverse.runner.action_recorder import ActionRecorderManager

    mgr = ActionRecorderManager()
    sess = mgr.start_session(mode="web", start_url="https://shop.example.com")
    sid = sess["session_id"]
    assert "addEventListener" in sess["browser_inject_js"]

    # Two consecutive inputs on same selector should merge cleanly
    mgr.record_event(sid, {"action": "input", "selector": "#kw", "value": "电"})
    mgr.record_event(sid, {"action": "input", "selector": "#kw", "value": "电脑"})
    mgr.record_event(sid, {"action": "click", "selector": "#search-btn", "text": "搜索"})

    status = mgr.get_status(sid)
    assert status["event_count"] == 3  # navigate + merged input + click

    compiled = mgr.stop_and_compile(sid)
    assert compiled["node_count"] == 3
    assert [n["atomic_id"] for n in compiled["nodes"]] == [
        "BrowserSoftware.browser_open",
        "BrowserElement.input",
        "BrowserElement.click",
    ]
    assert compiled["nodes"][1]["params"]["fill_input"] == "电脑"


def test_scraper_wizard_infer_and_generate() -> None:
    from astronverse.runner.scrape_wizard import generate_pagination_scrape_flow, infer_similar_selector

    css_res = infer_similar_selector(
        [
            "ul.goods-list > li:nth-child(1) > div.card > a.title",
            "ul.goods-list > li:nth-child(2) > div.card > a.title",
        ]
    )
    assert css_res["selector_type"] == "css"
    assert css_res["container_selector"] == "ul.goods-list > li"
    assert css_res["relative_selector"] == "div.card > a.title"

    xpath_res = infer_similar_selector(["//div[@class='list']/div[1]/span/a", "//div[@class='list']/div[2]/span/a"])
    assert xpath_res["selector_type"] == "xpath"
    assert xpath_res["container_selector"] == "//div[@class='list']/div"

    flow = generate_pagination_scrape_flow(
        url="https://shop.example.com/list",
        fields=[{"name": "商品标题", "selector": "div.card > a.title"}],
        container_selector="ul.goods-list > li",
        next_page_selector="a.next",
        max_pages=5,
        output_excel="goods.xlsx",
    )
    assert flow["pagination_mode"] == "next_button"
    assert len(flow["nodes"]) == 3


def test_visual_custom_form_designer() -> None:
    from astronverse.runner.form_designer import compile_form_to_atomic_and_html, validate_form_submission

    schema = {
        "title": "对账参数",
        "description": "请选择渠道与账期",
        "fields": [
            {"name": "month", "label": "月份", "type": "text", "required": True, "regex": r"^\d{4}-\d{2}$"},
            {"name": "channel", "label": "渠道", "type": "select", "required": True, "options": ["淘宝", "抖店"]},
            {"name": "limit", "label": "条数", "type": "number", "required": False},
        ],
    }

    bad = validate_form_submission(schema, {"month": "bad", "channel": "京东", "limit": "abc"})
    assert bad["valid"] is False
    assert len(bad["errors"]) == 3

    good = validate_form_submission(schema, {"month": "2026-12", "channel": "淘宝", "limit": "100"})
    assert good["valid"] is True
    assert good["values"]["limit"] == 100

    compiled = compile_form_to_atomic_and_html(schema)
    assert compiled["node"]["atomic_id"] == "Dialog.custom_box"
    assert "<select name='channel'>" in compiled["preview_html"]
