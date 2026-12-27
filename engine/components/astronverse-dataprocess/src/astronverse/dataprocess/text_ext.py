"""文本扩展功能指令集（16 条指令）.

Clean-room implementation covering Chinese/Arabic numeral conversion,
line/text joining, blank line removal, punctuation & full/half-width conversion,
text diff & similarity matching, China province/city/district address parsing,
true half-up rounding, decimal truncation, number/percent conversion,
zh-en translation, and random string generation.
"""

from __future__ import annotations

import difflib
import math
import random
import re
import string
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Callable, Dict, List, Optional, Sequence, Union

from astronverse.actionlib.atomic import atomicMg
from astronverse.dataprocess.translate_ext import TranslateExt

_LOWER_DIGITS = "零一二三四五六七八九"
_UPPER_DIGITS = "零壹贰叁肆伍陆柒捌玖"
_LOWER_SMALL = ["", "十", "百", "千"]
_UPPER_SMALL = ["", "拾", "佰", "仟"]
_BIG_UNITS = ["", "万", "亿", "兆"]

_CN_DIGIT_MAP: Dict[str, int] = {
    "零": 0, "〇": 0,
    "一": 1, "壹": 1,
    "二": 2, "贰": 2, "两": 2, "兩": 2,
    "三": 3, "叁": 3,
    "四": 4, "肆": 4,
    "五": 5, "伍": 5,
    "六": 6, "陆": 6, "陸": 6,
    "七": 7, "柒": 7,
    "八": 8, "捌": 8,
    "九": 9, "玖": 9,
}
_CN_UNIT_MAP: Dict[str, int] = {
    "十": 10, "拾": 10,
    "百": 100, "佰": 100,
    "千": 1000, "仟": 1000,
    "万": 10**4, "萬": 10**4,
    "亿": 10**8, "億": 10**8,
    "兆": 10**12,
}

_MUNICIPALITIES = ("北京市", "上海市", "天津市", "重庆市", "北京", "上海", "天津", "重庆")
_PROVINCES = (
    "黑龙江省", "内蒙古自治区", "新疆维吾尔自治区", "广西壮族自治区",
    "宁夏回族自治区", "西藏自治区", "香港特别行政区", "澳门特别行政区",
    "河北省", "山西省", "辽宁省", "吉林省", "江苏省", "浙江省", "安徽省",
    "福建省", "江西省", "山东省", "河南省", "湖北省", "湖南省", "广东省",
    "海南省", "四川省", "贵州省", "云南省", "陕西省", "甘肃省", "青海省",
    "台湾省",
    "黑龙江", "内蒙古", "新疆", "广西", "宁夏", "西藏", "香港", "澳门",
    "河北", "山西", "辽宁", "吉林", "江苏", "浙江", "安徽", "福建", "江西",
    "山东", "河南", "湖北", "湖南", "广东", "海南", "四川", "贵州", "云南",
    "陕西", "甘肃", "青海", "台湾",
)


def _int_section_to_cn(sec: int, digits: str, small_units: List[str]) -> str:
    if sec == 0:
        return ""
    res = ""
    zero_flag = False
    idx = 0
    while sec > 0:
        d = sec % 10
        sec //= 10
        if d == 0:
            if res and not zero_flag:
                res = digits[0] + res
                zero_flag = True
        else:
            res = digits[d] + small_units[idx] + res
            zero_flag = False
        idx += 1
    return res


def _int_to_cn(n: int, upper: bool = False) -> str:
    digits = _UPPER_DIGITS if upper else _LOWER_DIGITS
    small_units = _UPPER_SMALL if upper else _LOWER_SMALL
    if n == 0:
        return digits[0]
    neg = n < 0
    n = abs(n)
    parts: List[str] = []
    unit_idx = 0
    need_zero = False
    while n > 0:
        sec = n % 10000
        n //= 10000
        if sec == 0:
            if parts:
                need_zero = True
        else:
            sec_str = _int_section_to_cn(sec, digits, small_units)
            chunk = sec_str + _BIG_UNITS[unit_idx]
            if need_zero:
                chunk += digits[0]
                need_zero = False
            parts.append(chunk)
            if sec < 1000 and n > 0:
                need_zero = True
        unit_idx += 1
    out = "".join(reversed(parts))
    if not upper and out.startswith("一十"):
        out = out[1:]
    return ("负" + out) if neg else out


class TextExt:
    """文本扩展功能指令集（16 条）."""

    # 1. 阿拉伯数字转汉字
    @staticmethod
    @atomicMg.atomic("TextExt", inputList=[], outputList=[atomicMg.param("chinese_text", types="Str")])
    def arabic_to_chinese(
        number: Union[int, float, str],
        style: str = "lower",
    ) -> str:
        st = str(style or "lower").strip().lower()
        dec = Decimal(str(number).strip().replace(",", ""))
        neg = dec < 0
        dec = abs(dec)

        if st == "rmb":
            q = dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            int_part = int(q)
            cents = int((q - int_part) * 100)
            jiao, fen = divmod(cents, 10)
            prefix = "负" if neg else ""
            int_cn = _int_to_cn(int_part, upper=True) + "元"
            if jiao == 0 and fen == 0:
                return prefix + int_cn + "整"
            frac = ""
            if jiao > 0:
                frac += _UPPER_DIGITS[jiao] + "角"
            elif int_part > 0:
                frac += "零"
            if fen > 0:
                frac += _UPPER_DIGITS[fen] + "分"
            return prefix + int_cn + frac

        upper = st == "upper"
        digits = _UPPER_DIGITS if upper else _LOWER_DIGITS
        s = format(dec.normalize(), "f")
        if "." in s:
            int_s, frac_s = s.split(".", 1)
            int_cn = _int_to_cn(int(int_s), upper=upper)
            frac_cn = "".join(digits[int(ch)] for ch in frac_s)
            out = f"{int_cn}点{frac_cn}"
        else:
            out = _int_to_cn(int(s), upper=upper)
        return ("负" + out) if neg else out

    # 2. 汉字转阿拉伯数字
    @staticmethod
    @atomicMg.atomic("TextExt", inputList=[], outputList=[atomicMg.param("number", types="Any")])
    def chinese_to_arabic(text: str) -> Union[int, float]:
        s = str(text or "").strip()
        if not s:
            raise ValueError("Input Chinese numeral text cannot be empty")
        neg = False
        if s.startswith(("负", "負")):
            neg = True
            s = s[1:]
        s = s.replace("整", "").replace("正", "").replace("人民币", "").replace("元", "点").replace("圆", "点")

        # Handle 角 / 分 financial tail
        if "角" in s or "分" in s:
            int_part_str, _, tail = s.partition("点")
            int_val = TextExt.chinese_to_arabic(int_part_str) if int_part_str else 0
            frac = 0.0
            m_jiao = re.search(r"([零〇一壹二贰两兩三叁四肆五伍六陆陸七柒八捌九玖])角", tail)
            m_fen = re.search(r"([零〇一壹二贰两兩三叁四肆五伍六陆陸七柒八捌九玖])分", tail)
            if m_jiao:
                frac += _CN_DIGIT_MAP[m_jiao.group(1)] * 0.1
            if m_fen:
                frac += _CN_DIGIT_MAP[m_fen.group(1)] * 0.01
            val = round(float(int_val) + frac, 4)
            return -val if neg else val

        frac_str = ""
        if "点" in s or "點" in s:
            parts = re.split(r"[点點]", s, maxsplit=1)
            s, frac_str = parts[0], parts[1]

        total = 0
        section = 0
        num = 0
        for ch in s:
            if ch in _CN_DIGIT_MAP:
                num = _CN_DIGIT_MAP[ch]
            elif ch in _CN_UNIT_MAP:
                unit = _CN_UNIT_MAP[ch]
                if unit >= 10000:
                    section = (section + num) * unit if (section + num) > 0 else unit
                    total += section
                    section = 0
                else:
                    if num == 0 and unit == 10:
                        num = 1
                    section += num * unit
                num = 0
        int_result = total + section + num

        if frac_str:
            frac_digits = "".join(str(_CN_DIGIT_MAP[c]) for c in frac_str if c in _CN_DIGIT_MAP)
            if frac_digits:
                fval = float(f"{int_result}.{frac_digits}")
                return -fval if neg else fval

        return -int_result if neg else int_result

    # 3. 多行合并成一行
    @staticmethod
    @atomicMg.atomic("TextExt", inputList=[], outputList=[atomicMg.param("merged_text", types="Str")])
    def merge_lines_to_one(
        text: str,
        separator: str = " ",
        strip_lines: bool = True,
        skip_empty: bool = True,
    ) -> str:
        lines = str(text or "").splitlines()
        out: List[str] = []
        for line in lines:
            item = line.strip() if strip_lines else line
            if skip_empty and not item:
                continue
            out.append(item)
        return str(separator).join(out)

    # 4. 合成一个文本
    @staticmethod
    @atomicMg.atomic("TextExt", inputList=[], outputList=[atomicMg.param("result_text", types="Str")])
    def concat_texts(
        items: Sequence[Any],
        separator: str = "",
        prefix: str = "",
        suffix: str = "",
        skip_empty: bool = False,
    ) -> str:
        parts: List[str] = []
        for it in (items or []):
            if it is None:
                if skip_empty:
                    continue
                s = ""
            else:
                s = str(it)
            if skip_empty and not s:
                continue
            parts.append(s)
        return f"{prefix}{str(separator).join(parts)}{suffix}"

    # 5. 去除空白行
    @staticmethod
    @atomicMg.atomic("TextExt", inputList=[], outputList=[atomicMg.param("cleaned_text", types="Str")])
    def remove_blank_lines(text: str, line_ending: str = "\n") -> str:
        lines = [ln for ln in str(text or "").splitlines() if ln.strip()]
        return line_ending.join(lines)

    # 6. 英文符号转中文
    @staticmethod
    @atomicMg.atomic("TextExt", inputList=[], outputList=[atomicMg.param("converted_text", types="Str")])
    def en_to_zh_punctuation(text: str) -> str:
        table = str.maketrans({
            ",": "，", ".": "。", "?": "？", "!": "！",
            ":": "：", ";": "；", "(": "（", ")": "）",
            "[": "【", "]": "】", "<": "《", ">": "》",
        })
        out = str(text or "").translate(table)
        # Pairwise quote conversion
        open_dq = True
        open_sq = True
        chars: List[str] = []
        for ch in out:
            if ch == '"':
                chars.append("“" if open_dq else "”")
                open_dq = not open_dq
            elif ch == "'":
                chars.append("‘" if open_sq else "’")
                open_sq = not open_sq
            else:
                chars.append(ch)
        return "".join(chars)

    # 7. 中文符号转英文
    @staticmethod
    @atomicMg.atomic("TextExt", inputList=[], outputList=[atomicMg.param("converted_text", types="Str")])
    def zh_to_en_punctuation(text: str) -> str:
        table = str.maketrans({
            "，": ",", "。": ".", "？": "?", "！": "!",
            "：": ":", "；": ";", "（": "(", "）": ")",
            "【": "[", "】": "]", "《": "<", "》": ">",
            "“": '"', "”": '"', "‘": "'", "’": "'",
            "、": ",", "—": "-", "…": "...",
        })
        return str(text or "").translate(table)

    # 8. 中文全角转半角
    @staticmethod
    @atomicMg.atomic("TextExt", inputList=[], outputList=[atomicMg.param("converted_text", types="Str")])
    def fullwidth_to_halfwidth(text: str) -> str:
        chars: List[str] = []
        for ch in str(text or ""):
            code = ord(ch)
            if code == 0x3000:
                chars.append(" ")
            elif 0xFF01 <= code <= 0xFF5E:
                chars.append(chr(code - 0xFEE0))
            else:
                chars.append(ch)
        return "".join(chars)

    # 9. 两个文本比较
    @staticmethod
    @atomicMg.atomic("TextExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def compare_texts(
        text_a: str,
        text_b: str,
        ignore_case: bool = False,
        ignore_whitespace: bool = False,
    ) -> Dict[str, Any]:
        a = str(text_a or "")
        b = str(text_b or "")
        cmp_a, cmp_b = a, b
        if ignore_case:
            cmp_a, cmp_b = cmp_a.lower(), cmp_b.lower()
        if ignore_whitespace:
            cmp_a = re.sub(r"\s+", "", cmp_a)
            cmp_b = re.sub(r"\s+", "", cmp_b)

        ratio = round(difflib.SequenceMatcher(None, cmp_a, cmp_b).ratio(), 6)
        diff = list(
            difflib.unified_diff(
                a.splitlines(), b.splitlines(), fromfile="text_a", tofile="text_b", lineterm=""
            )
        )
        added = [ln[1:] for ln in diff if ln.startswith("+") and not ln.startswith("+++")]
        removed = [ln[1:] for ln in diff if ln.startswith("-") and not ln.startswith("---")]
        return {
            "equal": cmp_a == cmp_b,
            "similarity": ratio,
            "diff_lines": diff,
            "added": added,
            "removed": removed,
        }

    # 10. 相似文本匹配
    @staticmethod
    @atomicMg.atomic("TextExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def match_similar_text(
        query: str,
        candidates: Sequence[str],
        threshold: float = 0.0,
        top_k: int = 3,
        ignore_case: bool = True,
    ) -> Dict[str, Any]:
        q = str(query or "")
        q_cmp = q.lower() if ignore_case else q
        scored: List[Dict[str, Any]] = []
        for idx, cand in enumerate(candidates or []):
            c_str = str(cand)
            c_cmp = c_str.lower() if ignore_case else c_str
            score = round(difflib.SequenceMatcher(None, q_cmp, c_cmp).ratio(), 6)
            if score >= float(threshold):
                scored.append({"text": c_str, "score": score, "index": idx})
        scored.sort(key=lambda x: x["score"], reverse=True)
        top = scored[: max(1, int(top_k))]
        return {
            "best_match": top[0]["text"] if top else "",
            "best_score": top[0]["score"] if top else 0.0,
            "matches": top,
        }

    # 11. 切分省市区地址
    @staticmethod
    @atomicMg.atomic("TextExt", inputList=[], outputList=[atomicMg.param("address", types="Dict")])
    def split_china_address(address: str) -> Dict[str, str]:
        raw = str(address or "").strip()
        rest = raw
        province = ""
        city = ""
        district = ""

        # Check municipalities first (e.g., 北京市朝阳区...)
        for m in _MUNICIPALITIES:
            if rest.startswith(m):
                province = m if m.endswith("市") else m + "市"
                city = province
                rest = rest[len(m) :].lstrip(" ")
                if rest.startswith("市辖区"):
                    rest = rest[3:]
                break

        if not province:
            for p in _PROVINCES:
                if rest.startswith(p):
                    province = p
                    rest = rest[len(p) :].lstrip(" ")
                    break

        if not city:
            m_city = re.match(r"^([\u4e00-\u9fff]{2,8}?(?:市|自治州|地区|盟))", rest)
            if m_city:
                city = m_city.group(1)
                rest = rest[len(city) :].lstrip(" ")

        m_dist = re.match(r"^([\u4e00-\u9fff]{2,8}?(?:区|县|市|旗|林区))", rest)
        if m_dist:
            district = m_dist.group(1)
            rest = rest[len(district) :].lstrip(" ")

        return {
            "province": province,
            "city": city,
            "district": district,
            "detail": rest.strip(),
            "original": raw,
        }

    # 12. 四舍五入
    @staticmethod
    @atomicMg.atomic("TextExt", inputList=[], outputList=[atomicMg.param("rounded", types="Any")])
    def round_number(
        number: Union[int, float, str],
        digits: int = 2,
    ) -> Union[int, float]:
        d = Decimal(str(number).strip())
        n = int(digits)
        if n <= 0:
            q = d.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
            return int(q)
        quant = Decimal("1." + "0" * n)
        return float(d.quantize(quant, rounding=ROUND_HALF_UP))

    # 13. 小数取整
    @staticmethod
    @atomicMg.atomic("TextExt", inputList=[], outputList=[atomicMg.param("integer", types="Int")])
    def truncate_decimal(
        number: Union[int, float, str],
        mode: str = "trunc",
    ) -> int:
        val = float(str(number).strip())
        m = str(mode or "trunc").strip().lower()
        if m in ("floor", "向下取整"):
            return math.floor(val)
        if m in ("ceil", "向上取整"):
            return math.ceil(val)
        if m in ("round", "四舍五入"):
            return int(Decimal(str(number).strip()).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        return math.trunc(val)

    # 14. 转换数字和百分比
    @staticmethod
    @atomicMg.atomic("TextExt", inputList=[], outputList=[atomicMg.param("converted", types="Any")])
    def convert_number_percent(
        value: Union[int, float, str],
        mode: str = "auto",
        decimals: int = 2,
    ) -> Union[str, float]:
        s = str(value).strip()
        m = str(mode or "auto").strip().lower()
        if m == "auto":
            m = "to_number" if s.endswith("%") else "to_percent"
        if m == "to_number":
            num = Decimal(s.rstrip("%").strip()) / Decimal("100")
            return float(num)
        num = Decimal(s.rstrip("%").strip()) * Decimal("100")
        quant = Decimal("1") if int(decimals) <= 0 else Decimal("1." + "0" * int(decimals))
        return f"{num.quantize(quant, rounding=ROUND_HALF_UP)}%"

    # 15. 中英互译
    @staticmethod
    @atomicMg.atomic("TextExt", inputList=[], outputList=[atomicMg.param("translation", types="Dict")])
    def zh_en_translate(
        text: str,
        direction: str = "auto",
        provider: str = "auto",
        timeout: int = 10,
        _translator: Optional[Callable[[str, str, str], str]] = None,
    ) -> Dict[str, Any]:
        return TranslateExt.translate_zh_en(
            text=text,
            direction=direction,
            provider=provider,
            timeout=timeout,
            _translator=_translator,
        )

    # 16. 生成随机字符串
    @staticmethod
    @atomicMg.atomic("TextExt", inputList=[], outputList=[atomicMg.param("random_str", types="Str")])
    def generate_random_string(
        length: int = 8,
        include_digits: bool = True,
        include_lower: bool = True,
        include_upper: bool = True,
        include_symbols: bool = False,
        custom_charset: str = "",
        seed: Optional[int] = None,
    ) -> str:
        if int(length) <= 0:
            raise ValueError("length must be positive")
        if custom_charset:
            charset = str(custom_charset)
        else:
            charset = ""
            if include_digits:
                charset += string.digits
            if include_lower:
                charset += string.ascii_lowercase
            if include_upper:
                charset += string.ascii_uppercase
            if include_symbols:
                charset += "!@#$%^&*()-_=+"
        if not charset:
            raise ValueError("At least one character set must be enabled.")
        rng = random.Random(seed)
        return "".join(rng.choice(charset) for _ in range(int(length)))
