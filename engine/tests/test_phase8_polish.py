"""Phase 8 final polish unit tests: transactional resource snapshots, UAC manifest/close_ask, workspace settings, LLM model test, token estimator & AI sessions."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from astronverse.local_mcp.catalog import AtomicCatalogBuilder
from astronverse.local_mcp.server import LocalMCPServer
from astronverse.runner.api import create_standalone_app
from astronverse.runner.packager import build_standalone_exe_bundle
from astronverse.runner.polish_ops import (
    AIChatSessionStore,
    ResourceTransactionManager,
    WorkspaceSettingsStore,
    estimate_text_tokens,
    test_llm_model_connectivity as probe_llm_connectivity,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPONENTS_DIR = REPO_ROOT / "engine" / "components"


def test_resource_transaction_commit_and_rollback(tmp_path):
    root = tmp_path / "res"
    root.mkdir()
    existing = root / "dialog.html"
    existing.write_text("<h1>Original</h1>", encoding="utf-8")

    txm = ResourceTransactionManager(root)
    # 1. Stage overwrite + new file, then ROLLBACK -> original restored & new file removed
    tx1 = txm.begin("rollback_test")
    txm.stage_write(tx1["transaction_id"], "dialog.html", "<h1>Broken</h1>")
    txm.stage_write(tx1["transaction_id"], "extra.js", "console.log(1)")
    assert existing.read_text(encoding="utf-8") == "<h1>Broken</h1>"
    assert (root / "extra.js").is_file()

    rb = txm.rollback(tx1["transaction_id"])
    assert rb["status"] == "ROLLED_BACK" and rb["restored_count"] == 2
    assert existing.read_text(encoding="utf-8") == "<h1>Original</h1>"
    assert not (root / "extra.js").exists()
    assert not Path(tx1["backup_dir"]).exists()

    # 2. Stage & COMMIT -> persists and cleans up backup dir
    tx2 = txm.begin("commit_test")
    txm.stage_write(tx2["transaction_id"], "dialog.html", "<h1>V2</h1>")
    cm = txm.commit(tx2["transaction_id"])
    assert cm["status"] == "COMMITTED"
    assert existing.read_text(encoding="utf-8") == "<h1>V2</h1>"
    assert not Path(tx2["backup_dir"]).exists()


def test_packager_uac_manifest_and_close_ask(tmp_path):
    flow_dir = tmp_path / "sample_flow"
    flow_dir.mkdir()
    (flow_dir / "main.py").write_text("def main():\n    return {'ok': True}\n", encoding="utf-8")
    (flow_dir / "meta.json").write_text(json.dumps({"id": "uac_demo", "name": "UACDemo"}), encoding="utf-8")

    out = build_standalone_exe_bundle(
        flow_dir=flow_dir,
        output_dir=tmp_path / "out",
        app_name="AdminBot",
        run_as_admin=True,
        close_ask=True,
        delay_seconds=5,
        finish_exit=True,
        compile_exe=False,
    )
    bdir = Path(out["bundle_dir"])
    uac_file = bdir / "AdminBot.exe.manifest"
    assert uac_file.is_file()
    assert "requireAdministrator" in uac_file.read_text(encoding="utf-8")
    ini_txt = (bdir / "start.ini").read_text(encoding="utf-8")
    assert "close_ask=true" in ini_txt
    assert "delay_seconds=5" in ini_txt
    assert "run_as_admin=true" in ini_txt


def test_workspace_settings_ai_sessions_tokens_and_mcp_api(tmp_path):
    ws_store = WorkspaceSettingsStore(tmp_path / "settings.json")
    updated = ws_store.update({"auto_save_interval_sec": 30, "debug_minimize_window": False})
    assert updated["auto_save_interval_sec"] == 30 and updated["debug_minimize_window"] is False
    pf = ws_store.preflight_data_path(str(tmp_path / "new_data_dir"))
    assert pf["safe_to_migrate"] is True

    sess_store = AIChatSessionStore(tmp_path / "sessions.sqlite3")
    s1 = sess_store.create("发票助手", model="gpt-4o")
    assert len(sess_store.list_sessions()) == 1
    s1_ren = sess_store.rename(s1["session_id"], "财务月结助手")
    assert s1_ren["title"] == "财务月结助手"
    assert sess_store.delete(s1["session_id"]) is True

    tok = estimate_text_tokens("星辰 RPA 自动化处理 100 份财务报表 Excel")
    assert tok["estimated_tokens"] > 10 and tok["cjk_chars"] > 10
    ping = probe_llm_connectivity("https://api.openai.com/v1", dry_run=True)
    assert ping["ok"] is True and ping["probe_url"].endswith("/models")

    # MCP tools (now >= 57)
    catalog = AtomicCatalogBuilder(COMPONENTS_DIR).build()
    server = LocalMCPServer(catalog=catalog, experience_db=tmp_path / "exp.sqlite3")
    tools = server.handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
    assert len(tools) >= 57
    assert not server.call_tool("astron_text_token_count", {"text": "Hello 星辰RPA"})["isError"]
    b_res = server.call_tool("astron_resource_tx", {"action": "begin", "label": "mcp_tx"})
    assert not b_res["isError"]
    tx_id = b_res["structuredContent"]["transaction_id"]
    assert not server.call_tool("astron_resource_tx", {"action": "stage_write", "transaction_id": tx_id, "relative_path": "a.txt", "content": "hi"})["isError"]
    assert not server.call_tool("astron_resource_tx", {"action": "rollback", "transaction_id": tx_id})["isError"]

    # All 13 new FastAPI routes end-to-end
    app = create_standalone_app(tmp_path / "ws", components_dir=COMPONENTS_DIR)
    client = TestClient(app)

    tx_id2 = client.post("/local-api/v1/resources/tx/begin", json={"label": "api"}).json()["transaction_id"]
    assert client.post("/local-api/v1/resources/tx/stage", json={"transaction_id": tx_id2, "relative_path": "x.html", "content": "<p>ok</p>"}).json()["ok"] is True
    assert client.post("/local-api/v1/resources/tx/commit", json={"transaction_id": tx_id2}).json()["status"] == "COMMITTED"

    tx_id3 = client.post("/local-api/v1/resources/tx/begin", json={"label": "api_rb"}).json()["transaction_id"]
    assert client.post("/local-api/v1/resources/tx/rollback", json={"transaction_id": tx_id3}).json()["status"] == "ROLLED_BACK"

    assert client.get("/local-api/v1/settings/workspace").json()["ok"] is True
    assert client.post("/local-api/v1/settings/workspace", json={"auto_save_interval_sec": 45}).json()["settings"]["auto_save_interval_sec"] == 45
    assert client.post("/local-api/v1/settings/data-path/preflight", json={"target_path": str(tmp_path / "d")}).json()["safe_to_migrate"] is True

    assert client.post("/local-api/v1/llm/model-test", json={"base_url": "https://api.openai.com/v1", "dry_run": True}).json()["ok"] is True
    assert client.post("/local-api/v1/llm/text/count", json={"text": "测试文本"}).json()["estimated_tokens"] >= 3

    created_s = client.post("/local-api/v1/ai/sessions/create", json={"title": "Demo"}).json()["session"]
    assert client.get("/local-api/v1/ai/sessions/list").json()["count"] == 1
    assert client.post("/local-api/v1/ai/sessions/rename", json={"session_id": created_s["session_id"], "title": "Renamed"}).json()["session"]["title"] == "Renamed"
    assert client.post("/local-api/v1/ai/sessions/delete", json={"session_id": created_s["session_id"]}).json()["deleted"] is True


def test_wecom_aibot_media_decrypt_and_card_update(tmp_path):
    import base64
    import os
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    from astronverse.wecom.aibot_ws import WeComBotStream, WeComWsCmd, parse_aibot_frame

    raw_key = os.urandom(32)
    aes_key_b64 = base64.b64encode(raw_key).decode("ascii").rstrip("=")
    plaintext = b"INV-2026-EXCEL-BINARY-PAYLOAD"
    pad_len = 16 - (len(plaintext) % 16)
    padded = plaintext + bytes([pad_len]) * pad_len
    enc = Cipher(algorithms.AES(raw_key), modes.CBC(raw_key[:16])).encryptor()
    ciphertext = enc.update(padded) + enc.finalize()

    out_file = tmp_path / "invoice.bin"
    res = WeComBotStream.download_and_decrypt_media(
        media_url="https://wecom.example/media/1",
        aes_key=aes_key_b64,
        output_path=str(out_file),
        _http_get=lambda _u: ciphertext,
    )
    assert res["ok"] is True
    assert out_file.read_bytes() == plaintext

    parsed = parse_aibot_frame(
        {
            "cmd": WeComWsCmd.MSG_CALLBACK,
            "headers": {"req_id": "r1"},
            "body": {"msgtype": "file", "file": {"url": "https://wecom.example/f1", "aeskey": aes_key_b64, "filename": "a.xlsx"}},
        }
    )
    assert len(parsed["media"]) == 1 and parsed["media"][0]["filename"] == "a.xlsx"

    upd = WeComBotStream.build_update_template_card_frame(
        req_id="r1",
        template_card={"card_type": "text_notice", "main_title": {"title": "已完成"}},
        userids=["u1"],
    )
    assert upd["cmd"] == WeComWsCmd.RESPOND_UPDATE
    assert upd["body"]["response_type"] == "update_template_card"
    assert upd["body"]["userids"] == ["u1"]
