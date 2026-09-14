"""Strict operational gates consume checked dedicated telemetry, never stdout.

Queue identity is the existing runId/turnNo pair; retry starts remain distinct
latency samples. No attempt number or heap/provider ownership is inferred.
"""

from __future__ import annotations

import math
from collections import Counter

from scripts.capacity.measure import distribution
from scripts.capacity.telemetry import MONOTONIC_FIELD

_LIFECYCLE_PURPOSES = {"session", "end", "check"}
_CAPACITY_OUTCOMES = {"completed", "rejected", "cancelled", "error"}
_LIFECYCLE_ATTEMPT_OUTCOMES = {
    "succeeded",
    "not_exhausted",
    "retry",
    "deferred",
    "lease_lost",
    "timeout",
    "cancelled",
    "error",
}
_STREAM_PHASES = {"preparation", "binding", "stream"}
_STREAM_OUTCOMES = {"promoted", "released", "rejected"}
_REQUIRED_API_CAPACITY_SOURCES = {
    "stream_capacity",
    "rest_lanes.finalization",
    "lifecycle_execution.budget",
    "lifecycle_completion",
    "lifecycle_observers",
}


def _number(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def _integer(value):
    return type(value) is int and value >= 0


def _require_gauges(errors, source, payload, fields):
    if not isinstance(payload, dict):
        errors.append({"code": "API_LIFECYCLE_SOURCE_MISSING", "source": source})
        return False
    ok = True
    for field in fields:
        if not _integer(payload.get(field)):
            errors.append(
                {"code": "API_LIFECYCLE_GAUGE_INVALID", "source": source, "field": field}
            )
            ok = False
    return ok


def _event_items(errors, source, payload, *, field="events"):
    block = payload.get(field) if isinstance(payload, dict) else None
    if (
        not isinstance(block, dict)
        or block.get("available") is not True
        or not isinstance(block.get("items"), list)
        or not _integer(block.get("retained"))
        or block["retained"] < len(block["items"])
    ):
        errors.append({"code": "API_LIFECYCLE_EVENTS_MISSING", "source": source})
        return []
    capacity = block.get("capacity")
    if capacity is not None and (type(capacity) is not int or capacity < 1):
        errors.append({"code": "API_LIFECYCLE_EVENTS_MISSING", "source": source})
        return []
    if block.get("possibly_truncated") is True:
        errors.append({"code": "API_LIFECYCLE_EVENTS_TRUNCATED", "source": source})
    elif block.get("possibly_truncated") is not False:
        errors.append({"code": "API_LIFECYCLE_EVENTS_MISSING", "source": source})
    return block["items"]


def _purpose(event, *, required):
    value = event.get("purpose")
    if value is None and not required:
        return None
    if value in _LIFECYCLE_PURPOSES:
        return value
    return False


def _event_key(purpose, outcome):
    return f"{purpose or 'none'}.{outcome}"


def _validate_capacity_event(errors, source, event, *, purpose_required):
    if not isinstance(event, dict):
        errors.append({"code": "API_LIFECYCLE_EVENT_INVALID", "source": source})
        return None
    purpose = _purpose(event, required=purpose_required)
    if (
        purpose is False
        or event.get("outcome") not in _CAPACITY_OUTCOMES
        or not _integer(event.get("active"))
        or not _integer(event.get("waiting"))
        or not _number(event.get("wait_ms"))
    ):
        errors.append({"code": "API_LIFECYCLE_EVENT_INVALID", "source": source})
        return None
    return _event_key(purpose, event["outcome"])


def _validate_execution_event(errors, source, event):
    if not isinstance(event, dict):
        errors.append({"code": "API_LIFECYCLE_EVENT_INVALID", "source": source})
        return None
    purpose = _purpose(event, required=True)
    if (
        purpose is False
        or event.get("outcome") not in _LIFECYCLE_ATTEMPT_OUTCOMES
        or not _integer(event.get("active"))
        or not _integer(event.get("waiting"))
        or not _number(event.get("due_age_ms"))
        or not _number(event.get("claim_wait_ms"))
        or not _number(event.get("execution_ms"))
    ):
        errors.append({"code": "API_LIFECYCLE_EVENT_INVALID", "source": source})
        return None
    return _event_key(purpose, event["outcome"])


def _validate_completion_event(errors, source, event):
    if not isinstance(event, dict):
        errors.append({"code": "API_LIFECYCLE_EVENT_INVALID", "source": source})
        return None
    purpose = _purpose(event, required=True)
    if (
        purpose is False
        or event.get("outcome") not in _LIFECYCLE_ATTEMPT_OUTCOMES
        or not _integer(event.get("active"))
        or not _integer(event.get("waiting"))
        or not _number(event.get("acquire_wait_ms"))
        or not _number(event.get("claim_ms"))
        or not _number(event.get("execution_ms"))
    ):
        errors.append({"code": "API_LIFECYCLE_EVENT_INVALID", "source": source})
        return None
    return _event_key(purpose, event["outcome"])


def _validate_observer_event(errors, source, event):
    return _validate_capacity_event(errors, source, event, purpose_required=True)


def _validate_stream_event(errors, source, event):
    if not isinstance(event, dict):
        errors.append({"code": "API_LIFECYCLE_EVENT_INVALID", "source": source})
        return None
    if (
        event.get("phase") not in _STREAM_PHASES
        or event.get("outcome") not in _STREAM_OUTCOMES
        or not _integer(event.get("request_owners"))
        or not _integer(event.get("binding_waiters"))
        or not _integer(event.get("active_streams"))
        or not _number(event.get("duration_ms"))
    ):
        errors.append({"code": "API_LIFECYCLE_EVENT_INVALID", "source": source})
        return None
    return f"{event['phase']}.{event['outcome']}"


def _validate_streamed_api_capacity_event(errors, event):
    if not isinstance(event, dict) or event.get("event") != "api.capacity.event":
        return None
    source = event.get("source")
    if not isinstance(source, str):
        errors.append({"code": "API_LIFECYCLE_EVENT_INVALID", "source": "unknown"})
        return None
    if source == "stream_capacity":
        key = _validate_stream_event(errors, source, event)
    elif source == "lifecycle_completion":
        key = _validate_completion_event(errors, source, event)
    elif source in {"lifecycle_execution", "lifecycle_execution.budget", "lifecycle_observers"}:
        if source == "lifecycle_execution":
            key = _validate_execution_event(errors, source, event)
        elif source == "lifecycle_execution.budget":
            key = _validate_capacity_event(errors, source, event, purpose_required=False)
        else:
            key = _validate_observer_event(errors, source, event)
    elif source.startswith("rest_lanes."):
        key = _validate_capacity_event(
            errors,
            source,
            event,
            purpose_required=source == "rest_lanes.finalization",
        )
    else:
        return None
    if key is None:
        return source, None
    return source, key


def _assess_api_lifecycle_capacity(api_health, api_evidence, *, control_only=False,
                                   http_only=False):
    errors = []
    counts: dict[str, Counter] = {}
    if api_health is None:
        return {
            "applicable": False,
            "ok": True,
            "errors": [],
            "event_counts": {},
            "terminal_zero_gauges": None,
        }
    if not isinstance(api_health, dict):
        return {
            "applicable": True,
            "ok": False,
            "errors": [{"code": "API_LIFECYCLE_SOURCE_MISSING", "source": "api_health"}],
            "event_counts": {},
            "terminal_zero_gauges": False,
        }

    if (
        not isinstance(api_evidence, dict)
        or api_evidence.get("ok") is not True
        or api_evidence.get("errors") != []
        or not isinstance(api_evidence.get("events"), list)
    ):
        errors.append({"code": "API_LIFECYCLE_TELEMETRY_INCOMPLETE", "role": "api"})
        api_events = []
    else:
        api_events = api_evidence["events"]

    gauges = []
    terminal_gauge_fields = {
        "provider": ("active", "waiting"),
        "stream_capacity": ("active", "active_streams", "request_owners", "binding_waiters"),
        "lifecycle_execution": ("active", "waiting"),
        "lifecycle_observers": ("active", "observed_runs"),
    }
    for source, fields in {
        "provider": ("active", "waiting"),
        "stream_capacity": (
            "active",
            "active_streams",
            "request_owners",
            "binding_waiters",
            "limit",
        ),
        "lifecycle_execution": ("active", "waiting", "limit"),
        "lifecycle_observers": ("active", "observed_runs", "workers"),
    }.items():
        payload = api_health.get(source)
        if source == "stream_capacity" and control_only:
            if payload is not None:
                errors.append({"code": "CONTROL_STREAM_CAPACITY_UNEXPECTED"})
            continue
        if _require_gauges(errors, source, payload, fields):
            gauges.extend(payload[field] for field in terminal_gauge_fields[source])

    rest_lanes = api_health.get("rest_lanes")
    if not isinstance(rest_lanes, dict) or not rest_lanes:
        errors.append({"code": "API_LIFECYCLE_SOURCE_MISSING", "source": "rest_lanes"})
    else:
        for name, lane in rest_lanes.items():
            source = f"rest_lanes.{name}"
            if not isinstance(name, str) or not name:
                errors.append({"code": "API_LIFECYCLE_SOURCE_MISSING", "source": "rest_lanes"})
                continue
            if _require_gauges(errors, source, lane, ("active", "waiting", "limit")):
                gauges.extend([lane["active"], lane["waiting"]])

    observed_sources = set()
    for event in api_events:
        parsed = _validate_streamed_api_capacity_event(errors, event)
        if parsed is None:
            continue
        source, key = parsed
        observed_sources.add(source)
        if key is not None:
            counts.setdefault(source, Counter())[key] += 1
    optional_sources = {"stream_capacity"} if control_only else set()
    required_sources = ({"stream_capacity", "lifecycle_observers"} if http_only else
                        _REQUIRED_API_CAPACITY_SOURCES - optional_sources)
    # A build without the control execution lane publishes no budget events for
    # it, by design. The health snapshot says so explicitly, and only then is
    # that source not owed; a build that has the lane must still produce them.
    execution = api_health.get("lifecycle_execution")
    if isinstance(execution, dict) and execution.get("control_lane") == "absent":
        required_sources = required_sources - {"lifecycle_execution.budget"}
    for source in sorted(required_sources - observed_sources):
        errors.append({"code": "API_LIFECYCLE_TELEMETRY_SOURCE_MISSING", "source": source})

    if gauges and any(value != 0 for value in gauges):
        errors.append({"code": "API_TERMINAL_GAUGES_NOT_DRAINED"})
    return {
        "applicable": True,
        "ok": not errors,
        "errors": errors,
        "event_counts": {source: dict(counter) for source, counter in sorted(counts.items())},
        "terminal_zero_gauges": bool(gauges) and all(value == 0 for value in gauges),
        "policy": (
            "API health supplies terminal gauges; checked TelemetrySink rows supply full "
            "workload event counts so bounded product rings are diagnostic only"
        ),
    }


def assess_operations(
    telemetry,
    roles,
    profile,
    *,
    assessment_keys,
    require_provider_activity,
    api_health=None,
    api_health_by_process=None,
):
    errors, peaks, starts, queue, observed = [], {}, {}, [], set()
    expected = set()
    if not isinstance(assessment_keys, list):
        errors.append({"code": "ASSESSMENT_DATABASE_INVENTORY_MISSING"})
    else:
        for row in assessment_keys:
            if (
                not isinstance(row, dict)
                or not isinstance(row.get("run_id"), str)
                or not row["run_id"]
                or type(row.get("turn_no")) is not int
                or row["turn_no"] < 1
            ):
                errors.append({"code": "ASSESSMENT_DATABASE_IDENTITY_INVALID"})
            else:
                expected.add((row["run_id"], row["turn_no"]))
    provider_roles = [role for role in roles if role ==
        "chat" or role.startswith(("chat-", "worker"))]
    if not any(role == "chat" or role.startswith("chat-") for role in provider_roles) or not any(
        role.startswith("worker") for role in provider_roles
    ):
        errors.append({"code": "PROVIDER_PROCESS_INVENTORY_MISSING"})
    for role in provider_roles:
        evidence = telemetry.get(role)
        if (
            not isinstance(evidence, dict)
            or evidence.get("ok") is not True
            or evidence.get("errors") != []
            or not isinstance(evidence.get("events"), list)
        ):
            errors.append({"code": "OPERATIONAL_TELEMETRY_INCOMPLETE", "role": role})
            continue
        limit = (profile["generation_slots"] // profile.get("chat_replicas", 1)
                 if role == "chat" or role.startswith("chat-") else profile["worker_slots"])
        starts[role] = 0
        role_peaks = []
        for event in evidence["events"]:
            name = event.get("event")
            if name in {"provider.call_started", "provider.call_finished"}:
                count = event.get("inFlight")
                valid = (
                    type(count) is int
                    and count >= (1 if name.endswith("started") else 0)
                    and _number(event.get(MONOTONIC_FIELD))
                    and _number(event.get("providerStartedAtMonotonicMs"))
                )
                if name.endswith("finished"):
                    valid = valid and _number(event.get("providerCompletedAtMonotonicMs"))
                    valid = (
                        valid
                        and event["providerCompletedAtMonotonicMs"]
                        >= event["providerStartedAtMonotonicMs"]
                    )
                if not valid:
                    errors.append({"code": "PROVIDER_EVENT_INVALID", "role": role})
                    continue
                if count > limit:
                    errors.append({"code": "PROVIDER_BOUND_EXCEEDED", "role": role})
                role_peaks.append(count)
                if name.endswith("started"):
                    starts[role] += 1
            elif name == "assessment.started":
                if (
                    not role.startswith("worker")
                    or event.get("role") != "assessment"
                    or not isinstance(event.get("runId"), str)
                    or not event["runId"]
                    or type(event.get("turnNo")) is not int
                    or event["turnNo"] < 1
                    or not _number(event.get("jobAgeMs"))
                    or not _number(event.get(MONOTONIC_FIELD))
                ):
                    errors.append({"code": "ASSESSMENT_QUEUE_EVENT_INVALID", "role": role})
                    continue
                queue.append(event["jobAgeMs"] / 1000)
                observed.add((event["runId"], event["turnNo"]))
        # Missing coverage has no fabricated zero peak.
        peaks[role] = max(role_peaks) if role_peaks else None
        if require_provider_activity and not starts[role]:
            errors.append({"code": "PROVIDER_ACTIVITY_MISSING", "role": role})
    missing, unexpected = sorted(expected - observed), sorted(observed - expected)
    if missing:
        errors.append({"code": "ASSESSMENT_QUEUE_COVERAGE_MISSING", "count": len(missing)})
    if unexpected:
        errors.append({"code": "ASSESSMENT_QUEUE_IDENTITY_UNEXPECTED", "count": len(unexpected)})
    queue_report = distribution(queue)
    applicable = bool(expected or observed)
    api_roles = [role for role in roles if role == "api" or role.startswith("api-")]
    api_errors = [
        error for role in api_roles for error in telemetry.get(role, {}).get("errors", [])
    ]
    api_events = [
        event for role in api_roles for event in (telemetry.get(role, {}).get("events") or [])
    ]
    api_evidence = {"ok": all(telemetry.get(role, {}).get("ok") is True for role in api_roles),
                    "errors": api_errors, "events": api_events}
    api_lifecycle = _assess_api_lifecycle_capacity(api_health, api_evidence)
    if api_health_by_process is not None:
        if set(api_health_by_process) != set(api_roles) - {"api-control"}:
            errors.append({"code": "API_HEALTH_INVENTORY_DIFFERS"})
        for role in api_roles:
            if role == "api-control":
                # Control health is checked through its protected role-native
                # snapshot; its event sources must still be independently present.
                control_errors = []
                control_evidence = telemetry.get(role, {})
                if (control_evidence.get("ok") is not True or control_evidence.get("errors") != []
                    or not isinstance(control_evidence.get("events"), list)):
                    control_errors.append({"code": "API_LIFECYCLE_TELEMETRY_INCOMPLETE"})
                control_observed = set()
                events = control_evidence.get("events")
                for event in (events if isinstance(events, list) else []):
                    parsed = _validate_streamed_api_capacity_event(control_errors, event)
                    if parsed is not None:
                        control_observed.add(parsed[0])
                required = {"lifecycle_completion", "lifecycle_execution.budget",
                            "rest_lanes.finalization"}
                for source in sorted(required - control_observed):
                    control_errors.append(
                        {"code": "API_LIFECYCLE_TELEMETRY_SOURCE_MISSING", "source": source})
                errors.extend({**error, "role": role} for error in control_errors)
                continue
            individual = _assess_api_lifecycle_capacity(
                api_health_by_process.get(role, {}), telemetry.get(role),
                http_only=role.startswith("api-http-"),
            )
            errors.extend({**error, "role": role} for error in individual["errors"])
    if api_lifecycle["applicable"] and not api_lifecycle["ok"]:
        errors.extend(api_lifecycle["errors"])
    return {
        "ok": not errors,
        "errors": errors,
        "provider_peak_by_process": peaks,
        "provider_starts_by_process": starts,
        "provider_bounds_respected": not any(
            error["code"]
            in {
                "PROVIDER_BOUND_EXCEEDED",
                "PROVIDER_EVENT_INVALID",
                "OPERATIONAL_TELEMETRY_INCOMPLETE",
                "PROVIDER_PROCESS_INVENTORY_MISSING",
            }
            for error in errors
        ),
        "provider_event_coverage": not any(
            error["code"]
            in {
                "PROVIDER_ACTIVITY_MISSING",
                "PROVIDER_EVENT_INVALID",
                "OPERATIONAL_TELEMETRY_INCOMPLETE",
                "PROVIDER_PROCESS_INVENTORY_MISSING",
            }
            for error in errors
        ),
        "assessment_queue": queue_report,
        "assessment_queue_applicable": applicable,
        "assessment_queue_scope": (
            "each worker start; run/turn coverage against durable DONE inventory"
        ),
        "assessment_expected_jobs": len(expected),
        "assessment_observed_jobs": len(observed),
        "assessment_missing_jobs": [{"run_id": r, "turn_no": t} for r, t in missing],
        "api_lifecycle_capacity": api_lifecycle,
        "assessment_queue_passed": not errors
        and (not applicable or bool(queue) and queue_report["p95_ms"] <= 2000),
    }
