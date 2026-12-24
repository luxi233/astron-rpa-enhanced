"""Bidirectional designer canvas semantics extraction and atomic patch engine for AI Agents."""

from __future__ import annotations

import copy
import uuid
from enum import StrEnum
from typing import Any

from astronverse.local_mcp.catalog import AtomicCatalog
from pydantic import BaseModel, Field


class PatchAction(StrEnum):
    ADD = "add"
    UPDATE = "update"
    DELETE = "delete"
    MOVE = "move"
    TOGGLE = "toggle"


class CanvasPatchOp(BaseModel):
    action: PatchAction
    node_id: str | None = None
    index: int | None = None
    atomic_id: str | None = None
    alias: str | None = None
    args: dict[str, Any] = Field(default_factory=dict)
    output_var: str | None = None
    enabled: bool | None = None


class CanvasPatchRequest(BaseModel):
    ops: list[CanvasPatchOp] = Field(default_factory=list)


class CanvasPatchEngine:
    """Extracts compact LLM-friendly semantics from designer nodes and applies validated patches."""

    def __init__(self, catalog: AtomicCatalog):
        self.catalog = catalog

    @staticmethod
    def extract_semantics(nodes: list[dict[str, Any]]) -> dict[str, Any]:
        """Strip visual noise and return a token-compact semantic outline of the flow canvas."""
        outline: list[dict[str, Any]] = []
        for idx, raw in enumerate(nodes):
            inputs = raw.get("args") or raw.get("inputList") or {}
            outline.append(
                {
                    "index": idx,
                    "id": str(raw.get("id", f"node_{idx}")),
                    "atomic_id": str(raw.get("atomic_id") or raw.get("key") or ""),
                    "alias": str(raw.get("alias") or raw.get("title") or ""),
                    "enabled": not bool(raw.get("disabled", False)),
                    "args": inputs,
                    "output_var": raw.get("output_var"),
                }
            )
        return {"node_count": len(outline), "nodes": outline}

    def apply_patch(
        self,
        nodes: list[dict[str, Any]],
        patch: CanvasPatchRequest,
    ) -> dict[str, Any]:
        """Validate and atomically apply a sequence of canvas edits."""
        working = copy.deepcopy(nodes)
        applied: list[dict[str, Any]] = []

        for op in patch.ops:
            if op.action == PatchAction.ADD:
                if not op.atomic_id:
                    raise ValueError("ADD patch requires 'atomic_id'.")
                if self.catalog.get(op.atomic_id) is None:
                    raise ValueError(f"Unknown atomic_id in ADD patch: '{op.atomic_id}'.")
                new_id = op.node_id or f"atom_{uuid.uuid4().hex[:10]}"
                new_node = {
                    "id": new_id,
                    "key": op.atomic_id,
                    "atomic_id": op.atomic_id,
                    "alias": op.alias or op.atomic_id,
                    "args": dict(op.args),
                    "output_var": op.output_var,
                    "disabled": False if op.enabled is None else (not op.enabled),
                }
                insert_at = len(working) if op.index is None else max(0, min(op.index, len(working)))
                working.insert(insert_at, new_node)
                applied.append({"action": "add", "node_id": new_id, "index": insert_at})

            elif op.action == PatchAction.UPDATE:
                idx = self._find_index(working, op.node_id)
                target = working[idx]
                if op.atomic_id:
                    if self.catalog.get(op.atomic_id) is None:
                        raise ValueError(f"Unknown atomic_id in UPDATE patch: '{op.atomic_id}'.")
                    target["atomic_id"] = op.atomic_id
                    target["key"] = op.atomic_id
                if op.alias is not None:
                    target["alias"] = op.alias
                if op.args:
                    merged = dict(target.get("args") or {})
                    merged.update(op.args)
                    target["args"] = merged
                if op.output_var is not None:
                    target["output_var"] = op.output_var
                if op.enabled is not None:
                    target["disabled"] = not op.enabled
                applied.append({"action": "update", "node_id": target["id"], "index": idx})

            elif op.action == PatchAction.DELETE:
                idx = self._find_index(working, op.node_id)
                removed = working.pop(idx)
                applied.append({"action": "delete", "node_id": removed.get("id"), "index": idx})

            elif op.action == PatchAction.MOVE:
                idx = self._find_index(working, op.node_id)
                if op.index is None:
                    raise ValueError("MOVE patch requires target 'index'.")
                item = working.pop(idx)
                dest = max(0, min(op.index, len(working)))
                working.insert(dest, item)
                applied.append({"action": "move", "node_id": item.get("id"), "from": idx, "to": dest})

            elif op.action == PatchAction.TOGGLE:
                idx = self._find_index(working, op.node_id)
                target = working[idx]
                if op.enabled is None:
                    target["disabled"] = not bool(target.get("disabled", False))
                else:
                    target["disabled"] = not op.enabled
                applied.append({"action": "toggle", "node_id": target.get("id"), "enabled": not target["disabled"]})

        return {
            "applied_count": len(applied),
            "applied_ops": applied,
            "nodes": working,
            "semantics": self.extract_semantics(working),
        }

    @staticmethod
    def _find_index(nodes: list[dict[str, Any]], node_id: str | None) -> int:
        if not node_id:
            raise ValueError("Patch operation requires 'node_id'.")
        for idx, node in enumerate(nodes):
            if str(node.get("id")) == node_id:
                return idx
        raise KeyError(f"Canvas node '{node_id}' not found.")

    def repair_failed_step(
        self,
        nodes: list[dict[str, Any]],
        failed_node_id: str,
        replacement_args: dict[str, Any] | None = None,
        replacement_atomic_id: str | None = None,
        alias: str | None = None,
        disable_on_fallback: bool = False,
    ) -> dict[str, Any]:
        """Atomically repair a failed canvas step and return the updated nodes and diff."""
        idx = self._find_index(nodes, failed_node_id)
        before = copy.deepcopy(nodes[idx])
        ops: list[CanvasPatchOp] = []
        if disable_on_fallback and not replacement_args and not replacement_atomic_id:
            ops.append(CanvasPatchOp(action=PatchAction.TOGGLE, node_id=failed_node_id, enabled=False))
        else:
            ops.append(
                CanvasPatchOp(
                    action=PatchAction.UPDATE,
                    node_id=failed_node_id,
                    atomic_id=replacement_atomic_id,
                    alias=alias,
                    args=dict(replacement_args or {}),
                    enabled=True,
                )
            )
        patched = self.apply_patch(nodes, CanvasPatchRequest(ops=ops))
        return {
            "repaired_node_id": failed_node_id,
            "before": before,
            "after": patched["nodes"][idx],
            "nodes": patched["nodes"],
            "semantics": patched["semantics"],
        }

    @staticmethod
    def manage_variables(
        variables: list[dict[str, Any]],
        action: str,
        name: str = "",
        value: Any = None,
        new_name: str = "",
        var_type: str = "Str",
        query: str = "",
    ) -> dict[str, Any]:
        """List, search, get, set, ensure, rename, or delete flow variables."""
        items = copy.deepcopy(variables)
        act = action.lower().strip()
        if act == "list":
            return {"count": len(items), "variables": items}
        if act == "search":
            q = (query or name).lower().strip()
            matched = [v for v in items if q in str(v.get("name", "")).lower()]
            return {"count": len(matched), "variables": matched}
        if act == "get":
            for v in items:
                if str(v.get("name")) == name:
                    return {"found": True, "variable": v}
            return {"found": False, "variable": None}
        if act in {"set", "ensure"}:
            if not name:
                raise ValueError("Variable operation requires 'name'.")
            for v in items:
                if str(v.get("name")) == name:
                    if act == "set":
                        v["default"] = value
                        if var_type:
                            v["type"] = var_type
                    return {"created": False, "variable": v, "variables": items}
            created = {"name": name, "type": var_type or "Str", "default": value}
            items.append(created)
            return {"created": True, "variable": created, "variables": items}
        if act == "rename":
            if not name or not new_name:
                raise ValueError("Rename requires both 'name' and 'new_name'.")
            if any(str(v.get("name")) == new_name for v in items):
                raise ValueError(f"Variable '{new_name}' already exists.")
            for v in items:
                if str(v.get("name")) == name:
                    v["name"] = new_name
                    return {"renamed": True, "old_name": name, "new_name": new_name, "variables": items}
            raise KeyError(f"Variable '{name}' not found.")
        if act == "delete":
            before_n = len(items)
            items = [v for v in items if str(v.get("name")) != name]
            return {"deleted": len(items) < before_n, "variables": items}
        raise ValueError(f"Unsupported variable action: '{action}'.")
