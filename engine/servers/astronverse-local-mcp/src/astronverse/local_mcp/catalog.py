"""Pure-AST static catalog extractor for all AstronRPA atomic components.

Scans ``engine/components/astronverse-*`` without importing Windows-only packages,
combining ``@atomicMg.atomic`` decorators, function signatures, ``config.yaml``,
and locale files into a queryable, prompt-compactable catalog for AI Agents.
"""

from __future__ import annotations

import ast
import logging
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import yaml

logger = logging.getLogger(__name__)


@dataclass
class ParamSpec:
    """Single input or output parameter metadata for an atomic operation."""

    name: str
    annotation: str = "Any"
    default: str | None = None
    required: bool = True
    types: str | None = None
    level: str | None = None


@dataclass
class AtomicSpec:
    """Structured specification of a single ``@atomicMg.atomic`` operation."""

    atomic_id: str
    component: str
    module_path: str
    class_name: str
    group: str
    method: str
    docstring: str = ""
    title: str = ""
    icon: str = ""
    tree_paths: list[str] = field(default_factory=list)
    inputs: list[ParamSpec] = field(default_factory=list)
    outputs: list[ParamSpec] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def compact_line(self) -> str:
        """Render a single token-efficient signature line for LLM prompt compaction."""
        args_parts: list[str] = []
        for param in self.inputs:
            seg = f"{param.name}: {param.annotation}"
            if not param.required:
                seg += f"={param.default}" if param.default is not None else "?"
            args_parts.append(seg)
        outs = ", ".join(o.name for o in self.outputs)
        ret = f" -> ({outs})" if outs else ""
        summary = (self.title or self.docstring.splitlines()[0] if self.docstring else "").strip()
        if len(summary) > 60:
            summary = summary[:57] + "..."
        return f"- `{self.atomic_id}({', '.join(args_parts)}){ret}`" + (f" — {summary}" if summary else "")


class AtomicCatalog:
    """In-memory indexed catalog of all discovered AstronRPA atomic capabilities."""

    def __init__(self, atomics: list[AtomicSpec]):
        self._atomics = sorted(atomics, key=lambda item: (item.component, item.atomic_id))
        self._by_id: dict[str, AtomicSpec] = {item.atomic_id: item for item in self._atomics}
        self._by_component: dict[str, list[AtomicSpec]] = {}
        for item in self._atomics:
            self._by_component.setdefault(item.component, []).append(item)

    @property
    def total_count(self) -> int:
        return len(self._atomics)

    def list_components(self) -> list[dict[str, Any]]:
        return [
            {
                "component": comp,
                "atomic_count": len(items),
                "groups": sorted({item.group for item in items}),
            }
            for comp, items in sorted(self._by_component.items())
        ]

    def get(self, atomic_id: str) -> AtomicSpec | None:
        return self._by_id.get(atomic_id)

    def search(
        self,
        query: str = "",
        component: str | None = None,
        limit: int = 30,
        offset: int = 0,
    ) -> dict[str, Any]:
        items = self._by_component.get(component, []) if component else self._atomics
        q = query.strip().lower()
        if q:
            tokens = [tok for tok in q.split() if tok]
            matched: list[AtomicSpec] = []
            for item in items:
                haystack = " ".join(
                    [
                        item.atomic_id,
                        item.component,
                        item.group,
                        item.method,
                        item.title,
                        item.docstring,
                        " ".join(item.tree_paths),
                    ]
                ).lower()
                if all(tok in haystack for tok in tokens):
                    matched.append(item)
            items = matched

        total = len(items)
        sliced = items[offset : offset + max(1, min(limit, 200))]
        return {
            "total": total,
            "offset": offset,
            "limit": limit,
            "items": [
                {
                    "atomic_id": item.atomic_id,
                    "component": item.component,
                    "group": item.group,
                    "method": item.method,
                    "title": item.title,
                    "summary": (item.docstring.splitlines()[0] if item.docstring else "").strip(),
                    "required_inputs": [p.name for p in item.inputs if p.required],
                    "outputs": [o.name for o in item.outputs],
                }
                for item in sliced
            ],
        }

    def compact_prompt(
        self,
        components: list[str] | None = None,
        query: str = "",
        max_chars: int = 12000,
    ) -> str:
        """Build a token-compacted Markdown reference for AI Agent system prompts."""
        target_comps = components or sorted(self._by_component.keys())
        q = query.strip().lower()
        lines: list[str] = [
            f"# AstronRPA Atomic Catalog (total={self.total_count}, components={len(self._by_component)})",
            "",
        ]
        used = sum(len(line) + 1 for line in lines)

        non_empty_comps: list[tuple[str, list[AtomicSpec]]] = []
        for comp in target_comps:
            comp_items = self._by_component.get(comp, [])
            if q:
                comp_items = [it for it in comp_items if q in f"{it.atomic_id} {it.title} {it.docstring}".lower()]
            if comp_items:
                non_empty_comps.append((comp, comp_items))

        for comp_idx, (comp, comp_items) in enumerate(non_empty_comps):
            remaining_comps = len(non_empty_comps) - comp_idx
            remaining_budget = max_chars - used
            comp_cap = (
                max(600, remaining_budget // remaining_comps)
                if components and remaining_comps > 1
                else remaining_budget
            )
            header = f"## {comp} ({len(comp_items)})"
            if used + len(header) + 2 > max_chars:
                lines.append("... [truncated by max_chars budget]")
                break
            lines.append(header)
            used += len(header) + 1
            comp_used = len(header) + 1
            for item in comp_items:
                row = item.compact_line()
                if used + len(row) + 1 > max_chars:
                    lines.append("... [truncated by max_chars budget]")
                    return "\n".join(lines)
                if components and remaining_comps > 1 and comp_used + len(row) + 1 > comp_cap:
                    lines.append(f"... [{comp} truncated for multi-component budget]")
                    used += len(lines[-1]) + 1
                    break
                lines.append(row)
                used += len(row) + 1
                comp_used += len(row) + 1
            lines.append("")
            used += 1
        return "\n".join(lines)

    def to_json_dict(self) -> dict[str, Any]:
        return {
            "total": self.total_count,
            "components": self.list_components(),
            "atomics": [item.to_dict() for item in self._atomics],
        }


def _safe_unparse(node: ast.AST | None) -> str:
    if node is None:
        return "Any"
    try:
        return ast.unparse(node)
    except Exception:
        return "Any"


def _is_atomic_decorator(dec: ast.AST) -> ast.Call | None:
    if not isinstance(dec, ast.Call):
        return None
    func = dec.func
    if isinstance(func, ast.Attribute) and func.attr == "atomic":
        return dec
    if isinstance(func, ast.Name) and func.id == "atomic":
        return dec
    return None


def _extract_param_overrides(call: ast.Call, keyword_name: str) -> dict[str, dict[str, Any]]:
    overrides: dict[str, dict[str, Any]] = {}
    for kw in call.keywords:
        if kw.arg != keyword_name or not isinstance(kw.value, (ast.List, ast.Tuple)):
            continue
        for elt in kw.value.elts:
            if not isinstance(elt, ast.Call):
                continue
            if not elt.args or not isinstance(elt.args[0], ast.Constant) or not isinstance(elt.args[0].value, str):
                continue
            pname = elt.args[0].value
            meta: dict[str, Any] = {}
            for pkw in elt.keywords:
                if pkw.arg == "required" and isinstance(pkw.value, ast.Constant):
                    meta["required"] = bool(pkw.value.value)
                elif pkw.arg == "types" and isinstance(pkw.value, ast.Constant):
                    meta["types"] = str(pkw.value.value)
                elif pkw.arg == "level":
                    meta["level"] = _safe_unparse(pkw.value)
            overrides[pname] = meta
    return overrides


def _load_yaml_safe(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        logger.debug("Failed to parse YAML metadata at %s", path)
        return {}


def _extract_title_from_locale(locale_data: dict[str, Any], atomic_id: str) -> str:
    # Support common locale layouts: flat keys or nested under atomic_id
    if atomic_id in locale_data:
        val = locale_data[atomic_id]
        if isinstance(val, str):
            return val
        if isinstance(val, dict):
            return str(val.get("title") or val.get("name") or val.get("comment") or "")
    for key in (f"{atomic_id}.title", f"{atomic_id}.name"):
        if key in locale_data and isinstance(locale_data[key], str):
            return locale_data[key]
    return ""


class AtomicCatalogBuilder:
    """Discovers and parses all component packages under ``engine/components``."""

    def __init__(self, components_dir: Path | str | None = None):
        self.components_dir = Path(components_dir) if components_dir else self._discover_components_dir()

    @staticmethod
    def _discover_components_dir() -> Path:
        here = Path(__file__).resolve()
        for parent in here.parents:
            candidate = parent / "components"
            if candidate.is_dir() and any(candidate.glob("astronverse-*")):
                return candidate
            engine_candidate = parent / "engine" / "components"
            if engine_candidate.is_dir():
                return engine_candidate
        return Path.cwd() / "engine" / "components"

    def build(self) -> AtomicCatalog:
        atomics: list[AtomicSpec] = []
        if self.components_dir.is_dir():
            for comp_dir in sorted(self.components_dir.iterdir()):
                if not comp_dir.is_dir() or not comp_dir.name.startswith("astronverse-"):
                    continue
                atomics.extend(self._scan_component(comp_dir))
            if atomics:
                return AtomicCatalog(atomics)

        # Fallback for installed python_core / standalone EXE bundles where
        # engine/components source tree does not exist and components live in site-packages/astronverse/*
        installed_atomics = self._scan_installed_astronverse_packages()
        if installed_atomics:
            return AtomicCatalog(installed_atomics)

        if not self.components_dir.is_dir():
            logger.warning("Components directory does not exist: %s", self.components_dir)
        return AtomicCatalog(atomics)

    def _scan_installed_astronverse_packages(self) -> list[AtomicSpec]:
        import importlib.util

        found: list[AtomicSpec] = []
        seen_ids: set[str] = set()
        ns_roots: list[Path] = []
        try:
            spec = importlib.util.find_spec("astronverse")
            if spec and spec.submodule_search_locations:
                for loc in spec.submodule_search_locations:
                    p = Path(loc).resolve()
                    if p.is_dir() and p not in ns_roots:
                        ns_roots.append(p)
        except Exception:
            pass

        # Also inspect sys.path entries for astronverse/ namespace directories
        import sys

        for entry in sys.path:
            if not entry:
                continue
            cand = Path(entry) / "astronverse"
            try:
                resolved = cand.resolve()
                if resolved.is_dir() and resolved not in ns_roots:
                    ns_roots.append(resolved)
            except OSError:
                continue

        skip_subpkgs = {"actionlib", "baseline", "local_mcp", "runner", "scheduler", "picker", "locator", "executor"}
        for ns_root in ns_roots:
            for sub_dir in sorted(ns_root.iterdir()):
                if not sub_dir.is_dir() or sub_dir.name.startswith("_") or sub_dir.name in skip_subpkgs:
                    continue
                pkg_name = f"astronverse-{sub_dir.name.replace('_', '-')}"
                for py_file in sorted(sub_dir.rglob("*.py")):
                    if py_file.name.startswith("test_") or "__pycache__" in py_file.parts:
                        continue
                    try:
                        tree = ast.parse(py_file.read_text(encoding="utf-8", errors="ignore"), filename=str(py_file))
                    except Exception:
                        continue
                    rel_parts = py_file.relative_to(ns_root.parent).with_suffix("").parts
                    if rel_parts and rel_parts[-1] == "__init__":
                        rel_parts = rel_parts[:-1]
                    rel_mod = ".".join(rel_parts)
                    for node in tree.body:
                        if not isinstance(node, ast.ClassDef):
                            continue
                        for member in node.body:
                            if not isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                                continue
                            dec_call = None
                            for dec in member.decorator_list:
                                dec_call = _is_atomic_decorator(dec)
                                if dec_call is not None:
                                    break
                            if dec_call is None:
                                continue
                            group = node.name
                            if (
                                dec_call.args
                                and isinstance(dec_call.args[0], ast.Constant)
                                and isinstance(dec_call.args[0].value, str)
                            ):
                                group = dec_call.args[0].value
                            atomic_id = f"{group}.{member.name}"
                            if atomic_id in seen_ids:
                                continue
                            seen_ids.add(atomic_id)
                            in_overrides = _extract_param_overrides(dec_call, "inputList")
                            out_overrides = _extract_param_overrides(dec_call, "outputList")
                            inputs = self._extract_inputs(member, in_overrides)
                            outputs = [
                                ParamSpec(
                                    name=oname,
                                    annotation=ometa.get("types", "Any"),
                                    required=False,
                                    types=ometa.get("types"),
                                )
                                for oname, ometa in out_overrides.items()
                            ]
                            found.append(
                                AtomicSpec(
                                    atomic_id=atomic_id,
                                    component=pkg_name,
                                    module_path=rel_mod,
                                    class_name=node.name,
                                    group=group,
                                    method=member.name,
                                    docstring=(ast.get_docstring(member) or "").strip(),
                                    title="",
                                    icon="",
                                    tree_paths=[],
                                    inputs=inputs,
                                    outputs=outputs,
                                )
                            )
        return found

    def _scan_component(self, comp_dir: Path) -> list[AtomicSpec]:
        cfg = _load_yaml_safe(comp_dir / "config.yaml")
        atomic_cfg = cfg.get("atomic", {}) if isinstance(cfg.get("atomic"), dict) else {}
        locale_data = _load_yaml_safe(comp_dir / "locale" / "zh_CN.yaml")
        locale_json = _load_yaml_safe(comp_dir / "locale" / "zh_CN.json")
        if locale_json:
            locale_data = {**locale_data, **locale_json}

        src_root = comp_dir / "src"
        if not src_root.is_dir():
            return []

        found: list[AtomicSpec] = []
        for py_file in sorted(src_root.rglob("*.py")):
            if py_file.name.startswith("test_"):
                continue
            try:
                tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            except Exception:
                logger.debug("Skipping unparseable Python file: %s", py_file)
                continue

            rel_mod = ".".join(py_file.relative_to(src_root).with_suffix("").parts)
            for node in tree.body:
                if not isinstance(node, ast.ClassDef):
                    continue
                for member in node.body:
                    if not isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        continue
                    dec_call = None
                    for dec in member.decorator_list:
                        dec_call = _is_atomic_decorator(dec)
                        if dec_call is not None:
                            break
                    if dec_call is None:
                        continue

                    group = node.name
                    if (
                        dec_call.args
                        and isinstance(dec_call.args[0], ast.Constant)
                        and isinstance(dec_call.args[0].value, str)
                    ):
                        group = dec_call.args[0].value

                    atomic_id = f"{group}.{member.name}"
                    in_overrides = _extract_param_overrides(dec_call, "inputList")
                    out_overrides = _extract_param_overrides(dec_call, "outputList")

                    inputs = self._extract_inputs(member, in_overrides)
                    outputs = [
                        ParamSpec(
                            name=oname,
                            annotation=ometa.get("types", "Any"),
                            required=False,
                            types=ometa.get("types"),
                        )
                        for oname, ometa in out_overrides.items()
                    ]

                    cfg_entry = atomic_cfg.get(atomic_id, {})
                    if not isinstance(cfg_entry, dict):
                        cfg_entry = {}
                    raw_paths = cfg_entry.get("path", [])
                    if isinstance(raw_paths, list):
                        tree_paths = [str(p) for p in raw_paths if str(p).strip()]
                    elif isinstance(raw_paths, str) and raw_paths.strip():
                        tree_paths = [raw_paths.strip()]
                    else:
                        tree_paths = []

                    title = _extract_title_from_locale(locale_data, atomic_id) or str(cfg_entry.get("title", ""))

                    found.append(
                        AtomicSpec(
                            atomic_id=atomic_id,
                            component=comp_dir.name,
                            module_path=rel_mod,
                            class_name=node.name,
                            group=group,
                            method=member.name,
                            docstring=(ast.get_docstring(member) or "").strip(),
                            title=title,
                            icon=str(cfg_entry.get("icon", "")),
                            tree_paths=tree_paths,
                            inputs=inputs,
                            outputs=outputs,
                        )
                    )
        return found

    @staticmethod
    def _extract_inputs(
        func: ast.FunctionDef | ast.AsyncFunctionDef,
        overrides: dict[str, dict[str, Any]],
    ) -> list[ParamSpec]:
        args = func.args.args
        defaults = func.args.defaults
        first_default_idx = len(args) - len(defaults)
        params: list[ParamSpec] = []

        for idx, arg in enumerate(args):
            if (idx == 0 and arg.arg in {"self", "cls"}) or arg.arg.startswith("_"):
                continue
            has_default = idx >= first_default_idx
            default_str = _safe_unparse(defaults[idx - first_default_idx]) if has_default else None
            ov = overrides.get(arg.arg, {})
            required = ov.get("required", not has_default)
            params.append(
                ParamSpec(
                    name=arg.arg,
                    annotation=_safe_unparse(arg.annotation),
                    default=default_str,
                    required=bool(required),
                    types=ov.get("types"),
                    level=ov.get("level"),
                )
            )
        return params
