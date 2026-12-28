"""Phase 7 finale unit tests: element healing, resource mutex, must_run catch-up, workflow_call, thinking log, custom instructions, session permissions & history compaction."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from astronverse.browser.element_healer import ElementHealer
from astronverse.local_mcp.agent_governance import (
    SessionPermissionManager,
    compact_conversation_history,
    create_custom_python_instruction,
    list_custom_python_instructions,
)
from astronverse.local_mcp.catalog import AtomicCatalogBuilder
from astronverse.local_mcp.server import LocalMCPServer
from astronverse.runner.api import create_standalone_app
from astronverse.runner.orchestration_ops import (
    MissedScheduleCatchupEngine,
    ResourceMutexManager,
    SubWorkflowCaller,
    ThinkingLogStream,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPONENTS_DIR = REPO_ROOT / "engine" / "components"


def test_element_fingerprint_and_self_healing():
    fp = ElementHealer.make_element_fingerprint(
        element_info={
            "tag": "button",
            "id": "btn-submit-order",
            "name": "submitOrder",
            "role": "button",
            "aria_label": "提交采购订单",
            "text": "提交订单",
            "classes": "btn btn-primary css-9f8e7d6",
            "neighbor_text": "订单总额",
            "bbox": [500, 420, 120, 38],
        }
    )
    assert len(fp["signature"]) == 24
    # Volatile css-in-js hash must be stripped
    assert "css-9f8e7d6" not in fp["classes"]

    healed = ElementHealer.heal_element_selector(
        fingerprint=fp,
        candidates=[
            {"tag": "button", "id": "btn-cancel", "text": "取消", "css_selector": "#btn-cancel", "bbox": [300, 420, 90, 38]},
            {
                "tag": "button",
                "id": "btn-submit-order-v2",
                "name": "submitOrder",
                "role": "button",
                "aria_label": "提交采购订单",
                "text": "提交订单",
                "classes": "btn btn-primary upgraded",
                "neighbor_text": "订单总额",
                "css_selector": "#btn-submit-order-v2",
                "bbox": [512, 425, 124, 38],
            },
        ],
        min_score=0.65,
    )
    assert healed["healed"] is True
    assert healed["healed_selector"] == "#btn-submit-order-v2"
    assert healed["best_score"] >= 0.8


def test_resource_mutex_must_run_workflow_call_and_thinking_stream(tmp_path):
    # 1. Resource Mutex Lock + Contention + TTL Auto-Recovery
    locks = ResourceMutexManager(tmp_path / "locks.sqlite3")
    a1 = locks.acquire("excel::daily.xlsx", owner_id="flow_A", ttl_seconds=10.0, now=1000.0)
    assert a1["acquired"] is True
    a2 = locks.acquire("excel::daily.xlsx", owner_id="flow_B", ttl_seconds=10.0, now=1005.0)
    assert a2["acquired"] is False and a2["code"] == "resource_busy" and a2["holder"] == "flow_A"
    # After TTL expiry, flow_B automatically acquires lock (anti-deadlock)
    a3 = locks.acquire("excel::daily.xlsx", owner_id="flow_B", ttl_seconds=10.0, now=1015.0)
    assert a3["acquired"] is True
    assert locks.unlock("excel::daily.xlsx", owner_id="flow_A")["unlocked"] is False
    assert locks.unlock("excel::daily.xlsx", owner_id="flow_B")["unlocked"] is True

    # 2. must_run Missed-Schedule Catch-Up
    sched = MissedScheduleCatchupEngine(tmp_path / "sched.sqlite3")
    sched.upsert_schedule("s_catchup", "finance_flow", next_due_at=1000.0, interval_minutes=60, must_run=True, catchup_window_minutes=180)
    sched.upsert_schedule("s_too_old", "old_flow", next_due_at=1000.0, interval_minutes=60, must_run=True, catchup_window_minutes=30)
    sched.upsert_schedule("s_skip", "optional_flow", next_due_at=1000.0, interval_minutes=60, must_run=False, catchup_window_minutes=180)
    ev = sched.evaluate_missed_runs(now=5000.0, mark_dispatched=True)  # 66.7 min overdue
    assert ev["catchup_count"] == 1
    assert ev["catchup_tasks"][0]["schedule_id"] == "s_catchup"
    assert ev["skipped_count"] == 2
    # Second evaluation at same timestamp must not re-fire already advanced schedule
    assert sched.evaluate_missed_runs(now=5000.0)["catchup_count"] == 0

    # 3. Cross-flow workflow_call with cycle detection & return param filtering
    caller = SubWorkflowCaller(
        executor_fn=lambda fid, params: {"flow": fid, "sum": params.get("a", 0) + params.get("b", 0), "secret": "hidden"},
        max_depth=3,
    )
    res = caller.call("calc_subflow", init_params={"a": 10, "b": 32}, return_params=["sum"])
    assert res["outputs"] == {"sum": 42}
    with pytest.raises(ValueError, match="Circular"):
        caller.call("flow_a", call_stack=["flow_a", "flow_b"])
    with pytest.raises(ValueError, match="Max sub-workflow"):
        caller.call("flow_d", call_stack=["flow_a", "flow_b", "flow_c"])

    # 4. ThinkingLogStream decoupled structured feed
    stream = ThinkingLogStream()
    e1 = stream.push("exec_1", "locate", "定位财务导出按钮", progress_pct=35)
    e2 = stream.push("exec_1", "export", "下载本月发票表", progress_pct=70)
    assert e1["seq"] == 1 and e2["seq"] == 2
    delta = stream.read("exec_1", since_seq=1)
    assert delta["count"] == 1 and delta["events"][0]["stage"] == "export"


def test_custom_instruction_governance_permissions_and_history_compact(tmp_path):
    # 1. Custom Python instruction scaffold + AST safety guard
    created = create_custom_python_instruction(
        workspace_dir=tmp_path,
        name="clean_tax_id",
        title="清洗税号",
        description="去除税号中的空格并转大写",
        params=[{"name": "tax_id", "type": "Str", "required": True}],
        body_code='return str(tax_id).strip().replace(" ", "").upper()',
    )
    assert created["ok"] is True
    assert Path(created["instruction"]["file_path"]).is_file()
    assert len(list_custom_python_instructions(tmp_path)) == 1

    with pytest.raises(ValueError, match="AST safety"):
        create_custom_python_instruction(
            workspace_dir=tmp_path,
            name="bad_exec",
            title="危险指令",
            description="blocked",
            params=[],
            body_code='import subprocess\nsubprocess.run(["whoami"])',
        )

    # 2. Session-scoped permission approval flow
    pm = SessionPermissionManager()
    req1 = pm.request_permission("sess_1", "astron_local_run", action="execute", risk_level="high", path_or_scope="erp")
    assert req1["status"] == "pending"
    dec = pm.decide(req1["permission_id"], "allow_session")
    assert dec["status"] == "approved"
    # Same tool+action+scope in same session is now auto-whitelisted!
    req2 = pm.request_permission("sess_1", "astron_local_run", action="execute", risk_level="high", path_or_scope="erp")
    assert req2["status"] == "approved" and req2["reason"] == "session_whitelist"
    # Auto-approve session toggle
    pm.set_auto_approve("sess_2", True)
    req3 = pm.request_permission("sess_2", "delete_all", action="delete", risk_level="critical")
    assert req3["status"] == "approved" and req3["reason"] == "auto_approve"

    # 3. Conversation history compactor preserves flow_ids, variables & errors
    msgs = [
        {"role": "user", "content": "请修复 invoice_flow 里的 {{order_rows}} 报错"},
        {"role": "assistant", "content": "Error: Timeout waiting for #submit-btn"},
        {"role": "user", "content": "把超时改成 30 秒"},
        {"role": "assistant", "content": "已更新参数"},
        {"role": "user", "content": "重新运行一下"},
    ]
    comp = compact_conversation_history(msgs, keep_recent=2)
    assert comp["compacted"] is True
    assert comp["result_count"] == 3  # 1 system digest + 2 recent turns
    assert "invoice_flow" in comp["preserved_facts"]["flow_ids"]
    assert "order_rows" in comp["preserved_facts"]["variables"]
    assert len(comp["preserved_facts"]["errors"]) >= 1


def test_phase7_mcp_tools_and_rest_api_routes(tmp_path):
    catalog = AtomicCatalogBuilder(COMPONENTS_DIR).build()
    server = LocalMCPServer(catalog=catalog, experience_db=tmp_path / "exp.sqlite3")
    tools = server.handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
    assert len(tools) >= 55

    assert not server.call_tool("astron_element_heal", {"element_info": {"tag": "a", "text": "登录"}})["isError"]
    assert not server.call_tool(
        "astron_custom_instruction_create",
        {
            "workspace_dir": str(tmp_path),
            "name": "fmt_rmb",
            "title": "格式化人民币",
            "description": "格式化金额",
            "params": [{"name": "val", "type": "Float"}],
            "body_code": 'return f"¥{float(val):.2f}"',
        },
    )["isError"]
    assert not server.call_tool(
        "astron_history_compact",
        {"messages": [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}], "keep_recent": 1},
    )["isError"]
    assert not server.call_tool("astron_resource_lock", {"action": "list"})["isError"]

    # FastAPI end-to-end verification of all 14 new endpoints
    app = create_standalone_app(tmp_path / "ws", components_dir=COMPONENTS_DIR)
    client = TestClient(app)

    assert client.post("/local-api/v1/locks/acquire", json={"resource_key": "k1", "owner_id": "o1"}).json()["acquired"] is True
    assert client.get("/local-api/v1/locks/list").json()["count"] == 1
    assert client.post("/local-api/v1/locks/unlock", json={"resource_key": "k1", "owner_id": "o1"}).json()["unlocked"] is True

    assert client.post("/local-api/v1/schedules/must-run/upsert", json={"schedule_id": "s1", "flow_id": "f1", "next_due_at": 100.0}).json()["ok"] is True
    assert client.post("/local-api/v1/schedules/must-run/evaluate", json={"now": 200.0}).json()["catchup_count"] == 1

    assert client.post("/local-api/v1/workflows/call", json={"flow_id": "sub1", "dry_run": True}).json()["ok"] is True
    assert client.post("/local-api/v1/executions/thinking/push", json={"execution_id": "e1", "stage": "s", "message": "m"}).json()["ok"] is True
    assert client.post("/local-api/v1/executions/thinking/read", json={"execution_id": "e1"}).json()["count"] == 1

    assert client.post(
        "/local-api/v1/custom-instructions/create",
        json={"name": "upper_str", "title": "转大写", "description": "d", "params": [{"name": "s", "type": "Str"}], "body_code": "return str(s).upper()"},
    ).json()["ok"] is True
    assert client.get("/local-api/v1/custom-instructions/list").json()["count"] == 1

    pr = client.post("/local-api/v1/agent/permission/request", json={"session_id": "s1", "tool_name": "t1"}).json()
    assert pr["status"] == "pending"
    assert client.post("/local-api/v1/agent/permission/decide", json={"permission_id": pr["permission_id"], "decision": "allow_once"}).json()["status"] == "approved"
    assert client.post("/local-api/v1/agent/history/compact", json={"messages": [{"role": "user", "content": "hi"}], "keep_recent": 1}).json()["ok"] is True
    assert client.post("/local-api/v1/elements/heal", json={"element_info": {"tag": "input", "name": "q"}}).json()["ok"] is True
