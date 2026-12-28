"""Agent hard-deny safety guardrails (Shell/File) and crash-resilient event-sourced JSONL session journal."""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import re
import shlex
from pathlib import Path
from typing import Any


_HARD_DENY_CMD_PATTERNS: list[tuple[str, re.Pattern[str], str]] = [
    (
        "destructive_fs",
        re.compile(
            r"\brm\s+-(?:[a-zA-Z]*r[a-zA-Z]*f|[a-zA-Z]*f[a-zA-Z]*r)[a-zA-Z]*\s+(?:--no-preserve-root\s+)?(?:/|\*|~|/etc|/usr|/System|/Windows)(?=\s|$|/)",
            re.I,
        ),
        "Blocked recursive deletion of root or protected system directory",
    ),
    (
        "destructive_fs",
        re.compile(r"\b(mkfs(\.[a-z0-9]+)?|format\s+[a-z]:|dd\s+.*of=/dev/(sd|nvme|disk))", re.I),
        "Blocked raw disk formatting or block-device overwrite",
    ),
    (
        "remote_pipe_exec",
        re.compile(r"\b(curl|wget)\b[^|;\n]*\|\s*(sh|bash|zsh|pwsh|powershell|python3?)\b", re.I),
        "Blocked piping remote content directly into an interpreter/shell",
    ),
    (
        "privilege_escalation",
        re.compile(r"\b(sudo\s+su\b|chmod\s+777\s+/etc|visudo\b|dscl\s+.*-passwd)", re.I),
        "Blocked privileged system account or permission modification",
    ),
    (
        "credential_exfil",
        re.compile(r"(/etc/shadow|/etc/sudoers|\.ssh/id_rsa|\.aws/credentials)", re.I),
        "Blocked direct access to sensitive OS or SSH/cloud credential files",
    ),
    (
        "fork_bomb",
        re.compile(r":\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:"),
        "Blocked shell fork bomb pattern",
    ),
]

_ASK_APPROVAL_CMD_PATTERNS: list[tuple[str, re.Pattern[str], str]] = [
    ("package_install", re.compile(r"\b(pip|pip3|uv\s+pip|npm|pnpm|brew|apt|yum|choco)\s+(install|uninstall|add|remove)\b", re.I), "Package manager mutation requires approval"),
    ("process_kill", re.compile(r"\b(kill\s+-9|killall|taskkill\s+/f|pkill)\b", re.I), "Force-terminating processes requires approval"),
    ("git_remote_mutation", re.compile(r"\bgit\s+(push\s+--force|push\s+-f|reset\s+--hard)\b", re.I), "Destructive or force git mutation requires approval"),
    ("system_service", re.compile(r"\b(systemctl|launchctl|sc\s+(stop|delete|config)|shutdown|reboot)\b", re.I), "System service or power control requires approval"),
]

_HARD_DENY_FILE_PATTERNS: list[tuple[str, re.Pattern[str], str]] = [
    ("system_credential", re.compile(r"(^|/)etc/(passwd|shadow|sudoers)$", re.I), "Protected system authentication file"),
    ("ssh_private_key", re.compile(r"\.ssh/(id_rsa|id_ed25519|authorized_keys)$", re.I), "Protected SSH key material"),
    ("secret_key_material", re.compile(r"\.(pem|p12|pfx|keystore)$", re.I), "Protected cryptographic key/certificate store"),
    ("system_directory", re.compile(r"^(?:/System/|/Library/LaunchDaemons/|/usr/bin/|c:/windows/system32/)", re.I), "Protected OS system directory"),
    ("prod_env", re.compile(r"(^|/)\.env\.production$", re.I), "Production environment secrets file"),
]


class AgentHardDenyGuard:
    """Tri-state (allow / ask / hard_deny) command and file mutation safety policy evaluator."""

    @staticmethod
    def _split_segments(command: str) -> list[str]:
        parts = re.split(r"\s*(?:&&|\|\||;|\|)\s*", command)
        return [p.strip() for p in parts if p.strip()]

    def evaluate_command(self, command: str, policy_mode: str = "balanced") -> dict[str, Any]:
        cmd = str(command or "").strip()
        if not cmd:
            return {"ok": True, "decision": "hard_deny", "category": "empty_command", "reason": "Command is empty", "segments": []}

        segments = self._split_segments(cmd)
        tokens: list[str] = []
        try:
            tokens = shlex.split(cmd)
        except ValueError:
            tokens = cmd.split()

        for category, pat, reason in _HARD_DENY_CMD_PATTERNS:
            if pat.search(cmd):
                return {
                    "ok": True,
                    "decision": "hard_deny",
                    "category": category,
                    "reason": reason,
                    "segments": segments,
                    "token_count": len(tokens),
                }

        for category, pat, reason in _ASK_APPROVAL_CMD_PATTERNS:
            if pat.search(cmd):
                decision = "hard_deny" if str(policy_mode).lower() == "strict" else "ask"
                return {
                    "ok": True,
                    "decision": decision,
                    "category": category,
                    "reason": reason,
                    "segments": segments,
                    "token_count": len(tokens),
                }

        return {
            "ok": True,
            "decision": "allow",
            "category": "safe_command",
            "reason": "Command passed hard-deny and approval checks",
            "segments": segments,
            "token_count": len(tokens),
        }

    def evaluate_file_mutation(
        self,
        target_path: str,
        operation: str = "write",
        workspace_root: str = "",
    ) -> dict[str, Any]:
        raw = str(target_path or "").strip()
        op = str(operation or "write").strip().lower()
        if not raw:
            return {"ok": True, "decision": "hard_deny", "category": "empty_path", "reason": "Target path is empty"}

        norm_posix = raw.replace("\\", "/")
        resolved = Path(raw).expanduser().resolve()
        resolved_posix = str(resolved).replace("\\", "/")

        for category, pat, reason in _HARD_DENY_FILE_PATTERNS:
            if pat.search(norm_posix) or pat.search(resolved_posix):
                return {
                    "ok": True,
                    "decision": "hard_deny",
                    "category": category,
                    "reason": reason,
                    "operation": op,
                    "resolved_path": str(resolved),
                }

        if workspace_root:
            ws = Path(workspace_root).expanduser().resolve()
            try:
                resolved.relative_to(ws)
            except ValueError:
                return {
                    "ok": True,
                    "decision": "hard_deny" if op in {"delete", "overwrite", "write", "move"} else "ask",
                    "category": "workspace_escape",
                    "reason": f"Path escapes workspace boundary ({ws})",
                    "operation": op,
                    "resolved_path": str(resolved),
                }

        if op == "delete":
            return {
                "ok": True,
                "decision": "ask",
                "category": "file_delete",
                "reason": "File deletion inside workspace requires confirmation",
                "operation": op,
                "resolved_path": str(resolved),
            }

        return {
            "ok": True,
            "decision": "allow",
            "category": "safe_file_mutation",
            "reason": "File mutation is within allowed policy boundaries",
            "operation": op,
            "resolved_path": str(resolved),
        }


class AgentSessionJournal:
    """Append-only JSONL event-sourced session journal with state projection and crash-truncation repair."""

    def __init__(self, journal_dir: Path | str) -> None:
        self.journal_dir = Path(journal_dir).expanduser().resolve()
        self.journal_dir.mkdir(parents=True, exist_ok=True)

    def _session_file(self, session_id: str) -> Path:
        sid = "".join(c if c.isalnum() or c in "-_" else "_" for c in str(session_id or "default").strip())
        if not sid:
            sid = "default"
        return self.journal_dir / f"{sid}.journal.jsonl"

    @staticmethod
    def _line_checksum(event_type: str, payload: dict[str, Any]) -> str:
        raw = json.dumps({"event_type": event_type, "payload": payload}, ensure_ascii=False, sort_keys=True)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]

    def append_event(self, session_id: str, event_type: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        fp = self._session_file(session_id)
        ev_type = str(event_type or "").strip()
        if not ev_type:
            raise ValueError("event_type is required")
        body = payload if isinstance(payload, dict) else {}

        seq = 1
        if fp.exists():
            seq = sum(1 for line in fp.read_text(encoding="utf-8", errors="ignore").splitlines() if line.strip()) + 1

        record = {
            "seq": seq,
            "ts": _dt.datetime.now(_dt.timezone.utc).isoformat(),
            "session_id": session_id,
            "event_type": ev_type,
            "payload": body,
            "checksum": self._line_checksum(ev_type, body),
        }
        with fp.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        return {"ok": True, "journal_path": str(fp), "record": record}

    def project_state(self, session_id: str) -> dict[str, Any]:
        fp = self._session_file(session_id)
        messages: list[dict[str, Any]] = []
        todos: list[dict[str, Any]] = []
        approval_rules: list[dict[str, Any]] = []
        runs: list[dict[str, Any]] = []
        corrupt_lines: list[int] = []
        valid_events = 0

        if fp.exists():
            for idx, raw_line in enumerate(fp.read_text(encoding="utf-8", errors="replace").splitlines(), start=1):
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                    if not isinstance(rec, dict) or "event_type" not in rec:
                        corrupt_lines.append(idx)
                        continue
                except Exception:
                    corrupt_lines.append(idx)
                    continue

                valid_events += 1
                et = str(rec.get("event_type") or "")
                pl = rec.get("payload") or {}
                if et == "message_appended":
                    messages.append({"role": pl.get("role", "user"), "content": pl.get("content", ""), "ts": rec.get("ts")})
                elif et == "history_compacted":
                    summary = str(pl.get("summary") or "")
                    keep_last = max(0, int(pl.get("keep_last", 2)))
                    tail = messages[-keep_last:] if keep_last > 0 else []
                    messages = [{"role": "system", "content": f"[COMPACTED] {summary}", "ts": rec.get("ts")}] + tail
                elif et == "todos_updated" and isinstance(pl.get("todos"), list):
                    todos = pl["todos"]
                elif et == "tool_approval_rule_added":
                    approval_rules.append(pl)
                elif et in {"run_started", "run_ended"}:
                    runs.append({"event_type": et, "ts": rec.get("ts"), **pl})

        return {
            "ok": True,
            "session_id": session_id,
            "journal_path": str(fp),
            "exists": fp.exists(),
            "valid_events": valid_events,
            "corrupt_line_count": len(corrupt_lines),
            "corrupt_lines": corrupt_lines,
            "messages": messages,
            "todos": todos,
            "approval_rules": approval_rules,
            "runs": runs,
        }

    def repair_journal(self, session_id: str) -> dict[str, Any]:
        """Quarantine truncated/corrupt JSONL lines and re-index a clean journal file."""
        fp = self._session_file(session_id)
        if not fp.exists():
            return {"ok": True, "session_id": session_id, "repaired": False, "valid_lines": 0, "removed_corrupt_lines": 0}

        valid_records: list[dict[str, Any]] = []
        corrupt_raw: list[str] = []
        for raw_line in fp.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw_line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
                if isinstance(rec, dict) and "event_type" in rec:
                    valid_records.append(rec)
                else:
                    corrupt_raw.append(raw_line)
            except Exception:
                corrupt_raw.append(raw_line)

        quarantine_path = ""
        if corrupt_raw:
            qp = fp.with_suffix(".corrupt.bak")
            qp.write_text("\n".join(corrupt_raw) + "\n", encoding="utf-8")
            quarantine_path = str(qp)
            reindexed = []
            for idx, rec in enumerate(valid_records, start=1):
                rec["seq"] = idx
                reindexed.append(json.dumps(rec, ensure_ascii=False))
            fp.write_text(("\n".join(reindexed) + "\n") if reindexed else "", encoding="utf-8")

        return {
            "ok": True,
            "session_id": session_id,
            "repaired": bool(corrupt_raw),
            "valid_lines": len(valid_records),
            "removed_corrupt_lines": len(corrupt_raw),
            "quarantine_path": quarantine_path,
        }
