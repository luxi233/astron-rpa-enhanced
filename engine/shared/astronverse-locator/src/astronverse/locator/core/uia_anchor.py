"""
桌面端 UIA 静态标签锚点捕获与恢复模块。
针对无 Name / 无稳定 AutomationId 的桌面输入框、下拉框、复选框等交互控件，
自动绑定其左侧（同行）或上方（同列）最近的静态 TextControl 标签作为相对锚点。
"""

import math
import re
from dataclasses import dataclass
from typing import Any, Optional

from astronverse.locator import Rect

INTERACTIVE_UIA_TYPES = frozenset(
    {
        "EditControl",
        "ComboBoxControl",
        "CheckBoxControl",
        "RadioButtonControl",
        "ButtonControl",
        "SpinnerControl",
        "SliderControl",
        "DocumentControl",
    }
)

STATIC_LABEL_UIA_TYPES = frozenset(
    {
        "TextControl",
        "HeaderItemControl",
        "GroupControl",
    }
)

MAX_ANCHOR_TEXT_LEN = 40


@dataclass
class UIAAnchorInfo:
    """桌面端 UIA 相对锚点描述"""

    text: str
    relation: str  # "left" | "top"
    target_tag: str
    dx: int = 0
    dy: int = 0
    target_name: str = ""

    def to_dict(self) -> dict:
        data = {
            "text": self.text,
            "relation": self.relation,
            "target_tag": self.target_tag,
            "dx": self.dx,
            "dy": self.dy,
        }
        if self.target_name:
            data["target_name"] = self.target_name
        return data

    @classmethod
    def from_dict(cls, data: Optional[dict]) -> Optional["UIAAnchorInfo"]:
        if not isinstance(data, dict):
            return None
        text = normalize_label_text(data.get("text"))
        target_tag = str(data.get("target_tag") or "").strip()
        relation = str(data.get("relation") or "left").strip()
        if not text or not target_tag:
            return None
        dx_val = data.get("dx") if data.get("dx") is not None else data.get("offset_x", 0)
        dy_val = data.get("dy") if data.get("dy") is not None else data.get("offset_y", 0)
        return cls(
            text=text,
            relation=relation if relation in ("left", "top") else "left",
            target_tag=target_tag,
            dx=int(dx_val or 0),
            dy=int(dy_val or 0),
            target_name=normalize_label_text(data.get("target_name") or ""),
        )


def normalize_label_text(raw: Any) -> str:
    """标准化静态标签文本（去除首尾星号、冒号与多余空白）"""
    if not raw:
        return ""
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", str(raw))
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"^[*＊\s]+", "", text)
    text = re.sub(r"[:：*＊\s]+$", "", text)
    return text.strip()


def strip_dynamic_count(raw: Any) -> str:
    """去除按钮/标签末尾的动态计数括号，如 '提交 (3)' -> '提交'"""
    return re.sub(r"\s*[（(]\s*\d+\s*[)）]\s*$", "", normalize_label_text(raw)).strip()


def _matches_target_name(ctrl: Any, expected_name: str) -> bool:
    if not expected_name:
        return True
    actual = normalize_label_text(getattr(ctrl, "Name", ""))
    expected = normalize_label_text(expected_name)
    if actual == expected:
        return True
    return bool(actual) and strip_dynamic_count(actual) == strip_dynamic_count(expected)


def _get_rect(ctrl: Any) -> Optional[Rect]:
    br = getattr(ctrl, "BoundingRectangle", None)
    if br is None:
        return None
    if isinstance(br, Rect):
        return br
    return Rect(int(br.left), int(br.top), int(br.right), int(br.bottom))


def _iter_children(parent: Any, max_depth: int = 2) -> list[Any]:
    """广度优先收集容器下最多 max_depth 层的子控件"""
    result = []
    queue = [(parent, 0)]
    while queue:
        curr, depth = queue.pop(0)
        if depth >= max_depth:
            continue
        get_first = getattr(curr, "GetFirstChildControl", None)
        if not callable(get_first):
            continue
        child = get_first()
        while child is not None:
            result.append(child)
            if depth + 1 < max_depth:
                queue.append((child, depth + 1))
            get_next = getattr(child, "GetNextSiblingControl", None)
            child = get_next() if callable(get_next) else None
    return result


def capture_uia_anchor(target_ctrl: Any) -> Optional[UIAAnchorInfo]:
    """
    为交互式 UIA 控件捕获最近的左侧或上方静态文本标签锚点。
    """
    if target_ctrl is None:
        return None
    target_tag = str(getattr(target_ctrl, "ControlTypeName", "") or "")
    if target_tag not in INTERACTIVE_UIA_TYPES:
        return None

    t_rect = _get_rect(target_ctrl)
    if t_rect is None or t_rect.width() <= 0 or t_rect.height() <= 0:
        return None

    get_parent = getattr(target_ctrl, "GetParentControl", None)
    container = get_parent() if callable(get_parent) else None
    if container is None:
        return None

    target_name = ""
    if target_tag in ("ButtonControl", "CheckBoxControl", "RadioButtonControl"):
        cand_name = normalize_label_text(getattr(target_ctrl, "Name", ""))
        if cand_name and len(cand_name) <= MAX_ANCHOR_TEXT_LEN:
            target_name = cand_name

    # 向上最多查找 2 层容器
    for _ in range(2):
        candidates = _iter_children(container, max_depth=2)
        best_anchor: Optional[UIAAnchorInfo] = None
        best_dist = float("inf")

        for cand in candidates:
            if cand is target_ctrl:
                continue
            c_tag = str(getattr(cand, "ControlTypeName", "") or "")
            if c_tag not in STATIC_LABEL_UIA_TYPES:
                continue
            text = normalize_label_text(getattr(cand, "Name", ""))
            if not text or len(text) > MAX_ANCHOR_TEXT_LEN:
                continue
            c_rect = _get_rect(cand)
            if c_rect is None or c_rect.width() <= 0 or c_rect.height() <= 0:
                continue

            same_row = abs(c_rect.top - t_rect.top) <= max(t_rect.height(), 28)
            is_left = same_row and c_rect.right <= t_rect.left + 12 and (t_rect.left - c_rect.right) <= 280
            is_top = (
                not is_left
                and c_rect.bottom <= t_rect.top + 8
                and (t_rect.top - c_rect.bottom) <= 80
                and abs(c_rect.left - t_rect.left) <= 160
            )

            if not is_left and not is_top:
                continue

            dist = (t_rect.left - c_rect.right) if is_left else (t_rect.top - c_rect.bottom) + 50
            if dist < best_dist:
                best_dist = dist
                best_anchor = UIAAnchorInfo(
                    text=text,
                    relation="left" if is_left else "top",
                    target_tag=target_tag,
                    dx=t_rect.left - c_rect.left,
                    dy=t_rect.top - c_rect.top,
                    target_name=target_name,
                )

        if best_anchor is not None:
            return best_anchor

        next_parent = getattr(container, "GetParentControl", None)
        container = next_parent() if callable(next_parent) else None
        if container is None:
            break

    return None


def find_uia_by_anchor(
    root_ctrl: Any,
    anchor: UIAAnchorInfo,
    max_depth: int = 5,
    dpi_scale: float = 1.0,
) -> Optional[Any]:
    """
    在指定窗口/容器控件下，通过静态标签锚点反向定位目标 UIA 控件。
    支持跨 DPI 缩放换算相对偏移、按钮文案动态计数容错与重名锚点歧义防护。
    """
    if root_ctrl is None or anchor is None:
        return None
    expected_text = normalize_label_text(anchor.text)
    if not expected_text:
        return None

    scale = float(dpi_scale) if dpi_scale and dpi_scale > 0 else 1.0
    expected_dx = anchor.dx * scale
    expected_dy = anchor.dy * scale

    all_nodes = _iter_children(root_ctrl, max_depth=max_depth)
    label_nodes = []
    target_nodes = []

    for node in all_nodes:
        tag = str(getattr(node, "ControlTypeName", "") or "")
        if tag in STATIC_LABEL_UIA_TYPES and normalize_label_text(getattr(node, "Name", "")) == expected_text:
            label_nodes.append(node)
        if tag == anchor.target_tag and _matches_target_name(node, anchor.target_name):
            target_nodes.append(node)

    if not label_nodes or not target_nodes:
        return None

    scored_pairs: list[tuple[float, Any]] = []
    for lbl in label_nodes:
        l_rect = _get_rect(lbl)
        if l_rect is None:
            continue
        for tgt in target_nodes:
            t_rect = _get_rect(tgt)
            if t_rect is None:
                continue

            if anchor.relation == "left":
                same_row = abs(l_rect.top - t_rect.top) <= max(t_rect.height(), int(round(32 * scale)))
                if not same_row or t_rect.left < l_rect.left:
                    continue
            else:
                if t_rect.top < l_rect.top or abs(t_rect.left - l_rect.left) > int(round(200 * scale)):
                    continue

            actual_dx = t_rect.left - l_rect.left
            actual_dy = t_rect.top - l_rect.top
            score = math.hypot(actual_dx - expected_dx, actual_dy - expected_dy)
            scored_pairs.append((score, tgt))

    if not scored_pairs:
        return None

    scored_pairs.sort(key=lambda item: item[0])
    # 重名锚点歧义防护：若存在多个不同目标且与历史偏移的距离几乎并列，宁可返回 None 交由上层消歧也不误点
    if len(scored_pairs) >= 2:
        best_score, best_tgt = scored_pairs[0]
        second_score, second_tgt = scored_pairs[1]
        if best_tgt is not second_tgt and abs(second_score - best_score) < 6.0:
            return None

    return scored_pairs[0][1]
