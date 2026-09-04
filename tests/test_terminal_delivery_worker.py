from __future__ import annotations

import asyncio
import io
import json
import logging
import time
from pathlib import Path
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
    TerminalDeliveryStatus,
    TextSegment,
)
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
        self.failed: list[tuple[int, dict[str, object]]] = []
        self.recovered_calls = 0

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

    def fail_terminal_delivery_job(self, event_id, **kwargs):
        self.failed.append((event_id, kwargs))


class _Client:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.delivered: list[TerminalDeliveryJob] = []

    def deliver(self, job: TerminalDeliveryJob) -> None:
        if self.error is not None:
            raise self.error
        self.delivered.append(job)


def _job(*, attempts: int = 1, event_type: str = "output_ready") -> TerminalDeliveryJob:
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
        created_at=time.time(),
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
    assert repo.failed == []
    assert "terminal_delivery.delivered" in _events(caplog)


def test_retryable_error_schedules_backoff_by_attempt(caplog: pytest.LogCaptureFixture) -> None:
    repo = _Repo()
    client = _Client(ApiSvcHttpError("busy", status_code=503, retryable=True))
    worker = TerminalDeliveryWorker(repo, client=client, max_attempts=5, backoff_base_seconds=2.0)
    with caplog.at_level(logging.INFO):
        asyncio.run(worker._process(_job(attempts=3)))
    assert repo.completed == []
    assert repo.failed == [
        (
            11,
            {
                "claim_version": 3,
                "error_code": "TERMINAL_DELIVERY_RETRYABLE",
                "retry_delay_seconds": 8.0,
            },
        )
    ]
    assert "terminal_delivery.retry" in _events(caplog)


def test_exhausted_retryable_error_fails_without_delay(caplog: pytest.LogCaptureFixture) -> None:
    repo = _Repo()
    client = _Client(ApiSvcHttpError("down", retryable=True))
    worker = TerminalDeliveryWorker(repo, client=client, max_attempts=3)
    with caplog.at_level(logging.INFO):
        asyncio.run(worker._process(_job(attempts=3)))
    assert repo.failed[0][1]["retry_delay_seconds"] is None
    assert repo.failed[0][1]["error_code"] == "TERMINAL_DELIVERY_RETRYABLE"
    assert "terminal_delivery.failed" in _events(caplog)


def test_conflict_is_permanent_regardless_of_attempts(caplog: pytest.LogCaptureFixture) -> None:
    repo = _Repo()
    client = _Client(ApiSvcHttpError("stale", status_code=409))
    worker = TerminalDeliveryWorker(repo, client=client, max_attempts=8)
    with caplog.at_level(logging.INFO):
        asyncio.run(worker._process(_job(attempts=1)))
    assert repo.failed == [
        (
            11,
            {
                "claim_version": 3,
                "error_code": "TERMINAL_DELIVERY_PERMANENT",
                "retry_delay_seconds": None,
            },
        )
    ]
    assert "terminal_delivery.failed" in _events(caplog)


def test_error_classification() -> None:
    assert _terminal_delivery_retryable(ApiSvcHttpError("r", status_code=429, retryable=True))
    assert _terminal_delivery_retryable(ApiSvcHttpError("r", status_code=502, retryable=True))
    assert _terminal_delivery_retryable(ApiSvcHttpError("r", retryable=True))
    assert _terminal_delivery_retryable(RuntimeError("unexpected"))
    assert not _terminal_delivery_retryable(ApiSvcHttpError("p", status_code=401))
    assert not _terminal_delivery_retryable(ApiSvcHttpError("p", status_code=404))
    assert not _terminal_delivery_retryable(ApiSvcHttpError("p", status_code=409))
    assert not _terminal_delivery_retryable(ValueError("bad payload"))


def test_heartbeat_renews_the_lease_while_delivering() -> None:
    class _SlowClient:
        def deliver(self, _job):
            time.sleep(0.12)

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
        return _Response(b'{"outcome":"applied"}')

    client = HttpTerminalDeliveryClient(
        base_url="http://api:8000/", internal_token="tok", timeout_seconds=4.5, opener=opener
    )
    job = _job()
    client.deliver(job)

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
    assert seen["body"]["data"] == {"attempt": 1, "turnNo": 2}


@pytest.mark.parametrize(
    ("code", "retryable"),
    [(429, True), (500, True), (503, True), (400, False), (401, False), (409, False)],
)
def test_http_client_maps_status_codes(code: int, retryable: bool) -> None:
    def opener(request, *, timeout):
        raise HTTPError(request.full_url, code, "x", {}, io.BytesIO(b""))

    client = HttpTerminalDeliveryClient(base_url="http://api", opener=opener)
    with pytest.raises(ApiSvcHttpError) as info:
        client.deliver(_job())
    assert info.value.status_code == code
    assert info.value.retryable is retryable


def test_http_client_treats_transport_errors_as_retryable() -> None:
    def opener(_request, *, timeout):
        raise URLError("refused")

    client = HttpTerminalDeliveryClient(base_url="http://api", opener=opener)
    with pytest.raises(ApiSvcHttpError) as info:
        client.deliver(_job())
    assert info.value.retryable is True
    assert info.value.status_code is None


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
        retry_delay_seconds=5,
    )
    assert repository.claim_terminal_delivery_jobs(batch=10, lease_seconds=30) == ()
    clock.now += 6
    (again,) = repository.claim_terminal_delivery_jobs(batch=10, lease_seconds=30)
    assert again.attempts == 2
    assert again.claim_version == job.claim_version + 1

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
        retry_delay_seconds=0,
    )
    (again,) = outbox.claim_terminal_delivery_jobs(batch=10, lease_seconds=30)
    assert again.attempts == 2
    assert again.claim_version == job.claim_version + 1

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
