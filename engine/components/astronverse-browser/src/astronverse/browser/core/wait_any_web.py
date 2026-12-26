"""等待任意元素（Web）指令集（WaitAnyWeb）。

提供 3 个原子指令：
1. 组合多元素(web)（combine_elements）
2. 等待任意一个元素出现(web)（wait_any_element）
3. 等待任意一组元素出现(web)（wait_any_group）
"""

from __future__ import annotations

import json
import time
from typing import Any, Callable

from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta
from astronverse.actionlib.atomic import atomicMg


def _normalize_web_target(item: Any, idx: int) -> dict[str, Any]:
    if isinstance(item, dict):
        selector = str(item.get("selector") or item.get("xpath") or item.get("css") or "").strip()
        name = str(item.get("name") or item.get("label") or selector or f"element_{idx}")
        return {"name": name, "selector": selector, "raw": item}
    s = str(item or "").strip()
    return {"name": s or f"element_{idx}", "selector": s, "raw": item}


def _check_web_selector(
    browser_obj: Any,
    selector: str,
    require_visible: bool = True,
    frame_url_match: str = "",
    checker: Callable[[str], bool] | None = None,
) -> bool:
    if not selector:
        return False
    if callable(checker):
        return bool(checker(selector))

    js = (
        "(() => {"
        f"  const sel = {json.dumps(selector)};"
        f"  const reqVis = {'true' if require_visible else 'false'};"
        "  let el = null;"
        "  if (sel.startsWith('/') || sel.startsWith('(')) {"
        "    el = document.evaluate(sel, document, null, XPathResult.FIRST_ORDERED_NODE_TYPE, null).singleNodeValue;"
        "  } else {"
        "    try { el = document.querySelector(sel); } catch (e) { el = null; }"
        "  }"
        "  if (!el || !el.isConnected) return false;"
        "  if (!reqVis) return true;"
        "  const st = window.getComputedStyle(el);"
        "  const r = el.getBoundingClientRect();"
        "  return !!st && st.display !== 'none' && st.visibility !== 'hidden' && parseFloat(st.opacity || '1') > 0 && (r.width > 0 || r.height > 0);"
        "})()"
    )

    if browser_obj is not None and hasattr(browser_obj, "send_browser_extension"):
        payload: dict[str, Any] = {"code": js, "url": getattr(browser_obj, "url", "") or ""}
        if str(frame_url_match or "").strip():
            payload["frameUrlMatch"] = str(frame_url_match).strip()
        resp = browser_obj.send_browser_extension(
            browser_type=getattr(browser_obj, "browser_type", None),
            key="runJS",
            data=payload,
        )
        if isinstance(resp, dict) and isinstance(resp.get("data"), dict) and "result" in resp["data"]:
            return bool(resp["data"]["result"])
        return bool(resp)

    if browser_obj is not None and hasattr(browser_obj, "evaluate"):
        return bool(browser_obj.evaluate(js))

    if isinstance(browser_obj, str) and browser_obj.strip():
        from astronverse.browser.core.cdp_backend import _DEFAULT_MANAGER

        return bool(_DEFAULT_MANAGER.evaluate(browser_obj.strip(), js))

    raise ValueError("必须提供有效的 browser_obj、受控浏览器会话 ID 或 checker")


class WaitAnyWeb:
    """等待任意元素（Web）指令集。"""

    @staticmethod
    @atomicMg.atomic(
        "WaitAnyWeb",
        inputList=[
            atomicMg.param("elements", types="List", required=False),
            atomicMg.param("element_1", types="Any", required=False),
            atomicMg.param("element_2", types="Any", required=False),
            atomicMg.param("element_3", types="Any", required=False),
            atomicMg.param("group_name", types="Str", required=False),
            atomicMg.param(
                "match_mode",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.SELECT.value,
                    params={
                        "filters": [
                            {"label": "组内全部出现 (all)", "value": "all"},
                            {"label": "组内任意出现 (any)", "value": "any"},
                        ]
                    },
                ),
                required=False,
            ),
        ],
        outputList=[atomicMg.param("element_group", types="Dict")],
    )
    def combine_elements(
        elements: list[Any] | None = None,
        element_1: Any = None,
        element_2: Any = None,
        element_3: Any = None,
        group_name: str = "",
        match_mode: str = "all",
    ) -> dict[str, Any]:
        """组合多元素(web)：将多个网页元素选择器组合为元素组，供等待任意一组元素指令使用。"""
        mode = str(match_mode or "all").strip().lower()
        if mode not in ("all", "any"):
            raise ValueError(f"不支持的 match_mode: {match_mode}")

        merged: list[Any] = []
        if isinstance(elements, (list, tuple)):
            merged.extend(elements)
        for slot in (element_1, element_2, element_3):
            if slot is not None and str(slot).strip() != "":
                merged.append(slot)

        normalized = [_normalize_web_target(item, i) for i, item in enumerate(merged) if item is not None]
        normalized = [t for t in normalized if t["selector"]]
        if not normalized:
            raise ValueError("组合多元素(web) 至少需要提供 1 个有效元素选择器")

        return {
            "kind": "web_element_group",
            "group_name": str(group_name or "").strip() or f"web_group_{len(normalized)}",
            "match_mode": mode,
            "elements": normalized,
        }

    @staticmethod
    @atomicMg.atomic(
        "WaitAnyWeb",
        inputList=[
            atomicMg.param("browser_obj", types="Any"),
            atomicMg.param("elements", types="List"),
            atomicMg.param("timeout", types="Float", required=False),
            atomicMg.param("poll_interval", types="Float", required=False),
            atomicMg.param("require_visible", types="Bool", required=False),
            atomicMg.param("frame_url_match", types="Str", required=False),
        ],
        outputList=[atomicMg.param("wait_result", types="Dict")],
    )
    def wait_any_element(
        browser_obj: Any,
        elements: list[Any],
        timeout: float = 10.0,
        poll_interval: float = 0.2,
        require_visible: bool = True,
        frame_url_match: str = "",
        checker: Callable[[str], bool] | None = None,
    ) -> dict[str, Any]:
        """等待任意一个元素出现(web)：轮询多个网页元素，任一出现立即返回匹配下标与选择器。"""
        if not isinstance(elements, (list, tuple)) or not elements:
            raise ValueError("elements 必须为非空列表")
        targets = [_normalize_web_target(item, i) for i, item in enumerate(elements)]
        targets = [t for t in targets if t["selector"]]
        if not targets:
            raise ValueError("elements 中未包含有效的元素选择器")

        max_wait = max(0.0, float(timeout if timeout is not None else 10.0))
        interval = max(0.01, float(poll_interval if poll_interval is not None else 0.2))
        start = time.monotonic()

        while True:
            for idx, target in enumerate(targets):
                if _check_web_selector(
                    browser_obj,
                    target["selector"],
                    require_visible=require_visible,
                    frame_url_match=frame_url_match,
                    checker=checker,
                ):
                    return {
                        "found": True,
                        "matched_index": idx,
                        "matched_name": target["name"],
                        "matched_selector": target["selector"],
                        "elapsed_seconds": round(time.monotonic() - start, 4),
                    }
            elapsed = time.monotonic() - start
            if elapsed >= max_wait:
                return {
                    "found": False,
                    "matched_index": -1,
                    "matched_name": "",
                    "matched_selector": "",
                    "elapsed_seconds": round(elapsed, 4),
                }
            time.sleep(min(interval, max(0.0, max_wait - elapsed)))

    @staticmethod
    @atomicMg.atomic(
        "WaitAnyWeb",
        inputList=[
            atomicMg.param("browser_obj", types="Any"),
            atomicMg.param("groups", types="List"),
            atomicMg.param("timeout", types="Float", required=False),
            atomicMg.param("poll_interval", types="Float", required=False),
            atomicMg.param("require_visible", types="Bool", required=False),
            atomicMg.param("frame_url_match", types="Str", required=False),
        ],
        outputList=[atomicMg.param("wait_result", types="Dict")],
    )
    def wait_any_group(
        browser_obj: Any,
        groups: list[Any],
        timeout: float = 10.0,
        poll_interval: float = 0.2,
        require_visible: bool = True,
        frame_url_match: str = "",
        checker: Callable[[str], bool] | None = None,
    ) -> dict[str, Any]:
        """等待任意一组元素出现(web)：轮询多组网页元素，任一组满足条件立即返回组序号与组名。"""
        if not isinstance(groups, (list, tuple)) or not groups:
            raise ValueError("groups 必须为非空列表")

        norm_groups: list[dict[str, Any]] = []
        for g_idx, g in enumerate(groups):
            if isinstance(g, dict) and isinstance(g.get("elements"), list):
                elems = [_normalize_web_target(e, i) for i, e in enumerate(g["elements"])]
                elems = [e for e in elems if e["selector"]]
                norm_groups.append(
                    {
                        "group_name": str(g.get("group_name") or f"group_{g_idx}"),
                        "match_mode": str(g.get("match_mode") or "all").lower(),
                        "elements": elems,
                    }
                )
            elif isinstance(g, (list, tuple)):
                elems = [_normalize_web_target(e, i) for i, e in enumerate(g)]
                elems = [e for e in elems if e["selector"]]
                norm_groups.append(
                    {
                        "group_name": f"group_{g_idx}",
                        "match_mode": "all",
                        "elements": elems,
                    }
                )
        norm_groups = [g for g in norm_groups if g["elements"]]
        if not norm_groups:
            raise ValueError("groups 中未包含有效的元素组")

        max_wait = max(0.0, float(timeout if timeout is not None else 10.0))
        interval = max(0.01, float(poll_interval if poll_interval is not None else 0.2))
        start = time.monotonic()

        while True:
            for g_idx, grp in enumerate(norm_groups):
                results = [
                    _check_web_selector(
                        browser_obj,
                        el["selector"],
                        require_visible=require_visible,
                        frame_url_match=frame_url_match,
                        checker=checker,
                    )
                    for el in grp["elements"]
                ]
                matched = any(results) if grp["match_mode"] == "any" else all(results)
                if matched:
                    matched_sels = [el["selector"] for el, ok in zip(grp["elements"], results) if ok]
                    return {
                        "found": True,
                        "matched_group_index": g_idx,
                        "matched_group_name": grp["group_name"],
                        "matched_elements": matched_sels,
                        "elapsed_seconds": round(time.monotonic() - start, 4),
                    }
            elapsed = time.monotonic() - start
            if elapsed >= max_wait:
                return {
                    "found": False,
                    "matched_group_index": -1,
                    "matched_group_name": "",
                    "matched_elements": [],
                    "elapsed_seconds": round(elapsed, 4),
                }
            time.sleep(min(interval, max(0.0, max_wait - elapsed)))
