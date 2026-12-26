"""
Phase 13 元素定位器强化单元测试：
1. UIA 属性通配符/正则/AutomationId 匹配
2. LocatorManager 运行期自愈有界 LRU 缓存与失效自动淘汰
3. cv_template_fallback ROI 优先搜索与 NMS 次峰歧义守卫
"""

import base64
import importlib
import os
import sys
import types
import unittest
from unittest.mock import patch

# 确保 src 目录在 sys.path 中
SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

# 为 macOS/无 Windows 依赖环境提供最小 stub
if "astronverse.baseline" not in sys.modules:
    baseline_pkg = types.ModuleType("astronverse.baseline")
    logger_pkg = types.ModuleType("astronverse.baseline.logger")
    logger_mod = types.ModuleType("astronverse.baseline.logger.logger")

    class _DummyLogger:
        def info(self, *args, **kwargs):
            pass

        def debug(self, *args, **kwargs):
            pass

        def warning(self, *args, **kwargs):
            pass

        def error(self, *args, **kwargs):
            pass

    logger_mod.logger = _DummyLogger()
    sys.modules["astronverse.baseline"] = baseline_pkg
    sys.modules["astronverse.baseline.logger"] = logger_pkg
    sys.modules["astronverse.baseline.logger.logger"] = logger_mod

if "pyautogui" not in sys.modules:
    sys.modules["pyautogui"] = types.ModuleType("pyautogui")

if "uiautomation" not in sys.modules:
    uia_mod = types.ModuleType("uiautomation")

    class _DummyControl:
        pass

    uia_mod.Control = _DummyControl
    uia_mod.ControlFromHandle = lambda handle=0: None
    sys.modules["uiautomation"] = uia_mod

if "astronverse.locator.utils.window" not in sys.modules:
    win_mod = types.ModuleType("astronverse.locator.utils.window")
    win_mod.find_window_by_enum_list = lambda *a, **kw: []
    win_mod.find_window_handles_list = lambda *a, **kw: []
    win_mod.is_desktop_by_handle = lambda *a, **kw: False
    win_mod.show_desktop_rect = lambda *a, **kw: None
    win_mod.top_window = lambda *a, **kw: None
    win_mod.validate_window_rect = lambda *a, **kw: True
    sys.modules["astronverse.locator.utils.window"] = win_mod

from astronverse.locator import ILocator, PickerDomain, Rect
from astronverse.locator.core.uia_locator import UIAEle, UIAFactory, UIANode, match_uia_attr
from astronverse.locator.core.self_healing import cv_template_fallback
from astronverse.locator.locator import LocatorManager


class _FakeControl:
    def __init__(self, tag="ButtonControl", name="", cls="", automation_id="", value=None):
        self.ControlTypeName = tag
        self.Name = name
        self.ClassName = cls
        self.AutomationId = automation_id
        self._value = value

    def GetValuePattern(self):
        class _VP:
            def __init__(self, v):
                self.Value = v

        return _VP(self._value)


class _DummyLocator(ILocator):
    def __init__(self, tag="ok"):
        self.tag = tag

    def rect(self):
        return Rect(0, 0, 100, 40)

    def control(self):
        return self.tag


class TestUIAMatching(unittest.TestCase):
    def test_match_uia_attr_exact_wildcard_regex(self):
        self.assertTrue(match_uia_attr("提交订单", "提交订单"))
        self.assertFalse(match_uia_attr("提交订单", "取消订单"))
        # 通配符
        self.assertTrue(match_uia_attr("提交订单 (*)", "提交订单 (12)"))
        self.assertTrue(match_uia_attr("Tab_?", "Tab_3"))
        self.assertFalse(match_uia_attr("Tab_?", "Tab_30"))
        # 正则
        self.assertTrue(match_uia_attr(r"re:^订单\s*#\d+$", "订单 #2026001"))
        self.assertFalse(match_uia_attr(r"re:^订单\s*#\d+$", "发票 #2026001"))
        # 非法正则安全降级为等值比较
        self.assertTrue(match_uia_attr("re:[unclosed", "re:[unclosed"))
        self.assertFalse(match_uia_attr("re:[unclosed", "other"))
        # 空值
        self.assertTrue(match_uia_attr(None, ""))
        self.assertTrue(match_uia_attr("", None))

    def test_compare_node_with_automation_id_and_wildcard(self):
        ctrl = _FakeControl(
            tag="ButtonControl",
            name="保存草稿 (3)",
            cls="WindowsForms10.BUTTON.app.0.141b42a",
            automation_id="btnSaveDraft",
        )
        ele = UIAEle(ctrl, index=0)
        self.assertEqual(ele.automation_id, "btnSaveDraft")

        node_ok = UIANode(
            tag_name="ButtonControl",
            checked=True,
            disable_keys=[],
            cls="WindowsForms10.BUTTON.*",
            name="保存草稿 (*)",
            automation_id="btnSaveDraft",
        )
        self.assertTrue(
            UIAFactory.__compare_node_and_uia_ele__(
                ele, node_ok, ["tag_name", "name", "cls", "value", "automation_id"]
            )
        )

        node_bad_aid = UIANode(
            tag_name="ButtonControl",
            checked=True,
            disable_keys=[],
            cls="WindowsForms10.BUTTON.*",
            name="保存草稿 (*)",
            automation_id="btnSubmit",
        )
        self.assertFalse(
            UIAFactory.__compare_node_and_uia_ele__(
                ele, node_bad_aid, ["tag_name", "name", "cls", "value", "automation_id"]
            )
        )

        # 禁用 automation_id 后应跳过比对
        node_disabled_aid = UIANode(
            tag_name="ButtonControl",
            checked=True,
            disable_keys=["automation_id"],
            cls="WindowsForms10.BUTTON.*",
            name="保存草稿 (*)",
            automation_id="btnSubmit",
        )
        self.assertTrue(
            UIAFactory.__compare_node_and_uia_ele__(
                ele, node_disabled_aid, ["tag_name", "name", "cls", "value", "automation_id"]
            )
        )


class TestLocatorHealedCache(unittest.TestCase):
    def test_healed_cache_hit_and_stale_eviction(self):
        mgr = LocatorManager()
        calls = []
        fail_relaxed = {"value": False}

        def fake_uia_find(ele, picker_type, **kwargs):
            leaf = ele["path"][-1]
            calls.append(leaf.get("index"))
            # 带 index=5 的原始选择器失败，松弛后 index=None 的选择器成功
            if leaf.get("index") is None:
                if fail_relaxed["value"]:
                    return None
                return _DummyLocator("healed")
            return None

        mgr.locator_handler[PickerDomain.UIA.value] = [lambda: fake_uia_find]

        element = {
            "type": PickerDomain.UIA.value,
            "picker_type": "ELEMENT",
            "app": "erp.exe",
            "path": [
                {"tag_name": "WindowControl", "name": "ERP", "checked": True, "disable_keys": []},
                {
                    "tag_name": "ButtonControl",
                    "name": "确认提交",
                    "index": 5,
                    "checked": True,
                    "disable_keys": [],
                },
            ],
        }

        # 第 1 次：主定位失败 (index=5) -> 自愈松弛成功 (index=None) -> 写入缓存
        r1 = mgr.locator(element)
        self.assertIsNotNone(r1)
        self.assertEqual(calls, [5, None])
        self.assertEqual(len(mgr._healed_cache), 1)

        # 第 2 次：直接命中缓存，跳过主定位 (不再出现 index=5)
        r2 = mgr.locator(element)
        self.assertIsNotNone(r2)
        self.assertEqual(calls, [5, None, None])

        # 第 3 次：缓存失效 -> 自动淘汰缓存并回退主定位
        fail_relaxed["value"] = True
        r3 = mgr.locator(element, enable_self_healing=False)
        self.assertIsNone(r3)
        self.assertEqual(len(mgr._healed_cache), 0)

    def test_healed_cache_lru_bound_and_clear(self):
        mgr = LocatorManager()
        mgr._healed_cache_max_size = 2
        mgr._remember_healed("k1", {"id": 1})
        mgr._remember_healed("k2", {"id": 2})
        mgr._remember_healed("k3", {"id": 3})
        self.assertEqual(list(mgr._healed_cache.keys()), ["k2", "k3"])
        mgr.clear_healed_cache()
        self.assertEqual(len(mgr._healed_cache), 0)


class TestCVTemplateROIAmbiguity(unittest.TestCase):
    def test_roi_first_and_nms_ambiguity_guard(self):
        try:
            import numpy as np
        except Exception:
            self.skipTest("numpy not available")

        # 构造一个最小假 cv2 模块（即使本机未安装 opencv-python 也能完整验证 ROI 裁剪与 NMS 守卫）
        fake_cv2 = types.ModuleType("cv2")
        fake_cv2.IMREAD_COLOR = 1
        fake_cv2.COLOR_BGR2GRAY = 6
        fake_cv2.INTER_AREA = 3
        fake_cv2.TM_CCOEFF_NORMED = 5

        def _imdecode(arr, flag):
            # 返回 10x10 模板
            tpl = np.zeros((10, 10, 3), dtype=np.uint8)
            tpl[2:8, 2:8] = 200
            return tpl

        def _cvtColor(img, code):
            if img.ndim == 3:
                return img[:, :, 0]
            return img

        def _resize(img, dsize, interpolation=None):
            w, h = dsize
            return np.full((h, w), 128, dtype=np.uint8)

        def _matchTemplate(img, tpl, method):
            ih, iw = img.shape[:2]
            th, tw = tpl.shape[:2]
            rh, rw = ih - th + 1, iw - tw + 1
            res = np.zeros((rh, rw), dtype=np.float32)
            # 在图像里寻找精确匹配的 10x10 块（步长 5 覆盖任意对齐偏移）
            for y in range(0, rh, 5):
                for x in range(0, rw, 5):
                    if np.array_equal(img[y : y + th, x : x + tw], tpl):
                        res[y, x] = 0.99
            return res

        def _minMaxLoc(res):
            idx = int(np.argmax(res))
            y, x = divmod(idx, res.shape[1])
            return float(np.min(res)), float(res[y, x]), (0, 0), (int(x), int(y))

        fake_cv2.imdecode = _imdecode
        fake_cv2.cvtColor = _cvtColor
        fake_cv2.resize = _resize
        fake_cv2.matchTemplate = _matchTemplate
        fake_cv2.minMaxLoc = _minMaxLoc

        # 构造包含两个完全相同按钮图案的 400x400 屏幕（一个在 (40,40)，另一个在 (300,300)）
        screen = np.zeros((400, 400, 3), dtype=np.uint8)
        screen[42:48, 42:48] = 200
        screen[302:308, 302:308] = 200
        dummy_b64 = base64.b64encode(b"fake").decode("ascii")

        with patch.dict(sys.modules, {"cv2": fake_cv2}):
            # 1) 无历史 rect 时，全屏出现两个 0.99 相同峰值 -> NMS 歧义守卫拒绝盲点
            ele_no_rect = {"img": {"self": dummy_b64}}
            hit_ambiguous = cv_template_fallback(
                ele_no_rect, scales=(1.0,), screen_grabber=lambda: screen
            )
            self.assertIsNone(hit_ambiguous)

            # 2) 提供靠近 (300, 300) 的历史 rect -> ROI 优先命中第二个按钮，不受 (40, 40) 干扰
            ele_with_rect = {
                "img": {"self": dummy_b64},
                "rect": {"left": 295, "top": 295, "right": 315, "bottom": 315},
            }
            hit_roi = cv_template_fallback(
                ele_with_rect,
                scales=(1.0,),
                screen_grabber=lambda: screen,
                roi_margin=40,
            )
            self.assertIsNotNone(hit_roi)
            self.assertEqual(hit_roi.rect().left, 300)
            self.assertEqual(hit_roi.rect().top, 300)
            self.assertIn("roi=True", hit_roi.healing_report.detail)


if __name__ == "__main__":
    unittest.main()
