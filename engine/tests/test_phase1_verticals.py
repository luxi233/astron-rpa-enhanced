"""Unit & integration tests for Phase 1 upgrades (EmailExt, DesktopIMExt, EcommerceExt, FinanceExt, Vue wiring)."""

from __future__ import annotations

import glob
import os
import re
from pathlib import Path

from PIL import Image


def test_email_ext_html_cid_and_eml_roundtrip(tmp_path: Path) -> None:
    from astronverse.email.email_ext import EmailExt

    img = tmp_path / "logo.png"
    Image.new("RGB", (20, 20), (10, 120, 220)).save(img)
    att = tmp_path / "report.txt"
    att.write_text("Q4 summary", encoding="utf-8")
    eml_out = tmp_path / "sent.eml"

    res = EmailExt.send_html_email(
        smtp_host="smtp.example.com",
        smtp_port=465,
        username="bot@example.com",
        password="secret",
        to_addrs=["alice@example.com", "bob@example.com"],
        cc_addrs="boss@example.com",
        subject="财务日报测试",
        html_body='<h1>日报</h1><img src="cid:logo_img" />',
        attachments=[str(att)],
        inline_images={"logo_img": str(img)},
        _dry_run_eml_path=str(eml_out),
    )
    assert res["ok"] is True
    assert eml_out.is_file()
    assert res["attachments"] == ["report.txt"]

    extract_dir = tmp_path / "extracted"
    parsed = EmailExt.parse_eml_file(eml_path=str(eml_out), extract_attachments_dir=str(extract_dir))
    assert parsed["subject"] == "财务日报测试"
    assert "日报" in parsed["html"]
    assert len(parsed["extracted_files"]) == 1
    assert Path(parsed["extracted_files"][0]).read_text(encoding="utf-8") == "Q4 summary"


def test_desktop_im_ext_unread_messages_batch_and_rules(tmp_path: Path) -> None:
    from astronverse.im_desktop.im_desktop_ext import DesktopIMExt

    unread = DesktopIMExt.detect_unread_chats(
        app_name="wechat",
        _ui_items=[
            {"name": "财务群 3条未读"},
            {"name": "老板 [2]"},
            {"name": "文件传输助手"},
        ],
    )
    assert len(unread) == 2
    assert unread[0]["unread_count"] == 3
    assert unread[1]["unread_count"] == 2

    msgs = DesktopIMExt.read_recent_messages(
        app_name="wechat",
        limit=2,
        _raw_lines=["张三: 你好", "李四: 发票已发", "王五: 收到确认"],
    )
    assert len(msgs) == 2
    assert msgs[0]["sender"] == "李四"
    assert msgs[1]["content"] == "收到确认"

    f = tmp_path / "doc.pdf"
    f.write_bytes(b"%PDF-1.4")
    send_f = DesktopIMExt.send_file_to_chat(app_name="wechat", contact="财务群", file_path=str(f), dry_run=True)
    assert send_f["ok"] is True

    at_res = DesktopIMExt.send_group_at_message(
        app_name="wecom",
        group_name="运营群",
        at_members=["张三", "李四"],
        message="请核对报表",
        dry_run=True,
    )
    assert "@张三" in at_res["text"] and "@李四" in at_res["text"]

    batch = DesktopIMExt.batch_send_messages(
        app_name="wechat",
        recipients=[{"name": "张三", "order": "A01"}, {"name": "李四", "order": "A02"}],
        message_template="你好 {name}，订单 {order} 已发货",
        dry_run=True,
    )
    assert batch["sent_count"] == 2

    watched = DesktopIMExt.watch_new_message(
        app_name="wechat",
        keyword="发货",
        timeout_seconds=1,
        poll_interval=0.05,
        _reader=lambda: [{"sender": "买家", "content": "请问什么时候发货"}],
    )
    assert watched["matched"] is True

    reply = DesktopIMExt.auto_reply_by_rules(
        incoming_text="你好，请问发什么快递？",
        rules=[
            {"name": "快递咨询", "keywords": ["快递", "物流"], "reply": "默认发顺丰或中通哦~"},
            {"name": "退货", "regex": r"退货|退款", "reply": "支持 7 天无理由退换"},
        ],
        default_reply="人工客服马上为您解答",
    )
    assert reply["matched"] is True
    assert reply["rule_name"] == "快递咨询"


def test_ecommerce_ext_logistics_reconcile_sku_reviews_settlement(tmp_path: Path) -> None:
    from astronverse.ecommerce.ecommerce_ext import EcommerceExt

    assert EcommerceExt.detect_carrier_from_tracking(tracking_no="SF1234567890123")["carrier_code"] == "SF"
    assert EcommerceExt.detect_carrier_from_tracking(tracking_no="75123456789012")["carrier_code"] == "ZTO"

    tr = EcommerceExt.query_express_tracking(
        tracking_no="SF1234567890123",
        _http_get=lambda url, params, headers: {
            "state": "3",
            "data": [{"time": "2026-12-28 10:00:00", "context": "已签收"}],
        },
    )
    assert tr["carrier_code"] == "SF"
    assert tr["latest_context"] == "已签收"

    rec = EcommerceExt.reconcile_shipping_orders(
        orders=[
            {"order_id": "O1", "paid_amount": 100.0},
            {"order_id": "O2", "paid_amount": 200.0},
            {"order_id": "O3", "paid_amount": 50.0},
        ],
        shipments=[
            {"order_id": "O1", "tracking_no": "SF1", "amount": 100.0},
            {"order_id": "O2", "tracking_no": "SF2", "amount": 180.0},
            {"order_id": "O9", "tracking_no": "SF9", "amount": 30.0},
        ],
    )
    assert rec["matched_count"] == 1
    assert rec["unshipped_count"] == 1
    assert rec["amount_mismatch_count"] == 1
    assert rec["orphan_shipment_count"] == 1

    sku = EcommerceExt.clean_sku_catalog(
        sku_rows=[
            {"sku": "sku-a", "title": "杯子", "price": "¥100", "cost": "40", "stock": 5},
            {"sku": "SKU-A", "title": "杯子新版", "price": "100", "cost": "40", "stock": 8},
            {"sku": "SKU-B", "title": "茶壶", "price": "200", "cost": "100", "stock": 50},
        ],
        low_stock_threshold=10,
    )
    assert sku["unique_sku_count"] == 2
    assert sku["duplicate_count"] == 1
    assert sku["low_stock_skus"] == ["SKU-A"]

    pick_csv = tmp_path / "pick.csv"
    manifest = EcommerceExt.generate_picking_manifest(
        orders=[
            {"warehouse": "华东仓", "carrier": "顺丰", "sku": "SKU-A", "qty": 2},
            {"warehouse": "华东仓", "carrier": "顺丰", "sku": "SKU-A", "qty": 3},
        ],
        output_csv_path=str(pick_csv),
    )
    assert manifest["total_units"] == 5
    assert pick_csv.is_file()

    alerts = EcommerceExt.detect_negative_review_alerts(
        reviews=[
            {"order_id": "O1", "rating": 5, "content": "非常满意"},
            {"order_id": "O2", "rating": 1, "content": "包装破损，而且物流慢"},
        ]
    )
    assert alerts["alert_count"] == 1
    assert "包装破损" in alerts["tag_summary"]

    settle = EcommerceExt.compute_platform_settlement(
        orders=[{"paid_amount": 1000.0, "refund_amount": 100.0}],
        commission_rate=0.05,
        freight_cost_per_order=8.0,
    )
    assert settle["net_sales"] == 900.0
    assert settle["commission"] == 45.0
    assert settle["net_settlement"] == 847.0


def test_finance_ext_bank_reconcile_dedup_voucher_aging_luhn(tmp_path: Path) -> None:
    from astronverse.finance.finance_ext import FinanceExt

    bank = FinanceExt.normalize_bank_statement(
        rows_or_csv_path=[
            {"交易日期": "2026-12-20", "对方户名": "星辰科技", "摘要": "货款", "贷方发生额": "1,200.00", "余额": "5,000.00"},
            {"交易日期": "2026-12-21", "对方户名": "办公采购", "金额": "300.00", "收/支": "支出"},
        ],
        channel_name="CMB",
    )
    assert len(bank) == 2
    assert bank[0]["net_amount"] == 1200.0
    assert bank[1]["net_amount"] == -300.0

    rec = FinanceExt.reconcile_bank_vs_ledger(
        bank_rows=bank,
        ledger_rows=[{"date": "2026-12-21", "counterparty": "星辰科技", "amount": 1200.0}],
        date_window_days=3,
    )
    assert rec["matched_count"] == 1
    assert rec["unmatched_bank_count"] == 1

    dedup = FinanceExt.batch_dedup_invoices(
        invoices=[
            {"invoice_no": "2631200000001", "amount_excl_tax": 1000, "tax_amount": 130, "total_amount": 1130},
            {"invoice_no": "2631200000001", "amount_excl_tax": 1000, "tax_amount": 130, "total_amount": 1130},
            {"invoice_no": "2631200000002", "amount_excl_tax": 1000, "tax_amount": 250, "total_amount": 1250},
        ]
    )
    assert dedup["unique_count"] == 2
    assert dedup["duplicate_count"] == 1
    assert dedup["tax_anomaly_count"] == 1

    voucher_csv = tmp_path / "voucher.csv"
    v = FinanceExt.generate_erp_voucher(
        voucher_date="2026-12-28",
        voucher_word="记",
        entries=[
            {"account_code": "1002", "account_name": "银行存款", "summary": "收货款", "debit": 1130.0, "credit": 0.0},
            {"account_code": "1122", "account_name": "应收账款", "summary": "核销应收", "debit": 0.0, "credit": 1130.0},
        ],
        erp_format="kingdee",
        output_csv_path=str(voucher_csv),
    )
    assert v["balanced"] is True
    assert voucher_csv.is_file()

    aging = FinanceExt.build_aging_report(
        receivables=[
            {"customer": "客户甲", "due_date": "2026-12-10", "amount": 500},
            {"customer": "客户甲", "due_date": "2026-08-01", "amount": 1000},
        ],
        as_of_date="2026-12-28",
    )
    assert aging["grand_total"] == 1500.0
    assert aging["rows"][0]["0_30"] == 500.0
    assert aging["rows"][0]["over_90"] == 1000.0

    # Valid Luhn test card (CMB BIN 622588 + 9 digits + Luhn check digit)
    base15 = "622588012345678"
    digits = [int(c) for c in base15]
    # compute Luhn check digit
    total = 0
    for i, d in enumerate(reversed(digits)):
        v_d = d * 2 if i % 2 == 0 else d
        total += v_d - 9 if v_d > 9 else v_d
    check = (10 - (total % 10)) % 10
    card = base15 + str(check)
    luhn = FinanceExt.verify_bank_card_luhn(card_number=card)
    assert luhn["valid"] is True
    assert luhn["bank_name"] == "招商银行"


def test_all_56_local_api_routes_wired_in_frontend() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    api_txt = (repo_root / "engine/servers/astronverse-runner/src/astronverse/runner/api.py").read_text(encoding="utf-8")
    backend_routes = sorted(set(re.findall(r'@router\.(?:get|post|put|delete)\("([^"]+)"', api_txt)))
    fe_txt = "\n".join(
        Path(p).read_text(encoding="utf-8", errors="ignore")
        for p in glob.glob(str(repo_root / "frontend/packages/web-app/src/**/*"), recursive=True)
        if os.path.isfile(p) and p.endswith((".ts", ".vue", ".js"))
    )
    unwired = [r for r in backend_routes if r.split("{")[0].rstrip("/") not in fe_txt]
    assert unwired == [], f"Unwired backend routes found: {unwired}"
