"""AI intelligent condition judgment and relative-anchor associated element XPath/DOM targeting."""

from __future__ import annotations

import json
import os
import re
import urllib.request
from collections.abc import Callable
from typing import Any

from astronverse.actionlib.atomic import atomicMg


def _call_llm_judgment(condition: str, context: str, *, api_base: str = "", api_key: str = "", model: str = "") -> dict[str, Any] | None:
    """Call an OpenAI-compatible chat completion endpoint for structured boolean condition judgment."""
    base = (api_base or os.environ.get("ASTRON_LLM_BASE_URL") or os.environ.get("OPENAI_BASE_URL") or "").strip().rstrip("/")
    key = (api_key or os.environ.get("ASTRON_LLM_API_KEY") or os.environ.get("OPENAI_API_KEY") or "").strip()
    if not base or not key:
        return None
    mdl = (model or os.environ.get("ASTRON_LLM_MODEL") or "gpt-4o-mini").strip()
    prompt = (
        "You are a strict RPA condition evaluator. Return ONLY valid JSON with keys: "
        '{"decision": true|false, "confidence": 0.0..1.0, "reason": "short explanation", "matched_evidence": ["..."]}.\n'
        f"Condition: {condition}\n"
        f"Context:\n{context[:6000]}"
    )
    payload = {
        "model": mdl,
        "temperature": 0,
        "messages": [{"role": "user", "content": prompt}],
    }
    req = urllib.request.Request(
        f"{base}/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30.0) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        content = str(body["choices"][0]["message"]["content"]).strip()
        m = re.search(r"\{.*\}", content, re.S)
        parsed = json.loads(m.group(0) if m else content)
        return {
            "decision": bool(parsed.get("decision")),
            "confidence": float(parsed.get("confidence", 0.9)),
            "reason": str(parsed.get("reason") or "llm_api"),
            "matched_evidence": list(parsed.get("matched_evidence") or []),
            "mode": "llm_api",
        }
    except Exception:
        return None

_NUM_CMP_RE = re.compile(r"(>=|<=|>|<|==|!=|大于等于|小于等于|大于|小于|等于)\s*(-?\d+(?:\.\d+)?)")
_NUM_VAL_RE = re.compile(r"-?\d+(?:,\d{3})*(?:\.\d+)?")
_QUOTED_RE = re.compile(r"['\"“”「」『』]([^'\"“”「」『』]+)['\"“”「」『』]")


def _xpath_literal(text: str) -> str:
    if "'" not in text:
        return f"'{text}'"
    if '"' not in text:
        return f'"{text}"'
    parts = text.split("'")
    return "concat(" + ", \"'\", ".join(f"'{p}'" for p in parts) + ")"


class AiJudgmentAssocExt:
    """Natural-language condition judgment and relative-anchor associated element locator atomics."""

    @staticmethod
    @atomicMg.atomic(
        "AiJudgmentAssocExt",
        inputList=[
            atomicMg.param("condition", types="Str"),
            atomicMg.param("page_text", types="Str", required=False),
            atomicMg.param("data_context", types="Dict", required=False),
            atomicMg.param("positive_keywords", types="List", required=False),
            atomicMg.param("negative_keywords", types="List", required=False),
        ],
        outputList=[atomicMg.param("judgment", types="Dict")],
    )
    def intelligent_judgment(
        condition: str,
        page_text: str = "",
        data_context: dict[str, Any] | None = None,
        positive_keywords: list[str] | None = None,
        negative_keywords: list[str] | None = None,
        use_llm: bool = True,
        api_base: str = "",
        api_key: str = "",
        model: str = "",
        _llm_judge: Callable[[str, str], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Evaluate a natural-language business condition using configured LLM API or deterministic rule engine."""
        cond = str(condition or "").strip()
        if not cond:
            raise ValueError("condition is required")
        ctx_str = str(page_text or "")
        if data_context:
            ctx_str = f"{ctx_str}\n{json.dumps(data_context, ensure_ascii=False)}".strip()

        if _llm_judge is not None:
            res = _llm_judge(cond, ctx_str)
            return {
                "ok": True,
                "mode": "llm_callback",
                "condition": cond,
                "decision": bool(res.get("decision")),
                "confidence": float(res.get("confidence", 0.9)),
                "matched_evidence": list(res.get("matched_evidence") or []),
                "reason": str(res.get("reason") or "llm_evaluator"),
            }

        if use_llm:
            llm_res = _call_llm_judgment(cond, ctx_str, api_base=api_base, api_key=api_key, model=model)
            if llm_res is not None:
                return {
                    "ok": True,
                    "mode": "llm_api",
                    "condition": cond,
                    "decision": bool(llm_res["decision"]),
                    "confidence": float(llm_res["confidence"]),
                    "matched_evidence": list(llm_res["matched_evidence"]),
                    "reason": str(llm_res["reason"]),
                }

        low_ctx = ctx_str.lower()
        evidence: list[str] = []

        # 1. Explicit negative keywords short-circuit
        for neg in negative_keywords or []:
            s = str(neg).strip()
            if s and s.lower() in low_ctx:
                return {
                    "ok": True,
                    "condition": cond,
                    "decision": False,
                    "confidence": 0.92,
                    "matched_evidence": [f"negative:{s}"],
                    "reason": f"Matched negative keyword: {s}",
                }

        # 2. Explicit positive keywords
        if positive_keywords:
            hits = [str(k).strip() for k in positive_keywords if str(k).strip() and str(k).strip().lower() in low_ctx]
            return {
                "ok": True,
                "condition": cond,
                "decision": len(hits) > 0,
                "confidence": 0.9 if hits else 0.85,
                "matched_evidence": hits,
                "reason": f"Matched {len(hits)} positive keyword(s)" if hits else "No positive keywords matched",
            }

        # 3. Numeric comparison rule (e.g., "金额大于 10000" or "count >= 5")
        cmp_m = _NUM_CMP_RE.search(cond)
        if cmp_m:
            op, rhs_str = cmp_m.group(1), cmp_m.group(2)
            rhs = float(rhs_str)
            nums = [float(x.replace(",", "")) for x in _NUM_VAL_RE.findall(ctx_str)]
            if nums:
                val = nums[0]
                if data_context:
                    for v in data_context.values():
                        if isinstance(v, (int, float)) and not isinstance(v, bool):
                            val = float(v)
                            break
                ops = {
                    ">": val > rhs, "大于": val > rhs,
                    ">=": val >= rhs, "大于等于": val >= rhs,
                    "<": val < rhs, "小于": val < rhs,
                    "<=": val <= rhs, "小于等于": val <= rhs,
                    "==": val == rhs, "等于": val == rhs,
                    "!=": val != rhs,
                }
                dec = bool(ops.get(op, False))
                return {
                    "ok": True,
                    "condition": cond,
                    "decision": dec,
                    "confidence": 0.95,
                    "matched_evidence": [f"{val} {op} {rhs}"],
                    "reason": f"Numeric comparison evaluated: {val} {op} {rhs} -> {dec}",
                }

        # 4. Quoted or phrase match with negation awareness
        negated = any(tok in cond for tok in ("不包含", "没有", "未出现", "不存在", "not contain", "absent"))
        quoted = [q.strip() for q in _QUOTED_RE.findall(cond) if q.strip()]
        terms = quoted or [t for t in re.split(r"[\s,，。；;是否包含存在出现没有未]+", cond) if len(t) >= 2]
        matched = [t for t in terms if t.lower() in low_ctx]
        raw_hit = len(matched) > 0
        decision = (not raw_hit) if negated else raw_hit
        evidence.extend(matched)
        return {
            "ok": True,
            "mode": "deterministic_rule",
            "condition": cond,
            "decision": decision,
            "confidence": 0.85 if matched else 0.7,
            "matched_evidence": evidence,
            "reason": f"{'Negated ' if negated else ''}semantic match on {len(matched)}/{len(terms)} term(s)",
        }

    @staticmethod
    @atomicMg.atomic(
        "AiJudgmentAssocExt",
        inputList=[
            atomicMg.param("anchor_text", types="Str"),
            atomicMg.param("relation", types="Str", required=False),
            atomicMg.param("target_tag", types="Str", required=False),
            atomicMg.param("anchor_tag", types="Str", required=False),
            atomicMg.param("index", types="Int", required=False),
            atomicMg.param("session_id", types="Str", required=False),
        ],
        outputList=[atomicMg.param("associated_locator", types="Dict")],
    )
    def get_associated_elements(
        anchor_text: str,
        relation: str = "right",
        target_tag: str = "input",
        anchor_tag: str = "*",
        index: int = 1,
        session_id: str = "",
    ) -> dict[str, Any]:
        """Build a resilient relative-anchor XPath & optionally probe it live on a ControlledBrowser CDP session."""
        text = str(anchor_text or "").strip()
        if not text:
            raise ValueError("anchor_text is required")
        rel = str(relation or "right").strip().lower()
        t_tag = str(target_tag or "*").strip() or "*"
        a_tag = str(anchor_tag or "*").strip() or "*"
        idx = max(1, int(index))
        lit = _xpath_literal(text)
        anchor_xp = f"//{a_tag}[contains(normalize-space(.), {lit})]"

        if rel in {"parent"}:
            target_xp = f"({anchor_xp}/parent::{t_tag})[{idx}]"
        elif rel in {"child", "inside"}:
            target_xp = f"({anchor_xp}//{t_tag})[{idx}]"
        elif rel in {"left", "preceding", "preceding_sibling", "above"}:
            axis = "preceding-sibling" if rel == "preceding_sibling" else "preceding"
            target_xp = f"({anchor_xp}/{axis}::{t_tag})[{idx}]"
        else:
            # right / below / following / following_sibling
            axis = "following-sibling" if rel == "following_sibling" else "following"
            target_xp = f"({anchor_xp}/{axis}::{t_tag})[{idx}]"

        fallbacks = [
            f"(//*[normalize-space(text())={lit}]/following::{t_tag})[{idx}]",
            f"(//label[contains(normalize-space(.), {lit})]/..//{t_tag})[{idx}]",
        ]
        live_probe: dict[str, Any] | None = None
        sid = str(session_id or "").strip()
        if sid:
            try:
                from astronverse.browser.core.cdp_backend import _DEFAULT_MANAGER

                sess = _DEFAULT_MANAGER.get(sid)
                for candidate_xp in [target_xp, *fallbacks]:
                    cnt = sess.page.locator(f"xpath={candidate_xp}").count()
                    if cnt > 0:
                        live_probe = {"live": True, "matched_xpath": candidate_xp, "matched_count": cnt}
                        break
                if live_probe is None:
                    live_probe = {"live": True, "matched_xpath": "", "matched_count": 0}
            except Exception as exc:
                live_probe = {"live": False, "error": str(exc)}

        result: dict[str, Any] = {
            "ok": True,
            "anchor_text": text,
            "relation": rel,
            "anchor_xpath": anchor_xp,
            "target_xpath": target_xp,
            "fallback_xpaths": fallbacks,
            "spatial_hint": {"direction": rel, "max_distance_px": 480},
        }
        if live_probe is not None:
            result["live_probe"] = live_probe
        return result
