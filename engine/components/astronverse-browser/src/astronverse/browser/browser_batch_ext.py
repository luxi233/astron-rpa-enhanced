"""Unified dual-backend (plugin vs builtin) declarative browser batch automation extension.

Enforces explicit backend selection (``plugin`` = user Chrome/Edge with existing cookies/profile,
``builtin`` = AstronRPA isolated Chromium partition) and strictly forbids silent cross-backend
fallback so session cookies and isolation boundaries are never mixed unexpectedly.
"""

from __future__ import annotations

import json
import time
from typing import Any, Callable

from astronverse.actionlib import AtomicLevel
from astronverse.actionlib.atomic import atomicMg

SUPPORTED_BACKENDS = frozenset({"plugin", "builtin"})
SUPPORTED_BATCH_ACTIONS = frozenset(
    {
        "navigate",
        "wait",
        "click",
        "fill",
        "select",
        "extract_text",
        "assert_contains",
        "screenshot",
    }
)


class UnifiedBrowserBatchExt:
    """Declarative multi-step browser batch validation and execution."""

    @staticmethod
    @atomicMg.atomic(
        "UnifiedBrowserBatchExt",
        inputList=[
            atomicMg.param("backend", types="Str"),
            atomicMg.param("steps", types="Any"),
        ],
        outputList=[atomicMg.param("validation_report", types="Dict")],
    )
    def validate_browser_batch_plan(backend: str, steps: list[dict[str, Any]] | str) -> dict[str, Any]:
        """Validate a declarative browser batch plan and backend isolation policy."""
        norm_backend = (backend or "").strip().lower()
        errors: list[str] = []
        if norm_backend not in SUPPORTED_BACKENDS:
            errors.append(f"Unsupported backend '{backend}'; expected one of {sorted(SUPPORTED_BACKENDS)}")

        parsed_steps = json.loads(steps) if isinstance(steps, str) else steps
        if not isinstance(parsed_steps, list) or not parsed_steps:
            errors.append("steps must be a non-empty list of step objects")
            parsed_steps = []

        for idx, step in enumerate(parsed_steps):
            if not isinstance(step, dict):
                errors.append(f"step[{idx}] must be a dict")
                continue
            action = str(step.get("action") or "").strip().lower()
            if action not in SUPPORTED_BATCH_ACTIONS:
                errors.append(f"step[{idx}] unsupported action '{action}'")
            if action == "navigate" and not step.get("url"):
                errors.append(f"step[{idx}] navigate requires 'url'")
            if action in ("click", "fill", "select", "extract_text") and not step.get("selector"):
                errors.append(f"step[{idx}] {action} requires 'selector'")
            if action == "fill" and "value" not in step:
                errors.append(f"step[{idx}] fill requires 'value'")
            if action == "assert_contains" and not step.get("expected"):
                errors.append(f"step[{idx}] assert_contains requires 'expected'")

        return {
            "valid": len(errors) == 0,
            "backend": norm_backend,
            "silent_fallback_allowed": False,
            "step_count": len(parsed_steps),
            "errors": errors,
        }

    @staticmethod
    @atomicMg.atomic(
        "UnifiedBrowserBatchExt",
        inputList=[
            atomicMg.param("backend", types="Str"),
            atomicMg.param("steps", types="Any"),
            atomicMg.param("stop_on_error", types="Bool", required=False, level=AtomicLevel.NORMAL),
        ],
        outputList=[atomicMg.param("batch_result", types="Dict")],
    )
    def execute_browser_batch(
        backend: str,
        steps: list[dict[str, Any]] | str,
        stop_on_error: bool = True,
        driver: Callable[[str, dict[str, Any]], Any] | None = None,
    ) -> dict[str, Any]:
        """Execute a validated batch of browser actions against the explicitly selected backend.

        Never silently switches from ``plugin`` to ``builtin`` or vice versa on failure.
        """
        validation = UnifiedBrowserBatchExt.validate_browser_batch_plan(backend=backend, steps=steps)
        if not validation["valid"]:
            raise ValueError(f"Invalid browser batch plan: {validation['errors']}")

        norm_backend = validation["backend"]
        parsed_steps = json.loads(steps) if isinstance(steps, str) else list(steps)

        if driver is None:
            raise RuntimeError(
                f"Requested browser backend '{norm_backend}' driver is not attached; "
                f"silent fallback to another backend is disabled to protect cookie/session isolation."
            )

        step_results: list[dict[str, Any]] = []
        extracted: dict[str, Any] = {}
        failed_index: int | None = None
        started = time.monotonic()

        for idx, step in enumerate(parsed_steps):
            t0 = time.monotonic()
            action = str(step["action"]).lower()
            try:
                if action == "wait":
                    ms = max(0, min(int(step.get("ms", 200)), 30000))
                    time.sleep(ms / 1000.0)
                    res: Any = {"waited_ms": ms}
                else:
                    res = driver(norm_backend, step)
                    if action == "extract_text":
                        save_as = str(step.get("save_as") or f"step_{idx}")
                        extracted[save_as] = res
                    elif action == "assert_contains":
                        expected = str(step.get("expected") or "")
                        if expected not in str(res or ""):
                            raise AssertionError(f"Expected substring '{expected}' not found in page content")
                step_results.append(
                    {
                        "index": idx,
                        "action": action,
                        "ok": True,
                        "elapsed_ms": round((time.monotonic() - t0) * 1000, 2),
                        "result": res,
                    }
                )
            except Exception as exc:
                failed_index = idx
                step_results.append(
                    {
                        "index": idx,
                        "action": action,
                        "ok": False,
                        "elapsed_ms": round((time.monotonic() - t0) * 1000, 2),
                        "error": str(exc),
                    }
                )
                if stop_on_error:
                    break

        return {
            "ok": failed_index is None,
            "backend": norm_backend,
            "silent_fallback_used": False,
            "total_steps": len(parsed_steps),
            "executed_steps": len(step_results),
            "failed_index": failed_index,
            "total_elapsed_ms": round((time.monotonic() - started) * 1000, 2),
            "extracted": extracted,
            "steps": step_results,
        }
