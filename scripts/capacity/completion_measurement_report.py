"""Offline Task 4/5 reducer. Never starts services or sends workload requests."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from collections import Counter
from datetime import datetime
from pathlib import Path

from scripts.capacity.measure import distribution


def file_hash(path):
    if not path.is_file():
        return None
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def read_json(path, default=None):
    return json.loads(path.read_text()) if path.is_file() else default


def read_rows(path):
    if not path.is_file():
        return []
    with path.open() as handle:
        return [json.loads(line) for line in handle if line.strip()]


def summarize_requests(rows):
    for row in rows:
        if (
            type(row.get("elapsed")) not in (int, float)
            or not math.isfinite(row["elapsed"])
            or row["elapsed"] < 0
            or type(row.get("ok")) is not bool
        ):
            raise ValueError("invalid raw request timing or outcome")
    ends = [row for row in rows if row["operation"] in {"end", "repeat_end"}]
    failed = sum(not row["ok"] for row in rows)
    return {
        "requests": len(rows),
        "failures": failed,
        "error_rate": failed / len(rows) if rows else None,
        "end_latency_ms": distribution([row["elapsed"] for row in ends]),
        "end_success_latency_ms": distribution([row["elapsed"] for row in ends if row["ok"]]),
        "operations": {
            operation: {
                **distribution([row["elapsed"] for row in rows if row["operation"] == operation]),
                "failed": sum(not row["ok"] for row in rows if row["operation"] == operation),
                "statuses": dict(
                    Counter(str(row.get("status")) for row in rows if row["operation"] == operation)
                ),
                "by_phase": {
                    phase: distribution(
                        [
                            row["elapsed"]
                            for row in rows
                            if row["operation"] == operation
                            and row.get("phase", "unspecified") == phase
                        ]
                    )
                    for phase in sorted(
                        {
                            row.get("phase", "unspecified")
                            for row in rows
                            if row["operation"] == operation
                        }
                    )
                },
            }
            for operation in sorted({row["operation"] for row in rows})
        },
    }


def summarize_schedule(rows, *, planned, window):
    counts = Counter(row["outcome"] for row in rows)
    return {
        "planned": planned,
        "recorded": len(rows),
        "unrecorded": max(0, planned - len(rows)),
        "extra_records": max(0, len(rows) - planned),
        "started": counts["started"],
        "missed_busy": counts["busy"],
        "outcomes": dict(counts),
        "started_tps": counts["started"] / window if window else None,
    }


ADMISSION_SCHEMA_VERSION = 1
# No phase nests inside another, so a role's phases may be summed. db_call and
# db_session rows are children of the phase that opened them and stay separate.
ADMISSION_PHASE_PARENTS = {
    "api": {
        "context": None,
        "admission_tx": None,
        "upstream_headers": None,
        "accepted_commit": None,
    },
    "chat": {"admission_tx": None, "provider_wait": None, "provider_run": None},
}
_ADMISSION_INVALID = (
    "duplicate_close",
    "orphan_close",
    "negative_interval",
    "attempt_mismatch",
    "malformed",
)


def _integrity_gate(*, dropped, drains, finals, records, sources, expected_roles,
                    observed_roles, expectation_source, write_failures=0, expected_processes=None):
    """Say what the evidence supports: complete, incomplete, or lost.

    Three separate questions that must not collapse into one boolean. Recorded
    loss fails. Evidence that is absent, or that ends without the marker a
    process writes when it finishes, is incomplete rather than clean: the
    cumulative drop count is carried by that marker, so a source without one has
    an *unknown* drop count, not a zero one. Only evidence that is present,
    terminated and lossless is ok.

    `expected_processes` binds every launched process to its file, PID and role;
    one healthy peer cannot stand in for a missing process. An empty declaration
    means process coverage is unknown, so cannot certify an artifact. The roles
    still describe source capability separately for each side of the A/B.
    Stating that capability is the difference between "this side reported nothing" and "this
    side has no such instrumentation at all", which are not the same result and
    must never reduce to the same verdict.
    """
    missing_evidence = [role for role in expected_roles if role not in observed_roles]
    missing_final = sorted(
        name for name, state in sources.items()
        if not state.get("terminal_final", state["final_markers"])
    )
    missing_processes = sorted(
        name for name in (expected_processes or {})
        if name not in sources or not (
            sources[name]["records"] or sources[name]["drain_markers"]
        )
    )
    mismatched_processes = sorted(
        name for name, process in (expected_processes or {}).items()
        if name in sources and sources[name]["final_markers"] and (
            sources[name].get("final_pid") != process["pid"]
            or sources[name].get("final_role") != process["role"]
        )
    )
    unknown_processes = expected_processes is not None and not expected_processes
    if dropped or write_failures:
        status = "failed"
    elif (not records or missing_evidence or missing_final or missing_processes
          or mismatched_processes or unknown_processes):
        status = "incomplete"
    else:
        status = "ok"
    return {
        "dropped": dropped,
        "drain_markers": drains,
        "final_markers": finals,
        "write_failures": write_failures,
        "records": records,
        "status": status,
        "ok": status == "ok",
        "expected_roles": list(expected_roles),
        "observed_roles": list(observed_roles),
        "expectation_source": expectation_source,
        "missing_evidence_roles": missing_evidence,
        "expected_processes": expected_processes,
        "missing_evidence_processes": missing_processes,
        "process_identity_mismatches": mismatched_processes,
        "sources_without_final_marker": missing_final,
        "sources": {name: dict(state) for name, state in sorted(sources.items())},
        "scope": (
            "ok requires evidence for every expected process and role, a terminal final marker "
            "from every "
            "source, and no recorded drop. Absent evidence is incomplete and never ok, "
            "because a source with no marker reports an unknown drop count, not zero."
        ),
    }


def _admission_span(row):
    started, ended = row.get("started_ns"), row.get("ended_ns")
    if type(started) is not int or type(ended) is not int:
        return None
    return (ended - started) / 1e9


def summarize_admission_phases(rows):
    """Pair open and close admission records without inventing samples.

    A span that never closed stays missing instead of becoming a zero sample.
    Duplicate closes, negative intervals and attempt mismatches are aggregation
    errors, not samples. Intervals are only subtracted inside one process because
    started_ns/ended_ns are process-local monotonic values; rows from different
    processes are joined by correlation id alone.
    """
    roles, dropped, drains, finals, records_seen = {}, 0, 0, 0, 0
    open_spans, closed_keys = {}, set()
    links = Counter()

    def role_state(name):
        return roles.setdefault(
            name,
            {
                "phases": {},
                "db_sessions": {},
                "db_calls": {},
                "sessions_per_correlation": Counter(),
                "session_order": Counter(),
                "_orders": {},
            },
        )

    def phase_state(role, phase):
        return role_state(role)["phases"].setdefault(
            phase,
            {
                "seconds": [],
                "sample_count": 0,
                "missing_count": 0,
                "invalid_count": 0,
                "invalid": {name: 0 for name in _ADMISSION_INVALID},
                "outcomes": Counter(),
            },
        )

    def fault(role, phase, name):
        state = phase_state(role, phase)
        state["invalid"][name] += 1
        state["invalid_count"] += 1

    for row in rows:
        event, role = row.get("event"), row.get("role")
        if row.get("schema_version") != ADMISSION_SCHEMA_VERSION or role not in ("api", "chat"):
            fault(role if role in ("api", "chat") else "api", "unknown", "malformed")
            continue
        if event == "admission_phase_drain":
            dropped = max(dropped, int(row.get("dropped") or 0))
            drains += 1
            finals += bool(row.get("final"))
            continue
        records_seen += 1
        if event == "admission_phase_open":
            key = (role, row.get("phase"), row.get("correlation_id"), row.get("started_ns"))
            open_spans[key] = row
        elif event == "admission_phase":
            phase = row.get("phase")
            key = (role, phase, row.get("correlation_id"), row.get("started_ns"))
            opened = open_spans.pop(key, None)
            if key in closed_keys:
                fault(role, phase, "duplicate_close")
                continue
            closed_keys.add(key)
            if opened is None:
                fault(role, phase, "orphan_close")
                continue
            if opened.get("attempt") != row.get("attempt"):
                fault(role, phase, "attempt_mismatch")
                continue
            seconds = _admission_span(row)
            if seconds is None or seconds < 0:
                fault(role, phase, "negative_interval")
                continue
            state = phase_state(role, phase)
            state["seconds"].append(seconds)
            state["sample_count"] += 1
            state["outcomes"][str(row.get("outcome"))] += 1
        elif event == "admission_db_session":
            label = str(row.get("phase"))
            state = role_state(role)["db_sessions"].setdefault(
                label,
                {
                    "wait": [],
                    "hold": [],
                    "sample_count": 0,
                    "invalid_count": 0,
                    "never_acquired": 0,
                    "commits": 0,
                    "rollbacks": 0,
                    "outcomes": Counter(),
                },
            )
            state["sample_count"] += 1
            state["commits"] += int(row.get("commits") or 0)
            state["rollbacks"] += int(row.get("rollbacks") or 0)
            state["outcomes"][str(row.get("outcome"))] += 1
            acquired, released = row.get("acquired_ns"), row.get("released_ns")
            started = row.get("started_ns")
            if acquired is None:
                state["never_acquired"] += 1
            elif type(started) is int and type(released) is int and started <= acquired <= released:
                state["wait"].append((acquired - started) / 1e9)
                state["hold"].append(max(0, released - acquired) / 1e9)
            else:
                state["invalid_count"] += 1
            order = role_state(role)["_orders"].setdefault(row.get("correlation_id"), [])
            order.append(label)
        elif event == "admission_db_call":
            label = str(row.get("operation"))
            state = role_state(role)["db_calls"].setdefault(
                label, {"seconds": [], "sample_count": 0, "outcomes": Counter()}
            )
            seconds = _admission_span(row)
            if seconds is None or seconds < 0:
                fault(role, str(row.get("phase")), "negative_interval")
                continue
            state["seconds"].append(seconds)
            state["sample_count"] += 1
            state["outcomes"][str(row.get("outcome"))] += 1
            order = role_state(role)["_orders"].setdefault(row.get("correlation_id"), [])
            order.append(label)
        elif event == "admission_link":
            links["records"] += 1
            links["with_turn_id"] += row.get("turn_id") is not None
            links["with_run_id"] += row.get("run_id") is not None
            links["with_job_id"] += row.get("generation_job_id") is not None

    for (role, phase, _, _) in open_spans:
        phase_state(role, phase)["missing_count"] += 1

    report_roles = {}
    for name, state in roles.items():
        for _correlation, order in state["_orders"].items():
            state["sessions_per_correlation"][len(order)] += 1
            state["session_order"][" > ".join(order)] += 1
        report_roles[name] = {
            "phases": {
                phase: {
                    "duration_ms": distribution(values["seconds"]),
                    "sample_count": values["sample_count"],
                    "missing_count": values["missing_count"],
                    "invalid_count": values["invalid_count"],
                    "invalid": dict(values["invalid"]),
                    "outcomes": dict(values["outcomes"]),
                }
                for phase, values in sorted(state["phases"].items())
            },
            "db_sessions": {
                label: {
                    "pool_wait_ms": distribution(values["wait"]),
                    "pool_hold_ms": distribution(values["hold"]),
                    "sample_count": values["sample_count"],
                    "invalid_count": values["invalid_count"],
                    "never_acquired": values["never_acquired"],
                    "commits": values["commits"],
                    "rollbacks": values["rollbacks"],
                    "outcomes": dict(values["outcomes"]),
                }
                for label, values in sorted(state["db_sessions"].items())
            },
            "db_calls": {
                label: {
                    "duration_ms": distribution(values["seconds"]),
                    "sample_count": values["sample_count"],
                    "outcomes": dict(values["outcomes"]),
                }
                for label, values in sorted(state["db_calls"].items())
            },
            "sessions_per_correlation": dict(sorted(state["sessions_per_correlation"].items())),
            "session_order": dict(state["session_order"].most_common(10)),
        }
    return {
        "schema_version": ADMISSION_SCHEMA_VERSION,
        "time_axis": (
            "per-process monotonic intervals only; rows from different processes are "
            "joined by correlation id and never subtracted from each other"
        ),
        "phase_parents": ADMISSION_PHASE_PARENTS,
        # This sink has no periodic collection and no wired destination, so it
        # writes no final marker and its evidence is reported as incomplete
        # rather than clean. That is the true state of it, not a regression.
        "integrity": _integrity_gate(
            dropped=dropped,
            drains=drains,
            finals=finals,
            records=records_seen,
            sources={"rows": {"records": records_seen, "drain_markers": drains,
                              "final_markers": finals, "dropped": dropped}},
            expected_roles=sorted(roles),
            observed_roles=sorted(roles),
            expectation_source="observed",
        ),
        "links": dict(links),
        "roles": report_roles,
    }


COMMAND_STAGE_SCHEMA_VERSION = 1
# No phase nests inside another, so one command's phases may be summed. The four
# nested spans are children of whichever phase opened them and are reported
# apart from it, because adding a parent to its own child counts the same wall
# time twice.
COMMAND_STAGE_PHASES = {
    "api": (
        "intent_commit",
        "dispatch_queue",
        "dispatch_claim",
        "http_send",
        "completion_receive",
        "settlement_commit",
        "observer_wait",
        "response_end",
    ),
    "chat": (
        "command_commit",
        "ready_wait",
        "execution_queue",
        "execution_claim",
        "execution_run",
        "completion_commit",
    ),
}
COMMAND_STAGE_PHASE_PARENTS = {
    role: {name: None for name in names} for role, names in COMMAND_STAGE_PHASES.items()
}
# Which phases may be summed for one command, and which may not.
#
# "command" phases belong to one command and do not overlap each other.
#
# "pass" phases belong to a drain pass, not to a command. A consumer opens them
# before it knows which command it will claim, so they can and do overlap that
# command's own ready_wait: the consumer can already be queued when the command
# returns to waiting. They are joined to the command the pass claimed through
# pass_id and reported as pass overhead instead of being added to it.
#
# "concurrent_observation" runs at the same time as the work it observes. Adding
# it to execution time counts the same wall clock twice.
COMMAND_STAGE_PHASE_SCOPE = {
    "api": {
        "intent_commit": "command",
        "dispatch_queue": "command",
        "dispatch_claim": "command",
        "http_send": "command",
        "completion_receive": "command",
        "settlement_commit": "command",
        "observer_wait": "concurrent_observation",
        "response_end": "command",
    },
    "chat": {
        "command_commit": "command",
        "ready_wait": "command",
        "execution_queue": "pass",
        "execution_claim": "pass",
        "execution_run": "command",
        "completion_commit": "command",
    },
}
COMMAND_STAGE_ADDITIVE_PHASES = {
    role: tuple(name for name, scope in scopes.items() if scope == "command")
    for role, scopes in COMMAND_STAGE_PHASE_SCOPE.items()
}
COMMAND_STAGE_NESTED = ("db_pool_wait", "db_checkout", "runner_wait", "request_owner")
COMMAND_STAGE_IDENTITY = ("request_id", "call_id", "run_id", "operation_id", "attempt")
COMMAND_KINDS = ("session", "end", "check")
READY_WAIT_REASONS = ("generation", "assessment", "retry_due")
REQUEST_OWNER_SEGMENTS = ("preparation", "binding", "upstream", "stream", "cleanup")
# What each source of an owner segment can actually support. The command-stage
# spans are exclusive by construction since R00 took binding out of preparation
# and upstream out of stream. The legacy capacity events never were: their
# preparation contains the binding that follows it and their stream contains the
# upstream open inside it, so the five of them cannot be added together.
_OWNER_SEGMENT_EVIDENCE = {
    "command_stage": "exclusive",
    "stream_capacity_event": "inclusive_fallback",
    "not_observed": "none",
}
_OWNER_SEGMENT_INCLUDES = {
    "stream_capacity_event": {"preparation": ("binding",), "stream": ("upstream",)},
}
_COMMAND_STAGE_INVALID = (
    "duplicate_close",
    "orphan_close",
    "negative_interval",
    "attempt_mismatch",
    "malformed",
    "unknown_phase",
)


def _command_span(row):
    started, ended = row.get("started_ns"), row.get("ended_ns")
    if type(started) is not int or type(ended) is not int:
        return None
    return (ended - started) / 1e9


def _command_key(row, label):
    return (
        row.get("role"),
        label,
        row.get("request_id"),
        row.get("call_id"),
        row.get("run_id"),
        row.get("operation_id"),
        row.get("started_ns"),
    )


def summarize_command_stages(
    rows=(), *, sources=None, expected_roles=None, expected_processes=None,
):
    """Reduce command spans into per-role stages without inventing samples.

    A span that never closed stays missing instead of becoming a zero sample.
    Duplicate closes, orphan closes, negative intervals and attempt mismatches
    are aggregation errors, not samples. Intervals are only subtracted inside one
    process, because started_ns/ended_ns are process-local monotonic values; rows
    from different processes are joined by identity alone. A rejection holds
    nothing and is counted rather than turned into a duration.

    `sources` maps a name to the rows one process wrote, so the gate can name
    which process ended without a final marker rather than averaging them into a
    single count. `expected_processes` declares each expected file, PID and role.
    `expected_roles` describes source capability: a role absent from it is absent
    by design. Missing any expected process makes the result incomplete.
    """
    inputs = dict(sources or {})
    if rows:
        inputs["rows"] = list(rows)
    roles, drains, finals = {}, 0, 0
    source_states = {}
    pass_ids = {"spans": set(), "published": set()}
    open_spans, closed_keys = {}, set()
    links = Counter()
    identity = Counter()

    def source_state(name):
        return source_states.setdefault(
            name,
            {"records": 0, "drain_markers": 0, "final_markers": 0, "dropped": 0,
             "write_failures": 0, "roles": {}, "terminal_final": False,
             "final_pid": None, "final_role": None},
        )

    def role_state(name):
        return roles.setdefault(
            name,
            {
                "phases": {},
                "nested": {},
                "rejections": {},
                "readiness": Counter(),
                "ready_commits": Counter(),
                "passes": {"records": 0, "claimed": 0, "empty": 0},
                "deadlines": {
                    "records": 0,
                    "budget_scopes": Counter(),
                    "absolute_deadline_known": 0,
                    "exceeds_request_deadline": 0,
                    "request_deadline_unknown": 0,
                    "budget_seconds": [],
                    "attempts": Counter(),
                },
            },
        )

    def phase_state(role, phase):
        return role_state(role)["phases"].setdefault(
            phase,
            {
                "seconds": [],
                "sample_count": 0,
                "missing_count": 0,
                "invalid_count": 0,
                "invalid": {name: 0 for name in _COMMAND_STAGE_INVALID},
                "outcomes": Counter(),
                "command_kinds": Counter(),
                "reasons": Counter(),
                "reason_seconds": {},
                "adopted_attempt": 0,
            },
        )

    def nested_state(role, span):
        return role_state(role)["nested"].setdefault(
            span,
            {
                "seconds": [],
                "sample_count": 0,
                "missing_count": 0,
                "invalid_count": 0,
                "invalid": {name: 0 for name in _COMMAND_STAGE_INVALID},
                "outcomes": Counter(),
                "parents": Counter(),
                "segments": Counter(),
                "segment_seconds": {},
                "reasons": Counter(),
                "reason_seconds": {},
                "segment_totals": Counter(),
                "segment_reason_totals": {},
                "segment_reason_seconds": {},
                "segment_unattributed": Counter(),
                "segment_excess": Counter(),
                "permit_observed": 0,
                "adopted_attempt": 0,
            },
        )

    def fault(role, kind, label, name):
        state = phase_state(role, label) if kind == "phase" else nested_state(role, label)
        state["invalid"][name] += 1
        state["invalid_count"] += 1

    def close(role, kind, label, row, opened):
        state = phase_state(role, label) if kind == "phase" else nested_state(role, label)
        opened_attempt, closed_attempt = opened.get("attempt"), row.get("attempt")
        # A span that had no attempt when it opened adopts the one it learned
        # while running: that is how a claim reports the attempt it actually ran
        # under. Only two differing non-null attempts mean the open and close
        # belong to different tries, which is an aggregation error.
        adopted = opened_attempt is None and closed_attempt is not None
        if opened_attempt is not None and opened_attempt != closed_attempt:
            fault(role, kind, label, "attempt_mismatch")
            return
        seconds = _command_span(row)
        if seconds is None or seconds < 0:
            fault(role, kind, label, "negative_interval")
            return
        state["seconds"].append(seconds)
        state["sample_count"] += 1
        state["adopted_attempt"] += adopted
        state["outcomes"][str(row.get("outcome"))] += 1
        reason = row.get("reason")
        if kind == "phase":
            state["command_kinds"][str(row.get("command_kind"))] += 1
            if reason is not None:
                state["reasons"][str(reason)] += 1
                state["reason_seconds"].setdefault(str(reason), []).append(seconds)
        else:
            state["parents"][str(row.get("parent_phase"))] += 1
            segment = row.get("segment")
            # The dominant label is categorical. Only reason_ms measures how
            # much of a binding interval each reason actually accounts for.
            if reason is not None:
                state["reasons"][str(reason)] += 1
            if label == "request_owner" and segment == "binding":
                reason_seconds = {
                    str(name): value / 1000
                    for name, value in (row.get("reason_ms") or {}).items()
                    if type(value) in (int, float) and math.isfinite(value) and value >= 0
                }
            else:
                reason_seconds = {str(reason): seconds} if reason is not None else {}
            for name, duration in reason_seconds.items():
                state["reason_seconds"].setdefault(name, []).append(duration)
            if segment is not None:
                segment = str(segment)
                state["segments"][segment] += 1
                state["segment_seconds"].setdefault(segment, []).append(seconds)
                state["segment_totals"][segment] += seconds
                for name, duration in reason_seconds.items():
                    state["segment_reason_totals"].setdefault(segment, Counter())[name] += duration
                    state["segment_reason_seconds"].setdefault(segment, {}).setdefault(
                        name, []
                    ).append(duration)
                # Clamp per owner interval before aggregation: missing time on
                # one owner cannot erase excess attribution on another owner.
                credited = sum(reason_seconds.values())
                state["segment_unattributed"][segment] += max(0.0, seconds - credited)
                state["segment_excess"][segment] += max(0.0, credited - seconds)
            if row.get("permit_ns") is not None:
                state["permit_observed"] += 1

    # Each row keeps the source it came from, so one process ending without a
    # final marker is named instead of being averaged into a single count.
    for name in inputs:
        source_state(name)  # An existing empty file is also incomplete evidence.
    tagged = [
        (source_state(name), row)
        for name, source_rows in inputs.items()
        for row in source_rows
    ]
    for source, row in tagged:
        event, role = row.get("event"), row.get("role")
        source["terminal_final"] = False
        if (
            row.get("schema_version") != COMMAND_STAGE_SCHEMA_VERSION
            or role not in COMMAND_STAGE_PHASES
        ):
            fault(role if role in COMMAND_STAGE_PHASES else "api", "phase", "unknown", "malformed")
            continue
        if event == "command_stage_drain":
            source["terminal_final"] = bool(row.get("final"))
            if row.get("final"):
                source["final_pid"] = row.get("pid")
                source["final_role"] = role
            role_state(role)
            # Drops are cumulative per process, so the highest marker wins rather
            # than the sum of markers, which would count the same loss repeatedly.
            source["dropped"] = max(source["dropped"], int(row.get("dropped") or 0))
            source["write_failures"] = max(
                source["write_failures"], int(row.get("write_failures") or 0)
            )
            source["drain_markers"] += 1
            source["final_markers"] += bool(row.get("final"))
            drains += 1
            finals += bool(row.get("final"))
            continue
        source["records"] += 1
        source["roles"][role] = source["roles"].get(role, 0) + 1
        if row.get("pass_id"):
            pass_ids["spans" if event != "command_stage_pass" else "published"].add(
                (role, row["pass_id"])
            )
        if event == "command_stage_pass":
            state = role_state(role)["passes"]
            state["records"] += 1
            state["claimed" if int(row.get("claimed") or 0) else "empty"] += 1
            continue
        if event in ("command_stage_open", "command_stage"):
            label = row.get("phase")
            if label not in COMMAND_STAGE_PHASES[role]:
                fault(role, "phase", str(label), "unknown_phase")
                continue
            kind = "phase"
        elif event in ("command_stage_nested_open", "command_stage_nested"):
            label = row.get("span")
            if label not in COMMAND_STAGE_NESTED:
                fault(role, "nested", str(label), "unknown_phase")
                continue
            kind = "nested"
        elif event == "command_stage_rejection":
            segment = str(row.get("segment"))
            reasons = role_state(role)["rejections"].setdefault(segment, Counter())
            reasons[str(row.get("reason"))] += 1
            continue
        elif event == "command_stage_readiness":
            state = role_state(role)
            state["readiness"][str(row.get("due_at_source"))] += 1
            if row.get("ready_commit_ns") is not None:
                state["ready_commits"][str(row.get("reason"))] += 1
            continue
        elif event == "command_stage_deadline":
            state = role_state(role)["deadlines"]
            state["records"] += 1
            state["budget_scopes"][str(row.get("budget_scope"))] += 1
            state["absolute_deadline_known"] += row.get("first_request_ns") is not None
            exceeds = row.get("exceeds_request_deadline")
            if exceeds is None:
                state["request_deadline_unknown"] += 1
            else:
                state["exceeds_request_deadline"] += bool(exceeds)
            if type(row.get("budget_seconds")) in (int, float):
                state["budget_seconds"].append(float(row["budget_seconds"]))
            state["attempts"][str(row.get("attempt"))] += 1
            continue
        elif event == "command_stage_link":
            links["records"] += 1
            learned = row.get("learned") or {}
            for field in COMMAND_STAGE_IDENTITY:
                links["learned_" + field] += learned.get(field) is not None
            continue
        else:
            fault(role, "phase", "unknown", "malformed")
            continue

        key = _command_key(row, label)
        if event.endswith("_open"):
            open_spans[(kind, key)] = row
            continue
        for field in COMMAND_STAGE_IDENTITY:
            identity[field] += row.get(field) is not None
        identity["records"] += 1
        opened = open_spans.pop((kind, key), None)
        if (kind, key) in closed_keys:
            fault(role, kind, label, "duplicate_close")
            continue
        closed_keys.add((kind, key))
        if opened is None:
            fault(role, kind, label, "orphan_close")
            continue
        close(role, kind, label, row, opened)

    for (kind, key) in open_spans:
        role, label = key[0], key[1]
        state = phase_state(role, label) if kind == "phase" else nested_state(role, label)
        state["missing_count"] += 1

    report_roles = {}
    for name, state in roles.items():
        report_roles[name] = {
            "phases": {
                phase: {
                    "duration_ms": distribution(values["seconds"]),
                    "sample_count": values["sample_count"],
                    "missing_count": values["missing_count"],
                    "invalid_count": values["invalid_count"],
                    "invalid": dict(values["invalid"]),
                    "outcomes": dict(values["outcomes"]),
                    "command_kinds": dict(values["command_kinds"]),
                    "adopted_attempt": values["adopted_attempt"],
                    "scope": COMMAND_STAGE_PHASE_SCOPE.get(name, {}).get(phase, "unknown"),
                    "reasons": dict(values["reasons"]),
                    "by_reason": {
                        reason: distribution(seconds)
                        for reason, seconds in sorted(values["reason_seconds"].items())
                    },
                }
                for phase, values in sorted(state["phases"].items())
            },
            "nested": {
                span: {
                    "duration_ms": distribution(values["seconds"]),
                    "sample_count": values["sample_count"],
                    "missing_count": values["missing_count"],
                    "invalid_count": values["invalid_count"],
                    "invalid": dict(values["invalid"]),
                    "outcomes": dict(values["outcomes"]),
                    "parent_phases": dict(values["parents"]),
                    "adopted_attempt": values["adopted_attempt"],
                    "segments": dict(values["segments"]),
                    "by_segment": {
                        segment: distribution(seconds)
                        for segment, seconds in sorted(values["segment_seconds"].items())
                    },
                    "reasons": dict(values["reasons"]),
                    "by_reason": {
                        reason: distribution(seconds)
                        for reason, seconds in sorted(values["reason_seconds"].items())
                    },
                    "by_segment_reason": {
                        segment: {
                            reason: distribution(seconds)
                            for reason, seconds in sorted(reasons.items())
                        }
                        for segment, reasons in sorted(values["segment_reason_seconds"].items())
                    },
                    # Totals in milliseconds, kept because a percentile cannot say
                    # how much of an interval a reason accounts for.
                    "segment_total_ms": {
                        segment: round(total * 1000, 3)
                        for segment, total in sorted(values["segment_totals"].items())
                    },
                    "segment_unattributed_ms": {
                        segment: round(total * 1000, 3)
                        for segment, total in sorted(values["segment_unattributed"].items())
                    },
                    "segment_overlapping_attempt_ms": {
                        segment: round(total * 1000, 3)
                        for segment, total in sorted(values["segment_excess"].items())
                    },
                    "segment_reason_total_ms": {
                        segment: {
                            reason: round(total * 1000, 3)
                            for reason, total in sorted(reasons.items())
                        }
                        for segment, reasons in sorted(values["segment_reason_totals"].items())
                    },
                    "permit_observed": values["permit_observed"],
                }
                for span, values in sorted(state["nested"].items())
            },
            "rejections": {
                segment: dict(reasons)
                for segment, reasons in sorted(state["rejections"].items())
            },
            "readiness": dict(state["readiness"]),
            "ready_transition_commits": dict(state["ready_commits"]),
            "passes": dict(state["passes"]),
            "deadlines": {
                "records": state["deadlines"]["records"],
                "budget_scopes": dict(state["deadlines"]["budget_scopes"]),
                "absolute_deadline_known": state["deadlines"]["absolute_deadline_known"],
                "exceeds_request_deadline": state["deadlines"]["exceeds_request_deadline"],
                "request_deadline_unknown": state["deadlines"]["request_deadline_unknown"],
                "budget_seconds": distribution(state["deadlines"]["budget_seconds"]),
                "attempts": dict(state["deadlines"]["attempts"]),
                "refreshed_per_attempt": state["deadlines"]["budget_scopes"].get("attempt", 0) > 0,
            },
        }
    return {
        "schema_version": COMMAND_STAGE_SCHEMA_VERSION,
        "time_axis": (
            "per-process monotonic intervals only; rows from different processes are "
            "joined by identity and never subtracted from each other"
        ),
        "due_at_axis": (
            "database_default_now is a wall clock default recorded on the row, not an "
            "observation of when any consumer could see the command become due"
        ),
        "phase_parents": COMMAND_STAGE_PHASE_PARENTS,
        "phase_scopes": COMMAND_STAGE_PHASE_SCOPE,
        "additive_phases": {
            role: list(names) for role, names in COMMAND_STAGE_ADDITIVE_PHASES.items()
        },
        "phase_scope_axis": (
            "only phases scoped \"command\" may be summed for one command. Chat's "
            "execution_queue and execution_claim are scoped \"pass\": a consumer opens "
            "them before it knows which command it will claim, so they can overlap that "
            "command's own ready_wait and are joined to it by pass_id instead. API "
            "observer_wait is concurrent with the work it observes and is never added to "
            "execution time."
        ),
        "nested_spans": list(COMMAND_STAGE_NESTED),
        "pass_correlation": {
            "spans_with_pass_id": len(pass_ids["spans"]),
            "published_passes": len(pass_ids["published"]),
            "joined": len(pass_ids["spans"] & pass_ids["published"]),
            "spans_without_a_published_pass": len(pass_ids["spans"] - pass_ids["published"]),
            "scope": (
                "queue and runner-wait records open before any command is known, so their "
                "identity fields are null by construction. joined counts the pass ids that "
                "also published what the pass claimed; only those waits can be attributed "
                "to a command. Temporal adjacency is never used for this join."
            ),
        },
        "integrity": _integrity_gate(
            dropped=max([state["dropped"] for state in source_states.values()] or [0]),
            drains=drains,
            finals=finals,
            records=sum(state["records"] for state in source_states.values()),
            sources=source_states,
            expected_roles=(
                list(expected_roles) if expected_roles is not None else sorted(roles)
            ),
            observed_roles=sorted(roles),
            expectation_source=(
                "declared" if expected_roles is not None or expected_processes is not None
                else "observed"
            ),
            expected_processes=expected_processes,
            write_failures=max(
                [state["write_failures"] for state in source_states.values()] or [0]
            ),
        ),
        "identity_coverage": dict(identity),
        "links": dict(links),
        "roles": report_roles,
    }


def _workload_windows(request_rows):
    windows = {}
    for row in request_rows:
        started = row.get("started_monotonic")
        elapsed = row.get("elapsed")
        if type(started) not in (int, float) or type(elapsed) not in (int, float):
            continue
        phase = str(row.get("phase", "unspecified"))
        low, high = windows.get(phase, (started, started + elapsed))
        windows[phase] = (min(low, started), max(high, started + elapsed))
    return windows


def _workload_phase_of(windows, at):
    if at is None:
        return "unknown"
    for phase, (low, high) in sorted(windows.items(), key=lambda item: item[1][0]):
        if low <= at <= high:
            return phase
    return "outside_workload_phases"


def summarize_request_owner(capacity_events, *, request_rows=(), command_stage_rows=()):
    """Decompose one request owner's lifetime and say where its refusals happened.

    Command-stage request_owner intervals are preferred wherever they exist,
    because R00 made those five intervals exclusive: binding was taken out of
    preparation and upstream out of stream, so they may be summed.

    The legacy stream-capacity events are kept only as a fallback, and they are
    labelled inclusive because that is what they are: their preparation already
    contains binding and their stream already contains upstream. Preferring them
    and then adding binding and upstream again as separate segments is how a
    100 ms ownership came back as 150 ms of segments. A fallback decomposition is
    published with additive=false so nothing downstream sums it by accident.

    Binding reason durations, the part of binding no reason accounts for, and
    the part credited to more than one overlapping attempt are all published.
    R03 measured those reasons; dropping them left the summary unable to say why
    an owner waited.

    Occupancy counters attached to a rejection are samples taken at the instant
    of that refusal; they are not time averages and the two are reported
    separately so they cannot be confused.
    """
    windows = _workload_windows(request_rows)
    segments = {
        name: {"seconds": [], "sample_count": 0, "source": "not_observed"}
        for name in REQUEST_OWNER_SEGMENTS
    }
    rejections = {
        "total": 0,
        "by_reason": Counter(),
        "by_capacity_phase": Counter(),
        "by_workload_phase": Counter(),
    }
    at_rejection = {name: [] for name in ("request_owners", "binding_waiters", "active_streams")}
    observed = {}
    events_seen = 0

    for event in capacity_events:
        if event.get("source") != "stream_capacity":
            continue
        events_seen += 1
        phase = str(event.get("phase"))
        outcome = str(event.get("outcome"))
        at = event.get("capacityAtMonotonicSeconds")
        workload = _workload_phase_of(windows, at)
        bucket = observed.setdefault(
            workload,
            {"samples": 0, "request_owners": [], "binding_waiters": [], "active_streams": []},
        )
        bucket["samples"] += 1
        for key in at_rejection:
            value = event.get(key)
            if type(value) is int:
                bucket[key].append(value)
        if outcome == "rejected":
            rejections["total"] += 1
            rejections["by_reason"][str(event.get("reason"))] += 1
            rejections["by_capacity_phase"][phase] += 1
            rejections["by_workload_phase"][workload] += 1
            for key in at_rejection:
                value = event.get(key)
                if type(value) is int:
                    at_rejection[key].append(value)
            # A refusal is instantaneous and holds nothing, so its duration is
            # never added to a segment sample.
            continue
        if phase in segments and type(event.get("duration_ms")) in (int, float):
            segments[phase]["seconds"].append(event["duration_ms"] / 1000)
            segments[phase]["sample_count"] += 1
            segments[phase]["source"] = "stream_capacity_event"

    command_report = summarize_command_stages(command_stage_rows) if command_stage_rows else None
    binding_reasons, binding_totals = {}, {}
    if command_report is not None:
        for role in command_report["roles"].values():
            owner = role["nested"].get("request_owner")
            if owner is None:
                continue
            for name, values in owner["by_segment"].items():
                if name not in segments or not values["count"]:
                    continue
                # The measured interval wins over the legacy event even when the
                # legacy one exists, because only the measured one excludes the
                # segments reported beside it.
                segments[name] = {
                    "seconds": None,
                    "sample_count": values["count"],
                    "source": "command_stage",
                    "duration_ms": values,
                    "superseded": segments[name]["source"],
                }
            binding_reasons = owner.get("by_segment_reason", {}).get("binding", {})
            reason_totals = owner.get("segment_reason_total_ms", {}).get("binding", {})
            measured = owner.get("segment_total_ms", {}).get("binding")
            if measured is not None:
                attributed = round(sum(reason_totals.values()), 3)
                binding_totals = {
                    "binding_ms": measured,
                    "attributed_ms": attributed,
                    # Wait that no reason claimed. Reported rather than folded
                    # into the largest reason.
                    "unattributed_ms": owner["segment_unattributed_ms"]["binding"],
                    # An expired lease can put two attempts on one call, and the
                    # overlap is credited to both reasons on purpose. The excess
                    # is published so the reasons are read as an attribution of
                    # the wait and not as a partition of it.
                    "overlapping_attempt_ms": owner["segment_overlapping_attempt_ms"]["binding"],
                    "by_reason_ms": dict(sorted(reason_totals.items())),
                }

    def summary(values):
        if not values:
            return {"count": 0, "min": None, "mean": None, "max": None}
        return {
            "count": len(values),
            "min": min(values),
            "mean": round(sum(values) / len(values), 4),
            "max": max(values),
        }

    def published(name, value):
        evidence = _OWNER_SEGMENT_EVIDENCE[value["source"]]
        result = {
            "duration_ms": (
                value["duration_ms"]
                if value.get("seconds") is None
                else distribution(value["seconds"])
            ),
            "sample_count": value["sample_count"],
            "source": value["source"],
            "evidence": evidence,
            "additive": evidence == "exclusive",
        }
        if value.get("superseded") not in (None, "not_observed"):
            result["superseded_source"] = value["superseded"]
        includes = _OWNER_SEGMENT_INCLUDES.get(value["source"], {}).get(name)
        if includes:
            result["includes"] = list(includes)
        return result

    published_segments = {name: published(name, value) for name, value in segments.items()}
    return {
        "schema_version": COMMAND_STAGE_SCHEMA_VERSION,
        "capacity_events": events_seen,
        "segments": published_segments,
        "decomposition": {
            "preferred_source": "command_stage",
            "sources": sorted({value["source"] for value in published_segments.values()}),
            "segments_are_additive": all(
                value["additive"]
                for value in published_segments.values()
                if value["source"] != "not_observed"
            ),
            "scope": (
                "Only command_stage segments are exclusive and may be summed. "
                "stream_capacity_event preparation already contains binding and its stream "
                "already contains upstream, so adding those four together counts the same "
                "wall time twice; such a decomposition is published with additive=false. "
                "A segment with source=not_observed has no evidence here and is not zero."
            ),
        },
        "binding_reasons": {
            "by_reason": binding_reasons,
            "totals": binding_totals,
            "scope": (
                "Durations from reason_ms for each binding interval; a dominant label alone "
                "does not measure attribution. Missing breakdowns remain unattributed. "
                "Command-stage "
                "evidence only. unattributed_ms is wait no reason claimed; "
                "overlapping_attempt_ms is wait credited to more than one reason because "
                "two attempts ran on the same call. These are an attribution of the wait, "
                "not a partition of it."
            ),
        },
        "rejections": {
            "total": rejections["total"],
            "by_reason": dict(rejections["by_reason"]),
            "by_capacity_phase": dict(rejections["by_capacity_phase"]),
            "by_workload_phase": dict(rejections["by_workload_phase"]),
        },
        "at_rejection": {name: summary(values) for name, values in at_rejection.items()},
        "by_workload_phase": {
            name: {
                "capacity_samples": bucket["samples"],
                **{key: summary(bucket[key]) for key in at_rejection},
            }
            for name, bucket in sorted(observed.items())
        },
        "workload_windows": {
            name: {"start": round(low, 3), "end": round(high, 3)}
            for name, (low, high) in sorted(windows.items(), key=lambda item: item[1][0])
        },
        "scope": (
            "at_rejection values are samples taken at the instant of each refusal and are "
            "not time averages; by_workload_phase covers every observed stream-capacity "
            "event in that window. Segments with source=not_observed have no evidence in "
            "this input and are not zero milliseconds."
        ),
    }


def summarize_phases(rows):
    pairs = {
        "chat_complete_to_received": ("chat_completed_at", "api_received_at"),
        "chat_complete_to_state": ("chat_completed_at", "api_state_applied_at"),
        "received_to_state": ("api_received_at", "api_state_applied_at"),
        "received_to_settlement": ("api_received_at", "api_settled_at"),
        "ready_to_settlement": ("ready_at", "api_settled_at"),
        "settlement_to_ack": ("api_settled_at", "api_acknowledged_at"),
    }
    series = {name: [] for name in pairs}
    for row in rows:
        times = {
            key: datetime.fromisoformat(value)
            for key, value in row.items()
            if key.endswith("_at") and value is not None
        }
        if "api_received_at" in times and "api_state_applied_at" in times:
            times["ready_at"] = max(times["api_received_at"], times["api_state_applied_at"])
        for name, (start, end) in pairs.items():
            if start in times and end in times:
                series[name].append((times[end] - times[start]).total_seconds())
    return {
        name: {
            "latency_ms": distribution(values),
            "missing": len(rows) - len(values),
            "negative": sum(value < 0 for value in values),
        }
        for name, values in series.items()
    }


def collect_database_phases(runtime_path, output):
    """Read only the disposable databases while execute() still owns them.

    Applied RUN_STATE receipts survive ACK without payload. Join their exact
    version/digest to the terminal projection; do not mistake an earlier ACTIVE
    snapshot for terminal application. No token, payload, member or DSN is exported.
    """
    from scripts.capacity.audit import _connection
    from scripts.capacity.runtime import private_json

    with _connection(runtime_path, "chat") as connection:
        chat = connection.execute("""
            SELECT run_id, operation_id, state AS chat_state,
                   completed_at AS chat_completed_at, acked_at AS chat_acked_at
            FROM runtime.lifecycle_commands
        """).fetchall()
    with _connection(runtime_path, "api") as connection:
        api = connection.execute("""
            SELECT f.run_id, f.lifecycle_operation_id AS operation_id, f.state AS api_state,
                   f.lifecycle_received_at AS api_received_at,
                   f.lifecycle_applied_at AS api_completion_applied_at,
                   f.completed_at AS api_settled_at,
                   f.lifecycle_acknowledged_at AS api_acknowledged_at,
                   e.applied_at AS api_state_applied_at
            FROM chat_run_finalization f
            LEFT JOIN chat_run_control_projection p ON p.run_id=f.run_id
                AND p.status IN ('COMPLETED','ABANDONED')
            LEFT JOIN chat_run_event_receipt e ON e.run_id=p.run_id AND e.job_id IS NULL
                AND e.state_version=p.state_version AND e.digest=p.state_digest
                AND e.state='applied'
            WHERE f.lifecycle_operation_id IS NOT NULL
        """).fetchall()
    joined = {(row["run_id"], row["operation_id"]): dict(row) for row in chat}
    for row in api:
        joined.setdefault((row["run_id"], row["operation_id"]), {}).update(row)
    rows = [
        {
            key: value.isoformat() if isinstance(value, datetime) else value
            for key, value in row.items()
        }
        for row in joined.values()
    ]
    private_json(
        output,
        {
            "rows": rows,
            "summary": summarize_phases(rows),
            "scope": (
                "Existing PostgreSQL-clock timestamps, read in separate read-only snapshots. "
                "API timestamps can precede locks/work/commit; these are signed recorded-stage "
                "offsets, not commit-visible phase latencies. State can precede inbox receipt. "
                "ready=max(received,state) omits any later turn/cursor prerequisite. "
                "No additional timing triggers or workload retries. Missing ACKs remain missing."
            ),
        },
    )


def _stream_capacity_events(root):
    """Read only the API telemetry rows this decomposition needs."""
    from scripts.capacity.telemetry import read_telemetry

    evidence = read_telemetry(root / "api.telemetry.jsonl")
    return [
        event for event in evidence["events"] if event.get("source") == "stream_capacity"
    ]


def rejection_evidence(root):
    from scripts.capacity.telemetry import read_telemetry

    result = {}
    for role in ("api", "chat"):
        evidence = read_telemetry(root / f"{role}.telemetry.jsonl")
        events = evidence["events"]  # The envelope itself is never scanned as events.
        reasons = Counter(
            event["reason"]
            for event in events
            if event.get("reason")
            in {
                "observer_capacity_full",
                "capacity_queue_full",
                "capacity_wait_expired",
                "binding_wait_capacity_full",
            }
        )
        names = Counter(
            event["event"]
            for event in events
            if event["event"].endswith(("_rejected", "_exceeded"))
        )
        # Existing Chat telemetry mirrors only selected events. Supplement with
        # actual structured log events; never infer zero from absent mirroring.
        log_names = Counter()
        log = root / f"{role}.log"
        malformed = 0
        if log.is_file():
            with log.open(errors="replace") as handle:
                for line in handle:
                    marker = line.find("{")
                    if marker < 0:
                        continue
                    try:
                        event = json.loads(line[marker:])
                    except ValueError:
                        malformed += 1
                        continue
                    name = event.get("event", "") if isinstance(event, dict) else ""
                    if isinstance(name, str) and name.endswith(("_rejected", "_exceeded")):
                        log_names[name] += 1
        result[role] = {
            "telemetry_ok": evidence["ok"],
            "telemetry_error_count": len(evidence["errors"]),
            "event_count": len(events),
            "capacity_reasons": dict(reasons),
            "telemetry_rejection_events": dict(names),
            "log_rejection_events": dict(log_names),
            "log_present": log.is_file(),
            "malformed_json_log_lines": malformed,
        }
    result["scope"] = (
        "Observed named events, whole run including preparation. Logs and telemetry overlap; "
        "do not sum them. Zero observed events does not establish complete admission coverage."
    )
    return result


# Where each role's command-stage sink lives, used only to ask whether a source
# tree has one at all. Reading a path is not importing it: this module still
# imports nothing from either application, so the frozen harness can be overlaid
# on a baseline tree without carrying instrumentation into it.
COMMAND_STAGE_SOURCE_MODULES = {
    "chat": "src/relationship_quest_chat/operations/command_stages.py",
    "api": "app/services/common/command_stages.py",
}

# Which launched capacity module carries which role, and the application
# entrypoint that has to drain that role's sink for the process to owe a file.
# scripts.capacity.chat_worker runs the assessment worker, which never touches
# the sink, so demanding evidence from it would report a silent process on every
# run and make the gate say nothing at all.
COMMAND_STAGE_PROCESS_ENTRYPOINTS = {
    "api_server": ("api", "app/main.py"),
    "chat_server": ("chat", "src/relationship_quest_chat/adapters/http/app.py"),
    "chat_worker": ("chat", "src/relationship_quest_chat/assessment_worker/__main__.py"),
}


def _drains_command_stages(path):
    """Whether this entrypoint's source drains the command-stage sink.

    Read as text, never imported, for the same reason the sink modules are only
    probed for existence: the frozen harness must stay overlayable on a baseline
    tree without carrying instrumentation into it.
    """
    try:
        source = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    # Either name is the entrypoint's own call into the sink. The synchronous
    # drain is what the first entrypoints called; the async stop-and-drain is
    # what they call now, and matching only the old name made the probe pass
    # by coincidence through an adjacent admission_phases line.
    return "command_stages" in source and (
        "drain_on_shutdown" in source or "stop_and_drain" in source
    )


def command_stage_expectation(*, chat, api, destinations=None, processes=None):
    """Declare every launched process whose source tree can produce evidence.

    A tree with no command-stage module cannot write a single row, so its silence
    is a property of that tree and not a failed drain. Declaring the expectation
    from the source is what stops the gate from demanding evidence a baseline was
    never able to write, and equally from excusing a revised process that simply
    did not write it.

    A process is expected only when its own entrypoint drains the sink. Naming
    the ones that do not, and why, keeps that exclusion auditable instead of
    silent.
    """
    roots = {"chat": Path(chat), "api": Path(api)}
    instrumented = {
        role: (roots[role] / relative).is_file()
        for role, relative in COMMAND_STAGE_SOURCE_MODULES.items()
    }
    expected, excluded = {}, {}
    for label, process in (processes or {}).items():
        module = process["script"].rsplit(".", 1)[-1]
        entrypoint = COMMAND_STAGE_PROCESS_ENTRYPOINTS.get(module)
        if entrypoint is None:
            excluded[label] = f"{module} is not a command-stage process"
            continue
        role, relative = entrypoint
        if not instrumented[role]:
            excluded[label] = f"the {role} tree has no command-stage sink"
            continue
        if not _drains_command_stages(roots[role] / relative):
            excluded[label] = f"{module} never drains the {role} sink"
            continue
        if not process.get("command_stage_file"):
            excluded[label] = f"{module} was launched with no evidence destination"
            continue
        expected[process["command_stage_file"]] = {
            "label": label, "role": role, "pid": process["pid"],
            "generation": process["generation"],
        }
    return {
        "roles": sorted(role for role, present in instrumented.items() if present),
        "instrumented": instrumented,
        "sources": {role: str(root) for role, root in roots.items()},
        "destinations": dict(destinations or {}),
        "processes": expected,
        "processes_owing_nothing": excluded,
        "scope": (
            "Processes listed here were launched from an instrumented tree; each owes its "
            "own evidence file and final marker with the recorded PID and role. A role that "
            "is absent has no such module, so its "
            "absence from the evidence is structural and is not a drain failure. "
            "processes_owing_nothing names every launched process that owes no file and "
            "why, so an exclusion is auditable rather than assumed."
        ),
    }


def read_command_stage_sources(root):
    """Read one evidence file per process, keeping them apart.

    Each process writes its own file, so a process that ended without a final
    marker can be named instead of being averaged into one count across all of
    them.
    """
    return {path.name: read_rows(path) for path in sorted(Path(root).glob("*command-stages.jsonl"))}


def artifact_summary(root, scenario):
    manifest = read_json(root / "manifest.json", {})
    directory = root / ("preparation" if scenario == "end100" else "results/normal-1000-probe")
    raw_path = directory / "requests.jsonl"
    rows = read_rows(raw_path)
    report_path = root / "end-probe.json" if scenario == "end100" else directory / "report.json"
    report = read_json(report_path, {})
    profile = manifest.get("profile", {})
    request_summary = summarize_requests(rows)
    # Declared by the run itself from the two source trees it launched. Without
    # it the gate can only check the evidence against itself, and says so.
    expectation = read_json(root / "command-stage-expectation.json")
    command_stage_sources = read_command_stage_sources(root)
    command_stage_rows = [row for source in command_stage_sources.values() for row in source]
    ends = [row for row in rows if row["operation"] in {"end", "repeat_end"}]
    starts = [row["started_monotonic"] for row in ends if "started_monotonic" in row]
    result = {
        "root": str(root),
        "raw_requests_present": raw_path.is_file(),
        "original_report_present": report_path.is_file(),
        "original_passed": report.get("passed", report.get("functional_passed")),
        "sources": {
            role: {
                "commit": manifest.get(f"source_{role}", {}).get("commit"),
                "dirty": bool(manifest.get(f"source_{role}", {}).get("status")),
            }
            for role in ("chat", "api")
        },
        "profile": profile,
        "configured_processes": manifest.get("processes"),
        "recorded_processes": list(read_json(root / "processes.json", {})),
        "requests": request_summary,
        "initialization_seconds": report.get("initialization_seconds"),
        "end_dispatch_spread_seconds": max(starts) - min(starts) if starts else None,
        "arrival": (
            "100 concurrent ends after sequential opening preparation; rate is unused"
            if scenario == "end100"
            else "paced mixed lifecycle arrivals; busy slots remain missed starts"
        ),
        "rejections": rejection_evidence(root),
        "cleanup": read_json(root / "cleanup.json"),
        "admission_phases": summarize_admission_phases(read_rows(root / "admission-phases.jsonl")),
        "command_stage_expectation": expectation,
        "command_stages": summarize_command_stages(
            sources=command_stage_sources,
            expected_roles=expectation.get("roles") if expectation else None,
            # A historical role-only declaration cannot certify process coverage.
            expected_processes=expectation.get("processes", {}) if expectation else {},
        ),
        "request_owner": summarize_request_owner(
            _stream_capacity_events(root),
            request_rows=rows,
            command_stage_rows=command_stage_rows,
        ),
        "database_phases": read_json(root / "completion-phases.json"),
        "database_phase_error": read_json(root / "completion-phases-error.json"),
        "hashes": {
            str(path.relative_to(root)): file_hash(path)
            for path in (
                root / "manifest.json",
                raw_path,
                report_path,
                directory / "schedule.json",
                root / "completion-phases.json",
            )
        },
    }
    if scenario == "normal1000":
        window = report.get("actual_dispatch_window_seconds")
        result["schedule"] = summarize_schedule(
            read_json(directory / "schedule.json", []),
            planned=int(profile.get("rate", 15) * profile.get("duration", 300)),
            window=window,
        )
        messages = sum(
            row["operation"] == "message" and row.get("phase") == "paced" for row in rows
        )
        result["paced_message_posts"] = messages
        result["paced_message_post_tps"] = messages / window if window else None
        result["dispatch_window_seconds"] = window
    elif result["initialization_seconds"] is None and starts:
        preparation = [
            row["started_monotonic"]
            for row in rows
            if row["operation"] not in {"end", "repeat_end"} and "started_monotonic" in row
        ]
        result["initialization_seconds"] = min(starts) - min(preparation) if preparation else None
        result["initialization_estimated_from_request_starts"] = True
    return result


def _evidence_sides(before, after):
    """Say, per role, which side of the A/B each piece of evidence exists on.

    A populated side compared against a structurally empty one is not a
    comparison. The baseline Chat tree has no command-stage module at all, so its
    Chat rows are absent by construction and that telemetry is revised-only
    diagnostic detail rather than a pass/fail input. Saying which side the
    evidence lives on is the difference between "this did not report" and "this
    could never report".
    """
    sides = {}
    for role in sorted(COMMAND_STAGE_SOURCE_MODULES):
        seen = {}
        for name, summary in (("baseline", before), ("current", after)):
            integrity = summary["command_stages"]["integrity"]
            expectation = summary.get("command_stage_expectation") or {}
            seen[name] = {
                "records": role in integrity["observed_roles"],
                "expected": role in integrity["expected_roles"],
                "instrumented": (expectation.get("instrumented") or {}).get(role),
                "processes": {
                    source: {
                        **process,
                        "present": bool(
                            integrity.get("sources", {}).get(source, {}).get("records")
                            or integrity.get("sources", {}).get(source, {}).get("drain_markers")
                        ),
                        "complete": (
                            source in integrity.get("sources", {})
                            and source not in integrity.get("sources_without_final_marker", [])
                            and source not in integrity.get("process_identity_mismatches", [])
                            and not integrity["sources"][source]["dropped"]
                            and not integrity["sources"][source]["write_failures"]
                        ),
                    }
                    for source, process in (expectation.get("processes") or {}).items()
                    if process["role"] == role
                },
            }
        both = seen["baseline"]["records"], seen["current"]["records"]
        side = {
            (True, True): "both",
            (False, True): "revised_only",
            (True, False): "baseline_only",
            (False, False): "neither",
        }[both]
        sides[role] = {
            **seen,
            "side": side,
            "comparable": side == "both",
            "structurally_revised_only": (
                side == "revised_only" and seen["baseline"]["instrumented"] is False
            ),
        }
    return {
        "command_stages": sides,
        "scope": (
            "comparable is true only where both sides produced evidence. Where a side has "
            "no sink in its source tree the difference is structural, not a result, and "
            "that role's telemetry is revised-only detail rather than an A/B input."
        ),
    }


def comparison(baseline, current, scenario):
    before, after = artifact_summary(baseline, scenario), artifact_summary(current, scenario)
    return {
        "schema_version": 1,
        "scenario": scenario,
        "percentile_method": "nearest rank ceil(n*p), milliseconds from raw elapsed seconds",
        "baseline": before,
        "current": after,
        "same_profile": before["profile"] == after["profile"],
        "evidence_sides": _evidence_sides(before, after),
        "end_p95_delta_ms": (
            after["requests"]["end_latency_ms"]["p95_ms"]
            - before["requests"]["end_latency_ms"]["p95_ms"]
            if before["requests"]["end_latency_ms"]["count"]
            and after["requests"]["end_latency_ms"]["count"]
            else None
        ),
        "caveats": [
            "Baseline end_latency_ms was seconds and used the next rank; "
            "recomputed raw values win.",
            "Baseline source revisions differ and have dirty trees; this is not a clean A/B.",
            "API, Chat, assessment workers and synthetic provider run on the host; PostgreSQL "
            "runs in Docker. No single application container or fixed CPU allocation is claimed.",
            "Preserves failures, missed starts and original verdicts; no new PASS is inferred.",
            "Missing phase evidence is unavailable, never zero. Raw artifacts may contain secrets; "
            "share only reviewed aggregate reports.",
            "Command-stage telemetry is compared side by side, never merged: a role whose sink "
            "exists on only one side is reported as revised-only detail and is not a gate.",
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--current", type=Path, required=True)
    parser.add_argument("--scenario", choices=("end100", "normal1000"), required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    from scripts.capacity.runtime import private_json

    try:
        private_json(args.output, comparison(args.baseline, args.current, args.scenario))
    except Exception as exc:
        print(json.dumps({"report_error": type(exc).__name__}))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
