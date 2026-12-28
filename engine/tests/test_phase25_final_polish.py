"""Phase 25: Physical PDF Redaction (PyMuPDF) & Electron Power-Resume Recovery tests."""

from __future__ import annotations

from pathlib import Path

import fitz

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPONENTS_DIR = REPO_ROOT / "engine" / "components"


def test_pdf_physical_redaction_permanently_scrubs_text(tmp_path: Path):
    from astronverse.pdf.pdf_redaction_ext import PdfRedactionExt

    src_pdf = tmp_path / "contract_raw.pdf"
    out_pdf = tmp_path / "contract_redacted.pdf"

    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Client Phone: 13812345678")
    page.insert_text((72, 100), "Client Email: alice.chen@example.com")
    page.insert_text((72, 128), "Secret Keyword: PROJECT-PHOENIX")
    page.insert_text((72, 156), "Public Clause: Delivery within 15 days.")
    doc.save(str(src_pdf))
    doc.close()

    # 1. Pre-flight read-only audit (must mask raw values)
    audit = PdfRedactionExt.audit_pdf_sensitive_text(pdf_path=str(src_pdf), keywords="PROJECT-PHOENIX")
    assert audit["clean"] is False
    assert audit["total_findings"] == 3
    for f in audit["findings"]:
        assert "13812345678" not in f["masked_preview"]
        assert "alice.chen@example.com" not in f["masked_preview"]

    # 2. Physical redaction
    rep = PdfRedactionExt.redact_pdf_patterns(
        pdf_path=str(src_pdf),
        output_path=str(out_pdf),
        keywords="PROJECT-PHOENIX",
    )
    assert out_pdf.is_file()
    assert rep["pages_redacted"] == 1 and rep["total_redactions"] >= 3

    # 3. Verify underlying text stream is physically gone (cannot be copied/extracted!)
    check_doc = fitz.open(str(out_pdf))
    try:
        scrubbed_text = check_doc[0].get_text("text")
    finally:
        check_doc.close()

    assert "13812345678" not in scrubbed_text
    assert "alice.chen@example.com" not in scrubbed_text
    assert "PROJECT-PHOENIX" not in scrubbed_text
    assert "Delivery within 15 days." in scrubbed_text

    # Re-audit redacted PDF should be clean
    audit_after = PdfRedactionExt.audit_pdf_sensitive_text(pdf_path=str(out_pdf), keywords="PROJECT-PHOENIX")
    assert audit_after["clean"] is True


def test_phase25_api_mcp_and_electron_power_resume(tmp_path: Path):
    from astronverse.local_mcp.catalog import AtomicCatalogBuilder
    from astronverse.local_mcp.server import LocalMCPServer
    from astronverse.runner.api import create_standalone_app
    from fastapi.testclient import TestClient

    # Verify Electron main & preload power-resume wiring
    main_ts = (REPO_ROOT / "frontend/packages/electron-app/src/main/index.ts").read_text(encoding="utf-8")
    preload_ts = (REPO_ROOT / "frontend/packages/electron-app/src/preload/index.ts").read_text(encoding="utf-8")
    assert "powerMonitor.on('resume'" in main_ts
    assert "powerMonitor.on('unlock-screen'" in main_ts
    assert "'power-resume'" in preload_ts

    catalog = AtomicCatalogBuilder(COMPONENTS_DIR).build()
    assert catalog.total_count >= 1668

    src_pdf = tmp_path / "api_doc.pdf"
    doc = fitz.open()
    p = doc.new_page()
    p.insert_text((72, 72), "Contact: 13900001111")
    doc.save(str(src_pdf))
    doc.close()

    app = create_standalone_app(workspace_dir=tmp_path / "ws", catalog=catalog, api_token="p25-tok")
    client = TestClient(app)
    hdrs = {"x-astron-token": "p25-tok"}

    r_aud = client.post("/local-api/v1/pdf/redact", headers=hdrs, json={"action": "audit", "pdf_path": str(src_pdf)})
    assert r_aud.status_code == 200 and r_aud.json()["total_findings"] == 1

    out_pdf = tmp_path / "api_redacted.pdf"
    r_red = client.post(
        "/local-api/v1/pdf/redact",
        headers=hdrs,
        json={"action": "redact", "pdf_path": str(src_pdf), "output_path": str(out_pdf)},
    )
    assert r_red.status_code == 200 and out_pdf.is_file()

    mcp = LocalMCPServer(catalog=catalog)
    tools = {t["name"] for t in mcp.handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]}
    assert "astron_pdf_redact" in tools
    m_res = mcp.call_tool("astron_pdf_redact", {"action": "audit", "pdf_path": str(out_pdf)})
    assert m_res["isError"] is False and m_res["structuredContent"]["clean"] is True
