"""ComputerExt 单元测试。"""

from __future__ import annotations

from pathlib import Path
import sys
import types
import unittest

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

try:
    from astronverse.actionlib.atomic import atomicMg  # noqa: F401
except Exception:
    atomic_mod = types.ModuleType("astronverse.actionlib.atomic")

    class _AtomicMg:
        @staticmethod
        def atomic(*args, **kwargs):
            def _dec(fn):
                return fn

            return _dec

        @staticmethod
        def param(*args, **kwargs):
            return {}

    atomic_mod.atomicMg = _AtomicMg
    sys.modules.setdefault("astronverse", types.ModuleType("astronverse"))
    sys.modules.setdefault("astronverse.actionlib", types.ModuleType("astronverse.actionlib"))
    sys.modules["astronverse.actionlib.atomic"] = atomic_mod

from astronverse.system.computer_ext import ComputerExt


class TestComputerExt(unittest.TestCase):
    def test_get_local_ip_and_computer_info(self) -> None:
        ip_info = ComputerExt.get_local_ip(include_all=True)
        self.assertTrue(ip_info["ip"])
        self.assertTrue(ip_info["hostname"])
        self.assertGreaterEqual(len(ip_info["all_ips"]), 1)

        info = ComputerExt.get_computer_info()
        self.assertEqual(info["hostname"], ip_info["hostname"])
        self.assertGreater(info["cpu_count"], 0)
        self.assertIn(":", info["mac_address"])
        self.assertGreaterEqual(info["disk_total_gb"], 0.0)

    def test_get_screen_resolution_and_validation(self) -> None:
        res = ComputerExt.get_screen_resolution()
        self.assertIn("width", res)
        self.assertIn("height", res)
        self.assertIn("scale_percent", res)

        with self.assertRaises(ValueError):
            ComputerExt.set_screen_scale(133)
        with self.assertRaises(ValueError):
            ComputerExt.set_screen_resolution(320, 240)
        with self.assertRaises(FileNotFoundError):
            ComputerExt.play_sound("/nonexistent_audio_file_12345.wav")


if __name__ == "__main__":
    unittest.main()
