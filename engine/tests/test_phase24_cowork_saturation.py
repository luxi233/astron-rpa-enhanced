"""Phase 24: Local Knowledge Base Citations, Canonical Turn Ledger & ErrorEnvelope, File Watch Dedupe, Screen Condition & Keep-Alive tests."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPONENTS_DIR = REPO_ROOT / "engine" / "components"


def test_local_knowledge_base_chunking_and_citations(tmp_path: Path):
    from astronverse.runner.knowledge_base import LocalKnowledgeBase

    kb = LocalKnowledgeBase(tmp_path / "kb.sqlite3")
    doc_file = tmp_path / "finance_sop.md"
    doc_file.write_text(
        "# 财务月结对账规范\n\n每月 5 日前完成银行回单下载，并对异常差异超过 500 元的条目触发人工复核。\n\n"
        "导出报表必须包含 KPI 摘要与公式审计结果。",
        encoding="utf-8",
    )

    r1 = kb.index_file(doc_file, tags=["finance", "sop"])
    assert r1["action"] == "indexed" and r1["chunk_count"] >= 1

    # Re-indexing unchanged file returns unchanged
    r2 = kb.index_file(doc_file, tags=["finance", "sop"])
    assert r2["action"] == "unchanged" and r2["doc_id"] == r1["doc_id"]

    res = kb.search("银行回单 人工复核", top_k=3, tag="finance")
    assert res["count"] >= 1
    top = res["citations"][0]
    assert top["citation_tag"] == "[1]"
    assert top["title"] == "finance_sop.md"
    assert "银行回单" in top["snippet"]
    assert top["char_end"] > top["char_start"]

    assert kb.list_documents()["count"] == 1
    assert kb.delete_document(r1["doc_id"])["deleted"] is True
    assert kb.list_documents()["count"] == 0


def test_canonical_turn_ledger_cancellation_and_error_envelope(tmp_path: Path):
    from astronverse.runner.turn_ledger import CanonicalTurnLedger, ErrorEnvelope

    env_timeout = ErrorEnvelope.from_exception(TimeoutError("element timed out"))
    assert env_timeout["error_code"] == "E_TIMEOUT" and env_timeout["retryable"] is True

    env_perm = ErrorEnvelope.from_exception(PermissionError("blocked path"))
    assert env_perm["error_code"] == "E_PERMISSION" and env_perm["retryable"] is False

    ledger = CanonicalTurnLedger(tmp_path / "turns.sqlite3")
    t1 = ledger.start_turn(session_id="s-1", prompt="汇总本月财务报表")
    tid = t1["turn_id"]
    ledger.append_event(tid, event_type="reasoning", title="规划执行步骤", payload={"steps": 3}, duration_ms=12.5)
    ledger.append_event(tid, event_type="tool_call", title="astron_excel_session", payload={"action": "open"}, duration_ms=45.0)
    finished = ledger.finish_turn(tid, status="completed")
    assert finished["status"] == "completed" and len(finished["timeline"]) == 2

    # Explicit cancellation
    t2 = ledger.start_turn(session_id="s-1", prompt="长耗时批量抓取")
    assert ledger.is_cancelled(t2["turn_id"]) is False
    c_res = ledger.cancel_turn(t2["turn_id"], reason="用户手动中止")
    assert c_res["cancelled"] is True and c_res["error"]["error_code"] == "E_CANCELLED"
    assert ledger.is_cancelled(t2["turn_id"]) is True
    assert ledger.list_turns(session_id="s-1")["count"] == 2


def test_modified_files_tracker_hash_dedupe_and_temp_filter(tmp_path: Path):
    from astronverse.runner.file_watch_trigger import ModifiedFilesTracker

    watch = tmp_path / "incoming"
    watch.mkdir()
    (watch / "initial.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    (watch / "downloading.csv.crdownload").write_text("partial", encoding="utf-8")
    (watch / "~$temp.xlsx").write_text("lock", encoding="utf-8")

    tracker = ModifiedFilesTracker(watch, pattern="*.csv", debounce_ms=0)
    p0 = tracker.poll_changes(emit_initial=False)
    assert p0["tracked_files"] == 1 and p0["event_count"] == 0

    # Writing exact same content again must be deduplicated by SHA-256!
    (watch / "initial.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    p1 = tracker.poll_changes()
    assert p1["event_count"] == 0

    # Changing content triggers modified; creating new csv triggers created
    (watch / "initial.csv").write_text("a,b\n1,2\n3,4\n", encoding="utf-8")
    (watch / "batch2.csv").write_text("x,y\n9,8\n", encoding="utf-8")
    p2 = tracker.poll_changes()
    ev_map = {e["name"]: e["event"] for e in p2["events"]}
    assert ev_map == {"initial.csv": "modified", "batch2.csv": "created"}

    # Deleting triggers deleted
    (watch / "batch2.csv").unlink()
    p3 = tracker.poll_changes()
    assert p3["events"][0]["event"] == "deleted" and p3["events"][0]["name"] == "batch2.csv"


def test_screen_condition_and_keepalive_atomics(tmp_path: Path):
    from astronverse.system.screen_keepalive_ext import ScreenKeepAliveExt
    from astronverse.vision.screen_condition_ext import ScreenConditionExt

    # Create composite screen image with a distinct blue button patch
    screen_img = Image.new("RGB", (200, 120), color=(240, 240, 240))
    draw = ImageDraw.Draw(screen_img)
    draw.rectangle([40, 30, 89, 59], fill=(37, 99, 235))
    screen_path = tmp_path / "screen.png"
    screen_img.save(screen_path)

    tpl_img = Image.new("RGB", (50, 30), color=(37, 99, 235))
    tpl_path = tmp_path / "blue_btn.png"
    tpl_img.save(tpl_path)

    nb = ScreenConditionExt.check_screen_condition(image_path=str(screen_path), condition_type="non_black", threshold=0.9)
    assert nb["matched"] is True

    br = ScreenConditionExt.check_screen_condition(image_path=str(screen_path), condition_type="brightness_above", threshold=0.5)
    assert br["matched"] is True

    tp = ScreenConditionExt.check_screen_condition(
        image_path=str(screen_path),
        condition_type="template_present",
        template_path=str(tpl_path),
        threshold=0.95,
    )
    assert tp["matched"] is True and tp["score"] >= 0.99

    col = ScreenConditionExt.assert_region_color(
        image_path=str(screen_path),
        target_rgb=[37, 99, 235],
        region=[42, 32, 40, 20],
        tolerance=5,
    )
    assert col["matched"] is True

    # Compliant screen keep-alive & lock-state detection
    lock = ScreenKeepAliveExt.detect_screen_lock_state()
    assert isinstance(lock["locked"], bool)
    try:
        en = ScreenKeepAliveExt.enable_screen_keep_alive(keep_display=True)
        assert en["active"] is True
    finally:
        dis = ScreenKeepAliveExt.disable_screen_keep_alive()
        assert dis["active"] is False and dis["restored"] is True


def test_phase24_local_api_and_mcp_tools(tmp_path: Path):
    from astronverse.local_mcp.catalog import AtomicCatalogBuilder
    from astronverse.local_mcp.server import LocalMCPServer
    from astronverse.runner.api import create_standalone_app
    from fastapi.testclient import TestClient

    catalog = AtomicCatalogBuilder(COMPONENTS_DIR).build()
    assert catalog.total_count >= 1665

    app = create_standalone_app(workspace_dir=tmp_path / "ws", catalog=catalog, api_token="p24-tok")
    client = TestClient(app)
    hdrs = {"x-astron-token": "p24-tok"}

    # Knowledge base routes
    assert (
        client.post(
            "/local-api/v1/knowledge/ops",
            headers=hdrs,
            json={"action": "index_text", "title": "合同模板", "text": "甲方需在签署后 15 个工作日内完成付款。"},
        ).status_code
        == 200
    )
    kb_res = client.post("/local-api/v1/knowledge/ops", headers=hdrs, json={"action": "search", "query": "15 个工作日付款"})
    assert kb_res.status_code == 200 and kb_res.json()["count"] >= 1

    # Turn ledger routes
    t_start = client.post("/local-api/v1/agent/turns", headers=hdrs, json={"action": "start", "session_id": "api-s1", "prompt": "测试"})
    assert t_start.status_code == 200
    tid = t_start.json()["turn_id"]
    assert client.post("/local-api/v1/agent/turns", headers=hdrs, json={"action": "finish", "turn_id": tid}).status_code == 200

    # File watch poll route
    wdir = tmp_path / "watch_api"
    wdir.mkdir()
    (wdir / "a.txt").write_text("hello", encoding="utf-8")
    fw = client.post("/local-api/v1/triggers/files/poll", headers=hdrs, json={"watch_dir": str(wdir), "emit_initial": True})
    assert fw.status_code == 200 and fw.json()["event_count"] == 1

    # Screen condition & keep-alive routes
    img_p = tmp_path / "white.png"
    Image.new("RGB", (60, 40), color=(255, 255, 255)).save(img_p)
    sc = client.post("/local-api/v1/vision/screen-condition", headers=hdrs, json={"image_path": str(img_p), "condition_type": "non_black"})
    assert sc.status_code == 200 and sc.json()["matched"] is True

    ka = client.post("/local-api/v1/system/keepalive", headers=hdrs, json={"action": "lock_state"})
    assert ka.status_code == 200 and "locked" in ka.json()

    # MCP tools
    mcp = LocalMCPServer(catalog=catalog, experience_db=tmp_path / "ws" / "experience.sqlite3")
    tools = {t["name"] for t in mcp.handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]}
    for expected in ("astron_knowledge_search", "astron_turn_ledger", "astron_screen_condition", "astron_screen_keepalive"):
        assert expected in tools

    assert mcp.call_tool("astron_knowledge_search", {"action": "list"})["isError"] is False
    assert mcp.call_tool("astron_turn_ledger", {"action": "list"})["isError"] is False
    assert mcp.call_tool("astron_screen_condition", {"image_path": str(img_p), "condition_type": "non_black"})["structuredContent"]["matched"] is True
    assert mcp.call_tool("astron_screen_keepalive", {"action": "lock_state"})["isError"] is False
