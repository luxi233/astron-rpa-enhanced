"""SmartPopupGuard 单元测试。"""

from __future__ import annotations

from pathlib import Path
import sys
import types
import unittest

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

try:
    from astronverse.actionlib.atomic import atomicMg  # noqa: F401
except Exception:
    atomic_mod = types.ModuleType("astronverse.actionlib.atomic")

    class _AtomicMg:
        @staticmethod
        def atomic(*args, **kwargs):
            def _dec(fn):
                return fn

            return _dec

        @staticmethod
        def param(*args, **kwargs):
            return {}

    atomic_mod.atomicMg = _AtomicMg
    sys.modules.setdefault("astronverse", types.ModuleType("astronverse"))
    sys.modules.setdefault("astronverse.actionlib", types.ModuleType("astronverse.actionlib"))
    sys.modules["astronverse.actionlib.atomic"] = atomic_mod

from astronverse.browser.core.smart_popup_guard import SmartPopupGuard


class TestSmartPopupGuard(unittest.TestCase):
    def test_start_dismiss_and_stop_guard(self) -> None:
        captured = []

        def _fake_js(code: str):
            captured.append(code)
            if "new MutationObserver" in code:
                return {"active": True, "closed_count": 2, "poll_interval_ms": 300}
            if "delete window.__astronPopupGuard" in code:
                return {"stopped": True, "was_active": True, "closed_count": 5, "logs": [{"method": "click_close"}]}
            return {"closed_count": 1, "closed_items": [{"method": "click_close", "tag": "button", "text": "关闭"}]}

        started = SmartPopupGuard.start_popup_guard(
            None,
            extra_close_selectors=[".promo-close"],
            ignore_selectors=[".checkout-modal"],
            poll_interval_ms=300,
            intercept_native_dialogs=True,
            js_executor=_fake_js,
        )
        self.assertTrue(started["active"])
        self.assertEqual(started["closed_count"], 2)
        self.assertIn(".promo-close", captured[-1])
        self.assertIn(".checkout-modal", captured[-1])

        now = SmartPopupGuard.dismiss_popups_now(None, js_executor=_fake_js)
        self.assertEqual(now["closed_count"], 1)

        stopped = SmartPopupGuard.stop_popup_guard(None, js_executor=_fake_js)
        self.assertTrue(stopped["stopped"])
        self.assertTrue(stopped["was_active"])
        self.assertEqual(stopped["closed_count"], 5)


if __name__ == "__main__":
    unittest.main()
