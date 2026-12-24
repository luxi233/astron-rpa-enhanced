"""Compact declarative Workflow DSL parser, compiler, and decompiler for AstronRPA.

Inspired by compiler-backed Agent DSL patterns: instead of asking an LLM to emit
verbose raw JSON graphs or fragile ad-hoc Python scripts, Agents author a compact
YAML Workflow DSL validated against the live ``AtomicCatalog`` and deterministically
compiled into canonical ``FlowSpec``, designer canvas nodes, and standalone Python.
"""

from __future__ import annotations

from typing import Any

import yaml
from astronverse.local_mcp.catalog import AtomicCatalog
from astronverse.local_mcp.flow_schema import (
    ErrorStrategy,
    FlowBuilder,
    FlowSpec,
    FlowStep,
    FlowValidator,
    FlowVariable,
)


def _normalize_variables(raw_vars: Any) -> list[FlowVariable]:
    if not raw_vars:
        return []
    result: list[FlowVariable] = []
    if isinstance(raw_vars, dict):
        for name, spec in raw_vars.items():
            if isinstance(spec, dict):
                result.append(
                    FlowVariable(
                        name=str(name),
                        type=str(spec.get("type") or "Any"),
                        default=spec.get("default"),
                        description=str(spec.get("description") or ""),
                        secret=bool(spec.get("secret", False)),
                    )
                )
            else:
                inferred = type(spec).__name__ if spec is not None else "Any"
                result.append(FlowVariable(name=str(name), type=inferred, default=spec))
        return result
    if isinstance(raw_vars, list):
        for item in raw_vars:
            if isinstance(item, dict):
                result.append(FlowVariable.model_validate(item))
            elif isinstance(item, str):
                result.append(FlowVariable(name=item))
        return result
    raise ValueError("'vars' / 'variables' must be a mapping or list of variable definitions.")


def _normalize_steps(raw_steps: Any) -> list[FlowStep]:
    if not raw_steps:
        return []
    if not isinstance(raw_steps, list):
        raise ValueError("'steps' must be a list of step objects.")
    steps: list[FlowStep] = []
    for idx, item in enumerate(raw_steps, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"Step #{idx} must be a YAML mapping.")
        atomic_id = item.get("use") or item.get("atomic_id") or item.get("key")
        if not atomic_id:
            raise ValueError(f"Step #{idx} is missing 'use' (atomic_id).")
        raw_args = item.get("with") if "with" in item else item.get("args")
        if raw_args is None:
            args: dict[str, Any] = {}
        elif isinstance(raw_args, dict):
            args = dict(raw_args)
        else:
            raise ValueError(f"Step #{idx} 'with'/'args' must be a mapping.")
        step_id = str(item.get("id") or f"s{idx}")
        on_err_raw = str(item.get("on_error") or ErrorStrategy.STOP.value).lower().strip()
        try:
            on_err = ErrorStrategy(on_err_raw)
        except ValueError as exc:
            raise ValueError(
                f"Step '{step_id}' has invalid on_error='{on_err_raw}'. Expected one of: stop, continue, retry."
            ) from exc
        steps.append(
            FlowStep(
                id=step_id,
                atomic_id=str(atomic_id),
                name=str(item.get("name") or item.get("alias") or ""),
                args=args,
                output_var=item.get("out") if "out" in item else item.get("output_var"),
                on_error=on_err,
                retries=int(item.get("retries", 0)),
                enabled=bool(item.get("enabled", True)),
            )
        )
    return steps


class WorkflowDslEngine:
    """Parses, validates, compiles, and decompiles AstronRPA Workflow DSL."""

    def __init__(self, catalog: AtomicCatalog):
        self.catalog = catalog
        self.validator = FlowValidator(catalog)
        self.builder = FlowBuilder(catalog)

    def guide(
        self,
        components: list[str] | None = None,
        query: str = "",
        max_chars: int = 8000,
    ) -> str:
        """Return a token-compact Workflow DSL syntax guide plus relevant atomic signatures."""
        header = (
            "# AstronRPA Workflow DSL v1.0 Guide\n\n"
            "Write workflows in compact YAML, then validate/compile with `astron_dsl_compile` "
            "and audit with `astron_flow_check`.\n\n"
            "## Syntax Rules\n"
            "- Top-level keys: `version` (default `1.0`), `id`, `name`, `description`, "
            "`vars`, `steps`, `returns`.\n"
            "- Reference variables with `${var_name}`; mark credentials with `secret: true` "
            "(never hardcode tokens/passwords).\n"
            "- Each step uses `use: <Group.method>` with keyword arguments under `with:` "
            "(all `@atomicMg.atomic` calls require kwargs).\n"
            "- Optional step keys: `id`, `name`, `out` (output variable), "
            "`on_error` (`stop` | `continue` | `retry`), `retries` (`0..10`), `enabled`.\n\n"
            "## Example\n"
            "```yaml\n"
            'version: "1.0"\n'
            "id: feishu_sync\n"
            "name: 飞书云文档同步\n"
            "vars:\n"
            "  feishu_token:\n"
            "    type: Str\n"
            "    secret: true\n"
            "  doc_id: doc_demo_001\n"
            "steps:\n"
            "  - id: read_doc\n"
            "    name: 读取云文档正文\n"
            "    use: Feishu.docx_get_raw_content\n"
            "    with:\n"
            '      tenant_access_token: "${feishu_token}"\n'
            '      document_id: "${doc_id}"\n'
            "    out: doc_text\n"
            "    on_error: retry\n"
            "    retries: 2\n"
            "returns:\n"
            "  - doc_text\n"
            "```\n\n"
        )
        remaining = max(600, int(max_chars) - len(header))
        catalog_ref = self.catalog.compact_prompt(components=components, query=query, max_chars=remaining)
        return header + catalog_ref

    @staticmethod
    def parse(dsl_text: str) -> FlowSpec:
        """Parse YAML Workflow DSL text into a canonical ``FlowSpec``."""
        if not dsl_text or not dsl_text.strip():
            raise ValueError("DSL text cannot be empty.")
        try:
            raw = yaml.safe_load(dsl_text)
        except yaml.YAMLError as exc:
            raise ValueError(f"Invalid YAML syntax in Workflow DSL: {exc}") from exc
        if not isinstance(raw, dict):
            raise ValueError("Workflow DSL root document must be a YAML mapping.")

        flow_id = str(raw.get("id") or "").strip()
        name = str(raw.get("name") or flow_id).strip()
        if not flow_id:
            raise ValueError("Workflow DSL requires a non-empty 'id'.")

        variables = _normalize_variables(raw.get("vars") if "vars" in raw else raw.get("variables"))
        steps = _normalize_steps(raw.get("steps"))
        raw_returns = raw.get("returns") if "returns" in raw else raw.get("return_vars")
        return_vars = [str(item) for item in (raw_returns or [])]

        return FlowSpec(
            schema_version=str(raw.get("version") or raw.get("schema_version") or "1.0"),
            id=flow_id,
            name=name,
            description=str(raw.get("description") or ""),
            variables=variables,
            steps=steps,
            return_vars=return_vars,
        )

    @staticmethod
    def to_canvas_nodes(flow: FlowSpec) -> list[dict[str, Any]]:
        """Project a ``FlowSpec`` into designer canvas nodes."""
        nodes: list[dict[str, Any]] = []
        for step in flow.steps:
            nodes.append(
                {
                    "id": step.id,
                    "key": step.atomic_id,
                    "atomic_id": step.atomic_id,
                    "alias": step.name or step.atomic_id,
                    "args": dict(step.args),
                    "output_var": step.output_var,
                    "on_error": step.on_error.value,
                    "retries": step.retries,
                    "disabled": not step.enabled,
                }
            )
        return nodes

    @staticmethod
    def from_canvas_nodes(
        nodes: list[dict[str, Any]],
        flow_id: str = "canvas_flow",
        name: str = "Canvas Flow",
        description: str = "",
        variables: list[dict[str, Any]] | None = None,
        return_vars: list[str] | None = None,
    ) -> FlowSpec:
        """Convert designer canvas nodes into a canonical ``FlowSpec``."""
        steps: list[FlowStep] = []
        for idx, raw in enumerate(nodes, start=1):
            atomic_id = str(raw.get("atomic_id") or raw.get("key") or "").strip()
            if not atomic_id:
                continue
            raw_args = raw.get("args") or raw.get("inputList") or {}
            args = dict(raw_args) if isinstance(raw_args, dict) else {}
            on_err_val = str(raw.get("on_error") or ErrorStrategy.STOP.value).lower()
            on_err = ErrorStrategy(on_err_val) if on_err_val in {e.value for e in ErrorStrategy} else ErrorStrategy.STOP
            steps.append(
                FlowStep(
                    id=str(raw.get("id") or f"s{idx}"),
                    atomic_id=atomic_id,
                    name=str(raw.get("alias") or raw.get("title") or ""),
                    args=args,
                    output_var=raw.get("output_var"),
                    on_error=on_err,
                    retries=int(raw.get("retries", 0)),
                    enabled=not bool(raw.get("disabled", False)),
                )
            )
        return FlowSpec(
            id=flow_id,
            name=name,
            description=description,
            variables=_normalize_variables(variables),
            steps=steps,
            return_vars=list(return_vars or []),
        )

    def compile(self, dsl_text: str, emit_python: bool = True) -> dict[str, Any]:
        """Parse YAML DSL, validate against catalog, and optionally compile Python code."""
        flow = self.parse(dsl_text)
        validation = self.validator.validate(flow)
        code: str | None = None
        if emit_python and validation.valid:
            code = self.builder.build_python(flow)
        return {
            "valid": validation.valid,
            "flow": flow.model_dump(),
            "validation": validation.model_dump(),
            "canvas_nodes": self.to_canvas_nodes(flow),
            "code": code,
        }

    def decompile(
        self,
        flow: FlowSpec | dict[str, Any] | None = None,
        nodes: list[dict[str, Any]] | None = None,
        flow_id: str = "canvas_flow",
        name: str = "Canvas Flow",
        variables: list[dict[str, Any]] | None = None,
    ) -> str:
        """Serialize a ``FlowSpec`` or canvas nodes into clean, compact YAML Workflow DSL."""
        if flow is not None:
            spec = flow if isinstance(flow, FlowSpec) else FlowSpec.model_validate(flow)
        elif nodes is not None:
            spec = self.from_canvas_nodes(nodes=nodes, flow_id=flow_id, name=name, variables=variables)
        else:
            raise ValueError("Provide either 'flow' or 'nodes' to decompile.")

        doc: dict[str, Any] = {
            "version": spec.schema_version,
            "id": spec.id,
            "name": spec.name,
        }
        if spec.description:
            doc["description"] = spec.description
        if spec.variables:
            vars_map: dict[str, Any] = {}
            for var in spec.variables:
                if not var.secret and not var.description and var.type == "Any":
                    vars_map[var.name] = var.default
                else:
                    entry: dict[str, Any] = {"type": var.type}
                    if var.default is not None:
                        entry["default"] = var.default
                    if var.secret:
                        entry["secret"] = True
                    if var.description:
                        entry["description"] = var.description
                    vars_map[var.name] = entry
            doc["vars"] = vars_map

        dsl_steps: list[dict[str, Any]] = []
        for step in spec.steps:
            item: dict[str, Any] = {"id": step.id, "use": step.atomic_id}
            if step.name:
                item["name"] = step.name
            if step.args:
                item["with"] = dict(step.args)
            if step.output_var:
                item["out"] = step.output_var
            if step.on_error != ErrorStrategy.STOP:
                item["on_error"] = step.on_error.value
            if step.retries:
                item["retries"] = step.retries
            if not step.enabled:
                item["enabled"] = False
            dsl_steps.append(item)
        doc["steps"] = dsl_steps
        if spec.return_vars:
            doc["returns"] = list(spec.return_vars)

        return yaml.safe_dump(doc, allow_unicode=True, sort_keys=False)
