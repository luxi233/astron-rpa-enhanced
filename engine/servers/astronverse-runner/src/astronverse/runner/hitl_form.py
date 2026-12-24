"""Human-in-the-Loop (HITL) pending_form suspension and submission protocol.

Allows any running AstronRPA flow to pause in ``pending_form`` state while
exposing a structured JSON Schema for the required inputs. External AI Agents
(via ``astron-cli agent form submit``, REST API, or MCP) inspect the schema,
submit validated values, and seamlessly resume the paused flow.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, Field

_THREAD_LOCAL = threading.local()


class FormCancelledError(RuntimeError):
    """Raised when a pending HITL form is cancelled (e.g. execution stopped)."""


class FormTimeoutError(TimeoutError):
    """Raised when a pending HITL form exceeds its wait timeout."""


class PendingFormSpec(BaseModel):
    """Structured schema describing an active HITL form awaited by a running flow."""

    form_id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12])
    title: str
    description: str = ""
    json_schema: dict[str, Any] = Field(default_factory=dict)
    created_at: float = Field(default_factory=time.time)


def validate_form_submission(spec: PendingFormSpec, payload: dict[str, Any]) -> dict[str, Any]:
    """Validate submitted JSON data against the pending form's required fields and basic types."""
    if not isinstance(payload, dict):
        raise ValueError("Form submission payload must be a JSON object.")
    schema = spec.json_schema or {}
    required = list(schema.get("required") or [])
    properties = dict(schema.get("properties") or {})

    missing = [key for key in required if key not in payload or payload[key] is None or payload[key] == ""]
    if missing:
        raise ValueError(f"Missing required form field(s): {', '.join(missing)}")

    type_checks: dict[str, tuple[type, ...]] = {
        "string": (str,),
        "integer": (int,),
        "number": (int, float),
        "boolean": (bool,),
        "array": (list,),
        "object": (dict,),
    }
    for key, val in payload.items():
        if key not in properties or val is None:
            continue
        expected_type = str(properties[key].get("type") or "").lower()
        allowed = type_checks.get(expected_type)
        if allowed is not None:
            if expected_type == "integer" and isinstance(val, bool):
                raise ValueError(f"Field '{key}' must be an integer, not boolean.")
            if expected_type == "number" and isinstance(val, bool):
                raise ValueError(f"Field '{key}' must be a number, not boolean.")
            if not isinstance(val, allowed):
                raise ValueError(f"Field '{key}' expected type '{expected_type}', got '{type(val).__name__}'.")
    return dict(payload)


class HitlFormChannel:
    """Thread-safe suspension channel bridging a running flow thread and external form submitters."""

    def __init__(
        self,
        on_pending: Callable[[PendingFormSpec], None] | None = None,
        on_resolved: Callable[[], None] | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self._event = threading.Event()
        self._pending: PendingFormSpec | None = None
        self._submitted: dict[str, Any] | None = None
        self._cancelled_reason: str | None = None
        self._on_pending = on_pending
        self._on_resolved = on_resolved

    @property
    def pending_spec(self) -> PendingFormSpec | None:
        with self._lock:
            return self._pending

    def request(
        self,
        title: str,
        fields: dict[str, dict[str, Any]],
        required: list[str] | None = None,
        description: str = "",
        timeout_seconds: float | None = 300.0,
    ) -> dict[str, Any]:
        """Suspend the calling flow thread until an external caller submits or cancels the form."""
        spec = PendingFormSpec(
            title=title,
            description=description,
            json_schema={
                "type": "object",
                "properties": dict(fields),
                "required": list(required or []),
            },
        )
        with self._lock:
            if self._cancelled_reason is not None:
                raise FormCancelledError(self._cancelled_reason)
            self._pending = spec
            self._submitted = None
            self._event.clear()

        if self._on_pending is not None:
            self._on_pending(spec)

        signaled = self._event.wait(timeout=timeout_seconds)
        with self._lock:
            self._pending = None
            cancelled = self._cancelled_reason
            submitted = self._submitted
            self._submitted = None

        if self._on_resolved is not None:
            self._on_resolved()

        if cancelled is not None:
            raise FormCancelledError(cancelled)
        if not signaled or submitted is None:
            raise FormTimeoutError(f"Timed out waiting for HITL form '{title}'.")
        return submitted

    def submit(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Validate and deliver form values, waking up the paused flow thread."""
        with self._lock:
            if self._pending is None:
                raise RuntimeError("Execution is not currently awaiting a pending_form submission.")
            validated = validate_form_submission(self._pending, payload)
            self._submitted = validated
            self._event.set()
            return validated

    def cancel(self, reason: str = "Execution stopped while awaiting form input.") -> None:
        with self._lock:
            self._cancelled_reason = reason
            self._event.set()


def set_current_hitl_channel(channel: HitlFormChannel | None) -> None:
    """Bind or clear the active ``HitlFormChannel`` on the current execution thread."""
    _THREAD_LOCAL.channel = channel


def get_current_hitl_channel() -> HitlFormChannel | None:
    return getattr(_THREAD_LOCAL, "channel", None)


def request_human_form(
    title: str,
    fields: dict[str, dict[str, Any]],
    required: list[str] | None = None,
    description: str = "",
    timeout_seconds: float | None = 300.0,
) -> dict[str, Any]:
    """Flow-facing helper to suspend execution and request structured HITL input."""
    channel = get_current_hitl_channel()
    if channel is None:
        raise RuntimeError("request_human_form() can only be called inside an active LocalExecutionManager run.")
    return channel.request(
        title=title,
        fields=fields,
        required=required,
        description=description,
        timeout_seconds=timeout_seconds,
    )
