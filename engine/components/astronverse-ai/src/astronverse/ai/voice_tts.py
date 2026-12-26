"""语音助手-edge-tts 指令集（基于 Microsoft Edge Neural TTS）。

包含 4 条原子指令：
1. VoiceAssistant.speak            — 说话
2. VoiceAssistant.text_to_mp3      — 文字转mp3文件
3. VoiceAssistant.text_file_to_mp3 — 文本文件转MP3文件
4. VoiceAssistant.wait_speak_end   — 等待说话结束
"""

from __future__ import annotations

import asyncio
import os
import platform
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta
from astronverse.actionlib.atomic import atomicMg

_VOICE_OPTIONS = [
    {"label": "晓晓 - 中文女声 (zh-CN-XiaoxiaoNeural)", "value": "zh-CN-XiaoxiaoNeural"},
    {"label": "云希 - 中文男声 (zh-CN-YunxiNeural)", "value": "zh-CN-YunxiNeural"},
    {"label": "云扬 - 中文新闻男声 (zh-CN-YunyangNeural)", "value": "zh-CN-YunyangNeural"},
    {"label": "晓伊 - 中文卡通女声 (zh-CN-XiaoyiNeural)", "value": "zh-CN-XiaoyiNeural"},
    {"label": "晓曼 - 粤语女声 (zh-HK-HiuMaanNeural)", "value": "zh-HK-HiuMaanNeural"},
    {"label": "晓臻 - 台湾中文女声 (zh-TW-HsiaoChenNeural)", "value": "zh-TW-HsiaoChenNeural"},
    {"label": "Jenny - 英文女声 (en-US-JennyNeural)", "value": "en-US-JennyNeural"},
    {"label": "Guy - 英文男声 (en-US-GuyNeural)", "value": "en-US-GuyNeural"},
]


def _run_coro_sync(coro: Any) -> Any:
    """在同步上下文或已有事件循环的线程中安全执行协程。"""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)

    result_box: dict[str, Any] = {}
    exc_box: dict[str, BaseException] = {}

    def _runner() -> None:
        try:
            result_box["value"] = asyncio.run(coro)
        except BaseException as exc:  # noqa: BLE001
            exc_box["error"] = exc

    t = threading.Thread(target=_runner, daemon=True)
    t.start()
    t.join()
    if "error" in exc_box:
        raise exc_box["error"]
    return result_box.get("value")


def _normalize_mp3_path(output_path: str) -> Path:
    raw = str(output_path or "").strip()
    if not raw:
        raise ValueError("output_path 不能为空")
    p = Path(raw).expanduser()
    if p.suffix.lower() != ".mp3":
        p = p.with_suffix(".mp3")
    p.parent.mkdir(parents=True, exist_ok=True)
    return p.resolve()


def _synthesize_edge_tts(
    text: str,
    output_path: Path,
    voice: str = "zh-CN-XiaoxiaoNeural",
    rate: str = "+0%",
    volume: str = "+0%",
    pitch: str = "+0Hz",
    proxy: str = "",
) -> Path:
    """调用 edge-tts 将文本合成为 MP3 文件。"""
    try:
        import edge_tts  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError("未安装 edge-tts 依赖，请先执行: pip install edge-tts") from exc

    kwargs: dict[str, Any] = {
        "text": text,
        "voice": str(voice or "zh-CN-XiaoxiaoNeural").strip() or "zh-CN-XiaoxiaoNeural",
        "rate": str(rate or "+0%").strip() or "+0%",
        "volume": str(volume or "+0%").strip() or "+0%",
        "pitch": str(pitch or "+0Hz").strip() or "+0Hz",
    }
    if str(proxy or "").strip():
        kwargs["proxy"] = str(proxy).strip()

    async def _save() -> None:
        communicator = edge_tts.Communicate(**kwargs)
        await communicator.save(str(output_path))

    _run_coro_sync(_save())
    return output_path


def _play_audio_blocking(audio_path: Path) -> None:
    """跨平台阻塞播放 MP3 音频文件。"""
    sys_name = platform.system()
    file_str = str(audio_path)

    if sys_name == "Darwin":
        if shutil.which("afplay"):
            subprocess.run(["afplay", file_str], check=True)
            return
    elif sys_name == "Windows":
        # 优先使用 PowerShell PresentationCore MediaPlayer 播放 MP3（无需第三方依赖）
        escaped = file_str.replace("'", "''")
        ps_cmd = (
            "Add-Type -AssemblyName presentationCore; "
            "$p = New-Object System.Windows.Media.MediaPlayer; "
            f"$p.Open([Uri]::new('{escaped}')); "
            "$p.Play(); "
            "Start-Sleep -Milliseconds 300; "
            "while ($p.NaturalDuration.HasTimeSpan -eq $false) { Start-Sleep -Milliseconds 100 }; "
            "while ($p.Position -lt $p.NaturalDuration.TimeSpan) { Start-Sleep -Milliseconds 100 }; "
            "$p.Close()"
        )
        subprocess.run(["powershell", "-NoProfile", "-Command", ps_cmd], check=True)
        return
    else:
        for cmd in (
            ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", file_str],
            ["mpg123", "-q", file_str],
            ["cvlc", "--play-and-exit", "--quiet", file_str],
        ):
            if shutil.which(cmd[0]):
                subprocess.run(cmd, check=True)
                return

    raise RuntimeError(f"当前系统 ({sys_name}) 未找到可用的 MP3 命令行播放器，请安装 ffplay 或 mpg123")


class _SpeakTaskManager:
    """管理异步语音播放线程，支持等待单个或全部播报任务结束。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._tasks: dict[str, threading.Thread] = {}
        self._errors: dict[str, BaseException] = {}

    def start_async(
        self,
        audio_path: Path,
        player: Callable[[Path], None],
        cleanup_after: bool = True,
    ) -> str:
        task_id = f"tts_{uuid.uuid4().hex[:10]}"

        def _worker() -> None:
            try:
                player(audio_path)
            except BaseException as exc:  # noqa: BLE001
                with self._lock:
                    self._errors[task_id] = exc
            finally:
                if cleanup_after:
                    try:
                        if audio_path.exists():
                            audio_path.unlink()
                    except OSError:
                        pass

        t = threading.Thread(target=_worker, name=f"voice-tts-{task_id}", daemon=True)
        with self._lock:
            self._tasks[task_id] = t
        t.start()
        return task_id

    def wait(self, task_id: str = "", timeout: float = 60.0) -> dict[str, Any]:
        started = time.time()
        tid = str(task_id or "").strip()
        with self._lock:
            if tid:
                targets = [(tid, self._tasks[tid])] if tid in self._tasks else []
            else:
                targets = list(self._tasks.items())

        deadline = None if (timeout is not None and float(timeout) <= 0) else (started + float(timeout or 60.0))
        waited: list[str] = []
        pending: list[str] = []

        for key, thread in targets:
            if deadline is None:
                thread.join()
            else:
                remain = max(0.0, deadline - time.time())
                thread.join(timeout=remain)
            if thread.is_alive():
                pending.append(key)
            else:
                waited.append(key)

        with self._lock:
            for key in waited:
                self._tasks.pop(key, None)
                err = self._errors.pop(key, None)
                if err is not None:
                    raise RuntimeError(f"语音播报任务 {key} 失败: {err}") from err

        return {
            "finished": len(pending) == 0,
            "waited_tasks": waited,
            "pending_tasks": pending,
            "elapsed_seconds": round(time.time() - started, 3),
        }


_SPEAK_MANAGER = _SpeakTaskManager()


class VoiceAssistant:
    """语音助手-edge-tts 原子指令集。"""

    @staticmethod
    @atomicMg.atomic(
        "VoiceAssistant",
        inputList=[
            atomicMg.param("text", types="Str"),
            atomicMg.param(
                "voice",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.SELECT.value,
                    params={"filters": _VOICE_OPTIONS},
                ),
                required=False,
            ),
            atomicMg.param("rate", types="Str", required=False),
            atomicMg.param("volume", types="Str", required=False),
            atomicMg.param("pitch", types="Str", required=False),
            atomicMg.param("wait", types="Bool", required=False),
            atomicMg.param("proxy", types="Str", required=False),
        ],
        outputList=[atomicMg.param("speak_result", types="Dict")],
    )
    def speak(
        text: str,
        voice: str = "zh-CN-XiaoxiaoNeural",
        rate: str = "+0%",
        volume: str = "+0%",
        pitch: str = "+0Hz",
        wait: bool = True,
        proxy: str = "",
        synthesizer: Callable[..., Path] | None = None,
        player: Callable[[Path], None] | None = None,
    ) -> dict[str, Any]:
        """将文字通过 edge-tts 合成语音并播放，支持同步等待或后台异步播报。"""
        content = str(text or "").strip()
        if not content:
            raise ValueError("说话内容 text 不能为空")

        tmp_fd, tmp_name = tempfile.mkstemp(prefix="astron_tts_", suffix=".mp3")
        os.close(tmp_fd)
        audio_path = Path(tmp_name)

        synth_fn = synthesizer or _synthesize_edge_tts
        play_fn = player or _play_audio_blocking

        started = time.time()
        try:
            synth_fn(
                text=content,
                output_path=audio_path,
                voice=voice,
                rate=rate,
                volume=volume,
                pitch=pitch,
                proxy=proxy,
            )
        except Exception:
            if audio_path.exists():
                try:
                    audio_path.unlink()
                except OSError:
                    pass
            raise

        if wait:
            try:
                play_fn(audio_path)
            finally:
                if audio_path.exists():
                    try:
                        audio_path.unlink()
                    except OSError:
                        pass
            return {
                "task_id": "",
                "voice": voice,
                "async_mode": False,
                "completed": True,
                "elapsed_seconds": round(time.time() - started, 3),
            }

        task_id = _SPEAK_MANAGER.start_async(audio_path, play_fn, cleanup_after=True)
        return {
            "task_id": task_id,
            "voice": voice,
            "async_mode": True,
            "completed": False,
            "elapsed_seconds": round(time.time() - started, 3),
        }

    @staticmethod
    @atomicMg.atomic(
        "VoiceAssistant",
        inputList=[
            atomicMg.param("text", types="Str"),
            atomicMg.param("output_path", types="Str"),
            atomicMg.param(
                "voice",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.SELECT.value,
                    params={"filters": _VOICE_OPTIONS},
                ),
                required=False,
            ),
            atomicMg.param("rate", types="Str", required=False),
            atomicMg.param("volume", types="Str", required=False),
            atomicMg.param("pitch", types="Str", required=False),
            atomicMg.param("proxy", types="Str", required=False),
        ],
        outputList=[atomicMg.param("mp3_path", types="Str")],
    )
    def text_to_mp3(
        text: str,
        output_path: str,
        voice: str = "zh-CN-XiaoxiaoNeural",
        rate: str = "+0%",
        volume: str = "+0%",
        pitch: str = "+0Hz",
        proxy: str = "",
        synthesizer: Callable[..., Path] | None = None,
    ) -> str:
        """将文字内容通过 edge-tts 合成并保存为 MP3 音频文件。"""
        content = str(text or "").strip()
        if not content:
            raise ValueError("待转换文字 text 不能为空")
        target = _normalize_mp3_path(output_path)
        synth_fn = synthesizer or _synthesize_edge_tts
        synth_fn(
            text=content,
            output_path=target,
            voice=voice,
            rate=rate,
            volume=volume,
            pitch=pitch,
            proxy=proxy,
        )
        return str(target)

    @staticmethod
    @atomicMg.atomic(
        "VoiceAssistant",
        inputList=[
            atomicMg.param("text_file_path", types="Str"),
            atomicMg.param("output_path", types="Str", required=False),
            atomicMg.param("encoding", types="Str", required=False),
            atomicMg.param(
                "voice",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.SELECT.value,
                    params={"filters": _VOICE_OPTIONS},
                ),
                required=False,
            ),
            atomicMg.param("rate", types="Str", required=False),
            atomicMg.param("volume", types="Str", required=False),
            atomicMg.param("pitch", types="Str", required=False),
            atomicMg.param("proxy", types="Str", required=False),
        ],
        outputList=[atomicMg.param("mp3_path", types="Str")],
    )
    def text_file_to_mp3(
        text_file_path: str,
        output_path: str = "",
        encoding: str = "utf-8",
        voice: str = "zh-CN-XiaoxiaoNeural",
        rate: str = "+0%",
        volume: str = "+0%",
        pitch: str = "+0Hz",
        proxy: str = "",
        synthesizer: Callable[..., Path] | None = None,
    ) -> str:
        """读取文本文件内容并通过 edge-tts 合成保存为 MP3 音频文件。"""
        src = Path(str(text_file_path or "").strip()).expanduser()
        if not str(text_file_path or "").strip() or not src.is_file():
            raise FileNotFoundError(f"文本文件不存在: {text_file_path}")

        enc = str(encoding or "utf-8").strip() or "utf-8"
        try:
            content = src.read_text(encoding=enc)
        except UnicodeDecodeError:
            content = src.read_text(encoding="gb18030")

        if not content.strip():
            raise ValueError(f"文本文件内容为空: {src}")

        out_str = str(output_path or "").strip() or str(src.with_suffix(".mp3"))
        return VoiceAssistant.text_to_mp3(
            text=content,
            output_path=out_str,
            voice=voice,
            rate=rate,
            volume=volume,
            pitch=pitch,
            proxy=proxy,
            synthesizer=synthesizer,
        )

    @staticmethod
    @atomicMg.atomic(
        "VoiceAssistant",
        inputList=[
            atomicMg.param("task_id", types="Str", required=False),
            atomicMg.param("timeout", types="Float", required=False),
        ],
        outputList=[atomicMg.param("wait_result", types="Dict")],
    )
    def wait_speak_end(
        task_id: str = "",
        timeout: float = 60.0,
    ) -> dict[str, Any]:
        """等待异步「说话」任务播报结束（task_id 留空时等待全部播报任务完成）。"""
        return _SPEAK_MANAGER.wait(task_id=task_id, timeout=timeout)
