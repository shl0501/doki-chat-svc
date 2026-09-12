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
    roles, dropped, drains = {}, 0, 0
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
        elif event == "admission_phase_open":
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
        for correlation, order in state["_orders"].items():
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
        "integrity": {
            "dropped": dropped,
            "drain_markers": drains,
            "ok": dropped == 0,
        },
        "links": dict(links),
        "roles": report_roles,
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


def artifact_summary(root, scenario):
    manifest = read_json(root / "manifest.json", {})
    directory = root / ("preparation" if scenario == "end100" else "results/normal-1000-probe")
    raw_path = directory / "requests.jsonl"
    rows = read_rows(raw_path)
    report_path = root / "end-probe.json" if scenario == "end100" else directory / "report.json"
    report = read_json(report_path, {})
    profile = manifest.get("profile", {})
    request_summary = summarize_requests(rows)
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


def comparison(baseline, current, scenario):
    before, after = artifact_summary(baseline, scenario), artifact_summary(current, scenario)
    return {
        "schema_version": 1,
        "scenario": scenario,
        "percentile_method": "nearest rank ceil(n*p), milliseconds from raw elapsed seconds",
        "baseline": before,
        "current": after,
        "same_profile": before["profile"] == after["profile"],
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
