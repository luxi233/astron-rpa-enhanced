"""
运行期元素定位自愈引擎 (Self-Healing Locator Engine)

当主定位器（Web / UIA / MSAA）因前端发版、动态哈希类名、节点索引偏移或局部重绘而定位失败时，
按以下优先级自动尝试无侵入式自愈：
1. 结构化语义松弛（Relaxed Structured Match）：剔除易变属性（index、动态 class、HwndWrapper 哈希），保留高稳定性语义属性重试。
2. 视觉模板兜底（Multi-Scale CV Template Fallback）：复用拾取时已持久化的 element["img"]["self"] 截图，进行多尺度模板匹配恢复坐标。
"""

import base64
import copy
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from astronverse.baseline.logger.logger import logger
from astronverse.locator import ILocator, PickerDomain, Rect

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
    strategy: str  # "primary" | "relaxed_uia" | "relaxed_web" | "cv_template"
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
    - 去除带有动态句柄/哈希特征的 cls_name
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
) -> Optional[CVFallbackLocator]:
    """
    多尺度 OpenCV 模板匹配兜底：
    当结构化定位彻底失败时，使用拾取时保存的元素小图在当前屏幕中搜索最匹配区域。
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

        best_score = -1.0
        best_box: Optional[tuple[int, int, int, int]] = None
        best_scale = 1.0

        for scale in scales:
            nw = max(4, int(round(tw * scale)))
            nh = max(4, int(round(th * scale)))
            if nw > sw or nh > sh:
                continue
            resized = tpl_gray if scale == 1.0 else cv2.resize(tpl_gray, (nw, nh), interpolation=cv2.INTER_AREA)
            res = cv2.matchTemplate(screen_gray, resized, cv2.TM_CCOEFF_NORMED)
            _, max_val, _, max_loc = cv2.minMaxLoc(res)
            if max_val > best_score:
                best_score = float(max_val)
                best_box = (max_loc[0], max_loc[1], max_loc[0] + nw, max_loc[1] + nh)
                best_scale = scale
                if best_score >= 0.96:
                    break

        if best_box is not None and best_score >= confidence_threshold:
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

        # Tier 2: 多尺度 CV 视觉模板兜底
        cv_result = cv_template_fallback(
            element,
            confidence_threshold=cv_confidence,
            screen_grabber=screen_grabber,
        )
        if cv_result is not None:
            logger.warning(f"[Self-Healing] {cv_result.healing_report.detail}")
            return cv_result, cv_result.healing_report

        return None, None
