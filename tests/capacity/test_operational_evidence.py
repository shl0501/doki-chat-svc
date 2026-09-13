import copy

import pytest

from scripts.capacity.operational_evidence import assess_operations
from scripts.capacity.telemetry import MONOTONIC_FIELD


def evidence():
    provider = {
        "event": "provider.call_started",
        "inFlight": 1,
        "providerStartedAtMonotonicMs": 1000,
        MONOTONIC_FIELD: 1.0,
    }
    queue = {
        "event": "assessment.started",
        "runId": "run-1",
        "turnNo": 1,
        "role": "assessment",
        "jobAgeMs": 100,
        MONOTONIC_FIELD: 2.0,
    }
    return {
        "api": {"ok": True, "errors": [], "events": []},
        "chat": {"ok": True, "errors": [], "events": [dict(provider)]},
        "worker0": {"ok": True, "errors": [], "events": [dict(provider), queue]},
    }


def lifecycle_stream_events():
    return [
        {
            "event": "api.capacity.event",
            "source": "stream_capacity",
            "phase": "stream",
            "request_owners": 0,
            "binding_waiters": 0,
            "active_streams": 0,
            "duration_ms": 12.5,
            "outcome": "released",
            "reason": None,
        },
        {
            "event": "api.capacity.event",
            "source": "rest_lanes.finalization",
            "lane": "finalization",
            "purpose": "end",
            "active": 0,
            "waiting": 0,
            "wait_ms": 3.0,
            "outcome": "completed",
            "reason": None,
        },
        {
            "event": "api.capacity.event",
            "source": "rest_lanes.finalization",
            "lane": "finalization",
            "purpose": "session",
            "active": 0,
            "waiting": 0,
            "wait_ms": 1.0,
            "outcome": "completed",
            "reason": None,
        },
        {
            "event": "api.capacity.event",
            "source": "lifecycle_execution.budget",
            "lane": "lifecycle_execution",
            "purpose": None,
            "active": 0,
            "waiting": 0,
            "wait_ms": 1.25,
            "outcome": "completed",
            "reason": None,
        },
        {
            "event": "api.capacity.event",
            "source": "lifecycle_execution",
            "purpose": "check",
            "active": 0,
            "waiting": 0,
            "due_age_ms": 4.0,
            "claim_wait_ms": 1.5,
            "execution_ms": 25.0,
            "outcome": "deferred",
            "reason": None,
        },
        {
            "event": "api.capacity.event",
            "source": "lifecycle_completion",
            "purpose": "end",
            "active": 0,
            "waiting": 0,
            "acquire_wait_ms": 0.5,
            "claim_ms": 2.0,
            "execution_ms": 9.0,
            "outcome": "succeeded",
            "reason": None,
        },
        {
            "event": "api.capacity.event",
            "source": "lifecycle_observers",
            "purpose": "check",
            "active": 0,
            "waiting": 0,
            "wait_ms": 8.0,
            "outcome": "completed",
            "reason": None,
        },
    ]


def api_lifecycle_health():
    return {
        "capacity_health_schema": 1,
        "provider": {"active": 0, "waiting": 0},
        "stream_capacity": {
            "active": 0,
            "active_streams": 0,
            "request_owners": 0,
            "binding_waiters": 0,
            "limit": 64,
            "events": {
                "available": True,
                "retained": 1,
                "capacity": 512,
                "possibly_truncated": False,
                "items": [
                    {
                        "phase": "stream",
                        "request_owners": 0,
                        "binding_waiters": 0,
                        "active_streams": 0,
                        "duration_ms": 12.5,
                        "outcome": "released",
                        "reason": None,
                    }
                ],
            },
        },
        "rest_lanes": {
            "finalization": {
                "active": 0,
                "waiting": 0,
                "limit": 2,
                "events": {
                    "available": True,
                    "retained": 2,
                    "capacity": 512,
                    "possibly_truncated": False,
                    "items": [
                        {
                            "lane": "finalization",
                            "purpose": "end",
                            "active": 0,
                            "waiting": 0,
                            "wait_ms": 3.0,
                            "outcome": "completed",
                            "reason": None,
                        },
                        {
                            "lane": "finalization",
                            "purpose": "session",
                            "active": 0,
                            "waiting": 0,
                            "wait_ms": 1.0,
                            "outcome": "completed",
                            "reason": None,
                        },
                    ],
                },
            },
            "history": {
                "active": 0,
                "waiting": 0,
                "limit": 4,
                "events": {
                    "available": True,
                    "retained": 0,
                    "capacity": 512,
                    "possibly_truncated": False,
                    "items": [],
                },
            },
        },
        "lifecycle_execution": {
            "active": 0,
            "waiting": 0,
            "limit": 2,
            "events": {
                "available": True,
                "retained": 1,
                "capacity": 512,
                "possibly_truncated": False,
                "items": [
                    {
                        "purpose": "end",
                        "active": 0,
                        "waiting": 0,
                        "due_age_ms": 4.0,
                        "claim_wait_ms": 1.5,
                        "execution_ms": 25.0,
                        "outcome": "completed",
                        "reason": None,
                    }
                ],
            },
            "budget_events": {
                "available": True,
                "retained": 1,
                "capacity": 512,
                "possibly_truncated": True,
                "items": [
                    {
                        "lane": "lifecycle_execution",
                        "purpose": "end",
                        "active": 0,
                        "waiting": 0,
                        "wait_ms": 1.25,
                        "outcome": "completed",
                        "reason": None,
                    }
                ],
            },
        },
        "lifecycle_completion": {
            "events": {
                "available": True,
                "retained": 1,
                "capacity": 512,
                "possibly_truncated": False,
                "items": [
                    {
                        "purpose": "end",
                        "active": 0,
                        "waiting": 0,
                        "acquire_wait_ms": 0.5,
                        "claim_ms": 2.0,
                        "execution_ms": 9.0,
                        "outcome": "completed",
                        "reason": None,
                    }
                ],
            },
        },
        "lifecycle_observers": {
            "active": 0,
            "observed_runs": 0,
            "workers": 1,
            "events": {
                "available": True,
                "retained": 1,
                "capacity": 512,
                "possibly_truncated": False,
                "items": [
                    {
                        "purpose": "check",
                        "active": 0,
                        "waiting": 0,
                        "wait_ms": 8.0,
                        "outcome": "completed",
                        "reason": None,
                    }
                ],
            },
        },
    }


def assess(data, keys=None, *, api_health=None):
    data = copy.deepcopy(data)
    if api_health is not None and not data["api"]["events"]:
        data["api"]["events"] = lifecycle_stream_events()
    return assess_operations(
        data,
        ["api", "chat", "worker0", "fake"],
        {"generation_slots": 2, "worker_slots": 1},
        assessment_keys=keys if keys is not None else [{"run_id": "run-1", "turn_no": 1}],
        require_provider_activity=True,
        api_health=api_health,
    )


def test_checked_events_prove_provider_peaks_and_every_assessment_identity():
    result = assess(evidence())
    assert result["ok"] and result["assessment_queue_passed"]
    assert result["assessment_queue"]["count"] == 1
    assert result["provider_peak_by_process"] == {"chat": 1, "worker0": 1}


@pytest.mark.parametrize(
    "mutation",
    [
        lambda d: d["worker0"].update(ok=False, errors=[{"error": "malformed JSON"}]),
        lambda d: d.pop("worker0"),
        lambda d: d["worker0"]["events"].pop(),
        lambda d: d["worker0"]["events"][-1].pop("jobAgeMs"),
        lambda d: d["worker0"]["events"][-1].update(jobAgeMs=float("nan")),
        lambda d: d["worker0"]["events"][-1].update(jobAgeMs=-1),
        lambda d: d["worker0"]["events"][-1].update(turnNo=True),
        lambda d: d["worker0"]["events"][-1].update(runId="other-run"),
        lambda d: d["chat"]["events"][0].update(inFlight=True),
        lambda d: d["chat"]["events"][0].update(inFlight=3),
        lambda d: d["chat"]["events"].clear(),
    ],
)
def test_missing_corrupt_or_overbound_evidence_cannot_pass(mutation):
    data = evidence()
    mutation(data)
    result = assess(data)
    assert not result["ok"] and not result["assessment_queue_passed"]


def test_every_retry_start_is_a_sample_and_slow_sample_is_not_silently_dropped():
    data = evidence()
    data["worker0"]["events"].append(copy.deepcopy(data["worker0"]["events"][-1]))
    data["worker0"]["events"][-1]["jobAgeMs"] = 2500
    result = assess(data)
    assert result["ok"]  # coverage/integrity; overload still reports this latency failure
    assert result["assessment_queue"]["count"] == 2
    assert result["assessment_observed_jobs"] == 1
    assert not result["assessment_queue_passed"]


def test_empty_assessment_inventory_is_explicitly_not_applicable_not_zero_latency():
    data = evidence()
    data["worker0"]["events"].pop()
    result = assess(data, keys=[])
    assert result["ok"] and result["assessment_queue_passed"]
    assert not result["assessment_queue_applicable"]
    assert result["assessment_queue"]["p95_ms"] is None


def test_missing_database_inventory_is_not_empty_valid_inventory():
    result = assess_operations(
        evidence(),
        ["chat", "worker0"],
        {"generation_slots": 2, "worker_slots": 1},
        assessment_keys=None,
        require_provider_activity=True,
    )
    assert not result["ok"]
    assert result["errors"][0]["code"] == "ASSESSMENT_DATABASE_INVENTORY_MISSING"


def test_malformed_dedicated_file_fails_strict_gate_even_with_valid_prefix(tmp_path):
    from scripts.capacity.telemetry import TelemetrySink, read_telemetry

    path = tmp_path / "worker0.jsonl"
    sink = TelemetrySink(path)
    try:
        for event in evidence()["worker0"]["events"]:
            sink.emit(event)
        with path.open("ab") as output:
            output.write(b'{"event":"assessment.started"BROKEN\n')
        checked = read_telemetry(path)
        assert not checked["ok"]
        data = evidence()
        data["worker0"] = checked
        result = assess(data)
        assert not result["ok"] and not result["assessment_queue_passed"]
    finally:
        sink.close()


def test_api_lifecycle_health_distinguishes_terminal_zero_from_missing_sources():
    result = assess(evidence(), api_health=api_lifecycle_health())
    lifecycle = result["api_lifecycle_capacity"]

    assert result["ok"]
    assert lifecycle["ok"]
    assert lifecycle["terminal_zero_gauges"]
    assert lifecycle["event_counts"]["lifecycle_execution"]["check.deferred"] == 1
    assert lifecycle["event_counts"]["lifecycle_execution.budget"]["none.completed"] == 1
    assert lifecycle["event_counts"]["lifecycle_completion"]["end.succeeded"] == 1
    assert lifecycle["event_counts"]["rest_lanes.finalization"]["session.completed"] == 1
    assert lifecycle["event_counts"]["stream_capacity"]["stream.released"] == 1
    assert lifecycle["event_counts"]["lifecycle_observers"]["check.completed"] == 1


@pytest.mark.parametrize(
    ("mutation", "code"),
    [
        (lambda h: h.pop("lifecycle_execution"), "API_LIFECYCLE_SOURCE_MISSING"),
        (
            lambda h: h["lifecycle_execution"].update(active=True),
            "API_LIFECYCLE_GAUGE_INVALID",
        ),
        (
            lambda h: h["stream_capacity"].update(binding_waiters=-1),
            "API_LIFECYCLE_GAUGE_INVALID",
        ),
    ],
)
def test_api_lifecycle_health_fails_closed_for_missing_or_corrupt_evidence(mutation, code):
    health = api_lifecycle_health()
    mutation(health)

    result = assess(evidence(), api_health=health)

    assert not result["ok"]
    assert not result["api_lifecycle_capacity"]["ok"]
    assert code in {error["code"] for error in result["api_lifecycle_capacity"]["errors"]}


def test_api_lifecycle_streamed_events_are_required_for_full_workload_coverage():
    data = evidence()
    data["api"]["events"] = [
        event for event in lifecycle_stream_events() if event["source"] != "lifecycle_completion"
    ]

    result = assess(data, api_health=api_lifecycle_health())

    assert not result["ok"]
    assert not result["api_lifecycle_capacity"]["ok"]
    assert {
        "code": "API_LIFECYCLE_TELEMETRY_SOURCE_MISSING",
        "source": "lifecycle_completion",
    } in result["api_lifecycle_capacity"]["errors"]


def test_a_build_without_the_control_lane_owes_no_budget_events_but_still_owes_gauges():
    # R01 removed the control execution lane. Such a build publishes the fixed
    # consumer gauge in its place and cannot emit budget events for a lane it
    # does not have; the gate must read the declared absence, and only that.
    health = api_lifecycle_health()
    health["lifecycle_execution"].update(
        control_lane="absent", budget_initialized=False, gauge_source="dispatch_in_flight",
        budget_events={"available": False, "retained": None, "capacity": None,
                       "possibly_truncated": None, "items": None},
    )
    data = evidence()
    data["api"]["events"] = [
        event for event in lifecycle_stream_events()
        if event["source"] != "lifecycle_execution.budget"
    ]

    result = assess(data, api_health=health)
    assert result["ok"], result["api_lifecycle_capacity"]["errors"]
    assert result["api_lifecycle_capacity"]["terminal_zero_gauges"]

    # The absence must be declared; a lane that merely went quiet is still owed.
    health["lifecycle_execution"].pop("control_lane")
    result = assess(data, api_health=health)
    assert {
        "code": "API_LIFECYCLE_TELEMETRY_SOURCE_MISSING",
        "source": "lifecycle_execution.budget",
    } in result["api_lifecycle_capacity"]["errors"]

    # And a null gauge is still invalid even on that build.
    health["lifecycle_execution"].update(control_lane="absent", active=None)
    result = assess(data, api_health=health)
    assert "API_LIFECYCLE_GAUGE_INVALID" in {
        error["code"] for error in result["api_lifecycle_capacity"]["errors"]
    }


def test_api_lifecycle_streamed_event_corruption_or_sink_failure_fails_closed():
    data = evidence()
    data["api"] = {
        "ok": False,
        "errors": [{"error": "telemetry sink reported dropped records or write errors"}],
        "events": lifecycle_stream_events(),
    }

    result = assess(data, api_health=api_lifecycle_health())

    assert not result["ok"]
    assert not result["api_lifecycle_capacity"]["ok"]
    assert {
        "code": "API_LIFECYCLE_TELEMETRY_INCOMPLETE",
        "role": "api",
    } in result["api_lifecycle_capacity"]["errors"]
