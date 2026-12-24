"""Application lifecycle, runtime parameters, persistent custom data, and bundled resource file atomics.

Clean-room implementation for Yingdao Groups 38 (应用) & 39 (资源文件):
- ``get_app_params`` / ``terminate_app`` / ``save_custom_data`` / ``read_custom_data``
- ``get_resource_path`` / ``read_resource_file`` / ``copy_resource_file`` / ``copy_resource_to_clipboard``
"""

from __future__ import annotations

import base64
import datetime
import json
import os
import platform
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta, AtomicLevel, AtomicOption
from astronverse.actionlib.atomic import atomicMg

_RUNTIME_APP_PARAMS: dict[str, Any] = {}
_TERMINATION_STATE: dict[str, Any] = {
    "terminated": False,
    "reason": "",
    "exit_code": 0,
    "status": "running",
    "timestamp": "",
}


def set_runtime_app_params(params: dict[str, Any]) -> None:
    """Bind in-process runtime application parameters (used by launcher or tests)."""
    _RUNTIME_APP_PARAMS.clear()
    _RUNTIME_APP_PARAMS.update(params)


def reset_app_runtime_state() -> None:
    """Reset in-process runtime params and termination state."""
    _RUNTIME_APP_PARAMS.clear()
    _TERMINATION_STATE.update(
        {
            "terminated": False,
            "reason": "",
            "exit_code": 0,
            "status": "running",
            "timestamp": "",
        }
    )


def _sanitize_namespace(namespace: str) -> str:
    cleaned = "".join(ch if (ch.isalnum() or ch in ("-", "_")) else "_" for ch in (namespace or "default").strip())
    return cleaned or "default"


def _resolve_store_file(namespace: str, store_dir: str = "") -> Path:
    root = Path(store_dir).expanduser() if store_dir.strip() else (Path.home() / ".astron_rpa" / "custom_data")
    root.mkdir(parents=True, exist_ok=True)
    return root / f"{_sanitize_namespace(namespace)}.json"


def _resolve_resource_root(resource_dir: str = "") -> Path:
    if resource_dir.strip():
        return Path(resource_dir).expanduser().resolve()
    env_dir = os.environ.get("ASTRON_RESOURCE_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    return (Path.cwd() / "resources").resolve()


class AppOps:
    """Application runtime parameters, termination, persistent custom data, and bundled resource file operations."""

    @staticmethod
    @atomicMg.atomic(
        "AppOps",
        inputList=[
            atomicMg.param("param_name", types="Str", required=False),
            atomicMg.param("default", types="Any", required=False),
            atomicMg.param("env_prefix", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param(
                "params_file",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value, params={"file_type": "file"}
                ),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("app_params", types="Any")],
    )
    def get_app_params(
        param_name: str = "",
        default: Any = None,
        env_prefix: str = "ASTRON_APP_PARAM_",
        params_file: str = "",
    ) -> Any:
        """Read current RPA application launch parameters from runtime registry, JSON file, and environment."""
        merged: dict[str, Any] = {}

        if env_prefix:
            for env_k, env_v in os.environ.items():
                if env_k.startswith(env_prefix):
                    env_param = env_k[len(env_prefix) :]
                    if env_param:
                        merged[env_param] = env_v

        json_path = params_file.strip() or os.environ.get("ASTRON_APP_PARAMS_FILE", "").strip()
        if json_path:
            p = Path(json_path).expanduser()
            if p.is_file():
                loaded = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    merged.update(loaded)

        merged.update(_RUNTIME_APP_PARAMS)

        if param_name.strip():
            return merged.get(param_name.strip(), default)
        return merged

    @staticmethod
    @atomicMg.atomic(
        "AppOps",
        inputList=[
            atomicMg.param("reason", types="Str", required=False),
            atomicMg.param("exit_code", types="Int", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param(
                "status",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SELECT.value),
                options=[
                    AtomicOption(label="正常结束 (success)", value="success"),
                    AtomicOption(label="异常终止 (failed)", value="failed"),
                    AtomicOption(label="用户取消 (cancelled)", value="cancelled"),
                ],
            ),
            atomicMg.param(
                "raise_exit",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SWITCH.value),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("terminate_result", types="Dict")],
    )
    def terminate_app(
        reason: str = "",
        exit_code: int = 0,
        status: str = "terminated",
        raise_exit: bool = False,
    ) -> dict[str, Any]:
        """Terminate the current RPA application run and record exit status and reason."""
        ts = datetime.datetime.now(datetime.UTC).isoformat()
        record = {
            "ok": True,
            "terminated": True,
            "reason": str(reason or ""),
            "exit_code": int(exit_code),
            "status": str(status or "terminated"),
            "timestamp": ts,
        }
        _TERMINATION_STATE.update(record)
        if raise_exit:
            raise SystemExit(int(exit_code))
        return dict(record)

    @staticmethod
    @atomicMg.atomic(
        "AppOps",
        inputList=[
            atomicMg.param("data_key", types="Str"),
            atomicMg.param("value", types="Any"),
            atomicMg.param("namespace", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param(
                "store_dir",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value, params={"file_type": "folder"}
                ),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("save_result", types="Dict")],
    )
    def save_custom_data(
        data_key: str,
        value: Any,
        namespace: str = "default",
        store_dir: str = "",
    ) -> dict[str, Any]:
        """Persist a custom key-value entry in an app-scoped JSON store."""
        clean_key = data_key.strip()
        if not clean_key:
            raise ValueError("data_key must not be empty")
        store_file = _resolve_store_file(namespace=namespace, store_dir=store_dir)
        data: dict[str, Any] = {}
        if store_file.is_file():
            try:
                loaded = json.loads(store_file.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    data = loaded
            except json.JSONDecodeError:
                data = {}
        data[clean_key] = value
        tmp_file = store_file.with_suffix(".json.tmp")
        tmp_file.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp_file.replace(store_file)
        return {
            "ok": True,
            "namespace": _sanitize_namespace(namespace),
            "key": clean_key,
            "store_path": str(store_file),
        }

    @staticmethod
    @atomicMg.atomic(
        "AppOps",
        inputList=[
            atomicMg.param("data_key", types="Str", required=False),
            atomicMg.param("default", types="Any", required=False),
            atomicMg.param("namespace", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param(
                "store_dir",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value, params={"file_type": "folder"}
                ),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("custom_data", types="Any")],
    )
    def read_custom_data(
        data_key: str = "",
        default: Any = None,
        namespace: str = "default",
        store_dir: str = "",
    ) -> Any:
        """Read a persisted custom key-value entry (or full namespace dict when ``data_key`` is empty)."""
        store_file = _resolve_store_file(namespace=namespace, store_dir=store_dir)
        if not store_file.is_file():
            return default if data_key.strip() else {}
        try:
            loaded = json.loads(store_file.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            loaded = {}
        if not isinstance(loaded, dict):
            loaded = {}
        if data_key.strip():
            return loaded.get(data_key.strip(), default)
        return loaded

    @staticmethod
    @atomicMg.atomic(
        "AppOps",
        inputList=[
            atomicMg.param("resource_name", types="Str"),
            atomicMg.param(
                "resource_dir",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value, params={"file_type": "folder"}
                ),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("resource_path", types="Str")],
    )
    def get_resource_path(resource_name: str, resource_dir: str = "") -> str:
        """Resolve an app bundled resource file to its verified local absolute path."""
        name = resource_name.strip()
        if not name:
            raise ValueError("resource_name must not be empty")
        root = _resolve_resource_root(resource_dir)
        candidate = (root / name).resolve()
        try:
            candidate.relative_to(root)
        except ValueError as exc:
            raise ValueError(f"Resource path escapes resource directory: {resource_name}") from exc
        if not candidate.exists():
            raise FileNotFoundError(f"Resource file not found: {candidate}")
        return str(candidate)

    @staticmethod
    @atomicMg.atomic(
        "AppOps",
        inputList=[
            atomicMg.param("resource_name", types="Str"),
            atomicMg.param(
                "mode",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SELECT.value),
                options=[
                    AtomicOption(label="文本 (text)", value="text"),
                    AtomicOption(label="JSON (json)", value="json"),
                    AtomicOption(label="Base64 (base64)", value="base64"),
                ],
            ),
            atomicMg.param("encoding", types="Str", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param(
                "resource_dir",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value, params={"file_type": "folder"}
                ),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("resource_content", types="Any")],
    )
    def read_resource_file(
        resource_name: str,
        mode: str = "text",
        encoding: str = "utf-8",
        resource_dir: str = "",
    ) -> Any:
        """Read an app bundled resource file as ``text``, ``json``, or ``base64``."""
        resolved = Path(AppOps.get_resource_path(resource_name=resource_name, resource_dir=resource_dir))
        if not resolved.is_file():
            raise FileNotFoundError(f"Resource is not a file: {resolved}")
        read_mode = (mode or "text").strip().lower()
        if read_mode == "text":
            return resolved.read_text(encoding=encoding or "utf-8")
        if read_mode == "json":
            return json.loads(resolved.read_text(encoding=encoding or "utf-8"))
        if read_mode == "base64":
            return base64.b64encode(resolved.read_bytes()).decode("ascii")
        raise ValueError(f"Unsupported mode: {mode}. Use 'text', 'json', or 'base64'.")

    @staticmethod
    @atomicMg.atomic(
        "AppOps",
        inputList=[
            atomicMg.param("resource_name", types="Str"),
            atomicMg.param(
                "target_path",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value, params={"file_type": "file"}
                ),
            ),
            atomicMg.param(
                "overwrite",
                types="Bool",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SWITCH.value),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "resource_dir",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value, params={"file_type": "folder"}
                ),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("copied_path", types="Str")],
    )
    def copy_resource_file(
        resource_name: str,
        target_path: str,
        overwrite: bool = True,
        resource_dir: str = "",
    ) -> str:
        """Copy an app bundled resource file to ``target_path`` (file or directory)."""
        src = Path(AppOps.get_resource_path(resource_name=resource_name, resource_dir=resource_dir))
        dst = Path(target_path).expanduser()
        if dst.exists() and dst.is_dir():
            dst = dst / src.name
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists() and not overwrite:
            raise FileExistsError(f"Target file already exists: {dst}")
        shutil.copy2(src, dst)
        return str(dst.resolve())

    @staticmethod
    @atomicMg.atomic(
        "AppOps",
        inputList=[
            atomicMg.param("resource_name", types="Str"),
            atomicMg.param(
                "resource_dir",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value, params={"file_type": "folder"}
                ),
                level=AtomicLevel.ADVANCED.value,
            ),
        ],
        outputList=[atomicMg.param("clipboard_result", types="Dict")],
    )
    def copy_resource_to_clipboard(
        resource_name: str,
        resource_dir: str = "",
        _clipboard_fn: Callable[[str], None] | None = None,
    ) -> dict[str, Any]:
        """Copy an app bundled resource file reference to the OS clipboard."""
        resolved = AppOps.get_resource_path(resource_name=resource_name, resource_dir=resource_dir)
        if _clipboard_fn is not None:
            _clipboard_fn(resolved)
            return {"ok": True, "resource_path": resolved, "backend": "custom"}

        sys_name = platform.system()
        if sys_name == "Darwin":
            escaped = resolved.replace("\\", "\\\\").replace('"', '\\"')
            script = f'set the clipboard to (POSIX file "{escaped}")'
            proc = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, check=False)
            return {
                "ok": proc.returncode == 0,
                "resource_path": resolved,
                "backend": "osascript",
                "stderr": proc.stderr.strip(),
            }
        if sys_name == "Windows":
            escaped = resolved.replace("'", "''")
            cmd = f"Set-Clipboard -Path '{escaped}'"
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-Command", cmd],
                capture_output=True,
                text=True,
                check=False,
            )
            return {
                "ok": proc.returncode == 0,
                "resource_path": resolved,
                "backend": "powershell",
                "stderr": proc.stderr.strip(),
            }
        return {
            "ok": False,
            "resource_path": resolved,
            "backend": sys_name.lower(),
            "stderr": "File clipboard copy requires macOS or Windows desktop session.",
        }
