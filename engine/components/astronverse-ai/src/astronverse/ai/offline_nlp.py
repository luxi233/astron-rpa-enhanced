"""Offline NLP atomics (OfflineNLP): sentiment, data extraction, and opinion analysis.

Zero-dependency pure-Python clean-room implementation for offline/air-gapped
environments, supporting Chinese and English text.
"""

from __future__ import annotations

import re
from typing import Any

from astronverse.actionlib.atomic import atomicMg

_POS_WORDS = {
    "好", "很好", "优秀", "满意", "喜欢", "推荐", "划算", "清晰", "流畅", "快", "不错",
    "棒", "赞", "惊喜", "舒适", "耐用", "精美", "贴心", "专业", "高效", "实用", "完美",
    "good", "great", "excellent", "love", "fast", "clean", "satisfied", "recommend", "awesome",
}
_NEG_WORDS = {
    "差", "很差", "糟糕", "失望", "讨厌", "慢", "卡顿", "贵", "垃圾", "退货", "破损",
    "模糊", "难用", "敷衍", "坑", "后悔", "不好", "故障", "漏发", "异味", "次品",
    "bad", "poor", "terrible", "slow", "broken", "expensive", "hate", "disappointed", "awful",
}
_NEGATIONS = ("不", "没", "无", "并非", "绝非", "未", "别", "not ", "no ", "never ")
_INTENSIFIERS = ("非常", "很", "特别", "极其", "太", "超级", "十分", "very ", "extremely ", "super ")

_DEFAULT_PATTERNS: dict[str, str] = {
    "phone": r"(?<!\d)1[3-9]\d{9}(?!\d)",
    "email": r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
    "date": r"\d{4}[-/年]\d{1,2}[-/月]\d{1,2}日?",
    "amount": r"(?:(?:¥|￥|\$|RMB\s*)\d+(?:,\d{3})*(?:\.\d+)?(?:元|块|万元|美元)?|\d+(?:,\d{3})*(?:\.\d+)?(?:元|块|万元|美元))",
    "order_id": r"(?:订单号|单号|Order\s*#?)[:：\s]*([A-Za-z0-9_-]{6,32})",
}

_ASPECT_KEYWORDS: dict[str, tuple[str, ...]] = {
    "物流": ("物流", "快递", "配送", "发货", "送货", "delivery", "shipping"),
    "价格": ("价格", "价钱", "性价比", "划算", "贵", "便宜", "price", "cost"),
    "质量": ("质量", "品质", "做工", "材质", "耐用", "破损", "quality", "build"),
    "服务": ("服务", "客服", "售后", "态度", "service", "support"),
    "外观": ("外观", "颜值", "包装", "颜色", "设计", "design", "packaging"),
    "性能": ("性能", "速度", "流畅", "卡顿", "续航", "清晰", "performance", "speed"),
}


def _score_clause(clause: str) -> float:
    low = clause.lower()
    score = 0.0
    for w in _POS_WORDS:
        idx = low.find(w)
        if idx != -1:
            prefix = low[max(0, idx - 4) : idx]
            weight = 1.5 if any(it in prefix for it in _INTENSIFIERS) else 1.0
            if any(neg in prefix for neg in _NEGATIONS):
                score -= weight
            else:
                score += weight
    for w in _NEG_WORDS:
        idx = low.find(w)
        if idx != -1:
            prefix = low[max(0, idx - 4) : idx]
            weight = 1.5 if any(it in prefix for it in _INTENSIFIERS) else 1.0
            if any(neg in prefix for neg in _NEGATIONS):
                score += weight * 0.6
            else:
                score -= weight
    return score


class OfflineNLP:
    """Offline NLP capabilities for sentiment, structured extraction, and opinion mining."""

    @staticmethod
    @atomicMg.atomic(
        "OfflineNLP",
        inputList=[atomicMg.param("text", types="Str")],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def sentiment_analysis(text: str) -> dict[str, Any]:
        """Classify text sentiment (positive / negative / neutral) offline."""
        clauses = [c.strip() for c in re.split(r"[，。！？；,.!?;]+", str(text)) if c.strip()]
        total = sum(_score_clause(c) for c in clauses) if clauses else 0.0
        if total > 0.2:
            label = "positive"
        elif total < -0.2:
            label = "negative"
        else:
            label = "neutral"
        confidence = round(min(0.99, 0.5 + min(abs(total), 5.0) * 0.098), 4)
        return {
            "label": label,
            "score": round(total, 4),
            "confidence": confidence,
        }

    @staticmethod
    @atomicMg.atomic(
        "OfflineNLP",
        inputList=[
            atomicMg.param("text", types="Str"),
            atomicMg.param("schema", types="List", required=False),
            atomicMg.param("custom_patterns", types="Dict", required=False),
        ],
        outputList=[atomicMg.param("extracted", types="Dict")],
    )
    def extract_data(
        text: str,
        schema: list[str] | None = None,
        custom_patterns: dict[str, str] | None = None,
    ) -> dict[str, list[str]]:
        """Extract structured fields/entities from text using built-in + custom rules."""
        src = str(text)
        patterns = dict(_DEFAULT_PATTERNS)
        if custom_patterns:
            patterns.update(custom_patterns)

        fields = list(schema) if schema else list(patterns.keys())
        result: dict[str, list[str]] = {}
        for field in fields:
            pat = patterns.get(field)
            if pat:
                matches = re.findall(pat, src)
                cleaned = [m[0] if isinstance(m, tuple) else str(m) for m in matches]
                result[field] = list(dict.fromkeys(c.strip() for c in cleaned if c.strip()))
            else:
                # Generic "FieldName: value" key-value extraction
                kv = re.findall(rf"{re.escape(field)}[:：\s]+([^\s，。；,;]+)", src)
                result[field] = list(dict.fromkeys(v.strip() for v in kv if v.strip()))
        return result

    @staticmethod
    @atomicMg.atomic(
        "OfflineNLP",
        inputList=[
            atomicMg.param("text", types="Str"),
            atomicMg.param("aspects", types="List", required=False),
        ],
        outputList=[atomicMg.param("opinions", types="List")],
    )
    def opinion_analysis(
        text: str,
        aspects: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Extract aspect-level opinions and polarities from review/feedback text."""
        clauses = [c.strip() for c in re.split(r"[，。！？；,.!?;]+", str(text)) if c.strip()]
        aspect_map: dict[str, tuple[str, ...]] = (
            {a: (a,) for a in aspects} if aspects else _ASPECT_KEYWORDS
        )
        opinions: list[dict[str, Any]] = []
        for clause in clauses:
            low = clause.lower()
            for aspect, kws in aspect_map.items():
                if any(kw.lower() in low for kw in kws):
                    sc = _score_clause(clause)
                    polarity = "positive" if sc > 0.2 else ("negative" if sc < -0.2 else "neutral")
                    opinions.append(
                        {
                            "aspect": aspect,
                            "opinion": clause,
                            "polarity": polarity,
                            "score": round(sc, 4),
                        }
                    )
        return opinions
