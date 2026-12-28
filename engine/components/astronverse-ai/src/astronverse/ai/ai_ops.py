"""Reusable AI engine registry, general-purpose LLM text transforms, and clean-room NLP atomics.

Clean-room implementation for Yingdao Groups 41 (创建AI引擎), 42 (大语言模型LLM), and 44 (自然语言处理NLP):
- ``create_ai_engine``
- ``extract_from_text`` / ``translate_text`` / ``analyze_text`` / ``polish_text``
- ``segment_text`` / ``extract_entities`` / ``analyze_sentiment`` / ``text_similarity``
"""

from __future__ import annotations

import difflib
import json
import math
import re
import urllib.error
import urllib.request
import uuid
from collections import Counter
from collections.abc import Callable
from typing import Any

from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta, AtomicLevel, AtomicOption
from astronverse.actionlib.atomic import atomicMg

_DEFAULT_PROVIDER_BASE_URLS: dict[str, str] = {
    "openai": "https://api.openai.com/v1",
    "deepseek": "https://api.deepseek.com/v1",
    "qwen": "https://dashscope.aliyuncs.com/compatible-mode/v1",
    "zhipu": "https://open.bigmodel.cn/api/paas/v4",
    "spark": "https://spark-api-open.xf-yun.com/v1",
    "ollama": "http://127.0.0.1:11434/v1",
}


_ENGINE_REGISTRY: dict[str, dict[str, Any]] = {}

_STOPWORDS = frozenset(
    {
        "的",
        "了",
        "在",
        "是",
        "我",
        "有",
        "和",
        "就",
        "不",
        "人",
        "都",
        "一",
        "一个",
        "上",
        "也",
        "很",
        "到",
        "说",
        "要",
        "去",
        "你",
        "会",
        "着",
        "the",
        "a",
        "an",
        "is",
        "are",
        "was",
        "were",
        "of",
        "to",
        "in",
        "on",
        "for",
        "with",
        "and",
        "or",
    }
)

_POSITIVE_WORDS = frozenset(
    {
        "好",
        "很好",
        "优秀",
        "满意",
        "喜欢",
        "棒",
        "赞",
        "高效",
        "稳定",
        "顺畅",
        "推荐",
        "出色",
        "成功",
        "开心",
        "感谢",
        "优质",
        "卓越",
        "good",
        "great",
        "excellent",
        "awesome",
        "love",
        "happy",
        "fast",
        "reliable",
        "smooth",
        "recommend",
        "success",
        "satisfied",
    }
)

_NEGATIVE_WORDS = frozenset(
    {
        "差",
        "很差",
        "糟糕",
        "失望",
        "讨厌",
        "卡顿",
        "崩溃",
        "失败",
        "报错",
        "慢",
        "垃圾",
        "问题",
        "缺陷",
        "退款",
        "投诉",
        "不满",
        "坏",
        "bad",
        "terrible",
        "awful",
        "hate",
        "slow",
        "crash",
        "failed",
        "error",
        "bug",
        "broken",
        "poor",
        "disappointed",
        "worst",
    }
)

_NEGATION_MARKERS = ("不", "没", "没有", "无", "并非", "并不", "not ", "no ", "never ", "hardly ")


def _resolve_engine(engine: str | dict[str, Any] | None) -> dict[str, Any]:
    if isinstance(engine, dict):
        eid = str(engine.get("engine_id") or "")
        if eid and eid in _ENGINE_REGISTRY:
            return dict(_ENGINE_REGISTRY[eid])
        return dict(engine)
    if isinstance(engine, str) and engine.strip():
        eid = engine.strip()
        if eid in _ENGINE_REGISTRY:
            return dict(_ENGINE_REGISTRY[eid])
    return {}


def _invoke_llm_text(
    system_prompt: str,
    user_prompt: str,
    engine: str | dict[str, Any] | None = None,
    model: str = "",
    _llm_caller: Callable[[str, str, str], str] | None = None,
) -> str | None:
    cfg = _resolve_engine(engine)
    resolved_model = model.strip() or str(cfg.get("model") or "gpt-4o-mini")
    if _llm_caller is not None:
        return str(_llm_caller(system_prompt, user_prompt, resolved_model))

    api_key = str(cfg.get("api_key") or "").strip()
    base_url = str(cfg.get("base_url") or "").strip()
    if not api_key or not base_url:
        port = atomicMg.cfg().get("GATEWAY_PORT") or "13159"
        hub_url = f"http://127.0.0.1:{port}/scheduler/local-api/v1/llm/chat/completions"
        hub_payload: dict[str, Any] = {
            "scene": "default",
            "temperature": 0.1,
            "stream": False,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if model.strip():
            hub_payload["model"] = model.strip()
        hub_req = urllib.request.Request(
            hub_url,
            data=json.dumps(hub_payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(hub_req, timeout=float(cfg.get("timeout", 45.0))) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
            body = json.loads(raw)
            choices = body.get("choices") or []
            text_out = str(((choices[0] if choices else {}).get("message") or {}).get("content") or "").strip()
            if text_out:
                return text_out
        except Exception:
            pass
        return None

    endpoint = f"{base_url.rstrip('/')}/chat/completions"
    payload = {
        "model": resolved_model,
        "temperature": 0.1,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
        **(cfg.get("extra_headers") or {}),
    }
    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    timeout = float(cfg.get("timeout", 30.0))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, TimeoutError) as exc:
        raise RuntimeError(f"LLM endpoint call failed: {exc}") from exc
    body = json.loads(raw)
    choices = body.get("choices") or []
    return str(((choices[0] if choices else {}).get("message") or {}).get("content") or "").strip()


def _parse_json_lenient(raw_text: str) -> Any:
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        lines = [ln for ln in cleaned.splitlines() if not ln.strip().startswith("```")]
        cleaned = "\n".join(lines).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"(\{.*\}|\[.*\])", cleaned, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(1))
            except json.JSONDecodeError:
                pass
    return {"raw": raw_text}


def _tokenize_clean_room(text: str, mode: str = "default") -> tuple[list[str], str]:
    try:
        import jieba  # type: ignore[import-not-found]

        if mode == "search":
            return [t.strip() for t in jieba.cut_for_search(text) if t.strip()], "jieba"
        if mode == "all":
            return [t.strip() for t in jieba.cut(text, cut_all=True) if t.strip()], "jieba"
        return [t.strip() for t in jieba.cut(text) if t.strip()], "jieba"
    except ImportError:
        pass

    tokens: list[str] = []
    for chunk in re.findall(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]+", text):
        if re.fullmatch(r"[A-Za-z0-9_]+", chunk):
            tokens.append(chunk)
        else:
            if len(chunk) <= 2:
                tokens.append(chunk)
            elif mode in ("search", "all"):
                for i in range(len(chunk) - 1):
                    tokens.append(chunk[i : i + 2])
            else:
                i = 0
                while i < len(chunk):
                    if i + 2 <= len(chunk):
                        tokens.append(chunk[i : i + 2])
                        i += 2
                    else:
                        tokens.append(chunk[i])
                        i += 1
    return tokens, "builtin"


class AIOps:
    """Reusable AI engine registry, LLM text utilities, and offline NLP atomics."""

    @staticmethod
    @atomicMg.atomic(
        "AIOps",
        inputList=[
            atomicMg.param(
                "provider",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SELECT.value),
                options=[
                    AtomicOption(label="OpenAI 兼容", value="openai"),
                    AtomicOption(label="讯飞星火", value="spark"),
                    AtomicOption(label="通义千问", value="qwen"),
                    AtomicOption(label="DeepSeek", value="deepseek"),
                    AtomicOption(label="智谱 GLM", value="zhipu"),
                    AtomicOption(label="本地 Ollama", value="ollama"),
                ],
            ),
            atomicMg.param(
                "api_key",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.DEFAULTPASSWORD.value),
            ),
            atomicMg.param(
                "api_secret",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.DEFAULTPASSWORD.value),
            ),
            atomicMg.param("base_url", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("model", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("app_id", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("timeout", types="Float", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("extra_headers", types="Dict", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("ai_engine", types="Dict")],
    )
    def create_ai_engine(
        provider: str = "openai",
        api_key: str = "",
        api_secret: str = "",
        base_url: str = "",
        model: str = "gpt-4o-mini",
        app_id: str = "",
        timeout: float = 30.0,
        extra_headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Create and register a reusable AI engine configuration handle for downstream AI/OCR/NLP atomics."""
        prov = (provider or "openai").strip().lower()
        resolved_url = base_url.strip() or _DEFAULT_PROVIDER_BASE_URLS.get(prov, "")
        engine_id = f"ai_engine_{uuid.uuid4().hex[:12]}"
        full_cfg = {
            "engine_id": engine_id,
            "provider": prov,
            "base_url": resolved_url,
            "model": model.strip() or "gpt-4o-mini",
            "app_id": app_id.strip(),
            "api_key": api_key.strip(),
            "api_secret": api_secret.strip(),
            "timeout": float(timeout),
            "extra_headers": dict(extra_headers or {}),
        }
        _ENGINE_REGISTRY[engine_id] = full_cfg
        masked_key = f"{api_key[:4]}***{api_key[-2:]}" if len(api_key) >= 8 else ("***" if api_key else "")
        return {
            "ok": True,
            "engine_id": engine_id,
            "provider": prov,
            "base_url": resolved_url,
            "model": full_cfg["model"],
            "app_id": full_cfg["app_id"],
            "has_credentials": bool(api_key.strip() or api_secret.strip()),
            "api_key_masked": masked_key,
            "timeout": full_cfg["timeout"],
        }

    @staticmethod
    @atomicMg.atomic(
        "AIOps",
        inputList=[
            atomicMg.param(
                "text",
                types="Str",
                formType=AtomicFormTypeMeta(AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
            ),
            atomicMg.param("fields", types="Any"),
            atomicMg.param(
                "instruction",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
            ),
            atomicMg.param("engine", types="Any", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("model", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("extracted_data", types="Dict")],
    )
    def extract_from_text(
        text: str,
        fields: list[str] | dict[str, Any],
        instruction: str = "",
        engine: str | dict[str, Any] | None = None,
        model: str = "",
        _llm_caller: Callable[[str, str, str], str] | None = None,
    ) -> dict[str, Any]:
        """Extract structured fields from unstructured text via LLM or deterministic local key-value fallback."""
        field_names = list(fields.keys()) if isinstance(fields, dict) else [str(f) for f in (fields or [])]
        sys_prompt = (
            "Extract the requested fields from the user text and return ONLY a valid JSON object "
            "whose keys match the requested field names."
        )
        user_prompt = json.dumps(
            {"fields": fields, "instruction": instruction, "text": text},
            ensure_ascii=False,
        )
        llm_raw = _invoke_llm_text(sys_prompt, user_prompt, engine=engine, model=model, _llm_caller=_llm_caller)
        if llm_raw is not None:
            parsed = _parse_json_lenient(llm_raw)
            return {
                "ok": True,
                "mode": "llm",
                "fields": field_names,
                "data": parsed if isinstance(parsed, dict) else {"result": parsed},
            }

        extracted: dict[str, Any] = {}
        for fname in field_names:
            pattern = rf"{re.escape(fname)}\s*[:：=]\s*([^\n,，;；]+)"
            m = re.search(pattern, text, re.IGNORECASE)
            extracted[fname] = m.group(1).strip() if m else ""
        return {"ok": True, "mode": "fallback_rule", "fields": field_names, "data": extracted}

    @staticmethod
    @atomicMg.atomic(
        "AIOps",
        inputList=[
            atomicMg.param(
                "text",
                types="Str",
                formType=AtomicFormTypeMeta(AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
            ),
            atomicMg.param("target_language", types="Str", required=False),
            atomicMg.param("source_language", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("style", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("glossary", types="Dict", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("engine", types="Any", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("model", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("translation_result", types="Dict")],
    )
    def translate_text(
        text: str,
        target_language: str = "en",
        source_language: str = "auto",
        style: str = "neutral",
        glossary: dict[str, str] | None = None,
        engine: str | dict[str, Any] | None = None,
        model: str = "",
        _llm_caller: Callable[[str, str, str], str] | None = None,
    ) -> dict[str, Any]:
        """Translate text into ``target_language`` using an LLM engine with optional glossary terms."""
        sys_prompt = (
            f"Translate the text from {source_language} to {target_language} in a {style} tone. "
            "Return ONLY the translated text."
        )
        user_payload: dict[str, Any] = {"text": text}
        if glossary:
            user_payload["glossary"] = glossary
        llm_raw = _invoke_llm_text(
            sys_prompt,
            json.dumps(user_payload, ensure_ascii=False),
            engine=engine,
            model=model,
            _llm_caller=_llm_caller,
        )
        if llm_raw is not None:
            return {
                "ok": True,
                "mode": "llm",
                "source_language": source_language,
                "target_language": target_language,
                "translated_text": llm_raw.strip(),
            }

        translated = text
        for src_term, dst_term in (glossary or {}).items():
            translated = translated.replace(src_term, dst_term)
        return {
            "ok": True,
            "mode": "fallback_glossary",
            "source_language": source_language,
            "target_language": target_language,
            "translated_text": translated,
        }

    @staticmethod
    @atomicMg.atomic(
        "AIOps",
        inputList=[
            atomicMg.param(
                "text",
                types="Str",
                formType=AtomicFormTypeMeta(AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
            ),
            atomicMg.param("tasks", types="List", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("categories", types="List", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("engine", types="Any", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("model", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("analysis_result", types="Dict")],
    )
    def analyze_text(
        text: str,
        tasks: list[str] | None = None,
        categories: list[str] | None = None,
        engine: str | dict[str, Any] | None = None,
        model: str = "",
        _llm_caller: Callable[[str, str, str], str] | None = None,
    ) -> dict[str, Any]:
        """Analyze text for sentiment, keywords, category classification, and entities."""
        active_tasks = tasks or ["sentiment", "keywords", "category"]
        sys_prompt = "Analyze the given text for the requested tasks and return ONLY a valid JSON object."
        user_prompt = json.dumps(
            {"tasks": active_tasks, "categories": categories or [], "text": text},
            ensure_ascii=False,
        )
        llm_raw = _invoke_llm_text(sys_prompt, user_prompt, engine=engine, model=model, _llm_caller=_llm_caller)
        if llm_raw is not None:
            parsed = _parse_json_lenient(llm_raw)
            return {"ok": True, "mode": "llm", "tasks": active_tasks, "analysis": parsed}

        analysis: dict[str, Any] = {}
        if "sentiment" in active_tasks:
            analysis["sentiment"] = AIOps.analyze_sentiment(text=text)
        if "keywords" in active_tasks:
            seg = AIOps.segment_text(text=text, remove_stopwords=True)
            counts = Counter(t for t in seg["tokens"] if len(t) >= 2)
            analysis["keywords"] = [w for w, _ in counts.most_common(8)]
        if "category" in active_tasks and categories:
            best_cat = max(
                categories,
                key=lambda c: AIOps.text_similarity(text_a=text, text_b=str(c))["score"],
            )
            analysis["category"] = best_cat
        if "entities" in active_tasks:
            analysis["entities"] = AIOps.extract_entities(text=text)["entities"]
        return {"ok": True, "mode": "fallback_local", "tasks": active_tasks, "analysis": analysis}

    @staticmethod
    @atomicMg.atomic(
        "AIOps",
        inputList=[
            atomicMg.param(
                "text",
                types="Str",
                formType=AtomicFormTypeMeta(AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
            ),
            atomicMg.param("style", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param(
                "instruction",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
            ),
            atomicMg.param("engine", types="Any", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("model", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("polished_result", types="Dict")],
    )
    def polish_text(
        text: str,
        style: str = "professional",
        instruction: str = "",
        engine: str | dict[str, Any] | None = None,
        model: str = "",
        _llm_caller: Callable[[str, str, str], str] | None = None,
    ) -> dict[str, Any]:
        """Polish and rewrite text for grammar, clarity, and requested tone/style."""
        sys_prompt = (
            f"Polish and rewrite the user text in a {style} style while preserving core meaning. "
            "Return ONLY the polished text."
        )
        user_prompt = json.dumps({"instruction": instruction, "text": text}, ensure_ascii=False)
        llm_raw = _invoke_llm_text(sys_prompt, user_prompt, engine=engine, model=model, _llm_caller=_llm_caller)
        if llm_raw is not None:
            return {"ok": True, "mode": "llm", "style": style, "polished_text": llm_raw.strip()}

        normalized = re.sub(r"[ \t]+", " ", text.strip())
        normalized = re.sub(r"\n{3,}", "\n\n", normalized)
        return {"ok": True, "mode": "fallback_cleanup", "style": style, "polished_text": normalized}

    @staticmethod
    @atomicMg.atomic(
        "AIOps",
        inputList=[
            atomicMg.param(
                "text",
                types="Str",
                formType=AtomicFormTypeMeta(AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
            ),
            atomicMg.param(
                "mode",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SELECT.value),
                options=[
                    AtomicOption(label="精确模式 (accurate)", value="accurate"),
                    AtomicOption(label="全模式 (full)", value="full"),
                    AtomicOption(label="搜索引擎模式 (search)", value="search"),
                ],
            ),
            atomicMg.param(
                "remove_stopwords",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SWITCH.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("segment_result", types="Dict")],
    )
    def segment_text(
        text: str,
        mode: str = "default",
        remove_stopwords: bool = False,
    ) -> dict[str, Any]:
        """Segment Chinese/English text into tokens with optional stopword filtering."""
        tokens, engine_name = _tokenize_clean_room(text or "", mode=(mode or "default").strip().lower())
        if remove_stopwords:
            tokens = [t for t in tokens if t.lower() not in _STOPWORDS]
        return {"ok": True, "engine": engine_name, "count": len(tokens), "tokens": tokens}

    @staticmethod
    @atomicMg.atomic(
        "AIOps",
        inputList=[
            atomicMg.param(
                "text",
                types="Str",
                formType=AtomicFormTypeMeta(AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
            ),
            atomicMg.param("entity_types", types="List", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("entity_result", types="Dict")],
    )
    def extract_entities(
        text: str,
        entity_types: list[str] | None = None,
    ) -> dict[str, Any]:
        """Extract structured named entities (emails, phones, URLs, dates, amounts, ID numbers) from text."""
        src = text or ""
        patterns: dict[str, str] = {
            "email": r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
            "phone": r"(?:\+?86[- ]?)?1[3-9]\d{9}",
            "url": r"https?://[^\s<>\"'）)]+",
            "date": r"\d{4}[-/年]\d{1,2}[-/月]\d{1,2}日?",
            "amount": (
                r"(?:¥|￥|\$|USD|CNY|RMB)\s*\d+(?:,\d{3})*(?:\.\d+)?"
                r"|\d+(?:,\d{3})*(?:\.\d+)?\s*(?:元|万元|美元|块)"
            ),
            "id_number": r"\b\d{17}[\dXx]\b",
        }
        allowed = set(entity_types) if entity_types else set(patterns.keys())
        entities: dict[str, list[str]] = {}
        total = 0
        for etype, regex in patterns.items():
            if etype not in allowed:
                continue
            matches = list(dict.fromkeys(re.findall(regex, src)))
            entities[etype] = matches
            total += len(matches)
        return {"ok": True, "total": total, "entities": entities}

    @staticmethod
    @atomicMg.atomic(
        "AIOps",
        inputList=[
            atomicMg.param(
                "text",
                types="Str",
                formType=AtomicFormTypeMeta(AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
            )
        ],
        outputList=[atomicMg.param("sentiment_result", types="Dict")],
    )
    def analyze_sentiment(text: str) -> dict[str, Any]:
        """Analyze sentiment polarity (positive/neutral/negative) and confidence score."""
        src = (text or "").strip()
        lower = src.lower()
        pos_hits: list[str] = []
        neg_hits: list[str] = []
        pos_score = 0.0
        neg_score = 0.0

        for word in _POSITIVE_WORDS:
            idx = lower.find(word)
            if idx != -1:
                prefix = lower[max(0, idx - 6) : idx]
                if any(neg in prefix for neg in _NEGATION_MARKERS):
                    neg_hits.append(f"¬{word}")
                    neg_score += 1.0
                else:
                    pos_hits.append(word)
                    pos_score += 1.0

        for word in _NEGATIVE_WORDS:
            idx = lower.find(word)
            if idx != -1:
                prefix = lower[max(0, idx - 6) : idx]
                if any(neg in prefix for neg in _NEGATION_MARKERS):
                    pos_hits.append(f"¬{word}")
                    pos_score += 0.8
                else:
                    neg_hits.append(word)
                    neg_score += 1.0

        total = pos_score + neg_score
        if total == 0:
            return {
                "ok": True,
                "label": "neutral",
                "score": 0.5,
                "confidence": 0.5,
                "matched_positive": [],
                "matched_negative": [],
            }
        polarity = pos_score / total
        if polarity >= 0.6:
            label = "positive"
            confidence = round(polarity, 4)
        elif polarity <= 0.4:
            label = "negative"
            confidence = round(1.0 - polarity, 4)
        else:
            label = "neutral"
            confidence = round(1.0 - abs(polarity - 0.5) * 2, 4)
        return {
            "ok": True,
            "label": label,
            "score": round(polarity, 4),
            "confidence": confidence,
            "matched_positive": pos_hits,
            "matched_negative": neg_hits,
        }

    @staticmethod
    @atomicMg.atomic(
        "AIOps",
        inputList=[
            atomicMg.param(
                "text_a",
                types="Str",
                formType=AtomicFormTypeMeta(AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
            ),
            atomicMg.param(
                "text_b",
                types="Str",
                formType=AtomicFormTypeMeta(AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
            ),
            atomicMg.param(
                "method",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SELECT.value),
                options=[
                    AtomicOption(label="序列匹配 (sequence)", value="sequence"),
                    AtomicOption(label="Jaccard 词集 (jaccard)", value="jaccard"),
                    AtomicOption(label="余弦相似度 (cosine)", value="cosine"),
                ],
            ),
        ],
        outputList=[atomicMg.param("similarity_result", types="Dict")],
    )
    def text_similarity(
        text_a: str,
        text_b: str,
        method: str = "hybrid",
    ) -> dict[str, Any]:
        """Compute lexical/sequence similarity score (0.0 to 1.0) between two texts."""
        a = (text_a or "").strip()
        b = (text_b or "").strip()
        if not a and not b:
            return {"ok": True, "method": method, "score": 1.0}
        if not a or not b:
            return {"ok": True, "method": method, "score": 0.0}

        seq_score = difflib.SequenceMatcher(None, a.lower(), b.lower()).ratio()

        toks_a = Counter(t.lower() for t in _tokenize_clean_room(a, mode="search")[0])
        toks_b = Counter(t.lower() for t in _tokenize_clean_room(b, mode="search")[0])
        vocab = set(toks_a.keys()) | set(toks_b.keys())
        dot = sum(toks_a[w] * toks_b[w] for w in vocab)
        norm_a = math.sqrt(sum(v * v for v in toks_a.values()))
        norm_b = math.sqrt(sum(v * v for v in toks_b.values()))
        cos_score = (dot / (norm_a * norm_b)) if (norm_a and norm_b) else 0.0

        set_a, set_b = set(toks_a.keys()), set(toks_b.keys())
        jaccard_score = (len(set_a & set_b) / len(set_a | set_b)) if (set_a | set_b) else 0.0

        m = (method or "hybrid").strip().lower()
        if m == "cosine":
            final = cos_score
        elif m == "jaccard":
            final = jaccard_score
        elif m == "sequence":
            final = seq_score
        else:
            final = 0.5 * cos_score + 0.3 * seq_score + 0.2 * jaccard_score
        return {
            "ok": True,
            "method": m,
            "score": round(float(final), 4),
            "details": {
                "cosine": round(cos_score, 4),
                "sequence": round(seq_score, 4),
                "jaccard": round(jaccard_score, 4),
            },
        }
