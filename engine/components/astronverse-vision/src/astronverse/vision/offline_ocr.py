"""Local offline OCR atomic capabilities powered by RapidOCR (ONNX Runtime)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta, AtomicLevel, AtomicOption
from astronverse.actionlib.atomic import atomicMg

_CACHED_ENGINE: Any = None


def _get_default_ocr_engine() -> Any:
    global _CACHED_ENGINE
    if _CACHED_ENGINE is not None:
        return _CACHED_ENGINE
    try:
        from rapidocr_onnxruntime import RapidOCR
    except ImportError as exc:
        raise RuntimeError(
            "离线 OCR 引擎 rapidocr-onnxruntime 未安装。请运行 `pip install rapidocr-onnxruntime` 后重试。"
        ) from exc
    _CACHED_ENGINE = RapidOCR()
    return _CACHED_ENGINE


def _normalize_ocr_result(
    raw_items: Any, min_score: float, offset_x: int = 0, offset_y: int = 0
) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    if not raw_items:
        return blocks
    for entry in raw_items:
        if not isinstance(entry, (list, tuple)) or len(entry) < 3:
            continue
        box, text, score = entry[0], str(entry[1]), float(entry[2])
        if score < min_score:
            continue
        xs = [float(pt[0]) + offset_x for pt in box]
        ys = [float(pt[1]) + offset_y for pt in box]
        x0, x1 = int(min(xs)), int(max(xs))
        y0, y1 = int(min(ys)), int(max(ys))
        blocks.append(
            {
                "text": text,
                "score": round(score, 4),
                "box": [[int(pt[0]) + offset_x, int(pt[1]) + offset_y] for pt in box],
                "bbox": {"x": x0, "y": y0, "width": x1 - x0, "height": y1 - y0},
                "center": {"x": (x0 + x1) // 2, "y": (y0 + y1) // 2},
            }
        )
    return blocks


def _match_ocr_blocks(
    blocks: list[dict[str, Any]],
    target_text: str,
    match_mode: str = "contains",
    exact: bool = False,
    occurrence: int = 1,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    import re

    needle = target_text.strip()
    mode = "exact" if exact else (match_mode or "contains").strip().lower()
    matched: list[dict[str, Any]] = []
    for block in blocks:
        text = str(block.get("text", "")).strip()
        if mode == "exact":
            ok = text == needle
        elif mode == "regex":
            ok = re.search(needle, text) is not None
        else:
            ok = needle in text
        if ok:
            matched.append(block)
    if not matched:
        return None, []
    idx = max(1, int(occurrence)) - 1
    if idx >= len(matched):
        return None, matched
    return matched[idx], matched


def _capture_screen_to_temp(region: list[int] | None = None) -> str:
    import tempfile

    tmp = tempfile.NamedTemporaryFile(prefix="astron_ocr_", suffix=".png", delete=False)
    tmp_path = tmp.name
    tmp.close()
    try:
        from PIL import ImageGrab

        bbox = None
        if region and len(region) >= 4:
            x, y, w, h = int(region[0]), int(region[1]), int(region[2]), int(region[3])
            bbox = (x, y, x + w, y + h)
        img = ImageGrab.grab(bbox=bbox)
        img.save(tmp_path)
        return tmp_path
    except Exception:
        import pyautogui

        if region and len(region) >= 4:
            img = pyautogui.screenshot(region=(int(region[0]), int(region[1]), int(region[2]), int(region[3])))
        else:
            img = pyautogui.screenshot()
        img.save(tmp_path)
        return tmp_path


def _resolve_win_rect(window_rect: Any = None) -> list[int] | None:
    if window_rect is None:
        return None
    if isinstance(window_rect, (list, tuple)) and len(window_rect) >= 4:
        return [int(window_rect[0]), int(window_rect[1]), int(window_rect[2]), int(window_rect[3])]
    if isinstance(window_rect, dict):
        x = int(window_rect.get("x", window_rect.get("left", 0)))
        y = int(window_rect.get("y", window_rect.get("top", 0)))
        if "width" in window_rect and "height" in window_rect:
            w, h = int(window_rect["width"]), int(window_rect["height"])
        else:
            w = max(0, int(window_rect.get("right", x)) - x)
            h = max(0, int(window_rect.get("bottom", y)) - y)
        return [x, y, w, h]
    for attr in ("bounding_rectangle", "rectangle", "rect"):
        if hasattr(window_rect, attr):
            val = getattr(window_rect, attr)
            rect = val() if callable(val) else val
            if hasattr(rect, "left") and hasattr(rect, "top"):
                w = int(getattr(rect, "width", lambda: rect.right - rect.left)() if callable(getattr(rect, "width", None)) else getattr(rect, "right", rect.left) - rect.left)
                h = int(getattr(rect, "height", lambda: rect.bottom - rect.top)() if callable(getattr(rect, "height", None)) else getattr(rect, "bottom", rect.top) - rect.top)
                return [int(rect.left), int(rect.top), max(0, w), max(0, h)]
    return None


def _capture_mobile_screen_to_temp(device_serial: str = "") -> str:
    import subprocess
    import tempfile

    cmd = ["adb"]
    if device_serial.strip():
        cmd.extend(["-s", device_serial.strip()])
    cmd.extend(["exec-out", "screencap", "-p"])
    proc = subprocess.run(cmd, capture_output=True, check=False, timeout=15)
    if proc.returncode != 0 or not proc.stdout:
        err = proc.stderr.decode("utf-8", errors="ignore").strip()
        raise RuntimeError(f"ADB 手机截屏失败: {err or f'exit={proc.returncode}'}")
    tmp = tempfile.NamedTemporaryFile(prefix="astron_mobile_ocr_", suffix=".png", delete=False)
    tmp.write(proc.stdout)
    tmp.close()
    return tmp.name


def _adb_tap(x: int, y: int, clicks: int = 1, device_serial: str = "") -> None:
    import subprocess
    import time

    base = ["adb"]
    if device_serial.strip():
        base.extend(["-s", device_serial.strip()])
    for idx in range(max(1, int(clicks))):
        proc = subprocess.run(base + ["shell", "input", "tap", str(int(x)), str(int(y))], capture_output=True, check=False, timeout=10)
        if proc.returncode != 0:
            err = proc.stderr.decode("utf-8", errors="ignore").strip()
            raise RuntimeError(f"ADB 手机点击失败: {err or f'exit={proc.returncode}'}")
        if idx + 1 < clicks:
            time.sleep(0.08)


class OfflineOCR:
    """Offline OCR operations that work without cloud ``ai-service`` connectivity."""

    @staticmethod
    @atomicMg.atomic(
        "OfflineOCR",
        inputList=[
            atomicMg.param(
                "image_path",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
                    params={"file_type": "file", "filters": [".png", ".jpg", ".jpeg", ".bmp", ".webp"]},
                ),
            ),
            atomicMg.param("region", types="List", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("min_score", types="Float", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("ocr_result", types="Dict")],
    )
    def recognize_image(
        image_path: str,
        region: list[int] | None = None,
        min_score: float = 0.5,
        _engine: Callable[[Any], tuple[Any, Any]] | None = None,
    ) -> dict[str, Any]:
        """Recognize text blocks and bounding boxes from a local image offline."""
        path = Path(image_path)
        if not path.is_file():
            raise FileNotFoundError(f"Image file not found: {image_path}")

        engine = _engine if _engine is not None else _get_default_ocr_engine()
        offset_x = 0
        offset_y = 0
        input_obj: Any = str(path)

        if region:
            from PIL import Image

            x, y, w, h = (int(region[0]), int(region[1]), int(region[2]), int(region[3]))
            offset_x, offset_y = max(0, x), max(0, y)
            with Image.open(path) as img:
                cropped = img.crop((offset_x, offset_y, offset_x + w, offset_y + h))
                input_obj = cropped

        raw_res, _ = engine(input_obj)
        blocks = _normalize_ocr_result(raw_res, min_score=min_score, offset_x=offset_x, offset_y=offset_y)
        full_text = "\n".join(b["text"] for b in blocks)
        return {"text": full_text, "count": len(blocks), "blocks": blocks}

    @staticmethod
    @atomicMg.atomic(
        "OfflineOCR",
        inputList=[
            atomicMg.param(
                "image_path",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
                    params={"file_type": "file", "filters": [".png", ".jpg", ".jpeg", ".bmp", ".webp"]},
                ),
            ),
            atomicMg.param(
                "engine",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(
                    AtomicFormType.SELECT.value,
                    params={
                        "options": [
                            AtomicOption(label="自动降级 (RapidOCR → WeChatOCR → ddddocr)", value="auto"),
                            AtomicOption(label="RapidOCR (ONNX)", value="rapidocr"),
                            AtomicOption(label="微信本地 OCR (WeChatOCR)", value="wechat_ocr"),
                            AtomicOption(label="ddddocr 轻量识别", value="ddddocr"),
                        ]
                    },
                ),
            ),
            atomicMg.param("region", types="List", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("min_score", types="Float", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("ocr_result", types="Dict")],
    )
    def recognize_image_multi_engine(
        image_path: str,
        engine: str = "auto",
        region: list[int] | None = None,
        min_score: float = 0.5,
        _rapid_engine: Callable[[Any], tuple[Any, Any]] | None = None,
        _wechat_runner: Callable[[str, str, str], dict[str, Any]] | None = None,
        _ddddocr_classifier: Callable[[bytes], str] | None = None,
    ) -> dict[str, Any]:
        """Recognize image text via selectable offline OCR backend with automatic fallback."""
        path = Path(image_path)
        if not path.is_file():
            raise FileNotFoundError(f"Image file not found: {image_path}")

        choice = str(engine or "auto").strip().lower()
        order = (
            ["rapidocr", "wechat_ocr", "ddddocr"]
            if choice == "auto"
            else [choice]
        )
        errors: list[str] = []
        for backend in order:
            try:
                if backend == "rapidocr":
                    res = OfflineOCR.recognize_image(
                        image_path=str(path),
                        region=region,
                        min_score=min_score,
                        _engine=_rapid_engine,
                    )
                    return {"engine": "rapidocr", **res}
                if backend == "wechat_ocr":
                    return OfflineOCR.recognize_wechat_ocr(
                        image_path=str(path),
                        fallback_to_rapidocr=False,
                        _wechat_runner=_wechat_runner,
                    )
                if backend == "ddddocr":
                    txt = OfflineOCR.recognize_captcha(
                        image_path=str(path),
                        _classifier=_ddddocr_classifier,
                    )
                    blocks = [{"text": txt, "score": 1.0, "bbox": {"x": 0, "y": 0, "width": 0, "height": 0}, "center": {"x": 0, "y": 0}}] if txt else []
                    return {"engine": "ddddocr", "text": txt, "count": len(blocks), "blocks": blocks}
                raise ValueError(f"不支持的离线 OCR 引擎: {backend}")
            except Exception as exc:
                errors.append(f"{backend}: {exc}")
                if choice != "auto":
                    raise
        raise RuntimeError("所有离线 OCR 引擎均不可用: " + " | ".join(errors))

    @staticmethod
    @atomicMg.atomic(
        "OfflineOCR",
        inputList=[
            atomicMg.param(
                "image_path",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
                    params={"file_type": "file", "filters": [".png", ".jpg", ".jpeg", ".bmp", ".webp"]},
                ),
            ),
            atomicMg.param("target_text", types="Str"),
            atomicMg.param(
                "exact",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SWITCH.value),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param("min_score", types="Float", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("matched_text", types="Dict")],
    )
    def find_text_position(
        image_path: str,
        target_text: str,
        exact: bool = False,
        min_score: float = 0.5,
        _engine: Callable[[Any], tuple[Any, Any]] | None = None,
    ) -> dict[str, Any] | None:
        """Locate ``target_text`` in an image and return its center coordinates."""
        res = OfflineOCR.recognize_image(image_path=image_path, min_score=min_score, _engine=_engine)
        needle = target_text.strip()
        for block in res["blocks"]:
            text = block["text"].strip()
            if (exact and text == needle) or (not exact and needle in text):
                return block
        return None

    @staticmethod
    @atomicMg.atomic(
        "OfflineOCR",
        inputList=[
            atomicMg.param(
                "image_path",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
                    params={"file_type": "file", "filters": [".png", ".jpg", ".jpeg", ".bmp", ".webp"]},
                ),
            ),
            atomicMg.param(
                "beta_model",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SWITCH.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("captcha_text", types="Str")],
    )
    def recognize_captcha(
        image_path: str,
        beta_model: bool = False,
        _classifier: Callable[[bytes], str] | None = None,
    ) -> str:
        """Recognize an alphanumeric captcha image offline using ``ddddocr``."""
        path = Path(image_path)
        if not path.is_file():
            raise FileNotFoundError(f"Captcha image not found: {image_path}")
        raw_bytes = path.read_bytes()
        if _classifier is not None:
            return str(_classifier(raw_bytes)).strip()
        try:
            import ddddocr
        except ImportError as exc:
            raise RuntimeError("离线验证码识别引擎 ddddocr 未安装。请运行 `pip install ddddocr` 后重试。") from exc
        ocr = ddddocr.DdddOcr(show_ad=False, beta=bool(beta_model))
        return str(ocr.classification(raw_bytes)).strip()

    @staticmethod
    @atomicMg.atomic(
        "OfflineOCR",
        inputList=[
            atomicMg.param(
                "image_path",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
                    params={"file_type": "file", "filters": [".png", ".jpg", ".jpeg", ".bmp", ".webp"]},
                ),
            ),
            atomicMg.param(
                "wechat_ocr_dir",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value, params={"file_type": "folder"}
                ),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "wechat_dir",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value, params={"file_type": "folder"}
                ),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "fallback_to_rapidocr",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SWITCH.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("ocr_result", types="Dict")],
    )
    def recognize_wechat_ocr(
        image_path: str,
        wechat_ocr_dir: str = "",
        wechat_dir: str = "",
        fallback_to_rapidocr: bool = True,
        _wechat_runner: Callable[[str, str, str], dict[str, Any]] | None = None,
        _rapid_engine: Callable[[Any], tuple[Any, Any]] | None = None,
    ) -> dict[str, Any]:
        """Run local WeChat PC OCR via the open-source ``wechat-ocr`` package, with optional RapidOCR fallback."""
        path = Path(image_path)
        if not path.is_file():
            raise FileNotFoundError(f"Image file not found: {image_path}")

        def _normalize_wechat_payload(payload: dict[str, Any]) -> dict[str, Any]:
            raw_list = payload.get("ocrResult") or payload.get("ocr_result") or []
            blocks: list[dict[str, Any]] = []
            for item in raw_list:
                text = str(item.get("text") or "")
                loc = item.get("location") or {}
                left = int(loc.get("left", 0))
                top = int(loc.get("top", 0))
                right = int(loc.get("right", left))
                bottom = int(loc.get("bottom", top))
                blocks.append(
                    {
                        "text": text,
                        "score": float(item.get("rate", 1.0)),
                        "bbox": {"x": left, "y": top, "width": max(0, right - left), "height": max(0, bottom - top)},
                        "center": {"x": (left + right) // 2, "y": (top + bottom) // 2},
                    }
                )
            return {
                "engine": "wechat_ocr",
                "text": "\n".join(b["text"] for b in blocks),
                "count": len(blocks),
                "blocks": blocks,
            }

        if _wechat_runner is not None:
            return _normalize_wechat_payload(_wechat_runner(str(path), wechat_ocr_dir, wechat_dir))

        try:
            import os
            import threading

            from wechat_ocr.ocr_manager import OcrManager

            resolved_ocr = wechat_ocr_dir.strip()
            resolved_wx = wechat_dir.strip()
            if not resolved_ocr:
                appdata = os.environ.get("APPDATA", "")
                plugin_root = Path(appdata) / "Tencent" / "WeChat" / "XPlugin" / "Plugins" / "WeChatOCR"
                if plugin_root.is_dir():
                    candidates = sorted(plugin_root.rglob("WeChatOCR.exe"), reverse=True)
                    if candidates:
                        resolved_ocr = str(candidates[0])
            if not resolved_wx:
                for env_var in ("ProgramFiles(x86)", "ProgramFiles"):
                    base = Path(os.environ.get(env_var, "")) / "Tencent" / "WeChat"
                    if base.is_dir():
                        mmmojo = sorted(base.rglob("mmmojo.dll"), reverse=True)
                        if mmmojo:
                            resolved_wx = str(mmmojo[0].parent)
                            break
            if not resolved_ocr or not resolved_wx:
                raise FileNotFoundError("未自动检测到本机微信 WeChatOCR.exe 或 mmmojo.dll 路径，请手动指定。")

            done = threading.Event()
            holder: dict[str, Any] = {}

            def _cb(_img: str, res: dict[str, Any]) -> None:
                holder["payload"] = res
                done.set()

            mgr = OcrManager(resolved_wx)
            mgr.SetExePath(resolved_ocr)
            mgr.SetUsrLibDir(resolved_wx)
            mgr.SetOcrResultCallback(_cb)
            mgr.StartWeChatOCR()
            try:
                mgr.DoOCRTask(str(path))
                if not done.wait(timeout=15.0):
                    raise TimeoutError("WeChatOCR timed out after 15s.")
            finally:
                mgr.KillWeChatOCR()
            return _normalize_wechat_payload(holder.get("payload") or {})
        except Exception as exc:
            if fallback_to_rapidocr:
                res = OfflineOCR.recognize_image(image_path=str(path), _engine=_rapid_engine)
                return {"engine": "rapidocr_fallback", "wechat_error": str(exc), **res}
            raise RuntimeError(
                f"微信本地 OCR 调用失败（请安装 `pip install wechat-ocr` 并确认本机已装微信）: {exc}"
            ) from exc

    @staticmethod
    @atomicMg.atomic(
        "OfflineOCR",
        inputList=[
            atomicMg.param("target_text", types="Str"),
            atomicMg.param(
                "image_path",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
                    params={"file_type": "file", "filters": [".png", ".jpg", ".jpeg", ".bmp", ".webp"]},
                ),
            ),
            atomicMg.param(
                "exact",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SWITCH.value),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param("min_score", types="Float", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("match_result", types="Dict")],
    )
    def screen_contains_text(
        target_text: str,
        image_path: str = "",
        exact: bool = False,
        min_score: float = 0.5,
        _engine: Any = None,
        _screenshot_fn: Any = None,
    ) -> dict[str, Any]:
        """Check whether the current screen (or provided screenshot) contains ``target_text`` via OCR."""
        img_target = image_path
        if not img_target and _screenshot_fn is not None:
            img_target = str(_screenshot_fn())
        if not img_target:
            raise ValueError("image_path or _screenshot_fn is required for screen_contains_text")
        hit = OfflineOCR.find_text_position(
            image_path=img_target,
            target_text=target_text,
            exact=exact,
            min_score=min_score,
            _engine=_engine,
        )
        return {
            "found": hit is not None,
            "target_text": target_text,
            "match": hit,
        }

    @staticmethod
    @atomicMg.atomic(
        "OfflineOCR",
        inputList=[
            atomicMg.param("target_text", types="Str"),
            atomicMg.param(
                "image_path",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
                    params={"file_type": "file", "filters": [".png", ".jpg", ".jpeg", ".bmp", ".webp"]},
                ),
            ),
            atomicMg.param(
                "expect_exists", types="Bool", required=False, formType=AtomicFormTypeMeta(AtomicFormType.SWITCH.value)
            ),
            atomicMg.param("timeout_seconds", types="Float", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("poll_interval", types="Float", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param(
                "exact",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SWITCH.value),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param("min_score", types="Float", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("wait_result", types="Dict")],
    )
    def wait_text_ocr(
        target_text: str,
        image_path: str = "",
        expect_exists: bool = True,
        timeout_seconds: float = 10.0,
        poll_interval: float = 0.3,
        exact: bool = False,
        min_score: float = 0.5,
        _engine: Any = None,
        _screenshot_fn: Any = None,
    ) -> dict[str, Any]:
        """Poll OCR until ``target_text`` appears or disappears on screen."""
        import time

        deadline = time.monotonic() + max(0.0, float(timeout_seconds))
        attempts = 0
        while True:
            attempts += 1
            res = OfflineOCR.screen_contains_text(
                target_text=target_text,
                image_path=image_path,
                exact=exact,
                min_score=min_score,
                _engine=_engine,
                _screenshot_fn=_screenshot_fn,
            )
            if bool(res["found"]) == bool(expect_exists):
                return {
                    "ok": True,
                    "found": bool(res["found"]),
                    "attempts": attempts,
                    "match": res["match"],
                }
            if time.monotonic() >= deadline:
                return {
                    "ok": False,
                    "found": bool(res["found"]),
                    "attempts": attempts,
                    "match": None,
                    "reason": "timeout",
                }
            time.sleep(max(0.01, float(poll_interval)))

    @staticmethod
    @atomicMg.atomic(
        "OfflineOCR",
        inputList=[
            atomicMg.param("target_text", types="Str"),
            atomicMg.param(
                "image_path",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
                    params={"file_type": "file", "filters": [".png", ".jpg", ".jpeg", ".bmp", ".webp"]},
                ),
            ),
            atomicMg.param(
                "button",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SELECT.value),
                options=[
                    AtomicOption(label="左键", value="left"),
                    AtomicOption(label="右键", value="right"),
                    AtomicOption(label="中键", value="middle"),
                ],
            ),
            atomicMg.param("clicks", types="Int", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("offset_x", types="Int", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("offset_y", types="Int", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param(
                "exact",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SWITCH.value),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "match_mode",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SELECT.value),
                options=[
                    AtomicOption(label="包含", value="contains"),
                    AtomicOption(label="等于", value="exact"),
                    AtomicOption(label="正则", value="regex"),
                ],
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param("occurrence", types="Int", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("region", types="List", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("min_score", types="Float", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("click_result", types="Dict")],
    )
    def click_text_ocr(
        target_text: str,
        image_path: str = "",
        button: str = "left",
        clicks: int = 1,
        offset_x: int = 0,
        offset_y: int = 0,
        exact: bool = False,
        match_mode: str = "contains",
        occurrence: int = 1,
        region: list[int] | None = None,
        min_score: float = 0.5,
        _engine: Any = None,
        _screenshot_fn: Any = None,
        _click_fn: Callable[[int, int, str, int], None] | None = None,
    ) -> dict[str, Any]:
        """Locate ``target_text`` via offline OCR and click its center (with optional region, match mode & offset)."""
        img_target = image_path
        temp_created = False
        if not img_target:
            if _screenshot_fn is not None:
                img_target = str(_screenshot_fn())
            else:
                img_target = _capture_screen_to_temp()
                temp_created = True
        try:
            ocr_res = OfflineOCR.recognize_image(
                image_path=img_target,
                region=region,
                min_score=min_score,
                _engine=_engine,
            )
        finally:
            if temp_created:
                Path(img_target).unlink(missing_ok=True)

        hit, all_hits = _match_ocr_blocks(
            ocr_res["blocks"],
            target_text=target_text,
            match_mode=match_mode,
            exact=exact,
            occurrence=occurrence,
        )
        if not hit:
            return {
                "ok": False,
                "found": False,
                "target_text": target_text,
                "match_count": len(all_hits),
                "reason": "text_not_found",
            }
        center = hit["center"]
        tx = int(center["x"]) + int(offset_x)
        ty = int(center["y"]) + int(offset_y)
        btn = button.strip().lower() or "left"
        cnt = max(1, int(clicks))
        if _click_fn is not None:
            _click_fn(tx, ty, btn, cnt)
        else:
            import pyautogui

            pyautogui.click(x=tx, y=ty, clicks=cnt, button=btn)
        return {
            "ok": True,
            "found": True,
            "target_text": target_text,
            "x": tx,
            "y": ty,
            "button": btn,
            "clicks": cnt,
            "match_count": len(all_hits),
            "match": hit,
        }

    @staticmethod
    @atomicMg.atomic(
        "OfflineOCR",
        inputList=[
            atomicMg.param("target_text", types="Str"),
            atomicMg.param("window_rect", types="Any", required=False),
            atomicMg.param(
                "image_path",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
                    params={"file_type": "file", "filters": [".png", ".jpg", ".jpeg", ".bmp", ".webp"]},
                ),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "match_mode",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SELECT.value),
                options=[
                    AtomicOption(label="包含", value="contains"),
                    AtomicOption(label="等于", value="exact"),
                    AtomicOption(label="正则", value="regex"),
                ],
            ),
            atomicMg.param("occurrence", types="Int", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param(
                "button",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SELECT.value),
                options=[
                    AtomicOption(label="左键", value="left"),
                    AtomicOption(label="右键", value="right"),
                    AtomicOption(label="中键", value="middle"),
                ],
            ),
            atomicMg.param("clicks", types="Int", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("offset_x", types="Int", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("offset_y", types="Int", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("min_score", types="Float", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("click_result", types="Dict")],
    )
    def click_text_ocr_win(
        target_text: str,
        window_rect: Any = None,
        image_path: str = "",
        match_mode: str = "contains",
        occurrence: int = 1,
        button: str = "left",
        clicks: int = 1,
        offset_x: int = 0,
        offset_y: int = 0,
        min_score: float = 0.5,
        _engine: Any = None,
        _screenshot_fn: Any = None,
        _click_fn: Callable[[int, int, str, int], None] | None = None,
    ) -> dict[str, Any]:
        """Locate ``target_text`` inside a Windows UI element/window bounding box via offline OCR and click it."""
        rect = _resolve_win_rect(window_rect)
        res = OfflineOCR.click_text_ocr(
            target_text=target_text,
            image_path=image_path,
            button=button,
            clicks=clicks,
            offset_x=offset_x,
            offset_y=offset_y,
            match_mode=match_mode,
            occurrence=occurrence,
            region=rect,
            min_score=min_score,
            _engine=_engine,
            _screenshot_fn=_screenshot_fn,
            _click_fn=_click_fn,
        )
        res["scope"] = "win_element"
        res["window_rect"] = rect
        return res

    @staticmethod
    @atomicMg.atomic(
        "OfflineOCR",
        inputList=[
            atomicMg.param("target_text", types="Str"),
            atomicMg.param("device_serial", types="Str", required=False),
            atomicMg.param("region", types="List", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param(
                "image_path",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
                    params={"file_type": "file", "filters": [".png", ".jpg", ".jpeg", ".bmp", ".webp"]},
                ),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "match_mode",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SELECT.value),
                options=[
                    AtomicOption(label="包含", value="contains"),
                    AtomicOption(label="等于", value="exact"),
                    AtomicOption(label="正则", value="regex"),
                ],
            ),
            atomicMg.param("occurrence", types="Int", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("clicks", types="Int", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("offset_x", types="Int", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("offset_y", types="Int", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("min_score", types="Float", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("click_result", types="Dict")],
    )
    def click_text_ocr_mobile(
        target_text: str,
        device_serial: str = "",
        region: list[int] | None = None,
        image_path: str = "",
        match_mode: str = "contains",
        occurrence: int = 1,
        clicks: int = 1,
        offset_x: int = 0,
        offset_y: int = 0,
        min_score: float = 0.5,
        _engine: Any = None,
        _screenshot_fn: Any = None,
        _tap_fn: Callable[[int, int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """Capture a mobile screen via ADB, locate ``target_text`` via offline OCR, and tap its coordinates."""
        img_target = image_path
        temp_created = False
        if not img_target:
            if _screenshot_fn is not None:
                img_target = str(_screenshot_fn())
            else:
                img_target = _capture_mobile_screen_to_temp(device_serial=device_serial)
                temp_created = True
        try:
            ocr_res = OfflineOCR.recognize_image(
                image_path=img_target,
                region=region,
                min_score=min_score,
                _engine=_engine,
            )
        finally:
            if temp_created:
                Path(img_target).unlink(missing_ok=True)

        hit, all_hits = _match_ocr_blocks(
            ocr_res["blocks"],
            target_text=target_text,
            match_mode=match_mode,
            occurrence=occurrence,
        )
        if not hit:
            return {
                "ok": False,
                "found": False,
                "scope": "mobile",
                "device_serial": device_serial,
                "target_text": target_text,
                "match_count": len(all_hits),
                "reason": "text_not_found",
            }
        center = hit["center"]
        tx = int(center["x"]) + int(offset_x)
        ty = int(center["y"]) + int(offset_y)
        cnt = max(1, int(clicks))
        if _tap_fn is not None:
            _tap_fn(tx, ty, cnt, device_serial)
        else:
            _adb_tap(tx, ty, clicks=cnt, device_serial=device_serial)
        return {
            "ok": True,
            "found": True,
            "scope": "mobile",
            "device_serial": device_serial,
            "target_text": target_text,
            "x": tx,
            "y": ty,
            "clicks": cnt,
            "match_count": len(all_hits),
            "match": hit,
        }

    @staticmethod
    @atomicMg.atomic(
        "OfflineOCR",
        inputList=[
            atomicMg.param("target_text", types="Str"),
            atomicMg.param(
                "image_path",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
                    params={"file_type": "file", "filters": [".png", ".jpg", ".jpeg", ".bmp", ".webp"]},
                ),
            ),
            atomicMg.param("offset_x", types="Int", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("offset_y", types="Int", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param(
                "exact",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SWITCH.value),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param("min_score", types="Float", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("hover_result", types="Dict")],
    )
    def hover_text_ocr(
        target_text: str,
        image_path: str = "",
        offset_x: int = 0,
        offset_y: int = 0,
        exact: bool = False,
        min_score: float = 0.5,
        _engine: Any = None,
        _screenshot_fn: Any = None,
        _move_fn: Callable[[int, int], None] | None = None,
    ) -> dict[str, Any]:
        """Locate ``target_text`` via offline OCR and hover the mouse over its center."""
        res = OfflineOCR.screen_contains_text(
            target_text=target_text,
            image_path=image_path,
            exact=exact,
            min_score=min_score,
            _engine=_engine,
            _screenshot_fn=_screenshot_fn,
        )
        if not res["found"] or not res["match"]:
            return {"ok": False, "found": False, "target_text": target_text, "reason": "text_not_found"}
        center = res["match"]["center"]
        tx = int(center["x"]) + int(offset_x)
        ty = int(center["y"]) + int(offset_y)
        if _move_fn is not None:
            _move_fn(tx, ty)
        else:
            import pyautogui

            pyautogui.moveTo(tx, ty)
        return {
            "ok": True,
            "found": True,
            "target_text": target_text,
            "x": tx,
            "y": ty,
            "match": res["match"],
        }

    @staticmethod
    @atomicMg.atomic(
        "OfflineOCR",
        inputList=[
            atomicMg.param(
                "image_path",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
                    params={"file_type": "file", "filters": [".png", ".jpg", ".jpeg", ".bmp", ".webp"]},
                ),
            ),
            atomicMg.param("row_tolerance", types="Int", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("col_tolerance", types="Int", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param("min_score", types="Float", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param(
                "export_excel_path",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value, params={"file_type": "file"}
                ),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("table_result", types="Dict")],
    )
    def recognize_table(
        image_path: str,
        row_tolerance: int = 15,
        col_tolerance: int = 25,
        min_score: float = 0.5,
        export_excel_path: str = "",
        _engine: Callable[[Any], tuple[Any, Any]] | None = None,
    ) -> dict[str, Any]:
        """Recognize tabular structure from an image by clustering OCR bounding boxes into rows and columns."""
        ocr = OfflineOCR.recognize_image(image_path=image_path, min_score=min_score, _engine=_engine)
        blocks = sorted(ocr["blocks"], key=lambda b: (b["center"]["y"], b["center"]["x"]))
        if not blocks:
            return {"ok": True, "row_count": 0, "col_count": 0, "rows": [], "excel_path": ""}

        # Group blocks into rows by Y-center proximity
        raw_rows: list[list[dict[str, Any]]] = []
        row_ys: list[float] = []
        y_tol = max(1, int(row_tolerance))
        for blk in blocks:
            cy = float(blk["center"]["y"])
            placed = False
            for idx, ry in enumerate(row_ys):
                if abs(cy - ry) <= y_tol:
                    raw_rows[idx].append(blk)
                    row_ys[idx] = sum(item["center"]["y"] for item in raw_rows[idx]) / len(raw_rows[idx])
                    placed = True
                    break
            if not placed:
                raw_rows.append([blk])
                row_ys.append(cy)

        # Cluster X-left coordinates across all blocks to infer column anchors
        x_tol = max(1, int(col_tolerance))
        col_anchors: list[float] = []
        for blk in sorted(blocks, key=lambda b: b["bbox"]["x"]):
            x0 = float(blk["bbox"]["x"])
            matched_col = False
            for idx, cx in enumerate(col_anchors):
                if abs(x0 - cx) <= x_tol:
                    col_anchors[idx] = (cx + x0) / 2.0
                    matched_col = True
                    break
            if not matched_col:
                col_anchors.append(x0)
        col_anchors.sort()

        col_count = max(1, len(col_anchors))
        rows: list[list[str]] = []
        for r_blocks in raw_rows:
            row_cells = ["" for _ in range(col_count)]
            for blk in sorted(r_blocks, key=lambda b: b["bbox"]["x"]):
                x0 = float(blk["bbox"]["x"])
                col_idx = min(range(col_count), key=lambda i: abs(col_anchors[i] - x0))
                row_cells[col_idx] = (
                    f"{row_cells[col_idx]} {blk['text']}".strip() if row_cells[col_idx] else blk["text"]
                )
            rows.append(row_cells)

        saved_excel = ""
        if export_excel_path.strip():
            import openpyxl

            wb = openpyxl.Workbook()
            ws = wb.active
            for r in rows:
                ws.append(r)
            out = Path(export_excel_path).expanduser()
            out.parent.mkdir(parents=True, exist_ok=True)
            wb.save(str(out))
            saved_excel = str(out.resolve())

        return {
            "ok": True,
            "row_count": len(rows),
            "col_count": col_count,
            "rows": rows,
            "excel_path": saved_excel,
        }

    @staticmethod
    @atomicMg.atomic(
        "OfflineOCR",
        inputList=[
            atomicMg.param(
                "image_path",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
                    params={"file_type": "file", "filters": [".png", ".jpg", ".jpeg", ".bmp", ".webp"]},
                ),
            ),
            atomicMg.param(
                "card_type",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SELECT.value),
                options=[
                    AtomicOption(label="自动识别", value="auto"),
                    AtomicOption(label="身份证", value="id_card"),
                    AtomicOption(label="银行卡", value="bank_card"),
                    AtomicOption(label="营业执照", value="business_license"),
                    AtomicOption(label="驾驶证", value="driver_license"),
                ],
            ),
            atomicMg.param("min_score", types="Float", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("card_result", types="Dict")],
    )
    def recognize_card(
        image_path: str,
        card_type: str = "auto",
        min_score: float = 0.5,
        _engine: Callable[[Any], tuple[Any, Any]] | None = None,
    ) -> dict[str, Any]:
        """Recognize structured fields from ID cards, bank cards, business licenses, or driver's licenses."""
        import re

        ocr = OfflineOCR.recognize_image(image_path=image_path, min_score=min_score, _engine=_engine)
        text = ocr["text"]
        ctype = (card_type or "auto").strip().lower()
        if ctype == "auto":
            if "公民身份号码" in text or re.search(r"\b\d{17}[\dXx]\b", text):
                ctype = "id_card"
            elif "统一社会信用代码" in text or "营业执照" in text:
                ctype = "business_license"
            elif "驾驶证" in text or "准驾车型" in text:
                ctype = "driver_license"
            elif re.search(r"(?:\d{4}[\s-]?){4}\d{0,3}", text):
                ctype = "bank_card"
            else:
                ctype = "general_card"

        fields: dict[str, str] = {}
        if ctype == "id_card":
            m_name = re.search(r"姓名\s*[:：]?\s*([^\s\n]+)", text)
            m_gender = re.search(r"性别\s*[:：]?\s*([男女])", text)
            m_nation = re.search(r"民族\s*[:：]?\s*([^\s\n]+)", text)
            m_id = re.search(r"\b(\d{17}[\dXx])\b", text)
            m_addr = re.search(r"住址\s*[:：]?\s*([^\n]+)", text)
            fields = {
                "name": m_name.group(1) if m_name else "",
                "gender": m_gender.group(1) if m_gender else "",
                "ethnicity": m_nation.group(1) if m_nation else "",
                "id_number": m_id.group(1) if m_id else "",
                "address": m_addr.group(1).strip() if m_addr else "",
            }
        elif ctype == "business_license":
            m_code = re.search(r"([0-9A-HJ-NPQRTUWXY]{18})", text)
            m_comp = re.search(r"名\s*称\s*[:：]?\s*([^\n]+)", text)
            m_rep = re.search(r"法定代表人\s*[:：]?\s*([^\s\n]+)", text)
            fields = {
                "credit_code": m_code.group(1) if m_code else "",
                "company_name": m_comp.group(1).strip() if m_comp else "",
                "legal_representative": m_rep.group(1) if m_rep else "",
            }
        elif ctype == "bank_card":
            digits = re.findall(r"\b\d{16,19}\b", text.replace(" ", "").replace("-", ""))
            m_exp = re.search(r"\b(\d{2}/\d{2})\b", text)
            fields = {
                "card_number": digits[0] if digits else "",
                "valid_thru": m_exp.group(1) if m_exp else "",
            }
        else:
            for line in text.splitlines():
                if "：" in line or ":" in line:
                    k, v = re.split(r"[:：]", line, maxsplit=1)
                    if k.strip():
                        fields[k.strip()] = v.strip()

        return {"ok": True, "card_type": ctype, "fields": fields, "raw_text": text}

    @staticmethod
    @atomicMg.atomic(
        "OfflineOCR",
        inputList=[
            atomicMg.param(
                "image_path",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
                    params={"file_type": "file", "filters": [".png", ".jpg", ".jpeg", ".bmp", ".webp"]},
                ),
            ),
            atomicMg.param(
                "receipt_type",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SELECT.value),
                options=[
                    AtomicOption(label="自动识别", value="auto"),
                    AtomicOption(label="增值税发票", value="vat_invoice"),
                    AtomicOption(label="火车票", value="train_ticket"),
                    AtomicOption(label="通用票据", value="general_receipt"),
                ],
            ),
            atomicMg.param("min_score", types="Float", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("receipt_result", types="Dict")],
    )
    def recognize_receipt(
        image_path: str,
        receipt_type: str = "auto",
        min_score: float = 0.5,
        _engine: Callable[[Any], tuple[Any, Any]] | None = None,
    ) -> dict[str, Any]:
        """Recognize structured fields from VAT invoices, train tickets, and general receipts."""
        import re

        ocr = OfflineOCR.recognize_image(image_path=image_path, min_score=min_score, _engine=_engine)
        text = ocr["text"]
        rtype = (receipt_type or "auto").strip().lower()
        if rtype == "auto":
            if "发票" in text or "价税合计" in text or "纳税人识别号" in text:
                rtype = "vat_invoice"
            elif re.search(r"\b[GDZTK]\d{1,4}\b", text) and ("次" in text or "站" in text):
                rtype = "train_ticket"
            else:
                rtype = "general_receipt"

        fields: dict[str, str] = {}
        if rtype == "vat_invoice":
            m_code = re.search(r"发票代码\s*[:：]?\s*(\d{10,12})", text)
            m_num = re.search(r"发票号码\s*[:：]?\s*(\d{8,20})", text)
            m_date = re.search(r"开票日期\s*[:：]?\s*(\d{4}[-/年]\d{1,2}[-/月]\d{1,2}日?)", text)
            m_total = re.search(r"(?:价税合计|小写|合计金额)[^\d]*[¥￥]?\s*(\d+(?:\.\d{1,2})?)", text)
            tax_ids = re.findall(r"纳税人识别号\s*[:：]?\s*([0-9A-Z]{15,20})", text)
            fields = {
                "invoice_code": m_code.group(1) if m_code else "",
                "invoice_number": m_num.group(1) if m_num else "",
                "issue_date": m_date.group(1) if m_date else "",
                "total_amount": m_total.group(1) if m_total else "",
                "buyer_tax_id": tax_ids[0] if len(tax_ids) >= 1 else "",
                "seller_tax_id": tax_ids[1] if len(tax_ids) >= 2 else "",
            }
        elif rtype == "train_ticket":
            m_train = re.search(r"\b([GDZTK]\d{1,4})\b", text)
            m_date = re.search(r"(\d{4}[-/年]\d{1,2}[-/月]\d{1,2}日?)", text)
            m_price = re.search(r"[¥￥]\s*(\d+(?:\.\d{1,2})?)", text)
            fields = {
                "train_no": m_train.group(1) if m_train else "",
                "date": m_date.group(1) if m_date else "",
                "price": m_price.group(1) if m_price else "",
            }
        else:
            m_amt = re.search(r"[¥￥]\s*(\d+(?:\.\d{1,2})?)", text)
            m_date = re.search(r"(\d{4}[-/年]\d{1,2}[-/月]\d{1,2}日?)", text)
            fields = {
                "amount": m_amt.group(1) if m_amt else "",
                "date": m_date.group(1) if m_date else "",
            }

        return {"ok": True, "receipt_type": rtype, "fields": fields, "raw_text": text}
