"""Phase 27: Enterprise Web Automation (Semantic Table Row/Col Addressing, Shadow DOM Piercing, SAP Fiori/Salesforce Selectors & Tab Entrancy Lock) tests."""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPONENTS_DIR = REPO_ROOT / "engine" / "components"


def test_semantic_table_shadow_dom_enterprise_selectors_and_tab_lock():
    from astronverse.browser.enterprise_web_ext import EnterpriseWebExt

    html = """
    <table>
      <thead><tr><th>区域</th><th>营收</th><th>Q4 净利</th></tr></thead>
      <tbody>
        <tr><td rowspan="2">华东区</td><td>1200万</td><td>310万</td></tr>
        <tr><td>1500万</td><td>420万</td></tr>
        <tr><td>华南区</td><td>980万</td><td>215万</td></tr>
      </tbody>
    </table>
    """
    c1 = EnterpriseWebExt.locate_semantic_table_cell(html=html, row_name="华南区", col_name="Q4 净利")
    assert c1["found"] is True and c1["value"] == "215万"
    assert c1["row_index"] == 4 and c1["col_index"] == 3

    c2 = EnterpriseWebExt.locate_semantic_table_cell(html=html, row_name="华东区", col_name="营收")
    assert c2["found"] is True and c2["value"] == "1200万"

    # Shadow DOM piercing JS generator
    sd = EnterpriseWebExt.build_shadow_piercing_js(
        selector_chain="lightning-record-edit-form >>> lightning-input[data-field='Amount'] >>> input",
        action="set_value",
        value="88800",
    )
    assert sd["depth"] == 3 and "el.shadowRoot" in sd["js_code"] and "88800" in sd["js_code"]

    # SAP Fiori volatile prefix stripping
    sap = EnterpriseWebExt.build_enterprise_selector(
        framework="sap_fiori",
        element_attrs={"data-sap-ui": "__xmlview3--btnApproveOrder", "aria-label": "审批通过"},
    )
    assert sap["framework"] == "sap_fiori"
    assert "--btnApproveOrder" in sap["selectors"][0]["css"]
    assert "sap.ui.getCore" in sap["page_world_probe_js"]

    # Salesforce Lightning resilient selector
    sfdc = EnterpriseWebExt.build_enterprise_selector(
        framework="salesforce",
        element_attrs={"tag": "lightning-button", "data-target-selection-name": "sfdc:StandardButton.Account.Save", "name": "SaveEdit"},
    )
    assert sfdc["framework"] == "salesforce_lwc" and sfdc["shadow_dom_required"] is True
    assert "data-target-selection-name" in sfdc["selectors"][0]["css"]

    # Tab non-reentrant mutex
    a1 = EnterpriseWebExt.manage_tab_entrancy_lock(tab_id="tab-99", action="acquire", owner="worker-A", ttl_seconds=10.0)
    assert a1["acquired"] is True
    a2 = EnterpriseWebExt.manage_tab_entrancy_lock(tab_id="tab-99", action="acquire", owner="worker-B")
    assert a2["acquired"] is False and a2["reason"] == "tab_busy_reentrancy_blocked"
    # Wrong owner cannot release
    r_bad = EnterpriseWebExt.manage_tab_entrancy_lock(tab_id="tab-99", action="release", owner="worker-B")
    assert r_bad["released"] is False
    r_ok = EnterpriseWebExt.manage_tab_entrancy_lock(tab_id="tab-99", action="release", owner="worker-A")
    assert r_ok["released"] is True


def test_phase27_api_and_mcp(tmp_path: Path):
    from astronverse.local_mcp.catalog import AtomicCatalogBuilder
    from astronverse.local_mcp.server import LocalMCPServer
    from astronverse.runner.api import create_standalone_app
    from fastapi.testclient import TestClient

    catalog = AtomicCatalogBuilder(COMPONENTS_DIR).build()
    assert catalog.total_count >= 1682

    app = create_standalone_app(workspace_dir=tmp_path / "ws", catalog=catalog, api_token="p27-tok")
    client = TestClient(app)
    hdrs = {"x-astron-token": "p27-tok"}

    r1 = client.post(
        "/local-api/v1/browser/enterprise-web",
        headers=hdrs,
        json={"action": "enterprise_selector", "framework": "sap_fiori", "element_attrs": {"id": "__xmlview1--submitBtn"}},
    )
    assert r1.status_code == 200 and "--submitBtn" in r1.json()["selectors"][0]["css"]

    mcp = LocalMCPServer(catalog=catalog)
    tools = {t["name"] for t in mcp.handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]}
    assert "astron_enterprise_web" in tools
    m_res = mcp.call_tool("astron_enterprise_web", {"action": "shadow_js", "selector_chain": "my-app >>> button.ok"})
    assert m_res["isError"] is False and m_res["structuredContent"]["depth"] == 2
