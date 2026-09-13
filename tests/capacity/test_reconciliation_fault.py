import asyncio
import copy
import json

import httpx
import pytest

from scripts.capacity.reconciliation_fault import (
    ReconciliationFault,
    check_complete_history,
    check_recovery,
    check_retirement,
    check_saturation,
    http_counts,
    load_scenario,
)
from tests.support.capacity_scenarios import FAKE_PG_PORT, fake_pg_dsn
from tests.support.paths import REPO_ROOT


def turn(cmid, *, created=0, status="pending", job=None, attempt=0, terminal=None):
    return {
        "id": "api-" + cmid,
        "client_message_id": cmid,
        "operation_kind": "message",
        "status": status,
        "generation_job_id": job,
        "generation_attempt": attempt,
        "terminal_event_id": terminal,
        "last_event_id": terminal or 0,
        "failure_code": None,
        "failure_retryable": None,
        "created_at": created,
        "reconcile_miss_count": 1,
        "reconcile_claim_token": None,
        "reconcile_lease_until": None,
        "reconcile_delay_seconds": 1.0,
    }


def attempt(cmid, *, status=409, code="GENERATION_IN_PROGRESS", retryable=True, frames=None):
    return {
        "ok": status == 200 and code is None,
        "frames": frames or [],
        "request": {
            "status": status,
            "code": code,
            "retryable": retryable,
            "retry_after": "1",
            "client_message_id": cmid,
            "api_turn_id": "api-" + cmid,
            "ok": status == 200 and code is None,
        },
    }


def saturation():
    ids = [f"busy-{i}" for i in range(63)]
    rows = [turn("held")] + [turn(cmid, created=i + 1) for i, cmid in enumerate(ids)]
    snapshot = {
        "api_turns": rows,
        "jobs": [{"client_message_id": "held", "turn_no": 1, "status": "RUNNING"}],
        "history": [],
    }
    return {
        "busy_ids": ids,
        "held_id": "held",
        "busy_attempts": [attempt(cmid) for cmid in ids],
        "saturated": snapshot,
        "after_cap": copy.deepcopy(snapshot),
        "capacity_rejection": attempt("overflow", status=503, code="CHAT_STREAM_CAPACITY_EXCEEDED"),
        "held_still_running": True,
        "provider_active_at_saturation": 1,
        "configured_cap": 64,
        "observed_cap": 64,
        "chat_posts_before_cap": 64,
        "chat_posts_after_cap": 64,
    }


def recovery():
    proof = saturation()
    cmid = proof["busy_ids"][-1]
    accepted = {"event": "accepted", "id": "10", "data": {"generationJobId": "job", "attempt": 1}}
    proof.update(
        retry_id=cmid,
        lost_attempt=attempt(cmid, status=200, code="INTENTIONAL_DISCONNECT", frames=[accepted]),
        provider_started_before_disconnect=True,
        source_terminal={
            "runId": "run",
            "clientMessageId": cmid,
            "generationJobId": "job",
            "attempt": 1,
            "terminal": {
                "eventType": "failed",
                "eventId": 11,
                "data": {"attempt": 1, "retryable": True},
            },
        },
        run_id="run",
        history_statuses=[200, 200],
        recovery_seconds=2,
    )
    rows = copy.deepcopy(proof["saturated"]["api_turns"])
    rows[0].update(status="completed", generation_job_id="held-job", generation_attempt=1)
    rows[-1].update(
        status="failed",
        generation_job_id="job",
        generation_attempt=1,
        terminal_event_id=11,
        last_event_id=11,
        failure_retryable=True,
    )
    proof["recovered"] = {"api_turns": rows, "history": []}
    ready = {
        "event": "output_ready",
        "id": "13",
        "data": {
            "generationJobId": "job",
            "attempt": 2,
            "turnNo": 2,
            "segments": [{"text": "Synthetic reply"}],
        },
    }
    proof["retry_attempt"] = attempt(cmid, status=200, code=None, frames=[ready])
    return proof


def test_real_busy_rows_fill_exact_cap_without_creating_overflow_reference_or_chat_post():
    assert check_saturation(saturation()) == []


@pytest.mark.parametrize(
    "mutate",
    [
        lambda p: p["busy_ids"].pop(),
        lambda p: p["busy_attempts"][0]["request"].update(status=502),
        lambda p: p["busy_attempts"][0]["request"].update(code="OTHER"),
        lambda p: p["busy_attempts"][0]["request"].update(api_turn_id="wrong-api-turn"),
        lambda p: p.update(held_still_running=False),
        lambda p: p.update(provider_active_at_saturation=0),
        lambda p: p.update(observed_cap=128),
        lambda p: p["saturated"]["api_turns"].pop(),
        lambda p: p["saturated"]["jobs"].append({"client_message_id": "busy-0", "turn_no": 2}),
        lambda p: p["capacity_rejection"]["request"].update(retryable=False),
        lambda p: p["capacity_rejection"]["request"].update(retry_after=None),
        lambda p: p["after_cap"]["api_turns"].append(turn("overflow")),
        lambda p: p.update(chat_posts_after_cap=65),
    ],
)
def test_saturation_cannot_pass_partial_busy_creation_early_completion_or_remote_overflow(mutate):
    proof = saturation()
    mutate(proof)
    assert check_saturation(proof)


def test_lost_accepted_terminal_is_recovered_behind_more_than_32_older_misses():
    assert check_recovery(recovery()) == []


@pytest.mark.parametrize(
    "mutate",
    [
        lambda p: p["recovered"]["api_turns"].__delitem__(slice(1, 34)),
        lambda p: p.update(provider_started_before_disconnect=False),
        lambda p: p["lost_attempt"].update(frames=[]),
        lambda p: p["lost_attempt"]["request"].update(ok=True),
        lambda p: p["recovered"]["api_turns"][-1].update(status="pending"),
        lambda p: p["source_terminal"].update(generationJobId="wrong"),
        lambda p: p["history_statuses"].append(503),
        lambda p: p["retry_attempt"]["request"].update(api_turn_id="new-api-turn"),
        lambda p: p["retry_attempt"]["frames"][-1]["data"].update(attempt=1),
        lambda p: p.update(recovery_seconds=40),
    ],
)
def test_recovery_requires_observed_loss_identity_fair_progress_and_bounded_history_reads(mutate):
    proof = recovery()
    mutate(proof)
    assert check_recovery(proof)


def test_missing_references_only_retire_after_close_without_source_or_history_fabrication():
    ids = ["missing-1", "missing-2"]
    rows = [turn(cmid, status="failed") for cmid in ids]
    for row in rows:
        row.update(failure_code="RUN_CLOSED_BEFORE_ACCEPTED", failure_retryable=False)
    snapshot = {"api_turns": rows, "history": [], "jobs": []}
    assert check_retirement(snapshot, ids) == []
    for field, value in [
        ("status", "pending"),
        ("generation_job_id", "invented"),
        ("generation_attempt", 1),
        ("terminal_event_id", 1),
        ("reconcile_claim_token", "live-claim"),
    ]:
        broken = copy.deepcopy(snapshot)
        broken["api_turns"][0][field] = value
        assert check_retirement(broken, ids)
    snapshot["history"].append({"chat_stream_turn_id": "api-missing-1"})
    assert check_retirement(snapshot, ids)


def test_http_probe_count_uses_only_generation_reads_and_message_posts():
    events = [
        {"event": "http.request.completed", "method": method, "route": route, "statusClass": status}
        for method, route, status in [
            ("GET", "/v1/runs/{run_id}/generation", "4xx"),
            ("GET", "/v1/runs/{run_id}/generation", "2xx"),
            ("POST", "/v1/runs/{run_id}/messages:stream", "4xx"),
            ("GET", "/internal/operations", "2xx"),
        ]
    ]
    assert http_counts(events) == {"generation_gets": 2, "generation_4xx": 1, "message_posts": 1}


def runtime_files(tmp_path):
    runtime = {
        "API_URL": "http://127.0.0.1:12500",
        "CHAT_URL": "http://127.0.0.1:12501",
        "FAKE_URL": "http://127.0.0.1:12502",
        "PG_PORT": FAKE_PG_PORT,
        "API_DATABASE_URL": fake_pg_dsn(
            "api_test_one", user="test:synthetic", driver="postgresql+asyncpg"
        ),
        "RQC_DATABASE_URL": fake_pg_dsn("rqc_test_one", user="test:synthetic"),
        "API_DATABASE": "api_test_one",
        "CHAT_DATABASE": "rqc_test_one",
        "INTERNAL_TOKEN": "synthetic-internal",
        "SOURCE_CHAT": str(REPO_ROOT),
        "API_ENV": {"CHAT_STREAM_MAX_UNFINISHED_PER_PAIR": "64"},
    }
    path, seed = tmp_path / "runtime.json", tmp_path / "seed.json"
    path.write_text(json.dumps(runtime))
    seed.write_text(
        json.dumps({"character_id": 7, "members": [{"member_id": 42, "token": "synthetic-user"}]})
    )
    path.chmod(0o600)
    seed.chmod(0o600)
    return runtime, path, seed


def test_scenario_accepts_one_fresh_fixture_user_without_requiring_100(tmp_path):
    _, path, seed = runtime_files(tmp_path)
    runtime, user = load_scenario(path, seed)
    assert (user.member_id, user.character_id, user.token) == (42, 7, "synthetic-user")
    assert runtime["API_ENV"]["CHAT_STREAM_MAX_UNFINISHED_PER_PAIR"] == "64"


@pytest.mark.parametrize(
    "mutate",
    [
        lambda r: r.update(API_URL="https://remote.invalid:443"),
        lambda r: r.update(PG_PORT=12504),
        lambda r: r.update(API_DATABASE="api_dev"),
        lambda r: r.update(API_ENV={}),
    ],
)
def test_scenario_rejects_ambient_database_remote_targets_and_unconfirmed_cap(tmp_path, mutate):
    runtime, path, seed = runtime_files(tmp_path)
    mutate(runtime)
    path.write_text(json.dumps(runtime))
    with pytest.raises(ValueError):
        load_scenario(path, seed)


def test_scenario_rejects_public_seed_credentials(tmp_path):
    _, path, seed = runtime_files(tmp_path)
    seed.chmod(0o644)
    with pytest.raises(ValueError, match="private"):
        load_scenario(path, seed)


def test_disconnect_closes_real_httpx_response_after_acceptance_and_retains_failure(tmp_path):
    from scripts.capacity.driver import User
    from scripts.capacity.measure import Measurements

    class Wire(httpx.AsyncByteStream):
        closed = False

        async def __aiter__(self):
            yield (
                b'event: accepted\nid: 1\ndata: {"generationJobId":"job","attempt":1,'
                b'"turnNo":1,"status":"accepted","executionMode":"inline"}\n\n'
            )
            yield b"event: output_ready\nid: 2\ndata: {}\n\n"

        async def aclose(self):
            self.closed = True

    wire = Wire()
    measurements = Measurements(tmp_path / "result")
    (tmp_path / "chat.log").write_text("")

    async def exercise():
        async def handler(request):
            assert json.loads(request.content)["client_message_id"] == "cmid"
            return httpx.Response(200, headers={"X-Chat-Turn-Id": "api-cmid"}, stream=wire)

        async def accepted(frame):
            assert frame["data"]["generationJobId"] == "job"
            assert not wire.closed

        async with httpx.AsyncClient(
            base_url="http://127.0.0.1:12500", transport=httpx.MockTransport(handler)
        ) as client:
            scenario = ReconciliationFault(
                {},
                tmp_path / "runtime.json",
                User(42, "token", 7),
                measurements.directory,
                measurements,
                client,
            )
            return await scenario.attempt("cmid", disconnect=True, accepted_hook=accepted)

    try:
        result = asyncio.run(exercise())
        assert wire.closed
        assert result["request"]["code"] == "INTENTIONAL_DISCONNECT"
        assert result["request"]["api_turn_id"] == "api-cmid"
        assert [frame["event"] for frame in result["frames"]] == ["accepted"]
        assert measurements.expected[0]["status"] == "disconnected"
        assert json.loads((measurements.directory / "attempts.jsonl").read_text())["ok"] is False
    finally:
        measurements.close()


def test_control_restore_failure_does_not_skip_owned_call_end(tmp_path):
    from scripts.capacity.driver import User
    from scripts.capacity.measure import Measurements

    (tmp_path / "chat.log").write_text("")
    measurements = Measurements(tmp_path / "result")
    scenario = ReconciliationFault(
        {},
        tmp_path / "runtime.json",
        User(42, "token", 7, call_id=9),
        measurements.directory,
        measurements,
        None,
    )
    ended = []

    async def control(**body):
        raise RuntimeError("synthetic control failure")

    async def end(user):
        ended.append(user.call_id)
        user.call_id = None
        return True

    scenario.control = control
    scenario.driver.end = end
    try:
        asyncio.run(scenario.finish())
        assert ended == [9]
        assert "CONTROL_RESTORE_RuntimeError" in scenario.errors
    finally:
        measurements.close()


def counter_scenario(tmp_path):
    from scripts.capacity.driver import User
    from scripts.capacity.measure import Measurements

    # Legacy stdout must never be the source of acceptance evidence.
    (tmp_path / "chat.log").write_text('{"event":"http.request.completed",broken}\n')
    measurements = Measurements(tmp_path / "result")
    scenario = ReconciliationFault(
        {},
        tmp_path / "runtime.json",
        User(42, "token", 7),
        measurements.directory,
        measurements,
        None,
    )
    return scenario, measurements


def emit_http(sink, method, route, status="2xx"):
    sink.emit(
        {
            "event": "http.request.completed",
            "method": method,
            "route": route,
            "statusClass": status,
            "requestId": "synthetic",
        }
    )


def test_counter_uses_complete_healthy_dedicated_http_telemetry(tmp_path):
    from scripts.capacity.telemetry import TelemetrySink

    sink = TelemetrySink(tmp_path / "chat.telemetry.jsonl")
    # A valid startup event exists before this scenario's monotonic boundary.
    emit_http(sink, "GET", "/v1/runs/{run_id}/generation")
    scenario, measurements = counter_scenario(tmp_path)
    try:
        emit_http(sink, "POST", "/v1/runs/{run_id}/messages:stream")
        emit_http(sink, "GET", "/v1/runs/{run_id}/generation", "4xx")
        emit_http(sink, "GET", "/v1/runs/{run_id}/generation")
        assert scenario.counts() == {"generation_gets": 2, "generation_4xx": 1, "message_posts": 1}
        assert scenario.proof["telemetry_checks"][-1]["ok"]
    finally:
        measurements.close()
        sink.close()


@pytest.mark.parametrize(
    "damage",
    [
        "corrupt_get",
        "drop_middle_get",
        "drop_final_get",
        "drop_first",
        "corrupt_health",
        "dropped_write",
        "stale",
    ],
)
def test_counter_fails_on_get_record_loss_corruption_or_unhealthy_capture(
    tmp_path, monkeypatch, damage
):
    from scripts.capacity.telemetry import TelemetrySink

    sink = TelemetrySink(tmp_path / "chat.telemetry.jsonl")
    scenario, measurements = counter_scenario(tmp_path)
    try:
        emit_http(sink, "POST", "/v1/runs/{run_id}/messages:stream")
        emit_http(sink, "GET", "/v1/runs/{run_id}/generation", "4xx")
        emit_http(sink, "GET", "/v1/runs/{run_id}/generation")
        lines = sink.path.read_bytes().splitlines(keepends=True)
        if damage == "corrupt_get":
            lines[1] = b'{"event":"http.request.completed",bad}\n'
        elif damage in {"drop_middle_get", "drop_final_get", "drop_first"}:
            del lines[{"drop_middle_get": 1, "drop_final_get": 2, "drop_first": 0}[damage]]
        if damage in {"corrupt_get", "drop_middle_get", "drop_final_get", "drop_first"}:
            sink.path.write_bytes(b"".join(lines))
        elif damage == "corrupt_health":
            sink.path.with_suffix(".jsonl.health").write_bytes(b"corrupt")
        elif damage == "dropped_write":

            def fail_write(data):
                raise OSError("synthetic write failure")

            monkeypatch.setattr(sink, "_write_bytes", fail_write)
            emit_http(sink, "GET", "/v1/runs/{run_id}/generation")
        else:
            sink.emit({"event": "capacity.loop_lag", "capacityAtMonotonicSeconds": 0})
        with pytest.raises(RuntimeError, match="telemetry"):
            scenario.counts()
        assert "INVALID_CHAT_HTTP_TELEMETRY" in scenario.errors
        assert scenario.proof["telemetry_checks"][-1]["ok"] is False
    finally:
        measurements.close()
        sink.close()


def test_history_single_call_response_requires_all_stored_ids_before_text_audit():
    stored = {"history": [{"id": 1}, {"id": 2}, {"id": 3}]}
    full = {"messages": [{"id": 3}, {"id": 2}, {"id": 1}]}
    assert check_complete_history(full, stored) == []
    assert check_complete_history({"messages": full["messages"][:1]}, stored)
    assert check_complete_history({"messages": [{"id": 1}, {"id": 1}, {"id": 3}]}, stored)
    assert check_complete_history({"messages": [{"id": 1}, {"id": 2}, {"id": 9}]}, stored)
    assert check_complete_history({"messages": [{"id": 1}, {"id": 2}, {}]}, stored)
