"""Declarative RPA flow schema auto-migrator with dry-run diff, backup, rollback, and structural validation."""

from __future__ import annotations

import copy
import datetime as _dt
import json
import uuid
from pathlib import Path
from typing import Any

CURRENT_SCHEMA_VERSION = "1.2"

# Built-in legacy atomic rename rules
BUILTIN_ATOMIC_RENAMES: dict[str, str] = {
    "Browser.open_url": "Browser.open_web",
    "Browser.get_text": "BrowserElement.element_get_text",
    "Excel.read_cell_v1": "Excel.read_cell",
    "DataProcess.json_loads": "DataProcess.parse_json",
    "DataProcess.json_dumps": "DataProcess.to_json",
    "System.sleep": "Control.wait_time",
}

# Built-in parameter rename rules scoped by atomic (or "*" for global)
BUILTIN_PARAM_RENAMES: dict[str, dict[str, str]] = {
    "DataToolsExt.ini_config_manage": {"key": "option_key"},
    "GmCryptoExt.sm4_encrypt": {"key": "secret_key"},
    "GmCryptoExt.sm4_decrypt": {"key": "secret_key"},
    "*": {"timeout_ms": "timeout", "retryCount": "retry_count"},
}


class FlowSchemaMigrator:
    """Upgrades legacy AstronRPA flow JSON definitions to the latest canonical schema with safe backups."""

    def __init__(self, backup_dir: Path | str | None = None) -> None:
        self.backup_dir = Path(backup_dir).expanduser().resolve() if backup_dir else None

    def _extract_steps(self, payload: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
        for field in ("steps", "nodes", "blocks", "process"):
            val = payload.get(field)
            if isinstance(val, list):
                return field, val
        return "steps", []

    def analyze_flow(
        self,
        flow_payload: dict[str, Any],
        custom_mappings: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Perform a dry-run analysis of legacy schema differences without mutating the caller's object."""
        result = self._transform(flow_payload, custom_mappings=custom_mappings)
        return {
            "ok": True,
            "dry_run": True,
            "source_version": result["source_version"],
            "target_version": CURRENT_SCHEMA_VERSION,
            "needs_migration": result["needs_migration"],
            "change_count": len(result["changes"]),
            "changes": result["changes"],
            "warnings": result["warnings"],
            "step_count": len(result["migrated"].get("steps", [])),
        }

    def migrate_flow(
        self,
        flow_payload: dict[str, Any],
        custom_mappings: dict[str, str] | None = None,
        flow_id: str = "",
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Migrate flow_payload to CURRENT_SCHEMA_VERSION, optionally persisting a pre-migration backup."""
        if dry_run:
            return self.analyze_flow(flow_payload, custom_mappings=custom_mappings)

        backup_path = ""
        if self.backup_dir is not None:
            self.backup_dir.mkdir(parents=True, exist_ok=True)
            fid = str(flow_id or flow_payload.get("id") or flow_payload.get("flow_id") or "flow").strip()
            safe_fid = "".join(c if c.isalnum() or c in "-_" else "_" for c in fid)[:48]
            stamp = _dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            bp = self.backup_dir / f"{safe_fid}_{stamp}_{uuid.uuid4().hex[:6]}.backup.json"
            bp.write_text(json.dumps(flow_payload, ensure_ascii=False, indent=2), encoding="utf-8")
            backup_path = str(bp)

        result = self._transform(flow_payload, custom_mappings=custom_mappings)
        migrated = result["migrated"]
        migrated["schema_version"] = CURRENT_SCHEMA_VERSION
        migrated["migrated_at"] = _dt.datetime.now(_dt.timezone.utc).isoformat()
        migrated["migrated_from"] = result["source_version"]

        return {
            "ok": True,
            "dry_run": False,
            "source_version": result["source_version"],
            "target_version": CURRENT_SCHEMA_VERSION,
            "needs_migration": result["needs_migration"],
            "change_count": len(result["changes"]),
            "changes": result["changes"],
            "warnings": result["warnings"],
            "backup_path": backup_path,
            "flow": migrated,
        }

    def rollback_migration(self, backup_path: str) -> dict[str, Any]:
        """Restore the exact flow payload captured in a migration backup file."""
        bp = Path(backup_path).expanduser().resolve()
        if not bp.exists():
            raise ValueError(f"Backup file does not exist: {bp}")
        if self.backup_dir is not None:
            try:
                bp.relative_to(self.backup_dir)
            except ValueError as exc:
                raise ValueError("Backup path must reside inside the configured migration backup directory") from exc
        restored = json.loads(bp.read_text(encoding="utf-8"))
        return {"ok": True, "backup_path": str(bp), "flow": restored}

    def _transform(
        self,
        flow_payload: dict[str, Any],
        custom_mappings: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        if not isinstance(flow_payload, dict):
            raise ValueError("flow_payload must be a JSON object")

        migrated = copy.deepcopy(flow_payload)
        source_version = str(migrated.get("schema_version") or migrated.get("version") or "1.0")
        changes: list[dict[str, Any]] = []
        warnings: list[str] = []

        atomic_map = dict(BUILTIN_ATOMIC_RENAMES)
        if isinstance(custom_mappings, dict):
            for old_k, new_k in custom_mappings.items():
                if str(old_k).strip() and str(new_k).strip():
                    atomic_map[str(old_k).strip()] = str(new_k).strip()

        src_field, raw_steps = self._extract_steps(migrated)
        if src_field != "steps":
            changes.append({"kind": "container_rename", "from": src_field, "to": "steps"})
            migrated.pop(src_field, None)

        normalized_steps: list[dict[str, Any]] = []
        for idx, raw_step in enumerate(raw_steps):
            if not isinstance(raw_step, dict):
                warnings.append(f"Step #{idx} is not an object and was skipped")
                continue
            step = copy.deepcopy(raw_step)
            step_id = str(step.get("id") or step.get("step_id") or f"step_{idx + 1}")
            if "id" not in step:
                step["id"] = step_id
                changes.append({"kind": "fill_step_id", "step_index": idx, "value": step_id})

            # Normalize atomic key field
            atomic_key = str(step.get("atomic") or step.get("key") or step.get("action") or "").strip()
            if "atomic" not in step and atomic_key:
                step["atomic"] = atomic_key
                for legacy_field in ("key", "action"):
                    if legacy_field in step:
                        step.pop(legacy_field, None)
                        changes.append({"kind": "field_rename", "step_id": step_id, "from": legacy_field, "to": "atomic"})

            if atomic_key in atomic_map:
                new_atomic = atomic_map[atomic_key]
                step["atomic"] = new_atomic
                changes.append({"kind": "atomic_rename", "step_id": step_id, "from": atomic_key, "to": new_atomic})
                atomic_key = new_atomic

            # Normalize params container
            params = step.get("params")
            if params is None:
                if isinstance(step.get("inputs"), dict):
                    params = step.pop("inputs")
                    changes.append({"kind": "field_rename", "step_id": step_id, "from": "inputs", "to": "params"})
                elif isinstance(step.get("arguments"), dict):
                    params = step.pop("arguments")
                    changes.append({"kind": "field_rename", "step_id": step_id, "from": "arguments", "to": "params"})
                else:
                    params = {}
            if not isinstance(params, dict):
                warnings.append(f"Step {step_id} params was non-dict and coerced to empty dict")
                params = {}

            # Parameter rename rules (atomic-specific + global)
            scoped_renames = dict(BUILTIN_PARAM_RENAMES.get("*", {}))
            scoped_renames.update(BUILTIN_PARAM_RENAMES.get(atomic_key, {}))
            for old_p, new_p in scoped_renames.items():
                if old_p in params and new_p not in params:
                    val = params.pop(old_p)
                    if old_p == "timeout_ms" and isinstance(val, (int, float)):
                        val = round(val / 1000.0, 3)
                    params[new_p] = val
                    changes.append(
                        {"kind": "param_rename", "step_id": step_id, "atomic": atomic_key, "from": old_p, "to": new_p}
                    )
            step["params"] = params

            # Normalize legacy error handling block
            if "on_error" in step and "error_handling" not in step:
                step["error_handling"] = {"strategy": str(step.pop("on_error"))}
                changes.append({"kind": "field_rename", "step_id": step_id, "from": "on_error", "to": "error_handling"})

            normalized_steps.append(step)

        migrated["steps"] = normalized_steps
        needs_migration = bool(changes) or (source_version != CURRENT_SCHEMA_VERSION)
        return {
            "source_version": source_version,
            "needs_migration": needs_migration,
            "changes": changes,
            "warnings": warnings,
            "migrated": migrated,
        }
