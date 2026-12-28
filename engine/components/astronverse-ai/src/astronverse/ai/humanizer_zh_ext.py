"""Chinese AI-style detector & natural humanizer extension (clean-room deterministic + optional LLM)."""

from __future__ import annotations

import re
from typing import Any

from astronverse.actionlib import AtomicLevel
from astronverse.actionlib.atomic import atomicMg

# Curated high-frequency Chinese AI cliché markers: (rule_id, pattern, weight, replacement)
AI_CLICHE_RULES: list[tuple[str, re.Pattern[str], int, str]] = [
    ("opener_era", re.compile(r"在当今[^，。！？\n]{2,16}的时代[，,]?"), 14, ""),
    ("filler_worth_noting", re.compile(r"值得注意的是[，,：:]?"), 10, ""),
    ("filler_in_summary", re.compile(r"(?:综上所述|总而言之|总的来说|由此可见)[，,：:]?"), 12, "简而言之，"),
    ("filler_moreover", re.compile(r"(?:不仅如此|除此之外|更进一步地说)[，,]?"), 8, "另外，"),
    ("filler_in_other_words", re.compile(r"(?:换言之|换句话说)[，,]?"), 7, "也就是说，"),
    ("filler_needless", re.compile(r"(?:毫无疑问|显而易见|不言而喻)[，,]?"), 9, ""),
    ("buzzword_empower", re.compile(r"全方位赋能|深度赋能|全面赋能"), 10, "直接支持"),
    ("buzzword_ecosystem", re.compile(r"构建[^，。！？\n]{1,8}新生态"), 9, "完善相关体系"),
    ("buzzword_crucial", re.compile(r"扮演着至关重要的角色|起着举足轻重的作用"), 10, "非常关键"),
    ("collab_residue", re.compile(r"^(?:好的[，,]?以下为您|当然可以[，,]?以下是|作为一名?AI[^。\n]*。?)\s*", re.MULTILINE), 20, ""),
    ("rigid_bold_bullet", re.compile(r"(?m)^[-*]\s*\*\*([^*\n]{2,20})\*\*[：:]\s*"), 6, r"- \1："),
]


class HumanizerZhExt:
    """Quantify Chinese AI-writing artifacts and rewrite text into natural human prose."""

    @staticmethod
    @atomicMg.atomic(
        "HumanizerZhExt",
        inputList=[atomicMg.param("text", types="Str")],
        outputList=[atomicMg.param("score_report", types="Dict")],
    )
    def score_ai_style_zh(text: str) -> dict[str, Any]:
        """Score Chinese text on a 0-100 AI-style index with matched patterns and snippets."""
        src = text or ""
        score = 0
        hits: list[dict[str, Any]] = []

        for rule_id, pat, weight, _repl in AI_CLICHE_RULES:
            found = list(pat.finditer(src))
            if found:
                added = min(weight * len(found), weight * 3)
                score += added
                hits.append(
                    {
                        "rule": rule_id,
                        "count": len(found),
                        "weight_added": added,
                        "samples": [m.group(0)[:40] for m in found[:3]],
                    }
                )

        # Check rigid 3-item numbered/bullet boilerplate density
        bullet_lines = re.findall(r"(?m)^\s*(?:[-*•]|\d+\.)\s+", src)
        if len(bullet_lines) >= 6:
            score += 8
            hits.append({"rule": "dense_list_formatting", "count": len(bullet_lines), "weight_added": 8, "samples": []})

        final_score = min(100, score)
        grade = "heavy_ai" if final_score >= 45 else ("moderate" if final_score >= 18 else "natural")
        return {
            "ai_score": final_score,
            "grade": grade,
            "char_count": len(src),
            "hit_count": len(hits),
            "hits": hits,
        }

    @staticmethod
    @atomicMg.atomic(
        "HumanizerZhExt",
        inputList=[
            atomicMg.param("text", types="Str"),
            atomicMg.param("preserve_facts", types="Bool", required=False, level=AtomicLevel.NORMAL),
        ],
        outputList=[atomicMg.param("humanized_result", types="Dict")],
    )
    def humanize_text_zh(text: str, preserve_facts: bool = True) -> dict[str, Any]:
        """Rewrite AI-heavy Chinese phrasing into concise, natural human prose and report score delta."""
        before = HumanizerZhExt.score_ai_style_zh(text=text)
        rewritten = text or ""
        applied_rules: list[str] = []

        for rule_id, pat, _weight, repl in AI_CLICHE_RULES:
            new_text, count = pat.subn(repl, rewritten)
            if count > 0:
                rewritten = new_text
                applied_rules.append(rule_id)

        # Clean double punctuation / leading commas left after removing filler openers
        rewritten = re.sub(r"(?m)^[，,、；;]+\s*", "", rewritten)
        rewritten = re.sub(r"([。！？])\s*[，,]+", r"\1", rewritten)
        rewritten = re.sub(r"[ \t]{2,}", " ", rewritten)
        rewritten = re.sub(r"\n{3,}", "\n\n", rewritten).strip()

        after = HumanizerZhExt.score_ai_style_zh(text=rewritten)
        return {
            "text": rewritten,
            "preserve_facts": bool(preserve_facts),
            "before_score": before["ai_score"],
            "after_score": after["ai_score"],
            "score_reduction": before["ai_score"] - after["ai_score"],
            "applied_rules": applied_rules,
        }
