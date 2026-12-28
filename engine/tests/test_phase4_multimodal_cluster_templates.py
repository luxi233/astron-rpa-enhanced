"""Unit tests for Phase 4: SpeechExt, OfficeSystemExt, LanClusterHub, and 20 Scenario Templates."""

from __future__ import annotations

from pathlib import Path


def test_speech_ext_stt_tts_and_srt_roundtrip(tmp_path: Path) -> None:
    from astronverse.ai.speech_ext import SpeechExt

    audio = tmp_path / "meeting.wav"
    audio.write_bytes(b"RIFFdemo")

    stt = SpeechExt.speech_to_text_offline(
        audio_path=str(audio),
        _transcriber=lambda p, m, lang: {
            "language": lang,
            "text": "第一季度营收增长显著",
            "segments": [
                {"start": 0.0, "end": 2.5, "text": "第一季度营收"},
                {"start": 2.5, "end": 5.0, "text": "增长显著"},
            ],
        },
    )
    assert stt["language"] == "zh"
    assert len(stt["segments"]) == 2

    srt_file = tmp_path / "meeting.srt"
    out_srt = SpeechExt.extract_or_generate_srt(segments=stt["segments"], output_srt_path=str(srt_file))
    assert Path(out_srt).is_file()

    parsed = SpeechExt.parse_srt_subtitles(srt_path=out_srt)
    assert parsed["count"] == 2
    assert parsed["segments"][0]["text"] == "第一季度营收"
    assert parsed["segments"][1]["end"] == 5.0

    tts_out = tmp_path / "voice.mp3"
    tts = SpeechExt.text_to_speech(
        text="报表生成完成",
        output_path=str(tts_out),
        _synthesizer=lambda txt, dst: dst.write_bytes(b"ID3demo"),
    )
    assert tts["chars"] == 6
    assert tts_out.is_file()


def test_office_system_ext_print_cf_html_and_xinchuang(tmp_path: Path) -> None:
    from astronverse.system.office_sys_ext import OfficeSystemExt

    doc = tmp_path / "invoice.pdf"
    doc.write_bytes(b"%PDF-1.4")
    pr = OfficeSystemExt.silent_print_file(file_path=str(doc), printer_name="HP_OfficeJet", copies=2, dry_run=True)
    assert pr["ok"] is True
    assert pr["copies"] == 2

    printers = OfficeSystemExt.list_printers()
    assert isinstance(printers, list)

    clip = OfficeSystemExt.clipboard_html_write(html_fragment="<b>总计：¥1200</b>", dry_run=True)
    assert "Version:0.9" in clip["cf_html"]
    assert "StartFragment:" in clip["cf_html"]
    assert "<b>总计：¥1200</b>" in clip["cf_html"]

    env = OfficeSystemExt.detect_os_xinchuang_env()
    assert env["os_family"] in {"darwin", "linux", "windows", "kylin", "uos"}
    assert "arch" in env


def test_lan_cluster_dispatcher_and_20_scenario_templates() -> None:
    from astronverse.runner.lan_cluster import LanClusterHub
    from astronverse.runner.scenario_templates import instantiate_scenario_template, list_scenario_templates

    hub = LanClusterHub()
    hub.register_worker("wk_1", "财务机1号", "http://192.168.1.11:18080", tags=["finance"], max_concurrency=2)
    hub.register_worker("wk_2", "财务机2号", "http://192.168.1.12:18080", tags=["finance"], max_concurrency=2)
    hub.heartbeat("wk_1", active_jobs=1, cpu_pct=60.0, mem_pct=50.0)
    hub.heartbeat("wk_2", active_jobs=0, cpu_pct=15.0, mem_pct=30.0)

    # Should route to least-loaded worker wk_2
    job = hub.dispatch_task(flow_id="bank_reconcile", target_tag="finance", dry_run=True)
    assert job["worker_id"] == "wk_2"
    assert job["status"] == "dry_run_dispatched"
    assert len(hub.list_jobs()) == 1
    assert hub.remove_worker("wk_1") is True

    # 20 Scenario Templates catalog & instantiation
    cat = list_scenario_templates()
    assert cat["total"] == 20
    assert len(cat["categories"]) == 6

    fin = list_scenario_templates(category="财务税务")
    assert fin["count"] >= 4

    inst = instantiate_scenario_template(
        "fin_bank_reconcile",
        params={"bank_csv": "/data/cmb.csv", "ledger_csv": "/data/erp.csv"},
    )
    assert inst["node_count"] == 2
    assert inst["nodes"][0]["params"]["rows_or_csv_path"] == "/data/cmb.csv"
