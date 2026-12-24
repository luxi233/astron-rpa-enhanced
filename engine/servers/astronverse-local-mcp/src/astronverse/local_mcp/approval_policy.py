"""Tiered tool approval policies, workspace file mutation guard, and bounded output capture.

Provides deterministic safety rails for Agent-driven RPA authoring and execution:
- Classifies every MCP tool into a risk tier (``READ_ONLY``, ``WORKSPACE_WRITE``,
  ``SHELL_EXEC``, ``FLOW_RUN``, ``EXTERNAL_EFFECT``).
- Enforces configurable ``ALLOW`` / ``REQUIRE_APPROVAL`` / ``DENY`` decisions.
- Guards file write paths against workspace escape and sensitive credential files.
- Truncates oversized outputs cleanly while preserving both head and tail context.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any


class RiskTier(StrEnum):
    READ_ONLY = "read_only"
    WORKSPACE_WRITE = "workspace_write"
    SHELL_EXEC = "shell_exec"
    FLOW_RUN = "flow_run"
    EXTERNAL_EFFECT = "external_effect"


class ApprovalDecision(StrEnum):
    ALLOW = "allow"
    REQUIRE_APPROVAL = "require_approval"
    DENY = "deny"


DEFAULT_TOOL_RISK_TIERS: dict[str, RiskTier] = {
    # Read-only discovery, validation, and Copilot analysis
    "astron_catalog_list": RiskTier.READ_ONLY,
    "astron_catalog_get": RiskTier.READ_ONLY,
    "astron_catalog_compact": RiskTier.READ_ONLY,
    "astron_flow_validate": RiskTier.READ_ONLY,
    "astron_flow_build": RiskTier.READ_ONLY,
    "astron_deps_scan": RiskTier.READ_ONLY,
    "astron_experience_query": RiskTier.READ_ONLY,
    "astron_canvas_semantics": RiskTier.READ_ONLY,
    "astron_local_status": RiskTier.READ_ONLY,
    "astron_diagnose_chain": RiskTier.READ_ONLY,
    "astron_execution_latest_failure": RiskTier.READ_ONLY,
    "astron_visual_validate": RiskTier.READ_ONLY,
    "astron_ui_catalog": RiskTier.READ_ONLY,
    "astron_ui_snapshot": RiskTier.READ_ONLY,
    "astron_desktop_inspect": RiskTier.READ_ONLY,
    "astron_packager_preflight": RiskTier.READ_ONLY,
    "astron_dsl_guide": RiskTier.READ_ONLY,
    "astron_dsl_compile": RiskTier.READ_ONLY,
    "astron_dsl_decompile": RiskTier.READ_ONLY,
    "astron_flow_check": RiskTier.READ_ONLY,
    "astron_copilot_spec": RiskTier.READ_ONLY,
    "astron_copilot_explain": RiskTier.READ_ONLY,
    "astron_copilot_appreview": RiskTier.READ_ONLY,
    "astron_wiki_search": RiskTier.READ_ONLY,
    "astron_policy_evaluate": RiskTier.READ_ONLY,
    "astron_skills_list": RiskTier.READ_ONLY,
    "astron_skills_validate": RiskTier.READ_ONLY,
    # Workspace state / flow / experience / UI mutations
    "astron_experience_record": RiskTier.WORKSPACE_WRITE,
    "astron_canvas_patch": RiskTier.WORKSPACE_WRITE,
    "astron_canvas_repair_step": RiskTier.WORKSPACE_WRITE,
    "astron_flow_variables": RiskTier.WORKSPACE_WRITE,
    "astron_ui_patch": RiskTier.WORKSPACE_WRITE,
    # Live flow execution & runtime control
    "astron_local_run": RiskTier.FLOW_RUN,
    "astron_local_control": RiskTier.FLOW_RUN,
    "astron_local_form_submit": RiskTier.FLOW_RUN,
    # Browser JS evaluation & live session effects
    "astron_browser_inspect": RiskTier.EXTERNAL_EFFECT,
}

_SENSITIVE_FILENAMES = {
    ".env",
    ".env.local",
    ".env.production",
    "id_rsa",
    "id_ed25519",
    "authorized_keys",
    "shadow",
    "passwd",
}
_SENSITIVE_SEGMENTS = {".ssh", ".aws", ".gnupg"}


@dataclass
class ApprovalEvaluation:
    tool_name: str
    risk_tier: RiskTier
    decision: ApprovalDecision
    reason: str
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["risk_tier"] = self.risk_tier.value
        data["decision"] = self.decision.value
        return data


class FileMutationGuard:
    """Restricts file writes to approved workspace roots and blocks sensitive files."""

    def __init__(self, allowed_roots: list[Path | str] | None = None):
        self.allowed_roots: list[Path] = [Path(root).resolve() for root in (allowed_roots or [])]

    def check_path(self, target_path: Path | str) -> tuple[bool, str]:
        raw_str = str(target_path or "").strip()
        if not raw_str:
            return False, "Empty target path."
        resolved = Path(raw_str).expanduser().resolve()
        if resolved.name.lower() in _SENSITIVE_FILENAMES or any(
            part.lower() in _SENSITIVE_SEGMENTS for part in resolved.parts
        ):
            return False, f"Refusing mutation on sensitive path: {resolved.name}"
        if self.allowed_roots:
            for root in self.allowed_roots:
                try:
                    resolved.relative_to(root)
                    return True, f"Path is inside allowed root {root}"
                except ValueError:
                    continue
            return False, f"Path '{resolved}' escapes allowed workspace roots."
        return True, "Path passed sensitive-file checks."


class ToolApprovalPolicy:
    """Configurable approval policy engine for MCP tool invocations."""

    def __init__(
        self,
        tier_decisions: dict[RiskTier, ApprovalDecision] | None = None,
        tool_overrides: dict[str, ApprovalDecision] | None = None,
        allowed_roots: list[Path | str] | None = None,
    ):
        self.tier_decisions: dict[RiskTier, ApprovalDecision] = {
            RiskTier.READ_ONLY: ApprovalDecision.ALLOW,
            RiskTier.WORKSPACE_WRITE: ApprovalDecision.ALLOW,
            RiskTier.FLOW_RUN: ApprovalDecision.ALLOW,
            RiskTier.EXTERNAL_EFFECT: ApprovalDecision.ALLOW,
            RiskTier.SHELL_EXEC: ApprovalDecision.REQUIRE_APPROVAL,
        }
        if tier_decisions:
            self.tier_decisions.update(tier_decisions)
        self.tool_overrides: dict[str, ApprovalDecision] = dict(tool_overrides or {})
        self.file_guard = FileMutationGuard(allowed_roots)

    @classmethod
    def strict_default(cls, allowed_roots: list[Path | str] | None = None) -> ToolApprovalPolicy:
        """Preset policy requiring human approval for flow execution, shell, and external effects."""
        return cls(
            tier_decisions={
                RiskTier.READ_ONLY: ApprovalDecision.ALLOW,
                RiskTier.WORKSPACE_WRITE: ApprovalDecision.ALLOW,
                RiskTier.FLOW_RUN: ApprovalDecision.REQUIRE_APPROVAL,
                RiskTier.EXTERNAL_EFFECT: ApprovalDecision.REQUIRE_APPROVAL,
                RiskTier.SHELL_EXEC: ApprovalDecision.DENY,
            },
            allowed_roots=allowed_roots,
        )

    def classify_tool(self, tool_name: str, args: dict[str, Any] | None = None) -> RiskTier:
        if tool_name == "astron_browser_inspect":
            action = str((args or {}).get("action") or "list")
            return RiskTier.EXTERNAL_EFFECT if action == "eval_js" else RiskTier.READ_ONLY
        return DEFAULT_TOOL_RISK_TIERS.get(tool_name, RiskTier.EXTERNAL_EFFECT)

    def evaluate(
        self,
        tool_name: str,
        args: dict[str, Any] | None = None,
        approved: bool = False,
    ) -> ApprovalEvaluation:
        tier = self.classify_tool(tool_name, args)
        params = args or {}

        # Check path guard whenever a path-like mutation parameter is supplied
        for key in ("target_path", "output_path", "flow_dir"):
            if key in params and params[key] and tier != RiskTier.READ_ONLY:
                ok, msg = self.file_guard.check_path(str(params[key]))
                if not ok:
                    return ApprovalEvaluation(
                        tool_name=tool_name,
                        risk_tier=tier,
                        decision=ApprovalDecision.DENY,
                        reason=msg,
                        details={"field": key, "path": str(params[key])},
                    )

        decision = self.tool_overrides.get(tool_name, self.tier_decisions.get(tier, ApprovalDecision.REQUIRE_APPROVAL))
        if decision == ApprovalDecision.REQUIRE_APPROVAL and approved:
            return ApprovalEvaluation(
                tool_name=tool_name,
                risk_tier=tier,
                decision=ApprovalDecision.ALLOW,
                reason=f"Explicitly approved invocation for tier '{tier.value}'.",
            )
        reason_map = {
            ApprovalDecision.ALLOW: f"Allowed by policy for tier '{tier.value}'.",
            ApprovalDecision.REQUIRE_APPROVAL: f"Tool '{tool_name}' ({tier.value}) requires explicit approval.",
            ApprovalDecision.DENY: f"Tool '{tool_name}' ({tier.value}) is denied by active policy.",
        }
        return ApprovalEvaluation(
            tool_name=tool_name,
            risk_tier=tier,
            decision=decision,
            reason=reason_map[decision],
        )


@dataclass
class BoundedOutputResult:
    text: str
    truncated: bool
    original_bytes: int
    kept_bytes: int
    original_lines: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class BoundedOutputCapture:
    """Truncates large tool or shell outputs while preserving head and tail context."""

    def __init__(self, max_bytes: int = 65_536, max_lines: int = 400):
        self.max_bytes = max(256, int(max_bytes))
        self.max_lines = max(10, int(max_lines))

    def capture(self, text: str) -> BoundedOutputResult:
        raw_bytes = text.encode("utf-8")
        lines = text.splitlines()
        orig_bytes = len(raw_bytes)
        orig_lines = len(lines)

        if orig_bytes <= self.max_bytes and orig_lines <= self.max_lines:
            return BoundedOutputResult(
                text=text,
                truncated=False,
                original_bytes=orig_bytes,
                kept_bytes=orig_bytes,
                original_lines=orig_lines,
            )

        working = text
        if orig_lines > self.max_lines:
            head_n = self.max_lines // 2
            tail_n = max(1, self.max_lines - head_n - 1)
            omitted = orig_lines - head_n - tail_n
            working = "\n".join(lines[:head_n] + [f"... [{omitted} lines omitted] ..."] + lines[-tail_n:])

        encoded = working.encode("utf-8")
        if len(encoded) > self.max_bytes:
            marker = "\n... [output truncated by byte budget] ...\n"
            budget = max(64, self.max_bytes - len(marker.encode("utf-8")))
            head_b = int(budget * 0.65)
            tail_b = budget - head_b
            head_txt = encoded[:head_b].decode("utf-8", errors="ignore")
            tail_txt = encoded[-tail_b:].decode("utf-8", errors="ignore") if tail_b > 0 else ""
            working = head_txt + marker + tail_txt

        kept_bytes = len(working.encode("utf-8"))
        return BoundedOutputResult(
            text=working,
            truncated=True,
            original_bytes=orig_bytes,
            kept_bytes=kept_bytes,
            original_lines=orig_lines,
        )
