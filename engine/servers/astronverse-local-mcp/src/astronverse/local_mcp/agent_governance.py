"""AI Agent governance: custom Python atomic instruction generator with AST safety checks,
session-scoped interactive permission approval manager, and conversation history compactor.
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
import secrets
import time
from pathlib import Path
from typing import Any

_FORBIDDEN_CALLS = {
    "eval",
    "exec",
    "compile",
    "__import__",
    "open",
}
_FORBIDDEN_ATTRS = {
    "system",
    "popen",
    "Popen",
    "rmtree",
    "unlink",
    "remove",
}
_SAFE_IDENT_RE = re.compile(r"^[a-z][a-z0-9_]{1,48}$")
_SAFE_PARAM_RE = re.compile(r"^[a-z][a-z0-9_]{0,48}$")


def audit_custom_instruction_code(code: str) -> dict[str, Any]:
    """Static AST safety check for AI-generated custom Python instruction bodies."""
    violations: list[str] = []
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return {"safe": False, "violations": [f"SyntaxError: {exc.msg} (line {exc.lineno})"]}

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] in {"subprocess", "ctypes", "shutil"}:
                    violations.append(f"Blocked import: {alias.name}")
        elif isinstance(node, ast.ImportFrom) and node.module:
            if node.module.split(".")[0] in {"subprocess", "ctypes", "shutil"}:
                violations.append(f"Blocked import-from: {node.module}")
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in _FORBIDDEN_CALLS:
                violations.append(f"Blocked builtin call: {node.func.id}()")
            elif isinstance(node.func, ast.Attribute) and node.func.attr in _FORBIDDEN_ATTRS:
                violations.append(f"Blocked attribute call: .{node.func.attr}()")
    return {"safe": len(violations) == 0, "violations": violations}


def create_custom_python_instruction(
    workspace_dir: Path | str,
    name: str,
    title: str,
    description: str,
    params: list[dict[str, Any]],
    body_code: str,
    output_name: str = "result",
    overwrite: bool = True,
) -> dict[str, Any]:
    """Scaffold, AST-audit, and hot-register a custom Python atomic instruction into the workspace."""
    fn_name = str(name or "").strip().lower()
    if not _SAFE_IDENT_RE.match(fn_name):
        raise ValueError(f"Invalid instruction name '{name}'; expected snake_case identifier.")

    audit = audit_custom_instruction_code(body_code)
    if not audit["safe"]:
        raise ValueError(f"Custom instruction failed AST safety audit: {'; '.join(audit['violations'])}")

    param_defs: list[str] = []
    sig_parts: list[str] = []
    clean_params: list[dict[str, Any]] = []
    for p in params or []:
        if not isinstance(p, dict):
            continue
        pname = str(p.get("name") or "").strip()
        if not _SAFE_PARAM_RE.match(pname):
            raise ValueError(f"Invalid parameter name: {pname!r}")
        ptype = str(p.get("type") or "Str").strip()
        req = bool(p.get("required", True))
        default_val = p.get("default")
        param_defs.append(f'            atomicMg.param("{pname}", types="{ptype}", required={req}),')
        sig_parts.append(f"{pname}: Any" if req and default_val is None else f"{pname}: Any = {default_val!r}")
        clean_params.append({"name": pname, "type": ptype, "required": req, "default": default_val})

    indented_body = "\n".join("        " + ln if ln.strip() else "" for ln in body_code.splitlines())
    source = (
        f'"""Custom AstronRPA Instruction: {title}."""\n\n'
        "from __future__ import annotations\n\n"
        "from typing import Any\n"
        "from astronverse.actionlib.atomic import atomicMg\n\n\n"
        "class CustomInstruction:\n"
        "    @staticmethod\n"
        "    @atomicMg.atomic(\n"
        '        "CustomInstruction",\n'
        "        inputList=[\n"
        + ("\n".join(param_defs) + "\n" if param_defs else "")
        + "        ],\n"
        f'        outputList=[atomicMg.param("{output_name}", types="Any")],\n'
        "    )\n"
        f"    def {fn_name}({', '.join(sig_parts)}) -> Any:\n"
        f'        """{description}"""\n'
        f"{indented_body}\n"
    )
    # Final syntax validation of generated full module
    ast.parse(source)

    out_dir = Path(workspace_dir).expanduser().resolve() / "custom_instructions"
    out_dir.mkdir(parents=True, exist_ok=True)
    py_path = out_dir / f"{fn_name}.py"
    meta_path = out_dir / f"{fn_name}.json"
    if py_path.exists() and not overwrite:
        raise FileExistsError(f"Custom instruction '{fn_name}' already exists.")

    py_path.write_text(source, encoding="utf-8")
    meta = {
        "atomic_id": f"CustomInstruction.{fn_name}",
        "name": fn_name,
        "title": title,
        "description": description,
        "params": clean_params,
        "output": output_name,
        "file_path": str(py_path),
        "updated_at": time.time(),
    }
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True, "audit": audit, "instruction": meta, "source": source}


def list_custom_python_instructions(workspace_dir: Path | str) -> list[dict[str, Any]]:
    out_dir = Path(workspace_dir).expanduser().resolve() / "custom_instructions"
    if not out_dir.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for p in sorted(out_dir.glob("*.json")):
        try:
            items.append(json.loads(p.read_text(encoding="utf-8")))
        except Exception:
            continue
    return items


class SessionPermissionManager:
    """Interactive session-scoped permission approval flow (allow_once / allow_session / deny / auto_approve)."""

    def __init__(self) -> None:
        self._pending: dict[str, dict[str, Any]] = {}
        self._session_grants: dict[str, set[str]] = {}
        self._auto_approve_sessions: set[str] = set()

    @staticmethod
    def _fingerprint(tool_name: str, action: str, path_or_scope: str) -> str:
        raw = f"{tool_name}::{action}::{path_or_scope}".encode("utf-8")
        return hashlib.sha256(raw).hexdigest()[:16]

    def set_auto_approve(self, session_id: str, enabled: bool) -> dict[str, Any]:
        sid = str(session_id or "default")
        if enabled:
            self._auto_approve_sessions.add(sid)
        else:
            self._auto_approve_sessions.discard(sid)
        return {"session_id": sid, "auto_approve": sid in self._auto_approve_sessions}

    def request_permission(
        self,
        session_id: str,
        tool_name: str,
        action: str = "execute",
        risk_level: str = "medium",
        path_or_scope: str = "",
        params: dict[str, Any] | None = None,
        description: str = "",
    ) -> dict[str, Any]:
        sid = str(session_id or "default")
        fp = self._fingerprint(tool_name, action, path_or_scope)
        if sid in self._auto_approve_sessions or fp in self._session_grants.get(sid, set()):
            return {
                "status": "approved",
                "reason": "auto_approve" if sid in self._auto_approve_sessions else "session_whitelist",
                "fingerprint": fp,
                "permission_id": None,
            }

        pid = f"perm_{secrets.token_hex(6)}"
        entry = {
            "permission_id": pid,
            "session_id": sid,
            "tool_name": tool_name,
            "action": action,
            "risk_level": risk_level,
            "path_or_scope": path_or_scope,
            "params": dict(params or {}),
            "description": description,
            "fingerprint": fp,
            "status": "pending",
            "created_at": time.time(),
        }
        self._pending[pid] = entry
        return entry

    def decide(self, permission_id: str, decision: str) -> dict[str, Any]:
        entry = self._pending.get(permission_id)
        if entry is None:
            raise KeyError(f"Permission request '{permission_id}' not found.")
        act = str(decision or "").strip().lower()
        if act not in {"allow_once", "allow_session", "deny"}:
            raise ValueError(f"Invalid permission decision: {decision}")
        entry["status"] = "denied" if act == "deny" else "approved"
        entry["decision"] = act
        entry["decided_at"] = time.time()
        if act == "allow_session":
            self._session_grants.setdefault(entry["session_id"], set()).add(entry["fingerprint"])
        return dict(entry)


def compact_conversation_history(
    messages: list[dict[str, Any]],
    keep_recent: int = 6,
    max_summary_chars: int = 2000,
) -> dict[str, Any]:
    """Compress older AI conversation turns into a fact-preserving digest while retaining recent turns verbatim."""
    msgs = list(messages or [])
    keep = max(1, int(keep_recent))
    if len(msgs) <= keep:
        return {
            "compacted": False,
            "original_count": len(msgs),
            "result_count": len(msgs),
            "preserved_facts": {},
            "messages": msgs,
        }

    older = msgs[:-keep]
    recent = msgs[-keep:]
    blob = "\n".join(str(m.get("content") or "") for m in older if isinstance(m, dict))

    flow_ids = sorted(set(re.findall(r"\b(?:flow_[a-zA-Z0-9_-]+|[a-zA-Z0-9_-]+_flow)\b", blob)))[:15]
    variables = sorted(set(re.findall(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_.]*)\s*\}\}", blob)))[:20]
    errors = sorted(
        set(
            ln.strip()[:120]
            for ln in blob.splitlines()
            if any(k in ln.lower() for k in ("error", "exception", "failed", "timeout", "报错", "失败"))
        )
    )[:8]

    turn_bullets: list[str] = []
    for m in older:
        if not isinstance(m, dict):
            continue
        role = str(m.get("role") or "user")
        txt = re.sub(r"\s+", " ", str(m.get("content") or "").strip())[:120]
        if txt:
            turn_bullets.append(f"- [{role}] {txt}")

    summary_lines = [
        f"[History Compacted: {len(older)} earlier turns summarized]",
        f"Flow IDs: {', '.join(flow_ids) or 'none'}",
        f"Variables: {', '.join(variables) or 'none'}",
    ]
    if errors:
        summary_lines.append("Observed Errors: " + " | ".join(errors[:4]))
    summary_lines.extend(turn_bullets[:12])
    summary_text = "\n".join(summary_lines)[: max(200, int(max_summary_chars))]

    compacted_messages = [{"role": "system", "content": summary_text}] + recent
    return {
        "compacted": True,
        "original_count": len(msgs),
        "summarized_count": len(older),
        "result_count": len(compacted_messages),
        "preserved_facts": {"flow_ids": flow_ids, "variables": variables, "errors": errors},
        "messages": compacted_messages,
    }
