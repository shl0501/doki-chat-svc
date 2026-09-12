"""Offline correctness only: no listeners, Docker, database or load."""

import json

import pytest

from relationship_quest_chat.operations import command_stages
from scripts.capacity.completion_measurement_report import (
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


def drain(dropped):
    return {
        "schema_version": 1,
        "event": "command_stage_drain",
        "role": "api",
        "records": 7,
        "dropped": dropped,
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
    clean = summarize_command_stages(fixture_rows() + [drain(0)])
    assert clean["integrity"] == {"dropped": 0, "drain_markers": 1, "ok": True}
    lossy = summarize_command_stages(fixture_rows() + [drain(7)])
    assert lossy["integrity"]["dropped"] == 7 and lossy["integrity"]["ok"] is False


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


def test_live_chat_sink_rows_reduce_without_translation():
    command_stages.reset()
    try:
        command_stages.bind(run_id="run-1", operation_id="op-1")
        with command_stages.phase("execution_claim"):
            pass
        with pytest.raises(TimeoutError):
            with command_stages.phase("execution_run", command_kind="end"):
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
    assert report["integrity"]["ok"] is True


def test_a_wait_closed_by_another_process_stays_missing_instead_of_guessing():
    """Only the process that recorded the wait start may close that interval."""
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
    assert [row for row in rows if row.get("phase") == "ready_wait"] == []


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
