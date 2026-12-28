"""Surgical large-flow navigation, preview-before-apply patching, variable refactoring, and desktop window validation."""

from __future__ import annotations

import copy
import re
from typing import Any


def build_flow_outline(nodes: list[dict[str, Any]]) -> dict[str, Any]:
    """Return a compact, low-token step outline of a flow."""
    items: list[dict[str, Any]] = []
    for idx, n in enumerate(nodes or []):
        if not isinstance(n, dict):
            continue
        items.append(
            {
                "index": idx,
                "id": str(n.get("id") or f"step_{idx}"),
                "atomic_id": str(n.get("atomic_id") or n.get("key") or ""),
                "title": str(n.get("title") or n.get("alias") or ""),
                "output": str(n.get("output") or ""),
            }
        )
    return {"total_steps": len(items), "outline": items}


def build_flow_structure(nodes: list[dict[str, Any]]) -> dict[str, Any]:
    """Extract control-flow skeleton (loops, conditionals, try/except, subflow calls)."""
    skeleton: list[dict[str, Any]] = []
    ctrl_hints = ("if", "else", "for", "while", "loop", "try", "catch", "except", "subflow", "spawn", "parallel")
    for idx, n in enumerate(nodes or []):
        if not isinstance(n, dict):
            continue
        aid = str(n.get("atomic_id") or n.get("key") or "")
        low = aid.lower()
        if any(h in low for h in ctrl_hints):
            skeleton.append(
                {
                    "index": idx,
                    "id": str(n.get("id") or f"step_{idx}"),
                    "atomic_id": aid,
                    "title": str(n.get("title") or ""),
                }
            )
    return {"total_steps": len(nodes or []), "control_block_count": len(skeleton), "blocks": skeleton}


def slice_flow_segment(nodes: list[dict[str, Any]], start_index: int = 0, count: int = 20) -> dict[str, Any]:
    """Return a paginated slice of a large flow to avoid overflowing AI context windows."""
    total = len(nodes or [])
    start = max(0, min(int(start_index), total))
    limit = max(1, min(int(count), 100))
    end = min(total, start + limit)
    return {
        "total_steps": total,
        "start_index": start,
        "end_index": end,
        "has_more": end < total,
        "nodes": copy.deepcopy((nodes or [])[start:end]),
    }


def search_flow_nodes(nodes: list[dict[str, Any]], query: str) -> dict[str, Any]:
    """Search across atomic_id, title, params, and outputs within a flow."""
    q = str(query or "").strip().lower()
    hits: list[dict[str, Any]] = []
    for idx, n in enumerate(nodes or []):
        if not isinstance(n, dict):
            continue
        blob = f"{n.get('id', '')} {n.get('atomic_id', '')} {n.get('key', '')} {n.get('title', '')} {n.get('output', '')} {n.get('params', '')}".lower()
        if not q or q in blob:
            hits.append({"index": idx, "node": copy.deepcopy(n)})
    return {"query": query, "match_count": len(hits), "matches": hits}


def preview_and_apply_patch(
    nodes: list[dict[str, Any]],
    patch_ops: list[dict[str, Any]],
    apply: bool = False,
) -> dict[str, Any]:
    """Preview (or apply) structured node patch operations (insert, replace, delete, update_params) with a diff summary."""
    working = copy.deepcopy(list(nodes or []))
    diff_entries: list[dict[str, Any]] = []

    for op_item in patch_ops or []:
        if not isinstance(op_item, dict):
            continue
        op = str(op_item.get("op") or "").strip().lower()
        idx = int(op_item.get("index", len(working)) or 0)

        if op == "insert":
            pos = max(0, min(idx, len(working)))
            node = copy.deepcopy(dict(op_item.get("node") or {}))
            working.insert(pos, node)
            diff_entries.append({"op": "insert", "index": pos, "after": node})
        elif op == "replace":
            if 0 <= idx < len(working):
                before = copy.deepcopy(working[idx])
                after = copy.deepcopy(dict(op_item.get("node") or {}))
                working[idx] = after
                diff_entries.append({"op": "replace", "index": idx, "before": before, "after": after})
        elif op == "delete":
            if 0 <= idx < len(working):
                removed = working.pop(idx)
                diff_entries.append({"op": "delete", "index": idx, "before": removed})
        elif op == "update_params":
            if 0 <= idx < len(working):
                before_p = copy.deepcopy(working[idx].get("params") or {})
                merged_p = {**before_p, **dict(op_item.get("params") or {})}
                working[idx]["params"] = merged_p
                diff_entries.append({"op": "update_params", "index": idx, "before_params": before_p, "after_params": merged_p})

    return {
        "mode": "applied" if apply else "preview",
        "before_count": len(nodes or []),
        "after_count": len(working),
        "change_count": len(diff_entries),
        "diff": diff_entries,
        "nodes": working if apply else list(nodes or []),
        "preview_nodes": working,
    }


def rename_flow_variable(
    nodes: list[dict[str, Any]],
    old_name: str,
    new_name: str,
    variables: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Safely rename a variable across all output bindings, ``{{old_name}}`` references, and variable declarations."""
    old_k = str(old_name or "").strip()
    new_k = str(new_name or "").strip()
    if not old_k or not new_k:
        raise ValueError("old_name and new_name are required")
    if old_k == new_k:
        return {"renamed": False, "replacements": 0, "nodes": copy.deepcopy(nodes or []), "variables": dict(variables or {})}

    ref_re = re.compile(r"\{\{\s*" + re.escape(old_k) + r"(\b[^}]*)\}\}")
    replacements = 0

    def _walk(obj: Any) -> Any:
        nonlocal replacements
        if isinstance(obj, str):
            new_s, cnt = ref_re.subn(lambda m: "{{" + new_k + m.group(1) + "}}", obj)
            replacements += cnt
            return new_s
        if isinstance(obj, list):
            return [_walk(x) for x in obj]
        if isinstance(obj, dict):
            return {k: _walk(v) for k, v in obj.items()}
        return obj

    updated_nodes: list[dict[str, Any]] = []
    for n in copy.deepcopy(nodes or []):
        if isinstance(n, dict):
            if str(n.get("output") or "").strip() == old_k:
                n["output"] = new_k
                replacements += 1
            if "params" in n:
                n["params"] = _walk(n["params"])
        updated_nodes.append(n)

    updated_vars = dict(variables or {})
    if old_k in updated_vars:
        updated_vars[new_k] = updated_vars.pop(old_k)
        replacements += 1

    return {
        "renamed": replacements > 0,
        "old_name": old_k,
        "new_name": new_k,
        "replacements": replacements,
        "nodes": updated_nodes,
        "variables": updated_vars,
    }


def validate_desktop_window_selector(
    windows: list[dict[str, Any]],
    title_regex: str = "",
    class_regex: str = "",
    process_name: str = "",
) -> dict[str, Any]:
    """Analyze a list of desktop windows and validate whether a selector matches uniquely."""
    matched: list[dict[str, Any]] = []
    for w in windows or []:
        if not isinstance(w, dict):
            continue
        title = str(w.get("title") or "")
        cls = str(w.get("class_name") or w.get("class") or "")
        proc = str(w.get("process_name") or w.get("process") or "")
        if title_regex and not re.search(title_regex, title, re.IGNORECASE):
            continue
        if class_regex and not re.search(class_regex, cls, re.IGNORECASE):
            continue
        if process_name and process_name.lower() not in proc.lower():
            continue
        matched.append(w)
    return {
        "total_windows": len(windows or []),
        "match_count": len(matched),
        "is_unique": len(matched) == 1,
        "matches": matched[:20],
    }
