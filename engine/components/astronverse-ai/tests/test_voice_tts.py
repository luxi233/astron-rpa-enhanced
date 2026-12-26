"""语音助手-edge-tts 指令集单元测试。"""

from __future__ import annotations

import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path

AI_SRC = Path(__file__).resolve().parents[1] / "src"
if AI_SRC.exists() and str(AI_SRC) not in sys.path:
    sys.path.insert(0, str(AI_SRC))

try:
    from astronverse.actionlib.atomic import atomicMg as _atomic_mg  # noqa: F401
except Exception:
    actionlib_mod = types.ModuleType("astronverse.actionlib")

    class _AtomicFormType:
        class _Val:
            def __init__(self, value):
                self.value = value

        SELECT = _Val("SELECT")

    class _AtomicFormTypeMeta:
        def __init__(self, *args, **kwargs):
            pass

    actionlib_mod.AtomicFormType = _AtomicFormType
    actionlib_mod.AtomicFormTypeMeta = _AtomicFormTypeMeta

    atomic_mod = types.ModuleType("astronverse.actionlib.atomic")

    class _DummyAtomicMg:
        @staticmethod
        def param(*args, **kwargs):
            return {"args": args, "kwargs": kwargs}

        @staticmethod
        def atomic(*args, **kwargs):
            def _decorator(fn):
                return fn
            return _decorator

    atomic_mod.atomicMg = _DummyAtomicMg
    sys.modules["astronverse.actionlib"] = actionlib_mod
    sys.modules["astronverse.actionlib.atomic"] = atomic_mod

from astronverse.ai.voice_tts import VoiceAssistant  # noqa: E402


def _fake_synth(text: str, output_path: Path, voice: str, rate: str, volume: str, pitch: str, proxy: str) -> Path:
    payload = f"FAKE_MP3|{voice}|{rate}|{volume}|{pitch}|{text}".encode("utf-8")
    output_path.write_bytes(payload)
    return output_path


class TestVoiceAssistant(unittest.TestCase):
    def test_text_to_mp3_and_auto_extension(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_no_ext = Path(tmp) / "sub" / "hello_voice"
            mp3_path = VoiceAssistant.text_to_mp3(
                text="你好，星辰RPA",
                output_path=str(out_no_ext),
                voice="zh-CN-YunxiNeural",
                rate="+10%",
                synthesizer=_fake_synth,
            )
            p = Path(mp3_path)
            self.assertTrue(p.is_file())
            self.assertEqual(p.suffix, ".mp3")
            self.assertIn("zh-CN-YunxiNeural|+10%|+0%|+0Hz|你好，星辰RPA", p.read_text(encoding="utf-8"))

    def test_text_file_to_mp3_default_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            txt_file = Path(tmp) / "script.txt"
            txt_file.write_text("第一行内容。\n第二行内容。", encoding="utf-8")
            mp3_path = VoiceAssistant.text_file_to_mp3(
                text_file_path=str(txt_file),
                voice="zh-CN-XiaoxiaoNeural",
                synthesizer=_fake_synth,
            )
            p = Path(mp3_path)
            self.assertTrue(p.is_file())
            self.assertEqual(p.name, "script.mp3")
            self.assertIn("第一行内容", p.read_text(encoding="utf-8"))

    def test_speak_sync_and_cleanup(self):
        played_bytes = []

        def fake_player(p: Path) -> None:
            played_bytes.append(p.read_bytes())

        res = VoiceAssistant.speak(
            text="同步播报测试",
            wait=True,
            synthesizer=_fake_synth,
            player=fake_player,
        )
        self.assertTrue(res["completed"])
        self.assertFalse(res["async_mode"])
        self.assertEqual(len(played_bytes), 1)
        self.assertIn("同步播报测试", played_bytes[0].decode("utf-8"))

    def test_speak_async_and_wait_speak_end(self):
        gate = threading.Event()
        played = []

        def slow_player(p: Path) -> None:
            gate.wait(timeout=2.0)
            played.append(p.read_bytes().decode("utf-8"))

        res = VoiceAssistant.speak(
            text="异步播报测试",
            wait=False,
            synthesizer=_fake_synth,
            player=slow_player,
        )
        self.assertTrue(res["async_mode"])
        self.assertFalse(res["completed"])
        tid = res["task_id"]
        self.assertTrue(tid.startswith("tts_"))

        # 超时等待应返回未完成
        w_timeout = VoiceAssistant.wait_speak_end(task_id=tid, timeout=0.05)
        self.assertFalse(w_timeout["finished"])
        self.assertIn(tid, w_timeout["pending_tasks"])

        # 放行播放线程后再等待结束
        gate.set()
        w_done = VoiceAssistant.wait_speak_end(task_id=tid, timeout=2.0)
        self.assertTrue(w_done["finished"])
        self.assertIn(tid, w_done["waited_tasks"])
        self.assertEqual(len(played), 1)
        self.assertIn("异步播报测试", played[0])

    def test_validation_errors(self):
        with self.assertRaises(ValueError):
            VoiceAssistant.speak("   ", synthesizer=_fake_synth)
        with self.assertRaises(ValueError):
            VoiceAssistant.text_to_mp3("", "/tmp/a.mp3", synthesizer=_fake_synth)
        with self.assertRaises(FileNotFoundError):
            VoiceAssistant.text_file_to_mp3("/nonexistent/voice_file.txt", synthesizer=_fake_synth)


if __name__ == "__main__":
    unittest.main()
