"""进程管理指令集（获取所有的进程、根据名称杀进程、根据PID杀进程）。

包含 3 条原子指令：
1. ProcessManager.list_processes — 获取所有的进程
2. ProcessManager.kill_by_name   — 根据名称杀进程
3. ProcessManager.kill_by_pid    — 根据PID杀进程
"""

from __future__ import annotations

import csv
import io
import os
import platform
import signal
import subprocess
import time
from typing import Any

from astronverse.actionlib.atomic import atomicMg

try:
    import psutil  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    psutil = None


def _list_processes_raw() -> list[dict[str, Any]]:
    """跨平台枚举当前系统进程列表（优先 psutil，无 psutil 时自动回退原生系统命令）。"""
    if psutil is not None:
        out: list[dict[str, Any]] = []
        for proc in psutil.process_iter(attrs=["pid", "ppid", "name", "status", "username", "memory_info", "cmdline"]):
            try:
                info = proc.info
                mem = info.get("memory_info")
                mem_mb = round(mem.rss / (1024 * 1024), 2) if mem else 0.0
                cmd = info.get("cmdline") or []
                out.append(
                    {
                        "pid": int(info.get("pid") or 0),
                        "ppid": int(info.get("ppid") or 0),
                        "name": str(info.get("name") or ""),
                        "status": str(info.get("status") or ""),
                        "username": str(info.get("username") or ""),
                        "memory_mb": mem_mb,
                        "cmdline": " ".join(str(x) for x in cmd) if isinstance(cmd, list) else str(cmd),
                    }
                )
            except Exception:
                continue
        return out

    sys_name = platform.system()
    if sys_name == "Windows":
        cp = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            check=True,
        )
        out = []
        for row in csv.reader(io.StringIO(cp.stdout)):
            if len(row) < 2:
                continue
            try:
                pid = int(row[1].strip())
            except ValueError:
                continue
            out.append(
                {
                    "pid": pid,
                    "ppid": 0,
                    "name": row[0].strip(),
                    "status": "running",
                    "username": "",
                    "memory_mb": 0.0,
                    "cmdline": row[0].strip(),
                }
            )
        return out

    # macOS / Linux fallback via `ps`
    cp = subprocess.run(
        ["ps", "-eo", "pid=,ppid=,user=,rss=,comm=,args="],
        capture_output=True,
        text=True,
        check=True,
    )
    out = []
    for line in cp.stdout.splitlines():
        s = line.strip()
        if not s:
            continue
        parts = s.split(None, 5)
        if len(parts) < 5:
            continue
        try:
            pid = int(parts[0])
            ppid = int(parts[1])
            rss_kb = int(parts[3])
        except ValueError:
            continue
        comm = os.path.basename(parts[4])
        args = parts[5] if len(parts) > 5 else parts[4]
        out.append(
            {
                "pid": pid,
                "ppid": ppid,
                "name": comm,
                "status": "running",
                "username": parts[2],
                "memory_mb": round(rss_kb / 1024.0, 2),
                "cmdline": args,
            }
        )
    return out


def _is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if psutil is not None:
        try:
            p = psutil.Process(pid)
            return p.is_running() and p.status() != psutil.STATUS_ZOMBIE
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _terminate_single_pid(pid: int, force: bool = True, kill_children: bool = False, timeout: float = 5.0) -> tuple[bool, str]:
    if pid <= 0:
        return False, f"无效的 PID: {pid}"

    if psutil is not None:
        try:
            proc = psutil.Process(pid)
        except Exception:
            return False, f"进程不存在: PID={pid}"

        targets = []
        if kill_children:
            try:
                targets.extend(proc.children(recursive=True))
            except Exception:
                pass
        targets.append(proc)

        for t in targets:
            try:
                if force:
                    t.kill()
                else:
                    t.terminate()
            except Exception:
                pass

        _, alive = psutil.wait_procs(targets, timeout=max(0.1, float(timeout or 5.0)))
        if alive and not force:
            for t in alive:
                try:
                    t.kill()
                except Exception:
                    pass
            _, alive = psutil.wait_procs(alive, timeout=1.0)
        return (len(alive) == 0), ("已终止" if not alive else f"仍有进程未退出: {[p.pid for p in alive]}")

    sys_name = platform.system()
    if sys_name == "Windows":
        cmd = ["taskkill", "/PID", str(pid)]
        if force:
            cmd.append("/F")
        if kill_children:
            cmd.append("/T")
        cp = subprocess.run(cmd, capture_output=True, text=True)
        ok = cp.returncode == 0
        return ok, (cp.stdout.strip() or cp.stderr.strip() or ("已终止" if ok else "终止失败"))

    # POSIX fallback
    sig = signal.SIGKILL if force else signal.SIGTERM
    try:
        os.kill(pid, sig)
    except ProcessLookupError:
        return False, f"进程不存在: PID={pid}"
    except PermissionError as exc:
        return False, f"无权限终止 PID={pid}: {exc}"

    deadline = time.time() + max(0.1, float(timeout or 5.0))
    while time.time() < deadline:
        try:
            waited_pid, _ = os.waitpid(pid, os.WNOHANG)
            if waited_pid == pid:
                return True, "已终止"
        except ChildProcessError:
            pass
        if not _is_pid_alive(pid):
            return True, "已终止"
        time.sleep(0.05)
    return (not _is_pid_alive(pid)), ("已终止" if not _is_pid_alive(pid) else "等待进程退出超时")


def _match_process_name(actual_name: str, target_name: str, exact_match: bool = True, case_sensitive: bool = False) -> bool:
    a = str(actual_name or "").strip()
    t = str(target_name or "").strip()
    if not case_sensitive:
        a = a.lower()
        t = t.lower()
    if exact_match:
        if a == t:
            return True
        # 兼容 Windows 下传入 notepad 匹配 notepad.exe
        if a.endswith(".exe") and a[:-4] == t:
            return True
        if t.endswith(".exe") and a == t[:-4]:
            return True
        return False
    return t in a


class ProcessManager:
    """进程管理原子指令集。"""

    @staticmethod
    @atomicMg.atomic(
        "ProcessManager",
        inputList=[
            atomicMg.param("name_contains", types="Str", required=False),
            atomicMg.param("limit", types="Int", required=False),
        ],
        outputList=[atomicMg.param("processes", types="List")],
    )
    def list_processes(
        name_contains: str = "",
        limit: int = 0,
    ) -> list[dict[str, Any]]:
        """获取当前操作系统所有运行中的进程列表（支持按名称关键字过滤与数量限制）。"""
        procs = _list_processes_raw()
        kw = str(name_contains or "").strip().lower()
        if kw:
            procs = [p for p in procs if kw in str(p.get("name", "")).lower() or kw in str(p.get("cmdline", "")).lower()]
        cap = int(limit or 0)
        if cap > 0:
            procs = procs[:cap]
        return procs

    @staticmethod
    @atomicMg.atomic(
        "ProcessManager",
        inputList=[
            atomicMg.param("process_name", types="Str"),
            atomicMg.param("exact_match", types="Bool", required=False),
            atomicMg.param("case_sensitive", types="Bool", required=False),
            atomicMg.param("force", types="Bool", required=False),
            atomicMg.param("kill_children", types="Bool", required=False),
            atomicMg.param("include_self", types="Bool", required=False),
            atomicMg.param("timeout", types="Float", required=False),
        ],
        outputList=[atomicMg.param("kill_result", types="Dict")],
    )
    def kill_by_name(
        process_name: str,
        exact_match: bool = True,
        case_sensitive: bool = False,
        force: bool = True,
        kill_children: bool = False,
        include_self: bool = False,
        timeout: float = 5.0,
    ) -> dict[str, Any]:
        """根据进程名称结束所有匹配的进程（默认跳过当前 RPA 自身进程以防误杀）。"""
        target = str(process_name or "").strip()
        if not target:
            raise ValueError("process_name 不能为空")

        my_pid = os.getpid()
        procs = _list_processes_raw()
        matched_pids: list[int] = []
        for p in procs:
            pid = int(p.get("pid") or 0)
            if pid <= 0:
                continue
            if not include_self and pid == my_pid:
                continue
            if _match_process_name(str(p.get("name") or ""), target, exact_match=exact_match, case_sensitive=case_sensitive):
                matched_pids.append(pid)

        killed_pids: list[int] = []
        failed_pids: list[dict[str, Any]] = []
        for pid in matched_pids:
            ok, msg = _terminate_single_pid(pid, force=force, kill_children=kill_children, timeout=timeout)
            if ok:
                killed_pids.append(pid)
            else:
                failed_pids.append({"pid": pid, "reason": msg})

        return {
            "process_name": target,
            "matched_pids": matched_pids,
            "killed_pids": killed_pids,
            "failed_pids": failed_pids,
            "killed_count": len(killed_pids),
        }

    @staticmethod
    @atomicMg.atomic(
        "ProcessManager",
        inputList=[
            atomicMg.param("pid", types="Int"),
            atomicMg.param("force", types="Bool", required=False),
            atomicMg.param("kill_children", types="Bool", required=False),
            atomicMg.param("timeout", types="Float", required=False),
        ],
        outputList=[atomicMg.param("kill_result", types="Dict")],
    )
    def kill_by_pid(
        pid: int,
        force: bool = True,
        kill_children: bool = False,
        timeout: float = 5.0,
    ) -> dict[str, Any]:
        """根据进程 PID 结束指定进程。"""
        pid_int = int(pid)
        if pid_int <= 0:
            raise ValueError(f"pid 必须为正整数，当前值: {pid}")
        ok, msg = _terminate_single_pid(pid_int, force=force, kill_children=kill_children, timeout=timeout)
        return {
            "pid": pid_int,
            "killed": ok,
            "message": msg,
        }
