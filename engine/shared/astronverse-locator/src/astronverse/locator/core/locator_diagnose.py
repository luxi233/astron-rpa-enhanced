"""
元素校验逐层断点诊断引擎（支持 Web 与桌面 UIA）。

当元素校验未找到目标时，从顶层节点向下逐层探测，精准定位第一个失配的层级与易变属性，
并生成可直接展示给用户的中文修复建议。
"""

from __future__ import annotations

import copy
import re
from typing import Any, Callable, Optional

_VOLATILE_VALUE_RE = re.compile(
    r"(?:[0-9a-f]{8,}|_\d{5,}|-\d{5,}|^el-id-|^rc-tabs-|^ant-|\d{4}[-/]\d{1,2}[-/]\d{1,2})",
    re.IGNORECASE,
)


def _format_web_node(node: dict) -> tuple[str, list[str], list[str]]:
    tag = str(node.get("tag") or node.get("value") or "*")
    enabled_attrs: list[str] = []
    volatile_attrs: list[str] = []
    for attr in node.get("attrs") or []:
        if not isinstance(attr, dict) or not attr.get("checked", True):
            continue
        name = str(attr.get("name") or "").strip()
        val = str(attr.get("value") or "").strip()
        if not name:
            continue
        pair = f"{name}={val}" if val else name
        enabled_attrs.append(pair)
        if name.lower() in ("id", "class", "name", "href", "src") and val and _VOLATILE_VALUE_RE.search(val):
            volatile_attrs.append(pair)
        elif name.lower() == "index":
            volatile_attrs.append(pair)
    desc = f"<{tag}[{', '.join(enabled_attrs[:3])}]>" if enabled_attrs else f"<{tag}>"
    return desc, enabled_attrs, volatile_attrs


def _format_uia_node(node: dict) -> tuple[str, list[str], list[str]]:
    tag = str(node.get("tag_name") or node.get("cls_name") or node.get("type") or "*")
    enabled_attrs: list[str] = []
    volatile_attrs: list[str] = []
    for key in ("name", "cls_name", "index", "automation_id"):
        val = node.get(key)
        if val is not None and str(val).strip() != "":
            pair = f"{key}={val}"
            enabled_attrs.append(pair)
            if key in ("name", "automation_id") and _VOLATILE_VALUE_RE.search(str(val)):
                volatile_attrs.append(pair)
    desc = f"<{tag}[{', '.join(enabled_attrs[:3])}]>" if enabled_attrs else f"<{tag}>"
    return desc, enabled_attrs, volatile_attrs


def _has_match(result: Any) -> bool:
    if result is None:
        return False
    if isinstance(result, list):
        return len(result) > 0
    rect_fn = getattr(result, "rect", None)
    if callable(rect_fn):
        try:
            r = rect_fn()
            return bool(r)
        except Exception:
            return False
    return True


def diagnose_validation_failure(
    element: dict,
    error_msg: str = "",
    locator_fn: Optional[Callable[[dict], Any]] = None,
) -> dict[str, Any]:
    """
    对校验失败的元素执行逐层断点诊断与易变属性分析。

    Args:
        element: 元素字典
        error_msg: 定位器抛出的原始错误文本
        locator_fn: 可选的轻量定位回调 `locator_fn(prefix_element) -> result`

    Returns:
        {
            "summary": str,
            "failed_layer_index": int,  # 0-based; -1 表示未知或整体窗口未匹配
            "failed_node": str,
            "failed_attrs": list[str],
            "volatile_attrs": list[str],
            "suggestions": list[str],
        }
    """
    if not isinstance(element, dict):
        return {
            "summary": f"未找到元素（{error_msg or '元素数据格式无效'}），建议重新拾取",
            "failed_layer_index": -1,
            "failed_node": "",
            "failed_attrs": [],
            "volatile_attrs": [],
            "suggestions": ["重新拾取目标元素"],
        }

    etype = str(element.get("type") or "").lower()
    nodes: list[dict] = []
    if etype == "web" and isinstance(element.get("path"), dict):
        raw_dirs = element["path"].get("pathDirs")
        if isinstance(raw_dirs, list):
            nodes = [n for n in raw_dirs if isinstance(n, dict) and n.get("checked", True)]
    elif isinstance(element.get("path"), list):
        nodes = [n for n in element["path"] if isinstance(n, dict) and n.get("checked", True)]

    if not nodes:
        hint = f"（{error_msg}）" if error_msg else ""
        return {
            "summary": f"未找到元素{hint}，建议点击「一键优化」或「修复元素」",
            "failed_layer_index": -1,
            "failed_node": "",
            "failed_attrs": [],
            "volatile_attrs": [],
            "suggestions": ["点击「修复元素」重新指定目标", "确认目标网页或窗口已打开"],
        }

    failed_idx = len(nodes) - 1
    probed = False

    if callable(locator_fn) and len(nodes) >= 2:
        # 从第 1 层向下逐层探测（最多探测前 8 层控制耗时），找出首个断点
        probe_indices = list(range(len(nodes)))
        if len(probe_indices) > 8:
            probe_indices = probe_indices[:4] + probe_indices[-4:]
        for idx in probe_indices:
            prefix_ele = copy.deepcopy(element)
            prefix_ele.pop("anchor", None)
            if etype == "web" and isinstance(prefix_ele.get("path"), dict):
                prefix_ele["path"].pop("anchor", None)
                prefix_ele["path"]["pathDirs"] = copy.deepcopy(nodes[: idx + 1])
                prefix_ele["path"]["xpath"] = ""
                prefix_ele["path"]["cssSelector"] = ""
            elif isinstance(prefix_ele.get("path"), list):
                prefix_ele["path"] = copy.deepcopy(nodes[: idx + 1])
            try:
                res = locator_fn(prefix_ele)
                probed = True
                if not _has_match(res):
                    failed_idx = idx
                    break
            except Exception:
                probed = True
                failed_idx = idx
                break

    target_node = nodes[failed_idx]
    if etype == "web":
        node_desc, enabled_attrs, volatile_attrs = _format_web_node(target_node)
    else:
        node_desc, enabled_attrs, volatile_attrs = _format_uia_node(target_node)

    suggestions: list[str] = []
    if failed_idx == 0 and etype != "web":
        reason = f"顶层窗口 {node_desc} 未匹配（窗口可能未打开或标题已变化）"
        suggestions.extend(["确认目标软件窗口已打开", "放宽顶层窗口 name 匹配方式为「包含」"])
    elif volatile_attrs:
        reason = (
            f"第 {failed_idx + 1} 层 {node_desc} 失配：检测到易变属性 {', '.join(volatile_attrs[:2])}，"
            "建议点击「一键优化」或取消勾选该属性"
        )
        suggestions.extend(["点击「一键优化」自动剔除易变属性", "点击「修复元素」双样本求交集"])
    elif probed:
        reason = f"定位在第 {failed_idx + 1} 层 {node_desc} 中断（前 {failed_idx} 层正常），建议放宽该层属性或点击「修复元素」"
        suggestions.extend(["检查该层属性是否已变化", "点击「修复元素」重新对齐选择器"])
    else:
        reason = f"未找到元素（末层 {node_desc} 未匹配），建议点击「一键优化」或「修复元素」"
        suggestions.extend(["点击「一键优化」", "点击「修复元素」或「捕获锚点」"])

    return {
        "summary": reason,
        "failed_layer_index": failed_idx,
        "failed_node": node_desc,
        "failed_attrs": enabled_attrs,
        "volatile_attrs": volatile_attrs,
        "suggestions": suggestions,
    }
