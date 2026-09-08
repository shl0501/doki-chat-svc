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
        "chat": {"ok": True, "errors": [], "events": [dict(provider)]},
        "worker0": {"ok": True, "errors": [], "events": [dict(provider), queue]},
    }


def assess(data, keys=None):
    return assess_operations(
        data,
        ["api", "chat", "worker0", "fake"],
        {"generation_slots": 2, "worker_slots": 1},
        assessment_keys=keys if keys is not None else [{"run_id": "run-1", "turn_no": 1}],
        require_provider_activity=True,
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
