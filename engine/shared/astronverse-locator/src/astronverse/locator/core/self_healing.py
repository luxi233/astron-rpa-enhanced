"""
运行期元素定位自愈引擎 (Self-Healing Locator Engine)

当主定位器（Web / UIA / MSAA）因前端发版、动态哈希类名、节点索引偏移或局部重绘而定位失败时，
按以下优先级自动尝试无侵入式自愈：
1. 结构化语义松弛（Relaxed Structured Match）：剔除易变属性（index、动态 class、HwndWrapper 哈希），保留高稳定性语义属性重试。
2. UIA 静态标签锚点恢复（UIA Anchor Fallback）：桌面端利用邻近静态文本标签（左/上关系）重新定位目标控件。
3. 局部 ROI OCR 文本兜底（OCR Text Fallback）：在历史坐标邻域内进行 OCR 文本模糊匹配，应对 Canvas / 自绘控件 / DPI 缩放。
4. 视觉模板兜底（Multi-Scale CV Template Fallback）：复用拾取时已持久化的 element["img"]["self"] 截图，进行多尺度模板匹配恢复坐标。
"""

import base64
import copy
import difflib
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from astronverse.baseline.logger.logger import logger
from astronverse.locator import ILocator, PickerDomain, Rect
from astronverse.locator.core.uia_anchor import UIAAnchorInfo, find_uia_by_anchor, normalize_label_text

# 稳定语义属性集合（Web）
WEB_STABLE_ATTRS = frozenset(
    {
        "data-testid",
        "data-test-id",
        "data-test",
        "data-cy",
        "data-qa",
        "data-e2e",
        "data-automation-id",
        "id",
        "name",
        "aria-label",
        "placeholder",
        "role",
        "title",
        "alt",
        "type",
        "text",
        "innertext",
    }
)

# 动态类名/哈希特征（桌面端 HwndWrapper / WPF / Qt / Web CSS-in-JS）
DYNAMIC_TOKEN_RE = re.compile(
    r"(?:"
    r"HwndWrapper\[.*\]|"
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$|"
    r"^(?:css|sc|jsx|jss|emotion|el-id|rc-tabs|mui|radix|headlessui)[-_][a-zA-Z0-9_-]{4,}$|"
    r"__[a-zA-Z0-9_-]{5,}$|"
    r"(?:^|[-_])\d{5,}$"
    r")",
    re.IGNORECASE,
)


@dataclass
class HealingReport:
    """运行期自愈命中报告"""

    healed: bool
    strategy: str  # "primary" | "relaxed_uia" | "relaxed_web" | "uia_anchor" | "ocr_text" | "cv_template"
    confidence: float = 1.0
    detail: str = ""
    repaired_element: Optional[dict] = field(default=None, repr=False)


class CVFallbackLocator(ILocator):
    """基于视觉模板匹配恢复的定位器包装类"""

    def __init__(self, rect: Rect, report: HealingReport):
        self.__rect = rect
        self.healing_report = report

    def rect(self) -> Optional[Rect]:
        return self.__rect

    def control(self) -> Any:
        return None


class UIAAnchorFallbackLocator(ILocator):
    """基于 UIA 静态标签锚点恢复的定位器包装类（同时保留控件句柄与矩形）"""

    def __init__(self, ctrl: Any, rect: Optional[Rect], report: HealingReport):
        self.__ctrl = ctrl
        self.__rect = rect
        self.healing_report = report

    def rect(self) -> Optional[Rect]:
        return self.__rect

    def control(self) -> Any:
        return self.__ctrl


class OCRFallbackLocator(ILocator):
    """基于局部 ROI OCR 文本匹配恢复的定位器包装类"""

    def __init__(self, rect: Rect, report: HealingReport):
        self.__rect = rect
        self.healing_report = report

    def rect(self) -> Optional[Rect]:
        return self.__rect

    def control(self) -> Any:
        return None


def is_dynamic_value(value: Any) -> bool:
    """判断属性值是否属于动态随机哈希/句柄后缀"""
    if value is None:
        return True
    s = str(value).strip()
    if not s:
        return True
    return bool(DYNAMIC_TOKEN_RE.search(s))


def relax_uia_element(element: dict) -> Optional[dict]:
    """
    构造 UIA 元素的语义松弛副本：
    - 去除每层节点的 index（兄弟节点增删最容易导致 index 偏移）
    - 去除带有动态句柄/哈希特征的 cls / cls_name
    - 仅当至少保留一个稳定语义锚点（name / automation_id）且确实发生了松弛时才返回副本
    """
    path = element.get("path")
    if not isinstance(path, list) or not path:
        return None

    relaxed = copy.deepcopy(element)
    relaxed_any = False
    has_semantic_anchor = False

    for node in relaxed["path"]:
        if not isinstance(node, dict):
            continue
        if node.get("checked") is False:
            continue

        # 1. 放松易变的兄弟索引 index
        if "index" in node and node["index"] not in (None, ""):
            node["index"] = None
            relaxed_any = True

        # 2. 放松动态窗口类名（同时兼容 cls 与 cls_name 字段，如 WPF HwndWrapper[App;;uuid]）
        for cls_key in ("cls", "cls_name"):
            cls_val = node.get(cls_key)
            if cls_val and is_dynamic_value(cls_val):
                node[cls_key] = ""
                disable_keys = node.setdefault("disable_keys", [])
                if isinstance(disable_keys, list) and cls_key not in disable_keys:
                    disable_keys.append(cls_key)
                relaxed_any = True

        # 3. 检查是否仍具备稳定语义特征
        name_val = str(node.get("name") or "").strip()
        auto_id = str(node.get("automation_id") or node.get("id") or "").strip()
        if (name_val and not is_dynamic_value(name_val)) or (auto_id and not is_dynamic_value(auto_id)):
            has_semantic_anchor = True

    if not relaxed_any or not has_semantic_anchor:
        return None
    return relaxed


def relax_web_element(element: dict) -> Optional[dict]:
    """
    构造 Web 元素的语义松弛副本：
    - 在 path.pathDirs 中取消勾选易变的 class 与 index 属性
    - 移除 onlyPosition 限制
    - 仅当保留了稳定语义属性（data-testid / id / name / aria-label / placeholder / text 等）时才返回副本
    """
    path = element.get("path")
    if not isinstance(path, dict):
        return None
    path_dirs = path.get("pathDirs")
    if not isinstance(path_dirs, list) or not path_dirs:
        return None

    relaxed = copy.deepcopy(element)
    relaxed_any = False
    has_semantic_anchor = False

    for node in relaxed["path"]["pathDirs"]:
        if not isinstance(node, dict) or not node.get("checked", True):
            continue
        attrs = node.get("attrs")
        if not isinstance(attrs, list):
            continue
        for attr in attrs:
            if not isinstance(attr, dict) or not attr.get("checked"):
                continue
            attr_name = str(attr.get("name") or "").lower()
            attr_val = str(attr.get("value") or "").strip()
            if attr_name in ("class", "index"):
                attr["checked"] = False
                relaxed_any = True
            elif attr_name in WEB_STABLE_ATTRS and attr_val and not is_dynamic_value(attr_val):
                has_semantic_anchor = True

    # 移除 onlyPosition 标记，避免强制按旧位置匹配
    match_types = relaxed["path"].get("matchTypes")
    if isinstance(match_types, list) and "onlyPosition" in match_types:
        relaxed["path"]["matchTypes"] = [m for m in match_types if m != "onlyPosition"]
        relaxed_any = True

    if not relaxed_any or not has_semantic_anchor:
        return None
    return relaxed


def extract_uia_anchor(element: dict) -> Optional[UIAAnchorInfo]:
    """从元素 JSON 中提取桌面端静态锚点配置（兼容 dx/dy 与 offset_x/offset_y）"""
    raw = element.get("anchor")
    if not isinstance(raw, dict):
        fallback_meta = element.get("fallback_meta")
        raw = fallback_meta.get("anchor") if isinstance(fallback_meta, dict) else None
    if not isinstance(raw, dict):
        return None
    text = str(raw.get("text") or "").strip()
    if not text:
        return None
    dx_val = raw.get("dx") if raw.get("dx") is not None else raw.get("offset_x", 0)
    dy_val = raw.get("dy") if raw.get("dy") is not None else raw.get("offset_y", 0)
    return UIAAnchorInfo(
        text=text,
        relation=str(raw.get("relation") or "left"),
        target_tag=str(raw.get("target_tag") or ""),
        dx=int(dx_val or 0),
        dy=int(dy_val or 0),
        target_name=str(raw.get("target_name") or "").strip(),
    )


def uia_anchor_fallback(
    element: dict,
    root_control: Any = None,
    dpi_scale: float = 1.0,
) -> Optional[UIAAnchorFallbackLocator]:
    """当 UIA 路径与松弛匹配均失败时，按邻近静态标签锚点重新查找目标控件"""
    if root_control is None:
        return None
    anchor_info = extract_uia_anchor(element)
    if anchor_info is None:
        return None
    try:
        ctrl = find_uia_by_anchor(root_control, anchor_info, dpi_scale=dpi_scale)
        if ctrl is None:
            return None
        r = getattr(ctrl, "BoundingRectangle", None)
        rect = Rect(int(r.left), int(r.top), int(r.right), int(r.bottom)) if r is not None else None
        report = HealingReport(
            healed=True,
            strategy="uia_anchor",
            confidence=0.88,
            detail=f"Recovered via UIA static label anchor ('{anchor_info.text}', relation={anchor_info.relation})",
        )
        return UIAAnchorFallbackLocator(ctrl=ctrl, rect=rect, report=report)
    except Exception as exc:
        logger.debug(f"[Self-Healing] UIA anchor fallback failed: {exc}")
        return None


def extract_expected_text(element: dict) -> Optional[str]:
    """从元素结构中提取可用于 OCR 文本兜底的目标文本"""
    # 1. 显式 fallback_meta.ocr_text
    fallback_meta = element.get("fallback_meta")
    if isinstance(fallback_meta, dict):
        t = str(fallback_meta.get("ocr_text") or "").strip()
        if t:
            return t

    # 2. 桌面端 UIA path 叶子节点的 name
    path = element.get("path")
    if isinstance(path, list) and path:
        leaf = path[-1]
        if isinstance(leaf, dict):
            name_val = str(leaf.get("name") or "").strip()
            if name_val and not is_dynamic_value(name_val) and len(name_val) <= 60:
                return name_val

    # 3. Web 端 path.text 或 pathDirs 叶子节点的 text / aria-label
    if isinstance(path, dict):
        for k in ("text", "name"):
            v = str(path.get(k) or "").strip()
            if v and v.lower() != "unknown" and not is_dynamic_value(v) and len(v) <= 60:
                return v
        dirs = path.get("pathDirs")
        if isinstance(dirs, list) and dirs:
            leaf = dirs[-1]
            if isinstance(leaf, dict) and isinstance(leaf.get("attrs"), list):
                for attr in leaf["attrs"]:
                    if isinstance(attr, dict) and str(attr.get("name") or "").lower() in ("text", "innertext", "aria-label"):
                        v = str(attr.get("value") or "").strip()
                        if v and not is_dynamic_value(v) and len(v) <= 60:
                            return v

    return None


def _extract_historical_rect(element: dict) -> Optional[tuple[int, int, int, int]]:
    """提取历史记录的 bounding box，用于缩小 OCR ROI 搜索区域"""
    candidates = [
        element.get("rect"),
        element.get("path", {}).get("rect") if isinstance(element.get("path"), dict) else None,
        element.get("fallback_meta", {}).get("rect") if isinstance(element.get("fallback_meta"), dict) else None,
    ]
    for r in candidates:
        if isinstance(r, dict) and all(k in r for k in ("left", "top", "right", "bottom")):
            left, top, right, bottom = int(r["left"]), int(r["top"]), int(r["right"]), int(r["bottom"])
            if right > left and bottom > top:
                return (left, top, right, bottom)
        if isinstance(r, dict) and all(k in r for k in ("x", "y", "width", "height")):
            x, y, w, h = int(r["x"]), int(r["y"]), int(r["width"]), int(r["height"])
            if w > 0 and h > 0:
                return (x, y, x + w, y + h)
    return None


def _text_similarity(a: str, b: str) -> float:
    na = normalize_label_text(a)
    nb = normalize_label_text(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    if na in nb or nb in na:
        return max(0.85, min(len(na), len(nb)) / max(len(na), len(nb)))
    return difflib.SequenceMatcher(None, na, nb).ratio()


_default_ocr_cached: Optional[Callable[[Any], list[dict]]] = None
_default_ocr_probed: bool = False


def get_default_ocr_engine() -> Optional[Callable[[Any], list[dict]]]:
    """
    自动探测环境中已安装的轻量本地 OCR 引擎（优先 RapidOCR，其次 PaddleOCR），
    统一包装为 ocr_engine(img) -> [{"text", "box": (l, t, r, b), "score"}].
    """
    global _default_ocr_cached, _default_ocr_probed
    if _default_ocr_probed:
        return _default_ocr_cached
    _default_ocr_probed = True

    try:
        from rapidocr_onnxruntime import RapidOCR  # type: ignore

        engine = RapidOCR()

        def _run_rapid(img) -> list[dict]:
            result, _ = engine(img)
            out: list[dict] = []
            for item in result or []:
                poly, txt, score = item[0], item[1], float(item[2])
                xs = [p[0] for p in poly]
                ys = [p[1] for p in poly]
                out.append({"text": str(txt), "box": (int(min(xs)), int(min(ys)), int(max(xs)), int(max(ys))), "score": score})
            return out

        _default_ocr_cached = _run_rapid
        return _default_ocr_cached
    except Exception:
        pass

    try:
        from paddleocr import PaddleOCR  # type: ignore

        engine = PaddleOCR(use_angle_cls=False, lang="ch", show_log=False)

        def _run_paddle(img) -> list[dict]:
            res = engine.ocr(img, cls=False)
            out: list[dict] = []
            for page in res or []:
                for item in page or []:
                    poly, (txt, score) = item[0], item[1]
                    xs = [p[0] for p in poly]
                    ys = [p[1] for p in poly]
                    out.append({"text": str(txt), "box": (int(min(xs)), int(min(ys)), int(max(xs)), int(max(ys))), "score": float(score)})
            return out

        _default_ocr_cached = _run_paddle
        return _default_ocr_cached
    except Exception:
        pass

    return None


def anchor_offset_fallback(
    element: dict,
    ocr_engine: Optional[Callable[[Any], list[dict]]] = None,
    screen_grabber: Optional[Callable[[], Any]] = None,
    dpi_scale: float = 1.0,
    min_similarity: float = 0.80,
) -> Optional[OCRFallbackLocator]:
    """
    静态锚点 + 相对偏移坐标兜底（适用于 Canvas / DirectUI / 远程桌面等无 UIA 节点的自绘控件）：
    先通过 OCR 定位邻近静态标签锚点，再叠加拾取时记录的相对偏移 (offset_x, offset_y) 推算目标区域。
    """
    if ocr_engine is None:
        return None
    raw_anchor = element.get("anchor")
    if not isinstance(raw_anchor, dict):
        fb = element.get("fallback_meta")
        raw_anchor = fb.get("anchor") if isinstance(fb, dict) else None
    if not isinstance(raw_anchor, dict):
        return None

    anchor_text = str(raw_anchor.get("text") or "").strip()
    dx = raw_anchor.get("offset_x", raw_anchor.get("dx"))
    dy = raw_anchor.get("offset_y", raw_anchor.get("dy"))
    if not anchor_text or dx is None or dy is None:
        return None

    try:
        dx_px = int(round(float(dx) * dpi_scale))
        dy_px = int(round(float(dy) * dpi_scale))
        hist_rect = _extract_historical_rect(element)
        target_w = (hist_rect[2] - hist_rect[0]) if hist_rect else int(round(80 * dpi_scale))
        target_h = (hist_rect[3] - hist_rect[1]) if hist_rect else int(round(28 * dpi_scale))

        if screen_grabber is not None:
            screen_img = screen_grabber()
        else:
            from PIL import ImageGrab
            import numpy as np

            screen_img = np.array(ImageGrab.grab(all_screens=True))
        if screen_img is None:
            return None

        detections = ocr_engine(screen_img) or []
        candidates: list[tuple[float, tuple[int, int, int, int]]] = []
        for det in detections:
            det_text = str(det.get("text") or "").strip()
            box = det.get("box")
            if not det_text or not box or len(box) != 4:
                continue
            sim = _text_similarity(anchor_text, det_text)
            if sim >= min_similarity:
                candidates.append((sim, (int(box[0]), int(box[1]), int(box[2]), int(box[3]))))

        if not candidates:
            return None

        best_sim = max(c[0] for c in candidates)
        top_candidates = [c for c in candidates if abs(c[0] - best_sim) < 0.02]
        if len(top_candidates) > 1:
            if hist_rect is not None:
                # 多处重名 OCR 锚点时，按与历史坐标的欧氏距离消歧
                hx, hy = hist_rect[0], hist_rect[1]
                top_candidates.sort(key=lambda c: ((c[1][0] + dx_px - hx) ** 2 + (c[1][1] + dy_px - hy) ** 2) ** 0.5)
                best_sim, best_box = top_candidates[0]
            else:
                # 无历史坐标且全屏存在多个相同锚点时拒绝盲点
                return None
        else:
            best_sim, best_box = top_candidates[0]

        if best_box is not None:
            left = int(best_box[0]) + dx_px
            top = int(best_box[1]) + dy_px
            rect = Rect(left, top, left + max(8, target_w), top + max(8, target_h))
            report = HealingReport(
                healed=True,
                strategy="anchor_offset",
                confidence=round(best_sim, 4),
                detail=f"Recovered via OCR anchor '{anchor_text}' + offset ({dx_px}, {dy_px})",
            )
            return OCRFallbackLocator(rect=rect, report=report)
    except Exception as exc:
        logger.debug(f"[Self-Healing] Anchor offset fallback failed: {exc}")

    return None


def ocr_text_fallback(
    element: dict,
    ocr_engine: Optional[Callable[[Any], list[dict]]] = None,
    screen_grabber: Optional[Callable[[], Any]] = None,
    min_similarity: float = 0.78,
    roi_margin: int = 240,
) -> Optional[OCRFallbackLocator]:
    """
    局部 ROI OCR 文本兜底：
    - `ocr_engine(image)` 需返回 `[{"text": str, "box": (left, top, right, bottom), "score": float}, ...]`
    - 若存在历史 rect，优先在扩展 `roi_margin` 的局部区域内运行 OCR 并换算回全局坐标
    - 通过归一化文本相似度筛选唯一高置信度命中，避免误点
    """
    expected_text = extract_expected_text(element)
    if not expected_text or ocr_engine is None:
        return None

    try:
        if screen_grabber is not None:
            screen_img = screen_grabber()
        else:
            from PIL import ImageGrab
            import numpy as np

            screen_img = np.array(ImageGrab.grab(all_screens=True))

        if screen_img is None:
            return None

        offset_x, offset_y = 0, 0
        search_img = screen_img
        hist_rect = _extract_historical_rect(element)
        if hist_rect is not None and hasattr(screen_img, "shape") and len(screen_img.shape) >= 2:
            sh, sw = screen_img.shape[:2]
            rx1 = max(0, hist_rect[0] - roi_margin)
            ry1 = max(0, hist_rect[1] - roi_margin)
            rx2 = min(sw, hist_rect[2] + roi_margin)
            ry2 = min(sh, hist_rect[3] + roi_margin)
            if rx2 > rx1 and ry2 > ry1:
                search_img = screen_img[ry1:ry2, rx1:rx2]
                offset_x, offset_y = rx1, ry1

        detections = ocr_engine(search_img) or []
        best_match = None
        best_sim = 0.0
        second_sim = 0.0

        for det in detections:
            det_text = str(det.get("text") or "").strip()
            box = det.get("box")
            if not det_text or not box or len(box) != 4:
                continue
            sim = _text_similarity(expected_text, det_text)
            if sim > best_sim:
                second_sim = best_sim
                best_sim = sim
                best_match = (det_text, box)
            elif sim > second_sim:
                second_sim = sim

        if best_match is not None and best_sim >= min_similarity:
            # 防止多个完全相同的文本造成歧义误点
            if second_sim >= 0.99 and best_sim >= 0.99 and abs(best_sim - second_sim) < 0.01:
                return None
            det_text, box = best_match
            rect = Rect(
                int(box[0]) + offset_x,
                int(box[1]) + offset_y,
                int(box[2]) + offset_x,
                int(box[3]) + offset_y,
            )
            report = HealingReport(
                healed=True,
                strategy="ocr_text",
                confidence=round(best_sim, 4),
                detail=f"Recovered via local OCR text match ('{det_text}' ~= '{expected_text}', sim={best_sim:.3f})",
            )
            return OCRFallbackLocator(rect=rect, report=report)
    except Exception as exc:
        logger.debug(f"[Self-Healing] OCR text fallback failed: {exc}")

    return None


def extract_template_b64(element: dict) -> Optional[str]:
    """从元素 JSON 中提取拾取时保存的目标小图（base64）"""
    img = element.get("img")
    if isinstance(img, dict):
        self_img = img.get("self")
        if isinstance(self_img, str) and self_img.strip():
            return self_img.strip()
    fallback_meta = element.get("fallback_meta")
    if isinstance(fallback_meta, dict):
        tpl = fallback_meta.get("template_b64")
        if isinstance(tpl, str) and tpl.strip():
            return tpl.strip()
    return None


def _decode_b64_image(b64_str: str):
    """将 base64 字符串解码为 OpenCV BGR 图像（支持带 data:image/... 前缀）"""
    import cv2
    import numpy as np

    if "," in b64_str and b64_str.startswith("data:"):
        b64_str = b64_str.split(",", 1)[1]
    raw = base64.b64decode(b64_str)
    arr = np.frombuffer(raw, dtype=np.uint8)
    return cv2.imdecode(arr, cv2.IMREAD_COLOR)


def cv_template_fallback(
    element: dict,
    confidence_threshold: float = 0.82,
    scales: tuple[float, ...] = (1.0, 0.9, 1.1, 0.8, 1.25),
    screen_grabber: Optional[Callable[[], Any]] = None,
    roi_margin: int = 320,
    ambiguity_margin: float = 0.03,
) -> Optional[CVFallbackLocator]:
    """
    多尺度 OpenCV 模板匹配兜底：
    1. 若存在历史 rect，优先在其扩展 roi_margin 的局部 ROI 内搜索，降低误点与耗时。
    2. 回退全屏搜索时启用 NMS 次峰歧义守卫：若无历史坐标且存在得分相近的次优峰，拒绝盲点。
    """
    b64_str = extract_template_b64(element)
    if not b64_str:
        return None

    try:
        import cv2
        import numpy as np
    except Exception:
        logger.debug("[Self-Healing] OpenCV/NumPy unavailable, skipping CV fallback")
        return None

    try:
        template = _decode_b64_image(b64_str)
        if template is None or template.size == 0:
            return None

        if screen_grabber is not None:
            screen_bgr = screen_grabber()
        else:
            from PIL import ImageGrab

            screenshot = ImageGrab.grab(all_screens=True)
            screen_bgr = cv2.cvtColor(np.array(screenshot), cv2.COLOR_RGB2BGR)

        if screen_bgr is None or screen_bgr.size == 0:
            return None

        screen_gray = cv2.cvtColor(screen_bgr, cv2.COLOR_BGR2GRAY)
        tpl_gray = cv2.cvtColor(template, cv2.COLOR_BGR2GRAY)
        sh, sw = screen_gray.shape[:2]
        th, tw = tpl_gray.shape[:2]

        def _search_region(
            region_gray, offset_x: int, offset_y: int, check_ambiguity: bool
        ) -> Optional[tuple[float, tuple[int, int, int, int], float]]:
            rh, rw = region_gray.shape[:2]
            best_score = -1.0
            best_box: Optional[tuple[int, int, int, int]] = None
            best_scale = 1.0
            best_res = None
            best_loc = (0, 0)
            best_size = (0, 0)

            for scale in scales:
                nw = max(4, int(round(tw * scale)))
                nh = max(4, int(round(th * scale)))
                if nw > rw or nh > rh:
                    continue
                resized = tpl_gray if scale == 1.0 else cv2.resize(tpl_gray, (nw, nh), interpolation=cv2.INTER_AREA)
                res = cv2.matchTemplate(region_gray, resized, cv2.TM_CCOEFF_NORMED)
                _, max_val, _, max_loc = cv2.minMaxLoc(res)
                if max_val > best_score:
                    best_score = float(max_val)
                    best_box = (
                        max_loc[0] + offset_x,
                        max_loc[1] + offset_y,
                        max_loc[0] + nw + offset_x,
                        max_loc[1] + nh + offset_y,
                    )
                    best_scale = scale
                    best_res = res
                    best_loc = max_loc
                    best_size = (nw, nh)
                    if best_score >= 0.96 and not check_ambiguity:
                        break

            if best_box is None or best_score < confidence_threshold:
                return None

            if check_ambiguity and best_res is not None:
                masked = best_res.copy()
                mh, mw = masked.shape[:2]
                px, py = best_loc
                nw, nh = best_size
                rx1 = max(0, px - nw // 2)
                ry1 = max(0, py - nh // 2)
                rx2 = min(mw, px + nw // 2 + 1)
                ry2 = min(mh, py + nh // 2 + 1)
                masked[ry1:ry2, rx1:rx2] = -1.0
                _, second_val, _, _ = cv2.minMaxLoc(masked)
                if float(second_val) >= confidence_threshold and (best_score - float(second_val)) < ambiguity_margin:
                    logger.debug(
                        f"[Self-Healing] CV match rejected due to ambiguity "
                        f"(top={best_score:.3f}, second={float(second_val):.3f})"
                    )
                    return None

            return best_score, best_box, best_scale

        hist_rect = _extract_historical_rect(element)
        if hist_rect is not None:
            rx1 = max(0, hist_rect[0] - roi_margin)
            ry1 = max(0, hist_rect[1] - roi_margin)
            rx2 = min(sw, hist_rect[2] + roi_margin)
            ry2 = min(sh, hist_rect[3] + roi_margin)
            if rx2 > rx1 and ry2 > ry1:
                roi_hit = _search_region(screen_gray[ry1:ry2, rx1:rx2], rx1, ry1, check_ambiguity=False)
                if roi_hit is not None:
                    best_score, best_box, best_scale = roi_hit
                    rect = Rect(best_box[0], best_box[1], best_box[2], best_box[3])
                    report = HealingReport(
                        healed=True,
                        strategy="cv_template",
                        confidence=round(best_score, 4),
                        detail=(
                            f"Recovered via ROI-first multi-scale CV template match "
                            f"(score={best_score:.3f}, scale={best_scale}, roi=True)"
                        ),
                    )
                    return CVFallbackLocator(rect=rect, report=report)

        full_hit = _search_region(screen_gray, 0, 0, check_ambiguity=(hist_rect is None))
        if full_hit is not None:
            best_score, best_box, best_scale = full_hit
            rect = Rect(best_box[0], best_box[1], best_box[2], best_box[3])
            report = HealingReport(
                healed=True,
                strategy="cv_template",
                confidence=round(best_score, 4),
                detail=f"Recovered via multi-scale CV template match (score={best_score:.3f}, scale={best_scale})",
            )
            return CVFallbackLocator(rect=rect, report=report)
    except Exception as e:
        logger.debug(f"[Self-Healing] CV template fallback failed: {e}")

    return None


class SelfHealingEngine:
    """运行期分级自愈调度器"""

    @staticmethod
    def attempt_heal(
        element: dict,
        locator_type: str,
        picker_type: str,
        callbacks: list[Callable],
        cv_confidence: float = 0.82,
        screen_grabber: Optional[Callable[[], Any]] = None,
        root_control: Any = None,
        ocr_engine: Optional[Callable[[Any], list[dict]]] = None,
        ocr_min_similarity: float = 0.78,
        **kwargs,
    ) -> tuple[Any, Optional[HealingReport]]:
        # Tier 1: 结构化语义松弛重试
        relaxed_ele = None
        strategy_name = ""
        if locator_type in (PickerDomain.UIA.value, PickerDomain.MSAA.value, PickerDomain.JAB.value, PickerDomain.SAP.value):
            relaxed_ele = relax_uia_element(element)
            strategy_name = "relaxed_uia"
        elif locator_type == PickerDomain.WEB.value:
            relaxed_ele = relax_web_element(element)
            strategy_name = "relaxed_web"

        if relaxed_ele is not None:
            for callback in callbacks:
                try:
                    callback_func = callback()
                    if callback_func is None:
                        continue
                    result = callback_func(ele=relaxed_ele, picker_type=picker_type, **kwargs)
                    if result is not None:
                        report = HealingReport(
                            healed=True,
                            strategy=strategy_name,
                            confidence=0.90,
                            detail=f"Recovered via {strategy_name} (dropped volatile index/class predicates)",
                            repaired_element=relaxed_ele,
                        )
                        try:
                            setattr(result, "healing_report", report)
                        except Exception:
                            pass
                        logger.warning(f"[Self-Healing] {report.detail}")
                        return result, report
                except Exception as exc:
                    logger.debug(f"[Self-Healing] {strategy_name} retry error: {exc}")

        effective_dpi = float(kwargs.get("dpi_scale") or element.get("dpi_scale") or 1.0)

        # Tier 2: 桌面端 UIA 静态标签锚点恢复
        if locator_type in (PickerDomain.UIA.value, PickerDomain.MSAA.value) and root_control is not None:
            anchor_result = uia_anchor_fallback(element, root_control=root_control, dpi_scale=effective_dpi)
            if anchor_result is not None:
                logger.warning(f"[Self-Healing] {anchor_result.healing_report.detail}")
                return anchor_result, anchor_result.healing_report

        # Tier 3a: 局部 ROI OCR 文本兜底（未显式传入时自动探测本地 RapidOCR / PaddleOCR）
        effective_ocr = ocr_engine if ocr_engine is not None else get_default_ocr_engine()
        if effective_ocr is not None:
            ocr_result = ocr_text_fallback(
                element,
                ocr_engine=effective_ocr,
                screen_grabber=screen_grabber,
                min_similarity=ocr_min_similarity,
            )
            if ocr_result is not None:
                logger.warning(f"[Self-Healing] {ocr_result.healing_report.detail}")
                return ocr_result, ocr_result.healing_report

            # Tier 3b: 静态锚点 + 相对偏移坐标兜底（应对无文字的自绘输入框/复选框/远程桌面）
            offset_result = anchor_offset_fallback(
                element,
                ocr_engine=effective_ocr,
                screen_grabber=screen_grabber,
                dpi_scale=effective_dpi,
            )
            if offset_result is not None:
                logger.warning(f"[Self-Healing] {offset_result.healing_report.detail}")
                return offset_result, offset_result.healing_report

        # Tier 4: 多尺度 CV 视觉模板兜底
        cv_result = cv_template_fallback(
            element,
            confidence_threshold=cv_confidence,
            screen_grabber=screen_grabber,
        )
        if cv_result is not None:
            logger.warning(f"[Self-Healing] {cv_result.healing_report.detail}")
            return cv_result, cv_result.healing_report

        return None, None
