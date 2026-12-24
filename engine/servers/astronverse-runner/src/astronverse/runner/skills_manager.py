"""Standard Agent SKILL.md package validator, repository, and built-in exporter.

Supports importing, validating, listing, and exporting portable Agent Skill
directories following the ``SKILL.md`` YAML frontmatter specification
(requiring ``name`` and ``description``), enabling AstronRPA workflows and
atomics to plug cleanly into external coding/desktop AI Agents.
"""

from __future__ import annotations

import re
import shutil
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import yaml
from astronverse.local_mcp.catalog import AtomicCatalog

_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", re.DOTALL)
_SAFE_SKILL_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


@dataclass
class SkillInfo:
    name: str
    description: str
    directory: str
    skill_md_path: str
    body_chars: int
    files: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _find_skill_md(skill_dir: Path) -> Path | None:
    for candidate in ("SKILL.md", "skill.md"):
        path = skill_dir / candidate
        if path.is_file():
            return path
    return None


def parse_skill_markdown(text: str) -> tuple[dict[str, Any], str]:
    """Parse YAML frontmatter and body from a ``SKILL.md`` file."""
    match = _FRONTMATTER_RE.match(text.lstrip("\ufeff"))
    if not match:
        raise ValueError("SKILL.md must begin with YAML frontmatter delimited by '---'.")
    raw_meta, body = match.group(1), match.group(2)
    try:
        meta = yaml.safe_load(raw_meta)
    except yaml.YAMLError as exc:
        raise ValueError(f"Invalid YAML frontmatter in SKILL.md: {exc}") from exc
    if not isinstance(meta, dict):
        raise ValueError("SKILL.md frontmatter must be a YAML mapping.")
    name = str(meta.get("name") or "").strip()
    desc = str(meta.get("description") or "").strip()
    if not name or not desc:
        raise ValueError("SKILL.md frontmatter must define non-empty 'name' and 'description' fields.")
    if not _SAFE_SKILL_NAME_RE.match(name):
        raise ValueError(f"Invalid skill name '{name}': only [A-Za-z0-9._-] allowed.")
    return meta, body.strip()


def validate_skill_dir(skill_dir: Path | str) -> dict[str, Any]:
    """Validate a directory as a compliant Agent SKILL.md package."""
    root = Path(skill_dir).resolve()
    issues: list[str] = []
    if not root.is_dir():
        return {"valid": False, "directory": str(root), "issues": ["Directory does not exist."], "skill": None}

    skill_md = _find_skill_md(root)
    if skill_md is None:
        return {
            "valid": False,
            "directory": str(root),
            "issues": ["Missing SKILL.md or skill.md at skill package root."],
            "skill": None,
        }

    try:
        meta, body = parse_skill_markdown(skill_md.read_text(encoding="utf-8"))
    except ValueError as exc:
        issues.append(str(exc))
        return {"valid": False, "directory": str(root), "issues": issues, "skill": None}

    if not body:
        issues.append("SKILL.md instruction body is empty.")

    rel_files = sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())
    info = SkillInfo(
        name=str(meta["name"]).strip(),
        description=str(meta["description"]).strip(),
        directory=str(root),
        skill_md_path=str(skill_md),
        body_chars=len(body),
        files=rel_files,
        metadata={k: v for k, v in meta.items() if k not in {"name", "description"}},
    )
    return {
        "valid": len(issues) == 0,
        "directory": str(root),
        "issues": issues,
        "skill": info.to_dict(),
    }


class SkillsManager:
    """Manages local Agent SKILL.md packages under a workspace directory."""

    def __init__(self, skills_root: Path | str):
        self.skills_root = Path(skills_root).resolve()
        self.skills_root.mkdir(parents=True, exist_ok=True)

    def list_skills(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for entry in sorted(self.skills_root.iterdir()):
            if not entry.is_dir():
                continue
            check = validate_skill_dir(entry)
            if check["valid"] and check["skill"] is not None:
                items.append(check["skill"])
        return items

    def get_skill(self, name: str) -> dict[str, Any]:
        if not _SAFE_SKILL_NAME_RE.match(name):
            raise ValueError(f"Invalid skill name: '{name}'.")
        target = (self.skills_root / name).resolve()
        check = validate_skill_dir(target)
        if not check["valid"] or check["skill"] is None:
            raise FileNotFoundError(f"Skill '{name}' not found or invalid.")
        skill_md = Path(check["skill"]["skill_md_path"])
        return {
            **check["skill"],
            "content": skill_md.read_text(encoding="utf-8"),
        }

    def import_skill_dir(self, source_dir: Path | str, overwrite: bool = True) -> dict[str, Any]:
        check = validate_skill_dir(source_dir)
        if not check["valid"] or check["skill"] is None:
            raise ValueError("; ".join(check["issues"]))
        skill_name = str(check["skill"]["name"])
        dest = (self.skills_root / skill_name).resolve()
        if dest.exists():
            if not overwrite:
                raise FileExistsError(f"Skill '{skill_name}' already exists.")
            shutil.rmtree(dest)
        shutil.copytree(Path(source_dir).resolve(), dest)
        return validate_skill_dir(dest)["skill"]

    def delete_skill(self, name: str) -> bool:
        if not _SAFE_SKILL_NAME_RE.match(name):
            raise ValueError(f"Invalid skill name: '{name}'.")
        target = (self.skills_root / name).resolve()
        if not target.is_dir():
            return False
        shutil.rmtree(target)
        return True

    def export_builtin_skills(
        self,
        catalog: AtomicCatalog,
        target_dir: Path | str | None = None,
    ) -> dict[str, Any]:
        """Generate AstronRPA's 3 built-in Agent Skills (web-automation, astron-builtins, astron-sdk)."""
        out_root = Path(target_dir).resolve() if target_dir else self.skills_root
        out_root.mkdir(parents=True, exist_ok=True)

        browser_ref = catalog.compact_prompt(components=["astronverse-browser"], max_chars=5000)
        builtins_ref = catalog.compact_prompt(max_chars=9000)

        packages: dict[str, str] = {
            "web-automation": (
                "---\n"
                "name: web-automation\n"
                "description: Author and troubleshoot AstronRPA CDP browser automation workflows without extensions.\n"
                "---\n\n"
                "# AstronRPA Web Automation Skill\n\n"
                "## Workflow Rules\n"
                "- Prefer `ControlledBrowser` CDP atomics for extension-free browser control.\n"
                "- Always use keyword arguments (`key=value`) when invoking `@atomicMg.atomic` methods.\n"
                "- Set `on_error: retry` and `retries: 2` on navigation, click, and network steps.\n"
                "- Use `astron_browser_inspect` to verify selectors and iframe counts before execution.\n\n"
                f"{browser_ref}\n"
            ),
            "astron-builtins": (
                "---\n"
                "name: astron-builtins\n"
                "description: Reference guide for AstronRPA built-in atomic components and Workflow DSL authoring.\n"
                "---\n\n"
                "# AstronRPA Built-in Atomics & Workflow DSL\n\n"
                "## Authoring Loop\n"
                "1. Call `astron_wiki_search` or `astron_dsl_guide` for exact component signatures.\n"
                "2. Write compact YAML Workflow DSL (`use:`, `with:`, `out:`, `on_error:`).\n"
                "3. Compile via `astron_dsl_compile` and audit via `astron_copilot_appreview`.\n"
                "4. Never hardcode tokens/passwords; declare `secret: true` variables.\n\n"
                f"{builtins_ref}\n"
            ),
            "astron-sdk": (
                "---\n"
                "name: astron-sdk\n"
                "description: Drive AstronRPA via astron-cli, Local OpenAPI, MCP, and pending_form HITL protocol.\n"
                "---\n\n"
                "# AstronRPA Agent SDK & CLI Skill\n\n"
                "## CLI Commands\n"
                "- `astron-cli agent list [--search <text>]`\n"
                "- `astron-cli agent schema --id <flow_id>`\n"
                "- `astron-cli agent run --id <flow_id> --input-json '{...}'`\n"
                "- `astron-cli agent status --execution-id <id>`\n"
                "- `astron-cli agent form submit --execution-id <id> --input-json '{...}'`\n"
                "- `astron-cli agent logs --execution-id <id>`\n"
                "- `astron-cli agent stop --execution-id <id>`\n\n"
                "## HITL Form Protocol\n"
                "When `status` reports `state: pending_form`, inspect `pending_form.json_schema` and submit "
                "validated fields via `astron-cli agent form submit` to resume the paused flow.\n"
            ),
        }

        exported: list[dict[str, Any]] = []
        for skill_name, md_content in packages.items():
            sdir = out_root / skill_name
            sdir.mkdir(parents=True, exist_ok=True)
            (sdir / "SKILL.md").write_text(md_content, encoding="utf-8")
            validated = validate_skill_dir(sdir)
            exported.append(validated["skill"])

        return {"output_dir": str(out_root), "count": len(exported), "skills": exported}
