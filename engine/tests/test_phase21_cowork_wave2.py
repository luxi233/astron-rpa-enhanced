"""Phase 21: Excel Formula Audit, Email Safety Gate, Humanizer-ZH, Data Analytics, Applet Host & Skill Promote tests."""

from __future__ import annotations

from email.message import EmailMessage
from pathlib import Path

import openpyxl
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPONENTS_DIR = REPO_ROOT / "engine" / "components"


def test_excel_audit_formulas_diff_and_profile(tmp_path: Path):
    from astronverse.excel.excel_audit_ext import ExcelAuditExt

    wb1 = openpyxl.Workbook()
    ws = wb1.active
    ws.title = "Finance"
    ws["A1"] = "Item"
    ws["B1"] = "Amount"
    ws["A2"] = "Sales"
    ws["B2"] = "=100/0"
    ws["C2"] = "#DIV/0!"
    ws["D2"] = "=[Other.xlsx]Sheet1!A1"
    f1 = tmp_path / "before.xlsx"
    wb1.save(f1)

    audit = ExcelAuditExt.audit_workbook_formulas(file_path=str(f1))
    assert audit["passed"] is False
    assert audit["error_count"] == 1
    assert audit["formula_errors"][0]["error"] == "#DIV/0!"
    assert audit["external_link_count"] == 1

    prof = ExcelAuditExt.workbook_profile(file_path=str(f1))
    assert prof["sheet_count"] == 1
    assert prof["sheets"][0]["header_preview"][:2] == ["Item", "Amount"]

    wb2 = openpyxl.load_workbook(f1)
    wb2["Finance"]["B2"] = 999  # Overwrites formula with hardcoded value!
    f2 = tmp_path / "after.xlsx"
    wb2.save(f2)

    diff = ExcelAuditExt.diff_workbooks(before_path=str(f1), after_path=str(f2))
    assert diff["identical"] is False
    assert diff["total_cell_diffs"] == 1
    assert len(diff["formula_overwrites"]) == 1
    assert diff["formula_overwrites"][0]["cell"] == "B2"


def test_email_safety_gate_and_eml_search(tmp_path: Path):
    from astronverse.email.email_safety_ext import EmailSafetyExt

    draft = EmailSafetyExt.prepare_safe_email_draft(
        to_list=["client@external.org"],
        subject="财务对账单（请查收附件）",
        body="请查收附件。Bearer live_secret_token_99887766",
        internal_domains="company.com",
    )
    assert draft["ready_for_confirmation"] is True
    assert draft["risk_level"] == "high"
    warn_codes = {w["code"] for w in draft["warnings"]}
    assert {"external_recipients", "potential_secret_in_body", "forgotten_attachment"} <= warn_codes

    token = draft["confirm_token"]
    assert EmailSafetyExt.verify_email_send_token(draft_core=draft["draft_core"], confirm_token=token) is True
    tampered = {**draft["draft_core"], "subject": "篡改后的主题"}
    assert EmailSafetyExt.verify_email_send_token(draft_core=tampered, confirm_token=token) is False

    # Local .eml archive search & attachment extraction
    eml_dir = tmp_path / "emls"
    eml_dir.mkdir()
    msg = EmailMessage()
    msg["Subject"] = "Q4 Invoice Summary"
    msg["From"] = "billing@vendor.com"
    msg["To"] = "ops@company.com"
    msg.set_content("Attached is Q4 invoice #9001.")
    msg.add_attachment(b"col1,col2\n1,2\n", maintype="text", subtype="csv", filename="invoice_9001.csv")
    (eml_dir / "q4.eml").write_bytes(msg.as_bytes())

    out_att = tmp_path / "att"
    res = EmailSafetyExt.search_local_eml_archive(
        folder_path=str(eml_dir),
        query="invoice",
        sender="vendor.com",
        extract_attachments_dir=str(out_att),
    )
    assert res["total_matches"] == 1
    assert (out_att / "invoice_9001.csv").is_file()


def test_humanizer_zh_and_business_data_analytics():
    from astronverse.ai.humanizer_zh_ext import HumanizerZhExt
    from astronverse.datatable.data_analysis_ext import DataAnalysisExt

    ai_text = "在当今数字化转型的时代，值得注意的是，星辰RPA全方位赋能企业构建自动化新生态。综上所述，它扮演着至关重要的角色。"
    scored = HumanizerZhExt.score_ai_style_zh(text=ai_text)
    assert scored["ai_score"] >= 45 and scored["grade"] == "heavy_ai"

    rewritten = HumanizerZhExt.humanize_text_zh(text=ai_text)
    assert rewritten["score_reduction"] > 30
    assert "值得注意的是" not in rewritten["text"]
    assert "全方位赋能" not in rewritten["text"]

    # Profiling & IQR outliers
    rows = [{"region": "East", "amount": v} for v in (10, 12, 11, 13, 12, 10, 500)]
    prof = DataAnalysisExt.profile_dataset(rows=rows)
    assert prof["row_count"] == 7
    assert prof["columns"]["amount"]["numeric"]["outlier_count"] == 1
    assert prof["columns"]["amount"]["numeric"]["outlier_indices"] == [6]

    # Funnel
    events = [
        {"user_id": "u1", "step": "visit"},
        {"user_id": "u1", "step": "signup"},
        {"user_id": "u1", "step": "pay"},
        {"user_id": "u2", "step": "visit"},
        {"user_id": "u2", "step": "signup"},
        {"user_id": "u3", "step": "visit"},
    ]
    funnel = DataAnalysisExt.analyze_funnel(events=events, steps=["visit", "signup", "pay"])
    assert [s["users"] for s in funnel["stages"]] == [3, 2, 1]

    # Cohort retention
    cohort_events = [
        {"user_id": "u1", "period": "2026-01"},
        {"user_id": "u1", "period": "2026-02"},
        {"user_id": "u2", "period": "2026-01"},
        {"user_id": "u3", "period": "2026-02"},
    ]
    cohort = DataAnalysisExt.analyze_cohort_retention(events=cohort_events)
    assert cohort["cohorts"]["2026-01"]["retention"]["p+0"] == 1.0
    assert cohort["cohorts"]["2026-01"]["retention"]["p+1"] == 0.5

    # Attribution
    before = [{"channel": "web", "gmv": 100}, {"channel": "app", "gmv": 200}]
    after = [{"channel": "web", "gmv": 180}, {"channel": "app", "gmv": 220}]
    attr = DataAnalysisExt.analyze_dimension_attribution(
        before_rows=before, after_rows=after, dimension_key="channel", metric_key="gmv"
    )
    assert attr["total_delta"] == 100.0
    assert attr["breakdown"][0]["dimension"] == "web"
    assert attr["breakdown"][0]["contribution_share"] == 0.8


def test_applet_runtime_service_and_skill_stage_promote(tmp_path: Path):
    from astronverse.runner.applet_runtime import AppletRuntimeService
    from astronverse.runner.skills_manager import SkillsManager

    host = AppletRuntimeService(tmp_path / "applets")
    manifest = {
        "appletId": "finance-board",
        "name": "财务审批看板",
        "entry": "index.html",
        "resources": {
            "prefs": {"type": "kv", "access": ["read", "write"]},
            "readonly_kv": {"type": "kv", "access": ["read"]},
            "orders": {"type": "db", "access": ["read", "write"]},
            "files": {"type": "bucket", "access": ["read", "write"]},
        },
    }
    host.register_applet(manifest)
    assert len(host.list_applets()) == 1

    host.kv_set("finance-board", "prefs", "currency", "CNY")
    assert host.kv_get("finance-board", "prefs", "currency")["value"] == "CNY"

    # Access enforcement: readonly_kv blocks write
    with pytest.raises(PermissionError):
        host.kv_set("finance-board", "readonly_kv", "k", "v")

    ins = host.db_insert("finance-board", "orders", {"status": "paid", "amount": 88})
    q = host.db_query("finance-board", "orders", equals_filter={"status": "paid"})
    assert q["count"] == 1 and q["docs"][0]["_id"] == ins["doc_id"]

    # Bucket put/get + traversal block
    host.bucket_put("finance-board", "files", "reports/r1.txt", b"hello-bucket")
    assert host.bucket_get("finance-board", "files", "reports/r1.txt") == b"hello-bucket"
    with pytest.raises(ValueError, match="traversal"):
        host.bucket_put("finance-board", "files", "../escape.txt", b"bad")

    assert host.delete_applet("finance-board")["deleted"] is True

    # Skill working-copy stage & atomic promote
    work = tmp_path / "work_skill"
    (work / "scripts").mkdir(parents=True)
    (work / "SKILL.md").write_text("---\nname: invoice-helper\ndescription: Invoice helper skill\n---\n# Body\n", encoding="utf-8")
    (work / "scripts" / "run.py").write_text("def ok():\n    return 1\n", encoding="utf-8")

    mgr = SkillsManager(tmp_path / "managed_skills")
    p1 = mgr.stage_and_promote_skill(work)
    assert p1["ok"] is True and p1["action"] == "promoted_new"
    assert p1["checked_scripts"] == ["scripts/run.py"]

    # Broken Python syntax in working copy must NOT overwrite live skill
    (work / "scripts" / "run.py").write_text("def broken(:\n", encoding="utf-8")
    with pytest.raises(SyntaxError):
        mgr.stage_and_promote_skill(work)
    assert "return 1" in (tmp_path / "managed_skills" / "invoice-helper" / "scripts" / "run.py").read_text(encoding="utf-8")


def test_phase21_local_api_and_mcp_tools(tmp_path: Path):
    from astronverse.local_mcp.catalog import AtomicCatalogBuilder
    from astronverse.local_mcp.server import LocalMCPServer
    from astronverse.runner.api import create_standalone_app
    from fastapi.testclient import TestClient

    catalog = AtomicCatalogBuilder(COMPONENTS_DIR).build()
    assert catalog.total_count >= 1640

    app = create_standalone_app(workspace_dir=tmp_path / "ws", catalog=catalog, api_token="p21-tok")
    client = TestClient(app)
    hdrs = {"x-astron-token": "p21-tok"}

    assert client.post("/local-api/v1/ai/humanize-zh", headers=hdrs, json={"text": "值得注意的是，效果很好。"}).status_code == 200
    assert client.post("/local-api/v1/email/safe-draft", headers=hdrs, json={"to_list": ["a@b.com"], "subject": "hi", "body": "ok"}).status_code == 200
    assert client.post("/local-api/v1/analytics/run", headers=hdrs, json={"kind": "profile", "rows": [{"v": 1}, {"v": 2}]}).status_code == 200
    reg_res = client.post(
        "/local-api/v1/applets/register",
        headers=hdrs,
        json={"manifest": {"appletId": "demo1", "name": "Demo", "entry": "index.html", "resources": {"items": {"type": "kv", "access": ["read", "write"]}}}},
    )
    assert reg_res.status_code == 200
    assert client.get("/local-api/v1/applets/list", headers=hdrs).json()["count"] == 1
    assert client.post("/local-api/v1/applets/kv", headers=hdrs, json={"op": "set", "applet_id": "demo1", "binding": "items", "key": "k1", "value": 42}).status_code == 200
    assert client.delete("/local-api/v1/applets/demo1", headers=hdrs).json()["deleted"] is True

    mcp = LocalMCPServer(catalog=catalog)
    tools = {t["name"] for t in mcp.handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]}
    for expected in (
        "astron_excel_audit_formulas",
        "astron_email_safe_draft",
        "astron_humanize_zh",
        "astron_data_analytics",
        "astron_applet_manage",
    ):
        assert expected in tools

    h_call = mcp.call_tool("astron_humanize_zh", {"mode": "score", "text": "综上所述，值得注意的是。"})
    assert h_call["isError"] is False
    assert h_call["structuredContent"]["ai_score"] > 0
