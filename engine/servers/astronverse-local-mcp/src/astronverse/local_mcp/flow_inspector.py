"""Global Flow Block Search, Symbol Reference Finder, and Orphan Resource Cleaner."""

from __future__ import annotations

import json
import re
from typing import Any

_VAR_REF_RE = re.compile(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}")


def _extract_steps(flow_spec: dict[str, Any]) -> list[dict[str, Any]]:
    raw = flow_spec.get("steps") or flow_spec.get("nodes") or []
    return [s for s in raw if isinstance(s, dict)]


def search_flow_blocks(
    flows: dict[str, dict[str, Any]],
    query: str,
    scope: str = "all",
) -> dict[str, Any]:
    """Full-text search across one or multiple flow specs (atomic IDs, titles, inputs, outputs, variables)."""
    q = str(query or "").strip().lower()
    if not q:
        raise ValueError("query is required")
    sc = str(scope or "all").strip().lower()
    matches: list[dict[str, Any]] = []

    for flow_id, spec in (flows or {}).items():
        if not isinstance(spec, dict):
            continue
        if sc in {"all", "variables"}:
            for vname, vval in dict(spec.get("variables") or {}).items():
                if q in str(vname).lower() or q in str(vval).lower():
                    matches.append({
                        "flow_id": flow_id,
                        "kind": "variable",
                        "location": f"variables.{vname}",
                        "preview": f"{vname} = {vval!r}"[:160],
                    })
        if sc in {"all", "steps", "params"}:
            for idx, st in enumerate(_extract_steps(spec), 1):
                sid = str(st.get("id") or f"step_{idx}")
                aid = str(st.get("atomic") or st.get("atomic_id") or st.get("key") or "")
                title = str(st.get("title") or "")
                blob = json.dumps(st, ensure_ascii=False).lower()
                if sc == "steps":
                    hit = (q in aid.lower()) or (q in title.lower())
                elif sc == "params":
                    hit = q in json.dumps(st.get("inputs") or st.get("params") or {}, ensure_ascii=False).lower()
                else:
                    hit = q in blob
                if hit:
                    matches.append({
                        "flow_id": flow_id,
                        "kind": "step",
                        "step_index": idx,
                        "step_id": sid,
                        "atomic_id": aid,
                        "location": f"{flow_id}#{sid}",
                        "preview": (title or aid or blob)[:160],
                    })

    return {"ok": True, "query": query, "scope": sc, "hit_count": len(matches), "hits": matches}


def find_references(flow_spec: dict[str, Any], symbol_name: str) -> dict[str, Any]:
    """Find every read, write, and selector reference to a variable or element symbol in a flow."""
    sym = str(symbol_name or "").strip()
    if not sym:
        raise ValueError("symbol_name is required")
    refs: list[dict[str, Any]] = []

    if sym in dict(flow_spec.get("variables") or {}):
        refs.append({"kind": "declaration", "location": f"variables.{sym}", "access": "declare"})
    if sym in dict(flow_spec.get("selectors") or flow_spec.get("elements") or {}):
        refs.append({"kind": "selector_definition", "location": f"selectors.{sym}", "access": "declare"})

    for idx, st in enumerate(_extract_steps(flow_spec), 1):
        sid = str(st.get("id") or f"step_{idx}")
        aid = str(st.get("atomic") or st.get("atomic_id") or st.get("key") or "")
        inputs = dict(st.get("inputs") or st.get("params") or {})
        in_blob = json.dumps(inputs, ensure_ascii=False)
        if f"{{{{{sym}}}}}" in in_blob or sym in _VAR_REF_RE.findall(in_blob) or any(v == sym for v in inputs.values()):
            refs.append({"kind": "step_input", "step_index": idx, "step_id": sid, "atomic_id": aid, "access": "read"})
        outputs = st.get("outputs") or st.get("output") or []
        out_names = [outputs] if isinstance(outputs, str) else (list(outputs) if isinstance(outputs, list) else list(outputs.values()) if isinstance(outputs, dict) else [])
        if sym in [str(o) for o in out_names]:
            refs.append({"kind": "step_output", "step_index": idx, "step_id": sid, "atomic_id": aid, "access": "write"})

    return {"ok": True, "symbol": sym, "reference_count": len(refs), "references": refs}


def find_orphan_resources(flow_spec: dict[str, Any], clean: bool = False) -> dict[str, Any]:
    """Identify (and optionally prune) declared variables and selectors that are never referenced by any step."""
    spec = json.loads(json.dumps(dict(flow_spec or {})))
    steps_blob = json.dumps(_extract_steps(spec), ensure_ascii=False)
    referenced_vars = set(_VAR_REF_RE.findall(steps_blob))

    # Also treat explicit step output names as referenced
    for st in _extract_steps(spec):
        outs = st.get("outputs") or st.get("output") or []
        if isinstance(outs, str):
            referenced_vars.add(outs)
        elif isinstance(outs, list):
            referenced_vars.update(str(x) for x in outs)
        elif isinstance(outs, dict):
            referenced_vars.update(str(x) for x in outs.values())

    declared_vars = dict(spec.get("variables") or {})
    orphan_vars = sorted(k for k in declared_vars if k not in referenced_vars and k not in steps_blob)

    sel_key = "selectors" if "selectors" in spec else ("elements" if "elements" in spec else "selectors")
    declared_sels = dict(spec.get(sel_key) or {})
    orphan_sels = sorted(k for k in declared_sels if k not in steps_blob)

    cleaned_spec = None
    if clean:
        for k in orphan_vars:
            declared_vars.pop(k, None)
        if "variables" in spec:
            spec["variables"] = declared_vars
        for k in orphan_sels:
            declared_sels.pop(k, None)
        if sel_key in spec:
            spec[sel_key] = declared_sels
        cleaned_spec = spec

    return {
        "ok": True,
        "orphan_variables": orphan_vars,
        "orphan_selectors": orphan_sels,
        "total_orphans": len(orphan_vars) + len(orphan_sels),
        "cleaned": bool(clean),
        "cleaned_spec": cleaned_spec,
    }
