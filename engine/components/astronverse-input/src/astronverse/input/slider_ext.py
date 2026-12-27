"""登录扩展操作：滑块拖动（拟人化轨迹）.

Clean-room human-like slider drag implementation supporting ease_out,
cubic Bezier, overshoot-and-settle, and linear trajectories with micro-jitter.
"""

from __future__ import annotations

import math
import random
import time
from typing import Any, Dict, List, Optional, Tuple

from astronverse.actionlib.atomic import atomicMg


def generate_slider_track(
    start_x: float,
    start_y: float,
    distance_x: float,
    distance_y: float = 0.0,
    duration_ms: int = 600,
    track_mode: str = "ease_out",
    jitter_y: float = 2.0,
    overshoot_px: float = 8.0,
    seed: Optional[int] = None,
) -> List[Tuple[int, int, float]]:
    """Generate human-like (x, y, step_delay_sec) trajectory points."""
    rng = random.Random(seed)
    total_ms = max(60, int(duration_ms))
    steps = max(12, min(80, int(abs(distance_x) / 6) + 12))
    mode = str(track_mode or "ease_out").strip().lower()

    points: List[Tuple[int, int, float]] = []
    base_dt = (total_ms / 1000.0) / steps

    if mode == "overshoot" and abs(distance_x) >= 15:
        sign = 1.0 if distance_x >= 0 else -1.0
        peak_x = distance_x + sign * abs(float(overshoot_px))
        forward_steps = max(8, int(steps * 0.78))
        back_steps = max(4, steps - forward_steps)
        for i in range(1, forward_steps + 1):
            t = i / forward_steps
            ease = 1.0 - (1.0 - t) ** 3
            x = start_x + peak_x * ease
            y = start_y + distance_y * ease + (rng.uniform(-jitter_y, jitter_y) if jitter_y > 0 else 0.0)
            points.append((int(round(x)), int(round(y)), base_dt * rng.uniform(0.75, 1.25)))
        for i in range(1, back_steps + 1):
            t = i / back_steps
            ease = 1.0 - (1.0 - t) ** 2
            x = start_x + peak_x + (distance_x - peak_x) * ease
            y = start_y + distance_y + (rng.uniform(-jitter_y * 0.5, jitter_y * 0.5) if jitter_y > 0 else 0.0)
            points.append((int(round(x)), int(round(y)), base_dt * rng.uniform(0.9, 1.4)))
    elif mode == "bezier":
        p0 = (start_x, start_y)
        p3 = (start_x + distance_x, start_y + distance_y)
        p1 = (start_x + distance_x * 0.25, start_y + distance_y * 0.2 + rng.uniform(-jitter_y * 2, jitter_y * 2))
        p2 = (start_x + distance_x * 0.80, start_y + distance_y * 0.8 + rng.uniform(-jitter_y * 2, jitter_y * 2))
        for i in range(1, steps + 1):
            t = i / steps
            # Ease-in-out timing
            u = 0.5 - 0.5 * math.cos(math.pi * t)
            om = 1.0 - u
            x = om**3 * p0[0] + 3 * om**2 * u * p1[0] + 3 * om * u**2 * p2[0] + u**3 * p3[0]
            y = om**3 * p0[1] + 3 * om**2 * u * p1[1] + 3 * om * u**2 * p2[1] + u**3 * p3[1]
            points.append((int(round(x)), int(round(y)), base_dt * rng.uniform(0.8, 1.2)))
    elif mode == "linear":
        for i in range(1, steps + 1):
            t = i / steps
            x = start_x + distance_x * t
            y = start_y + distance_y * t
            points.append((int(round(x)), int(round(y)), base_dt))
    else:
        # Default: ease_out (fast acceleration then gradual human deceleration)
        for i in range(1, steps + 1):
            t = i / steps
            ease = 1.0 - (1.0 - t) ** 3
            x = start_x + distance_x * ease
            y_jit = rng.uniform(-jitter_y, jitter_y) if (jitter_y > 0 and i < steps) else 0.0
            y = start_y + distance_y * ease + y_jit
            points.append((int(round(x)), int(round(y)), base_dt * rng.uniform(0.75, 1.25)))

    # Guarantee exact final landing coordinates
    end_x = int(round(start_x + distance_x))
    end_y = int(round(start_y + distance_y))
    if not points or points[-1][0] != end_x or points[-1][1] != end_y:
        points.append((end_x, end_y, base_dt))
    return points


class SliderExt:
    """登录扩展操作：滑块拖动."""

    @staticmethod
    @atomicMg.atomic(
        "SliderExt",
        inputList=[],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def slider_drag(
        start_x: int,
        start_y: int,
        distance_x: int,
        distance_y: int = 0,
        duration_ms: int = 600,
        track_mode: str = "ease_out",
        jitter_y: float = 2.0,
        overshoot_px: float = 8.0,
        hold_before_release_ms: int = 120,
        _mouse_driver: Optional[Any] = None,
    ) -> Dict[str, Any]:
        track = generate_slider_track(
            start_x=float(start_x),
            start_y=float(start_y),
            distance_x=float(distance_x),
            distance_y=float(distance_y),
            duration_ms=int(duration_ms),
            track_mode=track_mode,
            jitter_y=float(jitter_y),
            overshoot_px=float(overshoot_px),
        )

        if _mouse_driver is not None:
            _mouse_driver.move_to(int(start_x), int(start_y))
            _mouse_driver.mouse_down(int(start_x), int(start_y))
            for x, y, dt in track:
                _mouse_driver.move_to(x, y)
            _mouse_driver.mouse_up(track[-1][0], track[-1][1])
        else:
            try:
                import pyautogui  # type: ignore

                pyautogui.moveTo(int(start_x), int(start_y))
                pyautogui.mouseDown(button="left")
                for x, y, dt in track:
                    pyautogui.moveTo(x, y, _pause=False)
                    if dt > 0:
                        time.sleep(dt)
                if hold_before_release_ms > 0:
                    time.sleep(hold_before_release_ms / 1000.0)
                pyautogui.mouseUp(button="left")
            except ImportError as exc:
                raise RuntimeError(
                    "pyautogui is required to execute live slider drag on desktop."
                ) from exc

        return {
            "start": [int(start_x), int(start_y)],
            "end": [track[-1][0], track[-1][1]],
            "distance_x": int(distance_x),
            "distance_y": int(distance_y),
            "track_mode": track_mode,
            "steps": len(track),
            "duration_ms": int(duration_ms),
            "track": [[x, y] for x, y, _ in track],
        }
