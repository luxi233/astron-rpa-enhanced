"""CrossOriginXPath 跨域 XPath 网页元素指令集单元测试。"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

import types

BROWSER_SRC = Path(__file__).resolve().parents[1] / "src"
if BROWSER_SRC.exists() and str(BROWSER_SRC) not in sys.path:
    sys.path.insert(0, str(BROWSER_SRC))

# 单元测试环境可能未安装完整 actionlib 依赖（keyring/loguru），按需注入轻量 stub
try:
    from astronverse.actionlib.atomic import atomicMg as _atomic_mg  # noqa: F401
except Exception:
    actionlib_mod = types.ModuleType("astronverse.actionlib")

    class _AtomicFormType:
        class _Val:
            def __init__(self, value):
                self.value = value

        SELECT = _Val("SELECT")

    class _AtomicFormTypeMeta:
        def __init__(self, *args, **kwargs):
            pass

    actionlib_mod.AtomicFormType = _AtomicFormType
    actionlib_mod.AtomicFormTypeMeta = _AtomicFormTypeMeta

    atomic_mod = types.ModuleType("astronverse.actionlib.atomic")

    class _DummyAtomicMg:
        @staticmethod
        def param(*args, **kwargs):
            return {"args": args, "kwargs": kwargs}

        @staticmethod
        def atomic(*args, **kwargs):
            def _decorator(fn):
                return fn
            return _decorator

    atomic_mod.atomicMg = _DummyAtomicMg
    sys.modules["astronverse.actionlib"] = actionlib_mod
    sys.modules["astronverse.actionlib.atomic"] = atomic_mod

from astronverse.browser.core.cross_origin_xpath import CrossOriginXPath  # noqa: E402


class FakeExtensionBrowser:
    """模拟带有 send_browser_extension 接口的浏览器对象。"""

    def __init__(self, handler):
        self.browser_type = "chrome"
        self.url = "/host/page"
        self.calls = []
        self._handler = handler

    def send_browser_extension(self, browser_type=None, key="", data=None):
        self.calls.append({"browser_type": browser_type, "key": key, "data": data})
        return {"code": "0000", "data": {"result": self._handler(data["code"], data.get("frameUrlMatch", ""))}}


class TestCrossOriginXPath(unittest.TestCase):
    def test_init_and_switch_iframe_history(self):
        seen_matches = []

        def fake_exec(code: str, frame_match: str):
            seen_matches.append(frame_match)
            return {
                "href": f"/frames/{frame_match or 'main'}",
                "title": f"title-{frame_match or 'main'}",
                "readyState": "complete",
                "iframeCount": 2,
            }

        browser = FakeExtensionBrowser(fake_exec)
        ctx0 = CrossOriginXPath.init_iframe(browser, frame_url_match="frame-a", timeout=1.0)
        self.assertEqual(ctx0["frame_url_match"], "frame-a")
        self.assertEqual(ctx0["frame_url"], "/frames/frame-a")
        self.assertEqual(ctx0["iframe_count"], 2)
        self.assertEqual(browser.calls[-1]["key"], "runJS")
        self.assertEqual(browser.calls[-1]["data"]["frameUrlMatch"], "frame-a")

        # 切换到子帧 frame-b
        ctx1 = CrossOriginXPath.switch_iframe(ctx0, frame_url_match="frame-b", switch_mode="target", timeout=1.0)
        self.assertEqual(ctx1["frame_url_match"], "frame-b")
        self.assertEqual(len(ctx1["history"]), 1)

        # 返回上一级 frame-a
        ctx2 = CrossOriginXPath.switch_iframe(ctx1, switch_mode="parent", timeout=1.0)
        self.assertEqual(ctx2["frame_url_match"], "frame-a")
        self.assertEqual(len(ctx2["history"]), 0)

        # 返回主页面
        ctx3 = CrossOriginXPath.switch_iframe(ctx2, switch_mode="default", timeout=1.0)
        self.assertEqual(ctx3["frame_url_match"], "")
        self.assertEqual(seen_matches, ["frame-a", "frame-b", "frame-a", ""])

    def test_get_element_and_reuse_in_click_fill_attr_info(self):
        recorded = []

        def fake_exec(code: str, frame_match: str):
            recorded.append((frame_match, code))
            if "iframeCount" in code:
                return {"href": "/frames/pay", "title": "Pay", "readyState": "complete", "iframeCount": 0}
            if "__registerEl(el), tag:" in code:
                return json.dumps(
                    {
                        "element_id": "axp_1",
                        "tag": "input",
                        "text": "",
                        "visible": True,
                        "rect": {"left": 10, "top": 20, "width": 120, "height": 32},
                    }
                )
            if "MouseEvent('dblclick'" in code and "clicked: true" in code:
                return {"clicked": True, "tag": "input", "click_type": "double"}
            if "filled: true" in code:
                return {"filled": True, "tag": "input", "value": "hello-rpa"}
            if "el.getAttribute(k)" in code:
                return {"found": True, "value": "order_no"}
            if "outerHTML" in code:
                return {
                    "tag": "input",
                    "id": "order-input",
                    "className": "form-control",
                    "name": "order_no",
                    "text": "",
                    "value": "hello-rpa",
                    "href": None,
                    "src": None,
                    "html": '<input id="order-input" name="order_no">',
                    "visible": True,
                    "disabled": False,
                    "checked": False,
                    "rect": {"left": 10, "top": 20, "width": 120, "height": 32},
                    "attributes": {"id": "order-input", "name": "order_no"},
                }
            raise AssertionError(f"Unexpected JS: {code[:120]}")

        ctx = CrossOriginXPath.init_iframe(None, frame_url_match="frame-pay", js_executor=fake_exec, timeout=1.0)
        el = CrossOriginXPath.get_element(ctx, "//input[@id='order-input']", timeout=1.0)
        self.assertEqual(el["element_id"], "axp_1")
        self.assertEqual(el["frame_url_match"], "frame-pay")

        # 复用 element_obj（无需重复传 iframe_ctx 和 xpath）
        click_res = CrossOriginXPath.click_element(element_obj=el, click_type="double", timeout=1.0)
        self.assertTrue(click_res["clicked"])
        self.assertEqual(click_res["click_type"], "double")

        fill_res = CrossOriginXPath.fill_input(
            element_obj=el,
            text="hello-rpa",
            clear_first=True,
            press_enter=True,
            timeout=1.0,
        )
        self.assertTrue(fill_res["filled"])
        self.assertEqual(fill_res["value"], "hello-rpa")
        self.assertIn("KeyboardEvent('keydown'", recorded[-1][1])

        attr_val = CrossOriginXPath.get_attribute(attr_name="name", element_obj=el, timeout=1.0)
        self.assertEqual(attr_val, "order_no")

        info = CrossOriginXPath.get_element_info(element_obj=el, timeout=1.0)
        self.assertEqual(info["id"], "order-input")
        self.assertEqual(info["attributes"]["name"], "order_no")
        self.assertEqual(info["frame_url_match"], "frame-pay")

    def test_get_similar_elements_and_empty_timeout(self):
        def fake_exec(code: str, frame_match: str):
            if "iframeCount" in code:
                return {"href": "/frames/list", "title": "List", "readyState": "complete", "iframeCount": 0}
            if "//li[@class='missing']" in code:
                return []
            return [
                {"element_id": "axp_10", "index": 0, "tag": "li", "text": "Item A", "visible": True, "rect": {"left": 0, "top": 0, "width": 80, "height": 20}},
                {"element_id": "axp_11", "index": 1, "tag": "li", "text": "Item B", "visible": True, "rect": {"left": 0, "top": 24, "width": 80, "height": 20}},
            ]

        ctx = CrossOriginXPath.init_iframe(None, frame_url_match="frame-list", js_executor=fake_exec, timeout=1.0)
        items = CrossOriginXPath.get_similar_elements(ctx, "//li[@class='row']", max_count=2, timeout=1.0)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["text"], "Item A")
        self.assertEqual(items[1]["xpath"], "//li[@class='row']")

        empty = CrossOriginXPath.get_similar_elements(ctx, "//li[@class='missing']", timeout=0.25)
        self.assertEqual(empty, [])

    def test_wait_element_appear_visible_disappear(self):
        probes = [
            {"count": 0, "visibleCount": 0},
            {"count": 1, "visibleCount": 0},
            {"count": 1, "visibleCount": 1},
            {"count": 0, "visibleCount": 0},
        ]
        state = {"i": 0}

        def fake_exec(code: str, frame_match: str):
            if "iframeCount" in code:
                return {"href": "/frames/wait", "title": "Wait", "readyState": "complete", "iframeCount": 0}
            idx = min(state["i"], len(probes) - 1)
            state["i"] += 1
            return probes[idx]

        ctx = CrossOriginXPath.init_iframe(None, frame_url_match="frame-wait", js_executor=fake_exec, timeout=1.0)

        r_appear = CrossOriginXPath.wait_element(ctx, "//div[@id='toast']", wait_state="appear", timeout=1.0, poll_interval=0.05)
        self.assertTrue(r_appear["matched"])
        self.assertEqual(r_appear["count"], 1)

        r_visible = CrossOriginXPath.wait_element(ctx, "//div[@id='toast']", wait_state="visible", timeout=1.0, poll_interval=0.05)
        self.assertTrue(r_visible["matched"])

        r_disappear = CrossOriginXPath.wait_element(ctx, "//div[@id='toast']", wait_state="disappear", timeout=1.0, poll_interval=0.05)
        self.assertTrue(r_disappear["matched"])
        self.assertEqual(r_disappear["count"], 0)

    def test_validation_errors(self):
        with self.assertRaises(ValueError):
            CrossOriginXPath.switch_iframe({"frame_url_match": ""}, switch_mode="unknown")
        with self.assertRaises(ValueError):
            CrossOriginXPath.get_element({"frame_url_match": ""}, "")
        with self.assertRaises(ValueError):
            CrossOriginXPath.wait_element({"frame_url_match": ""}, "//div", wait_state="invalid")
        with self.assertRaises(ValueError):
            CrossOriginXPath.get_attribute(iframe_ctx={"frame_url_match": ""}, attr_name="", xpath="//div")


if __name__ == "__main__":
    unittest.main()
