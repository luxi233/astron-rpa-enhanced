"""Multi-condition evaluator, universal wait, and global human-simulation guardrails.

Covers clean-room parity for:
- Multi-condition ``AND`` / ``OR`` evaluation (IF / Else IF multi-condition)
- One-step file / folder existence condition checks
- Universal fixed or bounded-random wait
- Global human-like operation simulation toggle (start / stop)
"""

from __future__ import annotations

import re
import secrets
import time
from pathlib import Path
from typing import Any

from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta, AtomicLevel, AtomicOption
from astronverse.actionlib.atomic import atomicMg

_HUMAN_SIM_STATE: dict[str, Any] = {
    "enabled": False,
    "min_delay_ms": 120,
    "max_delay_ms": 480,
    "jitter_px": 3,
}


def get_human_simulation_state() -> dict[str, Any]:
    """Return a copy of the current global human-simulation configuration."""
    return dict(_HUMAN_SIM_STATE)


def _eval_single_clause(left: Any, op: str, right: Any = None) -> bool:
    norm_op = op.strip().lower()
    if norm_op in {"==", "eq", "equals"}:
        return left == right
    if norm_op in {"!=", "ne", "not_equals"}:
        return left != right
    if norm_op in {">", "gt"}:
        return float(left) > float(right)
    if norm_op in {">=", "ge"}:
        return float(left) >= float(right)
    if norm_op in {"<", "lt"}:
        return float(left) < float(right)
    if norm_op in {"<=", "le"}:
        return float(left) <= float(right)
    if norm_op in {"in", "contains"}:
        if isinstance(left, (list, tuple, set, dict)):
            return right in left
        return str(right) in str(left)
    if norm_op in {"not_in", "notin", "not_contains"}:
        if isinstance(left, (list, tuple, set, dict)):
            return right not in left
        return str(right) not in str(left)
    if norm_op == "startswith":
        return str(left).startswith(str(right))
    if norm_op == "endswith":
        return str(left).endswith(str(right))
    if norm_op in {"is_empty", "empty"}:
        return left is None or left in ("", [], {})
    if norm_op in {"not_empty", "is_not_empty"}:
        return not (left is None or left in ("", [], {}))
    if norm_op in {"is_true", "true"}:
        return bool(left) is True
    if norm_op in {"is_false", "false"}:
        return bool(left) is False
    if norm_op == "regex":
        return bool(re.search(str(right), str(left)))
    raise ValueError(f"Unsupported condition operator: {op}")


class ConditionOps:
    """Multi-condition logic, file/folder checks, universal wait, and human-simulation atomics."""

    @staticmethod
    @atomicMg.atomic(
        "ConditionOps",
        inputList=[
            atomicMg.param("conditions", types="List"),
            atomicMg.param(
                "logic",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SELECT.value),
                options=[
                    AtomicOption(label="全部满足 (AND)", value="AND"),
                    AtomicOption(label="任一满足 (OR)", value="OR"),
                ],
            ),
        ],
        outputList=[atomicMg.param("result", types="Dict")],
    )
    def eval_multi_condition(
        conditions: list[dict[str, Any]],
        logic: str = "and",
    ) -> dict[str, Any]:
        """Evaluate multiple ``{left, op, right}`` clauses with ``AND`` or ``OR`` logic."""
        if not conditions:
            return {"matched": False, "logic": logic.lower(), "details": []}
        mode = logic.strip().lower()
        if mode not in {"and", "or"}:
            raise ValueError(f"Unsupported logic mode: {logic}. Use 'and' or 'or'.")

        details: list[dict[str, Any]] = []
        for idx, clause in enumerate(conditions):
            ok = _eval_single_clause(clause.get("left"), str(clause.get("op", "==")), clause.get("right"))
            details.append({"index": idx, "op": clause.get("op", "=="), "matched": ok})

        matched = all(d["matched"] for d in details) if mode == "and" else any(d["matched"] for d in details)
        return {"matched": matched, "logic": mode, "details": details}

    @staticmethod
    @atomicMg.atomic(
        "ConditionOps",
        inputList=[
            atomicMg.param(
                "file_path",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value, params={"file_type": "file"}
                ),
            ),
            atomicMg.param(
                "expect_exists", types="Bool", required=False, formType=AtomicFormTypeMeta(AtomicFormType.SWITCH.value)
            ),
        ],
        outputList=[atomicMg.param("matched", types="Bool")],
    )
    def if_file_exists(file_path: str, expect_exists: bool = True) -> bool:
        """One-step file existence condition check."""
        exists = Path(file_path).is_file()
        return exists if expect_exists else (not exists)

    @staticmethod
    @atomicMg.atomic(
        "ConditionOps",
        inputList=[
            atomicMg.param(
                "folder_path",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value, params={"file_type": "folder"}
                ),
            ),
            atomicMg.param(
                "expect_exists", types="Bool", required=False, formType=AtomicFormTypeMeta(AtomicFormType.SWITCH.value)
            ),
        ],
        outputList=[atomicMg.param("matched", types="Bool")],
    )
    def if_folder_exists(folder_path: str, expect_exists: bool = True) -> bool:
        """One-step folder existence condition check."""
        exists = Path(folder_path).is_dir()
        return exists if expect_exists else (not exists)

    @staticmethod
    @atomicMg.atomic(
        "ConditionOps",
        inputList=[
            atomicMg.param("seconds", types="Float"),
            atomicMg.param("max_seconds", types="Float", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("slept_seconds", types="Float")],
    )
    def wait_seconds(seconds: float, max_seconds: float = 0.0) -> float:
        """Sleep for a fixed duration or a bounded random duration between ``seconds`` and ``max_seconds``."""
        low = max(0.0, float(seconds))
        high = max(low, float(max_seconds)) if max_seconds and float(max_seconds) > low else low
        if high > low:
            # Cryptographically unbiased fraction in [0, 1] without using random.*
            frac = secrets.randbelow(10_000) / 10_000.0
            duration = round(low + (high - low) * frac, 4)
        else:
            duration = round(low, 4)
        if duration > 0:
            time.sleep(duration)
        return duration

    @staticmethod
    @atomicMg.atomic(
        "ConditionOps",
        inputList=[
            atomicMg.param("min_delay_ms", types="Int", required=False),
            atomicMg.param("max_delay_ms", types="Int", required=False),
            atomicMg.param("jitter_px", types="Int", required=False),
        ],
        outputList=[atomicMg.param("state", types="Dict")],
    )
    def start_human_simulation(
        min_delay_ms: int = 120,
        max_delay_ms: int = 480,
        jitter_px: int = 3,
    ) -> dict[str, Any]:
        """Enable global human-like operation simulation settings."""
        low = max(0, int(min_delay_ms))
        high = max(low, int(max_delay_ms))
        _HUMAN_SIM_STATE.update(
            {
                "enabled": True,
                "min_delay_ms": low,
                "max_delay_ms": high,
                "jitter_px": max(0, int(jitter_px)),
            }
        )
        return get_human_simulation_state()

    @staticmethod
    @atomicMg.atomic(
        "ConditionOps",
        inputList=[],
        outputList=[atomicMg.param("state", types="Dict")],
    )
    def stop_human_simulation() -> dict[str, Any]:
        """Disable global human-like operation simulation settings."""
        _HUMAN_SIM_STATE["enabled"] = False
        return get_human_simulation_state()
