"""Private append-only fixture progress; bounded reducer, no request bodies or tokens."""

from __future__ import annotations

import json
import math
import os
import time
from collections import Counter
from pathlib import Path

MAX_LINE = 16 * 1024
MAX_INFLIGHT = 8192
FIELDS = {
    "config": {"logical_calls", "actors", "action_rate", "scheduled_actions", "workload"},
    "phase": {"phase"},
    "arrival": {"phase", "outcome", "action"},
    "request_start": {"request_id", "phase", "operation"},
    "request_finish": {"request_id", "phase", "outcome", "ok"},
    "stream_open": {"request_id", "phase"},
    "stream_close": {"request_id", "phase"},
    "identity": {
        "request_id",
        "phase",
        "call_id",
        "api_turn_id",
        "client_message_id",
        "generation_job_id",
        "run_id",
        "generation_attempt",
        "turn_no",
        "status",
        "accepted",
        "end_expected",
        "terminal_event_id",
    },
    "verdict": {"phase", "verdict"},
}


class ProgressLedger:
    def __init__(self, path):
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        self.output = os.fdopen(fd, "w")
        self.sequence = self.request_sequence = 0

    def emit(self, kind, **fields):
        if kind not in FIELDS or set(fields) - FIELDS[kind]:
            raise ValueError("unsupported progress fields")
        if any(
            not isinstance(v, (str, int, float, bool, type(None)))
            or isinstance(v, str)
            and len(v) > 256
            for v in fields.values()
        ):
            raise ValueError("progress values must be bounded scalars")
        self.sequence += 1
        row = dict(seq=self.sequence, monotonic=time.monotonic(), kind=kind, **fields)
        self.output.write(json.dumps(row, allow_nan=False) + "\n")
        self.output.flush()

    def start(self, operation, phase):
        self.request_sequence += 1
        self.emit(
            "request_start", request_id=self.request_sequence, operation=operation, phase=phase
        )
        return self.request_sequence

    def finish(self, request_id, phase, outcome, ok):
        self.emit("request_finish", request_id=request_id, phase=phase, outcome=outcome, ok=ok)

    def identity(self, request_id, phase, values):
        self.emit(
            "identity",
            request_id=request_id,
            phase=phase,
            **{
                k: v for k, v in values.items() if k in FIELDS["identity"] - {"request_id", "phase"}
            },
        )

    def close(self):
        self.output.close()


def reduce_progress(path, *, termination="incomplete"):
    pending, streams = {}, set()
    request_counts, actions, schedule, phases = Counter(), Counter(), Counter(), {}
    config, verdicts = {}, {}
    phase_times, seen_phases = Counter(), set()
    last_time = phase_started = None
    last_phase, seq, last_request = None, 0, 0
    opened = closed = peak = identities = 0
    truncated, valid = False, True
    try:
        with Path(path).open("rb") as source:
            while raw := source.readline(MAX_LINE + 1):
                if len(raw) > MAX_LINE:
                    raise ValueError("oversized progress record")
                try:
                    row = json.loads(raw)
                except (ValueError, UnicodeError):
                    if not raw.endswith(b"\n") and not source.read(1):
                        truncated = True
                        break
                    raise ValueError("interior progress corruption") from None
                if (
                    not isinstance(row, dict)
                    or row.get("seq") != seq + 1
                    or row.get("kind") not in FIELDS
                    or set(row) - ({"seq", "monotonic", "kind"} | FIELDS[row["kind"]])
                ):
                    raise ValueError("invalid progress sequence/schema")
                required = (
                    {"request_id", "phase"}
                    if row["kind"] == "identity"
                    else FIELDS[row["kind"]] - {"workload"}
                    if row["kind"] == "config"
                    else FIELDS[row["kind"]]
                )
                if not required.issubset(row):
                    raise ValueError("missing progress fields")
                instant = row.get("monotonic")
                if (
                    type(row.get("seq")) is not int
                    or type(instant) not in (int, float)
                    or not math.isfinite(instant)
                    or instant < 0
                    or last_time is not None
                    and instant < last_time
                    or any(
                        not isinstance(v, (str, int, float, bool, type(None)))
                        or isinstance(v, str)
                        and len(v) > 256
                        or isinstance(v, float)
                        and not math.isfinite(v)
                        for v in row.values()
                    )
                ):
                    raise ValueError("invalid bounded scalar/time")
                last_time = instant
                seq += 1
                kind = row["kind"]
                phase = row.get("phase")
                rid = row.get("request_id")
                if phase is not None:
                    if not isinstance(phase, str) or len(phase) > 64:
                        raise ValueError("invalid phase")
                    seen_phases.add(phase)
                    if len(seen_phases) > 32:
                        raise ValueError("too many phases")
                if kind == "config":
                    if config or any(
                        type(row.get(k)) is not int or row[k] < 0
                        for k in ("logical_calls", "actors", "scheduled_actions")
                    ):
                        raise ValueError("invalid/duplicate config")
                    if type(row["action_rate"]) not in (int, float) or row["action_rate"] < 0:
                        raise ValueError("invalid action rate")
                    config = row
                elif kind == "phase":
                    if last_phase is not None:
                        phase_times[last_phase] += instant - phase_started
                    last_phase, phase_started = phase, instant
                elif kind == "arrival":
                    if row["outcome"] not in ("started", "busy") or row["action"] not in (
                        "message",
                        "end_retry",
                        "opening_retry",
                        "open_then_message",
                        "end",
                        "unsent_opening",
                        "unsent_ending",
                        "unsent_no_call",
                    ):
                        raise ValueError("invalid arrival")
                    schedule[row["outcome"]] += 1
                    actions[row["action"]] += 1
                elif kind == "request_start":
                    if type(rid) is not int or rid <= last_request or len(pending) >= MAX_INFLIGHT:
                        raise ValueError("invalid or excessive in-flight requests")
                    last_request = rid
                    pending[rid] = (phase, row["operation"])
                    request_counts["started"] += 1
                    request_counts["message_posts"] += row["operation"] == "message"
                elif kind == "request_finish":
                    if rid not in pending or pending[rid][0] != phase or rid in streams:
                        raise ValueError("unmatched finish or open stream")
                    if (
                        row["outcome"] not in ("completed", "cancelled")
                        or type(row["ok"]) is not bool
                        or row["outcome"] == "cancelled"
                        and row["ok"]
                    ):
                        raise ValueError("invalid finish outcome")
                    del pending[rid]
                    request_counts[row["outcome"]] += 1
                    if not row["ok"]:
                        request_counts["unsuccessful"] += 1
                elif kind == "stream_open":
                    if rid not in pending or rid in streams:
                        raise ValueError("invalid stream open")
                    streams.add(rid)
                    opened += 1
                    peak = max(peak, len(streams))
                elif kind == "stream_close":
                    if rid not in streams or pending[rid][0] != phase:
                        raise ValueError("invalid stream close")
                    streams.remove(rid)
                    closed += 1
                elif kind == "identity":
                    if type(rid) is not int or not 0 < rid <= last_request:
                        raise ValueError("identity lacks request start")
                    identities += 1
                elif kind == "verdict":
                    if phase not in ("workload", "cleanup", "audit", "overall") or row[
                        "verdict"
                    ] not in ("PASS", "FAIL", "INCOMPLETE"):
                        raise ValueError("invalid verdict")
                    if phase in verdicts:
                        raise ValueError("duplicate/contradictory verdict")
                    verdicts[phase] = row["verdict"]
        for phase, _ in pending.values():
            phases[phase] = phases.get(phase, 0) + 1
    except (OSError, ValueError, KeyError, TypeError):
        valid = False
    all_pass = all(verdicts.get(p) == "PASS" for p in ("workload", "cleanup", "audit", "overall"))
    overall = (
        "FAIL_TIMEOUT"
        if termination == "timeout"
        else "FAIL"
        if termination == "error" or not valid
        else "FAIL"
        if "FAIL" in verdicts.values()
        else "PASS"
        if (
            termination == "complete"
            and all_pass
            and not pending
            and not truncated
            and config.get("scheduled_actions", 0) > 0
            and sum(schedule.values()) == config["scheduled_actions"]
            and request_counts["started"] > 0
            and request_counts["cancelled"] == 0
        )
        else "INCOMPLETE"
    )
    return dict(
        workload_semantics=(
            config.get("workload", "mixed_lifecycle") if config else "unclassified_fixture"
        ),
        configuration={k: v for k, v in config.items() if k in FIELDS["config"]},
        evidence_valid=valid,
        truncated_tail=truncated,
        last_phase=last_phase,
        records=seq,
        phase_seconds=dict(phase_times),
        active_phase_observed_seconds=(
            last_time - phase_started if phase_started is not None else None
        ),
        identity_updates=identities,
        requests={
            **request_counts,
            "right_censored": len(pending),
            "censored_by_start_phase": phases,
        },
        schedule={
            **schedule,
            "planned_actions": dict(actions),
            "observed_opportunities": sum(schedule.values()),
            "not_yet_observed_opportunities": max(
                0, config.get("scheduled_actions", sum(schedule.values())) - sum(schedule.values())
            ),
        },
        client_http_streams=dict(
            live_at_last_record=len(streams), peak=peak, opened=opened, closed=closed
        ),
        server_sse_established=None,
        stream_scope="Client HTTP response contexts; not server SSE established connections",
        workload_verdict=verdicts.get("workload", "INCOMPLETE"),
        cleanup_verdict=verdicts.get("cleanup", "INCOMPLETE"),
        audit_verdict=verdicts.get("audit", "INCOMPLETE"),
        overall_verdict=overall,
    )


def write_partial(directory, *, termination):
    directory = Path(directory)
    result = reduce_progress(directory / "progress.jsonl", termination=termination)
    fd = os.open(directory / "partial-summary.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as out:
        json.dump(result, out, indent=2)
    return result
