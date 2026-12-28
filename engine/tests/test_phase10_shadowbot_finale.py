"""Phase 10 ShadowBot 6.4.14 finale tests:
- 2D Human-like Bezier mouse motion & keystroke cadence (HumanMotionExt)
- Enterprise SOAP 1.1/1.2 WebService & WSDL parser (SoapWebServiceExt)
- Enterprise multi-environment typed Global Asset Center (EnterpriseAssetStore / AssetCenter)
- Custom URL Scheme astronrpa:// HMAC SecurityGate & Windows .reg script
- Execution Ring-Buffer Video Recorder (animated GIF replay)
- Local MCP (62 tools) & FastAPI 8 new REST routes end-to-end
"""

from __future__ import annotations

import base64
import io
import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from astronverse.input.human_motion_ext import HumanMotionExt, compute_2d_bezier_points
from astronverse.local_mcp.catalog import AtomicCatalogBuilder
from astronverse.local_mcp.server import LocalMCPServer
from astronverse.network.soap_ext import SoapWebServiceExt
from astronverse.runner.api import create_standalone_app
from astronverse.runner.shadow_finale_ops import ExecutionVideoRecorder, UrlProtocolSecurityGate
from astronverse.system.asset_store import AssetCenter, EnterpriseAssetStore


def _make_png_bytes(color: tuple[int, int, int], size: tuple[int, int] = (64, 48)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color=color).save(buf, format="PNG")
    return buf.getvalue()


def test_human_motion_2d_bezier_and_cadence() -> None:
    pts = compute_2d_bezier_points(10, 20, 410, 320, steps=20, overshoot=True, seed=42)
    assert len(pts) == 23  # 21 curve points + 2 pullback points
    assert pts[0]["x"] == 10 and pts[0]["y"] == 20
    assert pts[-1]["x"] == 410 and pts[-1]["y"] == 320

    # Atomic trajectory + mocked move/click execution
    traj = HumanMotionExt.generate_bezier_trajectory(
        start_x=0, start_y=0, end_x=200, end_y=150, steps=12, overshoot=False
    )
    assert traj[-1]["x"] == 200 and traj[-1]["y"] == 150

    moved: list[tuple[int, int]] = []
    clicked: list[tuple[int, int, str]] = []
    res = HumanMotionExt.human_bezier_move_click(
        end_x=180,
        end_y=260,
        start_x=10,
        start_y=10,
        click_after=True,
        button="left",
        steps=10,
        dry_run=False,
        _move_fn=lambda x, y: moved.append((x, y)),
        _click_fn=lambda x, y, b: clicked.append((x, y, b)),
        _sleep_fn=lambda _s: None,
    )
    assert res["ok"] is True and res["clicked"] is True
    assert len(moved) == res["point_count"]
    assert clicked == [(180, 260, "left")]

    typed: list[str] = []
    t_res = HumanMotionExt.human_type_cadence(
        text="Hi, RPA!",
        min_delay_ms=10,
        max_delay_ms=20,
        punctuation_pause_ms=50,
        dry_run=False,
        _type_char_fn=lambda ch: typed.append(ch),
        _sleep_fn=lambda _s: None,
    )
    assert t_res["ok"] is True
    assert "".join(typed) == "Hi, RPA!"
    assert t_res["char_count"] == 8


def test_soap_webservice_and_wsdl_parser() -> None:
    env11 = SoapWebServiceExt.build_soap_envelope(
        operation="QueryInvoice",
        namespace="http://erp.example.com/ws",
        params={"InvoiceNo": "INV-001", "Items": [{"Sku": "A1"}, {"Sku": "B2"}]},
        headers={"AuthToken": "tok-123"},
        soap_version="1.1",
    )
    assert "http://schemas.xmlsoap.org/soap/envelope/" in env11
    assert "<AuthToken>tok-123</AuthToken>" in env11
    assert "<InvoiceNo>INV-001</InvoiceNo>" in env11

    env12 = SoapWebServiceExt.build_soap_envelope(
        operation="Ping",
        namespace="http://erp.example.com/ws",
        soap_version="1.2",
    )
    assert "http://www.w3.org/2003/05/soap-envelope" in env12

    fake_ok_xml = """<?xml version="1.0" encoding="utf-8"?>
    <soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">
      <soap:Body>
        <QueryInvoiceResponse xmlns="http://erp.example.com/ws">
          <Status>PAID</Status>
          <Amount>1280.50</Amount>
        </QueryInvoiceResponse>
      </soap:Body>
    </soap:Envelope>"""
    captured_hdrs: dict[str, str] = {}

    def _fake_post(_url: str, _body: bytes, hdrs: dict[str, str]) -> tuple[int, str]:
        captured_hdrs.update(hdrs)
        return 200, fake_ok_xml

    resp = SoapWebServiceExt.call_soap_service(
        endpoint_url="https://erp.example.com/soap",
        operation="QueryInvoice",
        namespace="http://erp.example.com/ws",
        params={"InvoiceNo": "INV-001"},
        _http_post=_fake_post,
    )
    assert resp["ok"] is True
    assert resp["fault"] is None
    assert resp["body"]["QueryInvoiceResponse"]["Status"] == "PAID"
    assert "SOAPAction" in captured_hdrs

    fault_xml = """<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">
      <soap:Body><soap:Fault><faultcode>soap:Client</faultcode><faultstring>Bad invoice</faultstring></soap:Fault></soap:Body>
    </soap:Envelope>"""
    fault_resp = SoapWebServiceExt.call_soap_service(
        endpoint_url="https://erp.example.com/soap",
        operation="QueryInvoice",
        namespace="http://erp.example.com/ws",
        _http_post=lambda _u, _b, _h: (500, fault_xml),
    )
    assert fault_resp["ok"] is False
    assert fault_resp["fault"]["faultstring"] == "Bad invoice"

    wsdl = """<definitions xmlns="http://schemas.xmlsoap.org/wsdl/"
      xmlns:soap="http://schemas.xmlsoap.org/wsdl/soap/"
      targetNamespace="http://his.example.com/v1">
      <portType name="HisPort">
        <operation name="GetPatient"/>
        <operation name="SubmitClaim"/>
      </portType>
      <service name="HisService">
        <port name="HisPort" binding="tns:HisBinding">
          <soap:address location="https://his.example.com/service.asmx"/>
        </port>
      </service>
    </definitions>"""
    info = SoapWebServiceExt.parse_wsdl_operations(wsdl_xml=wsdl)
    assert info["target_namespace"] == "http://his.example.com/v1"
    assert info["operations"] == ["GetPatient", "SubmitClaim"]
    assert info["endpoints"] == ["https://his.example.com/service.asmx"]


def test_enterprise_global_assets_multi_env_and_encryption(tmp_path: Path) -> None:
    db = tmp_path / "assets.sqlite3"
    store = EnterpriseAssetStore(db_path=db, master_key="unit-test-master-key")

    store.set_asset("api_base", "https://prod.erp.local", value_type="str", env="prod")
    store.set_asset("api_base", "https://dev.erp.local", value_type="str", env="dev")
    store.set_asset("retry_count", 5, value_type="int", env="default")
    store.set_asset("tax_rate", 0.13, value_type="float", env="prod")
    store.set_asset("enable_ocr", True, value_type="bool", env="prod")
    store.set_asset("routing", {"region": "cn-east", "ports": [80, 443]}, value_type="json", env="prod")
    masked = store.set_asset("db_password", "S3cr3t!Pass#2026", value_type="secret", env="prod")
    assert masked["value"] == "***"

    # Verify fallback to default environment
    assert store.get_asset("retry_count", env="staging")["value"] == 5
    assert store.get_asset("api_base", env="dev")["value"] == "https://dev.erp.local"
    assert store.get_asset("tax_rate", env="prod")["value"] == 0.13
    assert store.get_asset("enable_ocr", env="prod")["value"] is True
    assert store.get_asset("routing", env="prod")["value"]["ports"] == [80, 443]
    assert store.get_asset("db_password", env="prod", mask_secret=False)["value"] == "S3cr3t!Pass#2026"

    # Verify ciphertext in raw SQLite row
    conn = sqlite3.connect(str(db))
    raw_val = conn.execute(
        "SELECT raw_value FROM global_assets WHERE env = 'prod' AND name = 'db_password'"
    ).fetchone()[0]
    conn.close()
    assert raw_val.startswith("enc:v1:")
    assert "S3cr3t!Pass#2026" not in raw_val

    # Atomic AssetCenter wrappers
    atomic_db = str(tmp_path / "atomic_assets.sqlite3")
    AssetCenter.set_asset(name="erp_token", value="tok-xyz", value_type="secret", env="prod", db_path=atomic_db)
    assert AssetCenter.get_asset(name="erp_token", env="prod", db_path=atomic_db) == "tok-xyz"
    assert AssetCenter.get_asset(name="missing_key", env="prod", default_value="fallback", db_path=atomic_db) == "fallback"


def test_url_protocol_security_gate_and_video_replay(tmp_path: Path) -> None:
    gate = UrlProtocolSecurityGate(secret_key="phase10-hmac-secret", allowed_flows=["finance_sync"])
    link = gate.build_signed_link(flow_id="finance_sync", params={"month": "2026-12"}, timestamp=1_700_000_000)
    assert link.startswith("astronrpa://run?")

    ok = gate.verify_and_parse(link, now=1_700_000_050)
    assert ok["allowed"] is True
    assert ok["flow_id"] == "finance_sync"
    assert ok["params"] == {"month": "2026-12"}

    # Expired link rejected
    expired = gate.verify_and_parse(link, max_age_seconds=30, now=1_700_000_200)
    assert expired["allowed"] is False and expired["reason"] == "signature_expired"

    # Tampered signature rejected
    tampered = link[:-4] + "0000"
    bad_sig = gate.verify_and_parse(tampered, now=1_700_000_010)
    assert bad_sig["allowed"] is False and bad_sig["reason"] == "signature_mismatch"

    # Non-whitelisted flow rejected
    unlisted = gate.build_signed_link(flow_id="drop_db", timestamp=1_700_000_000)
    blocked = gate.verify_and_parse(unlisted, now=1_700_000_010)
    assert blocked["allowed"] is False and "flow_not_whitelisted" in blocked["reason"]

    reg = gate.render_windows_reg_script(r"C:\Program Files\AstronRPA\AstronRPA.exe")
    assert "HKEY_CURRENT_USER\\Software\\Classes\\astronrpa" in reg
    assert '--open-url \\"%1\\"' in reg

    # Ring-buffer video recorder cap + animated GIF export
    rec = ExecutionVideoRecorder(max_frames=3)
    for color in [(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0)]:
        st = rec.push_frame_bytes("exec_1", _make_png_bytes(color))
    assert st["buffered_frames"] == 3  # ring-buffer capped at 3

    gif_out = tmp_path / "failure_replay.gif"
    exported = rec.export_replay_gif("exec_1", gif_out, frame_duration_ms=200)
    assert exported["ok"] is True
    assert exported["frame_count"] == 3
    assert gif_out.is_file()
    with Image.open(gif_out) as im:
        assert getattr(im, "is_animated", False) is True
        assert getattr(im, "n_frames", 1) == 3


def test_phase10_mcp_tools_and_rest_api_end_to_end(tmp_path: Path) -> None:
    components_dir = Path(__file__).resolve().parents[1] / "components"
    catalog = AtomicCatalogBuilder(components_dir).build()
    for atomic_id in (
        "HumanMotionExt.generate_bezier_trajectory",
        "HumanMotionExt.human_bezier_move_click",
        "HumanMotionExt.human_type_cadence",
        "SoapWebServiceExt.build_soap_envelope",
        "SoapWebServiceExt.call_soap_service",
        "SoapWebServiceExt.parse_wsdl_operations",
        "AssetCenter.get_asset",
        "AssetCenter.set_asset",
    ):
        assert catalog.get(atomic_id) is not None, f"Missing atomic in catalog: {atomic_id}"

    # Verify MCP exposes 62 tools and new tools work
    mcp = LocalMCPServer(catalog=catalog, experience_db=tmp_path / "exp.sqlite3")
    tools_resp = mcp.handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    tool_names = {t["name"] for t in tools_resp["result"]["tools"]}
    assert len(tool_names) >= 62
    assert {"astron_asset_manage", "astron_url_link_sign"}.issubset(tool_names)

    asset_db = str(tmp_path / "mcp_assets.sqlite3")
    set_r = mcp.call_tool(
        "astron_asset_manage",
        {"action": "set", "name": "shop_id", "value": "S-99", "env": "prod", "db_path": asset_db},
    )["structuredContent"]
    assert set_r["ok"] is True
    list_r = mcp.call_tool(
        "astron_asset_manage", {"action": "list", "env": "prod", "db_path": asset_db}
    )["structuredContent"]
    assert list_r["count"] == 1

    sign_r = mcp.call_tool(
        "astron_url_link_sign",
        {"action": "sign", "flow_id": "daily_sync", "params": {"a": 1}, "secret_key": "k1"},
    )["structuredContent"]
    ver_r = mcp.call_tool(
        "astron_url_link_sign",
        {"action": "verify", "url": sign_r["url"], "secret_key": "k1"},
    )["structuredContent"]
    assert ver_r["allowed"] is True and ver_r["flow_id"] == "daily_sync"

    # Verify all 8 new FastAPI REST routes
    app = create_standalone_app(tmp_path / "ws", components_dir=components_dir, catalog=catalog)
    client = TestClient(app)

    r_set = client.post(
        "/local-api/v1/assets/set",
        json={"name": "erp_key", "value": "sec-123", "value_type": "secret", "env": "prod"},
    )
    assert r_set.status_code == 200 and r_set.json()["asset"]["value"] == "***"
    r_list = client.get("/local-api/v1/assets/list")
    assert r_list.status_code == 200 and r_list.json()["count"] == 1
    r_get = client.post("/local-api/v1/assets/get", json={"name": "erp_key", "env": "prod", "mask_secret": False})
    assert r_get.status_code == 200 and r_get.json()["asset"]["value"] == "sec-123"
    r_del = client.post("/local-api/v1/assets/delete", json={"name": "erp_key", "env": "prod"})
    assert r_del.status_code == 200 and r_del.json()["deleted"] is True

    r_sign = client.post("/local-api/v1/url-protocol/sign", json={"flow_id": "order_bot", "params": {"n": 2}})
    assert r_sign.status_code == 200 and r_sign.json()["url"].startswith("astronrpa://run?")
    r_ver = client.post("/local-api/v1/url-protocol/verify", json={"url": r_sign.json()["url"]})
    assert r_ver.status_code == 200 and r_ver.json()["allowed"] is True

    b64_red = base64.b64encode(_make_png_bytes((220, 40, 40))).decode("ascii")
    b64_blue = base64.b64encode(_make_png_bytes((40, 40, 220))).decode("ascii")
    assert client.post("/local-api/v1/executions/video/push-frame", json={"execution_id": "ex99", "image_b64": b64_red}).status_code == 200
    assert client.post("/local-api/v1/executions/video/push-frame", json={"execution_id": "ex99", "image_b64": b64_blue}).status_code == 200
    r_gif = client.post("/local-api/v1/executions/video/export-gif", json={"execution_id": "ex99"})
    assert r_gif.status_code == 200 and r_gif.json()["ok"] is True and r_gif.json()["frame_count"] == 2
