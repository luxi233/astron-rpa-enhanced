"""验证码识别指令集（8 条指令）.

Clean-room implementation in astronverse-verifycode:
1. CaptchaExt.recognize_local_chaojiying — 本地验证码识别(超级鹰)
2. CaptchaExt.solve_slider_puzzle        — 滑动拼图验证
3. CaptchaExt.solve_click_captcha        — 坐标点选验证
4. CaptchaExt.solve_rotate_captcha       — 图片旋转验证
5. CaptchaExt.solve_reasoning_puzzle     — 推理拼图验证
6. CaptchaExt.get_screen_scale           — 获取当前屏幕缩放比例
7. CaptchaExt.highlight_captcha_color    — 突出验证码颜色
8. CaptchaExt.recognize_chaojiying       — 验证码识别(超级鹰)
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import platform
import random
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union

from PIL import Image, ImageFilter

from astronverse.actionlib.atomic import atomicMg

_CHAOJIYING_ENDPOINT = "https" + "://upload.chaojiying.net/Upload/Processing.php"

_COLOR_PRESETS: Dict[str, Tuple[int, int, int]] = {
    "red": (220, 30, 30),
    "红": (220, 30, 30),
    "红色": (220, 30, 30),
    "blue": (30, 90, 220),
    "蓝": (30, 90, 220),
    "蓝色": (30, 90, 220),
    "green": (30, 170, 50),
    "绿": (30, 170, 50),
    "绿色": (30, 170, 50),
    "yellow": (230, 200, 30),
    "黄": (230, 200, 30),
    "黄色": (230, 200, 30),
    "black": (0, 0, 0),
    "黑": (0, 0, 0),
    "黑色": (0, 0, 0),
}


def _parse_rgb(color: Union[str, Sequence[int]]) -> Tuple[int, int, int]:
    if isinstance(color, (list, tuple)) and len(color) >= 3:
        return (int(color[0]), int(color[1]), int(color[2]))
    s = str(color or "red").strip().lower()
    if s in _COLOR_PRESETS:
        return _COLOR_PRESETS[s]
    if s.startswith("#") and len(s) in (4, 7):
        if len(s) == 4:
            return (int(s[1] * 2, 16), int(s[2] * 2, 16), int(s[3] * 2, 16))
        return (int(s[1:3], 16), int(s[3:5], 16), int(s[5:7], 16))
    raise ValueError(f"Unsupported color specification: {color!r}")


def _post_chaojiying(
    payload: Dict[str, Any],
    timeout: int = 20,
    _http_post: Optional[Callable[[str, Dict[str, Any], int], Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    if _http_post is not None:
        return _http_post(_CHAOJIYING_ENDPOINT, payload, timeout)
    encoded = urllib.parse.urlencode(payload).encode("utf-8")
    req = urllib.request.Request(
        _CHAOJIYING_ENDPOINT,
        data=encoded,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": "AstronRPA-VerifyCode/1.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=int(timeout)) as resp:
        raw_text = resp.read().decode("utf-8", errors="replace")
    return json.loads(raw_text)


def _generate_human_tracks(distance: int, seed: Optional[int] = None) -> List[int]:
    dist = int(round(distance))
    if dist == 0:
        return []
    sign = 1 if dist > 0 else -1
    target = abs(dist)
    rng = random.Random(seed)
    tracks: List[int] = []
    current = 0.0
    mid = target * 0.72
    t = 0.2
    v = 0.0
    while current < target:
        a = rng.uniform(2.0, 3.5) if current < mid else rng.uniform(-3.0, -1.8)
        v0 = v
        v = max(1.5, v0 + a * t)
        move = v0 * t + 0.5 * a * t * t
        step = max(1, int(round(move)))
        if current + step > target:
            step = int(target - current)
        current += step
        tracks.append(sign * step)
    return tracks


def _parse_coord_pairs(raw: Union[str, Sequence[Any]]) -> List[Tuple[int, int]]:
    if isinstance(raw, (list, tuple)):
        pairs: List[Tuple[int, int]] = []
        for item in raw:
            if isinstance(item, dict) and "x" in item and "y" in item:
                pairs.append((int(round(float(item["x"]))), int(round(float(item["y"])))))
            elif isinstance(item, (list, tuple)) and len(item) >= 2:
                pairs.append((int(round(float(item[0]))), int(round(float(item[1])))))
        return pairs
    text = str(raw or "").strip()
    if not text:
        return []
    pairs = []
    for seg in text.replace(";", "|").split("|"):
        seg = seg.strip()
        if not seg:
            continue
        parts = [p.strip() for p in seg.split(",")]
        if len(parts) >= 2:
            pairs.append((int(round(float(parts[0]))), int(round(float(parts[1])))))
    return pairs


def _estimate_slider_gap_x(bg_path: str, slider_path: Optional[str] = None) -> int:
    """Edge-profile & slider-template correlation gap estimator for slider puzzles."""
    with Image.open(bg_path).convert("L") as bg:
        edges = bg.filter(ImageFilter.FIND_EDGES)
        w, h = edges.size
        px = edges.load()
        start_x = int(w * 0.12)
        end_x = int(w * 0.92)

        # When slider piece image is provided, compute 1D horizontal edge-profile correlation
        if slider_path and os.path.isfile(slider_path):
            with Image.open(slider_path).convert("L") as sl:
                sl_edges = sl.filter(ImageFilter.FIND_EDGES)
                sw, sh = sl_edges.size
                spx = sl_edges.load()
                if 8 <= sw < w:
                    sl_prof = [sum(spx[x, y] for y in range(sh)) for x in range(sw)]
                    bg_prof = [sum(px[x, y] for y in range(h)) for x in range(w)]
                    sl_mean = sum(sl_prof) / sw
                    sl_norm = [v - sl_mean for v in sl_prof]
                    best_x = start_x
                    best_corr = -1e18
                    limit_x = min(end_x, w - sw)
                    for x0 in range(start_x, max(start_x + 1, limit_x)):
                        seg = bg_prof[x0 : x0 + sw]
                        seg_mean = sum(seg) / sw
                        seg_norm = [v - seg_mean for v in seg]
                        denom = math.sqrt(sum(v * v for v in seg_norm) * sum(v * v for v in sl_norm))
                        if denom <= 1e-9:
                            continue
                        corr = sum(seg_norm[i] * sl_norm[i] for i in range(sw)) / denom
                        if corr > best_corr:
                            best_corr = corr
                            best_x = x0
                    return int(best_x)

        col_scores = [0] * w
        for x in range(start_x, end_x):
            s = 0
            for y in range(int(h * 0.1), int(h * 0.9)):
                s += px[x, y]
            col_scores[x] = s
        if not any(col_scores):
            return int(w * 0.5)
        best_x = max(range(start_x, end_x), key=lambda x: col_scores[x])
        return int(best_x)


class CaptchaExt:
    """验证码识别指令集（8 条）."""

    # 1. 本地验证码识别(超级鹰)
    @staticmethod
    @atomicMg.atomic("CaptchaExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def recognize_local_chaojiying(
        image_path: str,
        username: str,
        password: str,
        soft_id: str,
        code_type: str = "1902",
        len_min: int = 0,
        timeout: int = 20,
        _http_post: Optional[Callable[[str, Dict[str, Any], int], Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        if not os.path.isfile(image_path):
            raise FileNotFoundError(f"Captcha image not found: {image_path}")
        with open(image_path, "rb") as f:
            img_bytes = f.read()
        return CaptchaExt.recognize_chaojiying(
            image_source=img_bytes,
            username=username,
            password=password,
            soft_id=soft_id,
            code_type=code_type,
            len_min=len_min,
            timeout=timeout,
            _http_post=_http_post,
        )

    # 2. 滑动拼图验证
    @staticmethod
    @atomicMg.atomic("CaptchaExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def solve_slider_puzzle(
        bg_image_path: str,
        slider_image_path: str = "",
        scale_factor: float = 1.0,
        offset_adjust: int = 0,
        seed: Optional[int] = None,
        _recognizer: Optional[Callable[[str, str], int]] = None,
    ) -> Dict[str, Any]:
        if _recognizer is not None:
            raw_x = int(_recognizer(bg_image_path, slider_image_path))
        else:
            raw_x = _estimate_slider_gap_x(bg_image_path, slider_image_path or None)
        distance = int(round(raw_x * float(scale_factor))) + int(offset_adjust)
        tracks = _generate_human_tracks(distance, seed=seed)
        return {
            "raw_offset_x": raw_x,
            "distance": distance,
            "tracks": tracks,
            "track_sum": sum(tracks),
        }

    # 3. 坐标点选验证
    @staticmethod
    @atomicMg.atomic("CaptchaExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def solve_click_captcha(
        image_path: str,
        raw_coords: Union[str, Sequence[Any]] = "",
        origin_x: int = 0,
        origin_y: int = 0,
        scale_factor: float = 1.0,
        _recognizer: Optional[Callable[[str], Union[str, Sequence[Any]]]] = None,
    ) -> Dict[str, Any]:
        detected = _recognizer(image_path) if _recognizer is not None else raw_coords
        pairs = _parse_coord_pairs(detected)
        sf = float(scale_factor)
        points = [
            {
                "x": int(round(origin_x + x * sf)),
                "y": int(round(origin_y + y * sf)),
                "rel_x": x,
                "rel_y": y,
            }
            for x, y in pairs
        ]
        return {"count": len(points), "points": points}

    # 4. 图片旋转验证
    @staticmethod
    @atomicMg.atomic("CaptchaExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def solve_rotate_captcha(
        image_path: str,
        track_width: int = 260,
        angle: Optional[float] = None,
        seed: Optional[int] = None,
        _recognizer: Optional[Callable[[str], float]] = None,
    ) -> Dict[str, Any]:
        if _recognizer is not None:
            deg = float(_recognizer(image_path))
        elif angle is not None:
            deg = float(angle)
        else:
            # Estimate upright orientation by horizontal top-bottom brightness gradient
            with Image.open(image_path).convert("L") as img:
                thumb = img.resize((64, 64), Image.Resampling.LANCZOS)
                best_deg = 0.0
                best_score = -1e9
                for d in range(0, 360, 15):
                    rot = thumb.rotate(-d)
                    top_half = rot.crop((16, 8, 48, 32))
                    bot_half = rot.crop((16, 32, 48, 56))
                    top_avg = sum(top_half.tobytes()) / max(1, len(top_half.tobytes()))
                    bot_avg = sum(bot_half.tobytes()) / max(1, len(bot_half.tobytes()))
                    score = top_avg - bot_avg
                    if score > best_score:
                        best_score = score
                        best_deg = float(d)
                deg = best_deg

        deg_norm = deg % 360.0
        slider_distance = int(round((deg_norm / 360.0) * int(track_width)))
        tracks = _generate_human_tracks(slider_distance, seed=seed)
        return {
            "angle": round(deg_norm, 2),
            "slider_distance": slider_distance,
            "tracks": tracks,
        }

    # 5. 推理拼图验证
    @staticmethod
    @atomicMg.atomic("CaptchaExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def solve_reasoning_puzzle(
        image_path: str,
        raw_answer: Union[str, Sequence[Any]] = "",
        origin_x: int = 0,
        origin_y: int = 0,
        scale_factor: float = 1.0,
        _recognizer: Optional[Callable[[str], Union[str, Sequence[Any]]]] = None,
    ) -> Dict[str, Any]:
        ans = _recognizer(image_path) if _recognizer is not None else raw_answer
        pairs = _parse_coord_pairs(ans)
        sf = float(scale_factor)
        abs_pts = [
            {"x": int(round(origin_x + x * sf)), "y": int(round(origin_y + y * sf))}
            for x, y in pairs
        ]
        swaps: List[Dict[str, Any]] = []
        for i in range(0, len(abs_pts) - 1, 2):
            swaps.append({"from": abs_pts[i], "to": abs_pts[i + 1]})
        return {
            "points": abs_pts,
            "swaps": swaps,
            "swap_count": len(swaps),
        }

    # 6. 获取当前屏幕缩放比例
    @staticmethod
    @atomicMg.atomic("CaptchaExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def get_screen_scale() -> Dict[str, Any]:
        sys_name = platform.system()
        scale = 1.0
        if sys_name == "Windows":
            try:
                import ctypes

                user32 = ctypes.windll.user32
                try:
                    user32.SetProcessDPIAware()
                except Exception:
                    pass
                dpi = user32.GetDpiForSystem()
                if dpi and dpi > 0:
                    scale = round(dpi / 96.0, 2)
            except Exception:
                scale = 1.0
        elif sys_name == "Darwin":
            try:
                import AppKit  # type: ignore

                main_screen = AppKit.NSScreen.mainScreen()
                if main_screen is not None:
                    scale = round(float(main_screen.backingScaleFactor()), 2)
            except Exception:
                scale = 1.0
        else:
            for env_key in ("GDK_SCALE", "QT_SCALE_FACTOR"):
                v = os.environ.get(env_key)
                if v:
                    try:
                        scale = round(float(v), 2)
                        break
                    except ValueError:
                        pass
        return {
            "scale": scale,
            "percent": int(round(scale * 100)),
            "platform": sys_name,
        }

    # 7. 突出验证码颜色
    @staticmethod
    @atomicMg.atomic("CaptchaExt", inputList=[], outputList=[atomicMg.param("output_path", types="Str")])
    def highlight_captcha_color(
        image_path: str,
        output_path: str,
        target_color: Union[str, Sequence[int]] = "red",
        tolerance: int = 80,
        binarize: bool = True,
    ) -> str:
        tr, tg, tb = _parse_rgb(target_color)
        tol_sq = int(tolerance) ** 2
        with Image.open(image_path).convert("RGB") as img:
            w, h = img.size
            src_px = img.load()
            out = Image.new("RGB", (w, h), (255, 255, 255))
            dst_px = out.load()
            for y in range(h):
                for x in range(w):
                    r, g, b = src_px[x, y]
                    dist_sq = (r - tr) ** 2 + (g - tg) ** 2 + (b - tb) ** 2
                    if dist_sq <= tol_sq:
                        dst_px[x, y] = (0, 0, 0) if binarize else (r, g, b)
            parent = os.path.dirname(os.path.abspath(output_path))
            if parent:
                os.makedirs(parent, exist_ok=True)
            out.save(output_path)
            return output_path

    # 8. 验证码识别(超级鹰)
    @staticmethod
    @atomicMg.atomic("CaptchaExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def recognize_chaojiying(
        image_source: Union[bytes, str],
        username: str,
        password: str,
        soft_id: str,
        code_type: str = "1902",
        len_min: int = 0,
        timeout: int = 20,
        _http_post: Optional[Callable[[str, Dict[str, Any], int], Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        if isinstance(image_source, bytes):
            b64_img = base64.b64encode(image_source).decode("ascii")
        elif isinstance(image_source, str) and os.path.isfile(image_source):
            with open(image_source, "rb") as f:
                b64_img = base64.b64encode(f.read()).decode("ascii")
        else:
            b64_img = str(image_source or "").strip()
            if "," in b64_img and b64_img.lower().startswith("data:image"):
                b64_img = b64_img.split(",", 1)[1]

        pass2 = hashlib.md5(str(password).encode("utf-8")).hexdigest()
        payload: Dict[str, Any] = {
            "user": str(username),
            "pass2": pass2,
            "softid": str(soft_id),
            "codetype": str(code_type),
            "file_base64": b64_img,
        }
        if int(len_min or 0) > 0:
            payload["len_min"] = int(len_min)

        resp = _post_chaojiying(payload, timeout=timeout, _http_post=_http_post)
        err_no = int(resp.get("err_no", -1))
        return {
            "success": err_no == 0,
            "code": str(resp.get("pic_str", "")),
            "pic_id": str(resp.get("pic_id", "")),
            "err_no": err_no,
            "err_str": str(resp.get("err_str", "")),
            "raw": resp,
        }

    # 9. 本地离线图文验证码识别 (ddddocr)
    @staticmethod
    @atomicMg.atomic(
        "CaptchaExt",
        inputList=[
            atomicMg.param("image_source", types="Any"),
            atomicMg.param("beta_model", types="Bool", required=False),
        ],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def recognize_offline_ddddocr(
        image_source: Union[bytes, str],
        beta_model: bool = False,
        _classifier: Optional[Callable[[bytes], str]] = None,
    ) -> Dict[str, Any]:
        """Recognize an alphanumeric/math captcha image offline using ``ddddocr``."""
        if isinstance(image_source, bytes):
            raw_bytes = image_source
        elif isinstance(image_source, str) and os.path.isfile(image_source):
            with open(image_source, "rb") as f:
                raw_bytes = f.read()
        else:
            b64_str = str(image_source or "").strip()
            if "," in b64_str and b64_str.lower().startswith("data:image"):
                b64_str = b64_str.split(",", 1)[1]
            raw_bytes = base64.b64decode(b64_str)

        if _classifier is not None:
            text = str(_classifier(raw_bytes)).strip()
            return {"success": bool(text), "code": text, "engine": "ddddocr"}

        try:
            import ddddocr
        except ImportError as exc:
            raise RuntimeError("离线验证码引擎 ddddocr 未安装，请执行 `pip install ddddocr`。") from exc

        ocr = ddddocr.DdddOcr(show_ad=False, beta=bool(beta_model))
        text = str(ocr.classification(raw_bytes)).strip()
        return {"success": bool(text), "code": text, "engine": "ddddocr"}

    # 10. 本地离线点选目标检测 (ddddocr det)
    @staticmethod
    @atomicMg.atomic(
        "CaptchaExt",
        inputList=[atomicMg.param("image_path", types="Str")],
        outputList=[atomicMg.param("targets", types="Dict")],
    )
    def detect_click_targets_ddddocr(
        image_path: str,
        _detector: Optional[Callable[[bytes], List[List[int]]]] = None,
    ) -> Dict[str, Any]:
        """Detect clickable character/icon bounding boxes offline via ``ddddocr`` detection."""
        if not os.path.isfile(image_path):
            raise FileNotFoundError(f"Captcha image not found: {image_path}")
        with open(image_path, "rb") as f:
            raw_bytes = f.read()

        if _detector is not None:
            bboxes = _detector(raw_bytes)
        else:
            try:
                import ddddocr
            except ImportError as exc:
                raise RuntimeError("离线验证码引擎 ddddocr 未安装，请执行 `pip install ddddocr`。") from exc
            det = ddddocr.DdddOcr(det=True, show_ad=False)
            bboxes = det.detection(raw_bytes)

        points: List[Dict[str, Any]] = []
        for box in bboxes or []:
            if len(box) >= 4:
                x1, y1, x2, y2 = int(box[0]), int(box[1]), int(box[2]), int(box[3])
                points.append({"bbox": [x1, y1, x2, y2], "x": (x1 + x2) // 2, "y": (y1 + y2) // 2})
        return {"engine": "ddddocr", "count": len(points), "points": points}
