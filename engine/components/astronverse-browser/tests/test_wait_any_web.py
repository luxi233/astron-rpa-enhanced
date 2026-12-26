"""WaitAnyWeb 单元测试。"""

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
    actionlib_mod = types.ModuleType("astronverse.actionlib")

    class _AtomicFormType:
        class _Val:
            def __init__(self, v):
                self.value = v

        SELECT = _Val("SELECT")

    class _AtomicFormTypeMeta:
        def __init__(self, *args, **kwargs):
            pass

    actionlib_mod.AtomicFormType = _AtomicFormType
    actionlib_mod.AtomicFormTypeMeta = _AtomicFormTypeMeta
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
    sys.modules["astronverse.actionlib"] = actionlib_mod
    sys.modules["astronverse.actionlib.atomic"] = atomic_mod

from astronverse.browser.core.wait_any_web import WaitAnyWeb


class TestWaitAnyWeb(unittest.TestCase):
    def test_wait_any_element_and_timeout(self) -> None:
        calls = {"n": 0}

        def _checker(sel: str) -> bool:
            calls["n"] += 1
            return sel == "#login-ok" and calls["n"] >= 3

        res = WaitAnyWeb.wait_any_element(
            None,
            elements=["#captcha", "#login-ok"],
            timeout=1.0,
            poll_interval=0.01,
            checker=_checker,
        )
        self.assertTrue(res["found"])
        self.assertEqual(res["matched_index"], 1)
        self.assertEqual(res["matched_selector"], "#login-ok")

        miss = WaitAnyWeb.wait_any_element(
            None,
            elements=["#never"],
            timeout=0.03,
            poll_interval=0.01,
            checker=lambda _: False,
        )
        self.assertFalse(miss["found"])
        self.assertEqual(miss["matched_index"], -1)

    def test_combine_and_wait_any_group(self) -> None:
        g1 = WaitAnyWeb.combine_elements(element_1="#err-banner", element_2="#retry-btn", group_name="error_state")
        g2 = WaitAnyWeb.combine_elements(elements=["#table-body", "#pager"], group_name="ready_state")

        present = {"#table-body", "#pager"}
        res = WaitAnyWeb.wait_any_group(
            None,
            groups=[g1, g2],
            timeout=0.5,
            poll_interval=0.01,
            checker=lambda s: s in present,
        )
        self.assertTrue(res["found"])
        self.assertEqual(res["matched_group_index"], 1)
        self.assertEqual(res["matched_group_name"], "ready_state")
        self.assertEqual(res["matched_elements"], ["#table-body", "#pager"])


if __name__ == "__main__":
    unittest.main()
