from __future__ import annotations

import asyncio

import pytest

from relationship_quest_chat.adapters.llm.gemini_native import GeminiNativePermanentAuthorError
from relationship_quest_chat.application.errors import AssessmentBacklog
from relationship_quest_chat.application.inline_generation import (
    InlineGenerationService,
    InlineGenerationSession,
    _provider_failure,
)
from relationship_quest_chat.domain.turn_output import (
    GenerationExecutionMode,
    GenerationJob,
    GenerationStatus,
    TurnOutputEvent,
)
from relationship_quest_chat.ports.author import ProviderUnconfigured
from relationship_quest_chat.ports.chapter_run_repository import IdempotencyKeyReused


class _Calls:
    async def run(self, operation, *args, **kwargs):
        return operation(*args, **kwargs)


class _Lease:
    released = False

    async def release(self):
        self.released = True


class _BlockingText:
    def __init__(self):
        self.calls = 0
        self.concurrent = 0
        self.maximum = 0
        self.closed = False
        self.block = asyncio.Event()

    def stream(self, _job):
        owner = self

        class Iterator:
            def __aiter__(self):
                return self

            async def __anext__(self):
                owner.calls += 1
                owner.concurrent += 1
                owner.maximum = max(owner.maximum, owner.concurrent)
                try:
                    await owner.block.wait()
                    raise StopAsyncIteration
                finally:
                    owner.concurrent -= 1

            async def aclose(self):
                owner.closed = True

        return Iterator()


class _Repo:
    def __init__(self):
        self.renewals = 0

    def renew_generation_lease(self, *_args, **_kwargs):
        self.renewals += 1

    def generation_terminal_event(self, *_args, **_kwargs):
        return None

    def fail_generation(self, job_id, *, error_code, retryable, claim_attempt, **_kwargs):
        return TurnOutputEvent(
            1,
            job_id,
            "run",
            1,
            "failed",
            {
                "attempt": claim_attempt,
                "errorCode": error_code,
                "retryable": retryable,
            },
        )


def _job(status=GenerationStatus.GENERATING_TEXT):
    return GenerationJob(
        "job",
        "run",
        1,
        "message",
        "hello",
        status,
        1,
        execution_mode=GenerationExecutionMode.INLINE,
    )


def test_heartbeat_keeps_one_anext_and_cancel_closes_provider() -> None:
    async def scenario():
        repo = _Repo()
        text = _BlockingText()
        lease = _Lease()
        service = object.__new__(InlineGenerationService)
        service._repository = repo
        service._text = text
        service._calls = _Calls()
        service._provider_timeout = 1
        service._heartbeat = 0.01
        service._lease_seconds = 1
        session = InlineGenerationSession(service, _job(), lease, None, None)
        events = session.events()
        try:
            assert (await anext(events)).comment == "keepalive"
            assert (await anext(events)).comment == "keepalive"
            assert text.calls == 1 and text.maximum == 1 and repo.renewals == 2
        finally:
            await asyncio.wait_for(events.aclose(), timeout=1)
        assert text.closed and lease.released

    asyncio.run(asyncio.wait_for(scenario(), timeout=5))


def test_provider_failure_matrix_is_stable() -> None:
    class PermanentError(Exception):
        status_code = 400

    class RateLimit(Exception):
        status_code = 429

    class Unavailable(Exception):
        status_code = 503

    assert _provider_failure(TimeoutError()) == ("PROVIDER_TIMEOUT", True)
    assert _provider_failure(RateLimit()) == ("PROVIDER_RATE_LIMITED", True)
    assert _provider_failure(Unavailable()) == ("PROVIDER_UNAVAILABLE", True)
    assert _provider_failure(PermanentError()) == ("PROVIDER_REQUEST_REJECTED", False)
    assert _provider_failure(ValueError()) == ("DIALOGUE_RESPONSE_INVALID", False)
    assert _provider_failure(ProviderUnconfigured("missing key")) == (
        "PROVIDER_UNCONFIGURED",
        False,
    )
    assert _provider_failure(GeminiNativePermanentAuthorError("refused")) == (
        "PROVIDER_REQUEST_REJECTED",
        False,
    )


@pytest.mark.parametrize(
    "status",
    [GenerationStatus.READY, GenerationStatus.FAILED, GenerationStatus.GENERATING_TEXT],
)
def test_different_text_reuse_precedes_terminal_replay_and_active_error(status) -> None:
    job = _job(status)
    if status is GenerationStatus.FAILED:
        job = GenerationJob(
            job.job_id,
            job.run_id,
            job.turn_no,
            job.client_message_id,
            job.user_text,
            job.status,
            job.attempts,
            execution_mode=job.execution_mode,
            last_error_retryable=False,
        )

    class ExistingRepo:
        def generation_job_for_message(self, *_args):
            return job

    class ForbiddenCapacity:
        async def acquire(self):
            raise AssertionError("idempotency rejection acquired capacity")

    async def scenario():
        service = InlineGenerationService(
            ExistingRepo(),
            text=object(),
            capacity=ForbiddenCapacity(),
            calls=_Calls(),
            lease_seconds=10,
            provider_timeout_seconds=5,
        )
        with pytest.raises(IdempotencyKeyReused):
            await service.open("run", "message", "different text")

    asyncio.run(asyncio.wait_for(scenario(), timeout=5))


def test_ready_replay_bypasses_capacity() -> None:
    class ReplayRepo:
        def generation_job_for_message(self, *_args):
            return _job(GenerationStatus.READY)

        def generation_terminal_event(self, *_args, **_kwargs):
            return TurnOutputEvent(
                2, "job", "run", 1, "output_ready", {"attempt": 1, "segments": []}
            )

        def generation_events_after(self, *_args, **_kwargs):
            return (TurnOutputEvent(1, "job", "run", 1, "accepted", {"attempt": 1}),)

    class ForbiddenCapacity:
        async def acquire(self):
            raise AssertionError("terminal replay acquired capacity")

    async def scenario():
        service = InlineGenerationService(
            ReplayRepo(),
            text=object(),
            capacity=ForbiddenCapacity(),
            calls=_Calls(),
            lease_seconds=10,
            provider_timeout_seconds=5,
        )
        session = await service.open("run", "message", "hello")
        assert [item.event async for item in session.events()] == ["accepted", "output_ready"]

    asyncio.run(asyncio.wait_for(scenario(), timeout=5))


def test_retryable_failed_attempt_checks_backlog_before_capacity() -> None:
    failed = _job(GenerationStatus.FAILED)
    failed = GenerationJob(
        failed.job_id,
        failed.run_id,
        failed.turn_no,
        failed.client_message_id,
        failed.user_text,
        failed.status,
        failed.attempts,
        execution_mode=failed.execution_mode,
        last_error_retryable=True,
    )

    class BacklogRepo:
        def generation_job_for_message(self, *_args):
            return failed

        def pending_assessment_count(self, *_args):
            return 2

    class ForbiddenCapacity:
        async def acquire(self):
            raise AssertionError("backlog acquired capacity")

    async def scenario():
        service = InlineGenerationService(
            BacklogRepo(),
            text=object(),
            capacity=ForbiddenCapacity(),
            calls=_Calls(),
            lease_seconds=10,
            provider_timeout_seconds=5,
        )
        with pytest.raises(AssessmentBacklog):
            await service.open("run", "message", "hello")

    asyncio.run(asyncio.wait_for(scenario(), timeout=5))
