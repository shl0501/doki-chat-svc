"""Quiescent final-page evidence, scoped to an exclusively owned local runtime.

The driver stops arrivals and joins all workload/end tasks before observation.
Separate database/HTTP observations are not an atomic distributed snapshot. They
prove an observed idle boundary; later read-only auditing compares exact pages.
In-flight pages deliberately retain only item/ownership/content validation.
"""

from __future__ import annotations

import asyncio
import base64
import json
import math
import time
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlsplit

DB_CHECKS = {
    "api_calls",
    "api_turns",
    "api_finalizations",
    "api_end_intents",
    "api_lifecycle_pending_acks",
    "chat_generation",
    "chat_assessment",
    "chat_credits",
    "chat_projection",
    "chat_lifecycle_incomplete_commands",
    "chat_lifecycle_unacked_completions",
}
OWNER_CHECKS = {
    "fake_active",
    "inline_active",
    "inline_waiting",
    "api_provider_active",
    "api_provider_waiting",
    "api_stream_active",
    "api_rest_active",
    "api_rest_waiting",
}


def _finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def quiet_boundary(boundary):
    if not isinstance(boundary, dict) or boundary.get("errors") != []:
        return False
    checks = boundary.get("checks", {})
    return (
        isinstance(checks, dict)
        and DB_CHECKS | OWNER_CHECKS <= checks.keys()
        and all(type(v) is int and v == 0 for v in checks.values())
        and _finite(boundary.get("observed_at_monotonic"))
    )


def _pending_counts(runtime_path):
    from scripts.capacity.audit import _connection, _rows

    queries = {
        "api": """SELECT
        (SELECT count(*) FROM video_chatting WHERE status<>'ended') AS api_calls,
        (SELECT count(*) FROM chat_stream_turn WHERE status IN ('pending','streaming'))
          AS api_turns,
        (SELECT count(*) FROM chat_run_finalization WHERE state IN ('pending','running'))
          AS api_finalizations,
        (SELECT count(*) FROM call_finalization_intent
          WHERE end_requested_at IS NOT NULL AND completed_at IS NULL) AS api_end_intents,
        (SELECT count(*) FROM chat_run_finalization
          WHERE lifecycle_ack_pending_token IS NOT NULL) AS api_lifecycle_pending_acks""",
        "chat": """SELECT
        (SELECT count(*) FROM runtime.generation_jobs WHERE status NOT IN ('READY','FAILED'))
          AS chat_generation,
        (SELECT count(*) FROM runtime.assessment_jobs WHERE status<>'DONE') AS chat_assessment,
        (SELECT count(*) FROM runtime.assessment_admission_credits WHERE state<>'RELEASED')
          AS chat_credits,
        (SELECT count(*) FROM runtime.assessment_projection_jobs
          WHERE requested_version>processed_version) AS chat_projection,
        (SELECT count(*) FROM runtime.lifecycle_commands
          WHERE acked_at IS NULL AND state IN ('PENDING','WAITING_ASSESSMENT','FAILED'))
          AS chat_lifecycle_incomplete_commands,
        (SELECT count(*) FROM runtime.lifecycle_commands
          WHERE acked_at IS NULL AND state='SUCCEEDED')
          AS chat_lifecycle_unacked_completions""",
    }
    result = {}
    for role, query in queries.items():
        with _connection(runtime_path, role) as conn:
            result.update(_rows(conn, query)[0])
    return result


def _owner_counts(fake, chat, api):
    roles, lanes = fake["roles"], api["rest_lanes"]
    # Requiring nonempty inventories avoids vacuous zero sums. FREE may not have
    # invoked assessment; the fake publishes only the roles it actually served.
    if not roles or not lanes:
        raise ValueError("missing owner inventory")

    def total(rows, field):
        values = [row[field] for row in rows]
        if any(type(v) is not int or v < 0 for v in values):
            raise ValueError("invalid owner gauge")
        return sum(values)

    return {
        "fake_active": total(roles.values(), "active"),
        "inline_active": chat["inlineAdmission"]["active"],
        "inline_waiting": chat["inlineAdmission"]["waiting"],
        "api_provider_active": api["provider"]["active"],
        "api_provider_waiting": api["provider"]["waiting"],
        "api_stream_active": api["stream_capacity"]["active"],
        "api_rest_active": total(lanes.values(), "active"),
        "api_rest_waiting": total(lanes.values(), "waiting"),
    }


async def observe_final_history_boundary(client, runtime, runtime_path):
    """One finite observation, no recovery, retries, new jobs or mutations.

    Errors are sanitized and returned as failed evidence so remaining independent
    audits still execute. This helper does not assert idle from elapsed time.
    """
    checks, errors = {}, []
    try:
        checks.update(await asyncio.to_thread(_pending_counts, runtime_path))
    except Exception as exc:
        errors.append({"source": "database", "error_type": type(exc).__name__})

    async def get(url, token_header):
        response = await client.get(
            url, timeout=5, headers={token_header: runtime["INTERNAL_TOKEN"]}
        )
        response.raise_for_status()
        return response.json()

    try:
        fake, chat, api = await asyncio.gather(
            get(runtime["FAKE_URL"] + "/metrics", "X-RQC-Internal-Token"),
            get(runtime["CHAT_URL"] + "/internal/operations", "X-RQC-Internal-Token"),
            get(
                runtime["API_URL"] + "/capacity-local/v1/clip-metrics", "X-Capacity-Internal-Token"
            ),
        )
        checks.update(_owner_counts(fake, chat, api))
    except Exception as exc:
        errors.append({"source": "ownership", "error_type": type(exc).__name__})
    result = {
        "checks": checks,
        "errors": errors,
        "observed_at_monotonic": time.monotonic(),
        "cross_database_atomic": False,
    }
    result["ok"] = quiet_boundary(result)
    return result


async def wait_for_final_history_boundary(
    client,
    runtime,
    runtime_path,
    *,
    timeout_seconds=10.0,
    poll_seconds=0.1,
):
    """Wait at final drain for an all-zero boundary completed before deadline.

    The deadline controls when evidence may be accepted and when another
    observation may start. An observation already in progress is allowed to
    finish its finite DB/HTTP cleanup, then is marked late rather than accepted.
    """
    if not _finite(timeout_seconds) or timeout_seconds <= 0:
        raise ValueError("final boundary timeout must be positive and finite")
    if not _finite(poll_seconds) or poll_seconds <= 0:
        raise ValueError("final boundary poll must be positive and finite")
    deadline = time.monotonic() + timeout_seconds
    last_boundary = None

    def deadline_failure(boundary):
        failed = dict(boundary)
        failed["errors"] = [
            *boundary.get("errors", []),
            {
                "source": "deadline",
                "error_type": "FinalBoundaryDeadlineExceeded",
            },
        ]
        failed["ok"] = False
        failed["acceptance_deadline_seconds"] = timeout_seconds
        return failed

    while True:
        if last_boundary is not None and time.monotonic() >= deadline:
            return deadline_failure(last_boundary)
        boundary = await observe_final_history_boundary(client, runtime, runtime_path)
        completed_at = time.monotonic()
        if completed_at >= deadline:
            return deadline_failure(boundary)
        if boundary["ok"]:
            return boundary
        last_boundary = boundary
        remaining = deadline - completed_at
        await asyncio.sleep(min(poll_seconds, remaining))


def page_metadata(path, operation, body, started, boundary):
    query = parse_qs(urlsplit(path).query, keep_blank_values=True)
    limits = query.get("limit", [])
    cursors = query.get("cursor", [])
    return {
        "operation": operation,
        "request_limit": int(limits[0]) if len(limits) == 1 and limits[0].isdigit() else None,
        "request_cursor": cursors[0] if len(cursors) == 1 else None,
        "request_query_valid": len(cursors) <= 1 and (not cursors or bool(cursors[0])),
        "response_next_cursor": body.get("next_cursor"),
        "response_has_next_cursor": "next_cursor" in body,
        "request_started_monotonic": started,
        "final_boundary": boundary if operation == "final_history" else None,
    }


def _instant(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ValueError("invalid logical time")
    return value.astimezone(UTC)


def _cursor(token, by_id):
    value = json.loads(base64.b64decode(token, altchars=b"-_", validate=True))
    if not isinstance(value, dict) or type(value.get("id")) is not int or value["id"] <= 0:
        raise ValueError("invalid cursor")
    row = by_id[value["id"]]
    instant = _instant(row["logical_time"])
    if "occurred_at" in value and _instant(value["occurred_at"]) != instant:
        raise ValueError("cursor timestamp mismatch")
    return instant, row["id"]


def final_page_errors(page, ordered):
    """Return exact-page failures. Ordered contains every DB ID/time for the owner."""
    if page.get("operation") != "final_history":
        return []
    boundary = page.get("final_boundary")
    started, limit = page.get("request_started_monotonic"), page.get("request_limit")
    if (
        type(limit) is not int
        or not 1 <= limit <= 100
        or page.get("request_query_valid") is not True
        or page.get("response_has_next_cursor") is not True
        or not _finite(started)
        or not isinstance(boundary, dict)
        or not _finite(boundary.get("observed_at_monotonic"))
        or boundary["observed_at_monotonic"] > started
    ):
        return ["FINAL_HISTORY_METADATA_MISSING_OR_INVALID"]
    if not quiet_boundary(boundary):
        return ["FINAL_HISTORY_NOT_QUIESCENT"]
    if ordered is None:
        return ["FINAL_HISTORY_DATABASE_ORDER_UNAVAILABLE"]
    try:
        by_id = {row["id"]: row for row in ordered}
        rows = sorted(ordered, key=lambda row: (_instant(row["logical_time"]), row["id"]))
        token = page.get("request_cursor")
        if token is not None:
            key = _cursor(token, by_id)
            rows = [r for r in rows if (_instant(r["logical_time"]), r["id"]) < key]
        expected = rows[-limit:]
        ids = [row["id"] for row in expected]
        actual = [m.get("id") if isinstance(m, dict) else None for m in page["messages"]]
        errors = [] if actual == ids else ["FINAL_HISTORY_LATEST_PAGE_MISMATCH"]
        next_cursor = page.get("response_next_cursor")
        if len(rows) > limit:
            if (
                not expected
                or next_cursor is None
                or _cursor(next_cursor, by_id)
                != (_instant(expected[0]["logical_time"]), expected[0]["id"])
            ):
                errors.append("FINAL_HISTORY_NEXT_CURSOR_MISMATCH")
        elif next_cursor is not None:
            errors.append("FINAL_HISTORY_NEXT_CURSOR_MISMATCH")
        return errors
    except (KeyError, TypeError, ValueError, OverflowError):
        return ["FINAL_HISTORY_CURSOR_OR_ORDER_INVALID"]
