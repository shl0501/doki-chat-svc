import pytest

from scripts.capacity.driver import classify_stream, decode_frame
from tests.support.capacity_scenarios import fake_pg_dsn
from tests.support.paths import REPO_ROOT


def test_standalone_driver_rejects_nonlocal_runtime_before_http(tmp_path):
    import json

    import pytest

    from scripts.capacity.driver import load_driver_runtime

    path = tmp_path / "runtime.json"
    path.write_text(
        json.dumps(
            {
                "API_URL": "https://example.com:443",
                "CHAT_URL": "http://127.0.0.1:1001",
                "FAKE_URL": "http://127.0.0.1:1002",
                "RQC_DATABASE_URL": fake_pg_dsn("chat"),
                "API_DATABASE_URL": "postgresql+asyncpg://fixture@127.0.0.1:1003/api",
                "INTERNAL_TOKEN": "synthetic",
                "SOURCE_CHAT": str(REPO_ROOT),
            }
        )
    )
    path.chmod(0o600)
    with pytest.raises(ValueError, match="loopback"):
        load_driver_runtime(path)


def test_http_200_without_committed_terminal_is_failure():
    assert classify_stream(200, [{"event": "accepted", "data": {}}]) == (False, "MISSING_TERMINAL")


def test_http_200_failed_sse_is_failure_even_with_ready():
    assert classify_stream(
        200,
        [{"event": "output_ready", "data": {}}, {"event": "failed", "data": {"code": "BROKEN"}}],
    ) == (False, "BROKEN")


def test_duplicate_terminal_fails_and_unicode_multiline_decodes():
    assert classify_stream(200, [{"event": "output_ready", "data": {}}] * 2) == (
        False,
        "DUPLICATE_TERMINAL",
    )
    assert decode_frame(["event: output_ready", "id: 9", 'data: {"text":', 'data: "안녕"}']) == {
        "event": "output_ready",
        "id": "9",
        "data": {"text": "안녕"},
    }


def test_empty_or_wrong_identity_success_payload_is_not_a_committed_result():
    assert classify_stream(200, [{"event": "output_ready", "data": {}}]) == (
        False,
        "INVALID_TERMINAL_PAYLOAD",
    )
    good = {
        "generationJobId": "synthetic-job",
        "turnNo": 1,
        "attempt": 1,
        "segments": [{"text": "reply"}],
    }
    assert classify_stream(
        200,
        [
            {"event": "accepted", "data": {"generationJobId": "different-job", "attempt": 1}},
            {"event": "output_ready", "data": good},
        ],
    ) == (False, "TERMINAL_IDENTITY_MISMATCH")
    assert classify_stream(200, [{"event": "output_ready", "data": good}]) == (True, None)


def test_infinite_heartbeat_cannot_extend_total_stream_deadline(tmp_path):
    import asyncio
    from types import SimpleNamespace

    import httpx

    from scripts.capacity.driver import Driver, User
    from scripts.capacity.measure import Measurements

    class Heartbeats(httpx.AsyncByteStream):
        closed = False

        async def __aiter__(self):
            yield b'event: accepted\ndata: {"generationJobId":"j","attempt":1}\n\n'
            while True:
                await asyncio.sleep(0.01)
                yield b": heartbeat\n\n"

        async def aclose(self):
            self.closed = True

    wire = Heartbeats()

    async def exercise():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, stream=wire, headers={"X-Chat-Turn-Id": "t"})
            ),
            base_url="http://127.0.0.1:12345",
        ) as client:
            measurements = Measurements(tmp_path)
            driver = Driver(client, measurements, SimpleNamespace(stream_deadline=0.05))
            result = await driver.stream(User(1, "synthetic", 1), "/stream", {}, "message", "cmid")
            measurements.close()
            assert result[0] is False
            assert result[2]["code"] == "TimeoutError"
            assert measurements.expected[0]["status"] == "disconnected"
            assert measurements.expected[0]["accepted"] is True
            assert wire.closed

    asyncio.run(exercise())


def test_audit_failure_keeps_other_proofs_and_persists_observations(tmp_path, monkeypatch):
    import asyncio
    import json
    from types import SimpleNamespace

    from scripts.capacity import audit, driver

    measurements = SimpleNamespace(
        expected=[{"operation": "failed-opening"}], schedule=[{"start": 1}]
    )
    observed = SimpleNamespace(
        histories=[{"items": ["synthetic"]}],
        calls=[{"call_id": 1}],
        background_errors=[{"kind": "observed-failure"}],
    )
    visited = []

    def failed(*args, **kwargs):
        for name in ("expected", "schedule", "histories", "calls", "background-errors"):
            assert (tmp_path / f"{name}.json").exists()
        visited.append("canonical")
        raise audit.AuditError("expected_requires_member_and_client_or_api_turn_id")

    def history(*args):
        visited.append("history")
        return {"ok": True, "checked": 1}

    def inventory(*args):
        visited.append("inventory")
        return {"ok": True, "bound_calls": 1}

    monkeypatch.setattr(audit, "audit_expected", failed)
    monkeypatch.setattr(audit, "audit_history_responses", history)
    monkeypatch.setattr(audit, "audit_run_inventory", inventory)
    report = asyncio.run(driver.collect_audit_evidence(tmp_path, measurements, observed))
    assert visited == ["canonical", "history", "inventory"]
    assert report["audit"]["ok"] is False
    assert report["audit"]["complete"] is False
    assert report["audit"]["error_type"] == "AuditError"
    assert report["history_audit"]["ok"] and report["run_inventory"]["ok"]
    assert not report["audit_evidence_complete"]
    assert not all(report[key]["ok"] for key in ("audit", "history_audit", "run_inventory"))
    assert json.loads((tmp_path / "histories.json").read_text()) == observed.histories
    assert json.loads((tmp_path / "audit-evidence.json").read_text()) == report


def test_audit_boundary_sanitizes_unexpected_error_and_does_not_swallow_cancellation():
    import asyncio

    import pytest

    from scripts.capacity.driver import capture_audit

    def bad_query():
        raise ValueError("postgresql://sensitive-credential/private-row")

    def cancelled():
        raise asyncio.CancelledError()

    result = asyncio.run(capture_audit(bad_query))
    assert not result["ok"] and not result["complete"]
    assert "sensitive" not in str(result)
    assert result["error_type"] == "ValueError"
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(capture_audit(cancelled))


@pytest.mark.parametrize("audit_raises", [True, False])
def test_run_preserves_evidence_and_fails_on_audit_or_original_request_failure(
    tmp_path, monkeypatch, audit_raises
):
    import asyncio
    import json
    from types import SimpleNamespace

    import httpx

    from scripts.capacity import (
        audit,
        db_timing,
        driver,
        fake_provider,
        resource_limits,
        telemetry,
        trends,
    )

    runtime = {
        "API_URL": "http://127.0.0.1:1001",
        "CHAT_URL": "http://127.0.0.1:1002",
        "FAKE_URL": "http://127.0.0.1:1003",
        "INTERNAL_TOKEN": "synthetic",
        "PROFILE": {
            "generation_slots": 1,
            "worker_slots": 1,
            "global_limit": 1,
            "member_limit": 1,
            "process_rss_mib": 1024,
            "fleet_rss_mib": 2048,
        },
    }
    (tmp_path / "manifest.json").write_text(
        json.dumps({"processes": ["api", "chat"], "source_chat": "chat", "source_api": "api"})
    )
    (tmp_path / "processes.json").write_text(
        json.dumps({role: {"pid": 1, "script": "synthetic-role"} for role in ("api", "chat")})
    )
    monkeypatch.setattr(
        driver.subprocess, "run", lambda *args, **kwargs: SimpleNamespace(stdout="synthetic-role")
    )
    seed = tmp_path / "seed.json"
    seed.write_text(json.dumps({"members": [{"id": 1, "token": "synthetic"}], "character_id": 7}))
    monkeypatch.setattr(driver, "ROOT", tmp_path)
    monkeypatch.setattr(driver, "load_driver_runtime", lambda path: runtime)
    monkeypatch.setattr(fake_provider, "loopback_network_guard", lambda: None)
    monkeypatch.setattr(driver.events_report, "offsets", lambda: {})
    monkeypatch.setattr(driver.events_report, "summarize", lambda *args: {})
    monkeypatch.setattr(audit, "snapshot", lambda: {"observed": True})

    def broken_audit(*args, **kwargs):
        path = tmp_path / "results" / "audit-error"
        assert all(
            (path / f"{name}.json").exists()
            for name in ("histories", "expected", "schedule", "calls", "background-errors")
        )
        if audit_raises:
            raise audit.AuditError("injected_audit_failure")
        return {"ok": True}

    monkeypatch.setattr(audit, "audit_expected", broken_audit)
    monkeypatch.setattr(audit, "audit_history_responses", lambda *args: {"ok": True})
    monkeypatch.setattr(audit, "audit_run_inventory", lambda *args: {"ok": True})
    monkeypatch.setattr(
        db_timing,
        "summarize",
        lambda *args: {
            "projection": {"count": 1, "p95_ms": 1},
            "history": {"count": 1, "p95_ms": 1},
            "missing_history_sources": [],
            "invalid_negative_intervals": [],
        },
    )
    monkeypatch.setattr(
        resource_limits, "check_resources", lambda *args: {"ok": True, "checked": "resources"}
    )
    monkeypatch.setattr(
        trends, "check_trends", lambda *args, **kwargs: {"ok": True, "checked": "trends"}
    )
    monkeypatch.setattr(
        telemetry,
        "read_telemetry",
        lambda *args, **kwargs: {"ok": True, "events": [], "errors": []},
    )
    monkeypatch.setattr(telemetry, "telemetry_offset", lambda *args: 0)

    async def sample(stop, pids, path, snapshot, **kwargs):
        path.write_text(json.dumps({"elapsed_seconds": 0, "processes": {}}) + "\n")
        await stop.wait()

    async def no_wait(*args):
        pass

    monkeypatch.setattr(driver, "sample_resources", sample)
    monkeypatch.setattr(driver.asyncio, "sleep", no_wait)

    class ObservedDriver:
        def __init__(self, client, measurements, args):
            self.m = measurements
            self.calls = [{"member_id": 1, "call_id": 9, "character_id": 7}]
            self.histories = [{"items": ["synthetic history"]}]
            self.background_errors = (
                [{"kind": "original-background-failure"}] if audit_raises else []
            )

        async def begin(self, user):
            self.m.expected.append({"kind": "opening", "status": "rejected"})
            if not audit_raises:
                # Even a fully proven later retry cannot turn this original
                # normal-profile request failure into a qualification pass.
                self.m.request(
                    operation="opening",
                    status=503,
                    elapsed=0.01,
                    ok=False,
                    code="CHAT_STREAM_CAPACITY_EXCEEDED",
                    member_id=1,
                    phase="paced",
                    started_monotonic=0,
                )
                self.m.request(
                    operation="opening",
                    status=200,
                    elapsed=0.01,
                    ok=True,
                    member_id=1,
                    phase="paced",
                    started_monotonic=0,
                )
            return True

        async def end(self, user):
            return True

        async def json_request(self, *args):
            return True, {}

    monkeypatch.setattr(driver, "Driver", ObservedDriver)
    original_client = httpx.AsyncClient

    def response(request):
        if request.url.path.endswith("clip-metrics"):
            body = {"calls": 0, "capacity_admissions": 0, "provider": {"active": 0, "waiting": 0}}
        elif request.url.path == "/metrics":
            body = {"roles": {"writer": {"active": 0}}}
        else:
            body = {"inlineAdmission": {"active": 0, "waiting": 0}}
        return httpx.Response(200, json=body)

    monkeypatch.setattr(
        driver.httpx,
        "AsyncClient",
        lambda **kwargs: original_client(**kwargs, transport=httpx.MockTransport(response)),
    )
    monkeypatch.setattr(
        driver,
        "correlate",
        lambda *args: {
            "missing": [],
            "invalid": [],
            "samples": [],
            "server_added": {"count": 1, "p95_ms": 1},
        },
    )
    args = SimpleNamespace(
        name="audit-error",
        users=1,
        active_users=1,
        offset=0,
        seed=str(seed),
        character_id=7,
        rate=0,
        duration=0.001,
        cleanup_concurrency=1,
        turns_per_call=8,
        clip_every=0,
        history_every=3,
    )
    assert asyncio.run(driver.run(args)) is False
    path = tmp_path / "results" / "audit-error"
    report = json.loads((path / "report.json").read_text())
    assert report["passed"] is False and report["functional_passed"] is False
    assert report["audit"]["complete"] is (not audit_raises)
    assert report["audit"]["ok"] is (not audit_raises)
    assert report["history_audit"]["ok"] and report["run_inventory"]["ok"]
    if not audit_raises:
        assert report["operations"]["opening"]["success"] == 1
        assert report["operations"]["opening"]["failures"] == 1
        assert len(report["failure_classification"]["unexpected"]) == 1
    assert report["resource_limits"]["checked"] == "resources"
    assert report["sustained_trends"]["checked"] == "trends"
    assert "telemetry_integrity" in report and "correlated_timing" in report
    assert report["background_errors"] == (
        [{"kind": "original-background-failure"}] if audit_raises else []
    )
    assert not (path / "fatal.json").exists()


def test_uncertain_end_consumes_next_arrival_retrying_same_call_only(tmp_path):
    import asyncio
    from types import SimpleNamespace

    import httpx

    from scripts.capacity.driver import Driver, User
    from scripts.capacity.measure import Measurements

    paths = []

    def respond(request):
        paths.append(request.url.path)
        if len(paths) == 1:
            return httpx.Response(503, json={"detail": {"code": "CALL_FINALIZATION_IN_PROGRESS"}})
        # Durable closure completed between these scheduled requests.
        return httpx.Response(200, json={"status": "ended", "call_id": 9})

    async def exercise():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(respond), base_url="http://127.0.0.1:1234"
        ) as client:
            m = Measurements(tmp_path)
            try:
                d = Driver(
                    client,
                    m,
                    SimpleNamespace(
                        name="lifecycle",
                        stream_deadline=1,
                        clip_every=0,
                        history_every=3,
                        turns_per_call=8,
                    ),
                )
                user = User(1, "synthetic", 7, call_id=9)
                user.call_state = "ready"
                assert not await d.end(user)
                assert user.call_id == 9
                await d.turn(user, 1)
                assert paths == ["/api/v1/calls/9/end"] * 2
                assert user.call_id is None and user.call_state == "opening"
                assert not m.expected and not d.calls
                assert [r["operation"] for r in m.requests] == ["end", "end"]
                assert [r["ok"] for r in m.requests] == [False, True]
                assert m.summarize(1)["operations"]["end"]["failures"] == 1
            finally:
                m.close()

    asyncio.run(exercise())


def test_failed_opening_consumes_next_arrival_retrying_same_call_only(tmp_path):
    import asyncio
    from types import SimpleNamespace

    import httpx

    from scripts.capacity.driver import Driver, User
    from scripts.capacity.measure import Measurements

    paths = []

    def respond(request):
        paths.append(request.url.path)
        if len(paths) == 1:
            return httpx.Response(201, json={"call_id": 9})
        if len(paths) == 2:
            return httpx.Response(503, json={"detail": {"code": "CHAT_STREAM_CAPACITY_EXCEEDED"}})
        return httpx.Response(
            200,
            text=(
                'event: output_ready\nid: 1\ndata: {"generationJobId":"job","turnNo":0,'
                '"attempt":1,"segments":[{"text":"opening"}]}\n\n'
            ),
            headers={"X-Chat-Turn-Id": "turn"},
        )

    async def exercise():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(respond), base_url="http://127.0.0.1:1234"
        ) as client:
            m = Measurements(tmp_path)
            try:
                d = Driver(
                    client,
                    m,
                    SimpleNamespace(
                        name="lifecycle",
                        stream_deadline=1,
                        clip_every=0,
                        history_every=3,
                        turns_per_call=8,
                    ),
                )
                user = User(1, "synthetic", 7)
                assert not await d.begin(user)
                assert user.call_id == 9
                await d.turn(user, 1)
                assert paths == [
                    "/api/v1/conversations/7/calls",
                    "/api/v1/conversations/7/opening:stream",
                    "/api/v1/conversations/7/opening:stream",
                ]
                assert user.call_id == 9 and user.call_state == "ready"
                assert len(d.calls) == 1 and not user.active
                assert [r["operation"] for r in m.requests] == ["call_start", "opening", "opening"]
                assert [r["status"] for r in m.expected] == ["rejected", "committed"]
                assert [r["call_id"] for r in m.expected] == [9, 9]
                assert m.summarize(1)["operations"]["opening"]["failures"] == 1
                assert [r["opening_request_attempt"] for r in m.expected] == [1, 2]
                assert [
                    r["opening_request_attempt"] for r in m.requests if r["operation"] == "opening"
                ] == [1, 2]
                from scripts.capacity.acceptance import request_failures

                failures = request_failures(m.requests, expected_overload=False)
                assert len(failures["unexpected"]) == 1
                assert failures["unexpected"][0]["status"] == 503
            finally:
                m.close()

    asyncio.run(exercise())


def test_end_requires_completed_http_200_and_retains_exact_call(tmp_path):
    import asyncio
    from types import SimpleNamespace

    import httpx

    from scripts.capacity.driver import Driver, User
    from scripts.capacity.measure import Measurements

    responses = [
        (202, {"status": "ended", "call_id": 9}),
        (200, {"status": "pending", "call_id": 9}),
    ]

    async def exercise():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(responses[0][0], json=responses.pop(0)[1])
            ),
            base_url="http://127.0.0.1:1234",
        ) as client:
            m = Measurements(tmp_path)
            try:
                d = Driver(client, m, SimpleNamespace())
                user = User(1, "synthetic", 7, call_id=9)
                for _ in range(2):
                    assert not await d.end(user)
                    assert user.call_id == 9 and user.call_state == "ending"
                assert all(not r["ok"] for r in m.requests)
            finally:
                m.close()

    asyncio.run(exercise())


def test_cancelled_end_retains_ending_state_before_outcome_is_known(tmp_path):
    import asyncio
    from types import SimpleNamespace

    import httpx
    import pytest

    from scripts.capacity.driver import Driver, User
    from scripts.capacity.measure import Measurements

    async def exercise():
        entered = asyncio.Event()
        paths = []

        async def respond(request):
            paths.append(request.url.path)
            if len(paths) == 1:
                entered.set()
                await asyncio.Event().wait()
            return httpx.Response(200, json={"status": "ended", "call_id": 9})

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(respond), base_url="http://127.0.0.1:1234"
        ) as client:
            m = Measurements(tmp_path)
            try:
                d = Driver(client, m, SimpleNamespace())
                user = User(1, "synthetic", 7, call_id=9)
                task = asyncio.create_task(d.end(user))
                await entered.wait()
                assert user.call_state == "ending" and user.call_id == 9
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
                assert user.call_state == "ending" and user.call_id == 9
                await d.turn(user, 1)
                assert paths == ["/api/v1/calls/9/end"] * 2
                assert user.call_id is None
                assert m.requests[0]["ok"] is False
                assert m.requests[0]["code"] == "DRIVER_CANCELLED"
                assert not m.expected
            finally:
                m.close()

    asyncio.run(exercise())


@pytest.mark.parametrize(
    "call_id,identity", [(9, None), (9, 10), (1, True), (9, 0), (9, -1), (9, "9"), (9, 9.0)]
)
def test_end_response_identity_must_match_captured_positive_integer_call(
    tmp_path, call_id, identity
):
    import asyncio
    from types import SimpleNamespace

    import httpx

    from scripts.capacity.driver import Driver, User
    from scripts.capacity.measure import Measurements

    async def exercise():
        paths = []

        def respond(request):
            paths.append(request.url.path)
            body = {"status": "ended"}
            if len(paths) > 1:
                body["call_id"] = call_id
            elif identity is not None:
                body["call_id"] = identity
            return httpx.Response(200, json=body)

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(respond), base_url="http://127.0.0.1:1234"
        ) as client:
            m = Measurements(tmp_path)
            try:
                d = Driver(client, m, SimpleNamespace())
                user = User(1, "synthetic", 7, call_id=call_id)
                assert not await d.end(user)
                assert user.call_state == "ending" and user.call_id == call_id
                assert m.requests[0]["ok"] is False
                assert m.requests[0]["code"] == "END_IDENTITY_MISMATCH"
                await d.turn(user, 1)
                assert paths == [f"/api/v1/calls/{call_id}/end"] * 2
                assert user.call_id is None and user.call_state == "opening"
                assert m.summarize(1)["operations"]["end"]["failures"] == 1
                assert not m.expected
            finally:
                m.close()

    asyncio.run(exercise())
