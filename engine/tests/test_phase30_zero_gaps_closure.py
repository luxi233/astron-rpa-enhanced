"""Phase 30 zero-gap closure tests:
- Automatic OpsAlarmEngine firing, AgentMemoryStore recording, AutoReviewEngine delivery report,
  and ExecutionVideoRecorder frame/GIF capture inside LocalExecutionManager.start()
- Real IMAP EmailArrivalTrigger background polling & deduplication
- SmartDatePickerExt live CDP execution (JS fast-path + calendar UI clicks)
- DocumentWriteExt honest API-key enforcement (no silent boilerplate)
- ScrapeWizard live CDP highlight picker & live multi-page scraping
"""

from __future__ import annotations

import io
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from astronverse.ai.document_image_ext import DocumentWriteExt
from astronverse.browser.core.cdp_backend import _DEFAULT_MANAGER
from astronverse.browser.smart_datepicker_ext import SmartDatePickerExt
from astronverse.local_mcp.catalog import AtomicCatalog
from astronverse.runner.event_triggers import EventTriggerManager
from astronverse.runner.runtime import LocalExecutionManager, LocalFlowRepository
from astronverse.runner.scrape_wizard import scrape_paginated_live_cdp, start_live_cdp_scrape_picker


def _make_png_bytes(color=(30, 120, 200)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), color=color).save(buf, format="PNG")
    return buf.getvalue()


def test_runtime_auto_alarm_memory_review_and_video_replay(tmp_path: Path) -> None:
    repo = LocalFlowRepository(tmp_path / "flows")
    repo.import_python_flow(
        flow_id="p30_ok",
        name="P30 OK",
        source_code=(
            "def run_flow(init_params, step_hook):\n"
            "    step_hook('s1', 'Browser.open')\n"
            "    step_hook('s2', 'Browser.click')\n"
            "    return {'ok': True}\n"
        ),
    )
    repo.import_python_flow(
        flow_id="p30_fail",
        name="P30 Fail",
        source_code=(
            "def run_flow(init_params, step_hook):\n"
            "    step_hook('s1', 'File.open')\n"
            "    raise PermissionError('Access denied')\n"
        ),
    )

    mgr = LocalExecutionManager(repo=repo, catalog=AtomicCatalog([]), log_dir=tmp_path / "logs")
    mgr.alarm_engine.upsert_rule(
        name="fail_alert",
        event_types=["flow_failed"],
        channels=[{"type": "log", "target": "local_ledger"}],
        threshold=1,
        cooldown_seconds=0,
    )

    # Register fake live CDP session returning real PNG bytes so video replay records real frames
    fake_sid = "p30_video_cdp"
    _DEFAULT_MANAGER._sessions[fake_sid] = SimpleNamespace(
        session_id=fake_sid,
        page=SimpleNamespace(screenshot=lambda: _make_png_bytes()),
    )  # type: ignore[assignment]
    try:
        rec_ok = mgr.start("p30_ok", wait=True, record_video=True)
        assert rec_ok.state.value == "succeeded"
        assert rec_ok.review_report is not None
        assert rec_ok.replay_gif_path and Path(rec_ok.replay_gif_path).is_file()
        mems = mgr.memory_store.recall(query="p30_ok")
        assert mems["count"] >= 1

        rec_fail = mgr.start("p30_fail", wait=True, record_video=True)
        assert rec_fail.state.value == "failed"
        assert rec_fail.replay_gif_path and Path(rec_fail.replay_gif_path).is_file()
        history = mgr.alarm_engine.list_history(limit=10)
        assert any(h["event_type"] == "flow_failed" and h["flow_id"] == "p30_fail" for h in history)
        fail_mems = mgr.memory_store.recall(query="p30_fail")
        assert fail_mems["count"] >= 1
    finally:
        _DEFAULT_MANAGER._sessions.pop(fake_sid, None)


def test_email_trigger_imap_polling_and_deduplication() -> None:
    dispatched: list[tuple[str, dict]] = []
    etm = EventTriggerManager(dispatch_fn=lambda fid, payload, kind: dispatched.append((fid, payload)) or {"ok": True})
    trig = etm.create_email_trigger(
        flow_id="invoice_flow",
        name="发票邮件监听",
        sender_contains="billing@",
        subject_contains="发票",
        require_attachment=True,
        imap_host="imap.example.com",
        username="bot@example.com",
        password="secret",
    )
    assert trig["imap_configured"] is True

    inbox = [
        {"uid": "101", "sender": "billing@vendor.com", "subject": "电子发票 2026", "has_attachment": True},
        {"uid": "102", "sender": "promo@spam.com", "subject": "广告", "has_attachment": False},
    ]
    fired1 = etm.poll_email_triggers(_imap_fetcher=lambda _t: inbox)
    assert len(fired1) == 1
    assert fired1[0]["flow_id"] == "invoice_flow"
    # Second poll skips already-seen UIDs
    fired2 = etm.poll_email_triggers(_imap_fetcher=lambda _t: inbox)
    assert len(fired2) == 0


def test_smart_datepicker_live_cdp_and_scrape_wizard_live() -> None:
    clicks: list[str] = []
    exposed: dict[str, object] = {}
    page_no = {"cur": 1}

    class _FakeLoc:
        def __init__(self, sel: str, text_filter: str = "") -> None:
            self.sel = sel
            self.text_filter = text_filter

        def filter(self, has_text: str = ""):
            return _FakeLoc(self.sel, has_text)

        def count(self) -> int:
            if self.sel == ".next-page" and page_no["cur"] >= 2:
                return 0
            return 1

        @property
        def first(self):
            return self

        def click(self) -> None:
            clicks.append(f"{self.sel}:{self.text_filter}")
            if self.sel == ".next-page":
                page_no["cur"] += 1

    class _FakePage:
        def expose_function(self, name: str, fn) -> None:
            exposed[name] = fn

        def locator(self, sel: str) -> _FakeLoc:
            return _FakeLoc(sel)

        def evaluate(self, js: str):
            if "HTMLInputElement.prototype" in js:
                return True
            if "__astronScrapePickerInstalled" in js:
                return {"installed": True}
            if "containerSel" in js:
                return [{"title": f"Item P{page_no['cur']}-1"}, {"title": f"Item P{page_no['cur']}-2"}]
            return []

    sid = "p30_date_scrape_cdp"
    _DEFAULT_MANAGER._sessions[sid] = SimpleNamespace(session_id=sid, page=_FakePage())  # type: ignore[assignment]
    try:
        # 1. SmartDatePickerExt live fast-path & UI click fallback
        d1 = SmartDatePickerExt.execute_smart_date_picker(
            session_id=sid, target_date="2026-08-15", framework="antd", prefer_fast_path=True
        )
        assert d1["ok"] is True and d1["live"] is True and d1["method"] == "js_fast_path"

        d2 = SmartDatePickerExt.execute_smart_date_picker(
            session_id=sid, target_date="2026-08-15", current_ym="2026-07", framework="antd", prefer_fast_path=False
        )
        assert d2["ok"] is True and d2["method"] == "calendar_ui_clicks" and d2["executed_clicks"] >= 2

        # 2. ScrapeWizard live picker + live multi-page scraping
        pk = start_live_cdp_scrape_picker(sid)
        assert pk["live"] is True and "__astronScrapePick" in exposed
        res_pick = exposed["__astronScrapePick"]({"selector": "ul > li:nth-of-type(1) > a", "text": "Row 1"})
        assert res_pick["pick_count"] == 1

        scraped = scrape_paginated_live_cdp(
            browser_session_id=sid,
            fields=[{"name": "title", "selector": ".title"}],
            container_selector=".card",
            next_page_selector=".next-page",
            max_pages=5,
        )
        assert scraped["ok"] is True and scraped["pages_scraped"] == 2 and scraped["row_count"] == 4
    finally:
        _DEFAULT_MANAGER._sessions.pop(sid, None)


def test_document_write_honest_no_silent_boilerplate() -> None:
    with pytest.raises(RuntimeError, match="LLM API key"):
        DocumentWriteExt.sentence_expand(text="测试")
    with pytest.raises(RuntimeError, match="LLM API key"):
        DocumentWriteExt.theme_expand(theme="测试主题")


def test_desktop_alignment_applet_html_copilot_llm_and_browser_catalog(tmp_path: Path) -> None:
    from astronverse.local_mcp.catalog import AtomicCatalogBuilder
    from astronverse.local_mcp.server import LocalMCPServer
    from astronverse.runner.applet_runtime import AppletRuntimeService
    from astronverse.runner.copilot_closed_loop import ClosedLoopCopilot

    # 1. AppletRuntimeService scaffolds real index.html using window.applet SDK
    svc = AppletRuntimeService(tmp_path / "applets")
    reg = svc.register_applet(
        {
            "appletId": "desk-board",
            "name": "桌面看板",
            "entry": "index.html",
            "resources": {"items": {"type": "kv", "access": ["read", "write"]}},
        }
    )
    entry_file = Path(reg["entry_path"])
    assert entry_file.is_file()
    assert "window.applet" in entry_file.read_text(encoding="utf-8")

    # 2. ClosedLoopCopilot uses real LLM callback/endpoint when configured
    mcp = LocalMCPServer(catalog=AtomicCatalog([]), experience_db=tmp_path / "exp.sqlite3")
    copilot = ClosedLoopCopilot(mcp)
    plan = copilot.chat_plan_and_generate(
        prompt="打开财务系统并导出日报",
        _llm_fn=lambda _s, _u: {
            "steps": [{"atomic_id": "ControlledBrowser.open_url", "params": {"url": "https://fin.local"}, "output": "p"}],
            "summary": "ok",
        },
    )
    assert plan["llm_used"] is True and plan["source_mode"] == "llm_closed_loop"

    rep = copilot.diagnose_and_repair(
        error_message="TimeoutError",
        failed_step_index=0,
        nodes=[{"id": "s1", "atomic_id": "ControlledBrowser.open_url", "params": {"timeout": 5}}],
        _llm_fn=lambda _s, _u: {
            "diagnosis": "网络超时，建议提升至 30s",
            "patch_actions": [{"op": "update_params", "index": 0, "params": {"timeout": 30}}],
        },
    )
    assert rep["llm_used"] is True and rep["repaired_nodes"][0]["params"]["timeout"] == 30

    # 3. All 4 newly added browser atomics are registered in astronverse-browser/config.yaml
    browser_cfg = Path(__file__).resolve().parents[1] / "components" / "astronverse-browser" / "config.yaml"
    cfg_txt = browser_cfg.read_text(encoding="utf-8")
    for key in (
        "EnterpriseWebExt.execute_shadow_piercing_action",
        "ElementHealer.locate_with_auto_heal",
        "CanvasTableExt.extract_canvas_table_universal",
        "SmartDatePickerExt.execute_smart_date_picker",
    ):
        assert key in cfg_txt

