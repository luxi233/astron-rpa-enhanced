"""Phase 20: AstronCowork-inspired clean-room upgrades end-to-end test suite."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPONENTS_DIR = REPO_ROOT / "engine" / "components"


def test_apa_synthesis_har_inspect_scaffold_and_validate():
    from astronverse.runner.apa_synthesis import ApaSynthesisEngine

    har = {
        "log": {
            "entries": [
                {
                    "request": {"method": "GET", "url": "https://cdn.example.com/static/app.js"},
                    "response": {"status": 200},
                },
                {
                    "request": {
                        "method": "POST",
                        "url": "https://api.example.com/v1/orders/987654/approve?env=prod",
                        "headers": [
                            {"name": "Authorization", "value": "Bearer super_secret_tok_999"},
                            {"name": "X-CSRF-Token", "value": "csrf_abc"},
                        ],
                        "postData": {"text": json.dumps({"remark": "ok", "api_secret": "s3cr3t"})},
                    },
                    "response": {
                        "status": 200,
                        "content": {"mimeType": "application/json", "text": '{"ok": true, "order_id": "987654"}'},
                    },
                },
            ]
        }
    }

    eng = ApaSynthesisEngine()
    insp = eng.inspect_har(har)
    assert insp["skipped_static_assets"] == 1
    assert insp["discovered_endpoints"] == 1
    assert "Authorization:Bearer" in insp["auth_schemes"]
    ep = insp["endpoints"][0]
    assert ep["path_template"] == "/v1/orders/{id}/approve"
    # Secrets must be redacted & tagged user-input
    secret_fields = [f for f in ep["fields"] if f["sensitive"]]
    assert secret_fields and all(f["sample"] == "<REDACTED>" for f in secret_fields)

    scaffold = eng.scaffold_apa_flow(insp, flow_name="approve_order_apa")
    assert scaffold["step_count"] == 1
    assert "def run_flow(" in scaffold["source_code"]

    val = eng.validate_apa_contract(
        scaffold["manifest"],
        replay_observations=[{"step_id": "step_1", "status": 200, "data": {"ok": True, "order_id": "987654"}}],
    )
    assert val["valid"] is True
    assert val["error_count"] == 0

    # Drift detection catches status/key mismatches
    drift = eng.validate_apa_contract(
        scaffold["manifest"],
        replay_observations=[{"step_id": "step_1", "status": 500, "data": {"ok": False}}],
    )
    assert drift["warning_count"] == 2


def test_astron_doctor_redaction_diagnosis_and_cli(tmp_path: Path):
    from astronverse.runner.cli_agent import run_cli
    from astronverse.runner.doctor_service import AstronDoctorService, RedactEngine

    raw = "Authorization: Bearer my_live_token_1234567890 sk-abcdefghijklmno12345 mobile=13912345678 id=110101199001011234"
    redacted = RedactEngine.redact_text(raw)
    assert "my_live_token" not in redacted
    assert "sk-abcdefghijklmno" not in redacted
    assert "139****5678" in redacted
    assert "110101199001011234" not in redacted

    svc = AstronDoctorService(workspace_dir=tmp_path)
    report = svc.run_diagnosis(scenario="startup", since_minutes=15)
    assert report["redacted"] is True
    assert report["overall_status"] in ("ok", "warn", "error")
    out_file = svc.export_redacted_bundle(report, tmp_path / "doctor_report.json")
    assert Path(out_file).is_file()

    cli_res = run_cli(["--workspace", str(tmp_path), "doctor", "--scenario", "current", "--since", "10"])
    assert cli_res["redacted"] is True
    assert cli_res["scenario"] == "current"


def test_ie_browser_batch_document_ai_image_ai_and_ooxml_atomics(tmp_path: Path):
    from astronverse.ai.document_image_ext import DocumentWriteExt, ImageAiExt
    from astronverse.browser.browser_batch_ext import UnifiedBrowserBatchExt
    from astronverse.browser.ie_browser_ext import IeBrowserExt
    from astronverse.dataprocess.ooxml_validator_ext import OoxmlValidatorExt

    # 1. IE Browser extension guards non-Windows cleanly
    if __import__("sys").platform != "win32":
        with pytest.raises(RuntimeError, match="Windows"):
            IeBrowserExt.ie_open_url(url="https://oa.example.local")

    # 2. Unified browser batch strictly rejects silent fallback and executes steps deterministically
    plan = [
        {"action": "navigate", "url": "https://example.com"},
        {"action": "extract_text", "selector": "h1", "save_as": "title"},
        {"action": "assert_contains", "expected": "Example"},
    ]
    v = UnifiedBrowserBatchExt.validate_browser_batch_plan(backend="builtin", steps=plan)
    assert v["valid"] is True and v["silent_fallback_allowed"] is False
    assert UnifiedBrowserBatchExt.validate_browser_batch_plan(backend="invalid_backend", steps=plan)["valid"] is False

    with pytest.raises(RuntimeError, match="silent fallback"):
        UnifiedBrowserBatchExt.execute_browser_batch(backend="plugin", steps=plan)

    seen_backends: list[str] = []

    def _mock_driver(backend: str, step: dict):
        seen_backends.append(backend)
        if step["action"] == "extract_text":
            return "Example Domain"
        if step["action"] == "assert_contains":
            return "Welcome to Example Domain"
        return {"ok": True}

    bres = UnifiedBrowserBatchExt.execute_browser_batch(backend="builtin", steps=plan, driver=_mock_driver)
    assert bres["ok"] is True
    assert bres["silent_fallback_used"] is False
    assert bres["extracted"]["title"] == "Example Domain"
    assert set(seen_backends) == {"builtin"}

    # 3. DocumentWriteExt offline deterministic fallback
    formatted = DocumentWriteExt.format_document(text="一、项目背景\n- 完成调研\n具体实施细节如下。")
    assert "## 一、项目背景" in formatted
    assert DocumentWriteExt.polish_document(text="你好，，   世界！！") == "你好， 世界！"
    notes = DocumentWriteExt.organize_notes(notes="TODO 完成上线\n需求边界待确认？\n核心架构稳定")
    assert len(notes["action_items"]) == 1 and len(notes["open_questions"]) == 1
    with pytest.raises(RuntimeError, match="LLM API key"):
        DocumentWriteExt.sentence_expand(text="推进自动化")
    assert len(DocumentWriteExt.sentence_expand(text="推进自动化", allow_offline_template=True)) > 20
    assert len(DocumentWriteExt.sentence_reduce(text="这是一段非常长的测试文本。" * 20, max_chars=40)) <= 40
    with pytest.raises(RuntimeError, match="LLM API key"):
        DocumentWriteExt.theme_expand(theme="星辰RPA规划", sections=3)
    assert "# 星辰RPA规划" in DocumentWriteExt.theme_expand(theme="星辰RPA规划", sections=3, allow_offline_template=True)

    # 4. ImageAiExt requires API key by default; explicit opt-in offline placeholder works cleanly
    img_path = tmp_path / "card.png"
    with pytest.raises(RuntimeError, match="API key"):
        ImageAiExt.generate_image(prompt="dashboard icon", output_path=str(img_path), size="256x128")
    gen = ImageAiExt.generate_image(
        prompt="dashboard icon",
        output_path=str(img_path),
        size="256x128",
        allow_offline_placeholder=True,
    )
    assert Path(gen["output_path"]).is_file()
    und = ImageAiExt.understand_image(image_path=str(img_path))
    assert und["metadata"]["width"] == 256 and und["metadata"]["height"] == 128

    # 5. OOXML Validator detects dangling relationship & repairs archive cleanly
    bad_docx = tmp_path / "broken.docx"
    with zipfile.ZipFile(bad_docx, "w") as zf:
        zf.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        zf.writestr(
            "_rels/.rels",
            '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
            '<Relationship Id="rId2" Type="http://example.com/missing" Target="word/missing_part.xml"/>'
            "</Relationships>",
        )
        zf.writestr("word/document.xml", '<?xml version="1.0"?><document><body/></document>')

    rep = OoxmlValidatorExt.validate_ooxml_file(file_path=str(bad_docx))
    assert rep["valid"] is False
    assert any(e["code"] == "dangling_relationship" for e in rep["errors"])

    fixed_docx = tmp_path / "fixed.docx"
    fix_res = OoxmlValidatorExt.repair_ooxml_archive(input_path=str(bad_docx), output_path=str(fixed_docx))
    assert fix_res["removed_dangling_rels"] == 1
    assert fix_res["post_valid"] is True


def test_virtual_desktop_selector_and_digest_plugin_registry(tmp_path: Path):
    from astronverse.runner.cowork_runtime import (
        DigestPluginRegistry,
        VirtualDesktopStrategySelector,
        compute_directory_digest,
    )

    # Windows Pro with pip host -> child_session; Windows Home -> offscreen_desktop fallback
    pro = VirtualDesktopStrategySelector.detect_strategy(
        os_name="Windows", windows_edition="Windows 11 Pro", has_pip_host_exe=True
    )
    assert pro["selected_mode"] == "child_session"
    home = VirtualDesktopStrategySelector.detect_strategy(
        os_name="Windows", windows_edition="Windows 11 Home", has_pip_host_exe=True
    )
    assert home["child_session_supported"] is False
    assert home["selected_mode"] == "offscreen_desktop"

    # Transactional plugin install, digest verification, tamper detection, upgrade & uninstall
    src_v1 = tmp_path / "plug_v1"
    src_v1.mkdir()
    (src_v1 / "SKILL.md").write_text("# v1\n", encoding="utf-8")
    d1 = compute_directory_digest(src_v1)

    reg = DigestPluginRegistry(tmp_path / "registry")
    with pytest.raises(ValueError, match="contentDigest mismatch"):
        reg.install_or_upgrade("official-demo", src_v1, expected_digest="0" * 64)

    r1 = reg.install_or_upgrade("official-demo", src_v1, version="1.0.0", expected_digest=d1)
    assert r1["action"] == "installed" and r1["contentDigest"] == d1
    assert reg.verify_all_installed()["all_valid"] is True

    # Tamper detection
    (tmp_path / "registry" / "installed" / "official-demo" / "SKILL.md").write_text("# tampered\n", encoding="utf-8")
    assert reg.verify_all_installed()["all_valid"] is False

    # Upgrade preserves stable pluginId and restores valid digest
    src_v2 = tmp_path / "plug_v2"
    src_v2.mkdir()
    (src_v2 / "SKILL.md").write_text("# v2\n", encoding="utf-8")
    r2 = reg.install_or_upgrade("official-demo", src_v2, version="2.0.0")
    assert r2["action"] == "upgraded"
    assert len(reg.load_index()["plugins"]) == 1
    assert reg.verify_all_installed()["all_valid"] is True

    assert reg.uninstall("official-demo")["removed"] is True
    assert reg.load_index()["plugins"] == []


def test_phase20_local_api_and_mcp_tools(tmp_path: Path):
    from astronverse.local_mcp.catalog import AtomicCatalogBuilder
    from astronverse.local_mcp.server import LocalMCPServer
    from astronverse.runner.api import create_standalone_app
    from fastapi.testclient import TestClient

    catalog = AtomicCatalogBuilder(COMPONENTS_DIR).build()
    assert catalog.total_count >= 1630

    app = create_standalone_app(workspace_dir=tmp_path / "ws", catalog=catalog, api_token="p20-tok")
    client = TestClient(app)
    hdrs = {"x-astron-token": "p20-tok"}

    sample_har = {
        "log": {
            "entries": [
                {
                    "request": {"method": "GET", "url": "https://api.example.com/v1/items/42?page=1"},
                    "response": {"status": 200, "content": {"mimeType": "application/json", "text": '{"items":[]}'}},
                }
            ]
        }
    }
    assert client.post("/local-api/v1/apa/inspect-har", headers=hdrs, json={"har": sample_har}).status_code == 200
    sc = client.post("/local-api/v1/apa/scaffold", headers=hdrs, json={"har": sample_har, "flow_name": "items_api"})
    assert sc.status_code == 200
    assert client.post("/local-api/v1/apa/validate", headers=hdrs, json={"manifest": sc.json()["manifest"]}).json()["valid"] is True
    assert client.get("/local-api/v1/doctor/diagnose", headers=hdrs).json()["redacted"] is True
    assert "****" in client.post("/local-api/v1/doctor/redact", headers=hdrs, json={"text": "13812345678"}).json()["redacted_text"]
    assert client.post("/local-api/v1/browser/batch-plan", headers=hdrs, json={"backend": "builtin", "steps": [{"action": "wait", "ms": 10}]}).json()["valid"] is True
    assert "selected_mode" in client.get("/local-api/v1/virtual-desktop/strategy", headers=hdrs).json()
    assert client.get("/local-api/v1/plugins/digest-index", headers=hdrs).status_code == 200
    assert client.post("/local-api/v1/plugins/digest-verify", headers=hdrs, json={}).json()["all_valid"] is True

    # MCP tool listing & execution
    mcp = LocalMCPServer(catalog=catalog)
    tools = {t["name"] for t in mcp.handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]}
    for expected in (
        "astron_apa_inspect_har",
        "astron_apa_scaffold_flow",
        "astron_doctor_diagnose",
        "astron_ooxml_validate",
        "astron_virtual_desktop_strategy",
        "astron_plugin_digest_verify",
    ):
        assert expected in tools

    doc_call = mcp.call_tool("astron_doctor_diagnose", {"scenario": "current"})
    assert doc_call["isError"] is False
    assert doc_call["structuredContent"]["redacted"] is True
