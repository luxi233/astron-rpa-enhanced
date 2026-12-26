"""等待任意元素（Win 桌面）指令集（WaitAnyWin）。

提供 3 个原子指令：
1. 组合多元素(win)（combine_elements）
2. 等待任意一个元素出现(win)（wait_any_element）
3. 等待任意一组元素出现(win)（wait_any_group）
"""

from __future__ import annotations

import time
from typing import Any, Callable

from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta
from astronverse.actionlib.atomic import atomicMg


def _normalize_win_target(item: Any, idx: int) -> dict[str, Any]:
    if isinstance(item, dict):
        name = str(
            item.get("label")
            or item.get("name")
            or item.get("automation_id")
            or item.get("window_title")
            or f"win_element_{idx}"
        )
        return {"name": name, "spec": item}
    s = str(item or "").strip()
    return {"name": s or f"win_element_{idx}", "spec": {"name": s} if s else {}}


def _check_win_target(
    target: dict[str, Any],
    checker: Callable[[dict[str, Any]], bool] | None = None,
) -> bool:
    spec = target.get("spec")
    if not spec:
        return False
    if callable(checker):
        return bool(checker(spec))

    # 优先通过 astronverse-winelement 的 WinEleOps.get_element_object 探测桌面控件
    try:
        from astronverse.winelement.win_ele_ops import WinEleOps

        res = WinEleOps.get_element_object(
            window_title=str(spec.get("window_title") or ""),
            name=str(spec.get("name") or ""),
            automation_id=str(spec.get("automation_id") or ""),
            control_type=str(spec.get("control_type") or ""),
            timeout=0.1,
        )
        return bool(res and (res.get("found") if isinstance(res, dict) else True))
    except Exception:
        return False


class WaitAnyWin:
    """等待任意元素（Win 桌面）指令集。"""

    @staticmethod
    @atomicMg.atomic(
        "WaitAnyWin",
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
        """组合多元素(win)：将多个桌面元素描述组合为元素组，供等待任意一组元素(win)使用。"""
        mode = str(match_mode or "all").strip().lower()
        if mode not in ("all", "any"):
            raise ValueError(f"不支持的 match_mode: {match_mode}")

        merged: list[Any] = []
        if isinstance(elements, (list, tuple)):
            merged.extend(elements)
        for slot in (element_1, element_2, element_3):
            if slot is not None and str(slot).strip() != "":
                merged.append(slot)

        normalized = [_normalize_win_target(item, i) for i, item in enumerate(merged) if item is not None]
        normalized = [t for t in normalized if t["spec"]]
        if not normalized:
            raise ValueError("组合多元素(win) 至少需要提供 1 个有效桌面元素")

        return {
            "kind": "win_element_group",
            "group_name": str(group_name or "").strip() or f"win_group_{len(normalized)}",
            "match_mode": mode,
            "elements": normalized,
        }

    @staticmethod
    @atomicMg.atomic(
        "WaitAnyWin",
        inputList=[
            atomicMg.param("elements", types="List"),
            atomicMg.param("timeout", types="Float", required=False),
            atomicMg.param("poll_interval", types="Float", required=False),
        ],
        outputList=[atomicMg.param("wait_result", types="Dict")],
    )
    def wait_any_element(
        elements: list[Any],
        timeout: float = 10.0,
        poll_interval: float = 0.2,
        checker: Callable[[dict[str, Any]], bool] | None = None,
    ) -> dict[str, Any]:
        """等待任意一个元素出现(win)：轮询多个桌面元素，任一出现立即返回匹配下标与元素信息。"""
        if not isinstance(elements, (list, tuple)) or not elements:
            raise ValueError("elements 必须为非空列表")
        targets = [_normalize_win_target(item, i) for i, item in enumerate(elements)]
        targets = [t for t in targets if t["spec"]]
        if not targets:
            raise ValueError("elements 中未包含有效的桌面元素描述")

        max_wait = max(0.0, float(timeout if timeout is not None else 10.0))
        interval = max(0.01, float(poll_interval if poll_interval is not None else 0.2))
        start = time.monotonic()

        while True:
            for idx, target in enumerate(targets):
                if _check_win_target(target, checker=checker):
                    return {
                        "found": True,
                        "matched_index": idx,
                        "matched_name": target["name"],
                        "matched_element": target["spec"],
                        "elapsed_seconds": round(time.monotonic() - start, 4),
                    }
            elapsed = time.monotonic() - start
            if elapsed >= max_wait:
                return {
                    "found": False,
                    "matched_index": -1,
                    "matched_name": "",
                    "matched_element": None,
                    "elapsed_seconds": round(elapsed, 4),
                }
            time.sleep(min(interval, max(0.0, max_wait - elapsed)))

    @staticmethod
    @atomicMg.atomic(
        "WaitAnyWin",
        inputList=[
            atomicMg.param("groups", types="List"),
            atomicMg.param("timeout", types="Float", required=False),
            atomicMg.param("poll_interval", types="Float", required=False),
        ],
        outputList=[atomicMg.param("wait_result", types="Dict")],
    )
    def wait_any_group(
        groups: list[Any],
        timeout: float = 10.0,
        poll_interval: float = 0.2,
        checker: Callable[[dict[str, Any]], bool] | None = None,
    ) -> dict[str, Any]:
        """等待任意一组元素出现(win)：轮询多组桌面元素，任一组满足条件立即返回组序号与组名。"""
        if not isinstance(groups, (list, tuple)) or not groups:
            raise ValueError("groups 必须为非空列表")

        norm_groups: list[dict[str, Any]] = []
        for g_idx, g in enumerate(groups):
            if isinstance(g, dict) and isinstance(g.get("elements"), list):
                elems = [
                    e if isinstance(e, dict) and "spec" in e else _normalize_win_target(e, i)
                    for i, e in enumerate(g["elements"])
                ]
                elems = [e for e in elems if e.get("spec")]
                norm_groups.append(
                    {
                        "group_name": str(g.get("group_name") or f"win_group_{g_idx}"),
                        "match_mode": str(g.get("match_mode") or "all").lower(),
                        "elements": elems,
                    }
                )
            elif isinstance(g, (list, tuple)):
                elems = [_normalize_win_target(e, i) for i, e in enumerate(g)]
                elems = [e for e in elems if e.get("spec")]
                norm_groups.append(
                    {
                        "group_name": f"win_group_{g_idx}",
                        "match_mode": "all",
                        "elements": elems,
                    }
                )
        norm_groups = [g for g in norm_groups if g["elements"]]
        if not norm_groups:
            raise ValueError("groups 中未包含有效的桌面元素组")

        max_wait = max(0.0, float(timeout if timeout is not None else 10.0))
        interval = max(0.01, float(poll_interval if poll_interval is not None else 0.2))
        start = time.monotonic()

        while True:
            for g_idx, grp in enumerate(norm_groups):
                results = [_check_win_target(el, checker=checker) for el in grp["elements"]]
                matched = any(results) if grp["match_mode"] == "any" else all(results)
                if matched:
                    matched_names = [el["name"] for el, ok in zip(grp["elements"], results) if ok]
                    return {
                        "found": True,
                        "matched_group_index": g_idx,
                        "matched_group_name": grp["group_name"],
                        "matched_elements": matched_names,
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
