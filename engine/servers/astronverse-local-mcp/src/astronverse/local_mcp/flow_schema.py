"""Declarative workflow schema, static validator, and Python code builder.

Allows AI Agents and external tools to author, validate, and compile AstronRPA
workflows deterministically against the live ``AtomicCatalog``.
"""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Any

from astronverse.local_mcp.catalog import AtomicCatalog
from pydantic import BaseModel, Field

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_VAR_REF_RE = re.compile(r"^\$\{([A-Za-z_][A-Za-z0-9_]*)\}$")


class ErrorStrategy(StrEnum):
    STOP = "stop"
    CONTINUE = "continue"
    RETRY = "retry"


class FlowVariable(BaseModel):
    """Typed workflow-level input or local variable."""

    name: str
    type: str = "Any"
    default: Any = None
    description: str = ""
    secret: bool = False


class FlowStep(BaseModel):
    """Single atomic invocation step inside a declarative flow."""

    id: str
    atomic_id: str
    name: str = ""
    args: dict[str, Any] = Field(default_factory=dict)
    output_var: str | None = None
    on_error: ErrorStrategy = ErrorStrategy.STOP
    retries: int = Field(default=0, ge=0, le=10)
    enabled: bool = True


class FlowSpec(BaseModel):
    """Versioned declarative workflow specification for AstronRPA local execution."""

    schema_version: str = "1.0"
    id: str
    name: str
    description: str = ""
    variables: list[FlowVariable] = Field(default_factory=list)
    steps: list[FlowStep] = Field(default_factory=list)
    return_vars: list[str] = Field(default_factory=list)


class FlowValidationIssue(BaseModel):
    severity: str  # "error" | "warning"
    code: str
    step_id: str | None = None
    field: str | None = None
    message: str


class FlowValidationResult(BaseModel):
    valid: bool
    issues: list[FlowValidationIssue] = Field(default_factory=list)
    used_components: list[str] = Field(default_factory=list)
    used_atomics: list[str] = Field(default_factory=list)


class FlowValidator:
    """Validates a ``FlowSpec`` against the discovered ``AtomicCatalog``."""

    def __init__(self, catalog: AtomicCatalog):
        self.catalog = catalog

    def validate(self, flow: FlowSpec) -> FlowValidationResult:
        issues: list[FlowValidationIssue] = []
        used_components: set[str] = set()
        used_atomics: set[str] = set()

        defined_vars: set[str] = set()
        for var in flow.variables:
            if not _IDENT_RE.match(var.name):
                issues.append(
                    FlowValidationIssue(
                        severity="error",
                        code="INVALID_VARIABLE_NAME",
                        field=var.name,
                        message=f"Variable name '{var.name}' must be a valid Python identifier.",
                    )
                )
            elif var.name in defined_vars:
                issues.append(
                    FlowValidationIssue(
                        severity="error",
                        code="DUPLICATE_VARIABLE",
                        field=var.name,
                        message=f"Duplicate variable declaration: '{var.name}'.",
                    )
                )
            defined_vars.add(var.name)

        seen_steps: set[str] = set()
        for step in flow.steps:
            if step.id in seen_steps:
                issues.append(
                    FlowValidationIssue(
                        severity="error",
                        code="DUPLICATE_STEP_ID",
                        step_id=step.id,
                        message=f"Duplicate step id '{step.id}'.",
                    )
                )
            seen_steps.add(step.id)

            spec = self.catalog.get(step.atomic_id)
            if spec is None:
                issues.append(
                    FlowValidationIssue(
                        severity="error",
                        code="UNKNOWN_ATOMIC",
                        step_id=step.id,
                        field="atomic_id",
                        message=f"Unknown atomic_id '{step.atomic_id}'.",
                    )
                )
                continue

            used_components.add(spec.component)
            used_atomics.add(spec.atomic_id)

            known_params = {p.name: p for p in spec.inputs}
            for req_name, param in known_params.items():
                if param.required and req_name not in step.args:
                    issues.append(
                        FlowValidationIssue(
                            severity="error",
                            code="MISSING_REQUIRED_ARG",
                            step_id=step.id,
                            field=req_name,
                            message=f"Step '{step.id}' ({step.atomic_id}) is missing required argument '{req_name}'.",
                        )
                    )

            for arg_name, arg_val in step.args.items():
                if arg_name not in known_params:
                    issues.append(
                        FlowValidationIssue(
                            severity="warning",
                            code="UNKNOWN_ARG",
                            step_id=step.id,
                            field=arg_name,
                            message=f"Argument '{arg_name}' is not declared on {step.atomic_id}.",
                        )
                    )
                if isinstance(arg_val, str):
                    m = _VAR_REF_RE.match(arg_val)
                    if m and m.group(1) not in defined_vars:
                        issues.append(
                            FlowValidationIssue(
                                severity="error",
                                code="UNDEFINED_VAR_REF",
                                step_id=step.id,
                                field=arg_name,
                                message=(
                                    f"Referenced variable '${{{m.group(1)}}}' is not defined before step '{step.id}'."
                                ),
                            )
                        )

            if step.output_var:
                if not _IDENT_RE.match(step.output_var):
                    issues.append(
                        FlowValidationIssue(
                            severity="error",
                            code="INVALID_OUTPUT_VAR",
                            step_id=step.id,
                            field="output_var",
                            message=f"Output variable '{step.output_var}' must be a valid Python identifier.",
                        )
                    )
                else:
                    defined_vars.add(step.output_var)

            if step.on_error == ErrorStrategy.RETRY and step.retries == 0:
                issues.append(
                    FlowValidationIssue(
                        severity="warning",
                        code="RETRY_COUNT_ZERO",
                        step_id=step.id,
                        field="retries",
                        message=f"Step '{step.id}' has on_error='retry' but retries=0.",
                    )
                )

        for rv in flow.return_vars:
            if rv not in defined_vars:
                issues.append(
                    FlowValidationIssue(
                        severity="error",
                        code="UNDEFINED_RETURN_VAR",
                        field=rv,
                        message=f"Return variable '{rv}' is never declared or produced.",
                    )
                )

        has_errors = any(issue.severity == "error" for issue in issues)
        return FlowValidationResult(
            valid=not has_errors,
            issues=issues,
            used_components=sorted(used_components),
            used_atomics=sorted(used_atomics),
        )


def _render_arg_expr(value: Any) -> str:
    if isinstance(value, str):
        m = _VAR_REF_RE.match(value)
        if m:
            return f"ctx[{m.group(1)!r}]"
    return repr(value)


class FlowBuilder:
    """Compiles a validated ``FlowSpec`` into clean standalone Python code."""

    def __init__(self, catalog: AtomicCatalog):
        self.catalog = catalog
        self.validator = FlowValidator(catalog)

    def build_python(self, flow: FlowSpec) -> str:
        validation = self.validator.validate(flow)
        if not validation.valid:
            err_text = "; ".join(f"[{i.code}] {i.message}" for i in validation.issues if i.severity == "error")
            raise ValueError(f"Flow validation failed: {err_text}")

        imports: set[tuple[str, str]] = set()
        for step in flow.steps:
            if not step.enabled:
                continue
            spec = self.catalog.get(step.atomic_id)
            if spec is not None:
                imports.add((spec.module_path, spec.class_name))

        lines: list[str] = [
            f'"""Auto-generated AstronRPA flow: {flow.name} ({flow.id})."""',
            "",
            "from __future__ import annotations",
            "",
            "import json",
            "import sys",
            "from typing import Any",
            "",
        ]
        for mod_path, cls_name in sorted(imports):
            lines.append(f"from {mod_path} import {cls_name}")

        lines.extend(
            [
                "",
                "",
                "def run_flow(init_params: dict[str, Any] | None = None, step_hook=None) -> dict[str, Any]:",
                "    ctx: dict[str, Any] = {}",
            ]
        )
        for var in flow.variables:
            lines.append(f"    ctx[{var.name!r}] = {var.default!r}")
        lines.extend(
            [
                "    if init_params:",
                "        ctx.update(init_params)",
                "",
            ]
        )

        for step in flow.steps:
            if not step.enabled:
                lines.append(f"    # Skipped disabled step: {step.id}")
                continue
            spec = self.catalog.get(step.atomic_id)
            assert spec is not None
            call_args = ", ".join(f"{k}={_render_arg_expr(v)}" for k, v in step.args.items())
            call_expr = f"{spec.class_name}.{spec.method}({call_args})"
            lines.append(f"    # Step {step.id}: {step.name or step.atomic_id}")
            lines.append("    if step_hook is not None:")
            lines.append(f"        step_hook({step.id!r}, {step.atomic_id!r})")

            if step.on_error == ErrorStrategy.STOP:
                if step.output_var:
                    lines.append(f"    ctx[{step.output_var!r}] = {call_expr}")
                else:
                    lines.append(f"    {call_expr}")
            elif step.on_error == ErrorStrategy.CONTINUE:
                lines.append("    try:")
                if step.output_var:
                    lines.append(f"        ctx[{step.output_var!r}] = {call_expr}")
                else:
                    lines.append(f"        {call_expr}")
                lines.append("    except Exception as _step_err:")
                lines.append(f"        ctx[{f'_error_{step.id}'!r}] = str(_step_err)")
            else:  # RETRY
                attempts = max(1, step.retries + 1)
                lines.append(f"    for _attempt in range({attempts}):")
                lines.append("        try:")
                if step.output_var:
                    lines.append(f"            ctx[{step.output_var!r}] = {call_expr}")
                else:
                    lines.append(f"            {call_expr}")
                lines.append("            break")
                lines.append("        except Exception:")
                lines.append(f"            if _attempt == {attempts - 1}:")
                lines.append("                raise")
            lines.append("")

        if flow.return_vars:
            ret_dict = ", ".join(f"{rv!r}: ctx.get({rv!r})" for rv in flow.return_vars)
            lines.append(f"    return {{{ret_dict}}}")
        else:
            lines.append("    return ctx")

        lines.extend(
            [
                "",
                "",
                'if __name__ == "__main__":',
                "    raw_params = json.loads(sys.argv[1]) if len(sys.argv) > 1 else {}",
                "    result = run_flow(raw_params)",
                "    sys.stdout.write(json.dumps(result, ensure_ascii=False, default=str))",
                "",
            ]
        )
        return "\n".join(lines)
