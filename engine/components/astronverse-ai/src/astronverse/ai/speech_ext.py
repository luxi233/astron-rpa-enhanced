"""Multimodal offline Speech-to-Text (Whisper/FunASR), TTS (Edge-TTS/SAPI), and SRT subtitle atomics."""

from __future__ import annotations

import asyncio
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from astronverse.actionlib.atomic import atomicMg


def _format_srt_ts(seconds: float) -> str:
    ms_total = max(0, int(round(float(seconds) * 1000)))
    hrs, rem = divmod(ms_total, 3_600_000)
    mins, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hrs:02d}:{mins:02d}:{secs:02d},{ms:03d}"


def _parse_srt_ts(ts: str) -> float:
    m = re.match(r"(\d+):(\d+):(\d+)[,.](\d+)", ts.strip())
    if not m:
        return 0.0
    h, mi, s, ms = (int(x) for x in m.groups())
    return round(h * 3600 + mi * 60 + s + ms / 1000.0, 3)


class SpeechExt:
    """Offline Speech-to-Text, Text-to-Speech, and SRT subtitle atomics."""

    @staticmethod
    @atomicMg.atomic(
        "SpeechExt",
        inputList=[
            atomicMg.param("audio_path", types="Str"),
            atomicMg.param("engine", types="Str", required=False),
            atomicMg.param("model_size", types="Str", required=False),
            atomicMg.param("language", types="Str", required=False),
        ],
        outputList=[atomicMg.param("stt_result", types="Dict")],
    )
    def speech_to_text_offline(
        audio_path: str,
        engine: str = "auto",
        model_size: str = "base",
        language: str = "zh",
        _transcriber: Callable[[str, str, str], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Transcribe local audio/video offline via faster-whisper, openai-whisper, or FunASR."""
        src = Path(audio_path).expanduser().resolve()
        if not src.is_file():
            raise FileNotFoundError(f"Audio file not found: {src}")
        if _transcriber is not None:
            raw = _transcriber(str(src), model_size, language)
            return {"engine": "custom", "audio_path": str(src), **raw}

        choice = engine.strip().lower()
        order = ["faster_whisper", "whisper", "funasr"] if choice == "auto" else [choice]
        errors: list[str] = []
        for backend in order:
            try:
                if backend == "faster_whisper":
                    from faster_whisper import WhisperModel

                    model = WhisperModel(model_size, device="cpu", compute_type="int8")
                    segs_iter, info = model.transcribe(str(src), language=language or None)
                    segments = [
                        {"start": round(float(s.start), 3), "end": round(float(s.end), 3), "text": str(s.text).strip()}
                        for s in segs_iter
                    ]
                    return {
                        "engine": "faster_whisper",
                        "language": getattr(info, "language", language),
                        "text": "\n".join(s["text"] for s in segments),
                        "segments": segments,
                    }
                if backend == "whisper":
                    import whisper

                    model = whisper.load_model(model_size)
                    res = model.transcribe(str(src), language=language or None)
                    segments = [
                        {"start": round(float(s["start"]), 3), "end": round(float(s["end"]), 3), "text": str(s["text"]).strip()}
                        for s in (res.get("segments") or [])
                    ]
                    return {
                        "engine": "whisper",
                        "language": res.get("language", language),
                        "text": str(res.get("text", "")).strip(),
                        "segments": segments,
                    }
                if backend == "funasr":
                    from funasr import AutoModel

                    model = AutoModel(model="paraformer-zh")
                    res = model.generate(input=str(src))
                    text = " ".join(str(r.get("text", "")) for r in (res or []) if isinstance(r, dict)).strip()
                    return {"engine": "funasr", "language": language, "text": text, "segments": [{"start": 0.0, "end": 0.0, "text": text}]}
            except Exception as exc:
                errors.append(f"{backend}: {exc}")
                if choice != "auto":
                    raise
        raise RuntimeError(
            "未检测到可用的离线语音识别后端（请安装 `faster-whisper`、`openai-whisper` 或 `funasr`）: "
            + " | ".join(errors)
        )

    @staticmethod
    @atomicMg.atomic(
        "SpeechExt",
        inputList=[
            atomicMg.param("text", types="Str"),
            atomicMg.param("output_path", types="Str"),
            atomicMg.param("voice", types="Str", required=False),
            atomicMg.param("rate", types="Str", required=False),
            atomicMg.param("engine", types="Str", required=False),
        ],
        outputList=[atomicMg.param("tts_result", types="Dict")],
    )
    def text_to_speech(
        text: str,
        output_path: str,
        voice: str = "zh-CN-XiaoxiaoNeural",
        rate: str = "+0%",
        engine: str = "auto",
        _synthesizer: Callable[[str, Path], None] | None = None,
    ) -> dict[str, Any]:
        """Synthesize text to an audio file via Edge-TTS, pyttsx3, or native OS speech engine."""
        if not str(text or "").strip():
            raise ValueError("text must not be empty")
        dst = Path(output_path).expanduser().resolve()
        dst.parent.mkdir(parents=True, exist_ok=True)
        if _synthesizer is not None:
            _synthesizer(text, dst)
            return {"engine": "custom", "output_path": str(dst), "chars": len(text)}

        choice = engine.strip().lower()
        order = ["edge_tts", "pyttsx3", "os_native"] if choice == "auto" else [choice]
        errors: list[str] = []
        for backend in order:
            try:
                if backend == "edge_tts":
                    import edge_tts

                    async def _run() -> None:
                        comm = edge_tts.Communicate(text, voice=voice, rate=rate)
                        await comm.save(str(dst))

                    asyncio.run(_run())
                    return {"engine": "edge_tts", "output_path": str(dst), "voice": voice, "chars": len(text)}
                if backend == "pyttsx3":
                    import pyttsx3

                    eng = pyttsx3.init()
                    eng.save_to_file(text, str(dst))
                    eng.runAndWait()
                    return {"engine": "pyttsx3", "output_path": str(dst), "chars": len(text)}
                if backend == "os_native":
                    if sys.platform == "darwin":
                        subprocess.run(["say", "-o", str(dst), text], check=True, timeout=30)
                        return {"engine": "macos_say", "output_path": str(dst), "chars": len(text)}
                    if sys.platform == "win32":
                        ps_cmd = (
                            "Add-Type -AssemblyName System.Speech; "
                            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                            f"$s.SetOutputToWaveFile('{str(dst)}'); $s.Speak('{text.replace(chr(39), chr(39)*2)}'); $s.Dispose()"
                        )
                        subprocess.run(["powershell", "-NoProfile", "-Command", ps_cmd], check=True, timeout=30)
                        return {"engine": "win_sapi", "output_path": str(dst), "chars": len(text)}
                    raise RuntimeError("Native TTS unavailable on this OS")
            except Exception as exc:
                errors.append(f"{backend}: {exc}")
                if choice != "auto":
                    raise
        raise RuntimeError("未检测到可用的语音合成引擎: " + " | ".join(errors))

    @staticmethod
    @atomicMg.atomic(
        "SpeechExt",
        inputList=[
            atomicMg.param("segments", types="List"),
            atomicMg.param("output_srt_path", types="Str"),
        ],
        outputList=[atomicMg.param("srt_path", types="Str")],
    )
    def extract_or_generate_srt(segments: list[dict[str, Any]], output_srt_path: str) -> str:
        """Render timestamped speech segments into a standard ``.srt`` subtitle file."""
        dst = Path(output_srt_path).expanduser().resolve()
        dst.parent.mkdir(parents=True, exist_ok=True)
        blocks: list[str] = []
        for idx, seg in enumerate(segments or [], start=1):
            start_s = _format_srt_ts(float(seg.get("start", 0.0)))
            end_s = _format_srt_ts(float(seg.get("end", 0.0)))
            txt = str(seg.get("text") or "").strip()
            blocks.append(f"{idx}\n{start_s} --> {end_s}\n{txt}\n")
        dst.write_text("\n".join(blocks), encoding="utf-8")
        return str(dst)

    @staticmethod
    @atomicMg.atomic(
        "SpeechExt",
        inputList=[atomicMg.param("srt_path", types="Str")],
        outputList=[atomicMg.param("parsed_srt", types="Dict")],
    )
    def parse_srt_subtitles(srt_path: str) -> dict[str, Any]:
        """Parse a local ``.srt`` subtitle file into structured timestamped segments and plain text."""
        src = Path(srt_path).expanduser().resolve()
        if not src.is_file():
            raise FileNotFoundError(f"SRT file not found: {src}")
        raw = src.read_text(encoding="utf-8-sig", errors="replace")
        entries: list[dict[str, Any]] = []
        for block in re.split(r"\r?\n\r?\n+", raw.strip()):
            lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
            if len(lines) < 2:
                continue
            ts_idx = 1 if "-->" in lines[1] else (0 if "-->" in lines[0] else -1)
            if ts_idx == -1:
                continue
            start_raw, _, end_raw = lines[ts_idx].partition("-->")
            text = " ".join(lines[ts_idx + 1 :]).strip()
            entries.append(
                {
                    "index": len(entries) + 1,
                    "start": _parse_srt_ts(start_raw),
                    "end": _parse_srt_ts(end_raw),
                    "text": text,
                }
            )
        return {
            "count": len(entries),
            "segments": entries,
            "plain_text": "\n".join(e["text"] for e in entries),
        }
