"""Phase 26: Financial/Securities Trading Calendar, GB/T 32918 SM2 Crypto, Input Method Switcher, Error Translator & OSD Status Banner tests."""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPONENTS_DIR = REPO_ROOT / "engine" / "components"


def test_financial_trading_calendar_distinguishes_ashare_and_bank():
    from astronverse.dataprocess.trading_calendar_ext import TradingCalendarExt

    # 2026-02-14 is Saturday (statutory adjusted workday for Spring Festival!)
    # A-share market is CLOSED on weekends even on adjusted workdays; CN_BANK is OPEN!
    a_sat = TradingCalendarExt.is_trading_day(date_value="2026-02-14", market="CN_A")
    b_sat = TradingCalendarExt.is_trading_day(date_value="2026-02-14", market="CN_BANK")
    assert a_sat["is_trading_day"] is False
    assert b_sat["is_trading_day"] is True

    # 2026-02-13 (Fri) -> T+1 on CN_A jumps over Spring Festival (2026-02-15..2026-02-23) to 2026-02-24 (Tue)!
    t_plus_1 = TradingCalendarExt.get_offset_trading_day(date_value="2026-02-13", offset_days=1, market="CN_A")
    assert t_plus_1["target_date"] == "2026-02-24"

    # T-1 from 2026-02-24 goes back to 2026-02-13
    t_minus_1 = TradingCalendarExt.get_offset_trading_day(date_value="2026-02-24", offset_days=-1, market="CN_A")
    assert t_minus_1["target_date"] == "2026-02-13"

    # Count trading days in 2026-02-13 .. 2026-02-25 -> 2026-02-13, 2026-02-24, 2026-02-25 (3 days)
    cnt = TradingCalendarExt.count_trading_days(start_date="2026-02-13", end_date="2026-02-25", market="CN_A")
    assert cnt["count"] == 3 and cnt["trading_days"] == ["2026-02-13", "2026-02-24", "2026-02-25"]

    # Custom special days (interest settlement dates)
    sp = TradingCalendarExt.get_n_special_days_later(
        date_value="2026-03-01",
        special_days=["2026-03-20", "2026-06-20", "2026-09-20", "2026-12-20"],
        n=2,
    )
    assert sp["target_date"] == "2026-06-20"


def test_sm2_keygen_sign_verify_and_tamper_rejection():
    from astronverse.encrypt.gm_crypto_ext import GmCryptoExt

    kp = GmCryptoExt.sm2_generate_keypair()
    assert len(kp["private_key_hex"]) == 64
    assert kp["public_key_hex"].startswith("04") and len(kp["public_key_hex"]) == 130

    msg = "星辰RPA金融对账凭证#20261229"
    sig = GmCryptoExt.sm2_sign(message=msg, private_key_hex=kp["private_key_hex"])
    assert len(sig["signature_hex"]) == 128

    ok = GmCryptoExt.sm2_verify(message=msg, signature_hex=sig["signature_hex"], public_key_hex=kp["public_key_hex"])
    assert ok["valid"] is True

    tampered = GmCryptoExt.sm2_verify(message=msg + "!", signature_hex=sig["signature_hex"], public_key_hex=kp["public_key_hex"])
    assert tampered["valid"] is False


def test_input_method_error_translator_and_status_banner():
    from astronverse.input.input_method_ext import InputMethodExt
    from astronverse.runner.error_translator import ErrorTranslator, StatusBannerState
    from astronverse.runner.turn_ledger import ErrorEnvelope

    cur = InputMethodExt.get_current_input_method()
    assert "platform" in cur and isinstance(cur["is_english"], bool)
    lst = InputMethodExt.list_input_methods()
    assert "layouts" in lst and isinstance(lst["layouts"], list)
    sw = InputMethodExt.switch_to_english_ime()
    assert sw["switched"] is True

    # ErrorTranslator bilingual diagnosis
    tr1 = ErrorTranslator.translate("PermissionError: [WinError 5] Access is denied: 'report.xlsx'", lang="zh_CN")
    assert tr1["matched"] is True and tr1["error_code"] == "E_PERMISSION_DENIED"
    assert "Excel/WPS" in tr1["friendly_message"]

    tr2 = ErrorTranslator.translate("TimeoutError: Timeout 30000ms exceeded waiting for selector", lang="en_US")
    assert tr2["matched"] is True and tr2["retryable"] is True
    assert "timed out" in tr2["friendly_message"].lower()

    # Friendly ErrorEnvelope integration
    env = ErrorEnvelope.from_exception_friendly(PermissionError("Access is denied: finance.xlsx"))
    assert "friendly_message" in env and "Excel/WPS" in env["friendly_message"]

    # OSD StatusBannerState
    up = StatusBannerState.update(title="正在下载银行回单", subtitle="第 3/10 家银行", progress_pct=30)
    assert up["visible"] is True and up["progress_pct"] == 30
    assert StatusBannerState.get()["title"] == "正在下载银行回单"
    assert StatusBannerState.clear()["visible"] is False


def test_phase26_local_api_and_mcp_tools(tmp_path: Path):
    from astronverse.local_mcp.catalog import AtomicCatalogBuilder
    from astronverse.local_mcp.server import LocalMCPServer
    from astronverse.runner.api import create_standalone_app
    from fastapi.testclient import TestClient

    catalog = AtomicCatalogBuilder(COMPONENTS_DIR).build()
    assert catalog.total_count >= 1678

    app = create_standalone_app(workspace_dir=tmp_path / "ws", catalog=catalog, api_token="p26-tok")
    client = TestClient(app)
    hdrs = {"x-astron-token": "p26-tok"}

    r_cal = client.post(
        "/local-api/v1/finance/trading-calendar",
        headers=hdrs,
        json={"action": "offset", "date_value": "2026-02-13", "offset_days": 1, "market": "CN_A"},
    )
    assert r_cal.status_code == 200 and r_cal.json()["target_date"] == "2026-02-24"

    r_kp = client.post("/local-api/v1/crypto/sm2", headers=hdrs, json={"action": "keygen"})
    assert r_kp.status_code == 200 and r_kp.json()["public_key_hex"].startswith("04")

    assert client.post("/local-api/v1/input/ime", headers=hdrs, json={"action": "current"}).status_code == 200

    r_tr = client.post(
        "/local-api/v1/diagnostics/translate-error",
        headers=hdrs,
        json={"error_text": "SMTPAuthenticationError: 535 Authentication failed"},
    )
    assert r_tr.status_code == 200 and r_tr.json()["error_code"] == "E_SMTP_AUTH"

    r_bn = client.post(
        "/local-api/v1/runtime/status-banner",
        headers=hdrs,
        json={"action": "update", "title": "自动对账中", "progress_pct": 80},
    )
    assert r_bn.status_code == 200 and r_bn.json()["progress_pct"] == 80
    client.post("/local-api/v1/runtime/status-banner", headers=hdrs, json={"action": "clear"})

    mcp = LocalMCPServer(catalog=catalog)
    tools = {t["name"] for t in mcp.handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]}
    for expected in ("astron_trading_calendar", "astron_sm2_crypto", "astron_input_method", "astron_translate_error"):
        assert expected in tools

    m_cal = mcp.call_tool("astron_trading_calendar", {"action": "is_trading_day", "date_value": "2026-02-14", "market": "CN_A"})
    assert m_cal["isError"] is False and m_cal["structuredContent"]["is_trading_day"] is False
    m_tr = mcp.call_tool("astron_translate_error", {"error_text": "BadZipFile: File is not a zip file"})
    assert m_tr["isError"] is False and m_tr["structuredContent"]["error_code"] == "E_EXCEL_CORRUPT"
