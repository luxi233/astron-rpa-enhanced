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
        """Generate AstronRPA's 4 built-in Agent Skills synced to the live catalog and 68 MCP tools."""
        out_root = Path(target_dir).resolve() if target_dir else self.skills_root
        out_root.mkdir(parents=True, exist_ok=True)

        browser_ref = catalog.compact_prompt(components=["astronverse-browser"], max_chars=5500)
        builtins_ref = catalog.compact_prompt(max_chars=10000)

        packages: dict[str, str] = {
            "web-automation": (
                "---\n"
                "name: web-automation\n"
                "description: Author and troubleshoot AstronRPA Chromium CDP, Browser-Use [e1], CEF/Electron, SmartDatePicker, and self-healing web workflows.\n"
                "---\n\n"
                "# AstronRPA Web Automation Skill\n\n"
                "## Workflow Rules\n"
                "- Prefer `ControlledBrowser` CDP atomics & `BrowserUseBridge.capture_accessibility_snapshot` (`[e1]`..`[eN]`) to save 90%+ LLM tokens.\n"
                "- For desktop embedded browsers (Qianniu/WeChat/WeCom/DingTalk/Electron), use `CefBridgeExt.discover_cef_targets` & `attach_cef_page`.\n"
                "- For dynamic-ID forms, use `AiJudgmentAssocExt.get_associated_elements` (relative anchor XPath) and `ElementHealer.heal_element_selector`.\n"
                "- For AntD/ElementUI/Layui/Flatpickr date controls, use `SmartDatePickerExt.select_smart_date`.\n"
                "- Always use keyword arguments (`key=value`) when invoking `@atomicMg.atomic` methods.\n"
                "- Set `on_error: retry` and `retries: 2` on navigation, click, and network steps.\n\n"
                f"{browser_ref}\n"
            ),
            "astron-builtins": (
                "---\n"
                "name: astron-builtins\n"
                "description: Complete reference guide for AstronRPA's 41 components (1,575+ atomics) including DataBook, Global Assets, SOAP/WSDL, EWS, COM/Serial, CV Anchor, HumanMotion, and DataTrim.\n"
                "---\n\n"
                "# AstronRPA Built-in Atomics & Workflow DSL\n\n"
                "## Authoring Loop\n"
                "1. Call `astron_copilot_spec` (`/spec`) to break down business requirements, then `astron_wiki_search` for exact signatures.\n"
                "2. Write compact YAML Workflow DSL (`use:`, `with:`, `out:`, `on_error:`).\n"
                "3. Store secrets in `AssetCenter.set_asset(..., value_type='secret')` (AES-256-GCM) and tabular state in `DataBookExt` (zero-Office multi-sheet SQLite).\n"
                "4. Compile via `astron_dsl_compile`, audit via `astron_copilot_appreview`, and document via `astron_copilot_explain` (`/explain`).\n\n"
                "## Highlights Added in v1.1.8\n"
                "- **Data & Office**: `DataBookExt.*`, `DataTrimExt.safe_truncate` / `batch_normalize_records`, `BigDataTable.*`, `WpsOnline.*`\n"
                "- **Enterprise Protocols**: `EmailEnterpriseExt.discover_email_settings` / `ews_list_messages` / `ews_send_email`, `SoapWebServiceExt.*`, `ComSerialExt.*`\n"
                "- **AI & Anti-Bot**: `AiJudgmentAssocExt.intelligent_judgment` / `get_associated_elements`, `HumanMotionExt.*`, `CvAnchorExt.*`\n\n"
                f"{builtins_ref}\n"
            ),
            "astron-sdk": (
                "---\n"
                "name: astron-sdk\n"
                "description: Drive AstronRPA via astron-cli, Local OpenAPI (150+ routes), 68 MCP tools, astronrpa:// signed deep links, and HITL pending_form protocol.\n"
                "---\n\n"
                "# AstronRPA Agent SDK & CLI Skill\n\n"
                "## CLI Commands\n"
                "- `astron-cli health` / `astron-cli doctor`\n"
                "- `astron-cli agent list [--search <text>]` / `astron-cli agent schema --id <flow_id>`\n"
                "- `astron-cli agent run --id <flow_id> --input-json '{...}'`\n"
                "- `astron-cli agent status --execution-id <id>` / `astron-cli agent logs --execution-id <id>`\n"
                "- `astron-cli agent form submit --execution-id <id> --input-json '{...}'`\n"
                "- `astron-cli queue list|enqueue|dequeue|reenqueue`\n\n"
                "## HITL & Security Gates\n"
                "- When `status` reports `state: pending_form`, submit validated JSON via `form submit` to resume.\n"
                "- External deep links use HMAC-SHA256 signed `astronrpa://run?...` URLs via `astron_url_link_sign`.\n"
                "- Shared `.astron` packages and standalone bundles include `package.sigstore.json` SHA-256/HMAC integrity verification.\n"
            ),
            "enterprise-ops": (
                "---\n"
                "name: enterprise-ops\n"
                "description: Operate 7x24 unattended AstronRPA robots with StuckWatchdog, Failure GIF Replay, AI Error Diagnostics, Local Version Diff/Rollback, and Disk Cache Governance.\n"
                "---\n\n"
                "# AstronRPA 7x24 Enterprise Ops & Studio Governance Skill\n\n"
                "## Reliability & Diagnostics MCP Tools\n"
                "- `astron_robot_health`: CPU, process RSS MB, RAM, threads, and disk telemetry.\n"
                "- `astron_watchdog_stack_dump`: Capture live all-thread Python stacks when a flow hangs.\n"
                "- `astron_error_diagnose`: Capture DataTrim-redacted variable snapshots, classify root causes, and emit fix diffs.\n"
                "- `astron_flow_search_refs`: Cross-flow block search, symbol reference tracing, and orphan variable/selector cleanup.\n"
                "- `astron_flow_version_diff`: Semantic local snapshots, node-level structural diff, and one-click rollback.\n"
                "- `astron_cache_clean`: Retention-based cleanup of aged logs, GIF replays, stuck dumps, crash bundles, and uploads.\n"
                "- `astron_asset_manage` & `astron_databook_manage`: Multi-env encrypted global assets and built-in multi-sheet DataBook.\n"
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

    def stage_and_promote_skill(self, working_dir: str | Path) -> dict[str, Any]:
        """Validate a skill in an isolated staging copy (SKILL.md + script AST syntax) then atomically promote it."""
        import ast
        import hashlib
        import shutil
        import time

        src = Path(working_dir).resolve()
        if not src.is_dir():
            raise FileNotFoundError(f"Skill working directory not found: {src}")

        validation = validate_skill_dir(src)
        if not validation.get("valid"):
            raise ValueError(f"Skill validation failed: {validation.get('errors')}")

        skill_info = validation["skill"]
        skill_name = str(skill_info["name"]).strip()
        if not skill_name or "/" in skill_name or "\\" in skill_name or ".." in skill_name:
            raise ValueError(f"Invalid skill name: {skill_name!r}")

        # Verify syntax of every Python script inside the working copy before staging
        checked_scripts: list[str] = []
        for pyf in sorted(src.rglob("*.py")):
            ast.parse(pyf.read_text(encoding="utf-8"), filename=str(pyf))
            checked_scripts.append(pyf.relative_to(src).as_posix())

        staging_root = self.skills_root / ".staging"
        staging_root.mkdir(parents=True, exist_ok=True)
        stage_dir = staging_root / f"{skill_name}_{int(time.time() * 1000)}"
        target_dir = self.skills_root / skill_name
        backup_dir = self.skills_root / f".{skill_name}.bak"

        try:
            shutil.copytree(src, stage_dir)
            # Compute deterministic SHA-256 content digest of staged skill
            h = hashlib.sha256()
            for fp in sorted(p for p in stage_dir.rglob("*") if p.is_file() and p.name != ".DS_Store"):
                h.update(fp.relative_to(stage_dir).as_posix().encode("utf-8") + b"\x00" + fp.read_bytes() + b"\x00")
            digest = h.hexdigest()

            had_existing = target_dir.exists()
            if backup_dir.exists():
                shutil.rmtree(backup_dir, ignore_errors=True)
            if had_existing:
                target_dir.rename(backup_dir)
            try:
                stage_dir.rename(target_dir)
            except Exception:
                if had_existing and backup_dir.exists():
                    backup_dir.rename(target_dir)
                raise
            if backup_dir.exists():
                shutil.rmtree(backup_dir, ignore_errors=True)

            return {
                "ok": True,
                "skill_name": skill_name,
                "action": "promoted_upgrade" if had_existing else "promoted_new",
                "target_dir": str(target_dir),
                "content_digest": digest,
                "checked_scripts": checked_scripts,
            }
        finally:
            if stage_dir.exists():
                shutil.rmtree(stage_dir, ignore_errors=True)
