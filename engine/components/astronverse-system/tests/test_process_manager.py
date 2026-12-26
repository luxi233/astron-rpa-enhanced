"""进程管理指令集单元测试。"""

from __future__ import annotations

import os
import subprocess
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

SYS_SRC = Path(__file__).resolve().parents[1] / "src"
if SYS_SRC.exists() and str(SYS_SRC) not in sys.path:
    sys.path.insert(0, str(SYS_SRC))

try:
    from astronverse.actionlib.atomic import atomicMg as _atomic_mg  # noqa: F401
except Exception:
    actionlib_mod = types.ModuleType("astronverse.actionlib")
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

from astronverse.system.process_manager import ProcessManager, _match_process_name  # noqa: E402


class TestProcessManager(unittest.TestCase):
    def test_list_processes_filter_and_limit(self):
        fake_procs = [
            {"pid": 100, "ppid": 1, "name": "chrome.exe", "status": "running", "username": "u", "memory_mb": 120.5, "cmdline": "chrome --new"},
            {"pid": 101, "ppid": 100, "name": "chrome.exe", "status": "running", "username": "u", "memory_mb": 45.0, "cmdline": "chrome --renderer"},
            {"pid": 200, "ppid": 1, "name": "notepad.exe", "status": "running", "username": "u", "memory_mb": 8.2, "cmdline": "notepad"},
        ]
        with patch("astronverse.system.process_manager._list_processes_raw", return_value=fake_procs):
            all_procs = ProcessManager.list_processes()
            self.assertEqual(len(all_procs), 3)

            filtered = ProcessManager.list_processes(name_contains="chrome")
            self.assertEqual([p["pid"] for p in filtered], [100, 101])

            limited = ProcessManager.list_processes(limit=2)
            self.assertEqual(len(limited), 2)

    def test_kill_by_pid_real_child_process(self):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        try:
            res = ProcessManager.kill_by_pid(child.pid, force=True, timeout=3.0)
            self.assertEqual(res["pid"], child.pid)
            self.assertTrue(res["killed"])
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=2.0)

    def test_kill_by_name_matching_and_skip_self(self):
        self.assertTrue(_match_process_name("notepad.exe", "notepad", exact_match=True))
        self.assertTrue(_match_process_name("Chrome Helper", "chrome", exact_match=False))
        self.assertFalse(_match_process_name("python3", "java", exact_match=True))

        my_pid = os.getpid()
        fake_procs = [
            {"pid": my_pid, "ppid": 1, "name": "worker.exe", "status": "running", "username": "u", "memory_mb": 10.0, "cmdline": "worker"},
            {"pid": 9001, "ppid": 1, "name": "worker.exe", "status": "running", "username": "u", "memory_mb": 10.0, "cmdline": "worker"},
            {"pid": 9002, "ppid": 1, "name": "other.exe", "status": "running", "username": "u", "memory_mb": 10.0, "cmdline": "other"},
        ]
        with patch("astronverse.system.process_manager._list_processes_raw", return_value=fake_procs), patch(
            "astronverse.system.process_manager._terminate_single_pid", return_value=(True, "已终止")
        ) as mock_term:
            res = ProcessManager.kill_by_name("worker", exact_match=True)
            self.assertEqual(res["matched_pids"], [9001])
            self.assertEqual(res["killed_pids"], [9001])
            self.assertEqual(res["killed_count"], 1)
            mock_term.assert_called_once()

        with self.assertRaises(ValueError):
            ProcessManager.kill_by_name("")
        with self.assertRaises(ValueError):
            ProcessManager.kill_by_pid(0)


if __name__ == "__main__":
    unittest.main()
