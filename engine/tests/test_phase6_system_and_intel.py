"""Phase 6 unit tests: AI runtime intel, MSAA + WM_DROPFILES, hotkeys, autorun, dep cache, 7-lang docs, datatable."""

from __future__ import annotations

import base64
import struct
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from astronverse.local_mcp.catalog import AtomicCatalogBuilder
from astronverse.local_mcp.runtime_intel import (
    annotate_screenshot_with_grid,
    build_execution_diff_view,
    coerce_tool_arguments,
    compact_tools_for_intent,
    probe_runtime_capabilities,
)
from astronverse.local_mcp.server import LocalMCPServer
from astronverse.runner.api import create_standalone_app
from astronverse.runner.standalone_http import render_standalone_api_doc_html
from astronverse.runner.system_ops import (
    AutoRunManager,
    GlobalHotkeyManager,
    ProjectDependencyManager,
    normalize_hotkey,
    preview_or_edit_datatable,
)
from astronverse.window.msaa_drop_ext import WM_DROPFILES, WinLegacyExt, build_hdrop_bytes

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPONENTS_DIR = REPO_ROOT / "engine" / "components"


def test_ai_runtime_intel_and_five_new_mcp_tools(tmp_path):
    caps = probe_runtime_capabilities()
    assert caps["os"]["cpu_count"] >= 1
    assert caps["packages"]["cryptography"] is True
    assert caps["ready_summary"]["vault_crypto_ready"] is True

    catalog = AtomicCatalogBuilder(COMPONENTS_DIR).build()
    server = LocalMCPServer(catalog=catalog, experience_db=tmp_path / "exp.sqlite3")
    tools = server.handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
    assert len(tools) >= 51

    # 1. Dynamic prompt compaction saves >60% tokens
    comp = server.call_tool("astron_tools_compact", {"intent": "浏览器 网页 坐标定位", "max_tools": 8})
    assert not comp["isError"]
    sc = comp["structuredContent"]
    assert sc["selected_count"] == 8
    assert sc["token_savings_pct"] >= 60.0
    assert any("browser" in t["name"] for t in sc["tools"])

    # 2. LLM argument coercer fixes stringified bool/int/JSON array
    coerced = server.call_tool(
        "astron_args_coerce",
        {
            "tool_name": "astron_patch_preview",
            "arguments": {
                "nodes": '[{"id":"n1"}]',
                "patch_ops": '[{"op":"delete","index":0}]',
                "apply": "true",
            },
        },
    )
    assert not coerced["isError"]
    ca = coerced["structuredContent"]
    assert ca["coerced_count"] == 3
    assert ca["arguments"]["apply"] is True
    assert isinstance(ca["arguments"]["nodes"], list)

    # 3. Screenshot grid + Set-of-Marks annotation
    shot = tmp_path / "screen.png"
    Image.new("RGB", (400, 300), color=(240, 240, 240)).save(shot)
    ann = server.call_tool(
        "astron_image_annotate_grid",
        {
            "image_path": str(shot),
            "grid_step": 100,
            "markers": [{"label": "[1]", "x": 50, "y": 60, "width": 80, "height": 30}],
        },
    )
    assert not ann["isError"]
    out_img = Path(ann["structuredContent"]["output_path"])
    assert out_img.is_file()
    assert ann["structuredContent"]["marker_count"] == 1

    # 4. Execution diff view
    diff = server.call_tool(
        "astron_execution_diff",
        {
            "prev_run": {"state": "failed", "duration_ms": 1200, "error": "Timeout", "outputs": {"rows": 0}},
            "curr_run": {"state": "succeeded", "duration_ms": 850, "error": "", "outputs": {"rows": 42}},
        },
    )
    assert not diff["isError"]
    dc = diff["structuredContent"]
    assert dc["recovered"] is True
    assert dc["duration_ms"]["delta"] == -350.0
    assert "rows" in dc["changed_outputs"]

    # 5. Capabilities MCP tool
    rc = server.call_tool("astron_runtime_capabilities", {})
    assert not rc["isError"]
    assert "python" in rc["structuredContent"]

    # Direct unit assertions on helpers
    assert compact_tools_for_intent(tools, intent="excel", max_tools=5)["selected_count"] == 5
    assert coerce_tool_arguments({"properties": {"n": {"type": "integer"}}}, {"n": "7"})["arguments"]["n"] == 7
    assert annotate_screenshot_with_grid(str(shot))["ok"] is True
    assert build_execution_diff_view({"state": "succeeded"}, {"state": "failed"})["regressed"] is True


def test_msaa_fallback_and_wm_dropfiles_atomics(tmp_path):
    fake_tree = [
        {
            "name": "Kingdee K3 ERP",
            "role": "window",
            "children": [
                {
                    "name": "VoucherPanel",
                    "role": "pane",
                    "children": [
                        {"name": "保存凭证", "role": "push button", "bounds": [100, 200, 80, 28]},
                        {"name": "审核凭证", "role": "push button", "bounds": [200, 200, 80, 28]},
                    ],
                }
            ],
        }
    ]

    tree_res = WinLegacyExt.inspect_msaa_tree(
        window_title="Kingdee K3",
        max_depth=4,
        _tree_provider=lambda _t, _d: fake_tree,
    )
    assert tree_res["engine"] == "msaa_fallback"
    assert tree_res["node_count"] == 4

    match = WinLegacyExt.match_element_by_msaa(
        window_title="Kingdee K3",
        role_filter="button",
        name_contains="保存凭证",
        path_segments=["VoucherPanel"],
        _tree_provider=lambda _t, _d: fake_tree,
    )
    assert match["matched"] is True
    assert match["is_unique"] is True
    assert match["matches"][0]["name"] == "保存凭证"

    # HDROP binary struct verification
    f1 = tmp_path / "invoice.pdf"
    f1.write_bytes(b"%PDF-1.4")
    raw_hdrop = build_hdrop_bytes([str(f1)], x=25, y=40)
    pfiles, px, py, fnc, fwide = struct.unpack("<Iiiii", raw_hdrop[:20])
    assert (pfiles, px, py, fnc, fwide) == (20, 25, 40, 0, 1)
    assert raw_hdrop[20:].decode("utf-16-le").endswith("\x00\x00")

    payload = WinLegacyExt.build_hdrop_payload(file_paths=[str(f1)], x=25, y=40)
    assert payload["ok"] is True
    assert base64.b64decode(payload["payload_b64"]) == raw_hdrop

    drop = WinLegacyExt.drop_files_to_window(file_paths=[str(f1)], window_title="WeChat", dry_run=True)
    assert drop["ok"] is True
    assert drop["wm_message"] == WM_DROPFILES
    assert drop["file_count"] == 1


def test_hotkeys_autorun_dep_cache_and_datatable_ops(tmp_path):
    # 1. Global hotkey manager + conflict detection
    assert normalize_hotkey("shift + ctrl + f9") == "Ctrl+Shift+F9"
    hk = GlobalHotkeyManager(tmp_path / "hk.sqlite3")
    hk.bind_hotkey("ctrl+shift+f9", flow_id="invoice_flow", name="发票采集")
    with pytest.raises(ValueError):
        hk.bind_hotkey("SHIFT+CTRL+F9", flow_id="other_flow", overwrite=False)
    trig = hk.resolve_trigger("Ctrl+Shift+F9")
    assert trig["matched"] is True and trig["binding"]["flow_id"] == "invoice_flow"

    # 2. Cross-platform AutoRun manager (isolated temp autostart dir)
    ar = AutoRunManager(tmp_path / "autorun.json")
    autostart_dir = tmp_path / "autostart"
    st = ar.configure(
        enabled=True,
        boot_flows=["daily_sync", "erp_watch"],
        apply_os_registration=True,
        autostart_dir=autostart_dir,
    )
    assert st["enabled"] is True
    assert st["boot_flows"] == ["daily_sync", "erp_watch"]
    assert Path(st["os_artifact"]).is_file()
    st_off = ar.configure(enabled=False, apply_os_registration=True, autostart_dir=autostart_dir)
    assert st_off["enabled"] is False
    assert not Path(st["os_artifact"]).exists()

    # 3. Hash-cached ProjectDependencyManager + requirements validator
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "main.py").write_text("import json\nimport requests\nimport non_existent_pkg_xyz123\n", encoding="utf-8")
    dm = ProjectDependencyManager(tmp_path / "dep_cache.sqlite3")
    r1 = dm.analyze_project(proj)
    assert r1["cache_hit"] is False
    assert "non_existent_pkg_xyz123" in r1["missing"]
    r2 = dm.analyze_project(proj)
    assert r2["cache_hit"] is True
    (proj / "main.py").write_text("import json\nimport requests\n", encoding="utf-8")
    r3 = dm.analyze_project(proj)
    assert r3["cache_hit"] is False and r3["missing"] == []

    val = dm.validate_requirements("requests>=2.31.0\nrequests==2.32.0\n; rm -rf /\n", mirror="tsinghua")
    assert val["valid"] is False
    assert len(val["conflicts"]) == 1
    assert len(val["invalid_lines"]) == 1
    assert "tsinghua" in val["recommended_mirror"]

    # 4. DataTable preview & cell edit
    csv_f = tmp_path / "data.csv"
    csv_f.write_text("name,qty\nApple,10\nBanana,20\n", encoding="utf-8")
    dt = preview_or_edit_datatable(str(csv_f), edits=[{"row": 0, "col": 1, "value": "99"}], save=True)
    assert dt["saved"] is True
    assert dt["rows"][0][1] == "99"
    assert "Apple,99" in csv_f.read_text(encoding="utf-8")


def test_seven_language_standalone_doc_and_phase6_api_routes(tmp_path):
    html = render_standalone_api_doc_html("DemoApp", 18080)
    for lang in ("cURL", "Python", "JavaScript", "Java", "C#", "PHP", "Go"):
        assert lang in html
    assert "queuemodle" in html and "timeout" in html

    csv_f = tmp_path / "tbl.csv"
    csv_f.write_text("colA,colB\n1,2\n", encoding="utf-8")
    proj = tmp_path / "sample_proj"
    proj.mkdir()
    (proj / "app.py").write_text("import os\n", encoding="utf-8")

    app = create_standalone_app(tmp_path / "ws", components_dir=COMPONENTS_DIR)
    client = TestClient(app)

    assert client.post("/local-api/v1/triggers/hotkeys/bind", json={"hotkey": "Ctrl+Alt+K", "flow_id": "f1"}).json()["ok"] is True
    assert client.get("/local-api/v1/triggers/hotkeys/list").json()["count"] == 1
    assert client.post("/local-api/v1/triggers/hotkeys/trigger", json={"hotkey": "Ctrl+Alt+K", "dry_run": True}).json()["matched"] is True
    assert client.post("/local-api/v1/triggers/hotkeys/delete", json={"hotkey": "Ctrl+Alt+K"}).json()["deleted"] is True

    assert client.get("/local-api/v1/system/autorun/status").json()["ok"] is True
    assert client.post("/local-api/v1/system/autorun/configure", json={"enabled": True, "boot_flows": ["f1"]}).json()["enabled"] is True

    assert client.post("/local-api/v1/project/deps/analyze", json={"project_dir": str(proj)}).json()["ok"] is True
    assert client.post("/local-api/v1/project/deps/validate-requirements", json={"requirements_text": "requests>=2.0"}).json()["valid"] is True
    assert client.post("/local-api/v1/datatable/preview-edit", json={"file_path": str(csv_f)}).json()["total_rows"] == 1
