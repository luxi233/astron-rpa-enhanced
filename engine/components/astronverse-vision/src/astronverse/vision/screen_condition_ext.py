"""Visual screen condition branching atomics (IF screen matches OCR text / template / non-black / region color)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from astronverse.actionlib import AtomicLevel
from astronverse.actionlib.atomic import atomicMg


def _crop_region(img: Any, region: list[int] | None) -> Any:
    if not region or len(region) != 4:
        return img
    x, y, w, h = (int(v) for v in region)
    return img.crop((max(0, x), max(0, y), max(x + 1, x + w), max(y + 1, y + h)))


class ScreenConditionExt:
    """Evaluate visual assertions on screenshots/images for RPA IF-branching decisions."""

    @staticmethod
    @atomicMg.atomic(
        "ScreenConditionExt",
        inputList=[
            atomicMg.param("image_path", types="Str"),
            atomicMg.param("condition_type", types="Str"),
            atomicMg.param("expected_text", types="Str", required=False),
            atomicMg.param("template_path", types="Str", required=False),
            atomicMg.param("threshold", types="Float", required=False, level=AtomicLevel.NORMAL),
            atomicMg.param("region", types="Any", required=False, level=AtomicLevel.ADVANCED),
        ],
        outputList=[atomicMg.param("condition_result", types="Dict")],
    )
    def check_screen_condition(
        image_path: str,
        condition_type: str = "non_black",
        expected_text: str = "",
        template_path: str = "",
        threshold: float = 0.85,
        region: list[int] | None = None,
    ) -> dict[str, Any]:
        """Check whether an image/screenshot satisfies a visual condition (non_black / brightness_above / contains_text / template_present)."""
        from PIL import Image

        src = Path(image_path).expanduser().resolve()
        if not src.is_file():
            raise FileNotFoundError(f"Image not found: {image_path}")

        ctype = str(condition_type or "non_black").strip().lower()
        with Image.open(src) as im:
            work = _crop_region(im.convert("RGB"), region)
            raw = work.tobytes()
            total_px = max(1, len(raw) // 3)

            if ctype == "non_black":
                non_black = sum(1 for i in range(0, len(raw), 3) if raw[i] > 12 or raw[i + 1] > 12 or raw[i + 2] > 12)
                ratio = round(non_black / total_px, 4)
                min_r = float(threshold if threshold <= 1.0 else threshold / 100.0)
                return {"matched": ratio >= min_r, "condition_type": ctype, "score": ratio, "threshold": min_r}

            if ctype == "brightness_above":
                avg_luma = sum((0.299 * raw[i] + 0.587 * raw[i + 1] + 0.114 * raw[i + 2]) for i in range(0, len(raw), 3)) / total_px
                norm = round(avg_luma / 255.0, 4)
                min_b = float(threshold if threshold <= 1.0 else threshold / 255.0)
                return {"matched": norm >= min_b, "condition_type": ctype, "score": norm, "threshold": min_b}

            if ctype == "contains_text":
                from astronverse.vision.native_ocr_ext import NativeSystemOcrExt

                ocr = NativeSystemOcrExt.recognize_image_native(image_path=str(src))
                text = str(ocr.get("text") or "")
                needle = str(expected_text or "").strip()
                matched = bool(needle and needle.lower() in text.lower())
                return {
                    "matched": matched,
                    "condition_type": ctype,
                    "expected_text": needle,
                    "recognized_text": text[:500],
                    "engine": ocr.get("engine"),
                }

            if ctype == "template_present":
                tpl_p = Path(template_path).expanduser().resolve()
                if not tpl_p.is_file():
                    raise FileNotFoundError(f"Template image not found: {template_path}")
                with Image.open(tpl_p) as tpl_im:
                    t_rgb = tpl_im.convert("RGB")
                    tw, th = t_rgb.size
                    sw, sh = work.size
                    if tw > sw or th > sh:
                        return {"matched": False, "condition_type": ctype, "score": 0.0, "detail": "template larger than target"}
                    # Stage 1: coarse grid scan; Stage 2: 1px local refinement around best coarse match
                    t_bytes = t_rgb.tobytes()
                    t_denom = float(len(t_bytes) * 255)
                    best = 0.0
                    best_xy = (0, 0)
                    step_x = max(1, (sw - tw) // 20) if (sw - tw) > 20 else 1
                    step_y = max(1, (sh - th) // 20) if (sh - th) > 20 else 1
                    for y in range(0, sh - th + 1, step_y):
                        for x in range(0, sw - tw + 1, step_x):
                            patch = work.crop((x, y, x + tw, y + th)).tobytes()
                            sim = 1.0 - (sum(abs(a - b) for a, b in zip(patch, t_bytes)) / t_denom)
                            if sim > best:
                                best = sim
                                best_xy = (x, y)
                    if best < 0.999 and (step_x > 1 or step_y > 1):
                        rx0, rx1 = max(0, best_xy[0] - step_x), min(sw - tw, best_xy[0] + step_x)
                        ry0, ry1 = max(0, best_xy[1] - step_y), min(sh - th, best_xy[1] + step_y)
                        for y in range(ry0, ry1 + 1):
                            for x in range(rx0, rx1 + 1):
                                patch = work.crop((x, y, x + tw, y + th)).tobytes()
                                sim = 1.0 - (sum(abs(a - b) for a, b in zip(patch, t_bytes)) / t_denom)
                                if sim > best:
                                    best = sim
                                    best_xy = (x, y)
                                    if best >= 0.999:
                                        break
                            if best >= 0.999:
                                break
                    score = round(best, 4)
                    return {
                        "matched": score >= float(threshold),
                        "condition_type": ctype,
                        "score": score,
                        "threshold": float(threshold),
                        "location": {"x": best_xy[0], "y": best_xy[1], "width": tw, "height": th},
                    }

        raise ValueError(f"Unsupported condition_type: {condition_type}")

    @staticmethod
    @atomicMg.atomic(
        "ScreenConditionExt",
        inputList=[
            atomicMg.param("image_path", types="Str"),
            atomicMg.param("target_rgb", types="Any"),
            atomicMg.param("region", types="Any", required=False),
            atomicMg.param("tolerance", types="Int", required=False, level=AtomicLevel.NORMAL),
        ],
        outputList=[atomicMg.param("color_result", types="Dict")],
    )
    def assert_region_color(
        image_path: str,
        target_rgb: list[int],
        region: list[int] | None = None,
        tolerance: int = 20,
    ) -> dict[str, Any]:
        """Check whether the average RGB color of an image region matches target_rgb within tolerance."""
        from PIL import Image

        src = Path(image_path).expanduser().resolve()
        if not src.is_file():
            raise FileNotFoundError(f"Image not found: {image_path}")
        if not isinstance(target_rgb, (list, tuple)) or len(target_rgb) != 3:
            raise ValueError("target_rgb must be [R, G, B]")

        with Image.open(src) as im:
            work = _crop_region(im.convert("RGB"), region)
            raw = work.tobytes()
            px = max(1, len(raw) // 3)
            avg = [
                round(sum(raw[0::3]) / px, 1),
                round(sum(raw[1::3]) / px, 1),
                round(sum(raw[2::3]) / px, 1),
            ]
        tol = max(0, int(tolerance))
        diffs = [round(abs(avg[i] - int(target_rgb[i])), 1) for i in range(3)]
        return {
            "matched": all(d <= tol for d in diffs),
            "average_rgb": avg,
            "target_rgb": [int(v) for v in target_rgb],
            "channel_diffs": diffs,
            "tolerance": tol,
        }
