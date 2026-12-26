"""WaitAnyWin 单元测试。"""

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

from astronverse.winelement.wait_any_win import WaitAnyWin


class TestWaitAnyWin(unittest.TestCase):
    def test_wait_any_win_element(self) -> None:
        res = WaitAnyWin.wait_any_element(
            elements=[
                {"name": "确定", "control_type": "Button"},
                {"name": "登录成功", "automation_id": "lblOk"},
            ],
            timeout=0.5,
            poll_interval=0.01,
            checker=lambda spec: spec.get("automation_id") == "lblOk",
        )
        self.assertTrue(res["found"])
        self.assertEqual(res["matched_index"], 1)
        self.assertEqual(res["matched_name"], "登录成功")

    def test_combine_and_wait_any_win_group(self) -> None:
        g1 = WaitAnyWin.combine_elements(
            element_1={"name": "错误提示"},
            element_2={"name": "关闭"},
            group_name="error_dialog",
        )
        g2 = WaitAnyWin.combine_elements(
            elements=[{"name": "主窗口"}, {"name": "导出按钮"}],
            group_name="main_ready",
        )
        visible_names = {"主窗口", "导出按钮"}
        res = WaitAnyWin.wait_any_group(
            groups=[g1, g2],
            timeout=0.5,
            poll_interval=0.01,
            checker=lambda spec: spec.get("name") in visible_names,
        )
        self.assertTrue(res["found"])
        self.assertEqual(res["matched_group_index"], 1)
        self.assertEqual(res["matched_group_name"], "main_ready")
        self.assertEqual(res["matched_elements"], ["主窗口", "导出按钮"])


if __name__ == "__main__":
    unittest.main()
