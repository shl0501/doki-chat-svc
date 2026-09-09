import asyncio
import json
import logging
import threading
from collections import deque
from contextlib import asynccontextmanager
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from scripts.capacity import telemetry
from scripts.capacity.telemetry import (
    MONOTONIC_FIELD,
    TelemetrySink,
    emit_telemetry,
    install_event_timestamps,
    instrument_async_permit,
    instrument_bounded_capacity_events,
    instrument_http_pools,
    instrument_pool_connect,
    instrument_rest_lanes,
    instrument_stream_capacity_events,
    read_telemetry,
    summarize_timing_windows,
)


@pytest.fixture(autouse=True)
def telemetry_sink(tmp_path, monkeypatch):
    sink = TelemetrySink(tmp_path / "test.telemetry.jsonl")
    monkeypatch.setattr(telemetry, "_sink", sink)
    yield sink
    sink.close()


def emitted(capsys):
    return read_telemetry(telemetry._sink.path)["events"]


def test_api_capacity_event_deque_streams_every_append_beyond_product_ring(capsys):
    @dataclass(frozen=True)
    class CompletionExecutionEvent:
        purpose: str
        active: int
        waiting: int
        acquire_wait_ms: float
        claim_ms: float
        execution_ms: float
        outcome: str
        reason: str | None

    observed = telemetry._TelemetryDeque(
        deque(maxlen=2),
        source="lifecycle_completion",
        fields=(
            "purpose",
            "active",
            "waiting",
            "acquire_wait_ms",
            "claim_ms",
            "execution_ms",
            "outcome",
            "reason",
        ),
    )

    for index in range(513):
        observed.append(
            CompletionExecutionEvent("end", 0, 0, 0.1, float(index), 1.0, "completed", None)
        )

    rows = [row for row in emitted(capsys) if row.get("event") == "api.capacity.event"]
    assert len(observed) == 2
    assert len(rows) == 513
    assert rows[0]["source"] == "lifecycle_completion"
    assert rows[-1]["claim_ms"] == 512.0


def test_api_capacity_record_wrappers_stream_budget_and_stream_events(capsys):
    class Budget:
        def __init__(self):
            self.events = deque(maxlen=2)

        def _record(self):
            self.events.append(
                {
                    "lane": "finalization",
                    "purpose": "end",
                    "active": 0,
                    "waiting": 0,
                    "wait_ms": 1.0,
                    "outcome": "completed",
                    "reason": None,
                }
            )

    class StreamCapacity:
        def __init__(self):
            self.events = deque(maxlen=2)

        def _record(self):
            self.events.append(
                {
                    "phase": "stream",
                    "request_owners": 0,
                    "binding_waiters": 0,
                    "active_streams": 0,
                    "duration_ms": 2.0,
                    "outcome": "released",
                    "reason": "stream_owner_released",
                }
            )

    instrument_bounded_capacity_events(Budget)
    instrument_stream_capacity_events(StreamCapacity)
    Budget()._record()
    StreamCapacity()._record()

    rows = [row for row in emitted(capsys) if row.get("event") == "api.capacity.event"]
    assert [row["source"] for row in rows] == ["rest_lanes.finalization", "stream_capacity"]
    assert rows[0]["purpose"] == "end"
    assert rows[1]["phase"] == "stream"


def test_log_timestamp_uses_local_clock_and_preserves_event(monkeypatch):
    previous = logging.getLogRecordFactory()
    monkeypatch.setattr("scripts.capacity.telemetry.time.monotonic", lambda: 321.5)
    try:
        install_event_timestamps()
        factory = logging.getLogRecordFactory()
        install_event_timestamps()
        assert logging.getLogRecordFactory() is factory
        record = factory("test", logging.INFO, "", 1, '{"event":"db.pool_checkout"}', (), None)
        assert record.getMessage() == '{"event":"db.pool_checkout"}'
        rows = read_telemetry(telemetry._sink.path)["events"]
        assert rows[0]["event"] == "db.pool_checkout"
        assert rows[0][MONOTONIC_FIELD] == 321.5
        plain = factory("test", logging.INFO, "", 1, "plain %s", ("message",), None)
        assert plain.getMessage() == "plain message"
    finally:
        logging.setLogRecordFactory(previous)


def test_pool_acquisition_returns_original_and_records_failures(monkeypatch, capsys):
    clock = iter([10.0, 10.025, 11.0, 11.125])
    monkeypatch.setattr("scripts.capacity.telemetry.time.monotonic", lambda: next(clock))

    class Pool:
        def connect(self):
            if self.fail:
                raise RuntimeError("sensitive connection error")
            return sentinel

    sentinel = object()
    pool = Pool()
    pool.fail = False
    instrument_pool_connect(pool)
    wrapped = pool.connect
    instrument_pool_connect(pool)
    assert pool.connect is wrapped
    assert pool.connect() is sentinel
    pool.fail = True
    with pytest.raises(RuntimeError):
        pool.connect()
    rows = emitted(capsys)
    assert [row["outcome"] for row in rows] == ["PASS", "FAIL"]
    assert [row["elapsedMs"] for row in rows] == pytest.approx([25, 125])
    assert all(row["metric"] == "db_acquisition_ms" for row in rows)
    assert all("sensitive" not in json.dumps(row) for row in rows)


def test_permit_instrumentation_excludes_body_and_preserves_cancellation(monkeypatch, capsys):
    async def run():
        clock = [20.0]
        monkeypatch.setattr("scripts.capacity.telemetry.time.monotonic", lambda: clock[0])

        class Budget:
            @asynccontextmanager
            async def permit(self, secret):
                assert secret == "private request body"
                clock[0] += 0.2
                if self.cancel:
                    raise asyncio.CancelledError
                self.active = True
                try:
                    yield "permit"
                finally:
                    self.active = False

        budget = Budget()
        budget.cancel = False
        budget.active = False
        instrument_async_permit(Budget, "provider_admission_wait_ms")
        async with budget.permit("private request body") as permit:
            assert permit == "permit"
            assert budget.active
            clock[0] += 99
        assert not budget.active
        budget.cancel = True
        with pytest.raises(asyncio.CancelledError):
            async with budget.permit("private request body"):
                pytest.fail("cancelled admission entered the body")

    asyncio.run(run())
    rows = emitted(capsys)
    assert [row["elapsedMs"] for row in rows] == pytest.approx([200, 200])
    assert [row["outcome"] for row in rows] == ["PASS", "CANCELLED"]
    assert "private request body" not in json.dumps(rows)


def test_cancelled_permit_body_keeps_resource_until_original_cleanup_finishes(capsys):
    async def run():
        entered, cleaning, release = asyncio.Event(), asyncio.Event(), asyncio.Event()

        class Budget:
            active = False

            @asynccontextmanager
            async def permit(self):
                self.active = True
                try:
                    yield
                finally:
                    cleaning.set()
                    await release.wait()
                    self.active = False

        instrument_async_permit(Budget, "provider_admission_wait_ms")
        budget = Budget()

        async def hold():
            async with budget.permit():
                entered.set()
                await asyncio.Event().wait()

        task = asyncio.create_task(hold())
        await entered.wait()
        task.cancel()
        await cleaning.wait()
        assert budget.active
        assert not task.done()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not budget.active

    asyncio.run(run())
    rows = emitted(capsys)
    assert len(rows) == 1 and rows[0]["outcome"] == "PASS"


def test_loop_lag_uses_same_clock_and_stops_with_lifespan(monkeypatch, capsys):
    from scripts.capacity.loop_lag import RecordLoopLag

    async def run():
        clock = [1000.0]
        original_sleep = asyncio.sleep
        calls = 0

        async def sleep(_seconds):
            nonlocal calls
            calls += 1
            if calls == 1:
                clock[0] += 1.025
                await original_sleep(0)
                return
            await asyncio.Event().wait()

        monkeypatch.setattr("scripts.capacity.loop_lag.time.monotonic", lambda: clock[0])
        monkeypatch.setattr("scripts.capacity.loop_lag.asyncio.sleep", sleep)

        async def app(_scope, _receive, send):
            await send({"type": "lifespan.startup.complete"})
            await original_sleep(0)
            await original_sleep(0)

        async def send(_message):
            pass

        await RecordLoopLag(app)({"type": "lifespan"}, None, send)
        assert not [task for task in asyncio.all_tasks() if task is not asyncio.current_task()]

    asyncio.run(run())
    rows = emitted(capsys)
    assert len(rows) == 1
    assert rows[0][MONOTONIC_FIELD] == 1001.025
    assert rows[0]["lagMs"] == pytest.approx(25)


@pytest.fixture
def observed_http_pools(monkeypatch):
    from httpcore._async.connection_pool import AsyncPoolRequest
    from httpcore._sync.connection_pool import PoolRequest

    # Undo the harness-only class patches after this test, including marker attributes.
    monkeypatch.setattr(
        AsyncPoolRequest, "wait_for_connection", AsyncPoolRequest.wait_for_connection
    )
    monkeypatch.setattr(PoolRequest, "wait_for_connection", PoolRequest.wait_for_connection)
    instrument_http_pools()


def test_real_sync_and_async_http_pools_measure_fresh_and_reused_connections(
    observed_http_pools, capsys
):
    connections = []

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):
            connections.append(self.client_address)
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_port}/private-path?secret=never-log"
    try:
        with httpx.Client(trust_env=False) as client:
            assert client.get(url).text == "ok"
            assert client.get(url).text == "ok"

        async def run():
            async with httpx.AsyncClient(trust_env=False) as client:
                assert (await client.get(url)).text == "ok"
                assert (await client.get(url)).text == "ok"

        asyncio.run(run())
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    rows = emitted(capsys)
    assert len(connections) == 4
    assert connections[0] == connections[1]
    assert connections[2] == connections[3]
    assert len(rows) == 4
    assert all(row["metric"] == "http_pool_wait_ms" for row in rows)
    assert all(row["outcome"] == "PASS" and row["elapsedMs"] >= 0 for row in rows)
    assert "private-path" not in json.dumps(rows)
    assert "never-log" not in json.dumps(rows)


def test_http_wait_timeout_and_cancellation_keep_original_outcomes(observed_http_pools, capsys):
    from httpcore import PoolTimeout
    from httpcore._async.connection_pool import AsyncPoolRequest
    from httpcore._sync.connection_pool import PoolRequest

    with pytest.raises(PoolTimeout):
        PoolRequest(object()).wait_for_connection(timeout=0)

    async def run():
        task = asyncio.create_task(AsyncPoolRequest(object()).wait_for_connection())
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())
    assert [row["outcome"] for row in emitted(capsys)] == ["FAIL", "CANCELLED"]


def test_rest_instrumentation_counts_actual_lane_without_reentrant_noop(capsys):
    class Lane:
        @asynccontextmanager
        async def permit(self):
            yield

    class Budgets:
        def __init__(self):
            self.lanes = {"short": Lane()}
            self.held = False

        @asynccontextmanager
        async def permit(self):
            if self.held:
                yield
                return
            async with self.lanes["short"].permit():
                self.held = True
                try:
                    yield
                finally:
                    self.held = False

    instrument_rest_lanes(Budgets)
    instrument_rest_lanes(Budgets)
    budget = Budgets()

    async def run():
        async with budget.permit():
            async with budget.permit():
                assert budget.held

    asyncio.run(run())
    assert not budget.held
    rows = emitted(capsys)
    assert len(rows) == 1
    assert rows[0]["metric"] == "http_admission_wait_ms"


def event(name, timestamp, **fields):
    return {"event": name, MONOTONIC_FIELD: timestamp, **fields}


def complete_events(*, start=1000, duration=1800):
    warmup, width = (600, 1200) if duration >= 7200 else (300, 300)
    result = {"api": [], "chat": [], "worker0": [], "fake": []}
    for index in range(int((duration - warmup) // width)):
        timestamp = start + warmup + index * width
        for role in ("api", "chat", "worker0"):
            result[role].append(
                event("capacity.wait", timestamp, metric="http_pool_wait_ms", elapsedMs=2)
            )
            if role == "api":
                for metric in (
                    "db_acquisition_ms",
                    "provider_admission_wait_ms",
                    "http_admission_wait_ms",
                ):
                    result[role].append(
                        event("capacity.wait", timestamp, metric=metric, elapsedMs=3)
                    )
            else:
                result[role].append(event("db.pool_checkout", timestamp, queueWaitMs=4))
                result[role].append(event("provider.admitted", timestamp, queueWaitMs=5))
            if role != "worker0":
                result[role].append(event("capacity.loop_lag", timestamp, lagMs=6))
    return result


def test_window_reducer_uses_shared_monotonic_boundaries_and_exact_p95():
    rows = complete_events()
    rows["api"].extend(
        event("capacity.wait", timestamp, metric="http_pool_wait_ms", elapsedMs=value)
        for timestamp, value in [(1299.9, 999), (1300.1, 20), (1599.9, 40), (2800, 888)]
    )
    report = summarize_timing_windows(
        rows, list(rows), duration=1800, workload_started_monotonic=1000
    )
    assert report["ok"]
    assert len(report["windows"]) == 5
    metric = report["windows"][0]["roles"]["api"]["http_pool_wait_ms"]
    assert metric["count"] == 3
    assert metric["p95_ms"] == 40
    assert report["windows"][1]["roles"]["api"]["http_pool_wait_ms"]["count"] == 1
    worker_loop = report["windows"][0]["roles"]["worker0"]["event_loop_lag_ms"]
    assert worker_loop["applicable"] is False
    assert worker_loop["count"] is None and worker_loop["p95_ms"] is None
    assert "synchronous" in worker_loop["reason"]
    assert report["comparisons"]["api.http_pool_wait_ms"]["p95_ms"] == [40, 2, 2, 2, 2]


def test_missing_or_invalid_required_signal_cannot_be_a_zero_latency_pass():
    rows = complete_events()
    rows["worker0"] = [row for row in rows["worker0"] if row["event"] != "provider.admitted"]
    rows["api"].append(
        event("capacity.wait", 1301, metric="http_pool_wait_ms", elapsedMs=float("nan"))
    )
    report = summarize_timing_windows(
        rows, list(rows), duration=1800, workload_started_monotonic=1000
    )
    assert not report["ok"]
    missing = report["windows"][0]["roles"]["worker0"]["provider_admission_wait_ms"]
    assert missing["count"] == 0 and missing["p95_ms"] is None
    assert {error["error"] for error in report["errors"]} == {
        "invalid timing sample",
        "missing required signal",
    }


def test_two_hour_windows_exclude_warmup_and_report_uncompared_tail():
    rows = complete_events(duration=7200)
    report = summarize_timing_windows(
        rows, list(rows), duration=7200, workload_started_monotonic=1000
    )
    assert report["ok"]
    assert report["warmup_seconds"] == 600
    assert report["window_seconds"] == 1200
    assert report["uncompared_tail_seconds"] == 600
    assert [window["start_monotonic"] for window in report["windows"]] == [
        1600,
        2800,
        4000,
        5200,
        6400,
    ]


@pytest.mark.parametrize("timestamp", [None, True, float("nan"), "1301"])
def test_unassignable_signal_is_an_error_even_when_all_windows_have_other_samples(timestamp):
    rows = complete_events()
    rows["chat"].append(event("provider.admitted", timestamp, queueWaitMs=3))
    report = summarize_timing_windows(
        rows, list(rows), duration=1800, workload_started_monotonic=1000
    )
    assert not report["ok"]
    assert any(error["error"] == "missing monotonic timestamp" for error in report["errors"])


def test_window_comparisons_do_not_invent_latency_thresholds():
    rows = complete_events()
    for index, row in enumerate(rows["chat"]):
        if "queueWaitMs" in row:
            row["queueWaitMs"] = 10_000 + index * 1000
    report = summarize_timing_windows(
        rows, list(rows), duration=1800, workload_started_monotonic=1000
    )
    assert report["ok"]
    assert report["comparisons"]["chat.db_acquisition_ms"]["p95_ms"] == [
        11_000,
        15_000,
        19_000,
        23_000,
        27_000,
    ]


@pytest.mark.parametrize("failure", [BrokenPipeError, OSError, ValueError])
def test_sink_errors_preserve_checkout_permit_and_cancelled_http_wait(
    failure, telemetry_sink, observed_http_pools, monkeypatch
):
    from httpcore._async.connection_pool import AsyncPoolRequest

    def fail_write(_data):
        raise failure("private sink error")

    monkeypatch.setattr(telemetry_sink, "_write_bytes", fail_write)
    connection = object()
    database_error = RuntimeError("original DB failure")

    class Pool:
        fail = False

        def connect(self):
            if self.fail:
                raise database_error
            return connection

    pool = Pool()
    instrument_pool_connect(pool)
    assert pool.connect() is connection
    pool.fail = True
    with pytest.raises(RuntimeError) as raised:
        pool.connect()
    assert raised.value is database_error

    async def run():
        admission_error = RuntimeError("original admission failure")

        class Budget:
            fail = False
            active = False

            @asynccontextmanager
            async def permit(self):
                if self.fail:
                    raise admission_error
                self.active = True
                try:
                    yield connection
                finally:
                    self.active = False

        instrument_async_permit(Budget, "provider_admission_wait_ms")
        budget = Budget()
        async with budget.permit() as admitted:
            assert admitted is connection
            assert budget.active
        assert not budget.active
        budget.fail = True
        with pytest.raises(RuntimeError) as raised:
            async with budget.permit():
                pytest.fail("rejected admission entered its body")
        assert raised.value is admission_error

        task = asyncio.create_task(AsyncPoolRequest(object()).wait_for_connection())
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())
    report = read_telemetry(telemetry_sink.path)
    assert not report["ok"]
    assert report["events"] == []
    assert report["health"]["dropped"] == 5
    assert report["health"]["attempted"] == 5
    assert report["health"]["written"] == 0
    assert "private sink error" not in json.dumps(report)


def test_concurrent_dedicated_records_cannot_interleave_with_stdout(telemetry_sink, capsys):
    from concurrent.futures import ThreadPoolExecutor

    def write(worker):
        for index in range(30):
            # More than PIPE_BUF: correctness must come from the sink lock,
            # not an assumption that print/file writes happen to be atomic.
            emit_telemetry(
                {
                    "event": "test.concurrent",
                    "worker": worker,
                    "index": index,
                    "padding": "x" * 8192,
                }
            )
            print("unrelated stdout noise", end="")

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(write, range(6)))
    report = read_telemetry(telemetry_sink.path)
    assert report["ok"], report["errors"]
    assert len(report["events"]) == 180
    assert [row["telemetrySequence"] for row in report["events"]] == list(range(1, 181))
    assert {(row["worker"], row["index"]) for row in report["events"]} == {
        (worker, index) for worker in range(6) for index in range(30)
    }
    assert "unrelated stdout noise" in capsys.readouterr().out


def test_partial_record_and_failed_health_write_never_silently_pass(telemetry_sink, monkeypatch):
    original_write = telemetry_sink._write_bytes

    def partial(data):
        original_write(data[:20])
        raise OSError("partial write")

    monkeypatch.setattr(telemetry_sink, "_write_bytes", partial)
    assert (
        emit_telemetry({"event": "capacity.wait", "metric": "db_acquisition_ms", "elapsedMs": 1})
        is False
    )
    report = read_telemetry(telemetry_sink.path)
    assert not report["ok"]
    assert {error["error"] for error in report["errors"]} >= {
        "truncated telemetry line",
        "malformed telemetry line",
        "telemetry sink reported dropped records or write errors",
    }


def test_health_write_failure_does_not_throw_or_hide_behind_old_health(telemetry_sink, monkeypatch):
    original_pwrite = telemetry.os.pwrite

    def fail_status(fd, data, offset):
        if fd == telemetry_sink._health_fd:
            raise OSError("health write failed")
        return original_pwrite(fd, data, offset)

    monkeypatch.setattr(telemetry.os, "pwrite", fail_status)
    assert emit_telemetry({"event": "capacity.wait", "metric": "db_acquisition_ms", "elapsedMs": 1})
    report = read_telemetry(telemetry_sink.path)
    assert not report["ok"]
    assert any(
        error["error"] == "telemetry health is behind recorded events" for error in report["errors"]
    )


def test_reader_rejects_corruption_stale_health_and_non_boundary_ranges(telemetry_sink):
    assert emit_telemetry({"event": "capacity.wait", "metric": "db_acquisition_ms", "elapsedMs": 1})
    report = read_telemetry(
        telemetry_sink.path, completed_after_monotonic=telemetry_sink.last_at + 1
    )
    assert not report["ok"]
    assert any(error["error"] == "stale telemetry health" for error in report["errors"])
    assert not read_telemetry(telemetry_sink.path, start_byte=1)["ok"]
    with telemetry_sink.path.open("ab") as handle:
        handle.write(b'{"event":"a"}{"event":"b"}\n')
    assert not read_telemetry(telemetry_sink.path)["ok"]
    telemetry_sink.path.with_suffix(".jsonl.health").write_bytes(b"corrupt")
    assert any(
        error["error"] == "telemetry health unavailable or corrupt"
        for error in read_telemetry(telemetry_sink.path)["errors"]
    )


def test_mirrored_provider_identity_is_allowlisted_and_production_record_is_unchanged():
    previous = logging.getLogRecordFactory()
    try:
        install_event_timestamps()
        payload = {
            "event": "provider.call_finished",
            "jobId": "job-1",
            "attempt": 2,
            "providerStartedAtMonotonicMs": 10,
            "providerCompletedAtMonotonicMs": 20,
            "body": "private dialogue",
            "api_key": "private credential",
        }
        message = json.dumps(payload)
        record = logging.getLogRecordFactory()("test", logging.INFO, "", 1, message, (), None)
        assert record.getMessage() == message
        mirrored = read_telemetry(telemetry._sink.path)["events"][0]
        assert mirrored["jobId"] == "job-1" and mirrored["attempt"] == 2
        assert mirrored["providerStartedAtMonotonicMs"] == 10
        assert mirrored["providerCompletedAtMonotonicMs"] == 20
        assert "private dialogue" not in json.dumps(mirrored)
        assert "private credential" not in json.dumps(mirrored)
    finally:
        logging.setLogRecordFactory(previous)


def test_actual_http_completion_emitter_is_mirrored_with_only_counter_fields():
    from relationship_quest_chat.operations.events import emit_operational_event

    previous = logging.getLogRecordFactory()
    logger = logging.getLogger("capacity-test-http")
    previous_level = logger.level
    try:
        install_event_timestamps()
        logger.setLevel(logging.INFO)
        emit_operational_event(
            logger,
            "http.request.completed",
            role="api",
            method="GET",
            route="/v1/runs/{run_id}/generation",
            statusClass="4xx",
            requestId="request-1",
            latencyMs=10,
        )
        report = read_telemetry(telemetry._sink.path)
        assert report["ok"]
        assert len(report["events"]) == 1
        row = report["events"][0]
        assert {
            key: value
            for key, value in row.items()
            if not key.startswith("telemetry") and key != MONOTONIC_FIELD
        } == {
            "event": "http.request.completed",
            "method": "GET",
            "route": "/v1/runs/{run_id}/generation",
            "statusClass": "4xx",
            "requestId": "request-1",
        }
        private = json.dumps(
            {
                "event": "http.request.completed",
                "method": "POST",
                "route": "/v1/runs/{run_id}/messages:stream",
                "statusClass": "2xx",
                "body": "private body",
                "token": "private token",
            }
        )
        logging.getLogRecordFactory()("test", logging.INFO, "", 1, private, (), None)
        assert "private body" not in json.dumps(read_telemetry(telemetry._sink.path)["events"])
        assert "private token" not in json.dumps(read_telemetry(telemetry._sink.path)["events"])
    finally:
        logging.setLogRecordFactory(previous)
        logger.setLevel(previous_level)


def test_sink_close_is_idempotent_and_releases_both_descriptors(telemetry_sink):
    descriptors = [telemetry_sink._fd, telemetry_sink._health_fd]
    telemetry_sink.close()
    telemetry_sink.close()
    for fd in descriptors:
        with pytest.raises(OSError):
            telemetry.os.fstat(fd)
    assert telemetry_sink._fd is None and telemetry_sink._health_fd is None


def test_actual_assessment_start_is_mirrored_with_identity_and_queue_age_only():
    from relationship_quest_chat.operations.events import emit_operational_event

    previous = logging.getLogRecordFactory()
    logger = logging.getLogger("capacity-test-assessment")
    previous_level = logger.level
    try:
        install_event_timestamps()
        logger.setLevel(logging.INFO)
        emit_operational_event(
            logger,
            "assessment.started",
            role="assessment",
            runId="run-1",
            turnNo=2,
            jobAgeMs=2501,
        )
        result = read_telemetry(telemetry._sink.path)
        assert result["ok"]
        event = result["events"][0]
        assert event["runId"] == "run-1" and event["turnNo"] == 2
        assert event["jobAgeMs"] == 2501 and event["role"] == "assessment"
        assert MONOTONIC_FIELD in event
        payload = {
            "event": "assessment.started",
            "runId": "run-2",
            "turnNo": 1,
            "role": "assessment",
            "jobAgeMs": 3,
            "body": "private transcript",
            "token": "private credential",
        }
        logging.getLogRecordFactory()("test", logging.INFO, "", 1, json.dumps(payload), (), None)
        assert "private" not in json.dumps(read_telemetry(telemetry._sink.path)["events"])
    finally:
        logging.setLogRecordFactory(previous)
        logger.setLevel(previous_level)
