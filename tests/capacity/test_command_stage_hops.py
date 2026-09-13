"""Offline correctness only: no listeners, Docker, database or load."""

import json
from pathlib import Path

import pytest

from scripts.capacity.command_stage_hops import (
    CallLink,
    analyze,
    closed_spans,
    main,
    percentile,
    render,
)

MS = 1_000_000


def span(phase, start_ms, end_ms, **ids):
    row = {
        "schema_version": 1,
        "event": "command_stage",
        "role": "api",
        "request_id": None,
        "call_id": None,
        "run_id": None,
        "operation_id": None,
        "attempt": None,
        "learned": {},
        "phase": phase,
        "command_kind": None,
        "reason": None,
        "started_ns": start_ms * MS,
        "ended_ns": end_ms * MS,
        "outcome": "ok",
    }
    row.update(ids)
    return row


def readiness(kind, observed_ms, due_age_ms, **ids):
    row = {
        "schema_version": 1,
        "role": "api",
        "request_id": None,
        "call_id": None,
        "run_id": None,
        "operation_id": None,
        "attempt": 1,
        "event": "command_stage_readiness",
        "command_kind": kind,
        "due_at_source": "database_default_now",
        "eligible_observed_ns": observed_ms * MS,
        "ready_commit_ns": None,
        "due_age_ms": due_age_ms,
    }
    row.update(ids)
    return row


def synthetic_rows():
    """Two end requests and two session commands with hand-computable hops.

    Call 1 (run A): intent 100-120, http_send 220-250, a completion settlement
    that started before the send finished (should be ignored), the real one at
    900-960, observer_wait ends at 1000.
    Call 2 (run B): intent 5000-5010 and observer_wait to 5400 but no http_send,
    so hops 2-6 are missing while the total stays present.
    """
    return [
        # a consumer pass with no identity: dispatch spans and an unrelated settlement
        span("dispatch_queue", 0, 1),
        span("dispatch_claim", 1, 11),
        span("settlement_commit", 12, 20),
        # session command for call 1
        readiness("session", 30, 25.0, call_id=1),
        span("http_send", 40, 70, call_id=1, command_kind="session"),
        span("http_send", 70, 80, call_id=1, command_kind="session", reason="identity_lookup"),
        span("settlement_commit", 82, 90, call_id=1, command_kind="session"),
        # session command for call 2 (readiness only, spans lost)
        readiness("session", 35, 5.0, call_id=2),
        # end request of call 1
        span("intent_commit", 100, 120, call_id=1, request_id="req-1", command_kind="end"),
        readiness("end", 200, 80.0, run_id="run-A"),
        span("dispatch_claim", 190, 210),
        span("http_send", 220, 250, run_id="run-A", command_kind="end"),
        span("settlement_commit", 240, 245, run_id="run-A", operation_id="op-early"),
        span("settlement_commit", 260, 270, run_id="run-A", command_kind="end"),
        span("settlement_commit", 900, 960, run_id="run-A", operation_id="op-late"),
        span("settlement_commit", 970, 980, run_id="run-A", operation_id="op-later"),
        span(
            "observer_wait",
            120,
            1000,
            call_id=1,
            run_id="run-A",
            request_id="req-1",
            command_kind="end",
        ),
        span("response_end", 1000, 1001, call_id=1, run_id="run-A", command_kind="end"),
        # end request of call 2: no http_send was recorded
        span("intent_commit", 5000, 5010, call_id=2, request_id="req-2", command_kind="end"),
        span(
            "observer_wait",
            5010,
            5400,
            call_id=2,
            run_id="run-B",
            request_id="req-2",
            command_kind="end",
        ),
        # rows that must be ignored: open span, chat role, unclosed end, wrong schema
        {
            **span("http_send", 300, 400, run_id="run-A", command_kind="end"),
            "event": "command_stage_open",
        },
        span("execution_run", 300, 400, role="chat", run_id="run-A"),
        {**span("http_send", 300, 400, run_id="run-B", command_kind="end"), "ended_ns": None},
        {**span("http_send", 300, 400, run_id="run-B", command_kind="end"), "schema_version": 2},
    ]


@pytest.fixture
def record(tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    path = run_dir / "api.command-stages.jsonl"
    lines = [json.dumps(row) for row in synthetic_rows()]
    lines.insert(3, "{not json")
    lines.insert(5, "[1, 2]")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return run_dir


def test_end_hops_follow_the_documented_rules(record):
    report = analyze(record)
    assert report["malformed_lines"] == 2
    assert report["ambiguous_calls"] == []
    hops = report["end"]["hops"]
    assert report["end"]["count"] == 2
    # call 1 is the only request with a full chain; call 2 contributes only 1 and total
    assert hops["intent_commit"] == {"count": 2, "p50_ms": 20.0, "p95_ms": 20.0, "max_ms": 20.0}
    assert hops["claim_wait"] == {"count": 1, "p50_ms": 100.0, "p95_ms": 100.0, "max_ms": 100.0}
    assert hops["http_send"] == {"count": 1, "p50_ms": 30.0, "p95_ms": 30.0, "max_ms": 30.0}
    # first command-less settlement that started after the send ended: 900-960
    assert hops["execution_and_pickup"]["p50_ms"] == 650.0
    assert hops["completion_settlement"]["p50_ms"] == 60.0
    assert hops["observer_wake"]["p50_ms"] == 40.0
    assert hops["total"] == {"count": 2, "p50_ms": 900.0, "p95_ms": 900.0, "max_ms": 900.0}
    # the six hops add up to the total for the fully chained request
    assert 20 + 100 + 30 + 650 + 60 + 40 == 900


def test_session_hops_use_readiness_and_call_id(record):
    report = analyze(record)
    hops = report["session"]["hops"]
    assert report["session"]["count"] == 2
    assert hops["claim_wait"] == {"count": 2, "p50_ms": 25.0, "p95_ms": 25.0, "max_ms": 25.0}
    assert hops["observed_to_send"]["count"] == 1
    assert hops["observed_to_send"]["p50_ms"] == 10.0
    assert hops["http_send"]["p50_ms"] == 30.0
    assert hops["identity_lookup"]["p50_ms"] == 10.0
    assert hops["send_to_settlement"]["p50_ms"] == 2.0
    assert hops["settlement"]["p50_ms"] == 8.0
    assert report["readiness_claim_wait"]["end"]["p50_ms"] == 80.0
    assert report["readiness_claim_wait"]["session"]["count"] == 2


def test_missing_samples_are_reported_as_missing_not_zero(record):
    report = analyze(record, buckets=True, bucket_seconds=1)
    rows = {row["start_s"]: row for row in report["buckets"]["rows"]}
    # bucket 0: session due at 5 ms and 30 ms, end due at 120 ms; two session claims
    assert rows[0]["arrivals"] == {"total": 3, "session": 2, "end": 1}
    assert rows[0]["claims"] == {"total": 3, "session": 2, "end": 1}
    assert rows[0]["dispatch_claim"] == {"count": 2, "p50_ms": 20.0}
    assert rows[0]["http_send"] == {"count": 3, "p50_ms": 30.0}
    # command-less completion settlements stay out of the command table
    assert rows[0]["settlement_commit"] == {"count": 2, "p50_ms": 10.0}
    assert rows[0]["observer_wait"]["p50_ms"] == 880.0
    # bucket 5 has an observer_wait but no dispatch/send/settlement spans
    assert rows[5]["http_send"] == {"count": 0, "p50_ms": None}
    assert rows[5]["settlement_commit"] == {"count": 0, "p50_ms": None}
    assert rows[5]["arrivals"]["total"] == 0
    text = render(report)
    assert "       5 " in text and " - " in text
    assert "0.0" not in text.split("buckets")[1]


def test_empty_record_has_no_zero_samples(tmp_path):
    path = tmp_path / "api.command-stages.jsonl"
    path.write_text("", encoding="utf-8")
    report = analyze(path, buckets=True)
    assert report["end"]["count"] == 0
    assert report["end"]["hops"]["total"] == {
        "count": 0,
        "p50_ms": None,
        "p95_ms": None,
        "max_ms": None,
    }
    assert report["buckets"]["rows"] == []
    assert "-" in render(report)


def test_call_only_spans_attach_to_the_observer_wait_that_follows_them():
    spans = closed_spans(
        [
            span("intent_commit", 100, 110, call_id=7, command_kind="end"),
            span("observer_wait", 110, 500, call_id=7, run_id="run-first", command_kind="end"),
            span("intent_commit", 900, 910, call_id=7, command_kind="end"),
            span("observer_wait", 910, 1200, call_id=7, run_id="run-second", command_kind="end"),
        ]
    )
    link = CallLink(spans)
    assert link.ambiguous_calls == [7]
    assert link.run_id_of(spans[0]) == "run-first"
    assert link.run_id_of(spans[2]) == "run-second"
    assert link.run_id_of(span("http_send", 950, 960, call_id=7)) == "run-second"
    assert link.run_id_of(span("http_send", 950, 960, call_id=8)) is None
    assert link.run_id_of(span("http_send", 1, 2, run_id="run-x", call_id=7)) == "run-x"


def test_percentile_uses_the_r04_rank():
    values = list(range(1, 101))
    assert percentile(values, 0.5) == 51
    assert percentile(values, 0.95) == 96
    assert percentile([5], 0.95) == 5
    assert percentile([], 0.5) is None


def test_cli_json_and_table(record, capsys):
    assert main([str(record), "--json", "--buckets"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["end"]["hops"]["total"]["p50_ms"] == 900.0
    assert report["buckets"]["bucket_seconds"] == 10
    assert main([str(record / "api.command-stages.jsonl")]) == 0
    out = capsys.readouterr().out
    assert "end requests (n=2)" in out
    assert "TOTAL intent_commit start -> observer_wait end" in out
    assert "buckets" not in out


def test_cli_rejects_missing_record(tmp_path):
    with pytest.raises(SystemExit) as raised:
        main([str(tmp_path)])
    assert raised.value.code == 2


R04_FIXTURES = {
    "/private/tmp/rqc-r04-end100-revised-F": (2997, 4671),
    "/private/tmp/rqc-r04-normal1000-revised-F": (1121, 15917),
}


@pytest.mark.parametrize(("run_dir", "expected"), sorted(R04_FIXTURES.items()))
def test_r04_frozen_measurement_totals_are_reproduced(run_dir, expected):
    """The R04 record lives outside the repository; skip when it is not present."""
    path = Path(run_dir) / "api.command-stages.jsonl"
    if not path.is_file():
        pytest.skip(f"R04 frozen record not available at {path}")
    total = analyze(run_dir)["end"]["hops"]["total"]
    assert (round(total["p50_ms"]), round(total["p95_ms"])) == expected
