"""Fence races against real admission transactions, and recovery of a fenced attempt."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from relationship_quest_chat.adapters.storage.postgres.generation_recovery import (
    recover_generations,
)
from relationship_quest_chat.domain.turn_output import (
    GENERATION_NOT_ADMITTED,
    GenerationExecutionMode,
    GenerationStatus,
    generation_user_text_fingerprint,
)
from relationship_quest_chat.ports.chapter_run_repository import GenerationInProgress
from tests.support.run_scenarios import created_run, postgres_contract_repository

pytestmark = pytest.mark.pg

RUN = "fence-race-run"
OWNER = "fence-owner"


def _repository(engine, *, run_events_enabled=False):
    repository = postgres_contract_repository(engine, run_events_enabled=run_events_enabled)
    created_run(repository, RUN, user_id=OWNER)
    return repository


def _admit(repository, *, target=None):
    kwargs = {} if target is None else {"target_attempt": target}
    return repository.start_generation_attempt(
        RUN,
        "m-1",
        "hello",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=None,
        lease_seconds=30,
        **kwargs,
    )


def _fence(repository, target=1):
    return repository.fence_generation_attempt(
        RUN,
        "m-1",
        user_id=OWNER,
        target_attempt=target,
        opening=False,
        user_text_fingerprint=generation_user_text_fingerprint("hello"),
    )


def _pause_after_first(repository, method: str):
    """Hold the first call of `method` inside its still-open transaction."""
    inner = repository._inner
    original = getattr(inner, method)
    reached, release = Event(), Event()

    def paused(*args, **kwargs):
        result = original(*args, **kwargs)
        if not reached.is_set():
            reached.set()
            assert release.wait(10)
        return result

    setattr(inner, method, paused)
    return reached, release


def _accepted_count(repository, job_id):
    return sum(
        1
        for event in repository.generation_events_after(RUN, after_event_id=0)
        if event.job_id == job_id and event.event_type == "accepted"
    )


def test_fence_waits_for_an_open_admission_and_returns_its_job_unchanged(pg_clean):
    repository = _repository(pg_clean)
    reached, release = _pause_after_first(repository, "_insert_generation_event")
    with ThreadPoolExecutor(2) as pool:
        admission = pool.submit(_admit, repository)
        assert reached.wait(10)
        fence = pool.submit(_fence, repository)
        # The admission still holds the run row; the fence cannot decide yet.
        with pytest.raises(TimeoutError):
            fence.result(timeout=0.5)
        release.set()
        started = admission.result(timeout=10)
        fenced = fence.result(timeout=10)

    assert fenced.job.job_id == started.job.job_id
    assert fenced.job.attempts == 1
    assert fenced.job.status is GenerationStatus.GENERATING_TEXT
    assert fenced.terminal is None
    assert _accepted_count(repository, started.job.job_id) == 1


def test_admission_that_loses_to_a_fence_starts_nothing(pg_clean):
    repository = _repository(pg_clean)
    reached, release = _pause_after_first(repository, "_record_unadmitted_attempt")
    with ThreadPoolExecutor(2) as pool:
        fence = pool.submit(_fence, repository)
        assert reached.wait(10)
        admission = pool.submit(_admit, repository)
        with pytest.raises(TimeoutError):
            admission.result(timeout=0.5)
        release.set()
        fenced = fence.result(timeout=10)
        with pytest.raises(GenerationInProgress):
            admission.result(timeout=10)

    assert fenced.job.status is GenerationStatus.FAILED
    assert _accepted_count(repository, fenced.job.job_id) == 1
    # The delayed exact retry of that attempt only replays the fenced failure.
    late = _admit(repository, target=1)
    assert late.job.attempts == 1
    assert late.terminal.payload["errorCode"] == GENERATION_NOT_ADMITTED
    assert _accepted_count(repository, fenced.job.job_id) == 1


def test_recovery_treats_a_fenced_attempt_as_an_ordinary_failure(pg_clean):
    repository = _repository(pg_clean, run_events_enabled=True)
    first = _admit(repository)
    repository.fail_generation(
        first.job.job_id,
        error_code="CLIENT_DISCONNECTED",
        retryable=True,
        message="",
        claim_attempt=1,
    )
    fenced = _fence(repository, target=2)

    reference = dict(
        ownerId=OWNER,
        runId=RUN,
        jobId=fenced.job.job_id,
        attempt=2,
        clientMessageId="m-1",
        executionMode="inline",
    )
    result = recover_generations(pg_clean, [reference])[0]
    assert result["errorCode"] is None
    event = result["runEvent"]
    assert event["outcome"] == "FAILED"
    assert event["attempt"] == 2
    assert event["errorCode"] == GENERATION_NOT_ADMITTED
    assert event["retryable"] is True
    assert event["terminalEventId"] == str(fenced.terminal.event_id)
    assert fenced.terminal.payload["runEvent"]["eventId"] == event["eventId"]
