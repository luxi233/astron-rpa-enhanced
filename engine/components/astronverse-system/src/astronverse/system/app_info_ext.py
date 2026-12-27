"""Application & account runtime metadata atomics (AppInfoExt)."""

from __future__ import annotations

import getpass
import os
import uuid
from typing import Any

from astronverse.actionlib.atomic import atomicMg


def _resolve_runtime_field(
    context: dict[str, Any] | None,
    ctx_keys: tuple[str, ...],
    env_keys: tuple[str, ...],
    default: str = "",
) -> str:
    if isinstance(context, dict):
        for k in ctx_keys:
            val = context.get(k)
            if val is not None and str(val).strip():
                return str(val).strip()
    for ek in env_keys:
        val = os.environ.get(ek)
        if val is not None and val.strip():
            return val.strip()
    return default


class AppInfoExt:
    """Retrieve current RPA flow, account, and application identity metadata."""

    @staticmethod
    @atomicMg.atomic(
        "AppInfoExt",
        inputList=[atomicMg.param("context", types="Dict", required=False)],
        outputList=[atomicMg.param("flow_name", types="Str")],
    )
    def get_current_flow_name(context: dict[str, Any] | None = None) -> str:
        """Return the name of the currently executing RPA flow."""
        return _resolve_runtime_field(
            context,
            ctx_keys=("flow_name", "process_name", "flowName"),
            env_keys=("ASTRON_FLOW_NAME", "RPA_FLOW_NAME"),
            default="main",
        )

    @staticmethod
    @atomicMg.atomic(
        "AppInfoExt",
        inputList=[atomicMg.param("context", types="Dict", required=False)],
        outputList=[atomicMg.param("account_name", types="Str")],
    )
    def get_current_account_name(context: dict[str, Any] | None = None) -> str:
        """Return the active RPA account / user name."""
        fallback = ""
        try:
            fallback = getpass.getuser()
        except Exception:
            fallback = "unknown"
        return _resolve_runtime_field(
            context,
            ctx_keys=("account_name", "username", "accountName"),
            env_keys=("ASTRON_ACCOUNT_NAME", "RPA_ACCOUNT_NAME"),
            default=fallback,
        )

    @staticmethod
    @atomicMg.atomic(
        "AppInfoExt",
        inputList=[atomicMg.param("context", types="Dict", required=False)],
        outputList=[atomicMg.param("app_name", types="Str")],
    )
    def get_current_app_name(context: dict[str, Any] | None = None) -> str:
        """Return the name of the current RPA application / robot project."""
        return _resolve_runtime_field(
            context,
            ctx_keys=("app_name", "robot_name", "appName"),
            env_keys=("ASTRON_APP_NAME", "RPA_APP_NAME"),
            default="astron-rpa-app",
        )

    @staticmethod
    @atomicMg.atomic(
        "AppInfoExt",
        inputList=[atomicMg.param("context", types="Dict", required=False)],
        outputList=[atomicMg.param("app_uuid", types="Str")],
    )
    def get_current_app_uuid(context: dict[str, Any] | None = None) -> str:
        """Return the UUID of the current RPA application."""
        val = _resolve_runtime_field(
            context,
            ctx_keys=("app_uuid", "robot_id", "appId", "uuid"),
            env_keys=("ASTRON_APP_UUID", "RPA_APP_UUID", "ASTRON_ROBOT_ID"),
            default="",
        )
        if val:
            return val
        app_name = AppInfoExt.get_current_app_name(context=context)
        return str(uuid.uuid5(uuid.NAMESPACE_DNS, f"astron-rpa:{app_name}"))
