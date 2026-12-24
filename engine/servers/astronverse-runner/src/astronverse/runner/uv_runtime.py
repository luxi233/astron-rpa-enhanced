"""Embedded uv / uvx runtime manager for zero-config MCP servers and isolated flow venvs."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any


class UvRuntimeManager:
    """Discovers bundled/system ``uv`` & ``uvx`` binaries and prepares zero-config runtimes."""

    def __init__(
        self,
        bundle_dir: Path | str | None = None,
        runner: Callable[..., Any] | None = None,
    ):
        self.bundle_dir = Path(bundle_dir).resolve() if bundle_dir else None
        self._runner = runner or subprocess.run

    def _find_binary(self, name: str) -> tuple[str | None, str]:
        candidates: list[Path] = []
        if self.bundle_dir is not None:
            for sub in ("bin", "runtime/uv", "tools/uv", ""):
                base = self.bundle_dir / sub if sub else self.bundle_dir
                candidates.append(base / name)
                candidates.append(base / f"{name}.exe")
        for cand in candidates:
            if cand.is_file():
                return str(cand), "bundled"

        found = shutil.which(name)
        if found:
            return found, "system"
        for extra in ("/opt/homebrew/bin", "/usr/local/bin", str(Path.home() / ".local" / "bin")):
            p = Path(extra) / name
            if p.is_file():
                return str(p), "system"
        return None, "missing"

    def find_uv(self) -> tuple[str | None, str]:
        return self._find_binary("uv")

    def find_uvx(self) -> tuple[str | None, str]:
        return self._find_binary("uvx")

    def get_runtime_status(self) -> dict[str, Any]:
        uv_path, uv_source = self.find_uv()
        uvx_path, uvx_source = self.find_uvx()
        version = ""
        if uv_path:
            try:
                proc = self._runner([uv_path, "--version"], capture_output=True, text=True, timeout=10, check=True)
                version = (proc.stdout or "").strip()
            except Exception:
                version = ""
        return {
            "ready": bool(uv_path),
            "uv_path": uv_path or "",
            "uv_source": uv_source,
            "uvx_path": uvx_path or "",
            "uvx_source": uvx_source,
            "version": version,
        }

    def build_mcp_launch_command(
        self,
        package_name: str,
        extra_args: list[str] | None = None,
        env: dict[str, str] | None = None,
        python_version: str = "3.13",
        with_packages: list[str] | None = None,
    ) -> dict[str, Any]:
        """Build a zero-config ``uvx`` command & MCP server JSON snippet for third-party Python MCP servers."""
        pkg = package_name.strip()
        if not pkg:
            raise ValueError("package_name must not be empty.")
        uvx_path, uvx_source = self.find_uvx()
        cmd = uvx_path or "uvx"
        args: list[str] = ["--python", python_version]
        for extra_pkg in with_packages or []:
            if extra_pkg.strip():
                args.extend(["--with", extra_pkg.strip()])
        args.append(pkg)
        if extra_args:
            args.extend(str(a) for a in extra_args)

        merged_env = {"UV_PYTHON_PREFERENCE": "only-managed", **(env or {})}
        return {
            "command": cmd,
            "args": args,
            "env": merged_env,
            "uvx_source": uvx_source,
            "mcp_config": {
                pkg: {
                    "command": cmd,
                    "args": args,
                    "env": merged_env,
                }
            },
        }

    def ensure_flow_venv(
        self,
        flow_id: str,
        requirements: list[str] | None = None,
        venv_root: Path | str | None = None,
        python_version: str = "3.13",
    ) -> dict[str, Any]:
        """Create or update an isolated virtual environment for a flow using ``uv``."""
        uv_path, _ = self.find_uv()
        if not uv_path:
            raise RuntimeError("uv binary not found; bundle uv or install it before provisioning flow venvs.")
        base = Path(venv_root).resolve() if venv_root else (self.bundle_dir or Path.cwd()) / "venvs"
        target_venv = base / flow_id
        target_venv.parent.mkdir(parents=True, exist_ok=True)

        commands_run: list[list[str]] = []
        venv_cmd = [uv_path, "venv", "--python", python_version, str(target_venv)]
        self._runner(venv_cmd, capture_output=True, text=True, timeout=120, check=True)
        commands_run.append(venv_cmd)

        reqs = [r.strip() for r in (requirements or []) if r.strip()]
        if reqs:
            py_bin = target_venv / "Scripts" / "python.exe" if os.name == "nt" else target_venv / "bin" / "python"
            install_cmd = [uv_path, "pip", "install", "--python", str(py_bin), *reqs]
            self._runner(install_cmd, capture_output=True, text=True, timeout=300, check=True)
            commands_run.append(install_cmd)

        return {
            "ok": True,
            "flow_id": flow_id,
            "venv_path": str(target_venv),
            "installed": reqs,
            "commands": commands_run,
        }

    def generate_bootstrap_scripts(self, output_dir: Path | str, python_version: str = "3.13") -> dict[str, Any]:
        """Generate Windows/POSIX installer bootstrap scripts and manifest for embedded ``uv``/``uvx``."""
        out = Path(output_dir).resolve()
        out.mkdir(parents=True, exist_ok=True)

        bat_path = out / "bootstrap_uv.bat"
        bat_path.write_text(
            "@echo off\n"
            "setlocal\n"
            'set "ASTRON_UV_DIR=%~dp0runtime\\uv"\n'
            'if exist "%ASTRON_UV_DIR%\\uv.exe" (\n'
            '  set "PATH=%ASTRON_UV_DIR%;%PATH%"\n'
            ")\n"
            f"uv python install {python_version}\n"
            "uv --version\n"
            "endlocal\n",
            encoding="utf-8",
        )

        sh_path = out / "bootstrap_uv.sh"
        sh_path.write_text(
            "#!/usr/bin/env bash\n"
            "set -euo pipefail\n"
            'SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"\n'
            'if [ -x "$SCRIPT_DIR/runtime/uv/uv" ]; then\n'
            '  export PATH="$SCRIPT_DIR/runtime/uv:$PATH"\n'
            "fi\n"
            f"uv python install {python_version}\n"
            "uv --version\n",
            encoding="utf-8",
        )

        manifest_path = out / "uv_runtime_manifest.json"
        manifest = {
            "python_version": python_version,
            "status": self.get_runtime_status(),
            "scripts": {
                "windows": str(bat_path),
                "posix": str(sh_path),
            },
        }
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        return {
            "manifest": str(manifest_path),
            "windows_script": str(bat_path),
            "posix_script": str(sh_path),
        }
