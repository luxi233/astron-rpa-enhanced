"""Unit tests for the built-in Chromium dual-track (silent extension + CDP) integration."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from astronverse.browser import BROWSER_UIA_WINDOW_CLASS, CommonForBrowserType
from astronverse.browser.core.cdp_backend import (
    ControlledBrowser,
    ControlledBrowserManager,
    build_builtin_chromium_args,
    find_builtin_chromium_exe,
    find_chromium_extension_dir,
    get_builtin_browser_profile_dir,
)
from astronverse.browser.core.core_win import BrowserCore


def test_find_chromium_extension_dir_resolves_manifest():
    ext_dir = find_chromium_extension_dir()
    assert ext_dir is not None
    assert (Path(ext_dir) / "manifest.json").is_file()


def test_build_builtin_chromium_args_uses_double_quotes_and_isolated_profile(tmp_path, monkeypatch):
    monkeypatch.setenv("ASTRON_APP_WORK_PATH", str(tmp_path))
    args = build_builtin_chromium_args(open_args="", load_extension=True)
    # Must never use Windows-breaking single quotes around --load-extension
    assert "--load-extension='" not in args
    assert '--load-extension="' in args
    assert '--disable-extensions-except="' in args
    assert '--user-data-dir="' in args
    assert "--no-first-run" in args
    assert "--no-default-browser-check" in args
    assert "--disable-blink-features=AutomationControlled" in args
    assert Path(get_builtin_browser_profile_dir()).is_dir()


def test_builtin_chromium_discovery_and_cdp_launch(tmp_path, monkeypatch):
    bdir = tmp_path / "builtin_browser"
    bdir.mkdir()
    exe_name = "chrome.exe" if sys.platform == "win32" else "chrome"
    fake_chrome = bdir / exe_name
    fake_chrome.write_bytes(b"CHROME")

    monkeypatch.setenv("ASTRON_RESOURCE_DIR", str(tmp_path))
    monkeypatch.setenv("ASTRON_APP_WORK_PATH", str(tmp_path))

    assert find_builtin_chromium_exe() == str(fake_chrome.resolve())
    assert BrowserCore.get_browser_path("chromium") == str(fake_chrome.resolve())

    info = ControlledBrowser.get_builtin_browser_info()
    assert info["ready"] is True
    assert info["executable_path"] == str(fake_chrome.resolve())
    assert info["extension_ready"] is True

    captured: dict = {}

    class _FakePage:
        url = "about:blank"

        def title(self):
            return "Test"

    class _FakeCtx:
        pages = [_FakePage()]

        def new_page(self):
            return _FakePage()

        def close(self):
            pass

    class _FakeBrowser:
        def new_context(self, **kw):
            return _FakeCtx()

    class _FakeChromium:
        def launch(self, **kw):
            captured.update(kw)
            return _FakeBrowser()

        def launch_persistent_context(self, **kw):
            captured.update(kw)
            return _FakeCtx()

    class _FakePW:
        chromium = _FakeChromium()

        def start(self):
            return self

        def stop(self):
            pass

    mgr = ControlledBrowserManager()
    sid = mgr.launch(headless=False, load_extension=True, _playwright_factory=lambda: _FakePW())
    assert captured["executable_path"] == str(fake_chrome.resolve())
    assert any(a.startswith("--load-extension=") for a in captured["args"])
    assert "user_data_dir" in captured
    mgr.close(sid)


def test_chromium_uia_window_class_matches_chrome_for_testing():
    _, patterns, _ = BROWSER_UIA_WINDOW_CLASS[CommonForBrowserType.BTChromium.value]
    assert "- Chromium" in patterns
    assert "- Chrome for Testing" in patterns
