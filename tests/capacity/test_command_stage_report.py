"""Offline correctness only: no listeners, Docker, database or load."""

import asyncio
import json
import threading
from pathlib import Path

import pytest

from relationship_quest_chat.operations import command_stages
from scripts.capacity.completion_measurement_report import (
    COMMAND_STAGE_ADDITIVE_PHASES,
    REQUEST_OWNER_SEGMENTS,
    summarize_command_stages,
    summarize_request_owner,
)

MS = 1_000_000


def opened(**overrides):
    row = {
        "schema_version": 1,
        "event": "command_stage_open",
        "role": "api",
        "phase": "dispatch_queue",
        "request_id": None,
        "call_id": 41,
        "run_id": None,
        "operation_id": None,
        "attempt": 1,
        "command_kind": "end",
        "reason": None,
        "started_ns": 0,
    }
    return {**row, **overrides}


def closed(**overrides):
    row = {
        **opened(),
        "event": "command_stage",
        "ended_ns": 10 * MS,
        "outcome": "ok",
    }
    return {**row, **overrides}


def fixture_rows():
    """10ms and 30ms spans, one missing end, one attempt mismatch."""
    return [
        opened(started_ns=0),
        closed(started_ns=0, ended_ns=10 * MS),
        opened(started_ns=100 * MS),
        closed(started_ns=100 * MS, ended_ns=130 * MS),
        opened(started_ns=200 * MS),
        opened(started_ns=300 * MS, attempt=1),
        closed(started_ns=300 * MS, attempt=2, ended_ns=1_000 * MS),
    ]


def drain(dropped, *, final=False):
    return {
        "schema_version": 1,
        "event": "command_stage_drain",
        "role": "api",
        "records": 7,
        "dropped": dropped,
        "final": final,
    }


def test_fixture_keeps_two_valid_samples_and_reports_the_rest_as_errors():
    phase = summarize_command_stages(fixture_rows())["roles"]["api"]["phases"]["dispatch_queue"]
    assert phase["sample_count"] == 2
    assert phase["duration_ms"]["p95_ms"] == 30.0
    assert phase["duration_ms"]["p50_ms"] == 10.0
    assert phase["missing_count"] == 1
    assert phase["invalid_count"] == 1
    assert phase["invalid"]["attempt_mismatch"] == 1


def test_missing_end_never_becomes_a_zero_millisecond_sample():
    rows = [row for row in fixture_rows() if row["started_ns"] != 300 * MS]
    phase = summarize_command_stages(rows)["roles"]["api"]["phases"]["dispatch_queue"]
    assert phase["sample_count"] == 2 and phase["missing_count"] == 1
    assert phase["duration_ms"]["p50_ms"] == 10.0
    assert phase["duration_ms"]["count"] == 2


# Captured verbatim from the API sink, which lives in the other repository, by
# running the same call order `run_one_due` uses:
#
#   c.bind()
#   with c.phase("dispatch_queue"):
#       with c.nested("runner_wait", reason="lifecycle_execution"): pass
#   with c.phase("dispatch_claim"):
#       c.rebind(run_id="run-77", operation_id="op-77", attempt=2)
#
# The API test `test_dispatch_claim_publishes_the_shape_the_reducer_pairs_on`
# asserts the producing side still emits exactly this shape.
API_DISPATCH_CLAIM_ROWS = [
    {"schema_version": 1, "role": "api", "request_id": None, "call_id": None,
     "run_id": None, "operation_id": None, "attempt": None,
     "event": "command_stage_open", "phase": "dispatch_queue", "command_kind": None,
     "reason": None, "started_ns": 905511523248375},
    {"schema_version": 1, "role": "api", "request_id": None, "call_id": None,
     "run_id": None, "operation_id": None, "attempt": None,
     "event": "command_stage_nested_open", "started_ns": 905511523252541,
     "span": "runner_wait", "parent_phase": "dispatch_queue",
     "reason": "lifecycle_execution", "segment": None},
    {"schema_version": 1, "role": "api", "request_id": None, "call_id": None,
     "run_id": None, "operation_id": None, "attempt": None,
     "event": "command_stage_nested", "started_ns": 905511523252541,
     "ended_ns": 905511523254708, "outcome": "ok", "span": "runner_wait",
     "parent_phase": "dispatch_queue", "reason": "lifecycle_execution",
     "segment": None},
    {"schema_version": 1, "event": "command_stage", "role": "api",
     "request_id": None, "call_id": None, "run_id": None, "operation_id": None,
     "attempt": None, "learned": {}, "phase": "dispatch_queue",
     "command_kind": None, "reason": None, "started_ns": 905511523248375,
     "ended_ns": 905511523259000, "outcome": "ok"},
    {"schema_version": 1, "role": "api", "request_id": None, "call_id": None,
     "run_id": None, "operation_id": None, "attempt": None,
     "event": "command_stage_open", "phase": "dispatch_claim", "command_kind": None,
     "reason": None, "started_ns": 905511523260750},
    {"schema_version": 1, "event": "command_stage", "role": "api",
     "request_id": None, "call_id": None, "run_id": None, "operation_id": None,
     "attempt": 2, "learned": {"run_id": "run-77", "operation_id": "op-77",
                               "attempt": 2},
     "phase": "dispatch_claim", "command_kind": None, "reason": None,
     "started_ns": 905511523260750, "ended_ns": 905511523265166, "outcome": "ok"},
]


def test_real_api_dispatch_claim_rows_keep_their_sample():
    """A claim learns its attempt after its span opened; that is not a mismatch.

    `run_one_due` binds nothing, opens `dispatch_claim`, then rebinds the claim's
    attempt inside it. Treating that as an attempt mismatch discarded every
    production claim sample, which is the one phase measuring claim time.
    """
    report = summarize_command_stages(API_DISPATCH_CLAIM_ROWS)["roles"]["api"]
    claim = report["phases"]["dispatch_claim"]
    assert claim["sample_count"] == 1
    assert claim["invalid_count"] == 0
    assert claim["adopted_attempt"] == 1
    assert claim["duration_ms"]["p50_ms"] == pytest.approx(0.004, abs=0.001)
    assert report["phases"]["dispatch_queue"]["sample_count"] == 1
    assert report["nested"]["runner_wait"]["sample_count"] == 1
    assert report["nested"]["runner_wait"]["parent_phases"] == {"dispatch_queue": 1}


def test_two_differing_non_null_attempts_are_still_a_mismatch():
    """Adoption must not hide an open and a close from two different tries."""
    rows = [opened(started_ns=0, attempt=1), closed(started_ns=0, ended_ns=10 * MS, attempt=2)]
    phase = summarize_command_stages(rows)["roles"]["api"]["phases"]["dispatch_queue"]
    assert phase["sample_count"] == 0
    assert phase["invalid"]["attempt_mismatch"] == 1


def test_a_null_attempt_at_both_ends_is_neither_adopted_nor_a_mismatch():
    rows = [
        opened(started_ns=0, attempt=None),
        closed(started_ns=0, ended_ns=10 * MS, attempt=None),
    ]
    phase = summarize_command_stages(rows)["roles"]["api"]["phases"]["dispatch_queue"]
    assert phase["sample_count"] == 1 and phase["adopted_attempt"] == 0
    assert phase["invalid_count"] == 0


def test_duplicate_close_and_orphan_close_are_aggregation_errors():
    rows = fixture_rows() + [
        closed(started_ns=0, ended_ns=10 * MS),
        closed(started_ns=900 * MS, ended_ns=905 * MS),
    ]
    phase = summarize_command_stages(rows)["roles"]["api"]["phases"]["dispatch_queue"]
    assert phase["invalid"]["duplicate_close"] == 1
    assert phase["invalid"]["orphan_close"] == 1
    assert phase["sample_count"] == 2


def test_negative_interval_is_invalid_rather_than_clamped():
    rows = [opened(started_ns=10 * MS), closed(started_ns=10 * MS, ended_ns=5 * MS)]
    phase = summarize_command_stages(rows)["roles"]["api"]["phases"]["dispatch_queue"]
    assert phase["sample_count"] == 0 and phase["invalid"]["negative_interval"] == 1
    assert phase["duration_ms"]["p95_ms"] is None


def test_same_started_ns_in_two_roles_stays_in_its_own_process_axis():
    rows = [
        opened(role="api", started_ns=0),
        closed(role="api", started_ns=0, ended_ns=10 * MS),
        opened(role="chat", phase="execution_run", started_ns=0),
        closed(role="chat", phase="execution_run", started_ns=0, ended_ns=500 * MS),
    ]
    report = summarize_command_stages(rows)
    assert report["roles"]["api"]["phases"]["dispatch_queue"]["duration_ms"]["p50_ms"] == 10.0
    assert report["roles"]["chat"]["phases"]["execution_run"]["duration_ms"]["p50_ms"] == 500.0
    assert "never subtracted" in report["time_axis"]


def test_a_phase_that_belongs_to_the_other_role_is_not_silently_accepted():
    rows = [
        opened(role="chat", phase="dispatch_queue", started_ns=0),
        closed(role="chat", phase="dispatch_queue", started_ns=0, ended_ns=10 * MS),
    ]
    report = summarize_command_stages(rows)
    assert report["roles"]["chat"]["phases"]["dispatch_queue"]["invalid"]["unknown_phase"] == 2
    assert report["roles"]["chat"]["phases"]["dispatch_queue"]["sample_count"] == 0


def test_dropped_records_fail_the_integrity_gate():
    """Recorded loss fails; a marker that is not final leaves the tail unknown."""
    clean = summarize_command_stages(fixture_rows() + [drain(0, final=True)])
    assert clean["integrity"]["status"] == "ok" and clean["integrity"]["ok"] is True
    assert clean["integrity"]["dropped"] == 0 and clean["integrity"]["final_markers"] == 1
    lossy = summarize_command_stages(fixture_rows() + [drain(7, final=True)])
    assert lossy["integrity"]["dropped"] == 7
    assert lossy["integrity"]["status"] == "failed" and lossy["integrity"]["ok"] is False
    unfinished = summarize_command_stages(fixture_rows() + [drain(0)])
    assert unfinished["integrity"]["status"] == "incomplete"
    assert unfinished["integrity"]["sources_without_final_marker"] == ["rows"]


def test_nested_spans_are_reported_apart_from_the_phase_that_opened_them():
    """A parent and its own child must never be summed into one duration."""
    rows = [
        opened(phase="dispatch_claim", started_ns=0),
        closed(phase="dispatch_claim", started_ns=0, ended_ns=30 * MS),
        {
            **opened(),
            "event": "command_stage_nested_open",
            "span": "db_pool_wait",
            "parent_phase": "dispatch_claim",
            "segment": None,
            "started_ns": 1 * MS,
        },
        {
            **closed(),
            "event": "command_stage_nested",
            "span": "db_pool_wait",
            "parent_phase": "dispatch_claim",
            "segment": None,
            "started_ns": 1 * MS,
            "ended_ns": 6 * MS,
            "permit_ns": 3 * MS,
        },
    ]
    report = summarize_command_stages(rows)["roles"]["api"]
    assert report["phases"]["dispatch_claim"]["duration_ms"]["p50_ms"] == 30.0
    assert report["nested"]["db_pool_wait"]["duration_ms"]["p50_ms"] == 5.0
    assert report["nested"]["db_pool_wait"]["parent_phases"] == {"dispatch_claim": 1}
    assert report["nested"]["db_pool_wait"]["permit_observed"] == 1
    assert "db_pool_wait" not in report["phases"]


def test_deadline_records_show_a_budget_refreshed_on_every_attempt():
    rows = [
        {
            "schema_version": 1,
            "event": "command_stage_deadline",
            "role": "api",
            "call_id": 41,
            "attempt": attempt,
            "command_kind": "end",
            "absolute_deadline_ns": 0,
            "first_request_ns": None,
            "budget_seconds": 45.0,
            "budget_scope": "attempt",
        }
        for attempt in (1, 2, 3)
    ]
    deadlines = summarize_command_stages(rows)["roles"]["api"]["deadlines"]
    assert deadlines["records"] == 3
    assert deadlines["refreshed_per_attempt"] is True
    assert deadlines["absolute_deadline_known"] == 0
    assert deadlines["budget_scopes"] == {"attempt": 3}


def test_a_wall_clock_due_time_is_labelled_and_kept_apart_from_a_commit():
    rows = [
        {
            "schema_version": 1, "event": "command_stage_readiness", "role": "api",
            "due_at_source": "database_default_now", "eligible_observed_ns": 5 * MS,
            "ready_commit_ns": None, "due_age_ms": 12.0, "command_kind": "end",
        },
        {
            "schema_version": 1, "event": "command_stage_readiness", "role": "chat",
            "due_at_source": "committed_transition", "eligible_observed_ns": None,
            "ready_commit_ns": 9 * MS, "reason": "assessment",
        },
    ]
    report = summarize_command_stages(rows)
    assert report["roles"]["api"]["readiness"] == {"database_default_now": 1}
    assert report["roles"]["api"]["ready_transition_commits"] == {}
    assert report["roles"]["chat"]["ready_transition_commits"] == {"assessment": 1}
    assert "not an observation" in report["due_at_axis"]


def test_execution_queue_closes_when_the_permit_is_granted():
    """It must not span the claim and the runs that follow it.

    The drain consumer waits for a runner permit, then the executor does the work.
    If `execution_queue` stayed open across that work it would contain
    `execution_claim` and every `execution_run`, and summing the phases of one
    command would count the same wall time twice.
    """
    command_stages.reset()
    try:
        command_stages.bind()
        command_stages.begin_runner_wait(reason="lifecycle")
        command_stages.runner_acquired()
        queue_end = [
            row for row in command_stages.snapshot()["records"]
            if row["event"] == "command_stage" and row["phase"] == "execution_queue"
        ][0]["ended_ns"]
        # The batch runs after the permit is in hand.
        command_stages.bind(operation_id="op-1", attempt=1)
        with command_stages.phase("execution_claim"):
            pass
        with command_stages.phase("execution_run"):
            pass
        rows = command_stages.drain()
    finally:
        command_stages.reset()
    report = summarize_command_stages(rows)["roles"]["chat"]
    assert report["phases"]["execution_queue"]["sample_count"] == 1
    assert report["nested"]["runner_wait"]["parent_phases"] == {"execution_queue": 1}
    later = [
        row["started_ns"] for row in rows
        if row["event"] == "command_stage_open"
        and row["phase"] in ("execution_claim", "execution_run")
    ]
    assert later and all(queue_end <= start for start in later)


def test_a_permit_never_observed_leaves_a_missing_end_rather_than_a_guess():
    command_stages.reset()
    try:
        command_stages.bind()
        command_stages.begin_runner_wait(reason="lifecycle")
        command_stages.discard_runner_wait()
        rows = command_stages.drain()
    finally:
        command_stages.reset()
    report = summarize_command_stages(rows)["roles"]["chat"]
    assert report["phases"]["execution_queue"]["sample_count"] == 0
    assert report["phases"]["execution_queue"]["missing_count"] == 1
    assert report["nested"]["runner_wait"]["missing_count"] == 1


def test_the_chat_sink_writes_its_ring_to_the_configured_destination(tmp_path):
    """Chat rows only reach a report if something drains the ring on shutdown."""
    destination = tmp_path / "command-stages.jsonl"
    command_stages.reset()
    try:
        command_stages.bind(operation_id="op-1", attempt=1)
        with command_stages.phase("execution_run"):
            pass
        import os

        os.environ["COMMAND_STAGE_LOG"] = str(destination)
        try:
            written = command_stages.drain_on_shutdown()
        finally:
            del os.environ["COMMAND_STAGE_LOG"]
    finally:
        command_stages.reset()
    assert written == 2
    rows = [json.loads(line) for line in destination.read_text().splitlines()]
    report = summarize_command_stages(rows)
    assert report["roles"]["chat"]["phases"]["execution_run"]["sample_count"] == 1
    assert report["integrity"]["status"] == "ok" and report["integrity"]["ok"] is True
    # The shutdown drain is the one that says the evidence is complete.
    assert report["integrity"]["final_markers"] == 1


def test_the_chat_lifespan_drains_both_diagnostic_sinks_on_shutdown():
    """A sink with no caller writes nothing, so the wiring itself is asserted."""
    source = Path("src/relationship_quest_chat/adapters/http/app.py").read_text()
    lifespan = source.split("async def _lifespan", 1)[1].split("\napp = FastAPI", 1)[0]
    assert "drain_on_shutdown()" in lifespan
    assert "command_stages" in lifespan and "admission_phases" in lifespan


def test_a_chat_span_carries_the_attempt_of_the_claim_that_ran_it():
    command_stages.reset()
    try:
        for attempt in (1, 2):
            command_stages.bind(operation_id="op-1", attempt=attempt)
            with command_stages.phase("execution_run"):
                pass
        rows = command_stages.drain()
    finally:
        command_stages.reset()
    attempts = [row["attempt"] for row in rows if row["event"] == "command_stage"]
    assert attempts == [1, 2]
    report = summarize_command_stages(rows)["roles"]["chat"]
    assert report["phases"]["execution_run"]["sample_count"] == 2
    assert report["phases"]["execution_run"]["invalid_count"] == 0


def test_live_chat_sink_rows_reduce_without_translation():
    command_stages.reset()
    try:
        command_stages.bind(run_id="run-1", operation_id="op-1")
        with command_stages.phase("execution_claim"):
            pass
        with pytest.raises(TimeoutError):
            with command_stages.phase("execution_run"):
                raise TimeoutError
        command_stages.note_ready_wait("assessment")
        assert command_stages.close_ready_wait() is True
        command_stages.link(call_id=41)
        rows = [json.loads(json.dumps(row)) for row in command_stages.drain()]
    finally:
        command_stages.reset()
    report = summarize_command_stages(rows)
    phases = report["roles"]["chat"]["phases"]
    assert phases["execution_claim"]["sample_count"] == 1
    assert phases["execution_run"]["outcomes"] == {"timeout": 1}
    assert phases["ready_wait"]["sample_count"] == 1
    assert phases["ready_wait"]["reasons"] == {"assessment": 1}
    assert report["links"] == {
        "records": 1, "learned_request_id": 0, "learned_call_id": 1,
        "learned_run_id": 0, "learned_operation_id": 0, "learned_attempt": 0,
    }
    # Rows taken straight from the ring have no drain marker behind them, so the
    # drop count is unknown and the gate refuses to call the evidence complete.
    assert report["integrity"]["status"] == "incomplete"
    assert report["integrity"]["records"] > 0


def test_a_wait_closed_by_another_process_stays_missing_instead_of_guessing():
    """Only the process that recorded the wait start may close that interval.

    The interval is still never invented across processes. What changed is that
    the wait now announces itself when it begins, so a wait nobody closes is
    visible as a missing end instead of leaving no trace at all. The earlier
    shape produced neither a sample nor a missing entry, and a pending wait was
    therefore indistinguishable from a wait that never happened.
    """
    command_stages.reset()
    try:
        command_stages.bind(operation_id="op-1")
        command_stages.note_ready_wait("generation")
        command_stages.bind(operation_id="op-2")
        assert command_stages.close_ready_wait() is False
        assert command_stages.pending_ready_waits() == 1
        rows = command_stages.drain()
    finally:
        command_stages.reset()
    ready = [row for row in rows if row.get("phase") == "ready_wait"]
    assert [row["event"] for row in ready] == ["command_stage_open"]
    assert ready[0]["operation_id"] == "op-1" and ready[0]["attempt"] is None
    # No terminal record exists, so the reducer reports one missing end and no
    # duration sample at all.
    chat = summarize_command_stages(rows)["roles"]["chat"]["phases"]["ready_wait"]
    assert chat["missing_count"] == 1 and chat["sample_count"] == 0


def test_chat_sink_reports_dropped_records_when_the_ring_is_full(monkeypatch):
    command_stages.reset()
    monkeypatch.setattr(command_stages, "_CAPACITY", 4)
    monkeypatch.setattr(command_stages, "_records", type(command_stages._records)(maxlen=4))
    try:
        command_stages.bind(run_id="run-1")
        for _ in range(3):
            with command_stages.phase("execution_run"):
                pass
        assert command_stages.dropped() == 2
    finally:
        command_stages.reset()


def test_an_unknown_identity_field_or_reason_is_rejected_at_the_source():
    command_stages.reset()
    try:
        with pytest.raises(ValueError):
            command_stages.bind(member_id=1)
        with pytest.raises(ValueError):
            command_stages.note_ready_wait("private-reason")
        with pytest.raises(ValueError):
            with command_stages.phase("private-run-id"):
                pass
        assert "private" not in json.dumps(command_stages.snapshot())
    finally:
        command_stages.reset()


def capacity_event(**overrides):
    row = {
        "event": "api.capacity.event",
        "source": "stream_capacity",
        "phase": "preparation",
        "request_owners": 100,
        "binding_waiters": 90,
        "active_streams": 5,
        "duration_ms": 0.004,
        "outcome": "rejected",
        "reason": "request_owner_capacity_full",
        "capacityAtMonotonicSeconds": 500.0,
    }
    return {**row, **overrides}


def request_row(phase, started, elapsed=1.0):
    return {"operation": "message", "phase": phase, "started_monotonic": started,
            "elapsed": elapsed, "ok": True}


def test_request_owner_rejections_split_into_initialization_paced_and_cleanup():
    events = [
        capacity_event(capacityAtMonotonicSeconds=110.0),
        capacity_event(capacityAtMonotonicSeconds=310.0),
        capacity_event(capacityAtMonotonicSeconds=320.0),
        capacity_event(capacityAtMonotonicSeconds=610.0),
    ]
    requests = [
        request_row("initialization", 100.0, 100.0),
        request_row("paced", 300.0, 200.0),
        request_row("cleanup", 600.0, 50.0),
    ]
    report = summarize_request_owner(events, request_rows=requests)
    assert report["rejections"]["total"] == 4
    assert report["rejections"]["by_workload_phase"] == {
        "initialization": 1, "paced": 2, "cleanup": 1
    }
    assert report["rejections"]["by_capacity_phase"] == {"preparation": 4}


def test_occupancy_at_a_rejection_is_a_sample_not_a_time_average():
    """74 binding waiters at a refusal is what that instant looked like."""
    events = [
        capacity_event(capacityAtMonotonicSeconds=310.0, binding_waiters=99),
        capacity_event(capacityAtMonotonicSeconds=320.0, binding_waiters=49),
        capacity_event(
            capacityAtMonotonicSeconds=330.0, outcome="promoted", reason=None,
            binding_waiters=1, duration_ms=250.0, phase="binding",
        ),
    ]
    requests = [request_row("paced", 300.0, 200.0)]
    report = summarize_request_owner(events, request_rows=requests)
    assert report["at_rejection"]["binding_waiters"] == {
        "count": 2, "min": 49, "mean": 74.0, "max": 99
    }
    assert report["by_workload_phase"]["paced"]["binding_waiters"]["mean"] == 49.6667
    assert report["by_workload_phase"]["paced"]["capacity_samples"] == 3
    assert "not time averages" in report["scope"]


def test_a_refusal_is_counted_and_never_becomes_a_segment_duration_sample():
    report = summarize_request_owner([capacity_event(duration_ms=0.004)])
    assert report["rejections"]["total"] == 1
    assert report["segments"]["preparation"]["sample_count"] == 0
    assert report["segments"]["preparation"]["duration_ms"]["p95_ms"] is None


def test_segments_without_evidence_are_not_observed_rather_than_zero():
    events = [
        capacity_event(phase=phase, outcome="promoted", reason=None, duration_ms=duration)
        for phase, duration in (("preparation", 120.0), ("binding", 7000.0), ("stream", 1400.0))
    ]
    report = summarize_request_owner(events)
    assert report["segments"]["binding"]["duration_ms"]["p50_ms"] == 7000.0
    assert report["segments"]["binding"]["source"] == "stream_capacity_event"
    for name in ("upstream", "cleanup"):
        assert report["segments"][name]["sample_count"] == 0
        assert report["segments"][name]["source"] == "not_observed"
        assert report["segments"][name]["duration_ms"]["p50_ms"] is None
    assert "not zero milliseconds" in report["scope"]


def owner_span(segment, *, started_ns, ended_ns, reason=None, role="api", reason_ms=None):
    """One request_owner nested span, in the shape the API sink writes."""
    row = {
        "schema_version": 1,
        "role": role,
        "request_id": "req-1",
        "call_id": 41,
        "run_id": None,
        "operation_id": None,
        "attempt": None,
        "span": "request_owner",
        "parent_phase": None,
        "reason": reason,
        "segment": segment,
        "started_ns": started_ns,
    }
    return [
        {**row, "event": "command_stage_nested_open"},
        {**row, "event": "command_stage_nested", "ended_ns": ended_ns, "outcome": "ok",
         **({"reason_ms": reason_ms} if reason_ms is not None else {})},
    ]


def test_measured_owner_segments_are_preferred_over_the_inclusive_legacy_events():
    """A 100ms ownership must not be decomposed into 150ms of segments.

    The legacy capacity events carry preparation with binding already inside it
    and stream with upstream already inside it. Preferring them and then adding
    the measured binding and upstream beside them counted the same wall clock
    twice: preparation=30 + binding=20 + upstream=30 + stream=70 for a lifetime
    of 100.
    """
    legacy = [
        capacity_event(phase="preparation", outcome="promoted", reason=None, duration_ms=50.0),
        capacity_event(phase="stream", outcome="promoted", reason=None, duration_ms=100.0),
    ]
    measured = (
        owner_span("preparation", started_ns=0, ended_ns=30 * MS)
        + owner_span("binding", started_ns=30 * MS, ended_ns=50 * MS, reason="session_http")
        + owner_span("upstream", started_ns=50 * MS, ended_ns=80 * MS)
        + owner_span("stream", started_ns=80 * MS, ended_ns=100 * MS)
    )
    report = summarize_request_owner(legacy, command_stage_rows=measured)
    segments = report["segments"]
    for name in ("preparation", "binding", "upstream", "stream"):
        assert segments[name]["source"] == "command_stage", name
        assert segments[name]["evidence"] == "exclusive" and segments[name]["additive"] is True
    # The exclusive intervals add up to the ownership they came from.
    total = sum(segments[name]["duration_ms"]["max_ms"] for name in REQUEST_OWNER_SEGMENTS
                if segments[name]["sample_count"])
    assert total == 100.0
    # The legacy evidence is not discarded; it is named as what it replaced.
    assert segments["preparation"]["superseded_source"] == "stream_capacity_event"
    assert report["decomposition"]["segments_are_additive"] is True


def test_legacy_only_segments_are_published_as_an_inclusive_fallback():
    """Without measured intervals the legacy ones stand, but not as additive."""
    legacy = [
        capacity_event(phase=phase, outcome="promoted", reason=None, duration_ms=duration)
        for phase, duration in (("preparation", 50.0), ("stream", 100.0))
    ]
    report = summarize_request_owner(legacy)
    preparation = report["segments"]["preparation"]
    assert preparation["source"] == "stream_capacity_event"
    assert preparation["evidence"] == "inclusive_fallback" and preparation["additive"] is False
    assert preparation["includes"] == ["binding"]
    assert report["segments"]["stream"]["includes"] == ["upstream"]
    assert report["decomposition"]["segments_are_additive"] is False


def test_binding_reasons_and_unattributed_time_survive_the_reduction():
    """R03 measured why an owner waited; the summary has to keep saying so."""
    measured = (
        owner_span("binding", started_ns=0, ended_ns=100 * MS, reason="session_due",
                   reason_ms={"session_due": 100.0})
        + owner_span("binding", started_ns=200 * MS, ended_ns=240 * MS,
                     reason="previous_call_barrier", reason_ms={"previous_call_barrier": 40.0})
        + owner_span("binding", started_ns=300 * MS, ended_ns=360 * MS)
    )
    report = summarize_request_owner([], command_stage_rows=measured)
    reasons = report["binding_reasons"]
    assert reasons["by_reason"]["session_due"]["p50_ms"] == 100.0
    assert reasons["by_reason"]["previous_call_barrier"]["p50_ms"] == 40.0
    assert reasons["totals"]["binding_ms"] == 200.0
    assert reasons["totals"]["attributed_ms"] == 140.0
    # The 60ms span carried no reason, so it is unattributed rather than being
    # folded into whichever reason happened to be largest.
    assert reasons["totals"]["unattributed_ms"] == 60.0
    assert reasons["totals"]["overlapping_attempt_ms"] == 0.0


def test_distinct_request_owners_have_separate_binding_intervals():
    """Overlapping owners are two intervals, not excess within one owner."""
    measured = (
        owner_span("binding", started_ns=0, ended_ns=100 * MS, reason="session_http",
                   reason_ms={"session_http": 100.0})
        + owner_span("binding", started_ns=0, ended_ns=100 * MS, reason="identity_lookup",
                     reason_ms={"identity_lookup": 100.0})
    )
    rows = []
    for index, row in enumerate(measured):
        # Distinct keys so both spans pair instead of colliding.
        rows.append({**row, "request_id": f"req-{index // 2}"})
    report = summarize_request_owner([], command_stage_rows=rows)
    totals = report["binding_reasons"]["totals"]
    assert totals["binding_ms"] == 200.0 and totals["attributed_ms"] == 200.0
    assert totals["by_reason_ms"] == {"identity_lookup": 100.0, "session_http": 100.0}


def test_command_stage_request_owner_spans_supply_the_upstream_segment():
    owner = [
        {
            "schema_version": 1, "event": event, "role": "api", "span": "request_owner",
            "parent_phase": None, "segment": "upstream", "request_id": "req-1",
            "call_id": None, "run_id": None, "operation_id": None, "attempt": None,
            "reason": None, "started_ns": 0, "ended_ns": 40 * MS, "outcome": "ok",
        }
        for event in ("command_stage_nested_open", "command_stage_nested")
    ]
    report = summarize_request_owner([], command_stage_rows=owner)
    assert report["segments"]["upstream"]["source"] == "command_stage"
    assert report["segments"]["upstream"]["duration_ms"]["p50_ms"] == 40.0
    assert report["segments"]["cleanup"]["source"] == "not_observed"


def stage_marker(role="chat", *, final=False, dropped=0, records=1):
    return {
        "schema_version": 1, "event": "command_stage_drain", "role": role,
        "records": records, "dropped": dropped, "final": final, "sequence": 1,
        "pid": 4242, "write_failures": 0,
    }


def chat_span(started_ns=0, ended_ns=10 * MS, **extra):
    row = {
        "schema_version": 1, "role": "chat", "phase": "execution_run",
        "request_id": None, "call_id": None, "run_id": "run-1", "operation_id": "op-1",
        "attempt": 1, "command_kind": None, "reason": None, "started_ns": started_ns,
        **extra,
    }
    return [
        {**row, "event": "command_stage_open"},
        {**row, "event": "command_stage", "ended_ns": ended_ns, "outcome": "ok"},
    ]


def test_evidence_expected_from_a_role_that_reported_nothing_is_incomplete():
    """Absent evidence is not a clean gate. It is an unanswered question.

    The old gate answered with {"dropped": 0, "drain_markers": 0, "ok": true} for
    an empty file, which is the same answer it gave for a run that really did
    lose nothing.
    """
    api_only = fixture_rows() + [stage_marker(role="api", final=True)]
    report = summarize_command_stages(
        sources={"api.command-stages.jsonl": api_only}, expected_roles=["api", "chat"]
    )
    assert report["integrity"]["status"] == "incomplete"
    assert report["integrity"]["missing_evidence_roles"] == ["chat"]
    assert report["integrity"]["expectation_source"] == "declared"
    assert report["integrity"]["ok"] is False


def test_a_role_that_was_never_expected_does_not_make_the_gate_incomplete():
    """Baseline Chat has no command-stage module, so it owes no evidence."""
    api_only = fixture_rows() + [stage_marker(role="api", final=True)]
    report = summarize_command_stages(
        sources={"api.command-stages.jsonl": api_only}, expected_roles=["api"]
    )
    assert report["integrity"]["status"] == "ok" and report["integrity"]["ok"] is True
    assert report["integrity"]["observed_roles"] == ["api"]


def test_a_process_that_ended_without_a_final_marker_is_named():
    report = summarize_command_stages(
        sources={
            "api.command-stages.jsonl": fixture_rows() + [stage_marker(role="api", final=True)],
            "chat.command-stages.jsonl": chat_span() + [stage_marker(role="chat")],
        },
        expected_roles=["api", "chat"],
    )
    assert report["integrity"]["status"] == "incomplete"
    assert report["integrity"]["sources_without_final_marker"] == ["chat.command-stages.jsonl"]
    assert report["integrity"]["sources"]["chat.command-stages.jsonl"]["roles"] == {"chat": 2}


def test_one_process_losing_records_fails_the_whole_gate():
    report = summarize_command_stages(
        sources={
            "api.command-stages.jsonl": fixture_rows() + [stage_marker(role="api", final=True)],
            "chat.command-stages.jsonl": chat_span()
            + [stage_marker(role="chat", final=True, dropped=3)],
        },
        expected_roles=["api", "chat"],
    )
    assert report["integrity"]["status"] == "failed" and report["integrity"]["dropped"] == 3
    assert report["integrity"]["sources"]["api.command-stages.jsonl"]["dropped"] == 0


def test_a_queue_wait_is_joined_to_the_command_its_pass_claimed():
    """Queue records carry no identity, so only the pass id can attribute them."""
    command_stages.reset()
    try:
        command_stages.bind()
        command_stages.begin_runner_wait(reason="lifecycle", pass_id="pass-1")
        command_stages.runner_acquired()
        command_stages.bind(operation_id="op-9", run_id="run-9", attempt=1)
        command_stages.note_pass("pass-1", claimed=1)
        rows = [json.loads(json.dumps(row)) for row in command_stages.drain()]
    finally:
        command_stages.reset()
    queue = next(
        r for r in rows
        if r["event"] == "command_stage" and r["phase"] == "execution_queue"
    )
    assert queue["operation_id"] is None and queue["pass_id"] == "pass-1"
    claimed = next(r for r in rows if r["event"] == "command_stage_pass")
    assert claimed["pass_id"] == "pass-1" and claimed["operation_id"] == "op-9"
    assert claimed["run_id"] == "run-9" and claimed["attempt"] == 1
    report = summarize_command_stages(rows)
    assert report["pass_correlation"]["joined"] == 1
    assert report["pass_correlation"]["spans_without_a_published_pass"] == 0
    assert report["roles"]["chat"]["passes"] == {"records": 1, "claimed": 1, "empty": 0}


def test_an_empty_scan_stays_distinguishable_from_a_command_bearing_pass():
    command_stages.reset()
    try:
        command_stages.bind()
        command_stages.note_pass("pass-2", claimed=0)
        rows = [json.loads(json.dumps(row)) for row in command_stages.drain()]
    finally:
        command_stages.reset()
    report = summarize_command_stages(rows)
    assert report["roles"]["chat"]["passes"] == {"records": 1, "claimed": 0, "empty": 1}
    assert rows[0]["operation_id"] is None


def test_chat_queue_and_claim_are_pass_scoped_and_not_summed_into_a_command():
    """ready_wait can overlap the queue wait of the pass that later claims it."""
    assert "execution_queue" not in COMMAND_STAGE_ADDITIVE_PHASES["chat"]
    assert "execution_claim" not in COMMAND_STAGE_ADDITIVE_PHASES["chat"]
    assert "ready_wait" in COMMAND_STAGE_ADDITIVE_PHASES["chat"]
    # Observation runs beside the work it observes, so it is not execution time.
    assert "observer_wait" not in COMMAND_STAGE_ADDITIVE_PHASES["api"]
    report = summarize_command_stages(chat_span() + [stage_marker(final=True)])
    assert report["roles"]["chat"]["phases"]["execution_run"]["scope"] == "command"


def test_periodic_collection_empties_the_chat_ring_before_shutdown(tmp_path, monkeypatch):
    """A destination is somewhere to write, not something that writes.

    The ring holds 20,000 records and an idle execution scan alone emits six per
    pass, so a sink that only drains at shutdown loses the beginning of any real
    run while the file it leaves behind still looks clean.
    """
    destination = tmp_path / "chat.command-stages.jsonl"
    monkeypatch.setenv("COMMAND_STAGE_LOG", str(destination))

    async def scenario():
        command_stages.bind(operation_id="op-1", attempt=1)
        with command_stages.phase("execution_run"):
            pass
        assert command_stages.start_collection(interval_seconds=0) is True
        # Starting twice would leave two writers on one file.
        assert command_stages.start_collection(interval_seconds=0) is False
        try:
            async with asyncio.timeout(5):
                while not destination.exists():
                    await asyncio.sleep(0)
            async with asyncio.timeout(5):
                while not any(
                    row.get("event") == "command_stage_drain"
                    for row in written(destination)
                ):
                    await asyncio.sleep(0)
        finally:
            await command_stages.stop_collection()

    command_stages.reset()
    try:
        asyncio.run(scenario())
        rows = written(destination)
        markers = [row for row in rows if row["event"] == "command_stage_drain"]
        assert [row["phase"] for row in rows if row["event"] == "command_stage"] == [
            "execution_run"
        ]
        # Nothing is final while the process is still running.
        assert markers and all(row["final"] is False for row in markers)
        command_stages.drain_on_shutdown()
        final = [r for r in written(destination) if r["event"] == "command_stage_drain"][-1]
        assert final["final"] is True and final["role"] == "chat"
    finally:
        command_stages.reset()
    report = summarize_command_stages(written(destination))
    assert report["integrity"]["status"] == "ok"


def test_a_failed_chat_drain_counts_the_records_it_took_as_dropped(tmp_path):
    """Records leave the ring before the file is written, so a failed write is loss."""
    blocked = tmp_path / "occupied"
    blocked.write_text("not a directory")
    command_stages.reset()
    try:
        command_stages.bind(operation_id="op-1", attempt=1)
        with command_stages.phase("execution_run"):
            pass
        with pytest.raises(OSError):
            command_stages.write_jsonl(blocked / "chat.command-stages.jsonl")
        assert command_stages.dropped() == 2
        assert command_stages.snapshot()["write_failures"] == 1
        assert command_stages.snapshot()["buffered"] == 0
    finally:
        command_stages.reset()


def test_records_emitted_from_execution_threads_are_not_lost_by_a_concurrent_drain():
    """Lifecycle execution runs on threads, so the ring needs a lock, not luck."""
    command_stages.reset()
    try:
        start = threading.Barrier(5)
        drained: list[list] = []

        def emit(index):
            command_stages.bind(operation_id=f"op-{index}", attempt=1)
            start.wait(timeout=30)
            for _ in range(200):
                with command_stages.phase("execution_run"):
                    pass

        def collect():
            start.wait(timeout=30)
            for _ in range(50):
                drained.append(command_stages.drain())

        threads = [threading.Thread(target=emit, args=(index,)) for index in range(4)]
        threads.append(threading.Thread(target=collect))
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(60)
        assert all(not thread.is_alive() for thread in threads)
        collected = sum(len(batch) for batch in drained) + len(command_stages.drain())
        # Two records per span, four threads, two hundred spans each.
        assert collected == 4 * 200 * 2
        assert command_stages.dropped() == 0
    finally:
        command_stages.reset()


def written(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
