"""Phase 29 end-to-end tests: live CDP element auto-healing, 3-tier Canvas table extraction,
live CDP & OS action recording, native window lifecycle event monitor, and Windows virtual desktop launchers.
"""

from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace

from astronverse.browser.canvas_table_ext import CanvasTableExt, cluster_ocr_boxes_to_table, parse_tsv_table
from astronverse.browser.core.cdp_backend import ControlledBrowser, _DEFAULT_MANAGER
from astronverse.browser.element_healer import ElementHealer
from astronverse.runner.action_recorder import ActionRecorderManager
from astronverse.runner.cowork_runtime import VirtualDesktopLauncher
from astronverse.runner.execution_control_ops import WindowEventTriggerRegistry
from astronverse.runner.os_hooks import NativeInputHookListener, NativeWindowEventMonitor


def test_element_healer_live_cdp_rescan_and_human_click_auto_heal() -> None:
    clicks: list[tuple[str, float, float]] = []

    class _FakeLocator:
        def __init__(self, sel: str) -> None:
            self.sel = sel

        def count(self) -> int:
            return 1 if self.sel == "#submit-v2" else 0

        @property
        def first(self):
            return self

        def click(self) -> None:
            clicks.append(("loc_click", 0.0, 0.0))

        def bounding_box(self):
            if self.sel == "#submit-v2":
                return {"x": 100, "y": 200, "width": 120, "height": 40}
            return None

    class _FakeMouse:
        def move(self, x: float, y: float, steps: int = 1) -> None:
            pass

        def click(self, x: float, y: float) -> None:
            clicks.append(("mouse_click", x, y))

    class _FakePage:
        mouse = _FakeMouse()

        def locator(self, sel: str) -> _FakeLocator:
            return _FakeLocator(sel)

        def evaluate(self, _js: str):
            return [
                {
                    "tag": "button",
                    "id": "cancel-btn",
                    "text": "取消",
                    "aria_label": "cancel",
                    "css_selector": "#cancel-btn",
                    "bbox": [10, 200, 80, 40],
                },
                {
                    "tag": "button",
                    "id": "submit-v2",
                    "name": "submit_order",
                    "text": "提交订单",
                    "aria_label": "提交订单按钮",
                    "classes": "btn primary",
                    "css_selector": "#submit-v2",
                    "bbox": [100, 200, 120, 40],
                },
            ]

    fp = ElementHealer.make_element_fingerprint(
        element_info={
            "tag": "button",
            "id": "submit-v1",
            "name": "submit_order",
            "text": "提交订单",
            "aria_label": "提交订单按钮",
            "classes": "btn primary",
            "bbox": [100, 200, 120, 40],
        }
    )

    sid = "phase29_heal_sess"
    _DEFAULT_MANAGER._sessions[sid] = SimpleNamespace(session_id=sid, page=_FakePage())  # type: ignore[assignment]
    try:
        # 1. locate_with_auto_heal detects miss on #submit-v1, scans live DOM, heals to #submit-v2, and clicks
        res = ElementHealer.locate_with_auto_heal(
            session_id=sid,
            selector="#submit-v1",
            fingerprint=fp,
            action="click",
        )
        assert res["ok"] is True
        assert res["healed"] is True
        assert res["selector_used"] == "#submit-v2"
        assert res["heal_score"] >= 0.75

        # 2. ControlledBrowser.human_click also auto-heals transparently when fingerprint is given
        hc = ControlledBrowser.human_click(session_id=sid, selector="#submit-v1", fingerprint=fp)
        assert hc["healed"] is True
        assert hc["selector_used"] == "#submit-v2"
        assert any(c[0] == "mouse_click" for c in clicks)
    finally:
        _DEFAULT_MANAGER._sessions.pop(sid, None)


def test_canvas_table_three_tier_extraction_pipeline(tmp_path: Path) -> None:
    # Tier 1: Univer/Multi-engine JS runtime
    class _UniverPage:
        def evaluate(self, _script: str):
            return {"engine": "univer", "rows": [["SKU", "Qty"], ["A01", 12]]}

    r1 = CanvasTableExt.extract_canvas_table_universal(web_page=_UniverPage())
    assert r1["ok"] is True and r1["tier"] == "tier1_js_runtime" and r1["engine"] == "univer"
    assert r1["rows"] == [["SKU", "Qty"], ["A01", "12"]]

    # Tier 2: CDP Clipboard TSV fallback (e.g. Feishu / DingTalk / WPS Online)
    class _ClipboardPage:
        def __init__(self) -> None:
            self.keys: list[str] = []
            self.mouse = SimpleNamespace(click=lambda x, y: None)
            self.keyboard = SimpleNamespace(press=lambda k: self.keys.append(k))

        def locator(self, _sel: str):
            return SimpleNamespace(first=SimpleNamespace(bounding_box=lambda: {"x": 0, "y": 0, "width": 200, "height": 100}))

        def evaluate(self, script: str):
            if "clipboard" in script:
                return "Name\tPrice\nApple\t5.5\nOrange\t3.2\n"
            return {"engine": "none", "rows": []}

    r2 = CanvasTableExt.extract_canvas_table_universal(web_page=_ClipboardPage())
    assert r2["ok"] is True and r2["tier"] == "tier2_clipboard_tsv"
    assert r2["rows"] == [["Name", "Price"], ["Apple", "5.5"], ["Orange", "3.2"]]

    # Tier 3: Screenshot + OCR coordinate clustering fallback (copy-protected Canvas)
    class _OcrOnlyPage:
        def locator(self, _sel: str):
            return SimpleNamespace(
                first=SimpleNamespace(
                    bounding_box=lambda: {"x": 0, "y": 0, "width": 200, "height": 100},
                    screenshot=lambda path: Path(path).write_bytes(b"PNG"),
                )
            )

        def evaluate(self, _script: str):
            return {"engine": "none", "rows": []}

    def _fake_ocr(_img_path: str):
        return [
            {"text": "ColB", "bbox": [120, 10, 40, 14]},
            {"text": "ColA", "bbox": [10, 12, 40, 14]},
            {"text": "200", "bbox": [122, 45, 30, 14]},
            {"text": "100", "bbox": [12, 44, 30, 14]},
        ]

    r3 = CanvasTableExt.extract_canvas_table_universal(
        web_page=_OcrOnlyPage(),
        enable_clipboard_fallback=False,
        _ocr_fn=_fake_ocr,
    )
    assert r3["ok"] is True and r3["tier"] == "tier3_ocr_cluster"
    assert r3["rows"] == [["ColA", "ColB"], ["100", "200"]]
    assert parse_tsv_table("a\tb\nc") == [["a", "b"], ["c", ""]]
    assert cluster_ocr_boxes_to_table([]) == []


def test_cdp_live_action_recorder_and_window_event_monitor() -> None:
    exposed: dict[str, object] = {}
    nav_handlers: list = []

    class _RecPage:
        main_frame = None

        def expose_function(self, name: str, fn) -> None:
            exposed[name] = fn

        def add_init_script(self, _js: str) -> None:
            pass

        def evaluate(self, _js: str) -> None:
            pass

        def on(self, event_name: str, fn) -> None:
            if event_name == "framenavigated":
                nav_handlers.append(fn)

    sid = "phase29_rec_browser"
    _DEFAULT_MANAGER._sessions[sid] = SimpleNamespace(session_id=sid, page=_RecPage())  # type: ignore[assignment]
    try:
        mgr = ActionRecorderManager()
        sess = mgr.start_session(mode="web", start_url="https://demo.local", browser_session_id=sid)
        assert sess["cdp_attach"]["live"] is True
        assert "__astronRecordEvent" in exposed

        # Simulate live DOM events arriving through the exposed JS bridge & navigation hook
        bridge = exposed["__astronRecordEvent"]
        bridge({"target": "web", "action": "click", "selector": "#login-btn", "text": "登录"})
        bridge({"target": "web", "action": "input", "selector": "#user", "value": "alice"})
        nav_handlers[0](SimpleNamespace(url="https://demo.local/dashboard"))

        compiled = mgr.stop_and_compile(sess["session_id"])
        assert compiled["event_count"] == 4
        assert compiled["node_count"] >= 3
    finally:
        _DEFAULT_MANAGER._sessions.pop(sid, None)

    # NativeWindowEventMonitor automatically fires matching WindowEventTriggerRegistry flows
    dispatched: list[tuple[str, dict]] = []
    probes = iter([("SAP ERP - 订单审批", "saplogon.exe"), ("SAP ERP - 凭证过账", "saplogon.exe")])
    reg = WindowEventTriggerRegistry()
    reg.register(flow_id="sap_auto_approve", event_type="foreground_changed", title_contains="订单审批", process_name="saplogon")
    reg.register(flow_id="sap_voucher", event_type="title_changed", title_contains="凭证过账")

    mon = NativeWindowEventMonitor(
        on_window_event=lambda et, title, proc: [
            dispatched.append((t["flow_id"], {"et": et, "title": title, "proc": proc}))
            for t in reg.evaluate_event(et, window_title=title, process_name=proc)["matched"]
        ],
        window_probe=lambda: next(probes, ("", "")),
    )
    e1 = mon.poll_once()
    e2 = mon.poll_once()
    assert e1[0]["event_type"] == "foreground_changed"
    assert e2[0]["event_type"] == "title_changed"
    assert [d[0] for d in dispatched] == ["sap_auto_approve", "sap_voucher"]

    # NativeInputHookListener exposes clean status interface
    hook = NativeInputHookListener(on_event=lambda _ev: None)
    assert hook.status()["active"] is False


def test_virtual_desktop_launcher_scripts_and_non_windows_honesty() -> None:
    ps = VirtualDesktopLauncher.build_rdp_child_session_ps_script(width=1440, height=900)
    assert "ConnectToChildSession = $true" in ps
    assert "MsTscAx.MsTscAx.11" in ps
    # On non-Windows hosts, launcher honestly reports supported=False without faking success
    res_off = VirtualDesktopLauncher.launch_offscreen_desktop_process(command_line="notepad.exe")
    res_cs = VirtualDesktopLauncher.enable_and_launch_child_session()
    assert isinstance(res_off["ok"], bool) and isinstance(res_cs["ok"], bool)
    if not res_cs["supported"]:
        assert res_cs["ok"] is False and res_cs["fallback_mode"] in {"offscreen_desktop", "isolated_browser"}
