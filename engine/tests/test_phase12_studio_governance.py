"""Phase 12 ShadowBot ultimate governance & AI finale tests:
- RuntimeDiagnosticsEngine (error variable snapshot + DataTrim redaction + root-cause classification + fix diff)
- FlowVersionStore (semantic local snapshots + node-level structural diff + rollback)
- DiskCacheGovernance (retention scan dry_run & safe cleanup)
- Global Flow Search, Symbol Reference Finder & Orphan Resource Cleaner
- AiJudgmentAssocExt (natural-language condition judgment & relative-anchor associated element locator)
- Local MCP (68 unique tools) & 10 new FastAPI REST routes end-to-end
"""

from __future__ import annotations

import os
import time
from pathlib import Path

from fastapi.testclient import TestClient

from astronverse.browser.ai_judgment_assoc_ext import AiJudgmentAssocExt
from astronverse.local_mcp.catalog import AtomicCatalogBuilder
from astronverse.local_mcp.flow_inspector import (
    find_orphan_resources,
    find_references,
    search_flow_blocks,
)
from astronverse.local_mcp.server import LocalMCPServer
from astronverse.runner.api import create_standalone_app
from astronverse.runner.studio_governance import (
    DiskCacheGovernance,
    FlowVersionStore,
    RuntimeDiagnosticsEngine,
)


def test_runtime_diagnostics_snapshot_and_root_cause(tmp_path: Path) -> None:
    eng = RuntimeDiagnosticsEngine(tmp_path / "diag.sqlite3")
    rec = eng.capture_error_snapshot(
        execution_id="ex1",
        flow_id="invoice_flow",
        step_id="s_submit",
        error_message="ModuleNotFoundError: No module named 'lxml'",
        variables={"api_token": "sk-topsecret", "rows": list(range(100))},
    )
    assert rec["ok"] is True
    assert rec["category"] == "missing_package"
    assert rec["diagnosis"]["extracted_hint"] == "lxml"
    assert rec["variables_snapshot"]["api_token"] == "***REDACTED***"
    assert rec["redacted_secrets"] == 1

    rec2 = eng.capture_error_snapshot(
        execution_id="ex2",
        flow_id="shop_flow",
        step_id="s_click",
        error_message="ElementNotFound: button.buy-now",
        variables={"sku": "A01"},
    )
    assert rec2["category"] == "element_not_found"

    listed = eng.list_records(limit=10)
    assert len(listed) == 2
    assert eng.mark_resolved(rec["record_id"], "installed lxml")["resolved"] is True


def test_flow_version_snapshot_diff_rollback_and_cache_clean(tmp_path: Path) -> None:
    vs = FlowVersionStore(tmp_path / "versions.sqlite3")
    spec_v1 = {
        "variables": {"env": "prod", "old_flag": True},
        "steps": [
            {"id": "s1", "atomic": "DataBookExt.create_sheet", "inputs": {"sheet_name": "Orders"}},
            {"id": "s2", "atomic": "DataBookExt.append_row", "inputs": {"values": ["a"]}},
        ],
    }
    spec_v2 = {
        "variables": {"env": "staging", "new_flag": 1},
        "steps": [
            {"id": "s1", "atomic": "DataBookExt.create_sheet", "inputs": {"sheet_name": "OrdersV2"}},
            {"id": "s3", "atomic": "EmailEnterpriseExt.ews_send_email", "inputs": {"subject": "OK"}},
        ],
    }
    p1 = vs.publish_snapshot("f_erp", spec_v1, changelog="init")
    p2 = vs.publish_snapshot("f_erp", spec_v2, changelog="switch to EWS")
    assert p1["version"] == "1.0.0" and p2["version"] == "1.0.1"

    diff = vs.diff_versions("f_erp", "1.0.0", "1.0.1")
    assert diff["summary"] == {"added_steps": 1, "removed_steps": 1, "modified_steps": 1}
    assert diff["variable_changes"]["added"] == ["new_flag"]
    assert diff["variable_changes"]["removed"] == ["old_flag"]
    assert diff["variable_changes"]["modified"] == ["env"]

    rb = vs.rollback_version("f_erp", "1.0.0")
    assert rb["version"] == "1.0.2"
    assert rb["spec"]["variables"]["env"] == "prod"

    # Disk cache scan & safe retention clean
    ws = tmp_path / "ws_cache"
    (ws / "video_replays").mkdir(parents=True)
    old_gif = ws / "video_replays" / "old.gif"
    new_gif = ws / "video_replays" / "new.gif"
    old_gif.write_bytes(b"0" * 4096)
    new_gif.write_bytes(b"1" * 2048)
    now = time.time()
    os.utime(old_gif, (now - 15 * 86400, now - 15 * 86400))

    dry = DiskCacheGovernance.scan_and_clean(ws, keep_days=7, dry_run=True, now=now)
    assert dry["ok"] is True and dry["deleted_files"] == 0 and old_gif.exists()
    cleaned = DiskCacheGovernance.scan_and_clean(ws, keep_days=7, dry_run=False, now=now)
    assert cleaned["deleted_files"] == 1
    assert not old_gif.exists() and new_gif.exists()


def test_global_flow_search_references_and_orphans() -> None:
    flow_a = {
        "variables": {"order_no": "ORD-1", "dead_var": "unused"},
        "selectors": {"btn_submit": "//button[@id='ok']", "btn_orphan": "//button[@id='old']"},
        "steps": [
            {"id": "s1", "atomic": "Browser.click", "inputs": {"selector": "btn_submit", "note": "{{order_no}}"}, "outputs": ["result_ok"]},
        ],
    }
    search = search_flow_blocks({"flow_a": flow_a}, query="btn_submit")
    assert search["hit_count"] == 1 and search["hits"][0]["step_id"] == "s1"

    refs = find_references(flow_a, "order_no")
    assert refs["reference_count"] == 2  # declaration + step_input

    orph = find_orphan_resources(flow_a, clean=True)
    assert orph["orphan_variables"] == ["dead_var"]
    assert orph["orphan_selectors"] == ["btn_orphan"]
    assert "dead_var" not in orph["cleaned_spec"]["variables"]
    assert "btn_orphan" not in orph["cleaned_spec"]["selectors"]


def test_ai_intelligent_judgment_and_associated_elements() -> None:
    j_num = AiJudgmentAssocExt.intelligent_judgment(
        condition="发票金额大于 10000",
        data_context={"invoice_amount": 15800.0},
    )
    assert j_num["decision"] is True and j_num["confidence"] >= 0.9

    j_neg = AiJudgmentAssocExt.intelligent_judgment(
        condition="页面是否登录成功",
        page_text="提示：当前会话登录已失效，请重新登录",
        negative_keywords=["登录已失效", "请重新登录"],
    )
    assert j_neg["decision"] is False

    j_pos = AiJudgmentAssocExt.intelligent_judgment(
        condition="判断页面是否包含'支付成功'",
        page_text="订单 ORD-88 支付成功，感谢惠顾",
    )
    assert j_pos["decision"] is True

    assoc = AiJudgmentAssocExt.get_associated_elements(
        anchor_text="订单金额",
        relation="right",
        target_tag="input",
        index=1,
    )
    assert assoc["ok"] is True
    assert "following::input" in assoc["target_xpath"]
    assert "订单金额" in assoc["anchor_xpath"]


def test_phase12_mcp_tools_and_rest_api_end_to_end(tmp_path: Path) -> None:
    components_dir = Path(__file__).resolve().parents[1] / "components"
    catalog = AtomicCatalogBuilder(components_dir).build()
    assert catalog.get("AiJudgmentAssocExt.intelligent_judgment") is not None
    assert catalog.get("AiJudgmentAssocExt.get_associated_elements") is not None

    mcp = LocalMCPServer(catalog=catalog, experience_db=tmp_path / "exp.sqlite3")
    tools_list = mcp.handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
    tool_names = {t["name"] for t in tools_list}
    assert len(tool_names) == len(tools_list)  # zero duplicate MCP tools
    assert len(tool_names) >= 68
    assert {
        "astron_error_diagnose",
        "astron_flow_search_refs",
        "astron_flow_version_diff",
        "astron_cache_clean",
    }.issubset(tool_names)

    cache_r = mcp.call_tool("astron_cache_clean", {"workspace_root": str(tmp_path), "dry_run": True})["structuredContent"]
    assert cache_r["ok"] is True

    # Verify all 10 new FastAPI REST routes
    app = create_standalone_app(tmp_path / "ws", components_dir=components_dir, catalog=catalog)
    client = TestClient(app)

    c_r = client.post(
        "/local-api/v1/diagnostics/capture",
        json={"execution_id": "e1", "flow_id": "f1", "step_id": "s1", "error_message": "401 Unauthorized", "variables": {"token": "abc"}},
    )
    assert c_r.status_code == 200 and c_r.json()["category"] == "auth_expired"
    rid = c_r.json()["record_id"]
    assert client.get("/local-api/v1/diagnostics/list").json()["count"] == 1
    assert client.post("/local-api/v1/diagnostics/resolve", json={"record_id": rid}).json()["resolved"] is True

    f_spec = {"variables": {"k": 1, "unused": 2}, "steps": [{"id": "s1", "atomic": "X.y", "inputs": {"a": "{{k}}"}}]}
    assert client.post("/local-api/v1/flow-tools/search", json={"flow_spec": f_spec, "query": "X.y"}).json()["hit_count"] == 1
    assert client.post("/local-api/v1/flow-tools/references", json={"flow_spec": f_spec, "symbol_name": "k"}).json()["reference_count"] == 2
    assert client.post("/local-api/v1/flow-tools/orphans", json={"flow_spec": f_spec}).json()["orphan_variables"] == ["unused"]

    assert client.post("/local-api/v1/versions/publish", json={"flow_id": "f1", "flow_spec": f_spec}).json()["version"] == "1.0.0"
    assert client.post("/local-api/v1/versions/publish", json={"flow_id": "f1", "flow_spec": {"steps": []}}).json()["version"] == "1.0.1"
    assert client.get("/local-api/v1/versions/list?flow_id=f1").json()["count"] == 2
    assert client.post("/local-api/v1/versions/diff", json={"flow_id": "f1", "from_version": "1.0.0", "to_version": "1.0.1"}).json()["summary"]["removed_steps"] == 1

    assert client.post("/local-api/v1/system/cache/clean", json={"keep_days": 7, "dry_run": True}).json()["ok"] is True

    # Verify package.sigstore signing, tamper detection, .astron roundtrip, and 4 built-in SKILL.md sync
    from astronverse.runner.packager import (
        export_share_archive,
        generate_package_sigstore,
        import_share_archive,
        verify_package_sigstore,
    )
    from astronverse.runner.skills_manager import SkillsManager

    pkg_dir = tmp_path / "sample_flow"
    pkg_dir.mkdir()
    (pkg_dir / "main.py").write_text("print('ok')\n", encoding="utf-8")
    (pkg_dir / "flow.json").write_text('{"steps":[]}', encoding="utf-8")

    sig = generate_package_sigstore(pkg_dir, signing_key="team-secret")
    assert sig["ok"] is True and sig["file_count"] == 2
    assert verify_package_sigstore(pkg_dir, signing_key="team-secret")["verified"] is True
    assert verify_package_sigstore(pkg_dir, signing_key="wrong-key")["reason"] == "hmac_mismatch"

    # REST endpoint check
    r_sig = client.post("/local-api/v1/flows/share/verify-sigstore", json={"package_dir": str(pkg_dir), "signing_key": "team-secret"})
    assert r_sig.status_code == 200 and r_sig.json()["verified"] is True

    # Tamper detection
    (pkg_dir / "main.py").write_text("print('tampered')\n", encoding="utf-8")
    tampered_res = verify_package_sigstore(pkg_dir, signing_key="team-secret")
    assert tampered_res["verified"] is False and "main.py" in tampered_res["tampered"]

    # Export .astron archive embeds package.sigstore.json & verifies after import
    arc = tmp_path / "out.astron"
    exp_info = export_share_archive(pkg_dir, arc, signing_key="k2")
    assert "package.sigstore.json" in exp_info["files"]
    unpacked = tmp_path / "unpacked"
    import_share_archive(arc, unpacked)
    assert verify_package_sigstore(unpacked, signing_key="k2")["verified"] is True

    # Built-in SKILL.md sync (4 skills including enterprise-ops & v1.1.8 additions)
    skills_repo = SkillsManager(tmp_path / "skills")
    skills_exp = skills_repo.export_builtin_skills(catalog)
    assert skills_exp["count"] == 4
    skill_names = {s["name"] for s in skills_exp["skills"]}
    assert skill_names == {"web-automation", "astron-builtins", "astron-sdk", "enterprise-ops"}
    ops_md = (tmp_path / "skills" / "enterprise-ops" / "SKILL.md").read_text(encoding="utf-8")
    assert "astron_error_diagnose" in ops_md and "astron_flow_version_diff" in ops_md
