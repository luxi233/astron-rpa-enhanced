"""数学函数指令集（MathExt）单元测试。"""

from __future__ import annotations

import math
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

from astronverse.dataprocess.math_ext import MathExt


class TestMathExt(unittest.TestCase):
    def test_floor_div_and_modulo(self) -> None:
        self.assertEqual(MathExt.floor_div(17, 5), 3)
        self.assertEqual(MathExt.floor_div(-7, 2), -4)
        self.assertEqual(MathExt.floor_div("10.5", "2.5"), 4)
        self.assertEqual(MathExt.modulo(17, 5), 2)
        self.assertEqual(MathExt.modulo(5.5, 2.0), 1.5)
        with self.assertRaises(ValueError):
            MathExt.floor_div(10, 0)
        with self.assertRaises(ValueError):
            MathExt.modulo(10, 0)

    def test_random_choice_and_random_int(self) -> None:
        val = MathExt.random_choice(["a", "b", "c"], seed=42)
        self.assertIn(val, ["a", "b", "c"])
        sample = MathExt.random_choice([1, 2, 3, 4], count=3, unique=True, seed=7)
        self.assertEqual(len(sample), 3)
        self.assertEqual(len(set(sample)), 3)

        ri = MathExt.random_int(10, 20, seed=1)
        self.assertTrue(10 <= ri <= 20)
        ris = MathExt.random_int(1, 5, count=5, unique=True, seed=1)
        self.assertEqual(sorted(ris), [1, 2, 3, 4, 5])
        with self.assertRaises(ValueError):
            MathExt.random_int(10, 5)

    def test_rounding_and_trunc_floor_ceil(self) -> None:
        self.assertEqual(MathExt.round_float(2.5, ndigits=0, rounding_mode="half_up"), 3)
        self.assertEqual(MathExt.round_float(2.5, ndigits=0, rounding_mode="half_even"), 2)
        self.assertEqual(MathExt.round_float(1.235, ndigits=2, rounding_mode="half_up"), 1.24)
        self.assertEqual(MathExt.trunc(-3.9), -3)
        self.assertEqual(MathExt.trunc(3.9), 3)
        self.assertEqual(MathExt.floor(-3.1), -4)
        self.assertEqual(MathExt.ceil(3.1), 4)
        self.assertEqual(MathExt.ceil(-3.9), -3)

    def test_roots_powers_logs_exp_gcd_factorial_abs(self) -> None:
        self.assertAlmostEqual(MathExt.sqrt(9), 3.0)
        self.assertEqual(MathExt.power(2, 10), 1024)
        self.assertAlmostEqual(MathExt.power(9, 0.5), 3.0)
        self.assertAlmostEqual(MathExt.log10(1000), 3.0)
        self.assertAlmostEqual(MathExt.log(math.e), 1.0)
        self.assertAlmostEqual(MathExt.log(8, 2), 3.0)
        self.assertEqual(MathExt.gcd(24, 36), 12)
        self.assertEqual(MathExt.gcd(24, 36, [18]), 6)
        self.assertEqual(MathExt.factorial(5), 120)
        self.assertEqual(MathExt.abs_value("-42"), 42)
        self.assertAlmostEqual(MathExt.abs_value(-3.14), 3.14)
        self.assertAlmostEqual(MathExt.exp(1), math.e)

        with self.assertRaises(ValueError):
            MathExt.sqrt(-1)
        with self.assertRaises(ValueError):
            MathExt.log10(0)
        with self.assertRaises(ValueError):
            MathExt.log(10, 1)
        with self.assertRaises(ValueError):
            MathExt.factorial(-1)


if __name__ == "__main__":
    unittest.main()
