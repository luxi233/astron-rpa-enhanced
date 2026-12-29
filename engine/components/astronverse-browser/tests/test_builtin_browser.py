"""Unit tests for the built-in AstronBrowser (standard Chromium + isolated $chromium$ picker channel) integration."""

from __future__ import annotations

import sys
from pathlib import Path

from astronverse.browser import BROWSER_UIA_WINDOW_CLASS, CommonForBrowserType
from astronverse.browser.core.cdp_backend import (
    STEALTH_INIT_SCRIPT,
    ControlledBrowser,
    ControlledBrowserManager,
    build_builtin_chromium_args,
    find_builtin_chromium_exe,
    find_chromium_extension_dir,
    get_builtin_browser_profile_dir,
)
from astronverse.browser.core.core_win import BrowserCore


def test_find_chromium_extension_dir_resolves_manifest_and_chromium_channel():
    ext_dir = find_chromium_extension_dir()
    assert ext_dir is not None
    assert (Path(ext_dir) / "manifest.json").is_file()
    bg_js = (Path(ext_dir) / "background.js").read_text(encoding="utf-8")
    assert 'chromium:"$chromium$"' in bg_js
    assert 'getNavigatorUserAgent(){return"$chromium$"}' in bg_js


def test_build_builtin_chromium_args_uses_double_quotes_and_no_bad_flag_infobar(tmp_path, monkeypatch):
    monkeypatch.setenv("ASTRON_APP_WORK_PATH", str(tmp_path))
    args = build_builtin_chromium_args(open_args="", load_extension=True)
    # Must never use Windows-breaking single quotes around --load-extension
    assert "--load-extension='" not in args
    assert '--load-extension="' in args
    assert '--disable-extensions-except="' in args
    assert '--user-data-dir="' in args
    assert "--no-first-run" in args
    assert "--no-default-browser-check" in args
    # Must NOT pass unsupported AutomationControlled flag that triggers Chrome warning infobar
    assert "--disable-blink-features=AutomationControlled" not in args
    assert Path(get_builtin_browser_profile_dir()).is_dir()


def test_builtin_chromium_discovery_prefers_astronbrowser_and_injects_stealth(tmp_path, monkeypatch):
    bdir = tmp_path / "builtin_browser"
    bdir.mkdir()
    exe_name = "AstronBrowser.exe" if sys.platform == "win32" else "AstronBrowser"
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
    injected_scripts: list[str] = []

    class _FakePage:
        url = "about:blank"

        def title(self):
            return "Test"

    class _FakeCtx:
        pages = [_FakePage()]

        def new_page(self):
            return _FakePage()

        def add_init_script(self, script: str):
            injected_scripts.append(script)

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
    assert captured["ignore_default_args"] == ["--enable-automation"]
    assert any(a.startswith("--load-extension=") for a in captured["args"])
    assert "--disable-blink-features=AutomationControlled" not in captured["args"]
    assert "user_data_dir" in captured
    assert STEALTH_INIT_SCRIPT in injected_scripts
    mgr.close(sid)


def test_chromium_uia_window_class_matches_astronbrowser_and_chromium():
    _, patterns, _ = BROWSER_UIA_WINDOW_CLASS[CommonForBrowserType.BTChromium.value]
    assert "- AstronBrowser" in patterns
    assert "- Chromium" in patterns
    assert "- Chrome for Testing" in patterns
