"""数学函数指令集（MathExt）。

提供 16 个原子数学与随机函数：
取整除、随机元素、整数随机数、浮点舍入、取整、平方根、y次方、log10对数、
对数、公约数、取余、小于取整、阶乘、绝对值、e的x次方、大于取整。
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_EVEN, ROUND_HALF_UP
import math
import random
from typing import Any

from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta
from astronverse.actionlib.atomic import atomicMg


def _to_number(value: Any, name: str = "number") -> int | float:
    if isinstance(value, bool):
        raise ValueError(f"参数 {name} 不能为布尔值")
    if isinstance(value, (int, float)):
        if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
            raise ValueError(f"参数 {name} 不能为 NaN 或无穷大")
        return value
    if isinstance(value, Decimal):
        return int(value) if value == int(value) else float(value)
    if isinstance(value, str):
        s = value.strip()
        if not s:
            raise ValueError(f"参数 {name} 不能为空")
        try:
            if s.lstrip("+-").isdigit():
                return int(s)
            val = float(s)
            if math.isnan(val) or math.isinf(val):
                raise ValueError(f"参数 {name} 不能为 NaN 或无穷大")
            return val
        except ValueError as exc:
            raise ValueError(f"参数 {name} 不是有效数字: {value!r}") from exc
    raise ValueError(f"参数 {name} 必须为数字，当前类型: {type(value).__name__}")


def _to_int(value: Any, name: str = "value") -> int:
    num = _to_number(value, name=name)
    if isinstance(num, int):
        return num
    if float(num).is_integer():
        return int(num)
    raise ValueError(f"参数 {name} 必须为整数，当前值: {value!r}")


def _make_rng(seed: Any = None) -> random.Random:
    if seed is None or (isinstance(seed, str) and not seed.strip()):
        return random.Random()
    return random.Random(seed)


class MathExt:
    """数学函数指令集。"""

    @staticmethod
    @atomicMg.atomic(
        "MathExt",
        inputList=[
            atomicMg.param("dividend", types="Any"),
            atomicMg.param("divisor", types="Any"),
        ],
        outputList=[atomicMg.param("quotient", types="Any")],
    )
    def floor_div(dividend: Any, divisor: Any) -> int | float:
        """取整除：返回 dividend // divisor 的商。"""
        a = _to_number(dividend, "dividend")
        b = _to_number(divisor, "divisor")
        if b == 0:
            raise ValueError("除数 divisor 不能为 0")
        if isinstance(a, int) and isinstance(b, int):
            return a // b
        da = Decimal(str(a))
        db = Decimal(str(b))
        q = int(math.floor(float(da / db)))
        return q

    @staticmethod
    @atomicMg.atomic(
        "MathExt",
        inputList=[
            atomicMg.param("sequence", types="Any"),
            atomicMg.param("count", types="Int", required=False),
            atomicMg.param("unique", types="Bool", required=False),
            atomicMg.param("seed", types="Any", required=False),
        ],
        outputList=[atomicMg.param("chosen", types="Any")],
    )
    def random_choice(
        sequence: Any,
        count: int = 1,
        unique: bool = False,
        seed: Any = None,
    ) -> Any:
        """随机元素：从列表、元组、字符串或集合中随机抽取一个或多个元素。"""
        if sequence is None:
            raise ValueError("sequence 不能为空")
        if isinstance(sequence, (list, tuple, str)):
            items = list(sequence)
        elif isinstance(sequence, (set, frozenset)):
            items = list(sequence)
        else:
            raise ValueError(f"sequence 必须为列表、元组、字符串或集合，当前类型: {type(sequence).__name__}")
        if not items:
            raise ValueError("sequence 不能为空序列")

        n = _to_int(count, "count")
        if n < 1:
            raise ValueError("count 必须大于等于 1")

        rng = _make_rng(seed)
        if n == 1:
            return rng.choice(items)
        if unique:
            if n > len(items):
                raise ValueError(f"不放回抽样数量 count({n}) 不能大于序列长度({len(items)})")
            return rng.sample(items, n)
        return [rng.choice(items) for _ in range(n)]

    @staticmethod
    @atomicMg.atomic(
        "MathExt",
        inputList=[
            atomicMg.param("min_val", types="Int"),
            atomicMg.param("max_val", types="Int"),
            atomicMg.param("count", types="Int", required=False),
            atomicMg.param("unique", types="Bool", required=False),
            atomicMg.param("seed", types="Any", required=False),
        ],
        outputList=[atomicMg.param("random_value", types="Any")],
    )
    def random_int(
        min_val: int = 0,
        max_val: int = 100,
        count: int = 1,
        unique: bool = False,
        seed: Any = None,
    ) -> int | list[int]:
        """整数随机数：生成闭区间 [min_val, max_val] 内的随机整数。"""
        lo = _to_int(min_val, "min_val")
        hi = _to_int(max_val, "max_val")
        if lo > hi:
            raise ValueError(f"最小值 min_val({lo}) 不能大于最大值 max_val({hi})")
        n = _to_int(count, "count")
        if n < 1:
            raise ValueError("count 必须大于等于 1")

        rng = _make_rng(seed)
        if n == 1:
            return rng.randint(lo, hi)
        if unique:
            span = hi - lo + 1
            if n > span:
                raise ValueError(f"不重复随机整数数量 count({n}) 超出区间大小({span})")
            return rng.sample(range(lo, hi + 1), n)
        return [rng.randint(lo, hi) for _ in range(n)]

    @staticmethod
    @atomicMg.atomic(
        "MathExt",
        inputList=[
            atomicMg.param("number", types="Any"),
            atomicMg.param("ndigits", types="Int", required=False),
            atomicMg.param(
                "rounding_mode",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.SELECT.value,
                    params={
                        "filters": [
                            {"label": "四舍五入 (half_up)", "value": "half_up"},
                            {"label": "银行家舍入 (half_even)", "value": "half_even"},
                        ]
                    },
                ),
                required=False,
            ),
        ],
        outputList=[atomicMg.param("rounded", types="Any")],
    )
    def round_float(
        number: Any,
        ndigits: int = 2,
        rounding_mode: str = "half_up",
    ) -> int | float:
        """浮点舍入：按指定小数位数与舍入规则对数值进行舍入。"""
        num = _to_number(number, "number")
        digits = _to_int(ndigits, "ndigits")
        mode = str(rounding_mode or "half_up").strip().lower()
        if mode == "half_up":
            rounding = ROUND_HALF_UP
        elif mode == "half_even":
            rounding = ROUND_HALF_EVEN
        else:
            raise ValueError(f"不支持的 rounding_mode: {rounding_mode}")

        try:
            d = Decimal(str(num))
        except InvalidOperation as exc:
            raise ValueError(f"无法转换数值: {number!r}") from exc

        if digits <= 0:
            quant = Decimal("1").scaleb(-digits) if digits < 0 else Decimal("1")
            res = d.quantize(quant, rounding=rounding)
            return int(res)
        quant = Decimal("1").scaleb(-digits)
        res = d.quantize(quant, rounding=rounding)
        return float(res)

    @staticmethod
    @atomicMg.atomic(
        "MathExt",
        inputList=[atomicMg.param("number", types="Any")],
        outputList=[atomicMg.param("truncated", types="Int")],
    )
    def trunc(number: Any) -> int:
        """取整：向零截断小数部分并返回整数。"""
        num = _to_number(number, "number")
        return math.trunc(num)

    @staticmethod
    @atomicMg.atomic(
        "MathExt",
        inputList=[atomicMg.param("number", types="Any")],
        outputList=[atomicMg.param("sqrt_value", types="Float")],
    )
    def sqrt(number: Any) -> float:
        """平方根：返回非负实数的算术平方根。"""
        num = _to_number(number, "number")
        if num < 0:
            raise ValueError(f"不能对负数求平方根: {num}")
        return math.sqrt(num)

    @staticmethod
    @atomicMg.atomic(
        "MathExt",
        inputList=[
            atomicMg.param("base", types="Any"),
            atomicMg.param("exponent", types="Any"),
        ],
        outputList=[atomicMg.param("power_value", types="Any")],
    )
    def power(base: Any, exponent: Any) -> int | float:
        """y次方：返回 base 的 exponent 次幂。"""
        x = _to_number(base, "base")
        y = _to_number(exponent, "exponent")
        if x == 0 and y < 0:
            raise ValueError("0 不能求负次幂")
        if x < 0 and not isinstance(y, int) and not float(y).is_integer():
            raise ValueError("负数不能求非整数实数次幂")
        if isinstance(x, int) and isinstance(y, int) and y >= 0:
            return x**y
        return math.pow(x, y)

    @staticmethod
    @atomicMg.atomic(
        "MathExt",
        inputList=[atomicMg.param("number", types="Any")],
        outputList=[atomicMg.param("log10_value", types="Float")],
    )
    def log10(number: Any) -> float:
        """log10对数：返回以 10 为底的对数。"""
        num = _to_number(number, "number")
        if num <= 0:
            raise ValueError(f"对数真数必须大于 0，当前值: {num}")
        return math.log10(num)

    @staticmethod
    @atomicMg.atomic(
        "MathExt",
        inputList=[
            atomicMg.param("number", types="Any"),
            atomicMg.param("base", types="Any", required=False),
        ],
        outputList=[atomicMg.param("log_value", types="Float")],
    )
    def log(number: Any, base: Any = None) -> float:
        """对数：返回自然对数（base 为空）或指定底数 base 的对数。"""
        num = _to_number(number, "number")
        if num <= 0:
            raise ValueError(f"对数真数必须大于 0，当前值: {num}")
        if base is None or (isinstance(base, str) and not base.strip()):
            return math.log(num)
        b = _to_number(base, "base")
        if b <= 0 or b == 1:
            raise ValueError(f"对数底数必须大于 0 且不等于 1，当前值: {b}")
        return math.log(num, b)

    @staticmethod
    @atomicMg.atomic(
        "MathExt",
        inputList=[
            atomicMg.param("a", types="Int"),
            atomicMg.param("b", types="Int"),
            atomicMg.param("extra_numbers", types="List", required=False),
        ],
        outputList=[atomicMg.param("gcd_value", types="Int")],
    )
    def gcd(a: int, b: int, extra_numbers: list[Any] | None = None) -> int:
        """公约数：返回两个或多个整数的最大公约数。"""
        nums = [_to_int(a, "a"), _to_int(b, "b")]
        if extra_numbers:
            nums.extend(_to_int(item, "extra_numbers") for item in extra_numbers)
        return math.gcd(*nums)

    @staticmethod
    @atomicMg.atomic(
        "MathExt",
        inputList=[
            atomicMg.param("dividend", types="Any"),
            atomicMg.param("divisor", types="Any"),
        ],
        outputList=[atomicMg.param("remainder", types="Any")],
    )
    def modulo(dividend: Any, divisor: Any) -> int | float:
        """取余：返回 dividend 除以 divisor 的余数（与 Python % 语义一致，避免浮点误差）。"""
        a = _to_number(dividend, "dividend")
        b = _to_number(divisor, "divisor")
        if b == 0:
            raise ValueError("除数 divisor 不能为 0")
        if isinstance(a, int) and isinstance(b, int):
            return a % b
        da = Decimal(str(a))
        db = Decimal(str(b))
        # Python modulo semantics: a - floor(a / b) * b
        q = Decimal(math.floor(float(da / db)))
        rem = da - q * db
        return int(rem) if rem == int(rem) else float(rem)

    @staticmethod
    @atomicMg.atomic(
        "MathExt",
        inputList=[atomicMg.param("number", types="Any")],
        outputList=[atomicMg.param("floor_value", types="Int")],
    )
    def floor(number: Any) -> int:
        """小于取整：向下取整，返回不大于 number 的最大整数。"""
        num = _to_number(number, "number")
        return math.floor(num)

    @staticmethod
    @atomicMg.atomic(
        "MathExt",
        inputList=[atomicMg.param("n", types="Int")],
        outputList=[atomicMg.param("factorial_value", types="Int")],
    )
    def factorial(n: int) -> int:
        """阶乘：返回非负整数 n 的阶乘 n!。"""
        val = _to_int(n, "n")
        if val < 0:
            raise ValueError(f"阶乘参数 n 不能为负数: {val}")
        return math.factorial(val)

    @staticmethod
    @atomicMg.atomic(
        "MathExt",
        inputList=[atomicMg.param("number", types="Any")],
        outputList=[atomicMg.param("abs_result", types="Any")],
    )
    def abs_value(number: Any) -> int | float:
        """绝对值：返回数值的绝对值。"""
        num = _to_number(number, "number")
        return abs(num)

    @staticmethod
    @atomicMg.atomic(
        "MathExt",
        inputList=[atomicMg.param("x", types="Any")],
        outputList=[atomicMg.param("exp_value", types="Float")],
    )
    def exp(x: Any) -> float:
        """e的x次方：返回自然常数 e 的 x 次幂。"""
        val = _to_number(x, "x")
        return math.exp(val)

    @staticmethod
    @atomicMg.atomic(
        "MathExt",
        inputList=[atomicMg.param("number", types="Any")],
        outputList=[atomicMg.param("ceil_value", types="Int")],
    )
    def ceil(number: Any) -> int:
        """大于取整：向上取整，返回不小于 number 的最小整数。"""
        num = _to_number(number, "number")
        return math.ceil(num)
