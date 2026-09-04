from __future__ import annotations

import asyncio
import io
import json
import logging
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError, URLError

import pytest

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.outbound.api_svc import (
    ApiSvcHttpError,
    HttpTerminalDeliveryClient,
    terminal_delivery_body,
)
from relationship_quest_chat.adapters.outbound.catalog import (
    API_SVC_APPLY_TERMINAL,
    OUTBOUND_INTERNAL_APIS,
)
from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.config import RuntimeSettings, SettingsError
from relationship_quest_chat.domain.turn_output import (
    GenerationExecutionMode,
    TerminalDeliveryJob,
    TerminalDeliveryQueueSnapshot,
    TerminalDeliveryStatus,
    TextSegment,
)
from relationship_quest_chat.terminal_delivery_worker import __main__ as delivery_main
from relationship_quest_chat.terminal_delivery_worker.loop import (
    TerminalDeliveryWorker,
    _terminal_delivery_retryable,
)
from tests.test_split_run_repository_contract import _created, postgres_contract_repository


class _Repo:
    def __init__(self, jobs: tuple[TerminalDeliveryJob, ...] = ()) -> None:
        self.jobs = list(jobs)
        self.renewals = 0
        self.completed: list[tuple[int, int]] = []
        self.retried: list[tuple[int, dict[str, object]]] = []
        self.dead_lettered: list[tuple[int, dict[str, object]]] = []
        self.recovered_calls = 0
        self.snapshot_calls = 0

    def recover_expired_terminal_delivery_leases(self) -> int:
        self.recovered_calls += 1
        return 0

    def claim_terminal_delivery_jobs(self, *, batch, lease_seconds):
        claimed, self.jobs = tuple(self.jobs[:batch]), self.jobs[batch:]
        return claimed

    def renew_terminal_delivery_lease(self, *_args, **_kwargs):
        self.renewals += 1

    def complete_terminal_delivery(self, event_id, *, claim_version):
        self.completed.append((event_id, claim_version))

    def retry_terminal_delivery_job(self, event_id, **kwargs):
        self.retried.append((event_id, kwargs))

    def dead_letter_terminal_delivery_job(self, event_id, **kwargs):
        self.dead_lettered.append((event_id, kwargs))

    def terminal_delivery_queue_snapshot(self):
        self.snapshot_calls += 1
        return TerminalDeliveryQueueSnapshot(
            pending_count=4,
            ready_lane_count=2,
            active_lane_count=1,
            oldest_unresolved_age_seconds=12.5,
            oldest_blocked_lane_age_seconds=7.25,
        )


class _Client:
    def __init__(
        self,
        error: Exception | None = None,
        outcome: str = "applied",
    ) -> None:
        self.error = error
        self.outcome = outcome
        self.delivered: list[TerminalDeliveryJob] = []

    def deliver(self, job: TerminalDeliveryJob) -> str:
        if self.error is not None:
            raise self.error
        self.delivered.append(job)
        return self.outcome


def _job(
    *,
    attempts: int = 1,
    event_type: str = "output_ready",
    created_at: datetime | float | None = None,
) -> TerminalDeliveryJob:
    return TerminalDeliveryJob(
        event_id=11,
        job_id="job",
        run_id="run",
        turn_no=2,
        user_id="42",
        client_message_id="msg",
        event_type=event_type,
        generation_attempt=1,
        execution_mode=GenerationExecutionMode.WORKER,
        payload={"attempt": 1, "turnNo": 2},
        status=TerminalDeliveryStatus.RUNNING,
        attempts=attempts,
        claim_version=3,
        created_at=time.time() if created_at is None else created_at,
    )


def _events(caplog: pytest.LogCaptureFixture) -> list[str]:
    names = []
    for record in caplog.records:
        try:
            names.append(json.loads(record.message)["event"])
        except (ValueError, KeyError, TypeError):
            continue
    return names


def test_success_completes_the_claim_and_emits_delivered(
    caplog: pytest.LogCaptureFixture,
) -> None:
    repo = _Repo((_job(),))
    client = _Client()
    worker = TerminalDeliveryWorker(repo, client=client, lease_seconds=60)
    with caplog.at_level(logging.INFO):
        assert asyncio.run(worker.run_once()) == 1
    assert repo.recovered_calls == 1
    assert [job.event_id for job in client.delivered] == [11]
    assert repo.completed == [(11, 3)]
    assert repo.retried == []
    assert repo.dead_lettered == []
    assert "turn_result_delivery.delivered" in _events(caplog)


def test_obsolete_outcome_completes_the_claim(caplog: pytest.LogCaptureFixture) -> None:
    repo = _Repo()
    client = _Client(outcome="obsolete")
    worker = TerminalDeliveryWorker(repo, client=client)
    with caplog.at_level(logging.INFO):
        asyncio.run(worker._process(_job()))
    assert repo.completed == [(11, 3)]
    event = json.loads(caplog.records[-1].message)
    assert event["event"] == "turn_result_delivery.delivered"
    assert event["resolution"] == "obsolete"
    assert event["statusClass"] == "2xx"


def test_retryable_error_schedules_capped_jittered_backoff(
    caplog: pytest.LogCaptureFixture,
) -> None:
    repo = _Repo()
    client = _Client(
        ApiSvcHttpError("busy", status_code=503, code="UPSTREAM_UNAVAILABLE", retryable=True)
    )
    worker = TerminalDeliveryWorker(
        repo,
        client=client,
        backoff_base_seconds=2.0,
        max_backoff_seconds=60,
        jitter=lambda _low, _high: 1.2,
    )
    with caplog.at_level(logging.INFO):
        asyncio.run(worker._process(_job(attempts=10_000)))
    assert repo.completed == []
    assert repo.retried == [
        (
            11,
                {
                    "claim_version": 3,
                    "error_code": "UPSTREAM_UNAVAILABLE",
                    "retry_delay_seconds": 60.0,
                    "last_http_status": 503,
                },
        )
    ]
    assert repo.dead_lettered == []
    assert "turn_result_delivery.retry" in _events(caplog)


@pytest.mark.parametrize(
    ("status_code", "code", "retryable", "expected"),
    [
        (401, "AUTHENTICATION_ERROR", False, "dead_letter"),
        (403, "AUTHENTICATION_ERROR", False, "dead_letter"),
        (409, "IDENTITY_CONFLICT", False, "dead_letter"),
        (400, "CONTRACT_VIOLATION", False, "dead_letter"),
        (422, "CONTRACT_VIOLATION", False, "dead_letter"),
        (429, "RATE_LIMITED", True, "retry"),
        (500, "UPSTREAM_ERROR", True, "retry"),
        (503, "UPSTREAM_ERROR", True, "retry"),
        (None, "TIMEOUT", True, "retry"),
    ],
)
def test_delivery_error_policy(
    status_code: int | None,
    code: str,
    retryable: bool,
    expected: str,
) -> None:
    repo = _Repo()
    client = _Client(
        ApiSvcHttpError("classified", status_code=status_code, code=code, retryable=retryable)
    )
    worker = TerminalDeliveryWorker(repo, client=client, jitter=lambda _low, _high: 1.0)
    asyncio.run(worker._process(_job()))
    assert bool(repo.retried) is (expected == "retry")
    assert bool(repo.dead_lettered) is (expected == "dead_letter")
    recorded = (repo.retried or repo.dead_lettered)[0]
    assert recorded[1]["error_code"] == code
    assert recorded[1]["last_http_status"] == status_code


def test_transport_failure_persists_no_http_status() -> None:
    repo = _Repo()
    worker = TerminalDeliveryWorker(
        repo,
        client=_Client(ApiSvcHttpError("offline", code="NETWORK_ERROR", retryable=True)),
        jitter=lambda _low, _high: 1.0,
    )

    asyncio.run(worker._process(_job()))

    assert repo.retried[0][1]["last_http_status"] is None


@pytest.mark.parametrize(
    ("age", "expected"),
    [(timedelta(minutes=1), "retry"), (timedelta(minutes=6), "dead_letter")],
)
def test_unknown_turn_uses_five_minute_creation_grace(
    age: timedelta,
    expected: str,
) -> None:
    now = datetime(2026, 9, 4, 12, tzinfo=UTC)
    repo = _Repo()
    client = _Client(
        ApiSvcHttpError(
            "not visible yet", status_code=404, code="UNKNOWN_TURN", retryable=False
        )
    )
    worker = TerminalDeliveryWorker(
        repo,
        client=client,
        now=lambda: now,
        jitter=lambda _low, _high: 1.0,
    )
    asyncio.run(worker._process(_job(created_at=now - age)))
    assert bool(repo.retried) is (expected == "retry")
    assert bool(repo.dead_lettered) is (expected == "dead_letter")


def test_error_classification() -> None:
    assert _terminal_delivery_retryable(
        ApiSvcHttpError("r", status_code=429, code="RATE_LIMITED", retryable=True)
    )
    assert _terminal_delivery_retryable(
        ApiSvcHttpError("r", status_code=502, code="UPSTREAM_ERROR", retryable=True)
    )
    assert _terminal_delivery_retryable(ApiSvcHttpError("r", code="NETWORK", retryable=True))
    assert _terminal_delivery_retryable(RuntimeError("unexpected"))
    assert not _terminal_delivery_retryable(
        ApiSvcHttpError("p", status_code=401, code="AUTHENTICATION_ERROR")
    )
    assert not _terminal_delivery_retryable(
        ApiSvcHttpError("p", status_code=404, code="UNKNOWN_TURN")
    )
    assert not _terminal_delivery_retryable(
        ApiSvcHttpError("p", status_code=409, code="IDENTITY_CONFLICT")
    )
    assert not _terminal_delivery_retryable(ValueError("bad payload"))


def test_queue_snapshot_is_emitted_at_most_once_per_30_seconds(
    caplog: pytest.LogCaptureFixture,
) -> None:
    clock = _Clock()
    repo = _Repo()
    worker = TerminalDeliveryWorker(repo, client=_Client(), monotonic_clock=clock)

    def queue_event_count() -> int:
        return sum(
            json.loads(record.message).get("event") == "turn_result_delivery.queue"
            for record in caplog.records
        )

    async def exercise() -> None:
        await worker.run_once()
        await worker.run_once()
        while queue_event_count() < 1:
            await asyncio.sleep(0)
        clock.now += 30
        await worker.run_once()
        while queue_event_count() < 2:
            await asyncio.sleep(0)

    with caplog.at_level(logging.INFO):
        asyncio.run(exercise())
    queue_events = [
        json.loads(record.message)
        for record in caplog.records
        if json.loads(record.message)["event"] == "turn_result_delivery.queue"
    ]
    assert repo.snapshot_calls == 2
    assert queue_events == [
        {
            "schemaVersion": "rqc-ops-event-v1",
            "event": "turn_result_delivery.queue",
            "pending": 4,
            "readyLanes": 2,
            "activeLanes": 1,
            "oldestPendingSeconds": 12.5,
            "oldestBlockedLaneSeconds": 7.25,
        },
        {
            "schemaVersion": "rqc-ops-event-v1",
            "event": "turn_result_delivery.queue",
            "pending": 4,
            "readyLanes": 2,
            "activeLanes": 1,
            "oldestPendingSeconds": 12.5,
            "oldestBlockedLaneSeconds": 7.25,
        },
    ]


def test_queue_snapshot_query_failure_does_not_delay_claims_and_advances_cadence() -> None:
    calls: list[str] = []

    class _FailingSnapshotRepo(_Repo):
        def claim_terminal_delivery_jobs(self, *, batch, lease_seconds):
            calls.append("claim")
            return super().claim_terminal_delivery_jobs(
                batch=batch,
                lease_seconds=lease_seconds,
            )

        def terminal_delivery_queue_snapshot(self):
            calls.append("snapshot")
            self.snapshot_calls += 1
            raise RuntimeError("telemetry storage unavailable")

    repo = _FailingSnapshotRepo((_job(),))
    worker = TerminalDeliveryWorker(repo, client=_Client())

    async def exercise() -> tuple[int, int]:
        first = await worker.run_once()
        while repo.snapshot_calls < 1:
            await asyncio.sleep(0)
        return first, await worker.run_once()

    assert asyncio.run(exercise()) == (1, 0)
    assert calls[:2] == ["claim", "snapshot"]
    assert repo.snapshot_calls == 1
    assert repo.completed == [(11, 3)]


def test_blocked_queue_snapshot_cannot_delay_claimed_delivery_or_consume_lease() -> None:
    snapshot_started = threading.Event()
    release_snapshot = threading.Event()

    class _BlockedSnapshotRepo(_Repo):
        def terminal_delivery_queue_snapshot(self):
            snapshot_started.set()
            assert release_snapshot.wait(timeout=2)
            return super().terminal_delivery_queue_snapshot()

    async def exercise() -> None:
        delivered = asyncio.Event()
        loop = asyncio.get_running_loop()

        class _ObservedClient(_Client):
            def deliver(self, job):
                loop.call_soon_threadsafe(delivered.set)
                return super().deliver(job)

        repo = _BlockedSnapshotRepo((_job(),))
        worker = TerminalDeliveryWorker(repo, client=_ObservedClient(), lease_seconds=0.09)
        run = asyncio.create_task(worker.run_once())
        assert await asyncio.to_thread(snapshot_started.wait, 1)
        await asyncio.wait_for(delivered.wait(), timeout=0.05)
        assert await asyncio.wait_for(run, timeout=0.05) == 1
        assert repo.completed == [(11, 3)]
        release_snapshot.set()
        await asyncio.sleep(0)

    asyncio.run(exercise())


def test_timed_out_snapshot_stays_single_flight_while_delivery_continues() -> None:
    snapshot_started = threading.Event()
    release_snapshot = threading.Event()

    class _BlockedSnapshotRepo(_Repo):
        def terminal_delivery_queue_snapshot(self):
            self.snapshot_calls += 1
            snapshot_started.set()
            assert release_snapshot.wait(timeout=2)
            return TerminalDeliveryQueueSnapshot(
                pending_count=0,
                ready_lane_count=0,
                active_lane_count=0,
                oldest_unresolved_age_seconds=None,
                oldest_blocked_lane_age_seconds=None,
            )

    async def exercise() -> None:
        clock = _Clock()
        repo = _BlockedSnapshotRepo((_job(),))
        worker = TerminalDeliveryWorker(
            repo,
            client=_Client(),
            lease_seconds=0.09,
            monotonic_clock=clock,
        )
        try:
            assert await worker.run_once() == 1
            assert await asyncio.to_thread(snapshot_started.wait, 1)
            await asyncio.sleep(0.05)  # The telemetry await times out; its thread does not.

            for _ in range(3):
                clock.now += 30
                repo.jobs.append(_job())
                assert await asyncio.wait_for(worker.run_once(), timeout=0.1) == 1
                await asyncio.sleep(0.05)

            assert repo.snapshot_calls == 1
            assert len(repo.completed) == 4
        finally:
            release_snapshot.set()
            await asyncio.sleep(0.05)

    asyncio.run(exercise())


@pytest.mark.parametrize(("attempts", "expected"), [(1, 2.0), (2, 4.0)])
def test_retry_backoff_starts_at_base(attempts: int, expected: float) -> None:
    repo = _Repo()
    worker = TerminalDeliveryWorker(
        repo,
        client=_Client(
            ApiSvcHttpError(
                "busy", status_code=503, code="UPSTREAM_ERROR", retryable=True
            )
        ),
        backoff_base_seconds=2.0,
        jitter=lambda _low, _high: 1.0,
    )

    asyncio.run(worker._process(_job(attempts=attempts)))

    assert repo.retried[0][1]["retry_delay_seconds"] == expected


def test_queue_snapshot_emission_failure_does_not_delay_claims(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _Repo((_job(),))
    worker = TerminalDeliveryWorker(repo, client=_Client())

    def fail_queue_event(_logger, event, **_fields):
        if event == "turn_result_delivery.queue":
            raise ValueError("telemetry rejected")

    monkeypatch.setattr(
        "relationship_quest_chat.terminal_delivery_worker.loop.emit_operational_event",
        fail_queue_event,
    )

    async def exercise() -> tuple[int, int]:
        first = await worker.run_once()
        while repo.snapshot_calls < 1:
            await asyncio.sleep(0)
        return first, await worker.run_once()

    assert asyncio.run(exercise()) == (1, 0)
    assert repo.snapshot_calls == 1
    assert repo.completed == [(11, 3)]


def test_delivery_telemetry_failure_cannot_turn_done_into_dead_letter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _Repo()
    worker = TerminalDeliveryWorker(repo, client=_Client())

    def fail_delivery_event(_logger, event, **_fields):
        if event == "turn_result_delivery.delivered":
            raise ValueError("telemetry rejected")

    monkeypatch.setattr(
        "relationship_quest_chat.terminal_delivery_worker.loop.emit_operational_event",
        fail_delivery_event,
    )

    asyncio.run(worker._process(_job()))
    assert repo.completed == [(11, 3)]
    assert repo.retried == []
    assert repo.dead_lettered == []


def test_delivery_event_clamps_attempt_and_latency(
    caplog: pytest.LogCaptureFixture,
) -> None:
    clock = _Clock()

    class _SlowClient(_Client):
        def deliver(self, job):
            clock.now += 100_000
            return super().deliver(job)

    worker = TerminalDeliveryWorker(
        _Repo(),
        client=_SlowClient(),
        monotonic_clock=clock,
    )
    with caplog.at_level(logging.INFO):
        asyncio.run(worker._process(_job(attempts=1_000_001)))

    event = json.loads(caplog.records[-1].message)
    assert event["attempt"] == 1_000_000
    assert event["latencyMs"] == 86_400_000


def test_heartbeat_renews_the_lease_while_delivering() -> None:
    class _SlowClient:
        def deliver(self, _job):
            time.sleep(0.12)
            return "applied"

    repo = _Repo()
    worker = TerminalDeliveryWorker(repo, client=_SlowClient(), lease_seconds=0.09)
    asyncio.run(worker._process(_job()))
    assert repo.renewals >= 1
    assert repo.completed == [(11, 3)]


# -- HTTP client ------------------------------------------------------------------


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()
        return False


def test_http_client_posts_the_catalog_route_with_internal_token() -> None:
    seen = {}

    def opener(request, *, timeout):
        seen["url"] = request.full_url
        seen["method"] = request.get_method()
        seen["headers"] = {k.lower(): v for k, v in request.header_items()}
        seen["body"] = json.loads(request.data)
        seen["timeout"] = timeout
        return _Response(b'{"outcome":"new"}')

    client = HttpTerminalDeliveryClient(
        base_url="http://api:8000/", internal_token="tok", timeout_seconds=4.5, opener=opener
    )
    job = _job()
    assert client.deliver(job).value == "applied"

    assert API_SVC_APPLY_TERMINAL in OUTBOUND_INTERNAL_APIS
    assert seen["url"] == "http://api:8000/internal/chat-stream/turns/terminal"
    assert seen["method"] == "POST"
    assert seen["headers"]["x-rqc-internal-token"] == "tok"
    assert seen["timeout"] == 4.5
    assert seen["body"] == terminal_delivery_body(job)
    assert set(seen["body"]) == set(API_SVC_APPLY_TERMINAL.request_fields)
    assert seen["body"]["userId"] == "42"
    assert seen["body"]["clientMessageId"] == "msg"
    assert seen["body"]["eventId"] == 11
    assert seen["body"]["eventType"] == "output_ready"
    assert seen["body"]["executionMode"] == "worker"
    assert seen["body"]["occurredAt"].endswith("+00:00")
    assert seen["body"]["data"] == {"attempt": 1, "turnNo": 2}


def test_api_svc_terminal_catalog_declares_success_and_identity_conflict_contracts() -> None:
    assert "occurredAt" in API_SVC_APPLY_TERMINAL.request_fields
    assert API_SVC_APPLY_TERMINAL.optional_request_fields == ("occurredAt",)
    assert API_SVC_APPLY_TERMINAL.response_fields == ("outcome",)
    assert API_SVC_APPLY_TERMINAL.response_outcomes == ("new", "replay", "obsolete")
    assert API_SVC_APPLY_TERMINAL.error_responses == (
        (409, "detail.code", "GENERATION_IDENTITY_CONFLICT"),
    )


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        (b'{"outcome":"new"}', "applied"),
        (b'{"outcome":"replay"}', "applied"),
        (b'{"outcome":"obsolete"}', "obsolete"),
    ],
)
def test_http_client_classifies_success_outcomes(payload: bytes, expected: str) -> None:
    client = HttpTerminalDeliveryClient(
        base_url="http://api", opener=lambda *_args, **_kwargs: _Response(payload)
    )
    assert client.deliver(_job()).value == expected


def test_http_client_rejects_unknown_success_outcome() -> None:
    client = HttpTerminalDeliveryClient(
        base_url="http://api",
        opener=lambda *_args, **_kwargs: _Response(b'{"outcome":"applied"}'),
    )
    with pytest.raises(ApiSvcHttpError) as info:
        client.deliver(_job())
    assert info.value.code == "CONTRACT_VIOLATION"
    assert info.value.retryable is False


@pytest.mark.parametrize(
    ("status", "body", "expected_code", "retryable"),
    [
        (404, b"", "UNKNOWN_TURN", False),
        (
            409,
            b'{"detail":{"code":"GENERATION_IDENTITY_CONFLICT"}}',
            "GENERATION_IDENTITY_CONFLICT",
            False,
        ),
        (401, b"", "AUTHENTICATION_ERROR", False),
        (403, b"", "AUTHENTICATION_ERROR", False),
        (400, b"", "CONTRACT_VIOLATION", False),
        (422, b"", "CONTRACT_VIOLATION", False),
        (429, b"", "RATE_LIMITED", True),
        (500, b"", "UPSTREAM_ERROR", True),
        (503, b"", "UPSTREAM_ERROR", True),
    ],
)
def test_http_client_maps_status_codes(
    status: int, body: bytes, expected_code: str, retryable: bool
) -> None:
    def opener(request, *, timeout):
        raise HTTPError(request.full_url, status, "x", {}, io.BytesIO(body))

    client = HttpTerminalDeliveryClient(base_url="http://api", opener=opener)
    with pytest.raises(ApiSvcHttpError) as info:
        client.deliver(_job())
    assert info.value.status_code == status
    assert info.value.code == expected_code
    assert info.value.retryable is retryable


def test_http_client_treats_transport_errors_as_retryable() -> None:
    def opener(_request, *, timeout):
        raise URLError("refused")

    client = HttpTerminalDeliveryClient(base_url="http://api", opener=opener)
    with pytest.raises(ApiSvcHttpError) as info:
        client.deliver(_job())
    assert info.value.retryable is True
    assert info.value.status_code is None
    assert info.value.code == "NETWORK_ERROR"


@pytest.mark.parametrize(
    ("body_error", "expected_code"),
    [
        (TimeoutError("body read timed out"), "TIMEOUT"),
        (URLError("connection reset"), "NETWORK_ERROR"),
        (ConnectionResetError("connection reset"), "NETWORK_ERROR"),
    ],
)
def test_http_client_normalizes_transport_failure_while_reading_409_body(
    body_error: Exception,
    expected_code: str,
) -> None:
    class _FailingBody:
        def read(self):
            raise body_error

    def opener(request, *, timeout):
        raise HTTPError(request.full_url, 409, "conflict", {}, _FailingBody())

    client = HttpTerminalDeliveryClient(base_url="http://api", opener=opener)
    with pytest.raises(ApiSvcHttpError) as info:
        client.deliver(_job())
    assert info.value.code == expected_code
    assert info.value.retryable is True


# -- outbox enqueue ------------------------------------------------------------------


class _Clock:
    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def _repository(clock: _Clock) -> InMemoryChapterRunRepository:
    return InMemoryChapterRunRepository(
        clock,
        content_source=FileContentSource(Path(__file__).resolve().parents[1] / "data"),
    )


def test_committed_turn_enqueues_one_terminal_delivery_job() -> None:
    clock = _Clock()
    repository = _repository(clock)
    _created(repository, "run_outbox", user_id="user_outbox")
    started = repository.start_generation_attempt(
        "run_outbox",
        "message_outbox",
        "hello",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id="client_outbox",
        lease_seconds=30,
    )
    assert repository.claim_terminal_delivery_jobs(batch=10, lease_seconds=30) == ()

    before = repository.load_run("run_outbox")
    after = ChapterRuntime().commit_dialogue(
        before.snapshot, user_message="hello", character_dialogue="validated line."
    )
    repository.commit_generation_text(
        started.job.job_id,
        before=before.snapshot,
        after=after,
        expected_state_version=before.state_version,
        claim_attempt=started.job.attempts,
        segments=(TextSegment("segment-0", "validated line."),),
    )

    claimed = repository.claim_terminal_delivery_jobs(batch=10, lease_seconds=30)
    assert len(claimed) == 1
    job = claimed[0]
    assert job.event_type == "output_ready"
    assert job.job_id == started.job.job_id
    assert job.run_id == "run_outbox"
    assert job.user_id == "user_outbox"
    assert job.client_message_id == "message_outbox"
    assert job.execution_mode is GenerationExecutionMode.INLINE
    assert job.status is TerminalDeliveryStatus.RUNNING
    assert job.attempts == 1
    assert job.payload["turnNo"] == job.turn_no
    # A second claim must not hand out the leased row again.
    assert repository.claim_terminal_delivery_jobs(batch=10, lease_seconds=30) == ()

    # Retry path: failed with a delay becomes claimable only after the delay.
    repository.retry_terminal_delivery_job(
        job.event_id,
        claim_version=job.claim_version,
        error_code="TERMINAL_DELIVERY_RETRYABLE",
        last_http_status=503,
        retry_delay_seconds=5,
    )
    assert repository.claim_terminal_delivery_jobs(batch=10, lease_seconds=30) == ()
    clock.now += 6
    (again,) = repository.claim_terminal_delivery_jobs(batch=10, lease_seconds=30)
    assert again.attempts == 2
    assert again.claim_version == job.claim_version + 1
    assert again.last_http_status == 503

    # Expired lease is recovered, then completion is idempotent.
    clock.now += 31
    assert repository.recover_expired_terminal_delivery_leases() == 1
    (third,) = repository.claim_terminal_delivery_jobs(batch=10, lease_seconds=30)
    repository.complete_terminal_delivery(third.event_id, claim_version=third.claim_version)
    repository.complete_terminal_delivery(third.event_id, claim_version=0)
    assert repository.claim_terminal_delivery_jobs(batch=10, lease_seconds=30) == ()


def test_failed_generation_enqueues_terminal_delivery_too() -> None:
    clock = _Clock()
    repository = _repository(clock)
    _created(repository, "run_fail", user_id="user_fail")
    started = repository.start_generation_attempt(
        "run_fail",
        "message_fail",
        "hello",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id="client_fail",
        lease_seconds=30,
    )
    repository.fail_generation(
        started.job.job_id,
        error_code="PROVIDER_ERROR",
        retryable=False,
        message="provider failed",
        claim_attempt=started.job.attempts,
    )
    claimed = repository.claim_terminal_delivery_jobs(batch=10, lease_seconds=30)
    assert [job.event_type for job in claimed] == ["failed"]
    assert claimed[0].user_id == "user_fail"


@pytest.mark.pg
def test_postgres_outbox_round_trip(pg_clean) -> None:
    from relationship_quest_chat.adapters.storage.postgres.repository import (
        PostgresTerminalDeliveryRepository,
    )

    repository = postgres_contract_repository(pg_clean)
    _created(repository, "run_pg_outbox", user_id="pg-user")
    started = repository.start_generation_attempt(
        "run_pg_outbox",
        "message_pg",
        "hello",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id="client_pg",
        lease_seconds=30,
    )
    before = repository.load_run("run_pg_outbox")
    after = ChapterRuntime().commit_dialogue(
        before.snapshot, user_message="hello", character_dialogue="validated line."
    )
    repository.commit_generation_text(
        started.job.job_id,
        before=before.snapshot,
        after=after,
        expected_state_version=before.state_version,
        claim_attempt=started.job.attempts,
        segments=(TextSegment("segment-0", "validated line."),),
    )

    outbox = PostgresTerminalDeliveryRepository(pg_clean)
    assert outbox.recover_expired_terminal_delivery_leases() == 0
    (job,) = outbox.claim_terminal_delivery_jobs(batch=10, lease_seconds=30)
    assert job.event_type == "output_ready"
    assert job.job_id == started.job.job_id
    assert job.user_id == "pg-user"
    assert job.client_message_id == "message_pg"
    assert job.execution_mode is GenerationExecutionMode.INLINE
    assert job.attempts == 1
    assert job.payload["turnNo"] == job.turn_no
    assert outbox.claim_terminal_delivery_jobs(batch=10, lease_seconds=30) == ()

    renewed = outbox.renew_terminal_delivery_lease(
        job.event_id, claim_version=job.claim_version, lease_seconds=30
    )
    assert renewed.claim_version == job.claim_version

    outbox.retry_terminal_delivery_job(
        job.event_id,
        claim_version=job.claim_version,
        error_code="TERMINAL_DELIVERY_RETRYABLE",
        last_http_status=503,
        retry_delay_seconds=0,
    )
    (again,) = outbox.claim_terminal_delivery_jobs(batch=10, lease_seconds=30)
    assert again.attempts == 2
    assert again.claim_version == job.claim_version + 1
    assert again.last_http_status == 503

    outbox.complete_terminal_delivery(again.event_id, claim_version=again.claim_version)
    outbox.complete_terminal_delivery(again.event_id, claim_version=0)
    assert outbox.claim_terminal_delivery_jobs(batch=10, lease_seconds=30) == ()


# -- settings ------------------------------------------------------------------------


def test_validate_terminal_delivery_requires_database() -> None:
    with pytest.raises(SettingsError):
        RuntimeSettings.from_env({}).validate_terminal_delivery()


def test_validate_terminal_delivery_in_production_requires_api_svc() -> None:
    base = {
        "RQC_ENV": "production",
        "RQC_DATABASE_URL": "postgresql+psycopg://rqc:x@db/rqc",
        "RQC_INTERNAL_AUTH_TOKEN": "internal",
    }
    with pytest.raises(SettingsError):
        RuntimeSettings.from_env(base).validate_terminal_delivery()
    RuntimeSettings.from_env(
        {**base, "RQC_API_SVC_BASE_URL": "http://api:8000"}
    ).validate_terminal_delivery()
    with pytest.raises(SettingsError):
        RuntimeSettings.from_env(
            {
                "RQC_ENV": "production",
                "RQC_DATABASE_URL": "postgresql+psycopg://rqc:x@db/rqc",
                "RQC_API_SVC_BASE_URL": "http://api:8000",
            }
        ).validate_terminal_delivery()


def test_api_svc_settings_are_parsed() -> None:
    settings = RuntimeSettings.from_env(
        {
            "RQC_API_SVC_BASE_URL": "http://api:8000",
            "RQC_API_SVC_INTERNAL_TOKEN": "tok",
            "RQC_API_SVC_TIMEOUT_SECONDS": "3.5",
        }
    )
    assert settings.api_svc_base_url == "http://api:8000"
    assert settings.api_svc_internal_token == "tok"
    assert settings.api_svc_timeout_seconds == 3.5


def test_terminal_delivery_has_independent_concurrency_settings() -> None:
    settings = RuntimeSettings.from_env(
        {
            "RQC_TERMINAL_DELIVERY_MAX_IN_FLIGHT": "4",
            "RQC_TERMINAL_DELIVERY_MAX_BACKOFF_SECONDS": "60",
        }
    )

    assert settings.terminal_delivery_max_in_flight == 4
    assert settings.terminal_delivery_max_backoff_seconds == 60.0


def test_terminal_delivery_requires_k_plus_two_database_connections() -> None:
    settings = RuntimeSettings.from_env(
        {
            "RQC_DATABASE_URL": "postgresql+psycopg://rqc:x@db/rqc",
            "RQC_DB_POOL_SIZE": "4",
            "RQC_DB_MAX_OVERFLOW": "1",
            "RQC_INLINE_DB_MAX_CONCURRENCY": "1",
            "RQC_TERMINAL_DELIVERY_MAX_IN_FLIGHT": "4",
        }
    )

    with pytest.raises(SettingsError, match=r"terminal delivery requires K \+ 2 DB connections"):
        settings.validate_terminal_delivery()


def test_terminal_delivery_lease_exceeds_api_timeout() -> None:
    settings = RuntimeSettings.from_env(
        {
            "RQC_DATABASE_URL": "postgresql+psycopg://rqc:x@db/rqc",
            "RQC_WORKER_LEASE_SECONDS": "5",
            "RQC_API_SVC_TIMEOUT_SECONDS": "10",
        }
    )

    with pytest.raises(SettingsError, match="terminal delivery lease must exceed API timeout"):
        settings.validate_terminal_delivery()


def test_entrypoint_wires_dedicated_delivery_concurrency_and_backoff(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    class _Worker:
        def __init__(self, _repo, **kwargs) -> None:
            captured.update(kwargs)

        async def run_once(self) -> int:
            return 0

    monkeypatch.setattr(delivery_main, "build_postgres_engine", lambda *_args, **_kwargs: object())
    monkeypatch.setattr(
        delivery_main, "PostgresTerminalDeliveryRepository", lambda _engine: object()
    )
    monkeypatch.setattr(delivery_main, "HttpTerminalDeliveryClient", lambda **_kwargs: object())
    monkeypatch.setattr(delivery_main, "TerminalDeliveryWorker", _Worker)
    settings = RuntimeSettings.from_env(
        {
            "RQC_DATABASE_URL": "postgresql+psycopg://rqc:x@db/rqc",
            "RQC_API_SVC_BASE_URL": "http://api:8000",
            "RQC_GENERATION_MAX_IN_FLIGHT": "9",
            "RQC_WORKER_MAX_ATTEMPTS": "17",
            "RQC_TERMINAL_DELIVERY_MAX_IN_FLIGHT": "4",
            "RQC_TERMINAL_DELIVERY_MAX_BACKOFF_SECONDS": "60",
        }
    )

    assert asyncio.run(delivery_main._run(SimpleNamespace(once=True), settings)) == 0
    assert captured["max_in_flight"] == 4
    assert captured["max_backoff_seconds"] == 60.0
    assert "max_attempts" not in captured
