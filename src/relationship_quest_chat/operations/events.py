"""Small, redacted JSON events emitted through the existing logging path."""

from __future__ import annotations

import json
import logging

SCHEMA_VERSION = "rqc-ops-event-v1"

_ALLOWED_FIELDS = frozenset(
    {
        "action",
        "count",
        "direction",
        "failed",
        "failureKind",
        "inFlight",
        "jobId",
        "latencyMs",
        "method",
        "oldestPendingSeconds",
        "pending",
        "policyRevision",
        "reasonCode",
        "recovered",
        "requestId",
        "role",
        "route",
        "runId",
        "statusClass",
    }
)


def emit_operational_event(logger: logging.Logger, event: str, **fields: object) -> None:
    """Emit one deterministic JSON event after rejecting unbounded field names."""

    unknown = fields.keys() - _ALLOWED_FIELDS
    if unknown:
        names = ", ".join(sorted(unknown))
        raise ValueError(f"unknown operational event field(s): {names}")
    payload = {
        "schemaVersion": SCHEMA_VERSION,
        "event": event,
        **fields,
    }
    logger.info(
        json.dumps(
            payload,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        )
    )


def provider_failure_kind(exc: BaseException) -> str:
    """Classify a provider failure without returning exception messages."""

    current: BaseException | None = exc
    visited: set[int] = set()
    while current is not None and id(current) not in visited:
        visited.add(id(current))
        if isinstance(current, TimeoutError) or "timeout" in type(current).__name__.lower():
            return "timeout"
        status_code = getattr(current, "status_code", None)
        if status_code == 408:
            return "timeout"
        if status_code == 429:
            return "rate_limited"
        if isinstance(status_code, int) and 500 <= status_code < 600:
            return "provider_5xx"
        if isinstance(status_code, int) and 400 <= status_code < 500:
            return "client_4xx"
        current = current.__cause__
    return "unknown"


__all__ = ["emit_operational_event", "provider_failure_kind"]
