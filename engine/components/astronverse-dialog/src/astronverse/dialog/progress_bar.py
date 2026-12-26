"""非阻塞桌面进度条指令集（支持 Tkinter 置顶浮窗 + 无界面自动降级）。

包含 4 条原子指令：
1. ProgressBar.init_progress   — 初始化进度条
2. ProgressBar.update_progress — 更新进度条进度
3. ProgressBar.set_description — 设置任务描述
4. ProgressBar.get_progress    — 获取当前进度
"""

from __future__ import annotations

import os
import queue
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta
from astronverse.actionlib.atomic import atomicMg


def _can_launch_tk_window() -> bool:
    """检测当前进程是否具备安全启动 Tkinter 浮窗的桌面环境。"""
    if os.environ.get("ASTRON_HEADLESS", "").strip().lower() in ("1", "true", "yes"):
        return False
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        return False
    # macOS 限制 Tk GUI 必须在主线程运行，后台线程创建 Tk 会直接触发 abort
    if sys.platform == "darwin" and threading.current_thread() is not threading.main_thread():
        return False
    return True


class _TkProgressWindow:
    """独立后台线程运行的非阻塞置顶进度浮窗（Windows/Linux 桌面环境）。"""

    def __init__(self, title: str, description: str, percent: float, position: str = "bottom_right"):
        self._q: queue.Queue[tuple[str, dict[str, Any]]] = queue.Queue()
        self._closed = False
        self._thread = threading.Thread(
            target=self._run,
            args=(title, description, percent, position),
            daemon=True,
            name="astron-progress-bar",
        )
        self._thread.start()

    def _run(self, title: str, description: str, percent: float, position: str) -> None:
        try:
            import tkinter as tk
            from tkinter import ttk

            root = tk.Tk()
            root.title(title)
            root.attributes("-topmost", True)
            root.resizable(False, False)

            width, height = 360, 108
            sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
            margin_x, margin_y = 24, 60
            pos_map = {
                "bottom_right": (max(0, sw - width - margin_x), max(0, sh - height - margin_y)),
                "top_right": (max(0, sw - width - margin_x), margin_y),
                "top_left": (margin_x, margin_y),
                "bottom_left": (margin_x, max(0, sh - height - margin_y)),
                "center": (max(0, (sw - width) // 2), max(0, (sh - height) // 2)),
            }
            px, py = pos_map.get(position, pos_map["bottom_right"])
            root.geometry(f"{width}x{height}+{px}+{py}")

            frame = ttk.Frame(root, padding=12)
            frame.pack(fill=tk.BOTH, expand=True)

            desc_var = tk.StringVar(value=description or "正在执行...")
            pct_var = tk.StringVar(value=f"{percent:.1f}%")

            top_row = ttk.Frame(frame)
            top_row.pack(fill=tk.X, pady=(0, 8))
            ttk.Label(top_row, textvariable=desc_var, anchor="w").pack(side=tk.LEFT, fill=tk.X, expand=True)
            ttk.Label(top_row, textvariable=pct_var, anchor="e", width=8).pack(side=tk.RIGHT)

            bar = ttk.Progressbar(frame, orient=tk.HORIZONTAL, length=330, mode="determinate", maximum=100.0)
            bar["value"] = max(0.0, min(100.0, percent))
            bar.pack(fill=tk.X)

            def _poll():
                try:
                    while True:
                        cmd, payload = self._q.get_nowait()
                        if cmd == "update":
                            if "title" in payload and payload["title"]:
                                root.title(str(payload["title"]))
                            if "description" in payload:
                                desc_var.set(str(payload["description"]))
                            if "percent" in payload:
                                p = max(0.0, min(100.0, float(payload["percent"])))
                                bar["value"] = p
                                pct_var.set(f"{p:.1f}%")
                        elif cmd == "close":
                            self._closed = True
                            root.destroy()
                            return
                except queue.Empty:
                    pass
                if not self._closed:
                    root.after(80, _poll)

            root.protocol("WM_DELETE_WINDOW", lambda: self.close())
            root.after(80, _poll)
            root.mainloop()
        except Exception:
            self._closed = True

    def push_update(self, *, title: str | None = None, description: str | None = None, percent: float | None = None):
        if self._closed:
            return
        payload: dict[str, Any] = {}
        if title is not None:
            payload["title"] = title
        if description is not None:
            payload["description"] = description
        if percent is not None:
            payload["percent"] = percent
        self._q.put(("update", payload))

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._q.put(("close", {}))


@dataclass
class _ProgressRecord:
    progress_id: str
    title: str
    total: float
    current: float
    description: str
    position: str
    auto_close: bool
    started_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    closed: bool = False
    window: _TkProgressWindow | None = field(default=None, repr=False)

    @property
    def percent(self) -> float:
        if self.total <= 0:
            return 100.0 if self.current > 0 else 0.0
        pct = (self.current / self.total) * 100.0
        return round(max(0.0, min(100.0, pct)), 2)

    def snapshot(self) -> dict[str, Any]:
        now = time.time()
        elapsed = max(0.0, round(now - self.started_at, 2))
        pct = self.percent
        eta: float | None = None
        if 0.0 < pct < 100.0 and elapsed > 0:
            eta = round(elapsed * (100.0 - pct) / pct, 2)
        elif pct >= 100.0:
            eta = 0.0
        return {
            "progress_id": self.progress_id,
            "title": self.title,
            "current": round(self.current, 4) if isinstance(self.current, float) and not self.current.is_integer() else int(self.current),
            "total": round(self.total, 4) if isinstance(self.total, float) and not self.total.is_integer() else int(self.total),
            "percent": pct,
            "description": self.description,
            "elapsed_seconds": elapsed,
            "eta_seconds": eta,
            "completed": pct >= 100.0,
            "closed": self.closed,
        }


_LOCK = threading.RLock()
_REGISTRY: dict[str, _ProgressRecord] = {}
_ACTIVE_ID: str | None = None


def _resolve_record(progress_obj: Any = None) -> _ProgressRecord:
    with _LOCK:
        pid = None
        if isinstance(progress_obj, dict):
            pid = progress_obj.get("progress_id")
        elif isinstance(progress_obj, str) and progress_obj.strip():
            pid = progress_obj.strip()
        elif progress_obj is None:
            pid = _ACTIVE_ID

        if not pid or pid not in _REGISTRY:
            raise ValueError("未找到有效的进度条实例，请先调用「初始化进度条」")
        return _REGISTRY[pid]


class ProgressBar:
    """桌面非阻塞进度条指令集。"""

    @staticmethod
    @atomicMg.atomic(
        "ProgressBar",
        inputList=[
            atomicMg.param("title", types="Str", required=False),
            atomicMg.param("total", types="Float", required=False),
            atomicMg.param("initial_value", types="Float", required=False),
            atomicMg.param("description", types="Str", required=False),
            atomicMg.param(
                "position",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.SELECT.value,
                    params={
                        "filters": [
                            {"label": "右下角 (bottom_right)", "value": "bottom_right"},
                            {"label": "右上角 (top_right)", "value": "top_right"},
                            {"label": "左上角 (top_left)", "value": "top_left"},
                            {"label": "左下角 (bottom_left)", "value": "bottom_left"},
                            {"label": "屏幕居中 (center)", "value": "center"},
                        ]
                    },
                ),
                required=False,
            ),
            atomicMg.param("auto_close", types="Bool", required=False),
            atomicMg.param("show_window", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("progress_obj", types="Dict")],
    )
    def init_progress(
        title: str = "任务进度",
        total: float = 100,
        initial_value: float = 0,
        description: str = "",
        position: str = "bottom_right",
        auto_close: bool = True,
        show_window: bool = True,
    ) -> dict[str, Any]:
        """初始化进度条并设为当前活动进度条（支持非阻塞桌面浮窗与无界面自动降级）。"""
        global _ACTIVE_ID
        total_val = float(total)
        if total_val <= 0:
            raise ValueError("total 必须大于 0")
        cur_val = max(0.0, min(total_val, float(initial_value)))
        pid = f"pb_{uuid.uuid4().hex[:12]}"
        title_str = str(title or "任务进度")
        desc_str = str(description or "")

        rec = _ProgressRecord(
            progress_id=pid,
            title=title_str,
            total=total_val,
            current=cur_val,
            description=desc_str,
            position=str(position or "bottom_right"),
            auto_close=bool(auto_close),
        )

        # 仅在桌面 GUI 可用且非 macOS 后台线程时启动浮窗
        if show_window and _can_launch_tk_window() and sys.platform != "darwin":
            rec.window = _TkProgressWindow(
                title=title_str,
                description=desc_str,
                percent=rec.percent,
                position=rec.position,
            )

        with _LOCK:
            _REGISTRY[pid] = rec
            _ACTIVE_ID = pid
            return rec.snapshot()

    @staticmethod
    @atomicMg.atomic(
        "ProgressBar",
        inputList=[
            atomicMg.param("progress_obj", types="Dict", required=False),
            atomicMg.param("value", types="Float", required=False),
            atomicMg.param(
                "mode",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.SELECT.value,
                    params={
                        "filters": [
                            {"label": "递增步数 (increment)", "value": "increment"},
                            {"label": "设为指定值 (set)", "value": "set"},
                            {"label": "按百分比设置 (percent)", "value": "percent"},
                        ]
                    },
                ),
                required=False,
            ),
            atomicMg.param("description", types="Str", required=False),
            atomicMg.param("auto_close", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("progress_state", types="Dict")],
    )
    def update_progress(
        progress_obj: Any = None,
        value: float = 1,
        mode: str = "increment",
        description: str = "",
        auto_close: bool | None = None,
    ) -> dict[str, Any]:
        """更新进度条进度（支持递增步数、直接设值或按百分比设置，达 100% 时可自动关闭）。"""
        with _LOCK:
            rec = _resolve_record(progress_obj)
            mode_clean = str(mode or "increment").strip().lower()
            val = float(value)

            if mode_clean == "increment":
                rec.current = max(0.0, min(rec.total, rec.current + val))
            elif mode_clean == "set":
                rec.current = max(0.0, min(rec.total, val))
            elif mode_clean == "percent":
                clamped_pct = max(0.0, min(100.0, val))
                rec.current = rec.total * (clamped_pct / 100.0)
            else:
                raise ValueError(f"不支持的更新模式: {mode}（可选 increment / set / percent）")

            if description:
                rec.description = str(description)
            rec.updated_at = time.time()

            if rec.window is not None:
                rec.window.push_update(description=rec.description, percent=rec.percent)

            should_close = rec.auto_close if auto_close is None else bool(auto_close)
            if should_close and rec.percent >= 100.0 and not rec.closed:
                rec.closed = True
                if rec.window is not None:
                    rec.window.close()

            return rec.snapshot()

    @staticmethod
    @atomicMg.atomic(
        "ProgressBar",
        inputList=[
            atomicMg.param("description", types="Str"),
            atomicMg.param("progress_obj", types="Dict", required=False),
            atomicMg.param("title", types="Str", required=False),
        ],
        outputList=[atomicMg.param("progress_state", types="Dict")],
    )
    def set_description(
        description: str,
        progress_obj: Any = None,
        title: str = "",
    ) -> dict[str, Any]:
        """设置进度条当前显示的阶段任务描述（可选同步更新窗口标题）。"""
        with _LOCK:
            rec = _resolve_record(progress_obj)
            rec.description = str(description or "")
            if title:
                rec.title = str(title)
            rec.updated_at = time.time()
            if rec.window is not None:
                rec.window.push_update(title=rec.title, description=rec.description)
            return rec.snapshot()

    @staticmethod
    @atomicMg.atomic(
        "ProgressBar",
        inputList=[
            atomicMg.param("progress_obj", types="Dict", required=False),
        ],
        outputList=[atomicMg.param("progress_state", types="Dict")],
    )
    def get_progress(progress_obj: Any = None) -> dict[str, Any]:
        """获取进度条当前进度、百分比、描述、已耗时与预计剩余时间（ETA）。"""
        with _LOCK:
            rec = _resolve_record(progress_obj)
            return rec.snapshot()
