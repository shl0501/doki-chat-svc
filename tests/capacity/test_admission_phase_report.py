"""Offline correctness only: no listeners, Docker, database or load."""

import json

import pytest

from relationship_quest_chat.operations import admission_phases
from scripts.capacity.completion_measurement_report import summarize_admission_phases

MS = 1_000_000


def opened(**overrides):
    row = {
        "schema_version": 1,
        "event": "admission_phase_open",
        "role": "api",
        "phase": "admission_tx",
        "correlation_id": "fixture-turn",
        "attempt": 1,
        "started_ns": 0,
    }
    return {**row, **overrides}


def closed(**overrides):
    row = {
        "schema_version": 1,
        "event": "admission_phase",
        "role": "api",
        "phase": "admission_tx",
        "correlation_id": "fixture-turn",
        "attempt": 1,
        "started_ns": 0,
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


def test_fixture_keeps_two_valid_samples_and_reports_the_rest_as_errors():
    phase = summarize_admission_phases(fixture_rows())["roles"]["api"]["phases"]["admission_tx"]
    assert phase["sample_count"] == 2
    assert phase["duration_ms"]["p95_ms"] == 30.0
    assert phase["duration_ms"]["p50_ms"] == 10.0
    assert phase["missing_count"] == 1
    assert phase["invalid_count"] == 1
    assert phase["invalid"]["attempt_mismatch"] == 1


def test_missing_end_never_becomes_a_zero_millisecond_sample():
    rows = [row for row in fixture_rows() if row["started_ns"] != 300 * MS]
    phase = summarize_admission_phases(rows)["roles"]["api"]["phases"]["admission_tx"]
    assert phase["sample_count"] == 2 and phase["missing_count"] == 1
    assert phase["duration_ms"]["p50_ms"] == 10.0


def test_duplicate_close_and_orphan_close_are_aggregation_errors():
    rows = fixture_rows() + [
        closed(started_ns=0, ended_ns=10 * MS),
        closed(started_ns=900 * MS, ended_ns=905 * MS),
    ]
    phase = summarize_admission_phases(rows)["roles"]["api"]["phases"]["admission_tx"]
    assert phase["invalid"]["duplicate_close"] == 1
    assert phase["invalid"]["orphan_close"] == 1
    assert phase["sample_count"] == 2


def test_negative_interval_is_invalid_rather_than_clamped():
    rows = [opened(started_ns=10 * MS), closed(started_ns=10 * MS, ended_ns=5 * MS)]
    phase = summarize_admission_phases(rows)["roles"]["api"]["phases"]["admission_tx"]
    assert phase["sample_count"] == 0 and phase["invalid"]["negative_interval"] == 1
    assert phase["duration_ms"]["p95_ms"] is None


def test_same_started_ns_in_two_roles_stays_in_its_own_process_axis():
    rows = [
        opened(role="api", started_ns=0),
        closed(role="api", started_ns=0, ended_ns=10 * MS),
        opened(role="chat", phase="provider_run", started_ns=0),
        closed(role="chat", phase="provider_run", started_ns=0, ended_ns=500 * MS),
    ]
    report = summarize_admission_phases(rows)
    assert report["roles"]["api"]["phases"]["admission_tx"]["duration_ms"]["p50_ms"] == 10.0
    assert report["roles"]["chat"]["phases"]["provider_run"]["duration_ms"]["p50_ms"] == 500.0
    assert "never subtracted" in report["time_axis"]


def test_dropped_records_fail_the_integrity_gate():
    """Recorded loss fails, and evidence with no final marker is not clean either.

    This sink still drains only at shutdown and writes no final marker, so its
    evidence cannot claim completeness. The gate now says which of the two it is
    instead of answering both with one boolean.
    """
    clean = summarize_admission_phases(fixture_rows() + [drain(0)])
    assert clean["integrity"]["dropped"] == 0
    assert clean["integrity"]["status"] == "incomplete"
    assert clean["integrity"]["sources_without_final_marker"] == ["rows"]
    assert clean["integrity"]["ok"] is False
    lossy = summarize_admission_phases(fixture_rows() + [drain(7)])
    assert lossy["integrity"]["dropped"] == 7
    assert lossy["integrity"]["status"] == "failed" and lossy["integrity"]["ok"] is False


def drain(dropped):
    return {
        "schema_version": 1,
        "event": "admission_phase_drain",
        "role": "api",
        "records": 4,
        "dropped": dropped,
    }


def test_session_evidence_separates_pool_wait_from_hold_and_lists_lock_order():
    rows = [
        {
            "schema_version": 1,
            "event": "admission_db_session",
            "role": "api",
            "phase": label,
            "correlation_id": "fixture-turn",
            "attempt": 1,
            "started_ns": base,
            "acquired_ns": base + 2 * MS,
            "released_ns": base + 12 * MS,
            "ended_ns": base + 13 * MS,
            "commits": 1,
            "rollbacks": 0,
            "outcome": "ok",
        }
        for base, label in ((0, "resolve_context"), (100 * MS, "admit_turn"))
    ]
    role = summarize_admission_phases(rows)["roles"]["api"]
    assert role["db_sessions"]["admit_turn"]["pool_wait_ms"]["p50_ms"] == 2.0
    assert role["db_sessions"]["admit_turn"]["pool_hold_ms"]["p50_ms"] == 10.0
    assert role["db_sessions"]["admit_turn"]["commits"] == 1
    assert role["sessions_per_correlation"] == {2: 1}
    assert role["session_order"] == {"resolve_context > admit_turn": 1}


def test_unacquired_session_is_counted_without_a_pool_sample():
    rows = [
        {
            "schema_version": 1,
            "event": "admission_db_session",
            "role": "api",
            "phase": "admit_turn",
            "correlation_id": "fixture-turn",
            "attempt": 1,
            "started_ns": 0,
            "acquired_ns": None,
            "released_ns": None,
            "ended_ns": 5 * MS,
            "commits": 0,
            "rollbacks": 0,
            "outcome": "rejected",
        }
    ]
    session = summarize_admission_phases(rows)["roles"]["api"]["db_sessions"]["admit_turn"]
    assert session["never_acquired"] == 1
    assert session["pool_wait_ms"]["count"] == 0
    assert session["outcomes"] == {"rejected": 1}


def test_live_chat_sink_rows_reduce_without_translation():
    admission_phases.reset()
    try:
        admission_phases.bind("request-1")
        with admission_phases.phase("provider_wait"):
            pass
        with pytest.raises(TimeoutError):
            with admission_phases.phase("admission_tx"):
                raise TimeoutError
        admission_phases.link(run_id="run-1", generation_job_id="job-1", attempt=1)
        rows = [json.loads(json.dumps(row)) for row in admission_phases.drain()]
    finally:
        admission_phases.reset()
    report = summarize_admission_phases(rows)
    phases = report["roles"]["chat"]["phases"]
    assert phases["provider_wait"]["sample_count"] == 1
    assert phases["admission_tx"]["outcomes"] == {"timeout": 1}
    assert report["links"] == {"records": 1, "with_turn_id": 0, "with_run_id": 1, "with_job_id": 1}
    # Rows taken straight from the ring carry no drain marker, so the drop count
    # behind them is unknown rather than zero.
    assert report["integrity"]["status"] == "incomplete"
    assert report["integrity"]["records"] > 0


def test_chat_sink_reports_dropped_records_when_the_ring_is_full(monkeypatch):
    admission_phases.reset()
    monkeypatch.setattr(admission_phases, "_CAPACITY", 4)
    monkeypatch.setattr(admission_phases, "_records", type(admission_phases._records)(maxlen=4))
    try:
        admission_phases.bind("request-1")
        for _ in range(3):
            with admission_phases.phase("provider_wait"):
                pass
        assert admission_phases.dropped() == 2
    finally:
        admission_phases.reset()
