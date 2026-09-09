"""Strict operational gates consume checked dedicated telemetry, never stdout.

Queue identity is the existing runId/turnNo pair; retry starts remain distinct
latency samples. No attempt number or heap/provider ownership is inferred.
"""

from __future__ import annotations

import math

from scripts.capacity.measure import distribution
from scripts.capacity.telemetry import MONOTONIC_FIELD


def _number(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def assess_operations(telemetry, roles, profile, *, assessment_keys, require_provider_activity):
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
    provider_roles = [role for role in roles if role == "chat" or role.startswith("worker")]
    if "chat" not in provider_roles or not any(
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
        limit = profile["generation_slots" if role == "chat" else "worker_slots"]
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
        "assessment_queue_passed": not errors
        and (not applicable or bool(queue) and queue_report["p95_ms"] <= 2000),
    }
