"""动态调用指令集单元测试。"""

from __future__ import annotations

import json
import sys
import tempfile
import types
import unittest
from pathlib import Path

CTRL_SRC = Path(__file__).resolve().parents[1] / "src"
if CTRL_SRC.exists() and str(CTRL_SRC) not in sys.path:
    sys.path.insert(0, str(CTRL_SRC))

try:
    from astronverse.actionlib.atomic import atomicMg as _atomic_mg  # noqa: F401
except Exception:
    actionlib_mod = types.ModuleType("astronverse.actionlib")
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

from astronverse.control.dynamic_invoke import DynamicInvoke  # noqa: E402


class TestDynamicInvoke(unittest.TestCase):
    def test_call_module_builtin_and_file(self):
        # 调用标准库模块
        val = DynamicInvoke.call_module("math", func_name="pow", args="[2, 5]")
        self.assertEqual(val, 32.0)

        # 调用本地 .py 文件中的函数与类方法
        with tempfile.TemporaryDirectory() as tmp:
            mod_file = Path(tmp) / "calc_mod.py"
            mod_file.write_text(
                "def multiply(a, b=2):\n"
                "    return a * b\n"
                "class Helper:\n"
                "    @staticmethod\n"
                "    def greet(name):\n"
                "        return f'Hi, {name}'\n",
                encoding="utf-8",
            )
            self.assertEqual(
                DynamicInvoke.call_module(str(mod_file), func_name="multiply", kwargs={"a": 6, "b": 7}),
                42,
            )
            self.assertEqual(
                DynamicInvoke.call_module(str(mod_file), func_name="Helper.greet", kwargs='{"name": "Astron"}'),
                "Hi, Astron",
            )

    def test_call_subflow_registry_and_dir(self):
        # 1. 注册表调用（单 dict 参数签名兼容）
        DynamicInvoke.register_subflow("order_sync", lambda args: {"ok": True, "order_id": args["order_id"]})
        res = DynamicInvoke.call_subflow("order_sync", inputs={"order_id": "ORD-100"})
        self.assertEqual(res, {"ok": True, "order_id": "ORD-100"})

        # 2. 按 flow_dir 动态查找子流程文件
        with tempfile.TemporaryDirectory() as tmp:
            flow_file = Path(tmp) / "invoice_flow.py"
            flow_file.write_text(
                "def main(amount=0, currency='CNY'):\n"
                "    return f'{currency} {amount}'\n",
                encoding="utf-8",
            )
            out = DynamicInvoke.call_subflow(
                "invoice_flow",
                inputs=json.dumps({"amount": 88, "currency": "CNY"}),
                flow_dir=tmp,
            )
            self.assertEqual(out, "CNY 88")

    def test_call_custom_command_registry_and_module_colon(self):
        DynamicInvoke.register_custom_command("custom.sum_pair", lambda x, y=10: x + y)
        self.assertEqual(DynamicInvoke.call_custom_command("custom.sum_pair", params={"x": 5, "y": 15}), 20)

        # 使用 module:attr 语法调用
        out = DynamicInvoke.call_custom_command("json:dumps", args=[{"a": 1}], params={"sort_keys": True})
        self.assertEqual(out, '{"a": 1}')

        # 未找到时抛出 LookupError
        with self.assertRaises(LookupError):
            DynamicInvoke.call_custom_command("nonexistent.cmd")


if __name__ == "__main__":
    unittest.main()
