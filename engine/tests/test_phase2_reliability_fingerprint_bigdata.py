"""Unit tests for Phase 2: FingerprintBrowser, ReliabilityOps (Checkpoint/Blackbox/PopupWatcher), BigDataTable."""

from __future__ import annotations

import csv
import json
import time
import zipfile
from pathlib import Path
from typing import Any

import openpyxl


def test_fingerprint_browser_cdp_profiles_and_xhr(tmp_path: Path) -> None:
    from astronverse.browser.fingerprint_browser import FingerprintBrowser

    bit = FingerprintBrowser.open_bitbrowser(
        profile_id="shop_01",
        _http_post=lambda url, payload: {
            "success": True,
            "data": {"ws": "ws://127.0.0.1:9222/devtools/browser/abc", "http": "127.0.0.1:9222", "pid": 4321},
        },
    )
    assert bit["provider"] == "bitbrowser"
    assert bit["ws_endpoint"].startswith("ws://127.0.0.1:9222")
    assert FingerprintBrowser.close_bitbrowser(profile_id="shop_01", _http_post=lambda u, p: {"success": True}) is True

    ads = FingerprintBrowser.open_adspower(
        user_id="u100",
        _http_get=lambda url, params: {
            "code": 0,
            "data": {"ws": {"puppeteer": "ws://127.0.0.1:50500/devtools/browser/xyz"}, "debug_port": "50500"},
        },
    )
    assert ads["provider"] == "adspower"
    assert ads["debug_port"] == "50500"
    assert FingerprintBrowser.close_adspower(user_id="u100", _http_get=lambda u, p: {"code": 0}) is True

    zn = FingerprintBrowser.open_custom_fingerprint_browser(
        provider="ziniao",
        api_url="http://127.0.0.1:6000/open",
        payload={"store_id": "s9"},
        _http_post=lambda u, b, h: {"data": {"wsEndpoint": "ws://127.0.0.1:6001/cdp", "debuggingPort": 6001}},
    )
    assert zn["provider"] == "ziniao"
    assert zn["ws_endpoint"] == "ws://127.0.0.1:6001/cdp"

    prof = FingerprintBrowser.build_isolated_profile_config(
        profile_name="Shop US 01",
        profile_root=str(tmp_path / "profiles"),
        proxy_server="http://127.0.0.1:7890",
        user_agent="CustomUA/1.0",
        canvas_noise_seed=3,
    )
    assert Path(prof["profile_dir"]).is_dir()
    assert "--proxy-server=http://127.0.0.1:7890" in prof["launch_args"]
    assert "navigator, 'webdriver'" in prof["stealth_init_script"]

    hits = FingerprintBrowser.filter_network_xhr_responses(
        captured_events=[
            {"url": "https://shop.example.com/api/orders?page=1", "method": "GET", "status": 200, "body": '{"items": [1, 2]}'},
            {"url": "https://shop.example.com/static/logo.png", "method": "GET", "status": 200, "body": ""},
        ],
        url_pattern=r"/api/orders",
        methods=["GET"],
        status_codes=[200],
    )
    assert len(hits) == 1
    assert hits[0]["json"] == {"items": [1, 2]}


def test_reliability_checkpoint_blackbox_and_popup_watcher(tmp_path: Path) -> None:
    from astronverse.control.reliability import ReliabilityOps

    cp_db = str(tmp_path / "cp.sqlite3")
    init_res = ReliabilityOps.checkpoint_init(job_id="batch_orders", total_items=4, db_path=cp_db)
    assert init_res["done_count"] == 0

    orders = [{"id": "O1"}, {"id": "O2"}, {"id": "O3"}, {"id": "O4"}]
    ReliabilityOps.checkpoint_mark_done(job_id="batch_orders", item_key="O1", db_path=cp_db)
    ReliabilityOps.checkpoint_mark_done(job_id="batch_orders", item_key="O2", db_path=cp_db)

    pending = ReliabilityOps.checkpoint_filter_pending(job_id="batch_orders", items=orders, key_field="id", db_path=cp_db)
    assert pending["skipped_done"] == 2
    assert [x["id"] for x in pending["pending_items"]] == ["O3", "O4"]

    prog = ReliabilityOps.checkpoint_get_progress(job_id="batch_orders", db_path=cp_db)
    assert prog["progress_pct"] == 50.0
    assert ReliabilityOps.checkpoint_reset(job_id="batch_orders", db_path=cp_db) is True

    # Failure black-box snapshot (verifies secret masking)
    bb = ReliabilityOps.capture_failure_blackbox(
        flow_id="invoice_sync",
        error_message="Timeout waiting for submit button",
        variables={"user": "alice", "db_password": "super_secret_value", "api_token": "tok_999"},
        output_dir=str(tmp_path / "blackbox"),
        capture_screen=False,
        extra_logs=["step 1 ok", "step 2 timeout"],
    )
    zpath = Path(bb["zip_path"])
    assert zpath.is_file()
    with zipfile.ZipFile(zpath) as zf:
        snap = json.loads(zf.read("snapshot.json").decode("utf-8"))
        assert snap["variables"]["user"] == "alice"
        assert snap["variables"]["db_password"] == "***REDACTED***"
        assert snap["variables"]["api_token"] == "***REDACTED***"

    # Global popup watcher with mock enumerator/executor
    dismissed: list[str] = []

    def _mock_windows() -> list[dict[str, Any]]:
        if dismissed:
            return []
        return [{"hwnd": 1001, "title": "系统更新提示", "class_name": "#32770"}]

    def _mock_dismiss(win: dict[str, Any], rule: dict[str, Any]) -> bool:
        dismissed.append(win["title"])
        return True

    started = ReliabilityOps.start_popup_watcher(
        rules=[{"name": "关闭更新弹窗", "title_regex": "更新提示|广告", "action": "close"}],
        poll_interval=0.05,
        _window_enumerator=_mock_windows,
        _action_executor=_mock_dismiss,
    )
    time.sleep(0.18)
    stats = ReliabilityOps.stop_popup_watcher(watcher_id=started["watcher_id"])
    assert stats["stopped"] is True
    assert stats["handled_count"] >= 1
    assert dismissed == ["系统更新提示"]


def test_bigdata_table_streaming_and_sql(tmp_path: Path) -> None:
    from astronverse.datatable.bigdata_engine import BigDataTable

    csv1 = tmp_path / "sales_a.csv"
    csv2 = tmp_path / "sales_b.csv"
    with open(csv1, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["order_id", "region", "amount"])
        w.writerow(["A1", "华东", "100"])
        w.writerow(["A2", "华北", "250"])
        w.writerow(["A1", "华东", "100"])
    with open(csv2, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["order_id", "region", "amount"])
        w.writerow(["B1", "华东", "300"])

    filtered = tmp_path / "filtered.csv"
    f_res = BigDataTable.stream_csv_filter_transform(
        input_csv=str(csv1),
        output_csv=str(filtered),
        where_column="amount",
        op="ge",
        value="200",
        select_columns=["order_id", "amount"],
    )
    assert f_res["written_rows"] == 1

    deduped = tmp_path / "deduped.csv"
    d_res = BigDataTable.deduplicate_large_csv(input_csv=str(csv1), output_csv=str(deduped), key_columns=["order_id"])
    assert d_res["unique_rows"] == 2
    assert d_res["duplicates_removed"] == 1

    merged = tmp_path / "merged.csv"
    m_res = BigDataTable.merge_csv_folder(folder_path=str(tmp_path), output_csv=str(merged), pattern="sales_*.csv")
    assert m_res["file_count"] == 2
    assert m_res["total_rows"] == 4

    prof = BigDataTable.profile_large_table(csv_path=str(deduped))
    assert prof["columns"]["amount"]["min"] == 100.0
    assert prof["columns"]["amount"]["max"] == 250.0

    # Stream Excel -> CSV + SQL GROUP BY across CSV
    xlsx = tmp_path / "big.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["region", "amount"])
    ws.append(["华东", 100])
    ws.append(["华东", 300])
    ws.append(["华北", 250])
    wb.save(xlsx)

    out_csv = tmp_path / "from_xlsx.csv"
    x_res = BigDataTable.stream_xlsx_to_csv(xlsx_path=str(xlsx), output_csv=str(out_csv))
    assert x_res["row_count"] == 4

    sql_res = BigDataTable.sql_query_files(
        sql="SELECT region, SUM(amount) AS total FROM sales GROUP BY region ORDER BY total DESC",
        tables={"sales": str(out_csv)},
        output_csv=str(tmp_path / "sql_out.csv"),
    )
    assert sql_res["row_count"] == 2
    assert sql_res["rows"][0][0] == "华东"
    assert float(sql_res["rows"][0][1]) == 400.0
