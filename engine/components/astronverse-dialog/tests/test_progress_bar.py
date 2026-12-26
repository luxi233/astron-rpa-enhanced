"""单元测试：进度条指令集 4 条原子指令（初始化、递增/设值/百分比更新、设置描述、获取进度与自动关闭）。"""

from __future__ import annotations

import os
import sys
import types
import unittest

SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

if "astronverse.actionlib" not in sys.modules:
    actionlib_pkg = types.ModuleType("astronverse.actionlib")

    class _MetaCls(type):
        def __getattr__(cls, name):
            return types.SimpleNamespace(value=name)

    class _AtomicFormType(metaclass=_MetaCls):
        pass

    class _AtomicFormTypeMeta:
        def __init__(self, *args, **kwargs):
            pass

    actionlib_pkg.AtomicFormType = _AtomicFormType
    actionlib_pkg.AtomicFormTypeMeta = _AtomicFormTypeMeta

    atomic_mod = types.ModuleType("astronverse.actionlib.atomic")

    class _AtomicMg:
        @staticmethod
        def atomic(*args, **kwargs):
            def _dec(fn):
                return fn

            return _dec

        @staticmethod
        def param(*args, **kwargs):
            return (args, kwargs)

    atomic_mod.atomicMg = _AtomicMg
    sys.modules["astronverse.actionlib"] = actionlib_pkg
    sys.modules["astronverse.actionlib.atomic"] = atomic_mod

from astronverse.dialog.progress_bar import ProgressBar


class TestProgressBar(unittest.TestCase):
    def test_full_progress_lifecycle(self):
        # 1. 初始化进度条（关闭 GUI 弹窗确保测试环境无阻塞）
        pb = ProgressBar.init_progress(
            title="批量导出订单",
            total=20,
            initial_value=0,
            description="准备连接数据源",
            auto_close=True,
            show_window=False,
        )
        self.assertTrue(pb["progress_id"].startswith("pb_"))
        self.assertEqual(pb["current"], 0)
        self.assertEqual(pb["total"], 20)
        self.assertEqual(pb["percent"], 0.0)
        self.assertFalse(pb["completed"])
        self.assertFalse(pb["closed"])

        # 2. 递增更新（不传 progress_obj 时默认操作当前活动进度条）
        s1 = ProgressBar.update_progress(value=5, mode="increment")
        self.assertEqual(s1["current"], 5)
        self.assertEqual(s1["percent"], 25.0)

        # 3. 设置任务描述
        s2 = ProgressBar.set_description("正在写入第 2 批数据...", title="批量导出订单 (进行中)")
        self.assertEqual(s2["description"], "正在写入第 2 批数据...")
        self.assertEqual(s2["title"], "批量导出订单 (进行中)")

        # 4. 按百分比更新
        s3 = ProgressBar.update_progress(pb, value=60, mode="percent")
        self.assertEqual(s3["current"], 12)
        self.assertEqual(s3["percent"], 60.0)

        # 5. 获取当前进度
        cur = ProgressBar.get_progress(pb)
        self.assertEqual(cur["current"], 12)
        self.assertEqual(cur["percent"], 60.0)
        self.assertEqual(cur["description"], "正在写入第 2 批数据...")

        # 6. 设为 100% 触发自动关闭
        s4 = ProgressBar.update_progress(pb, value=20, mode="set", description="全部导出完成")
        self.assertEqual(s4["current"], 20)
        self.assertEqual(s4["percent"], 100.0)
        self.assertTrue(s4["completed"])
        self.assertTrue(s4["closed"])
        self.assertEqual(s4["eta_seconds"], 0.0)

    def test_invalid_total_raises(self):
        with self.assertRaises(ValueError):
            ProgressBar.init_progress(total=0, show_window=False)


if __name__ == "__main__":
    unittest.main()
