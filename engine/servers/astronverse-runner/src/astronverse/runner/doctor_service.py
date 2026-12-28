"""AstronDoctor — clean-room read-only runtime diagnostics with automatic credential/PII redaction.

Provides scenario-scoped health probes (``current`` / ``recent`` / ``startup`` / ``workflow`` /
``agent``) covering Python runtime, bundled resources, local loopback services, recent workspace
execution failures, and strict secret redaction before exporting or returning reports to AI agents.
"""

from __future__ import annotations

import importlib.util
import json
import os
import platform
import re
import socket
import sys
import time
from pathlib import Path
from typing import Any

REDACTION_RULES: list[tuple[str, re.Pattern[str], str]] = [
    ("bearer_token", re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]{8,}", re.IGNORECASE), r"\1<REDACTED_TOKEN>"),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\b"), "<REDACTED_JWT>"),
    ("api_key_prefix", re.compile(r"\b(sk|ak|pk|ghp|gho|xoxb|xoxp)-[A-Za-z0-9_\-]{12,}\b"), "<REDACTED_API_KEY>"),
    (
        "kv_secret",
        re.compile(
            r"""((?:password|passwd|secret|api[_-]?key|access[_-]?token|x-astron-token|cookie|authorization)\s*[:=]\s*['"]?)([^'"\s,;}{]{4,})""",
            re.IGNORECASE,
        ),
        r"\1<REDACTED>",
    ),
    ("cn_id_card", re.compile(r"\b[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx]\b"), "<REDACTED_ID>"),
    ("cn_mobile", re.compile(r"(?<!\d)(1[3-9]\d)\d{4}(\d{4})(?!\d)"), r"\1****\2"),
]

CORE_PYTHON_PACKAGES = (
    "fastapi",
    "uvicorn",
    "pydantic",
    "yaml",
    "openpyxl",
    "pypdf",
    "PIL",
    "Crypto",
    "playwright",
)


class RedactEngine:
    """Deterministic secret & PII redactor for diagnostic logs and reports."""

    @staticmethod
    def redact_text(text: str) -> str:
        if not isinstance(text, str) or not text:
            return text
        out = text
        for _name, pattern, repl in REDACTION_RULES:
            out = pattern.sub(repl, out)
        return out

    @classmethod
    def redact_obj(cls, obj: Any) -> Any:
        if isinstance(obj, str):
            return cls.redact_text(obj)
        if isinstance(obj, list):
            return [cls.redact_obj(x) for x in obj]
        if isinstance(obj, dict):
            redacted: dict[str, Any] = {}
            for k, v in obj.items():
                kl = str(k).lower()
                if any(s in kl for s in ("password", "passwd", "secret", "token", "cookie", "authorization", "api_key")):
                    redacted[k] = "<REDACTED>" if v not in (None, "") else v
                else:
                    redacted[k] = cls.redact_obj(v)
            return redacted
        return obj


class AstronDoctorService:
    """Read-only diagnostic collector and root-cause advisor for AstronRPA."""

    def __init__(
        self,
        *,
        workspace_dir: str | Path | None = None,
        resource_dir: str | Path | None = None,
        store: Any | None = None,
    ) -> None:
        self.workspace_dir = Path(workspace_dir) if workspace_dir else None
        self.resource_dir = Path(resource_dir) if resource_dir else None
        self.store = store

    def _probe_port(self, port: int, timeout: float = 0.12) -> bool:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=timeout):
                return True
        except OSError:
            return False

    def _probe_python_packages(self) -> dict[str, bool]:
        return {pkg: importlib.util.find_spec(pkg) is not None for pkg in CORE_PYTHON_PACKAGES}

    def _probe_resources(self) -> dict[str, Any]:
        res_dir = self.resource_dir
        if res_dir is None:
            env_res = os.environ.get("ASTRON_RESOURCE_DIR", "").strip()
            res_dir = Path(env_res) if env_res else None
        if not res_dir or not res_dir.is_dir():
            return {"status": "unknown", "resource_dir": str(res_dir) if res_dir else None}

        checks = {
            "conf_yaml": (res_dir / "conf.yaml").is_file(),
            "meta_zh_cn": (res_dir / "meta" / "zh_CN" / "meta.json").is_file(),
            "meta_en_us": (res_dir / "meta" / "en_US" / "meta.json").is_file(),
            "builtin_browser": (res_dir / "builtin_browser" / ("chrome.exe" if sys.platform == "win32" else "chrome")).is_file(),
            "flow_host_exe": (res_dir / "astron_flow_host.exe").is_file(),
        }
        return {"status": "ok" if checks["conf_yaml"] else "warn", "resource_dir": str(res_dir), "files": checks}

    def _probe_recent_failures(self, since_minutes: int) -> list[dict[str, Any]]:
        if self.store is None:
            return []
        try:
            executions = self.store.list_executions(limit=50)
        except Exception:
            return []
        cutoff = time.time() - max(1, since_minutes) * 60
        failures: list[dict[str, Any]] = []
        for ex in executions:
            status = str(ex.get("status") or ex.get("state") or "").lower()
            if status not in ("failed", "error", "timeout"):
                continue
            created = ex.get("created_at") or ex.get("started_at")
            if isinstance(created, (int, float)) and created < cutoff:
                continue
            failures.append(
                RedactEngine.redact_obj(
                    {
                        "execution_id": ex.get("execution_id") or ex.get("id"),
                        "flow_id": ex.get("flow_id"),
                        "status": status,
                        "error": str(ex.get("error") or ex.get("error_message") or "")[:400],
                    }
                )
            )
        return failures[:20]

    def run_diagnosis(
        self,
        *,
        scenario: str = "current",
        since_minutes: int = 30,
        ports: list[int] | None = None,
    ) -> dict[str, Any]:
        valid_scenarios = {"current", "recent", "startup", "workflow", "agent"}
        mode = scenario if scenario in valid_scenarios else "current"
        findings: list[dict[str, Any]] = []

        # 1. Runtime environment probe
        pkgs = self._probe_python_packages()
        missing_core = [k for k in ("fastapi", "uvicorn", "pydantic", "yaml") if not pkgs.get(k)]
        if missing_core:
            findings.append(
                {
                    "severity": "error",
                    "area": "runtime",
                    "code": "missing_core_packages",
                    "message": f"Missing core Python packages: {missing_core}",
                    "remediation": "Re-extract python_core.7z or run uv sync in engine/",
                }
            )
        else:
            findings.append(
                {
                    "severity": "ok",
                    "area": "runtime",
                    "code": "python_runtime_ready",
                    "message": f"Python {platform.python_version()} core dependencies healthy",
                }
            )

        if not pkgs.get("playwright"):
            findings.append(
                {
                    "severity": "warn",
                    "area": "browser",
                    "code": "playwright_not_installed",
                    "message": "Playwright package not detected; built-in browser CDP automation may be limited",
                    "remediation": "Install playwright or use bundled AstronRPA Windows build",
                }
            )

        # 2. Resource & startup checks
        resources_info = self._probe_resources()
        if mode in ("current", "startup") and resources_info.get("status") == "warn":
            findings.append(
                {
                    "severity": "warn",
                    "area": "startup",
                    "code": "missing_conf_yaml",
                    "message": "resources/conf.yaml was not found in resource_dir",
                    "remediation": "Verify desktop installation integrity or set ASTRON_RESOURCE_DIR",
                }
            )

        # 3. Port checks (loopback only, read-only)
        port_results: dict[int, bool] = {}
        if ports:
            for p in ports[:10]:
                if 1 <= int(p) <= 65535:
                    port_results[int(p)] = self._probe_port(int(p))

        # 4. Recent workflow failures
        recent_failures = self._probe_recent_failures(since_minutes) if mode in ("current", "recent", "workflow", "agent") else []
        if recent_failures:
            findings.append(
                {
                    "severity": "warn",
                    "area": "workflow",
                    "code": "recent_execution_failures",
                    "message": f"Detected {len(recent_failures)} failed execution(s) in the last {since_minutes} minutes",
                    "remediation": "Inspect redacted failure records and re-run failing step with step-level trace",
                }
            )

        # 5. OS Keyring & credential backend diagnostics
        keyring_diag: dict[str, Any] = {}
        try:
            from astronverse.actionlib.credential_store import diagnose_keyring

            keyring_diag = diagnose_keyring(store_dir=self.workspace_dir)
            if keyring_diag.get("status") in ("warn", "error"):
                findings.append(
                    {
                        "severity": keyring_diag["status"],
                        "area": "credentials",
                        "code": "keyring_fallback_active",
                        "message": f"OS Keyring unavailable ({keyring_diag.get('os_keyring_detail')}); recommended backend: {keyring_diag.get('recommended_backend')}",
                        "remediation": "; ".join(keyring_diag.get("remediation") or []),
                    }
                )
        except Exception:
            keyring_diag = {"status": "unknown"}

        overall = "error" if any(f["severity"] == "error" for f in findings) else ("warn" if any(f["severity"] == "warn" for f in findings) else "ok")
        report = {
            "doctor_version": "1.1.0",
            "scenario": mode,
            "since_minutes": since_minutes,
            "generated_at": int(time.time()),
            "overall_status": overall,
            "environment": {
                "platform": platform.system(),
                "release": platform.release(),
                "machine": platform.machine(),
                "python_version": platform.python_version(),
                "workspace_exists": bool(self.workspace_dir and self.workspace_dir.exists()),
            },
            "packages": pkgs,
            "resources": resources_info,
            "keyring": keyring_diag,
            "ports": port_results,
            "recent_failures": recent_failures,
            "findings": findings,
            "redacted": True,
        }
        return RedactEngine.redact_obj(report)

    def export_redacted_bundle(self, report: dict[str, Any], output_path: str | Path) -> str:
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        safe = RedactEngine.redact_obj(report)
        out.write_text(json.dumps(safe, ensure_ascii=False, indent=2), encoding="utf-8")
        return str(out)
