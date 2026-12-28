"""Phase 28 end-to-end tests: real runtime lifecycle wiring, security middleware, dynamic MCP tools,
background daemon scheduler, CDP browser batch/shadow/takeover wiring, and P2 honest behaviors.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from astronverse.ai.document_image_ext import ImageAiExt
from astronverse.browser.ai_judgment_assoc_ext import AiJudgmentAssocExt
from astronverse.browser.browser_batch_ext import UnifiedBrowserBatchExt
from astronverse.browser.browser_takeover_ext import BrowserTakeoverExt
from astronverse.browser.core.cdp_backend import _DEFAULT_MANAGER
from astronverse.browser.enterprise_web_ext import EnterpriseWebExt
from astronverse.local_mcp.catalog import AtomicCatalog
from astronverse.local_mcp.server import LocalMCPServer
from astronverse.runner.api import create_standalone_app
from astronverse.runner.error_translator import StatusBannerState
from astronverse.runner.integration_hub import DynamicMcpFlowRegistry
from astronverse.runner.runtime import LocalExecutionManager, LocalFlowRepository
from astronverse.runner.work_scope import DaemonLauncherState, HttpScope, WorkScope
from astronverse.window import msaa_drop_ext


def test_runtime_lifecycle_hooks_pause_turn_ledger_banner_and_diagnostics(tmp_path: Path) -> None:
    repo = LocalFlowRepository(tmp_path / "flows")
    repo.import_python_flow(
        flow_id="demo_ok",
        name="Demo OK",
        source_code=(
            "def run_flow(init_params, step_hook):\n"
            "    step_hook('s1', 'Math.add')\n"
            "    step_hook('s2', 'Math.mul')\n"
            "    return {'sum': int(init_params.get('a', 1)) + int(init_params.get('b', 2))}\n"
        ),
    )
    repo.import_python_flow(
        flow_id="demo_fail",
        name="Demo Fail",
        source_code=(
            "def run_flow(init_params, step_hook):\n"
            "    step_hook('s1', 'File.read')\n"
            "    raise FileNotFoundError('/missing/report.xlsx')\n"
        ),
    )
    repo.import_python_flow(
        flow_id="demo_pause",
        name="Demo Pause",
        source_code=(
            "import time\n"
            "def run_flow(init_params, step_hook):\n"
            "    step_hook('s1', 'Step.one')\n"
            "    time.sleep(0.05)\n"
            "    step_hook('s2', 'Step.two')\n"
            "    return {'done': True}\n"
        ),
    )

    mgr = LocalExecutionManager(repo=repo, catalog=AtomicCatalog([]), log_dir=tmp_path / "logs")

    # 1. Successful execution populates TurnLedger + StatusBanner + cleans up StuckWatchdog
    rec_ok = mgr.start("demo_ok", init_params={"a": 10, "b": 20}, wait=True)
    assert rec_ok.state.value == "succeeded"
    assert rec_ok.result == {"sum": 30}
    assert rec_ok.turn_id.startswith("turn_")

    turn = mgr.turn_ledger.get_turn(rec_ok.turn_id)
    assert turn["status"] == "completed"
    assert len(turn["timeline"]) == 2
    assert StatusBannerState.get()["level"] == "success"
    assert mgr.stuck_watchdog.status()["tracked"] == []

    # 2. Failed execution populates friendly_error + RuntimeDiagnosticsEngine + failed TurnLedger
    rec_fail = mgr.start("demo_fail", wait=True)
    assert rec_fail.state.value == "failed"
    assert rec_fail.friendly_error is not None
    assert rec_fail.friendly_error["matched"] is True
    diag_records = mgr.diagnostics_engine.list_records(limit=10)
    assert any(r["execution_id"] == rec_fail.execution_id for r in diag_records)
    fail_turn = mgr.turn_ledger.get_turn(rec_fail.turn_id)
    assert fail_turn["status"] == "failed"
    assert fail_turn["error"]["error_code"] == "E_NOT_FOUND"

    # 3. Cooperative ExecutionPauseController genuinely pauses & resumes running flow
    rec_p = mgr.start("demo_pause", wait=False)
    mgr.pause_controller.pause(rec_p.execution_id, reason="unit_test_pause")
    time.sleep(0.12)
    assert mgr.pause_controller.is_paused(rec_p.execution_id) is True
    mgr.pause_controller.resume(rec_p.execution_id)
    deadline = time.time() + 3.0
    while time.time() < deadline and mgr.get_status(rec_p.execution_id).state.value != "succeeded":
        time.sleep(0.02)
    assert mgr.get_status(rec_p.execution_id).state.value == "succeeded"


def test_api_key_middleware_background_daemon_and_dynamic_mcp_tools(tmp_path: Path) -> None:
    app = create_standalone_app(
        workspace_dir=tmp_path,
        catalog=AtomicCatalog([]),
        enable_background_daemon=True,
        daemon_poll_interval=0.2,
    )
    with TestClient(app) as client:
        # 1. Background daemon runs in FastAPI lifespan
        time.sleep(0.25)
        st = client.get("/local-api/v1/daemon/scheduler/status").json()
        assert st["ok"] is True
        assert st["running"] is True
        assert st["ticks"] >= 1

        # 2. API key middleware blocks invalid Bearer astk_* and accepts valid created key
        r_bad = client.post(
            "/local-api/v1/flows/list",
            headers={"Authorization": "Bearer astk_invalid_fake_token"},
        )
        assert r_bad.status_code == 401

        created = client.post(
            "/local-api/v1/integrations/api-keys/create",
            json={"name": "ci_key", "scopes": ["flows:read", "flows:run"]},
        ).json()
        raw_token = created["api_key"]
        r_ok = client.post(
            "/local-api/v1/flows/list",
            headers={"Authorization": f"Bearer {raw_token}"},
        )
        assert r_ok.status_code == 200

        # 3. Import a Python flow, register as dynamic MCP tool, list & call it via /mcp
        client.post(
            "/local-api/v1/flows/import",
            json={
                "flow_id": "calc_double",
                "name": "Double",
                "source_code": (
                    "def run_flow(init_params, step_hook):\n"
                    "    step_hook('s1', 'Math.double')\n"
                    "    return {'doubled': int(init_params.get('n', 0)) * 2}\n"
                ),
            },
        )
        reg = client.post(
            "/local-api/v1/integrations/mcp-flows/register",
            json={
                "flow_id": "calc_double",
                "tool_name": "astron_flow_calc_double",
                "description": "Double an integer",
            },
        ).json()
        assert reg["ok"] is True

        tools_resp = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        ).json()
        tool_names = [t["name"] for t in tools_resp["result"]["tools"]]
        assert "astron_flow_calc_double" in tool_names

        call_resp = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "astron_flow_calc_double", "arguments": {"n": 21}},
            },
        ).json()
        assert call_resp["result"]["isError"] is False
        assert call_resp["result"]["structuredContent"]["execution"]["result"]["doubled"] == 42


def test_mcp_server_enforces_hard_deny_work_scope_and_http_scope(tmp_path: Path) -> None:
    allowed_dir = tmp_path / "safe"
    allowed_dir.mkdir()
    srv = LocalMCPServer(
        catalog=AtomicCatalog([]),
        work_scope=WorkScope([allowed_dir]),
        http_scope=HttpScope(allowed_domains=["example.com"]),
    )
    # HardDenyGuard blocks dangerous shell command
    r_cmd = srv.call_tool("astron_catalog_search", {"command": "rm -rf /"})
    assert r_cmd["isError"] is True
    assert "AgentHardDenyGuard" in r_cmd["structuredContent"]["error"]

    # WorkScope blocks path outside allowed root
    r_path = srv.call_tool("astron_pdf_redact", {"pdf_path": "/etc/passwd"})
    assert r_path["isError"] is True
    assert "WorkScope" in r_path["structuredContent"]["error"]

    # HttpScope blocks loopback/SSRF URL
    r_url = srv.call_tool("astron_catalog_search", {"url": "http://127.0.0.1:8080/admin"})
    assert r_url["isError"] is True
    assert "HttpScope" in r_url["structuredContent"]["error"]


def test_cdp_live_wiring_for_batch_shadow_takeover_and_assoc(tmp_path: Path) -> None:
    events: list[tuple[str, str]] = []

    class _FakeLocator:
        def __init__(self, sel: str) -> None:
            self.sel = sel

        @property
        def first(self):
            return self

        def click(self) -> None:
            events.append(("click", self.sel))

        def fill(self, val: str) -> None:
            events.append(("fill", f"{self.sel}={val}"))

        def inner_text(self) -> str:
            return "Order #8848"

        def count(self) -> int:
            return 1

    class _FakePage:
        url = "https://erp.example.com"

        def title(self) -> str:
            return "ERP"

        def goto(self, url: str, wait_until: str = "domcontentloaded") -> None:
            self.url = url
            events.append(("goto", url))

        def locator(self, sel: str) -> _FakeLocator:
            return _FakeLocator(sel)

        def content(self) -> str:
            return "<html>Order #8848</html>"

        def bring_to_front(self) -> None:
            events.append(("bring_to_front", ""))

        def evaluate(self, js: str):
            events.append(("eval", js[:32]))
            return {"found": True, "tag": "BUTTON"}

    fake_sid = "cdp_live_test_session"
    fake_sess = SimpleNamespace(session_id=fake_sid, page=_FakePage())
    _DEFAULT_MANAGER._sessions[fake_sid] = fake_sess  # type: ignore[assignment]
    try:
        # 1. UnifiedBrowserBatchExt executes directly on live CDP session without custom driver
        plan = [
            {"action": "navigate", "url": "https://erp.example.com/orders"},
            {"action": "fill", "selector": "#q", "value": "8848"},
            {"action": "click", "selector": "#search"},
            {"action": "extract_text", "selector": ".order-title", "save_as": "title"},
        ]
        res = UnifiedBrowserBatchExt.execute_browser_batch(backend="builtin", steps=plan, session_id=fake_sid)
        assert res["ok"] is True
        assert res["extracted"]["title"] == "Order #8848"

        # 2. EnterpriseWebExt executes live Shadow DOM piercing JS with TabEntrancyGuard
        sh = EnterpriseWebExt.execute_shadow_piercing_action(
            session_id=fake_sid,
            selector_chain="my-app >>> button.save",
            action="click",
        )
        assert sh["ok"] is True and sh["live"] is True and sh["result"]["found"] is True

        # 3. BrowserTakeoverExt injects and clears live page overlay + syncs StatusBanner
        tk = BrowserTakeoverExt.request_human_takeover(session_id=fake_sid, reason="请扫码登录")
        assert tk["browser_overlay_injected"] is True
        rs = BrowserTakeoverExt.resume_agent_control(session_id=fake_sid, note="ok")
        assert rs["browser_overlay_cleared"] is True

        # 4. AiJudgmentAssocExt live XPath probe & honest rule mode label
        assoc = AiJudgmentAssocExt.get_associated_elements(anchor_text="订单号", session_id=fake_sid)
        assert assoc["live_probe"]["live"] is True and assoc["live_probe"]["matched_count"] == 1
        jd = AiJudgmentAssocExt.intelligent_judgment(condition="包含 Order", page_text="Order #8848", use_llm=False)
        assert jd["mode"] == "deterministic_rule" and jd["decision"] is True
    finally:
        _DEFAULT_MANAGER._sessions.pop(fake_sid, None)


def test_p2_honesty_image_msaa_and_daemon_launcher(tmp_path: Path) -> None:
    # ImageAiExt refuses silent fake PNG without API key
    with pytest.raises(RuntimeError, match="API key"):
        ImageAiExt.generate_image(prompt="logo", output_path=str(tmp_path / "a.png"))

    # WinLegacyExt exposes genuine oleacc.dll IAccessible helper
    assert callable(msaa_drop_ext._query_oleacc_iaccessible_tree)

    # DaemonLauncherState exposes real start_daemon subprocess launcher
    assert callable(DaemonLauncherState(tmp_path).start_daemon)
