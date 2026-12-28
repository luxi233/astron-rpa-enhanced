"""2D human-like Bezier mouse motion (overshoot, easing, micro-jitter) and realistic keystroke cadence."""

from __future__ import annotations

import math
import random
import time
from collections.abc import Callable
from typing import Any

from astronverse.actionlib.atomic import atomicMg


def compute_2d_bezier_points(
    start_x: int,
    start_y: int,
    end_x: int,
    end_y: int,
    steps: int = 24,
    jitter_px: float = 1.5,
    overshoot: bool = True,
    seed: int | None = None,
) -> list[dict[str, Any]]:
    """Generate a realistic 2D cubic Bezier mouse trajectory with ease-in-out timing and optional micro-overshoot."""
    rng = random.Random(seed)
    n = max(6, min(int(steps), 120))
    dx = end_x - start_x
    dy = end_y - start_y
    dist = math.hypot(dx, dy)
    spread = max(12.0, min(dist * 0.28, 140.0))

    # Perpendicular vector for natural curved arc
    perp_x = -dy / dist if dist > 1e-6 else 0.0
    perp_y = dx / dist if dist > 1e-6 else 0.0
    side = rng.choice([-1.0, 1.0])

    c1x = start_x + dx * rng.uniform(0.22, 0.38) + perp_x * side * rng.uniform(0.3, 1.0) * spread
    c1y = start_y + dy * rng.uniform(0.22, 0.38) + perp_y * side * rng.uniform(0.3, 1.0) * spread
    c2x = start_x + dx * rng.uniform(0.62, 0.82) + perp_x * side * rng.uniform(-0.3, 0.6) * spread
    c2y = start_y + dy * rng.uniform(0.62, 0.82) + perp_y * side * rng.uniform(-0.3, 0.6) * spread

    # Target point (slightly overshot before pulling back if overshoot enabled and distance > 40px)
    tx, ty = float(end_x), float(end_y)
    do_over = bool(overshoot and dist > 40.0)
    if do_over:
        over_px = rng.uniform(4.0, min(14.0, dist * 0.05))
        tx = end_x + (dx / dist) * over_px
        ty = end_y + (dy / dist) * over_px

    points: list[dict[str, Any]] = []
    for i in range(n + 1):
        u = i / float(n)
        # Smoothstep ease-in-out
        t = u * u * (3.0 - 2.0 * u)
        mt = 1.0 - t
        px = (mt**3) * start_x + 3 * (mt**2) * t * c1x + 3 * mt * (t**2) * c2x + (t**3) * tx
        py = (mt**3) * start_y + 3 * (mt**2) * t * c1y + 3 * mt * (t**2) * c2y + (t**3) * ty
        if 0 < i < n and jitter_px > 0:
            px += rng.uniform(-jitter_px, jitter_px)
            py += rng.uniform(-jitter_px, jitter_px)
        delay_ms = round(rng.uniform(4.0, 14.0) * (1.35 if (u < 0.15 or u > 0.85) else 0.8), 2)
        points.append({"x": int(round(px)), "y": int(round(py)), "delay_ms": delay_ms})

    if do_over:
        # Smooth pullback to exact destination
        mid_x = int(round((tx + end_x) / 2.0))
        mid_y = int(round((ty + end_y) / 2.0))
        points.append({"x": mid_x, "y": mid_y, "delay_ms": round(rng.uniform(10.0, 22.0), 2)})
        points.append({"x": int(end_x), "y": int(end_y), "delay_ms": round(rng.uniform(8.0, 18.0), 2)})
    else:
        points[-1]["x"] = int(end_x)
        points[-1]["y"] = int(end_y)
    return points


class HumanMotionExt:
    """Anti-bot 2D human-like mouse movement and natural typing cadence atomics."""

    @staticmethod
    @atomicMg.atomic(
        "HumanMotionExt",
        inputList=[
            atomicMg.param("start_x", types="Int"),
            atomicMg.param("start_y", types="Int"),
            atomicMg.param("end_x", types="Int"),
            atomicMg.param("end_y", types="Int"),
            atomicMg.param("steps", types="Int", required=False),
            atomicMg.param("jitter_px", types="Float", required=False),
            atomicMg.param("overshoot", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("trajectory", types="List")],
    )
    def generate_bezier_trajectory(
        start_x: int,
        start_y: int,
        end_x: int,
        end_y: int,
        steps: int = 24,
        jitter_px: float = 1.5,
        overshoot: bool = True,
    ) -> list[dict[str, Any]]:
        """Generate a 2D cubic Bezier curve point list with ease-in-out timing and optional overshoot."""
        return compute_2d_bezier_points(
            start_x=start_x,
            start_y=start_y,
            end_x=end_x,
            end_y=end_y,
            steps=steps,
            jitter_px=jitter_px,
            overshoot=overshoot,
        )

    @staticmethod
    @atomicMg.atomic(
        "HumanMotionExt",
        inputList=[
            atomicMg.param("end_x", types="Int"),
            atomicMg.param("end_y", types="Int"),
            atomicMg.param("start_x", types="Int", required=False),
            atomicMg.param("start_y", types="Int", required=False),
            atomicMg.param("click_after", types="Bool", required=False),
            atomicMg.param("button", types="Str", required=False),
            atomicMg.param("steps", types="Int", required=False),
            atomicMg.param("dry_run", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("motion_result", types="Dict")],
    )
    def human_bezier_move_click(
        end_x: int,
        end_y: int,
        start_x: int = 0,
        start_y: int = 0,
        click_after: bool = True,
        button: str = "left",
        steps: int = 24,
        dry_run: bool = False,
        _move_fn: Callable[[int, int], None] | None = None,
        _click_fn: Callable[[int, int, str], None] | None = None,
        _sleep_fn: Callable[[float], None] | None = None,
    ) -> dict[str, Any]:
        """Move the mouse along a natural 2D Bezier trajectory and optionally click the target."""
        pts = compute_2d_bezier_points(start_x=start_x, start_y=start_y, end_x=end_x, end_y=end_y, steps=steps)
        if not dry_run:
            sleep_fn = _sleep_fn or time.sleep
            move_fn = _move_fn
            click_fn = _click_fn
            if move_fn is None:
                import pyautogui  # type: ignore[import-not-found]

                move_fn = lambda x, y: pyautogui.moveTo(x, y, _pause=False)
                click_fn = click_fn or (lambda x, y, btn: pyautogui.click(x=x, y=y, button=btn, _pause=False))
            for pt in pts:
                move_fn(pt["x"], pt["y"])
                sleep_fn(pt["delay_ms"] / 1000.0)
            if click_after and click_fn is not None:
                click_fn(int(end_x), int(end_y), str(button or "left"))

        return {
            "ok": True,
            "dry_run": bool(dry_run),
            "point_count": len(pts),
            "end": {"x": int(end_x), "y": int(end_y)},
            "clicked": bool(click_after),
            "total_ms": round(sum(p["delay_ms"] for p in pts), 2),
        }

    @staticmethod
    @atomicMg.atomic(
        "HumanMotionExt",
        inputList=[
            atomicMg.param("text", types="Str"),
            atomicMg.param("min_delay_ms", types="Int", required=False),
            atomicMg.param("max_delay_ms", types="Int", required=False),
            atomicMg.param("punctuation_pause_ms", types="Int", required=False),
            atomicMg.param("dry_run", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("type_result", types="Dict")],
    )
    def human_type_cadence(
        text: str,
        min_delay_ms: int = 45,
        max_delay_ms: int = 135,
        punctuation_pause_ms: int = 180,
        dry_run: bool = False,
        _type_char_fn: Callable[[str], None] | None = None,
        _sleep_fn: Callable[[float], None] | None = None,
    ) -> dict[str, Any]:
        """Type text character-by-character with randomized human cadence and natural punctuation pauses."""
        s = str(text or "")
        lo = max(5, int(min_delay_ms))
        hi = max(lo, int(max_delay_ms))
        p_pause = max(0, int(punctuation_pause_ms))
        rng = random.Random()
        schedule: list[dict[str, Any]] = []
        for ch in s:
            delay = rng.randint(lo, hi) + (p_pause if ch in ",.;:!?，。；：！？\n " else 0)
            schedule.append({"char": ch, "delay_ms": delay})

        if not dry_run:
            sleep_fn = _sleep_fn or time.sleep
            type_fn = _type_char_fn
            if type_fn is None:
                import pyautogui  # type: ignore[import-not-found]

                type_fn = lambda c: pyautogui.write(c, _pause=False)
            for item in schedule:
                type_fn(item["char"])
                sleep_fn(item["delay_ms"] / 1000.0)

        return {
            "ok": True,
            "dry_run": bool(dry_run),
            "char_count": len(s),
            "total_ms": sum(item["delay_ms"] for item in schedule),
        }
