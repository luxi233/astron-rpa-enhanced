"""End-to-end clean-room tests for the 6 AstronRPA enhancement tracks."""

from __future__ import annotations

import base64
import json
import threading
import urllib.request
from pathlib import Path
from typing import Any

import openpyxl
from PIL import Image


def test_1_three_im_long_connection_bots() -> None:
    from astronverse.feishu.ws_trigger import FeishuStream, FeishuStreamRouter
    from astronverse.runner.im_bot_triggers import IMBotTriggerManager
    from astronverse.wecom.aibot_ws import WeComBotStream, WeComBotWsRouter, build_subscribe_frame

    # WeCom frame helpers & router
    sub = build_subscribe_frame("bot_01", "sec_01")
    assert sub["cmd"] == "aibot_subscribe"
    assert sub["body"] == {"bot_id": "bot_01", "secret": "sec_01"}

    wecom_frame = {
        "cmd": "aibot_msg_callback",
        "headers": {"req_id": "req_123"},
        "body": {
            "msgid": "m1",
            "chatid": "c1",
            "msgtype": "text",
            "text": {"content": "/run report_daily"},
            "from": {"userid": "zhangsan"},
        },
    }
    parsed = WeComBotStream.parse_aibot_event(wecom_frame)
    assert parsed["text"] == "/run report_daily"
    assert parsed["sender_id"] == "zhangsan"

    reply = WeComBotStream.build_stream_reply(
        content="执行完成",
        template_card=WeComBotStream.build_template_card(
            title="报表结果",
            description="已完成 120 条",
            buttons=[{"text": "查看", "key": "open"}],
        ),
    )
    assert reply["msgtype"] == "stream_with_template_card"
    assert reply["template_card"]["card_type"] == "button_interaction"

    router = WeComBotWsRouter()
    seen: list[str] = []
    router.on("*", lambda ev: seen.append(ev["text"]))
    router.dispatch(wecom_frame)
    assert seen == ["/run report_daily"]

    # Feishu event normalization
    fs_evt = {
        "event": {
            "sender": {"sender_id": {"open_id": "ou_abc"}},
            "message": {
                "message_id": "om_1",
                "chat_id": "oc_1",
                "message_type": "text",
                "content": json.dumps({"text": "/run sync_orders"}),
                "mentions": [{"name": "AstronBot"}],
            },
        }
    }
    fs_parsed = FeishuStream.parse_im_message_event(fs_evt)
    assert fs_parsed["text"] == "/run sync_orders"
    assert fs_parsed["sender_open_id"] == "ou_abc"
    assert fs_parsed["mentions"] == ["AstronBot"]

    fs_router = FeishuStreamRouter()
    fs_hits: list[str] = []
    fs_router.on("im.message.receive_v1", lambda ev: fs_hits.append(ev["text"]))
    fs_router.dispatch("im.message.receive_v1", fs_evt)
    assert fs_hits == ["/run sync_orders"]

    # Unified 3-IM Bot Manager dispatch
    dispatched: list[tuple[str, dict[str, Any], str]] = []
    mgr = IMBotTriggerManager(dispatch_fn=lambda fid, params, ttype: (dispatched.append((fid, params, ttype)) or {"status": "success"}))
    bot_wc = mgr.create_bot("wecom", "企微报数", "flow_report", "bot_1", "secret_1", keyword_prefix="/run")
    bot_fs = mgr.create_bot("feishu", "飞书同步", "flow_sync", "cli_1", "secret_2", keyword_prefix="/run")
    bot_dt = mgr.create_bot("dingtalk", "钉钉审批", "flow_audit", "dt_1", "secret_3", keyword_prefix="/run")

    assert len(mgr.list_bots()) == 3
    res_skip = mgr.handle_incoming_event(bot_wc["bot_trigger_id"], {"text": "hello"})
    assert res_skip["matched"] is False

    res_wc = mgr.handle_incoming_event(bot_wc["bot_trigger_id"], wecom_frame)
    res_fs = mgr.handle_incoming_event(bot_fs["bot_trigger_id"], fs_evt)
    res_dt = mgr.handle_incoming_event(bot_dt["bot_trigger_id"], {"text": {"content": "/run audit_01"}, "senderNick": "李四"})
    assert res_wc["matched"] and res_wc["command_arg"] == "report_daily"
    assert res_fs["matched"] and res_fs["command_arg"] == "sync_orders"
    assert res_dt["matched"] and res_dt["command_arg"] == "audit_01"
    assert [d[2] for d in dispatched] == ["im_wecom", "im_feishu", "im_dingtalk"]


def test_2_standalone_exe_local_http_microservice(tmp_path: Path) -> None:
    from astronverse.runner.packager import build_standalone_exe_bundle
    from astronverse.runner.standalone_http import StandaloneExecutionService, create_standalone_http_server

    flow_dir = tmp_path / "src_flow"
    flow_dir.mkdir()
    (flow_dir / "meta.json").write_text(json.dumps({"flow_id": "demo_rpc", "name": "DemoRPC"}), encoding="utf-8")
    (flow_dir / "main.py").write_text(
        "def main(init_params=None):\n"
        "    params = init_params or {}\n"
        "    return {'_run_result': True, 'echo': params.get('msg', ''), 'doubled': int(params.get('n', 0)) * 2}\n",
        encoding="utf-8",
    )

    bundle = build_standalone_exe_bundle(flow_dir=flow_dir, output_dir=tmp_path / "out", app_name="DemoRPC")
    bundle_dir = Path(bundle["bundle_dir"])
    assert (bundle_dir / "standalone_http.py").is_file()
    assert (bundle_dir / "api_document.html").is_file()
    assert (bundle_dir / "requirements.lock").is_file()

    svc = StandaloneExecutionService(bundle_root=bundle_dir, app_name="DemoRPC", token="tok_secret")
    httpd = create_standalone_http_server(svc, host="127.0.0.1", port=0)
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    try:
        # 1) HTML doc page
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api_document.html") as r:
            html = r.read().decode("utf-8")
            assert "POST /script/run" in html

        # 2) File upload (rename + error) & delete
        def _post(path: str, body: dict[str, Any]) -> dict[str, Any]:
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}{path}",
                data=json.dumps(body).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req) as resp:
                return json.loads(resp.read().decode("utf-8"))

        up1 = _post("/file/upload", {"token": "tok_secret", "filename": "a.txt", "content_b64": base64.b64encode(b"hi").decode()})
        assert up1["result"] is True and up1["data"]["filename"] == "a.txt"
        up2 = _post("/file/upload", {"token": "tok_secret", "filename": "a.txt", "content_b64": base64.b64encode(b"hi2").decode(), "exist_action": "error"})
        assert up2["result"] is False and up2["code"] == 10011
        up3 = _post("/file/upload", {"token": "tok_secret", "filename": "a.txt", "content_b64": base64.b64encode(b"hi3").decode(), "exist_action": "rename"})
        assert up3["result"] is True and up3["data"]["filename"] == "a (1).txt"
        del_r = _post("/file/delete", {"token": "tok_secret", "filename": "a (1).txt"})
        assert del_r["result"] is True

        # 3) Synchronous waitfinish + initparam + retparam
        run_r = _post(
            "/script/run",
            {
                "token": "tok_secret",
                "initparam": [{"msg": "hello_astron"}, {"n": 21}],
                "waitfinish": True,
                "retparam": ["_run_result", "echo", "doubled"],
            },
        )
        assert run_r["result"] is True
        assert run_r["retparam"]["retparam"] == {"_run_result": True, "echo": "hello_astron", "doubled": 42}

        # 4) Status query
        st = _post("/script/status", {"token": "tok_secret", "identify": run_r["identify"]})
        assert st["result"] is True and st["data"]["status_code"] == 1
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_3_offline_ddddocr_and_multi_engine_ocr(tmp_path: Path) -> None:
    from astronverse.verifycode.captcha_ext import CaptchaExt
    from astronverse.vision.offline_ocr import OfflineOCR

    img_path = tmp_path / "cap.png"
    Image.new("RGB", (120, 40), (255, 255, 255)).save(img_path)

    cap_res = CaptchaExt.recognize_offline_ddddocr(str(img_path), _classifier=lambda b: "9K2M")
    assert cap_res == {"success": True, "code": "9K2M", "engine": "ddddocr"}

    det_res = CaptchaExt.detect_click_targets_ddddocr(str(img_path), _detector=lambda b: [[10, 10, 30, 30], [50, 10, 70, 30]])
    assert det_res["count"] == 2
    assert det_res["points"][0]["x"] == 20 and det_res["points"][1]["x"] == 60

    # Multi-engine auto-fallback: rapidocr fails -> falls back to wechat_ocr
    def _fail_rapid(_img: Any) -> tuple[Any, Any]:
        raise RuntimeError("rapid unavailable")

    def _mock_wechat(_p: str, _o: str, _w: str) -> dict[str, Any]:
        return {"ocrResult": [{"text": "发票代码12345", "rate": 0.99, "location": {"left": 5, "top": 5, "right": 85, "bottom": 25}}]}

    res = OfflineOCR.recognize_image_multi_engine(
        str(img_path),
        engine="auto",
        _rapid_engine=_fail_rapid,
        _wechat_runner=_mock_wechat,
    )
    assert res["engine"] == "wechat_ocr"
    assert "发票代码12345" in res["text"]


def test_4_ast_third_party_pruning_rules() -> None:
    from astronverse.runner.packager import build_locked_requirements, compute_prunable_third_party_dirs

    prunable = compute_prunable_third_party_dirs({"excel"}, ["openpyxl"])
    assert "playwright" in prunable
    assert "cv2" in prunable
    assert "fitz" in prunable
    assert "openpyxl" not in prunable

    lock_txt = build_locked_requirements(["openpyxl", "requests"])
    assert "openpyxl==" in lock_txt
    assert "requests==" in lock_txt


def test_5_network_pdf_photoshop_expansions(tmp_path: Path) -> None:
    from astronverse.network.curl_storage_ext import CurlStorageExt
    from astronverse.pdf.pdf_ext import PdfExt
    from astronverse.photoshop.photoshop_ext import PhotoshopExt

    # Network cURL parser
    curl_cmd = (
        "curl 'https://api.example.com/v1/orders' \\\n"
        "  -H 'Authorization: Bearer xyz' \\\n"
        "  -H 'Content-Type: application/json' \\\n"
        "  -b 'sid=abc; theme=dark' \\\n"
        "  --data-raw '{\"page\": 1}'"
    )
    parsed = CurlStorageExt.parse_curl_command(curl_cmd)
    assert parsed["method"] == "POST"
    assert parsed["url"] == "https://api.example.com/v1/orders"
    assert parsed["headers"]["Authorization"] == "Bearer xyz"
    assert parsed["cookies"] == {"sid": "abc", "theme": "dark"}
    assert parsed["json_body"] == {"page": 1}

    # PDF encrypt -> decrypt & bookmarks roundtrip
    from pypdf import PdfWriter

    src_pdf = tmp_path / "sample.pdf"
    w = PdfWriter()
    w.add_blank_page(width=300, height=400)
    w.add_blank_page(width=300, height=400)
    with open(src_pdf, "wb") as fh:
        w.write(fh)

    enc_pdf = tmp_path / "enc.pdf"
    dec_pdf = tmp_path / "dec.pdf"
    toc_pdf = tmp_path / "toc.pdf"
    PdfExt.encrypt_pdf(pdf_path=str(src_pdf), output_path=str(enc_pdf), user_password="pw123")
    PdfExt.decrypt_pdf(pdf_path=str(enc_pdf), output_path=str(dec_pdf), password="pw123")
    assert dec_pdf.is_file()

    PdfExt.set_bookmarks(
        pdf_path=str(dec_pdf),
        output_path=str(toc_pdf),
        bookmarks=[{"level": 1, "title": "第一章", "page": 1}, {"level": 1, "title": "第二章", "page": 2}],
    )
    bms = PdfExt.get_bookmarks(pdf_path=str(toc_pdf))
    assert len(bms) == 2
    assert bms[0]["title"] == "第一章"

    seal = tmp_path / "seal.png"
    Image.new("RGBA", (60, 60), (220, 30, 30, 180)).save(seal)
    stamped_pdf = tmp_path / "stamped.pdf"
    PdfExt.add_image_stamp(
        pdf_path=str(toc_pdf),
        output_path=str(stamped_pdf),
        stamp_image_path=str(seal),
        page_numbers="1",
    )
    assert stamped_pdf.is_file()

    # Photoshop Action + Smart Object + Batch Web Export (mock COM doc)
    actions_called: list[tuple[str, str]] = []
    replaced_paths: list[str] = []
    saved_files: list[str] = []

    class _MockApp:
        def doAction(self, name: str, aset: str) -> None:
            actions_called.append((name, aset))

    class _MockLayer:
        def __init__(self, name: str) -> None:
            self.name = name
            self.visible = True

        def replace_contents(self, p: str) -> None:
            replaced_paths.append(p)

    class _MockDoc:
        name = "banner.psd"
        application = _MockApp()
        artLayers = [_MockLayer("主图")]
        layerSets: list[Any] = []
        activeLayer: Any = None

        def saveAs(self, path: str, opts: dict[str, Any], as_copy: bool) -> None:
            saved_files.append(path)
            Image.new("RGB", (20, 20), (10, 20, 30)).save(path, format="PNG")

    img = tmp_path / "sku.png"
    Image.new("RGB", (20, 20), (200, 100, 50)).save(img)
    doc = _MockDoc()
    assert PhotoshopExt.play_action(doc_or_app=doc, action_name="锐化", action_set="默认动作") is True
    assert actions_called == [("锐化", "默认动作")]
    assert PhotoshopExt.replace_smart_object_contents(doc=doc, layer_name="主图", replacement_image_path=str(img)) is True
    assert replaced_paths == [str(img.resolve())]
    outs = PhotoshopExt.batch_export_web_images(
        doc=doc,
        output_dir=str(tmp_path / "web_out"),
        image_format="webp",
        layer_names=["主图"],
    )
    assert len(outs) == 1 and outs[0].endswith(".webp") and Path(outs[0]).is_file()


def test_6_mcp_flow_patterns_and_excel_datatable_probes(tmp_path: Path) -> None:
    from astronverse.local_mcp.server import LocalMCPServer

    srv = LocalMCPServer()
    # Pattern search
    pats_resp = srv.call_tool("astron_flow_patterns", {"query": "发票 pdf", "limit": 3})
    assert pats_resp["isError"] is False
    pats = pats_resp["structuredContent"]
    assert pats["total_available"] >= 15
    assert pats["count"] >= 1

    # Live Excel workbook probe
    xlsx = tmp_path / "orders.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "订单明细"
    ws.append(["订单号", "金额", "客户"])
    ws.append(["ORD-001", 199.5, "张三"])
    ws.append(["ORD-002", 320.0, "李四"])
    wb.save(xlsx)

    excel_resp = srv.call_tool("astron_excel_inspect", {"file_path": str(xlsx), "max_rows": 5})
    assert excel_resp["isError"] is False
    excel_info = excel_resp["structuredContent"]
    assert excel_info["active_sheet"] == "订单明细"
    assert excel_info["headers"] == ["订单号", "金额", "客户"]
    assert excel_info["column_types"]["金额"] == "float"
    assert excel_info["row_count"] == 3

    # Live DataTable JSON probe
    dt_json = tmp_path / "dt.json"
    dt_json.write_text(json.dumps({"columns": ["sku", "qty"], "rows": [["A1", 10], ["B2", 20]]}), encoding="utf-8")
    dt_resp = srv.call_tool("astron_datatable_inspect", {"file_path": str(dt_json)})
    assert dt_resp["isError"] is False
    dt_info = dt_resp["structuredContent"]
    assert dt_info["columns"] == ["sku", "qty"]
    assert dt_info["row_count"] == 2
