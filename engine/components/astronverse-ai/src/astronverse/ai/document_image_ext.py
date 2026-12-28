"""DocumentAI writing suite & ImageAI multimodal extensions (LLM-ready with deterministic offline fallback)."""

from __future__ import annotations

import base64
import json
import os
import re
import urllib.request
from pathlib import Path
from typing import Any

from astronverse.actionlib import AtomicLevel
from astronverse.actionlib.atomic import atomicMg


def _call_openai_chat(
    prompt: str,
    *,
    system_prompt: str = "You are a professional Chinese/English technical editor.",
    api_base: str = "",
    api_key: str = "",
    model: str = "",
    timeout: float = 30.0,
) -> str | None:
    base = (api_base or os.environ.get("ASTRON_LLM_BASE_URL") or os.environ.get("OPENAI_BASE_URL") or "").strip().rstrip("/")
    key = (api_key or os.environ.get("ASTRON_LLM_API_KEY") or os.environ.get("OPENAI_API_KEY") or "").strip()
    mdl = (model or os.environ.get("ASTRON_LLM_MODEL") or "gpt-4o-mini").strip()
    if not base or not key:
        return None
    payload = {
        "model": mdl,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.3,
    }
    req = urllib.request.Request(
        f"{base}/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = json.loads(resp.read().decode("utf-8"))
        return body["choices"][0]["message"]["content"]


class DocumentWriteExt:
    """DocumentAI writing & editing atomics (format, polish, organize notes, expand/reduce)."""

    @staticmethod
    @atomicMg.atomic(
        "DocumentWriteExt",
        inputList=[
            atomicMg.param("text", types="Str"),
            atomicMg.param("style", types="Str", required=False, level=AtomicLevel.NORMAL),
            atomicMg.param("api_base", types="Str", required=False, level=AtomicLevel.ADVANCED),
            atomicMg.param("api_key", types="Str", required=False, level=AtomicLevel.ADVANCED),
        ],
        outputList=[atomicMg.param("formatted_text", types="Str")],
    )
    def format_document(text: str, style: str = "markdown", api_base: str = "", api_key: str = "") -> str:
        """Format raw prose into clean structured Markdown/business document layout."""
        llm = _call_openai_chat(f"请将以下文档按 {style} 风格进行清晰排版（保留原意）：\n\n{text}", api_base=api_base, api_key=api_key)
        if llm:
            return llm.strip()
        lines = [re.sub(r"[ \t]+", " ", ln.strip()) for ln in (text or "").splitlines()]
        paragraphs: list[str] = []
        buf: list[str] = []
        for ln in lines:
            if not ln:
                if buf:
                    paragraphs.append(" ".join(buf))
                    buf = []
                continue
            if re.match(r"^([一二三四五六七八九十]+[、.]|\d+[、.]|第[一二三四五六七八九十\d]+[章节部分])", ln):
                if buf:
                    paragraphs.append(" ".join(buf))
                    buf = []
                paragraphs.append(f"## {ln}")
            elif ln.startswith(("-", "*", "•")):
                if buf:
                    paragraphs.append(" ".join(buf))
                    buf = []
                paragraphs.append(f"- {ln.lstrip('-*• ').strip()}")
            else:
                buf.append(ln)
        if buf:
            paragraphs.append(" ".join(buf))
        return "\n\n".join(paragraphs)

    @staticmethod
    @atomicMg.atomic(
        "DocumentWriteExt",
        inputList=[
            atomicMg.param("text", types="Str"),
            atomicMg.param("tone", types="Str", required=False),
            atomicMg.param("api_base", types="Str", required=False, level=AtomicLevel.ADVANCED),
            atomicMg.param("api_key", types="Str", required=False, level=AtomicLevel.ADVANCED),
        ],
        outputList=[atomicMg.param("polished_text", types="Str")],
    )
    def polish_document(text: str, tone: str = "professional", api_base: str = "", api_key: str = "") -> str:
        """Polish text for clarity, grammar, and target tone."""
        llm = _call_openai_chat(f"请以 {tone} 语气润色以下文本，保持核心含义不变：\n\n{text}", api_base=api_base, api_key=api_key)
        if llm:
            return llm.strip()
        cleaned = re.sub(r"[ \t]{2,}", " ", (text or "").strip())
        cleaned = re.sub(r"([，。！？；：]){2,}", r"\1", cleaned)
        cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
        return cleaned

    @staticmethod
    @atomicMg.atomic(
        "DocumentWriteExt",
        inputList=[
            atomicMg.param("notes", types="Str"),
            atomicMg.param("api_base", types="Str", required=False, level=AtomicLevel.ADVANCED),
            atomicMg.param("api_key", types="Str", required=False, level=AtomicLevel.ADVANCED),
        ],
        outputList=[atomicMg.param("organized", types="Dict")],
    )
    def organize_notes(notes: str, api_base: str = "", api_key: str = "") -> dict[str, Any]:
        """Organize messy meeting/study notes into key points, action items, and questions."""
        llm = _call_openai_chat(
            "请整理以下笔记，提炼核心要点、待办行动项和待确认问题：\n\n" + (notes or ""),
            api_base=api_base,
            api_key=api_key,
        )
        raw_lines = [ln.strip(" -*•\t") for ln in (notes or "").splitlines() if ln.strip()]
        action_items = [ln for ln in raw_lines if re.search(r"(TODO|待办|需要|负责|跟进|截止|完成|安排)", ln, re.IGNORECASE)]
        questions = [ln for ln in raw_lines if ln.endswith(("?", "？")) or "待确认" in ln]
        key_points = [ln for ln in raw_lines if ln not in action_items and ln not in questions]
        return {
            "summary_markdown": llm.strip() if llm else "\n".join(f"- {p}" for p in key_points),
            "key_points": key_points,
            "action_items": action_items,
            "open_questions": questions,
        }

    @staticmethod
    @atomicMg.atomic(
        "DocumentWriteExt",
        inputList=[
            atomicMg.param("text", types="Str"),
            atomicMg.param("target_ratio", types="Float", required=False),
            atomicMg.param("api_base", types="Str", required=False, level=AtomicLevel.ADVANCED),
            atomicMg.param("api_key", types="Str", required=False, level=AtomicLevel.ADVANCED),
            atomicMg.param("allow_offline_template", types="Bool", required=False, level=AtomicLevel.ADVANCED),
        ],
        outputList=[atomicMg.param("expanded_text", types="Str")],
    )
    def sentence_expand(
        text: str,
        target_ratio: float = 1.8,
        api_base: str = "",
        api_key: str = "",
        allow_offline_template: bool = False,
    ) -> str:
        """Expand a short sentence or paragraph via LLM API (raises unless allow_offline_template=True when offline)."""
        llm = _call_openai_chat(
            f"请将以下内容扩写至约 {target_ratio:.1f} 倍长度，补充背景与执行细节：\n\n{text}",
            api_base=api_base,
            api_key=api_key,
        )
        if llm:
            return llm.strip()
        if not allow_offline_template:
            raise RuntimeError(
                "DocumentWriteExt.sentence_expand requires an OpenAI-compatible LLM API key "
                "(set ASTRON_LLM_BASE_URL + ASTRON_LLM_API_KEY). Pass allow_offline_template=True only for local template scaffolding."
            )
        base = (text or "").strip()
        if not base:
            return ""
        return f"{base}\n\n补充说明：围绕上述核心要点，建议进一步明确执行背景、关键输入条件、预期交付标准及验收节点。"

    @staticmethod
    @atomicMg.atomic(
        "DocumentWriteExt",
        inputList=[
            atomicMg.param("text", types="Str"),
            atomicMg.param("max_chars", types="Int", required=False),
            atomicMg.param("api_base", types="Str", required=False, level=AtomicLevel.ADVANCED),
            atomicMg.param("api_key", types="Str", required=False, level=AtomicLevel.ADVANCED),
        ],
        outputList=[atomicMg.param("reduced_text", types="Str")],
    )
    def sentence_reduce(text: str, max_chars: int = 120, api_base: str = "", api_key: str = "") -> str:
        """Condense a long paragraph into a concise summary within max_chars."""
        llm = _call_openai_chat(
            f"请将以下内容精简缩写至 {max_chars} 字以内，仅保留最核心信息：\n\n{text}",
            api_base=api_base,
            api_key=api_key,
        )
        if llm:
            return llm.strip()
        cleaned = re.sub(r"\s+", " ", (text or "").strip())
        if len(cleaned) <= max_chars:
            return cleaned
        sentences = [s.strip() for s in re.split(r"(?<=[。！？.!?])\s*", cleaned) if s.strip()]
        out = ""
        for sent in sentences:
            if len(out) + len(sent) <= max_chars:
                out += sent
            else:
                break
        return out or (cleaned[: max(1, max_chars - 1)].rstrip() + "…")

    @staticmethod
    @atomicMg.atomic(
        "DocumentWriteExt",
        inputList=[
            atomicMg.param("theme", types="Str"),
            atomicMg.param("sections", types="Int", required=False),
            atomicMg.param("api_base", types="Str", required=False, level=AtomicLevel.ADVANCED),
            atomicMg.param("api_key", types="Str", required=False, level=AtomicLevel.ADVANCED),
            atomicMg.param("allow_offline_template", types="Bool", required=False, level=AtomicLevel.ADVANCED),
        ],
        outputList=[atomicMg.param("outline_markdown", types="Str")],
    )
    def theme_expand(
        theme: str,
        sections: int = 4,
        api_base: str = "",
        api_key: str = "",
        allow_offline_template: bool = False,
    ) -> str:
        """Expand a single topic/theme into a multi-section outline via LLM API (raises unless allow_offline_template=True when offline)."""
        n = max(2, min(int(sections), 10))
        llm = _call_openai_chat(
            f"请围绕主题「{theme}」扩写一份包含 {n} 个章节的结构化 Markdown 大纲与要点。",
            api_base=api_base,
            api_key=api_key,
        )
        if llm:
            return llm.strip()
        if not allow_offline_template:
            raise RuntimeError(
                "DocumentWriteExt.theme_expand requires an OpenAI-compatible LLM API key "
                "(set ASTRON_LLM_BASE_URL + ASTRON_LLM_API_KEY). Pass allow_offline_template=True only for local outline scaffolding."
            )
        default_titles = ["背景与目标", "核心方案设计", "实施步骤与里程碑", "风险控制与验收标准", "成本与收益评估", "后续演进规划"]
        chosen = default_titles[:n]
        lines = [f"# {theme}", ""]
        for i, title in enumerate(chosen, 1):
            lines.append(f"## {i}. {title}")
            lines.append(f"- 围绕「{theme}」梳理{title}的关键要素与落地指标。")
            lines.append("")
        return "\n".join(lines).strip()


class ImageAiExt:
    """ImageAI multimodal atomics (text-to-image generation & VLM image understanding)."""

    @staticmethod
    @atomicMg.atomic(
        "ImageAiExt",
        inputList=[
            atomicMg.param("prompt", types="Str"),
            atomicMg.param("output_path", types="Str"),
            atomicMg.param("size", types="Str", required=False),
            atomicMg.param("api_base", types="Str", required=False, level=AtomicLevel.ADVANCED),
            atomicMg.param("api_key", types="Str", required=False, level=AtomicLevel.ADVANCED),
            atomicMg.param("allow_offline_placeholder", types="Bool", required=False, level=AtomicLevel.ADVANCED),
        ],
        outputList=[atomicMg.param("generation_result", types="Dict")],
    )
    def generate_image(
        prompt: str,
        output_path: str,
        size: str = "1024x1024",
        api_base: str = "",
        api_key: str = "",
        allow_offline_placeholder: bool = False,
    ) -> dict[str, Any]:
        """Generate an image via OpenAI-compatible /images/generations API.

        Raises ``RuntimeError`` when no API key is configured unless ``allow_offline_placeholder=True``
        is explicitly requested for local wireframe/test scaffolding.
        """
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        base = (api_base or os.environ.get("ASTRON_LLM_BASE_URL") or os.environ.get("OPENAI_BASE_URL") or "").strip().rstrip("/")
        key = (api_key or os.environ.get("ASTRON_LLM_API_KEY") or os.environ.get("OPENAI_API_KEY") or "").strip()

        if base and key:
            payload = {"model": "gpt-image-1", "prompt": prompt, "size": size, "response_format": "b64_json"}
            req = urllib.request.Request(
                f"{base}/images/generations",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=60.0) as resp:
                body = json.loads(resp.read().decode("utf-8"))
                b64 = body["data"][0]["b64_json"]
                out.write_bytes(base64.b64decode(b64))
                return {"output_path": str(out), "mode": "remote_api", "size": size, "bytes": out.stat().st_size}

        if not allow_offline_placeholder:
            raise RuntimeError(
                "ImageAiExt.generate_image requires an OpenAI-compatible API key "
                "(set ASTRON_LLM_BASE_URL + ASTRON_LLM_API_KEY or pass api_base/api_key). "
                "Pass allow_offline_placeholder=True only when an explicit local wireframe stub is desired."
            )

        # Explicit opt-in wireframe placeholder card
        w, h = 512, 320
        m = re.match(r"^(\d+)x(\d+)$", size.strip())
        if m:
            w, h = min(int(m.group(1)), 2048), min(int(m.group(2)), 2048)
        if out.suffix.lower() == ".svg":
            safe_prompt = (prompt or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")[:120]
            svg = (
                f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}">'
                f'<rect width="100%" height="100%" fill="#1e293b"/>'
                f'<text x="24" y="48" fill="#f8fafc" font-size="18">{safe_prompt}</text></svg>'
            )
            out.write_text(svg, encoding="utf-8")
        else:
            from PIL import Image

            img = Image.new("RGB", (w, h), color=(30, 41, 59))
            img.save(out, format="PNG")
        return {"output_path": str(out), "mode": "offline_placeholder", "size": f"{w}x{h}", "bytes": out.stat().st_size}

    @staticmethod
    @atomicMg.atomic(
        "ImageAiExt",
        inputList=[
            atomicMg.param("image_path", types="Str"),
            atomicMg.param("question", types="Str", required=False),
            atomicMg.param("api_base", types="Str", required=False, level=AtomicLevel.ADVANCED),
            atomicMg.param("api_key", types="Str", required=False, level=AtomicLevel.ADVANCED),
        ],
        outputList=[atomicMg.param("analysis", types="Dict")],
    )
    def understand_image(
        image_path: str,
        question: str = "请描述这张图片的主要内容与关键信息。",
        api_base: str = "",
        api_key: str = "",
    ) -> dict[str, Any]:
        """Inspect and understand an image via VLM API (with local PIL metadata inspection fallback)."""
        p = Path(image_path)
        if not p.is_file():
            raise FileNotFoundError(f"Image file not found: {image_path}")

        meta: dict[str, Any] = {"file_name": p.name, "bytes": p.stat().st_size}
        try:
            from PIL import Image

            with Image.open(p) as im:
                meta.update({"width": im.width, "height": im.height, "format": im.format, "mode": im.mode})
        except Exception:
            pass

        base = (api_base or os.environ.get("ASTRON_LLM_BASE_URL") or os.environ.get("OPENAI_BASE_URL") or "").strip().rstrip("/")
        key = (api_key or os.environ.get("ASTRON_LLM_API_KEY") or os.environ.get("OPENAI_API_KEY") or "").strip()
        if base and key:
            b64 = base64.b64encode(p.read_bytes()).decode("ascii")
            mime = "image/png" if p.suffix.lower() == ".png" else "image/jpeg"
            payload = {
                "model": os.environ.get("ASTRON_VLM_MODEL") or "gpt-4o-mini",
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": question},
                            {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
                        ],
                    }
                ],
            }
            req = urllib.request.Request(
                f"{base}/chat/completions",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=60.0) as resp:
                body = json.loads(resp.read().decode("utf-8"))
                answer = body["choices"][0]["message"]["content"]
                return {"mode": "vlm_api", "answer": answer, "metadata": meta}

        desc = (
            f"本地图像元数据检查完成：{meta.get('file_name')} "
            f"({meta.get('width', '?')}x{meta.get('height', '?')}, {meta.get('format', 'unknown')}, {meta.get('bytes')} bytes)。"
            "配置 ASTRON_LLM_BASE_URL / ASTRON_LLM_API_KEY 后可启用多模态视觉深度理解。"
        )
        return {"mode": "offline_metadata", "answer": desc, "metadata": meta}
