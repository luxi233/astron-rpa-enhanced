"""Unified multi-provider, multi-protocol LLM Hub with scene routing and automatic failover.

Supports:
- Protocols: OpenAI-compatible, Anthropic Messages, Google Gemini, Ollama, Azure OpenAI
- Scene routing: default, smart_component, vision, decision
- Automatic failover chain with per-model retry and circuit-breaker cooldown
- Streaming SSE and non-streaming chat completions, Smart Component code generation,
  and constrained SemanticAI decision choice
"""

from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from astronverse.runner.offline_store import OfflineWorkspaceStore
from fastapi import APIRouter, Body, HTTPException
from fastapi.responses import StreamingResponse

LLM_HUB_SETTING_KEY = "llm_hub_config"
_COOLDOWN_LOCK = threading.Lock()
_MODEL_COOLDOWN_UNTIL: dict[str, float] = {}


def _ep(host: str, path: str = "", scheme: str = "https") -> str:
    return f"{scheme}://{host}{path}"


PRESET_PROVIDERS: list[dict[str, Any]] = [
    {
        "preset": "openai",
        "name": "OpenAI",
        "protocol": "openai",
        "base_url": _ep("api.openai.com", "/v1"),
        "models": ["gpt-4o", "gpt-4o-mini", "o3-mini", "gpt-4.1", "gpt-4.1-mini"],
    },
    {
        "preset": "deepseek",
        "name": "DeepSeek",
        "protocol": "openai",
        "base_url": _ep("api.deepseek.com", "/v1"),
        "models": ["deepseek-chat", "deepseek-reasoner"],
    },
    {
        "preset": "anthropic",
        "name": "Anthropic Claude",
        "protocol": "anthropic",
        "base_url": _ep("api.anthropic.com"),
        "models": ["claude-sonnet-4-20250514", "claude-3-7-sonnet-20250219", "claude-3-5-haiku-20241022"],
    },
    {
        "preset": "gemini",
        "name": "Google Gemini",
        "protocol": "gemini",
        "base_url": _ep("generativelanguage.googleapis.com", "/v1beta"),
        "models": ["gemini-2.5-pro", "gemini-2.5-flash", "gemini-2.0-flash"],
    },
    {
        "preset": "dashscope",
        "name": "通义千问 (DashScope)",
        "protocol": "openai",
        "base_url": _ep("dashscope.aliyuncs.com", "/compatible-mode/v1"),
        "models": ["qwen-max", "qwen-plus", "qwen-turbo", "qwen-vl-max", "qwen2.5-coder-32b-instruct"],
    },
    {
        "preset": "zhipu",
        "name": "智谱 GLM",
        "protocol": "openai",
        "base_url": _ep("open.bigmodel.cn", "/api/paas/v4"),
        "models": ["glm-4-plus", "glm-4-air", "glm-4-flash", "glm-4v-plus"],
    },
    {
        "preset": "spark",
        "name": "讯飞星火 Spark",
        "protocol": "openai",
        "base_url": _ep("spark-api-open.xf-yun.com", "/v1"),
        "models": ["4.0Ultra", "generalv3.5", "generalv3", "lite"],
    },
    {
        "preset": "volcengine",
        "name": "火山方舟 Doubao",
        "protocol": "openai",
        "base_url": _ep("ark.cn-beijing.volces.com", "/api/v3"),
        "models": ["doubao-1-5-pro-32k-250115", "doubao-1-5-lite-32k-250115", "deepseek-v3-250324"],
    },
    {
        "preset": "siliconflow",
        "name": "硅基流动 SiliconFlow",
        "protocol": "openai",
        "base_url": _ep("api.siliconflow.cn", "/v1"),
        "models": ["deepseek-ai/DeepSeek-V3", "deepseek-ai/DeepSeek-R1", "Qwen/Qwen2.5-72B-Instruct"],
    },
    {
        "preset": "openrouter",
        "name": "OpenRouter",
        "protocol": "openai",
        "base_url": _ep("openrouter.ai", "/api/v1"),
        "models": ["openai/gpt-4o", "anthropic/claude-sonnet-4", "google/gemini-2.5-flash"],
    },
    {
        "preset": "ollama",
        "name": "本地 Ollama",
        "protocol": "ollama",
        "base_url": _ep("127.0.0.1:11434", "", "http"),
        "models": ["qwen2.5:14b", "qwen2.5-coder:7b", "deepseek-r1:8b", "llama3.2:latest"],
    },
    {
        "preset": "azure",
        "name": "Azure OpenAI",
        "protocol": "azure",
        "base_url": _ep("<your-resource>.openai.azure.com"),
        "api_version": "2024-10-21",
        "models": ["gpt-4o", "gpt-4o-mini"],
    },
    {
        "preset": "custom",
        "name": "自定义 OpenAI 兼容",
        "protocol": "openai",
        "base_url": _ep("127.0.0.1:8000", "/v1", "http"),
        "models": ["custom-model"],
    },
]

SUPPORTED_PROTOCOLS: list[dict[str, str]] = [
    {"value": "openai", "label": "OpenAI 兼容协议 (/chat/completions)"},
    {"value": "anthropic", "label": "Anthropic Messages 协议 (/v1/messages)"},
    {"value": "gemini", "label": "Google Gemini 协议 (generateContent)"},
    {"value": "ollama", "label": "Ollama 本地协议 (/api/chat)"},
    {"value": "azure", "label": "Azure OpenAI 协议 (deployments)"},
]


def default_llm_hub_config() -> dict[str, Any]:
    return {
        "enabled": True,
        "providers": [],
        "scene_routing": {
            "default": {"provider_id": "", "model": ""},
            "smart_component": {"provider_id": "", "model": ""},
            "vision": {"provider_id": "", "model": ""},
            "decision": {"provider_id": "", "model": ""},
        },
        "failover": {
            "enabled": True,
            "fallback_chain": [],
            "max_retries_per_model": 1,
            "cooldown_seconds": 60,
            "retry_on_status": [408, 429, 500, 502, 503, 504],
        },
    }


def _normalize_config(raw: Any) -> dict[str, Any]:
    base = default_llm_hub_config()
    if not isinstance(raw, dict):
        return base
    base["enabled"] = bool(raw.get("enabled", True))

    providers: list[dict[str, Any]] = []
    for item in raw.get("providers") or []:
        if not isinstance(item, dict):
            continue
        pid = str(item.get("id") or f"prov_{uuid.uuid4().hex[:8]}").strip()
        models = [str(m).strip() for m in (item.get("models") or []) if str(m).strip()]
        default_model = str(item.get("default_model") or (models[0] if models else "")).strip()
        if default_model and default_model not in models:
            models.insert(0, default_model)
        providers.append(
            {
                "id": pid,
                "name": str(item.get("name") or pid).strip(),
                "preset": str(item.get("preset") or "custom").strip(),
                "protocol": str(item.get("protocol") or "openai").strip().lower(),
                "base_url": str(item.get("base_url") or "").strip(),
                "api_key": str(item.get("api_key") or "").strip(),
                "api_version": str(item.get("api_version") or "2024-10-21").strip(),
                "enabled": bool(item.get("enabled", True)),
                "models": models,
                "default_model": default_model,
                "proxy_url": str(item.get("proxy_url") or "").strip(),
                "extra_headers": item.get("extra_headers") if isinstance(item.get("extra_headers"), dict) else {},
                "timeout_seconds": max(5.0, float(item.get("timeout_seconds") or 60.0)),
                "temperature": float(item.get("temperature") if item.get("temperature") is not None else 0.7),
                "max_tokens": int(item.get("max_tokens") or 0),
            }
        )
    base["providers"] = providers

    sr = raw.get("scene_routing") if isinstance(raw.get("scene_routing"), dict) else {}
    for key in ("default", "smart_component", "vision", "decision"):
        entry = sr.get(key) if isinstance(sr.get(key), dict) else {}
        base["scene_routing"][key] = {
            "provider_id": str(entry.get("provider_id") or "").strip(),
            "model": str(entry.get("model") or "").strip(),
        }

    fo = raw.get("failover") if isinstance(raw.get("failover"), dict) else {}
    chain: list[dict[str, str]] = []
    for entry in fo.get("fallback_chain") or []:
        if not isinstance(entry, dict):
            continue
        pid = str(entry.get("provider_id") or "").strip()
        mod = str(entry.get("model") or "").strip()
        if pid and mod:
            chain.append({"provider_id": pid, "model": mod})
    base["failover"] = {
        "enabled": bool(fo.get("enabled", True)),
        "fallback_chain": chain,
        "max_retries_per_model": max(
            0, min(5, int(fo.get("max_retries_per_model") if fo.get("max_retries_per_model") is not None else 1))
        ),
        "cooldown_seconds": max(
            0, min(3600, int(fo.get("cooldown_seconds") if fo.get("cooldown_seconds") is not None else 60))
        ),
        "retry_on_status": [int(x) for x in (fo.get("retry_on_status") or [408, 429, 500, 502, 503, 504])],
    }
    return base


class LLMHubError(RuntimeError):
    def __init__(self, message: str, status_code: int = 502, retryable: bool = True) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retryable = retryable


class LLMHubService:
    """Persistent LLM configuration + multi-protocol invocation engine with failover."""

    def __init__(self, offline_store: OfflineWorkspaceStore | None = None) -> None:
        self._store = offline_store
        self._fallback_file = Path.home() / ".astron_rpa" / "llm_hub.json"

    def get_config(self) -> dict[str, Any]:
        raw: Any = None
        if self._store is not None:
            raw = self._store.get_setting(LLM_HUB_SETTING_KEY, None)
        if raw is None and self._fallback_file.exists():
            try:
                raw = json.loads(self._fallback_file.read_text(encoding="utf-8"))
            except Exception:
                raw = None
        return _normalize_config(raw)

    def save_config(self, payload: dict[str, Any]) -> dict[str, Any]:
        cfg = _normalize_config(payload)
        if self._store is not None:
            self._store.set_setting(LLM_HUB_SETTING_KEY, cfg)
        try:
            self._fallback_file.parent.mkdir(parents=True, exist_ok=True)
            self._fallback_file.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass
        with _COOLDOWN_LOCK:
            _MODEL_COOLDOWN_UNTIL.clear()
        return cfg

    def has_active_provider(self) -> bool:
        cfg = self.get_config()
        if not cfg.get("enabled", True):
            return False
        for p in cfg.get("providers") or []:
            if not p.get("enabled"):
                continue
            if p.get("base_url") and (p.get("protocol") == "ollama" or p.get("api_key")):
                return True
        return False

    def _build_candidate_chain(
        self,
        cfg: dict[str, Any],
        scene: str = "default",
        model_override: str | None = None,
        provider_override: str | None = None,
    ) -> list[tuple[dict[str, Any], str]]:
        providers_by_id = {p["id"]: p for p in cfg.get("providers") or [] if p.get("enabled")}
        if not providers_by_id:
            return []

        candidates: list[tuple[dict[str, Any], str]] = []
        seen: set[tuple[str, str]] = set()

        def _add(pid: str, mod: str) -> None:
            prov = providers_by_id.get(pid)
            if not prov:
                return
            resolved_model = (
                mod or prov.get("default_model") or (prov["models"][0] if prov.get("models") else "")
            ).strip()
            if not resolved_model:
                return
            key = (pid, resolved_model)
            if key not in seen:
                seen.add(key)
                candidates.append((prov, resolved_model))

        if provider_override and provider_override in providers_by_id:
            _add(provider_override, model_override or "")
        elif model_override:
            for pid, prov in providers_by_id.items():
                if model_override in (prov.get("models") or []):
                    _add(pid, model_override)
                    break

        sr = cfg.get("scene_routing") or {}
        scene_entry = sr.get(scene) or {}
        if scene_entry.get("provider_id"):
            _add(scene_entry["provider_id"], scene_entry.get("model") or "")

        default_entry = sr.get("default") or {}
        if default_entry.get("provider_id"):
            _add(default_entry["provider_id"], default_entry.get("model") or "")

        fo = cfg.get("failover") or {}
        if fo.get("enabled", True):
            for entry in fo.get("fallback_chain") or []:
                _add(entry.get("provider_id", ""), entry.get("model", ""))

        if not candidates:
            for pid, prov in providers_by_id.items():
                _add(pid, prov.get("default_model") or "")

        return candidates

    def _build_opener(self, proxy_url: str) -> urllib.request.OpenerDirector:
        if proxy_url:
            proxy_handler = urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url})
            return urllib.request.build_opener(proxy_handler)
        return urllib.request.build_opener()

    def _http_json(
        self,
        url: str,
        method: str,
        headers: dict[str, str],
        payload: dict[str, Any] | None,
        timeout: float,
        proxy_url: str = "",
    ) -> dict[str, Any]:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        opener = self._build_opener(proxy_url)
        try:
            with opener.open(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                return json.loads(raw) if raw.strip() else {}
        except urllib.error.HTTPError as exc:
            body = ""
            try:
                body = exc.read().decode("utf-8", errors="replace")[:500]
            except Exception:
                pass
            raise LLMHubError(
                f"HTTP {exc.code}: {body or exc.reason}",
                status_code=int(exc.code),
                retryable=exc.code in (408, 429, 500, 502, 503, 504),
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise LLMHubError(f"Network error: {exc}", status_code=504, retryable=True) from exc

    def _invoke_single(
        self,
        provider: dict[str, Any],
        model: str,
        messages: list[dict[str, Any]],
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> str:
        protocol = (provider.get("protocol") or "openai").lower()
        base_url = (provider.get("base_url") or "").rstrip("/")
        api_key = (provider.get("api_key") or "").strip()
        timeout = float(provider.get("timeout_seconds") or 60.0)
        proxy_url = (provider.get("proxy_url") or "").strip()
        extra_headers = dict(provider.get("extra_headers") or {})
        temp = temperature if temperature is not None else float(provider.get("temperature", 0.7))
        mtok = max_tokens if max_tokens is not None else int(provider.get("max_tokens") or 0)

        if not base_url:
            raise LLMHubError("Provider base_url is empty", status_code=400, retryable=False)

        if protocol == "anthropic":
            url = f"{base_url}/v1/messages" if not base_url.endswith("/v1") else f"{base_url}/messages"
            system_parts = [str(m.get("content") or "") for m in messages if m.get("role") == "system"]
            non_sys = [
                {
                    "role": "assistant" if m.get("role") == "assistant" else "user",
                    "content": str(m.get("content") or ""),
                }
                for m in messages
                if m.get("role") != "system"
            ]
            if not non_sys:
                non_sys = [{"role": "user", "content": "Hello"}]
            body: dict[str, Any] = {
                "model": model,
                "max_tokens": mtok if mtok > 0 else 4096,
                "temperature": temp,
                "messages": non_sys,
            }
            if system_parts:
                body["system"] = "\n".join(system_parts)
            headers = {
                "Content-Type": "application/json",
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
                **extra_headers,
            }
            res = self._http_json(url, "POST", headers, body, timeout, proxy_url)
            blocks = res.get("content") or []
            texts = [str(b.get("text") or "") for b in blocks if isinstance(b, dict) and b.get("type") == "text"]
            return "".join(texts).strip()

        if protocol == "gemini":
            url = f"{base_url}/models/{urllib.parse.quote(model, safe='')}:generateContent"
            if api_key:
                url = f"{url}?key={urllib.parse.quote(api_key, safe='')}"
            system_parts = [str(m.get("content") or "") for m in messages if m.get("role") == "system"]
            contents = []
            for m in messages:
                if m.get("role") == "system":
                    continue
                role = "model" if m.get("role") == "assistant" else "user"
                contents.append({"role": role, "parts": [{"text": str(m.get("content") or "")}]})
            if not contents:
                contents = [{"role": "user", "parts": [{"text": "Hello"}]}]
            body = {
                "contents": contents,
                "generationConfig": {"temperature": temp, **({"maxOutputTokens": mtok} if mtok > 0 else {})},
            }
            if system_parts:
                body["systemInstruction"] = {"parts": [{"text": "\n".join(system_parts)}]}
            headers = {"Content-Type": "application/json", **extra_headers}
            res = self._http_json(url, "POST", headers, body, timeout, proxy_url)
            cands = res.get("candidates") or []
            parts = ((cands[0] if cands else {}).get("content") or {}).get("parts") or []
            return "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict)).strip()

        if protocol == "ollama":
            url = f"{base_url}/api/chat" if not base_url.endswith("/api/chat") else base_url
            body = {
                "model": model,
                "messages": messages,
                "stream": False,
                "options": {"temperature": temp, **({"num_predict": mtok} if mtok > 0 else {})},
            }
            headers = {"Content-Type": "application/json", **extra_headers}
            if api_key:
                headers["Authorization"] = f"Bearer {api_key}"
            res = self._http_json(url, "POST", headers, body, timeout, proxy_url)
            return str((res.get("message") or {}).get("content") or "").strip()

        if protocol == "azure":
            api_ver = (provider.get("api_version") or "2024-10-21").strip()
            url = (
                f"{base_url}/openai/deployments/{urllib.parse.quote(model, safe='')}/chat/completions"
                f"?api-version={urllib.parse.quote(api_ver, safe='')}"
            )
            body = {"messages": messages, "temperature": temp, "stream": False}
            if mtok > 0:
                body["max_tokens"] = mtok
            headers = {"Content-Type": "application/json", "api-key": api_key, **extra_headers}
            res = self._http_json(url, "POST", headers, body, timeout, proxy_url)
            choices = res.get("choices") or []
            return str(((choices[0] if choices else {}).get("message") or {}).get("content") or "").strip()

        url = base_url if base_url.endswith("/chat/completions") else f"{base_url}/chat/completions"
        body = {"model": model, "messages": messages, "temperature": temp, "stream": False}
        if mtok > 0:
            body["max_tokens"] = mtok
        headers = {"Content-Type": "application/json", **extra_headers}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        res = self._http_json(url, "POST", headers, body, timeout, proxy_url)
        choices = res.get("choices") or []
        return str(((choices[0] if choices else {}).get("message") or {}).get("content") or "").strip()

    def chat_completion(
        self,
        messages: list[dict[str, Any]],
        scene: str = "default",
        model_override: str | None = None,
        provider_override: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> dict[str, Any]:
        cfg = self.get_config()
        if not cfg.get("enabled", True):
            raise LLMHubError("本地 AI 大模型配置未启用", status_code=412, retryable=False)

        candidates = self._build_candidate_chain(
            cfg,
            scene=scene,
            model_override=model_override,
            provider_override=provider_override,
        )
        if not candidates:
            raise LLMHubError(
                "尚未配置可用的 AI 大模型供应商，请在「设置中心 -> AI 大模型配置」中添加。",
                status_code=412,
                retryable=False,
            )

        fo = cfg.get("failover") or {}
        failover_enabled = bool(fo.get("enabled", True))
        max_retries = int(fo.get("max_retries_per_model", 1))
        cooldown_secs = int(fo.get("cooldown_seconds", 60))

        now = time.time()
        ordered: list[tuple[dict[str, Any], str]] = []
        cooling: list[tuple[dict[str, Any], str]] = []
        with _COOLDOWN_LOCK:
            for prov, mod in candidates:
                ckey = f"{prov['id']}::{mod}"
                if _MODEL_COOLDOWN_UNTIL.get(ckey, 0.0) > now:
                    cooling.append((prov, mod))
                else:
                    ordered.append((prov, mod))
        final_candidates = ordered + cooling if ordered else candidates
        if not failover_enabled:
            final_candidates = final_candidates[:1]

        attempts: list[dict[str, Any]] = []
        last_err: Exception | None = None

        for idx, (prov, mod) in enumerate(final_candidates):
            ckey = f"{prov['id']}::{mod}"
            tries = max(1, max_retries + 1)
            for attempt_no in range(tries):
                t0 = time.perf_counter()
                try:
                    content = self._invoke_single(
                        prov,
                        mod,
                        messages,
                        temperature=temperature,
                        max_tokens=max_tokens,
                    )
                    latency_ms = int((time.perf_counter() - t0) * 1000)
                    with _COOLDOWN_LOCK:
                        _MODEL_COOLDOWN_UNTIL.pop(ckey, None)
                    return {
                        "id": f"chatcmpl-local-{uuid.uuid4().hex[:12]}",
                        "object": "chat.completion",
                        "created": int(time.time()),
                        "model": mod,
                        "choices": [
                            {
                                "index": 0,
                                "message": {"role": "assistant", "content": content},
                                "finish_reason": "stop",
                            }
                        ],
                        "_meta": {
                            "provider_id": prov["id"],
                            "provider_name": prov["name"],
                            "protocol": prov["protocol"],
                            "model": mod,
                            "scene": scene,
                            "switched": idx > 0,
                            "latency_ms": latency_ms,
                            "attempts": attempts,
                        },
                    }
                except Exception as exc:
                    latency_ms = int((time.perf_counter() - t0) * 1000)
                    last_err = exc
                    attempts.append(
                        {
                            "provider_id": prov["id"],
                            "provider_name": prov["name"],
                            "model": mod,
                            "attempt": attempt_no + 1,
                            "latency_ms": latency_ms,
                            "error": str(exc),
                        }
                    )
                    if isinstance(exc, LLMHubError) and not exc.retryable:
                        break
            if cooldown_secs > 0:
                with _COOLDOWN_LOCK:
                    _MODEL_COOLDOWN_UNTIL[ckey] = time.time() + cooldown_secs

        raise LLMHubError(
            f"所有配置的 AI 模型均调用失败（已尝试 {len(attempts)} 次）：{last_err}",
            status_code=502,
            retryable=False,
        )

    def stream_chat_sse(
        self,
        messages: list[dict[str, Any]],
        scene: str = "default",
        model_override: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        done_token: str = "[DONE]",
    ) -> Iterator[str]:
        res = self.chat_completion(
            messages=messages,
            scene=scene,
            model_override=model_override,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        content = (((res.get("choices") or [{}])[0]).get("message") or {}).get("content") or ""
        model_name = res.get("model") or "local-llm"
        chunk_id = res.get("id") or f"chatcmpl-{uuid.uuid4().hex[:8]}"

        step = 24
        for i in range(0, max(1, len(content)), step):
            piece = content[i : i + step]
            payload = {
                "id": chunk_id,
                "object": "chat.completion.chunk",
                "created": int(time.time()),
                "model": model_name,
                "choices": [{"index": 0, "delta": {"content": piece}, "finish_reason": None}],
            }
            yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
        yield f"data: {done_token}\n\n"

    def test_provider(self, provider: dict[str, Any], model: str = "") -> dict[str, Any]:
        target_model = (model or provider.get("default_model") or ((provider.get("models") or [""])[0])).strip()
        if not target_model:
            return {"ok": False, "error": "请先选择或填写要测试的模型名称"}
        t0 = time.perf_counter()
        try:
            reply = self._invoke_single(
                provider,
                target_model,
                [{"role": "user", "content": "Reply with OK only."}],
                temperature=0.0,
                max_tokens=16,
            )
            latency_ms = int((time.perf_counter() - t0) * 1000)
            return {
                "ok": True,
                "latency_ms": latency_ms,
                "model": target_model,
                "protocol": provider.get("protocol", "openai"),
                "reply_preview": reply[:120],
            }
        except Exception as exc:
            latency_ms = int((time.perf_counter() - t0) * 1000)
            return {
                "ok": False,
                "latency_ms": latency_ms,
                "model": target_model,
                "protocol": provider.get("protocol", "openai"),
                "error": str(exc),
            }

    def fetch_provider_models(self, provider: dict[str, Any]) -> list[str]:
        protocol = (provider.get("protocol") or "openai").lower()
        base_url = (provider.get("base_url") or "").rstrip("/")
        api_key = (provider.get("api_key") or "").strip()
        proxy_url = (provider.get("proxy_url") or "").strip()
        extra_headers = dict(provider.get("extra_headers") or {})
        if not base_url:
            raise LLMHubError("请先填写 API Base URL", status_code=400, retryable=False)

        if protocol == "ollama":
            res = self._http_json(f"{base_url}/api/tags", "GET", extra_headers, None, 15.0, proxy_url)
            return [str(m.get("name")) for m in (res.get("models") or []) if m.get("name")]

        if protocol == "gemini":
            url = f"{base_url}/models"
            if api_key:
                url = f"{url}?key={urllib.parse.quote(api_key, safe='')}"
            res = self._http_json(url, "GET", extra_headers, None, 15.0, proxy_url)
            out = []
            for m in res.get("models") or []:
                name = str(m.get("name") or "")
                if name.startswith("models/"):
                    name = name[len("models/") :]
                if name:
                    out.append(name)
            return out

        if protocol == "anthropic":
            url = f"{base_url}/v1/models" if not base_url.endswith("/v1") else f"{base_url}/models"
            headers = {"x-api-key": api_key, "anthropic-version": "2023-06-01", **extra_headers}
            res = self._http_json(url, "GET", headers, None, 15.0, proxy_url)
            return [str(m.get("id")) for m in (res.get("data") or []) if m.get("id")]

        url = f"{base_url}/models" if not base_url.endswith("/models") else base_url
        headers = {**extra_headers}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        res = self._http_json(url, "GET", headers, None, 15.0, proxy_url)
        return sorted({str(m.get("id")) for m in (res.get("data") or []) if m.get("id")})


def _build_smart_component_messages(payload: dict[str, Any]) -> list[dict[str, str]]:
    scene_code = str(payload.get("sceneCode") or "smart_data_process")
    user_text = str(payload.get("user") or "")
    elements = payload.get("elements") or []
    chat_history = payload.get("chatHistory") or []
    need_fix = bool(payload.get("needFix"))
    current_code = str(payload.get("currentCode") or "")
    fix_info = payload.get("fixInfo") or {}

    system_prompt = (
        "你是星辰 RPA 智能组件代码生成专家。请根据用户需求生成可直接运行的 Python 3 智能组件代码。\n"
        "输出要求：\n"
        "1. 先用简短中文说明实现思路；\n"
        "2. 将完整 Python 代码包裹在 ```python ... ``` 代码块中，定义 `def main(**kwargs):` 入口函数并返回结果字典；\n"
        f"3. 当前场景类型：{scene_code}。"
    )
    messages: list[dict[str, str]] = [{"role": "system", "content": system_prompt}]
    for item in chat_history[-10:]:
        if isinstance(item, dict) and item.get("role") in ("user", "assistant"):
            content = item.get("content")
            if isinstance(content, dict):
                content = content.get("text") or content.get("user") or json.dumps(content, ensure_ascii=False)
            messages.append({"role": item["role"], "content": str(content or "")})

    if need_fix:
        fix_prompt = (
            f"请修复以下智能组件代码的运行错误：\n需求：{user_text}\n"
            f"当前代码：\n```python\n{current_code}\n```\n"
            f"错误日志：{json.dumps(fix_info, ensure_ascii=False)}"
        )
        messages.append({"role": "user", "content": fix_prompt})
    else:
        extra = f"\n关联界面元素：{json.dumps(elements, ensure_ascii=False)}" if elements else ""
        messages.append({"role": "user", "content": f"{user_text}{extra}"})
    return messages


def create_llm_hub_router(offline_store: OfflineWorkspaceStore | None = None) -> APIRouter:
    """Create FastAPI router for LLM Hub settings, testing, and unified AI endpoints."""
    router = APIRouter()
    svc = LLMHubService(offline_store=offline_store)

    @router.get("/config")
    def get_config() -> dict[str, Any]:
        return {
            "code": "0000",
            "ok": True,
            "data": {
                "config": svc.get_config(),
                "presets": PRESET_PROVIDERS,
                "protocols": SUPPORTED_PROTOCOLS,
                "has_active_provider": svc.has_active_provider(),
            },
        }

    @router.post("/config")
    def save_config(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        saved = svc.save_config(payload)
        return {
            "code": "0000",
            "ok": True,
            "data": {
                "config": saved,
                "has_active_provider": svc.has_active_provider(),
            },
        }

    @router.post("/test")
    def test_provider(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        provider = payload.get("provider") if isinstance(payload.get("provider"), dict) else payload
        model = str(payload.get("model") or provider.get("default_model") or "")
        result = svc.test_provider(provider, model=model)
        return {"code": "0000", "ok": result.get("ok", False), "data": result}

    @router.post("/models")
    def fetch_models(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        provider = payload.get("provider") if isinstance(payload.get("provider"), dict) else payload
        try:
            models = svc.fetch_provider_models(provider)
            return {"code": "0000", "ok": True, "data": {"models": models}}
        except LLMHubError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc))

    @router.post("/chat/completions")
    def chat_completions(payload: dict[str, Any] = Body(default_factory=dict)) -> Any:
        messages = payload.get("messages") or []
        scene = str(payload.get("scene") or "default")
        model = str(payload.get("model") or "") or None
        stream = bool(payload.get("stream", False))
        temperature = payload.get("temperature")
        max_tokens = payload.get("max_tokens")
        try:
            if stream:
                return StreamingResponse(
                    svc.stream_chat_sse(
                        messages=messages,
                        scene=scene,
                        model_override=model,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        done_token="[DONE]",
                    ),
                    media_type="text/event-stream",
                )
            return svc.chat_completion(
                messages=messages,
                scene=scene,
                model_override=model,
                temperature=temperature,
                max_tokens=max_tokens,
            )
        except LLMHubError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc))

    @router.post("/chat/prompt")
    def chat_prompt(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        prompt_type = str(payload.get("prompt_type") or "general")
        params = payload.get("params") or {}
        model = str(payload.get("model") or "") or None
        if prompt_type == "translate":
            user_prompt = f"将以下 RPA 变量或流程名称翻译为简洁的英文 snake_case 标识符，仅返回标识符本身：{params.get('name', '')}"
        else:
            user_prompt = json.dumps({"prompt_type": prompt_type, "params": params}, ensure_ascii=False)
        try:
            res = svc.chat_completion(
                messages=[{"role": "user", "content": user_prompt}],
                scene="default",
                model_override=model,
            )
            content = (((res.get("choices") or [{}])[0]).get("message") or {}).get("content") or ""
            return {"code": "0000", "ok": True, "data": content}
        except LLMHubError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc))

    @router.post("/smart/chat/stream")
    def smart_chat_stream(payload: dict[str, Any] = Body(default_factory=dict)) -> StreamingResponse:
        messages = _build_smart_component_messages(payload)
        try:
            return StreamingResponse(
                svc.stream_chat_sse(
                    messages=messages,
                    scene="smart_component",
                    done_token=" [DONE]",
                ),
                media_type="text/event-stream",
            )
        except LLMHubError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc))

    @router.post("/smart/chat")
    def smart_chat(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        messages = _build_smart_component_messages(payload)
        try:
            res = svc.chat_completion(messages=messages, scene="smart_component")
            content = (((res.get("choices") or [{}])[0]).get("message") or {}).get("content") or ""
            return {"code": "0000", "ok": True, "data": {"content": content, "raw": res}}
        except LLMHubError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc))

    @router.get("/decision/capabilities")
    def decision_capabilities() -> dict[str, Any]:
        return {
            "code": "0000",
            "ok": True,
            "data": {
                "enabled": svc.has_active_provider(),
                "source": "local_llm_hub",
            },
        }

    @router.post("/decision/choice")
    def decision_choice(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        instruction = str(payload.get("instruction") or "").strip()
        text = str(payload.get("text") or "").strip()
        options = payload.get("options") or []
        valid_ids = {str(o.get("id")) for o in options if isinstance(o, dict) and o.get("id")}
        sys_prompt = (
            "You are a strict semantic classifier. Choose the single best option id from the supplied options, "
            "or abstain if none fits. Return ONLY valid JSON: "
            '{"status":"matched"|"abstain","selected_id":"<id>"|null,"confidence":0.0..1.0}'
        )
        user_prompt = json.dumps({"instruction": instruction, "text": text, "options": options}, ensure_ascii=False)
        try:
            res = svc.chat_completion(
                messages=[
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                scene="decision",
                temperature=0.0,
            )
            raw = (((res.get("choices") or [{}])[0]).get("message") or {}).get("content") or ""
            m = re.search(r"\{[\s\S]*\}", raw)
            parsed = json.loads(m.group(0) if m else raw)
            sel = parsed.get("selected_id")
            conf = float(parsed.get("confidence", 0.8))
            conf = max(0.0, min(1.0, conf))
            if parsed.get("status") == "matched" and isinstance(sel, str) and sel in valid_ids:
                return {"status": "matched", "selected_id": sel, "confidence": conf}
            return {"status": "abstain", "selected_id": None, "confidence": conf}
        except LLMHubError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc))
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Decision parsing failed: {exc}")

    return router
