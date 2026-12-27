"""网页扩展操作指令集（WebExt，25 条原子指令）单元测试。"""

import base64
import sys
import tempfile
import types
import unittest
from pathlib import Path

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

try:
    import astronverse.actionlib  # noqa: F401
except Exception:
    _av = sys.modules.setdefault("astronverse", types.ModuleType("astronverse"))
    _al = types.ModuleType("astronverse.actionlib")

    class _EnumItem:
        def __init__(self, v):
            self.value = v

    class _AtomicFormType:
        SELECT = _EnumItem("SELECT")

    class _AtomicFormTypeMeta:
        def __init__(self, *args, **kwargs):
            pass

    _al.AtomicFormType = _AtomicFormType
    _al.AtomicFormTypeMeta = _AtomicFormTypeMeta
    _atomic_mod = types.ModuleType("astronverse.actionlib.atomic")

    class _AtomicMg:
        @staticmethod
        def param(*args, **kwargs):
            return {}

        @staticmethod
        def atomic(*args, **kwargs):
            def _dec(fn):
                return fn

            return _dec

    _atomic_mod.atomicMg = _AtomicMg
    sys.modules["astronverse.actionlib"] = _al
    sys.modules["astronverse.actionlib.atomic"] = _atomic_mod

from astronverse.browser.core.web_ext import WebExt


class TestWebExt(unittest.TestCase):
    def test_storage_style_dom_and_dropdown(self):
        # Storage
        self.assertEqual(
            WebExt.get_session_storage(None, storage_key="token", js_executor=lambda js: "abc123" if "sessionStorage" in js else None),
            "abc123",
        )
        self.assertEqual(
            WebExt.get_local_storage(None, js_executor=lambda js: {"theme": "dark"} if "localStorage" in js else {}),
            {"theme": "dark"},
        )

        # Text nodes
        self.assertEqual(
            WebExt.get_text_nodes(None, "#box", join_sep=" | ", js_executor=lambda js: ["Hello", "World"]),
            "Hello | World",
        )

        # Universal dropdown
        dd = WebExt.set_universal_dropdown(
            None,
            "#city",
            "上海",
            js_executor=lambda js: {"success": True, "kind": "native", "selected_text": "上海"},
        )
        self.assertTrue(dd["success"])

        # Zoom / Border / Show / Hide / Remove / Scroll / Date
        self.assertTrue(WebExt.reset_html_zoom(None, js_executor=lambda js: {"reset": True})["reset"])
        self.assertTrue(WebExt.highlight_element_border(None, "#btn", js_executor=lambda js: {"success": True})["success"])
        self.assertTrue(WebExt.show_element(None, "#btn", js_executor=lambda js: {"success": True})["success"])
        self.assertTrue(WebExt.hide_element(None, "#btn", js_executor=lambda js: {"success": True})["success"])
        self.assertEqual(WebExt.remove_element(None, "#ad", js_executor=lambda js: {"removed": 1})["removed"], 1)
        self.assertTrue(WebExt.scroll_element_into_view(None, "#foot", js_executor=lambda js: {"success": True})["success"])
        self.assertEqual(
            WebExt.set_smart_date_picker(None, "#dob", "2026-12-26", js_executor=lambda js: {"success": True, "value": "2026-12-26"})["value"],
            "2026-12-26",
        )

        # Colors & Background image
        fc = WebExt.get_element_font_color(None, "#t", js_executor=lambda js: "rgb(255, 0, 16)")
        self.assertEqual(fc["hex"], "#FF0010")
        bg = WebExt.get_element_bg_color(None, "#t", js_executor=lambda js: {"rgb": "rgb(16, 32, 48)", "is_transparent": False})
        self.assertEqual(bg["hex"], "#102030")
        img = WebExt.get_element_bg_image(None, "#hero", js_executor=lambda js: 'url("cdn.example.com/a.png")')
        self.assertEqual(img["url"], "cdn.example.com/a.png")

    def test_launch_tabs_js_shadow_virtual_list_and_screenshot(self):
        cfg = WebExt.build_browser_launch_options(headless=True, proxy_server="127.0.0.1:7890", incognito=True)
        self.assertIn("--headless=new", cfg["args"])
        self.assertIn("--incognito", cfg["args"])

        # Web object type & available browsers
        class _FakePage:
            browser_type = "chrome"
            url = "example.com"
            closed = False

            def title(self):
                return "Demo"

            def close(self):
                self.closed = True

        page = _FakePage()
        info = WebExt.get_web_object_type(page)
        self.assertEqual(info["browser_type"], "chrome")
        self.assertEqual(info["title"], "Demo")
        self.assertIsInstance(WebExt.get_available_browsers(include_version=False), list)

        # Force close
        self.assertTrue(WebExt.force_close_web_page(page, js_executor=lambda js: {"cleared": True})["closed"])
        self.assertTrue(page.closed)

        # Common JS lib & Shadow root
        self.assertTrue(WebExt.import_common_js_lib(None, "jquery", js_executor=lambda js: {"loaded": True})["loaded"])
        self.assertTrue(WebExt.activate_shadow_root_global(None, js_executor=lambda js: {"patched": True})["patched"])

        # Virtual list wakeup
        step = {"i": 0}

        def _vlist_exec(js):
            if "c.scrollTop = before +" in js:
                step["i"] += 1
                return step["i"] <= 2
            if "c.scrollTop = 0" in js:
                return True
            if step["i"] == 0:
                return [{"key": "1", "text": "Row 1"}, {"key": "2", "text": "Row 2"}]
            if step["i"] == 1:
                return [{"key": "2", "text": "Row 2"}, {"key": "3", "text": "Row 3"}]
            return [{"key": "3", "text": "Row 3"}, {"key": "4", "text": "Row 4"}]

        items = WebExt.wakeup_virtual_list(
            None,
            container_selector=".vlist",
            item_selector=".vrow",
            scroll_interval=0.0,
            js_executor=_vlist_exec,
        )
        self.assertEqual([x["text"] for x in items], ["Row 1", "Row 2", "Row 3", "Row 4"])

        # Canvas screenshot
        tiny_png = base64.b64encode(b"\x89PNG\r\n\x1a\n").decode("ascii")
        with tempfile.TemporaryDirectory() as td:
            out_png = Path(td) / "el.png"
            sres = WebExt.capture_element_long_screenshot(
                None,
                "#chart",
                str(out_png),
                js_executor=lambda js: {"data_url": f"data:image/png;base64,{tiny_png}"},
            )
            self.assertTrue(sres["saved"])
            self.assertTrue(out_png.is_file())


if __name__ == "__main__":
    unittest.main()
