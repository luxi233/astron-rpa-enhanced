"""Computer-Vision anchor template matching with relative offset targeting for Citrix/RDP/VDI remote desktops."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from astronverse.actionlib.atomic import atomicMg


def _match_template_all(
    screenshot_path: str,
    template_path: str,
    min_confidence: float = 0.8,
    max_results: int = 20,
) -> list[dict[str, Any]]:
    src = Path(screenshot_path).expanduser().resolve()
    tpl = Path(template_path).expanduser().resolve()
    if not src.is_file():
        raise FileNotFoundError(f"Screenshot not found: {src}")
    if not tpl.is_file():
        raise FileNotFoundError(f"Template image not found: {tpl}")

    thresh = max(0.1, min(float(min_confidence), 1.0))
    cap = max(1, min(int(max_results), 200))

    try:
        import cv2
        import numpy as np

        img = cv2.imread(str(src), cv2.IMREAD_COLOR)
        tmpl = cv2.imread(str(tpl), cv2.IMREAD_COLOR)
        if img is None or tmpl is None:
            raise ValueError("Unable to decode image or template with OpenCV.")
        th, tw = tmpl.shape[:2]
        ih, iw = img.shape[:2]
        if tw > iw or th > ih:
            return []
        res = cv2.matchTemplate(img, tmpl, cv2.TM_CCOEFF_NORMED)
        ys, xs = np.where(res >= thresh)
        raw_hits = sorted(
            [(float(res[y, x]), int(x), int(y)) for y, x in zip(ys, xs)],
            key=lambda item: -item[0],
        )
        # Non-Maximum Suppression to avoid duplicate overlapping pixels around the same anchor
        picked: list[dict[str, Any]] = []
        for score, x, y in raw_hits:
            if any(abs(x - p["x"]) < max(4, tw // 2) and abs(y - p["y"]) < max(4, th // 2) for p in picked):
                continue
            picked.append(
                {
                    "x": x,
                    "y": y,
                    "width": int(tw),
                    "height": int(th),
                    "center_x": int(x + tw // 2),
                    "center_y": int(y + th // 2),
                    "confidence": round(score, 4),
                }
            )
            if len(picked) >= cap:
                break
        return picked
    except ImportError:
        # Pure-Pillow fallback using exact/mean-abs-diff sliding window for small templates
        from PIL import Image

        with Image.open(src) as s_im, Image.open(tpl) as t_im:
            s_rgb = s_im.convert("RGB")
            t_rgb = t_im.convert("RGB")
            sw, sh = s_rgb.size
            tw, th = t_rgb.size
            if tw > sw or th > sh:
                return []
            sp = s_rgb.load()
            tp = t_rgb.load()
            picked = []
            max_diff = (1.0 - thresh) * 255.0 * 3.0
            for y in range(sh - th + 1):
                for x in range(sw - tw + 1):
                    # Quick corner check
                    c_diff = sum(abs(sp[x, y][c] - tp[0, 0][c]) for c in range(3))
                    if c_diff > max_diff * 2:
                        continue
                    total_err = 0.0
                    for dy in range(th):
                        for dx in range(tw):
                            total_err += sum(abs(sp[x + dx, y + dy][c] - tp[dx, dy][c]) for c in range(3))
                    avg_err = total_err / float(tw * th * 3 * 255)
                    conf = round(max(0.0, 1.0 - avg_err), 4)
                    if conf >= thresh:
                        if not any(abs(x - p["x"]) < max(4, tw // 2) and abs(y - p["y"]) < max(4, th // 2) for p in picked):
                            picked.append(
                                {
                                    "x": x,
                                    "y": y,
                                    "width": tw,
                                    "height": th,
                                    "center_x": x + tw // 2,
                                    "center_y": y + th // 2,
                                    "confidence": conf,
                                }
                            )
                            if len(picked) >= cap:
                                return picked
            return picked


class CvAnchorExt:
    """CV anchor-relative coordinate locators designed for Citrix/RDP/VDI remote desktops."""

    @staticmethod
    @atomicMg.atomic(
        "CvAnchorExt",
        inputList=[
            atomicMg.param("screenshot_path", types="Str"),
            atomicMg.param("template_path", types="Str"),
            atomicMg.param("offset_x", types="Int", required=False),
            atomicMg.param("offset_y", types="Int", required=False),
            atomicMg.param("min_confidence", types="Float", required=False),
        ],
        outputList=[atomicMg.param("anchor_target", types="Dict")],
    )
    def locate_anchor_with_offset(
        screenshot_path: str,
        template_path: str,
        offset_x: int = 0,
        offset_y: int = 0,
        min_confidence: float = 0.8,
    ) -> dict[str, Any]:
        """Locate a visual anchor image on screen and compute the target click point with (offset_x, offset_y)."""
        hits = _match_template_all(
            screenshot_path=screenshot_path,
            template_path=template_path,
            min_confidence=min_confidence,
            max_results=1,
        )
        if not hits:
            return {"found": False, "anchor": None, "target_point": None}
        best = hits[0]
        return {
            "found": True,
            "anchor": best,
            "target_point": {
                "x": int(best["center_x"]) + int(offset_x),
                "y": int(best["center_y"]) + int(offset_y),
            },
        }

    @staticmethod
    @atomicMg.atomic(
        "CvAnchorExt",
        inputList=[
            atomicMg.param("screenshot_path", types="Str"),
            atomicMg.param("template_path", types="Str"),
            atomicMg.param("min_confidence", types="Float", required=False),
            atomicMg.param("max_results", types="Int", required=False),
        ],
        outputList=[atomicMg.param("anchors", types="Dict")],
    )
    def find_all_template_anchors(
        screenshot_path: str,
        template_path: str,
        min_confidence: float = 0.8,
        max_results: int = 20,
    ) -> dict[str, Any]:
        """Find all non-overlapping occurrences of a visual anchor template using NMS filtering."""
        hits = _match_template_all(
            screenshot_path=screenshot_path,
            template_path=template_path,
            min_confidence=min_confidence,
            max_results=max_results,
        )
        return {"count": len(hits), "matches": hits}
