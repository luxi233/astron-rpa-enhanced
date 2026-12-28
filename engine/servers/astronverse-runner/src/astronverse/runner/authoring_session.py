"""Optimistic-concurrency transactional flow authoring session with Undo/Redo, AI Change Review, and Subflow Extraction."""

from __future__ import annotations

import copy
import datetime as _dt
import json
import re
import uuid
from pathlib import Path
from typing import Any

_VAR_REF_RE = re.compile(r"(?:\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}|\$\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\})")


def _collect_var_refs(obj: Any) -> set[str]:
    refs: set[str] = set()
    if isinstance(obj, str):
        for m in _VAR_REF_RE.finditer(obj):
            refs.add(m.group(1) or m.group(2))
    elif isinstance(obj, dict):
        for v in obj.values():
            refs.update(_collect_var_refs(v))
    elif isinstance(obj, list):
        for v in obj:
            refs.update(_collect_var_refs(v))
    return refs


def _collect_step_outputs(step: dict[str, Any]) -> set[str]:
    outs: set[str] = set()
    for field in ("output", "output_var", "save_as", "assign_to"):
        val = step.get(field)
        if isinstance(val, str) and val.strip():
            outs.add(val.strip())
    if isinstance(step.get("outputs"), dict):
        for v in step["outputs"].values():
            if isinstance(v, str) and v.strip():
                outs.add(v.strip())
    elif isinstance(step.get("outputs"), list):
        for v in step["outputs"]:
            if isinstance(v, str) and v.strip():
                outs.add(v.strip())
    return outs


def _diff_steps(before_steps: list[dict[str, Any]], after_steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    before_by_id = {str(s.get("id") or f"idx_{i}"): (i, s) for i, s in enumerate(before_steps)}
    after_by_id = {str(s.get("id") or f"idx_{i}"): (i, s) for i, s in enumerate(after_steps)}
    diffs: list[dict[str, Any]] = []
    for sid, (idx, step) in after_by_id.items():
        if sid not in before_by_id:
            diffs.append({"kind": "added", "step_id": sid, "to_index": idx, "atomic": step.get("atomic", "")})
        else:
            old_idx, old_step = before_by_id[sid]
            if old_step != step:
                diffs.append({"kind": "modified", "step_id": sid, "from_index": old_idx, "to_index": idx})
            elif old_idx != idx:
                diffs.append({"kind": "moved", "step_id": sid, "from_index": old_idx, "to_index": idx})
    for sid, (old_idx, step) in before_by_id.items():
        if sid not in after_by_id:
            diffs.append({"kind": "removed", "step_id": sid, "from_index": old_idx, "atomic": step.get("atomic", "")})
    return diffs


def _apply_edits(flow_payload: dict[str, Any], edits: list[dict[str, Any]]) -> dict[str, Any]:
    doc = copy.deepcopy(flow_payload)
    steps: list[dict[str, Any]] = list(doc.get("steps") or [])
    for edit in edits or []:
        if not isinstance(edit, dict):
            continue
        op = str(edit.get("op") or "").strip().lower()
        if op == "insert_step":
            step = copy.deepcopy(edit.get("step") or {})
            if not step.get("id"):
                step["id"] = f"step_{uuid.uuid4().hex[:8]}"
            idx = edit.get("index")
            if idx is None or int(idx) >= len(steps):
                steps.append(step)
            else:
                steps.insert(max(0, int(idx)), step)
        elif op == "replace_step":
            sid = str(edit.get("step_id") or "")
            new_step = copy.deepcopy(edit.get("step") or {})
            replaced = False
            for i, s in enumerate(steps):
                if str(s.get("id") or "") == sid:
                    if not new_step.get("id"):
                        new_step["id"] = sid
                    steps[i] = new_step
                    replaced = True
                    break
            if not replaced:
                raise ValueError(f"Step not found for replace_step: {sid}")
        elif op == "remove_step":
            sid = str(edit.get("step_id") or "")
            before = len(steps)
            steps = [s for s in steps if str(s.get("id") or "") != sid]
            if len(steps) == before:
                raise ValueError(f"Step not found for remove_step: {sid}")
        elif op == "move_step":
            sid = str(edit.get("step_id") or "")
            to_index = max(0, int(edit.get("to_index", 0)))
            found_idx = next((i for i, s in enumerate(steps) if str(s.get("id") or "") == sid), -1)
            if found_idx < 0:
                raise ValueError(f"Step not found for move_step: {sid}")
            item = steps.pop(found_idx)
            steps.insert(min(to_index, len(steps)), item)
        elif op == "set_steps_enabled":
            ids = {str(x) for x in (edit.get("step_ids") or [])}
            enabled = bool(edit.get("enabled", True))
            for s in steps:
                if str(s.get("id") or "") in ids:
                    s["enabled"] = enabled
        elif op == "update_meta":
            for k, v in (edit.get("meta") or {}).items():
                if k != "steps":
                    doc[k] = v
        else:
            raise ValueError(f"Unsupported authoring edit op: {op}")

    doc["steps"] = steps
    return doc


class FlowAuthoringSessionManager:
    """Manages human-AI co-authoring flow sessions with optimistic locking, Undo/Redo, and staged change reviews."""

    def __init__(self, store_path: Path | str) -> None:
        self.store_path = Path(store_path).expanduser().resolve()
        self.store_path.parent.mkdir(parents=True, exist_ok=True)

    def _load(self) -> dict[str, Any]:
        if not self.store_path.exists():
            return {"sessions": {}}
        try:
            data = json.loads(self.store_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("sessions"), dict):
                return data
        except Exception:
            pass
        return {"sessions": {}}

    def _save(self, data: dict[str, Any]) -> None:
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        self.store_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def open_session(self, flow_id: str, flow_payload: dict[str, Any] | None = None) -> dict[str, Any]:
        fid = str(flow_id or "").strip()
        if not fid:
            raise ValueError("flow_id is required")
        data = self._load()
        base_doc = copy.deepcopy(flow_payload) if isinstance(flow_payload, dict) else {"id": fid, "steps": []}
        base_doc.setdefault("steps", [])
        session = {
            "flow_id": fid,
            "version": 1,
            "current_flow": base_doc,
            "undo_stack": [],
            "redo_stack": [],
            "pending_reviews": {},
            "commits": [
                {
                    "commit_id": f"cmt_{uuid.uuid4().hex[:8]}",
                    "version": 1,
                    "origin": "system",
                    "summary": "Session opened",
                    "ts": _dt.datetime.now(_dt.timezone.utc).isoformat(),
                }
            ],
        }
        data["sessions"][fid] = session
        self._save(data)
        return self._public_state(session)

    def get_session(self, flow_id: str) -> dict[str, Any]:
        fid = str(flow_id or "").strip()
        data = self._load()
        sess = data["sessions"].get(fid)
        if not sess:
            return {"ok": True, "exists": False, "flow_id": fid}
        return self._public_state(sess)

    def commit_batch(
        self,
        flow_id: str,
        base_version: int,
        edits: list[dict[str, Any]],
        origin: str = "user",
        summary: str = "",
        require_review: bool = False,
    ) -> dict[str, Any]:
        fid = str(flow_id or "").strip()
        data = self._load()
        sess = data["sessions"].get(fid)
        if not sess:
            raise ValueError(f"Authoring session not found: {fid}")

        cur_ver = int(sess["version"])
        if int(base_version) != cur_ver:
            return {
                "ok": False,
                "status": "version_conflict",
                "flow_id": fid,
                "expected_version": int(base_version),
                "current_version": cur_ver,
                "message": f"Optimistic lock conflict: base_version={base_version} != current_version={cur_ver}",
            }

        before_flow = sess["current_flow"]
        after_flow = _apply_edits(before_flow, edits)
        diffs = _diff_steps(before_flow.get("steps") or [], after_flow.get("steps") or [])
        if after_flow == before_flow:
            return {"ok": True, "status": "unchanged", "flow_id": fid, "version": cur_ver, "diffs": []}

        if require_review:
            rev_id = f"rev_{uuid.uuid4().hex[:8]}"
            review_item = {
                "review_id": rev_id,
                "base_version": cur_ver,
                "origin": str(origin or "agent"),
                "summary": str(summary or "Staged edit batch"),
                "edits": edits,
                "diffs": diffs,
                "proposed_flow": after_flow,
                "created_at": _dt.datetime.now(_dt.timezone.utc).isoformat(),
            }
            sess["pending_reviews"][rev_id] = review_item
            self._save(data)
            return {
                "ok": True,
                "status": "pending_review",
                "flow_id": fid,
                "version": cur_ver,
                "review_id": rev_id,
                "diffs": diffs,
            }

        sess["undo_stack"].append(copy.deepcopy(before_flow))
        if len(sess["undo_stack"]) > 50:
            sess["undo_stack"] = sess["undo_stack"][-50:]
        sess["redo_stack"] = []
        sess["current_flow"] = after_flow
        sess["version"] = cur_ver + 1
        commit_rec = {
            "commit_id": f"cmt_{uuid.uuid4().hex[:8]}",
            "version": sess["version"],
            "origin": str(origin or "user"),
            "summary": str(summary or f"Applied {len(edits)} edit(s)"),
            "diff_count": len(diffs),
            "ts": _dt.datetime.now(_dt.timezone.utc).isoformat(),
        }
        sess["commits"].append(commit_rec)
        self._save(data)
        return {
            "ok": True,
            "status": "committed",
            "flow_id": fid,
            "version": sess["version"],
            "commit": commit_rec,
            "diffs": diffs,
            "flow": after_flow,
        }

    def review_change(self, flow_id: str, review_id: str, decision: str = "accept") -> dict[str, Any]:
        fid = str(flow_id or "").strip()
        rid = str(review_id or "").strip()
        dec = str(decision or "accept").strip().lower()
        data = self._load()
        sess = data["sessions"].get(fid)
        if not sess or rid not in sess["pending_reviews"]:
            raise ValueError(f"Pending review not found: {rid}")

        item = sess["pending_reviews"].pop(rid)
        if dec == "reject":
            self._save(data)
            return {"ok": True, "status": "rejected", "flow_id": fid, "review_id": rid, "version": sess["version"]}

        if int(item["base_version"]) != int(sess["version"]):
            self._save(data)
            return {
                "ok": False,
                "status": "version_conflict",
                "flow_id": fid,
                "review_id": rid,
                "expected_version": item["base_version"],
                "current_version": sess["version"],
            }

        self._save(data)
        return self.commit_batch(
            flow_id=fid,
            base_version=int(sess["version"]),
            edits=item["edits"],
            origin=item["origin"],
            summary=f"[Accepted Review {rid}] {item['summary']}",
            require_review=False,
        )

    def undo(self, flow_id: str) -> dict[str, Any]:
        fid = str(flow_id or "").strip()
        data = self._load()
        sess = data["sessions"].get(fid)
        if not sess:
            raise ValueError(f"Authoring session not found: {fid}")
        if not sess["undo_stack"]:
            return {"ok": False, "status": "unavailable", "message": "Nothing to undo", "version": sess["version"]}
        sess["redo_stack"].append(copy.deepcopy(sess["current_flow"]))
        sess["current_flow"] = sess["undo_stack"].pop()
        sess["version"] = int(sess["version"]) + 1
        self._save(data)
        return self._public_state(sess)

    def redo(self, flow_id: str) -> dict[str, Any]:
        fid = str(flow_id or "").strip()
        data = self._load()
        sess = data["sessions"].get(fid)
        if not sess:
            raise ValueError(f"Authoring session not found: {fid}")
        if not sess["redo_stack"]:
            return {"ok": False, "status": "unavailable", "message": "Nothing to redo", "version": sess["version"]}
        sess["undo_stack"].append(copy.deepcopy(sess["current_flow"]))
        sess["current_flow"] = sess["redo_stack"].pop()
        sess["version"] = int(sess["version"]) + 1
        self._save(data)
        return self._public_state(sess)

    @staticmethod
    def extract_subflow(
        flow_payload: dict[str, Any],
        start_index: int,
        end_index: int,
        subflow_name: str = "extracted_subflow",
    ) -> dict[str, Any]:
        """Extract a contiguous slice of steps into a reusable subflow and infer input/output variable boundaries."""
        steps: list[dict[str, Any]] = list((flow_payload or {}).get("steps") or [])
        s_idx = int(start_index)
        e_idx = int(end_index)
        if not steps or s_idx < 0 or e_idx >= len(steps) or s_idx > e_idx:
            raise ValueError(f"Invalid step slice [{s_idx}, {e_idx}] for flow with {len(steps)} steps")

        before_steps = steps[:s_idx]
        slice_steps = copy.deepcopy(steps[s_idx : e_idx + 1])
        after_steps = steps[e_idx + 1 :]

        defined_before: set[str] = set()
        for st in before_steps:
            defined_before.update(_collect_step_outputs(st))
        for gv in (flow_payload.get("inputs") or flow_payload.get("variables") or []):
            if isinstance(gv, dict) and gv.get("name"):
                defined_before.add(str(gv["name"]))
            elif isinstance(gv, str):
                defined_before.add(gv)

        slice_refs = _collect_var_refs(slice_steps)
        slice_outputs: set[str] = set()
        for st in slice_steps:
            slice_outputs.update(_collect_step_outputs(st))
        after_refs = _collect_var_refs(after_steps)

        inferred_inputs = sorted(slice_refs - slice_outputs)
        inferred_outputs = sorted(slice_outputs & after_refs) if after_refs else sorted(slice_outputs)

        subflow_id = f"sub_{uuid.uuid4().hex[:8]}"
        subflow_def = {
            "id": subflow_id,
            "name": str(subflow_name or "extracted_subflow").strip(),
            "inputs": [{"name": v, "type": "any"} for v in inferred_inputs],
            "outputs": [{"name": v, "type": "any"} for v in inferred_outputs],
            "steps": slice_steps,
        }

        invoke_step = {
            "id": f"invoke_{subflow_id}",
            "atomic": "Subflow.invoke",
            "params": {
                "subflow_id": subflow_id,
                "subflow_name": subflow_def["name"],
                "arguments": {v: f"{{{{{v}}}}}" for v in inferred_inputs},
            },
            "outputs": {v: v for v in inferred_outputs},
        }
        rewritten_main = copy.deepcopy(flow_payload)
        rewritten_main["steps"] = before_steps + [invoke_step] + after_steps

        return {
            "ok": True,
            "subflow_id": subflow_id,
            "extracted_step_count": len(slice_steps),
            "inferred_inputs": inferred_inputs,
            "inferred_outputs": inferred_outputs,
            "subflow": subflow_def,
            "rewritten_main_flow": rewritten_main,
        }

    @staticmethod
    def _public_state(sess: dict[str, Any]) -> dict[str, Any]:
        return {
            "ok": True,
            "exists": True,
            "flow_id": sess["flow_id"],
            "version": sess["version"],
            "step_count": len((sess.get("current_flow") or {}).get("steps") or []),
            "undo_depth": len(sess.get("undo_stack") or []),
            "redo_depth": len(sess.get("redo_stack") or []),
            "pending_review_count": len(sess.get("pending_reviews") or {}),
            "pending_reviews": [
                {k: v for k, v in rv.items() if k != "proposed_flow"}
                for rv in (sess.get("pending_reviews") or {}).values()
            ],
            "recent_commits": list((sess.get("commits") or [])[-10:]),
            "flow": sess["current_flow"],
        }
