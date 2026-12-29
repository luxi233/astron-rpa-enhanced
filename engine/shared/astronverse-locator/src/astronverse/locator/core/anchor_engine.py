"""
通用锚点校验与几何消歧引擎（同时支持 Web 与桌面 UIA 元素）。

对标影刀 RPA 独立锚点捕获流程：
1. 独立拾取静态锚点元素；
2. 校验锚点合法性：同域/同窗口、非目标自身及父子节点、具备静态文本或稳定语义属性、唯一匹配；
3. 计算相对方位（left/top/right/bottom/nearby）与几何偏移（dx, dy, dist）；
4. 运行期当目标元素命中多个候选时，先定位锚点矩形，再按相对方位与偏移距离精准消歧。
"""

from __future__ import annotations

import copy
import math
import re
from typing import Any, Optional
from urllib.parse import urlparse

from astronverse.locator import Rect
from astronverse.locator.core.uia_anchor import normalize_label_text

_DYNAMIC_TEXT_RE = re.compile(
    r"^(?:"
    r"\d{4}[-/年]\d{1,2}[-/月]\d{1,2}(?:[ T日]\d{1,2}:\d{2}(?::\d{2})?)?|"  # date / datetime
    r"\d{1,2}:\d{2}(?::\d{2})?|"  # time only
    r"[¥￥$€£]?\s*\d[\d,]*(?:\.\d+)?\s*[元万亿%]?|"  # pure currency / number
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}|"  # UUID
    r"\d{8,}"  # long numeric ID / order number
    r")$"
)

_STABLE_ATTR_NAMES = frozenset(
    {
        "id",
        "name",
        "aria-label",
        "data-testid",
        "data-test",
        "title",
        "placeholder",
        "alt",
        "automationid",
        "classname",
        "controltype",
    }
)

_HASH_LIKE_ID_RE = re.compile(r"(?:[0-9a-f]{8,}|_\d{5,}|-\d{5,}|^el-id-|^rc-tabs-|^ant-)", re.IGNORECASE)


def parse_rect(raw: Any) -> Optional[Rect]:
    """将多种矩形表示（Rect / list[4] / dict）统一转换为 Rect(left, top, right, bottom)。"""
    if raw is None:
        return None
    if isinstance(raw, Rect):
        return raw if raw.width() > 0 and raw.height() > 0 else None
    if isinstance(raw, (list, tuple)) and len(raw) >= 4:
        try:
            l, t, r, b = int(round(float(raw[0]))), int(round(float(raw[1]))), int(round(float(raw[2]))), int(round(float(raw[3])))
            rect = Rect(l, t, r, b)
            return rect if rect.width() > 0 and rect.height() > 0 else None
        except (TypeError, ValueError):
            return None
    if isinstance(raw, dict):
        try:
            if all(k in raw for k in ("left", "top", "right", "bottom")):
                rect = Rect(
                    int(round(float(raw["left"]))),
                    int(round(float(raw["top"]))),
                    int(round(float(raw["right"]))),
                    int(round(float(raw["bottom"]))),
                )
                return rect if rect.width() > 0 and rect.height() > 0 else None
            if all(k in raw for k in ("x", "y", "width", "height")):
                x = int(round(float(raw["x"])))
                y = int(round(float(raw["y"])))
                w = int(round(float(raw["width"])))
                h = int(round(float(raw["height"])))
                rect = Rect(x, y, x + w, y + h)
                return rect if rect.width() > 0 and rect.height() > 0 else None
        except (TypeError, ValueError):
            return None
    return None


def _extract_element_rect(element: dict) -> Optional[Rect]:
    if not isinstance(element, dict):
        return None
    for candidate in (
        element.get("rect"),
        (element.get("path") or {}).get("rect") if isinstance(element.get("path"), dict) else None,
        element.get("bounding_rect"),
    ):
        r = parse_rect(candidate)
        if r is not None:
            return r
    return None


def _extract_static_text_and_stable_attr(element: dict) -> tuple[str, str]:
    """从拾取结果中提取静态展示文本与稳定语义属性。"""
    if not isinstance(element, dict):
        return "", ""

    text_candidates: list[str] = []
    stable_attr = ""

    for top_key in ("text", "innerText", "title", "name"):
        val = element.get(top_key)
        if isinstance(val, str) and val.strip():
            text_candidates.append(val)

    path = element.get("path")
    if isinstance(path, dict):
        for p_key in ("text", "innerText", "title", "label"):
            val = path.get(p_key)
            if isinstance(val, str) and val.strip():
                text_candidates.append(val)
        path_dirs = path.get("pathDirs")
        if isinstance(path_dirs, list) and path_dirs:
            leaf = path_dirs[-1]
            if isinstance(leaf, dict):
                for attr in leaf.get("attrs") or []:
                    if not isinstance(attr, dict):
                        continue
                    aname = str(attr.get("name") or "").strip().lower()
                    aval = str(attr.get("value") or "").strip()
                    if not aval:
                        continue
                    if aname in ("text", "innertext", "title", "aria-label", "placeholder", "alt"):
                        text_candidates.append(aval)
                    if aname in _STABLE_ATTR_NAMES and not stable_attr:
                        if aname == "id" and _HASH_LIKE_ID_RE.search(aval):
                            continue
                        stable_attr = f"{aname}={aval}"
    elif isinstance(path, list) and path:
        leaf = path[-1]
        if isinstance(leaf, dict):
            for k in ("name", "text", "value"):
                val = leaf.get(k)
                if isinstance(val, str) and val.strip():
                    text_candidates.append(val)
            for k in ("automation_id", "automationId", "AutomationId", "id", "name"):
                val = leaf.get(k)
                if isinstance(val, str) and val.strip() and not stable_attr:
                    if k.lower() in ("id", "automation_id", "automationid") and _HASH_LIKE_ID_RE.search(val):
                        continue
                    stable_attr = f"{k}={val.strip()}"

    for raw in text_candidates:
        cleaned = normalize_label_text(raw)
        if cleaned:
            return cleaned[:60], stable_attr

    return "", stable_attr


def _extract_path_signature(element: dict) -> list[str]:
    """提取用于判断自身/父子关系的规范化层级路径签名。"""
    etype = str(element.get("type") or "").lower()
    path = element.get("path")
    if etype == "web" and isinstance(path, dict):
        xpath = str(path.get("xpath") or "").strip()
        if xpath:
            return [seg for seg in xpath.split("/") if seg]
        path_dirs = path.get("pathDirs")
        if isinstance(path_dirs, list) and path_dirs:
            sigs = []
            for node in path_dirs:
                if not isinstance(node, dict):
                    continue
                tag = str(node.get("tag") or node.get("value") or "*")
                idx = ""
                for a in node.get("attrs") or []:
                    if isinstance(a, dict) and str(a.get("name") or "").lower() in ("index", "id"):
                        idx += f"[{a.get('name')}={a.get('value')}]"
                sigs.append(f"{tag}{idx}")
            return sigs
    elif isinstance(path, list):
        sigs = []
        for node in path:
            if not isinstance(node, dict):
                continue
            tag = str(node.get("tag_name") or node.get("cls_name") or node.get("type") or "*")
            name = str(node.get("name") or "")
            idx = str(node.get("index") if node.get("index") is not None else "")
            sigs.append(f"{tag}|{name}|{idx}")
        return sigs
    return []


def _is_same_or_ancestor_descendant(target: dict, anchor: dict) -> tuple[bool, str]:
    t_sig = _extract_path_signature(target)
    a_sig = _extract_path_signature(anchor)
    if t_sig and a_sig:
        if t_sig == a_sig:
            return True, "不能选择目标元素自身作为锚点"
        if len(a_sig) < len(t_sig) and t_sig[: len(a_sig)] == a_sig:
            return True, "不能选择目标元素的父容器作为锚点，请选择目标周围的静态文本元素"
        if len(t_sig) < len(a_sig) and a_sig[: len(t_sig)] == t_sig:
            return True, "不能选择目标元素的子元素作为锚点，请选择目标周围的静态文本元素"

    t_rect = _extract_element_rect(target)
    a_rect = _extract_element_rect(anchor)
    if t_rect is not None and a_rect is not None:
        if (
            abs(t_rect.left - a_rect.left) <= 2
            and abs(t_rect.top - a_rect.top) <= 2
            and abs(t_rect.right - a_rect.right) <= 2
            and abs(t_rect.bottom - a_rect.bottom) <= 2
        ):
            return True, "不能选择目标元素自身作为锚点"
    return False, ""


def compute_relative_geometry(target_rect: Optional[Rect], anchor_rect: Optional[Rect]) -> dict[str, Any]:
    """计算锚点相对于目标元素的方向与几何偏移。"""
    if target_rect is None or anchor_rect is None:
        return {"relation": "left", "dx": 0, "dy": 0, "dist": 0.0}

    t_cx = (target_rect.left + target_rect.right) / 2.0
    t_cy = (target_rect.top + target_rect.bottom) / 2.0
    a_cx = (anchor_rect.left + anchor_rect.right) / 2.0
    a_cy = (anchor_rect.top + anchor_rect.bottom) / 2.0

    dx = int(round(t_cx - a_cx))
    dy = int(round(t_cy - a_cy))
    dist = round(math.hypot(dx, dy), 1)

    same_row = abs(t_cy - a_cy) <= max(target_rect.height(), anchor_rect.height(), 28) * 0.85
    if same_row and anchor_rect.right <= target_rect.left + 16:
        relation = "left"
    elif same_row and anchor_rect.left >= target_rect.right - 16:
        relation = "right"
    elif anchor_rect.bottom <= target_rect.top + 16:
        relation = "top"
    elif anchor_rect.top >= target_rect.bottom - 16:
        relation = "bottom"
    else:
        relation = "left" if abs(dx) >= abs(dy) and dx > 0 else (
            "right" if abs(dx) >= abs(dy) else ("top" if dy > 0 else "bottom")
        )

    return {"relation": relation, "dx": dx, "dy": dy, "dist": dist}


def _strip_anchor_selector(anchor_element: dict) -> dict:
    """精简锚点元素快照（移除大体积 base64 截图与嵌套锚点），保留完整可定位 selector。"""
    cleaned = copy.deepcopy(anchor_element)
    cleaned.pop("img", None)
    cleaned.pop("anchor", None)
    if isinstance(cleaned.get("path"), dict):
        cleaned["path"].pop("anchor", None)
        cleaned["path"].pop("rect", None)
        cleaned["path"].pop("similarCount", None)
    return cleaned


def validate_can_be_anchor(
    target_element: dict,
    anchor_element: dict,
    anchor_match_count: Optional[int] = None,
) -> dict[str, Any]:
    """
    校验拾取到的元素是否可以作为目标元素的稳定锚点。

    Returns:
        {"valid": True, "anchor": {...}} 或 {"valid": False, "reason": "..."}
    """
    if not isinstance(target_element, dict) or not isinstance(anchor_element, dict):
        return {"valid": False, "reason": "目标元素或锚点元素数据无效"}

    t_type = str(target_element.get("type") or "").lower()
    a_type = str(anchor_element.get("type") or "").lower()
    if t_type and a_type and t_type != a_type:
        return {"valid": False, "reason": "锚点与目标元素类型不一致（需同为网页元素或同为桌面元素）"}

    t_app = str(target_element.get("app") or "").strip().lower()
    a_app = str(anchor_element.get("app") or "").strip().lower()
    if t_app and a_app and t_app != a_app:
        return {"valid": False, "reason": f"锚点与应用不匹配（目标：{t_app}，锚点：{a_app}），需在同一窗口内拾取"}

    if t_type == "web":
        t_url = str((target_element.get("path") or {}).get("url") or "").strip()
        a_url = str((anchor_element.get("path") or {}).get("url") or "").strip()
        if t_url and a_url:
            t_host = urlparse(t_url).netloc.lower()
            a_host = urlparse(a_url).netloc.lower()
            if t_host and a_host and t_host != a_host:
                return {"valid": False, "reason": "锚点与目标元素不在同一网页域名下，无法绑定"}
    elif t_type == "uia":
        t_path = target_element.get("path")
        a_path = anchor_element.get("path")
        if isinstance(t_path, list) and isinstance(a_path, list) and t_path and a_path:
            t_win = str(t_path[0].get("name") or t_path[0].get("cls_name") or "").strip()
            a_win = str(a_path[0].get("name") or a_path[0].get("cls_name") or "").strip()
            if t_win and a_win and t_win != a_win:
                return {"valid": False, "reason": "锚点与目标元素不在同一桌面窗口内，无法绑定"}

    bad_rel, rel_reason = _is_same_or_ancestor_descendant(target_element, anchor_element)
    if bad_rel:
        return {"valid": False, "reason": rel_reason}

    anchor_text, stable_attr = _extract_static_text_and_stable_attr(anchor_element)
    if not anchor_text and not stable_attr:
        return {
            "valid": False,
            "reason": "所选元素缺少静态文本或稳定语义属性，无法作为可靠锚点（请选择带固定文字的标签、表头或标题）",
        }
    if anchor_text and _DYNAMIC_TEXT_RE.match(anchor_text) and not stable_attr:
        return {
            "valid": False,
            "reason": f"所选元素内容「{anchor_text}」疑似动态数字或时间，不适合作为静态锚点，请选择固定文字标签",
        }

    if anchor_match_count is not None:
        if anchor_match_count <= 0:
            return {"valid": False, "reason": "所选锚点元素在当前页面/窗口中无法定位，请重新拾取"}
        if anchor_match_count > 1:
            return {
                "valid": False,
                "reason": f"所选锚点在当前页面匹配到 {anchor_match_count} 个重复元素，不唯一，无法作为锚点",
            }

    t_rect = _extract_element_rect(target_element)
    a_rect = _extract_element_rect(anchor_element)
    geom = compute_relative_geometry(t_rect, a_rect)

    img_self = ""
    raw_img = anchor_element.get("img")
    if isinstance(raw_img, dict) and raw_img.get("self"):
        img_self = str(raw_img["self"])

    anchor_payload: dict[str, Any] = {
        "text": anchor_text or stable_attr,
        "relation": geom["relation"],
        "dx": geom["dx"],
        "dy": geom["dy"],
        "dist": geom["dist"],
        "selector": _strip_anchor_selector(anchor_element),
        "captured": True,
    }
    if a_rect is not None:
        anchor_payload["rect"] = [a_rect.left, a_rect.top, a_rect.right, a_rect.bottom]
    if img_self:
        anchor_payload["imageUrl"] = img_self

    return {"valid": True, "reason": "", "anchor": anchor_payload}


def disambiguate_by_anchor(
    candidates: list[Any],
    anchor_rect: Rect,
    anchor_meta: dict[str, Any],
) -> Optional[Any]:
    """
    当目标元素匹配到多个候选节点时，结合实时定位到的锚点矩形与历史相对方位/偏移，
    选出几何位置最匹配的目标元素。
    """
    if not candidates or anchor_rect is None:
        return None

    a_cx = (anchor_rect.left + anchor_rect.right) / 2.0
    a_cy = (anchor_rect.top + anchor_rect.bottom) / 2.0
    relation = str(anchor_meta.get("relation") or "").lower()
    has_offset = anchor_meta.get("dx") is not None and anchor_meta.get("dy") is not None and (
        int(anchor_meta.get("dx") or 0) != 0 or int(anchor_meta.get("dy") or 0) != 0
    )
    exp_dx = float(anchor_meta.get("dx") or 0)
    exp_dy = float(anchor_meta.get("dy") or 0)

    scored: list[tuple[float, Any]] = []
    for cand in candidates:
        rect_fn = getattr(cand, "rect", None)
        c_rect = parse_rect(rect_fn() if callable(rect_fn) else getattr(cand, "rect", None))
        if c_rect is None:
            continue
        c_cx = (c_rect.left + c_rect.right) / 2.0
        c_cy = (c_rect.top + c_rect.bottom) / 2.0
        dx = c_cx - a_cx
        dy = c_cy - a_cy

        # 方向一致性惩罚：符合预期方位的候选优先
        dir_penalty = 0.0
        if relation == "left" and dx < -12:
            dir_penalty = 5000.0
        elif relation == "right" and dx > 12:
            dir_penalty = 5000.0
        elif relation == "top" and dy < -12:
            dir_penalty = 5000.0
        elif relation == "bottom" and dy > 12:
            dir_penalty = 5000.0

        geom_score = math.hypot(dx - exp_dx, dy - exp_dy) if has_offset else math.hypot(dx, dy)
        scored.append((dir_penalty + geom_score, cand))

    if not scored:
        return None
    scored.sort(key=lambda item: item[0])
    return scored[0][1]
