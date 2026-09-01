from __future__ import annotations

import asyncio
import json
import logging
from types import SimpleNamespace

import pytest

from relationship_quest_chat.adapters.http.inline_capacity import InlineGenerationCapacity
from relationship_quest_chat.adapters.outbound.tts import TtsHttpError
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.application.errors import GenerationCapacityExceeded
from relationship_quest_chat.application.inline_generation import (
    InlineGenerationService,
    InlineGenerationSession,
)
from relationship_quest_chat.chat_generation_worker.dialogue import GeneratedTurnText
from relationship_quest_chat.domain.turn_output import (
    GenerationExecutionMode,
    GenerationJob,
    GenerationStatus,
    PresentationJob,
    PresentationStatus,
    TextSegment,
    TurnOutputEvent,
)
from relationship_quest_chat.operations.events import emit_operational_event
from relationship_quest_chat.ports.chapter_run_repository import MAX_PENDING_ASSESSMENTS
from relationship_quest_chat.presentation_worker.loop import PresentationWorker
from tests.content_contracts import ACTIVE_CH1_UID, ACTIVE_CHARACTER_UID
from tests.test_application_services import application_services


def _payloads(caplog: pytest.LogCaptureFixture) -> list[dict[str, object]]:
    return [
        json.loads(record.message) for record in caplog.records if record.message.startswith("{")
    ]


class _Calls:
    async def run(self, operation, *args, **kwargs):
        return operation(*args, **kwargs)


class _Lease:
    async def release(self) -> None:
        pass


def _job(*, attempts: int = 1) -> GenerationJob:
    return GenerationJob(
        "job",
        "run",
        1,
        "message",
        "private user message",
        GenerationStatus.GENERATING_TEXT,
        attempts,
        execution_mode=GenerationExecutionMode.INLINE,
    )


def _worker_run():
    services = application_services()
    run_id = services.journey.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
    )["runId"]
    return services, run_id


def _commit_worker_text(repository, job: GenerationJob) -> None:
    claimed = repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]
    before = repository.load_run(job.run_id)
    after = ChapterRuntime().commit_dialogue(
        before.snapshot,
        user_message=claimed.user_text,
        character_dialogue="private committed dialogue",
    )
    repository.commit_generation_text(
        claimed.job_id,
        before=before.snapshot,
        after=after,
        expected_state_version=before.state_version,
        claim_attempt=claimed.attempts,
        segments=(TextSegment("segment", "private committed dialogue"),),
    )


def test_worker_ready_replay_emits_logical_replay_not_claim_acceptance(
    caplog: pytest.LogCaptureFixture,
) -> None:
    services, run_id = _worker_run()
    first = services.turns.accept_message(
        run_id,
        "private user message",
        client_message_id="worker-ready-replay",
    )
    repository = services.ctx.repository
    job = repository.generation_job_for_message(run_id, "worker-ready-replay")
    assert job is not None
    _commit_worker_text(repository, job)

    caplog.clear()
    with caplog.at_level(logging.INFO):
        replay = services.turns.accept_message(
            run_id,
            "private user message",
            client_message_id="worker-ready-replay",
        )

    assert replay["generationJobId"] == first["generationJobId"]
    payloads = _payloads(caplog)
    assert [item["event"] for item in payloads] == ["generation.replayed"]
    assert payloads[0]["executionMode"] == "worker"
    assert payloads[0]["resolution"] == "ready"
    assert "private user message" not in caplog.text
    assert "private committed dialogue" not in caplog.text


def test_worker_nonretryable_failed_replay_emits_failed_resolution(
    caplog: pytest.LogCaptureFixture,
) -> None:
    services, run_id = _worker_run()
    services.turns.accept_message(
        run_id,
        "private failed message",
        client_message_id="worker-failed-replay",
    )
    repository = services.ctx.repository
    job = repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]
    repository.fail_generation(
        job.job_id,
        error_code="PRIVATE_ERROR_CODE",
        retryable=False,
        message="private provider body",
        claim_attempt=job.attempts,
    )

    caplog.clear()
    with caplog.at_level(logging.INFO):
        services.turns.accept_message(
            run_id,
            "private failed message",
            client_message_id="worker-failed-replay",
        )

    payloads = _payloads(caplog)
    assert [item["event"] for item in payloads] == ["generation.replayed"]
    assert payloads[0]["resolution"] == "failed"
    assert "private failed message" not in caplog.text
    assert "private provider body" not in caplog.text


def test_worker_retryable_failure_emits_one_logical_retry_attempt(
    caplog: pytest.LogCaptureFixture,
) -> None:
    services, run_id = _worker_run()
    services.turns.accept_message(
        run_id,
        "private retry message",
        client_message_id="worker-retry",
    )
    repository = services.ctx.repository
    first = repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]
    repository.fail_generation(
        first.job_id,
        error_code="PROVIDER_TIMEOUT",
        retryable=True,
        message="private provider body",
        claim_attempt=first.attempts,
    )

    caplog.clear()
    with caplog.at_level(logging.INFO):
        services.turns.accept_message(
            run_id,
            "private retry message",
            client_message_id="worker-retry",
        )

    retried = repository.generation_job_for_message(run_id, "worker-retry")
    assert retried is not None and retried.attempts == 2
    payloads = _payloads(caplog)
    assert [item["event"] for item in payloads] == ["generation.retry"]
    assert payloads[0]["executionMode"] == "worker"
    assert payloads[0]["attempt"] == 2
    assert "private retry message" not in caplog.text
    assert "private provider body" not in caplog.text


@pytest.mark.parametrize("winner", ["output_ready", "failed"])
def test_inline_cleanup_emits_actual_winning_terminal_resolution(
    winner: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    class BlockingText:
        def __init__(self) -> None:
            self.block = asyncio.Event()

        async def stream(self, _job):
            await self.block.wait()
            if False:
                yield "private draft"

    async def scenario() -> None:
        services, run_id = _worker_run()
        repository = services.ctx.repository
        capacity = InlineGenerationCapacity(
            max_in_flight=1,
            max_waiters=1,
            wait_timeout=1,
        )
        service = InlineGenerationService(
            repository,
            text=BlockingText(),
            capacity=capacity,
            calls=_Calls(),
            lease_seconds=30,
            provider_timeout_seconds=5,
            heartbeat_seconds=0.001,
        )
        session = await service.open(
            run_id,
            "inline-cleanup-race",
            "private inline message",
        )
        events = session.events()
        assert (await anext(events)).event == "accepted"
        assert (await anext(events)).comment == "keepalive"
        if winner == "output_ready":
            before = repository.load_run(run_id)
            after = ChapterRuntime().commit_dialogue(
                before.snapshot,
                user_message=session.job.user_text,
                character_dialogue="private winning dialogue",
            )
            repository.commit_generation_text(
                session.job.job_id,
                before=before.snapshot,
                after=after,
                expected_state_version=before.state_version,
                claim_attempt=session.job.attempts,
                segments=(TextSegment("segment", "private winning dialogue"),),
            )
        else:
            repository.fail_generation(
                session.job.job_id,
                error_code="PROVIDER_TIMEOUT",
                retryable=True,
                message="private provider body",
                claim_attempt=session.job.attempts,
            )
        await events.aclose()
        await capacity.close()

    with caplog.at_level(logging.INFO):
        asyncio.run(asyncio.wait_for(scenario(), timeout=5))
    races = [item for item in _payloads(caplog) if item["event"] == "generation.commit_race"]
    assert races[-1]["resolution"] == winner
    for private in (
        "private inline message",
        "private draft",
        "private winning dialogue",
        "private provider body",
    ):
        assert private not in caplog.text


def test_inline_cleanup_detects_commit_between_terminal_precheck_and_failure(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class BlockingText:
        def __init__(self) -> None:
            self.block = asyncio.Event()

        async def stream(self, _job):
            await self.block.wait()
            if False:
                yield "private draft"

    async def scenario() -> None:
        services, run_id = _worker_run()
        repository = services.ctx.repository

        class InterleavingCalls(_Calls):
            terminal_prechecked = False
            committed = False

            async def run(self, operation, *args, **kwargs):
                if operation.__name__ == "generation_terminal_event":
                    result = operation(*args, **kwargs)
                    assert result is None
                    self.terminal_prechecked = True
                    return result
                if operation.__name__ == "fail_generation":
                    assert self.terminal_prechecked
                    before = repository.load_run(run_id)
                    after = ChapterRuntime().commit_dialogue(
                        before.snapshot,
                        user_message="private interleaved message",
                        character_dialogue="private interleaved dialogue",
                    )
                    repository.commit_generation_text(
                        args[0],
                        before=before.snapshot,
                        after=after,
                        expected_state_version=before.state_version,
                        claim_attempt=kwargs["claim_attempt"],
                        segments=(TextSegment("segment", "private interleaved dialogue"),),
                    )
                    self.committed = True
                return operation(*args, **kwargs)

        calls = InterleavingCalls()
        capacity = InlineGenerationCapacity(
            max_in_flight=1,
            max_waiters=1,
            wait_timeout=1,
        )
        service = InlineGenerationService(
            repository,
            text=BlockingText(),
            capacity=capacity,
            calls=calls,
            lease_seconds=30,
            provider_timeout_seconds=5,
            heartbeat_seconds=0.001,
        )
        session = await service.open(
            run_id,
            "inline-second-race-window",
            "private interleaved message",
        )
        events = session.events()
        assert (await anext(events)).event == "accepted"
        assert (await anext(events)).comment == "keepalive"
        await events.aclose()
        await capacity.close()
        assert calls.committed
        assert session._committed is True
        durable = repository.generation_events_after(run_id, after_event_id=0)
        assert [event.event_type for event in durable].count("output_ready") == 1
        assert not any(event.event_type == "failed" for event in durable)

    with caplog.at_level(logging.INFO):
        asyncio.run(asyncio.wait_for(scenario(), timeout=5))
    races = [item for item in _payloads(caplog) if item["event"] == "generation.commit_race"]
    assert len(races) == 1
    assert races[0]["resolution"] == "output_ready"
    for private in (
        "private interleaved message",
        "private interleaved dialogue",
        "private draft",
    ):
        assert private not in caplog.text


def test_inline_cleanup_ordinary_failure_is_not_reported_as_commit_race(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class BlockingText:
        def __init__(self) -> None:
            self.block = asyncio.Event()

        async def stream(self, _job):
            await self.block.wait()
            if False:
                yield "private ordinary draft"

    async def scenario() -> None:
        services, run_id = _worker_run()
        repository = services.ctx.repository
        capacity = InlineGenerationCapacity(
            max_in_flight=1,
            max_waiters=1,
            wait_timeout=1,
        )
        service = InlineGenerationService(
            repository,
            text=BlockingText(),
            capacity=capacity,
            calls=_Calls(),
            lease_seconds=30,
            provider_timeout_seconds=5,
            heartbeat_seconds=0.001,
        )
        session = await service.open(
            run_id,
            "inline-ordinary-cleanup",
            "private ordinary message",
        )
        events = session.events()
        assert (await anext(events)).event == "accepted"
        assert (await anext(events)).comment == "keepalive"
        await events.aclose()
        await capacity.close()
        durable = repository.generation_events_after(run_id, after_event_id=0)
        assert [event.event_type for event in durable].count("failed") == 1

    with caplog.at_level(logging.INFO):
        asyncio.run(asyncio.wait_for(scenario(), timeout=5))
    assert not any(item["event"] == "generation.commit_race" for item in _payloads(caplog))
    assert "private ordinary message" not in caplog.text
    assert "private ordinary draft" not in caplog.text


def test_capacity_rejection_emits_process_local_gauges(
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def scenario() -> None:
        capacity = InlineGenerationCapacity(max_in_flight=1, max_waiters=1, wait_timeout=1)
        active = await capacity.acquire()
        waiter = asyncio.create_task(capacity.acquire())
        await asyncio.sleep(0)
        with pytest.raises(GenerationCapacityExceeded):
            await capacity.acquire()
        waiter.cancel()
        await asyncio.gather(waiter, return_exceptions=True)
        await active.release()

    with caplog.at_level(logging.INFO):
        asyncio.run(asyncio.wait_for(scenario(), timeout=5))
    admission = [x for x in _payloads(caplog) if x["event"] == "generation.admission"]
    assert admission[-1] == {
        "schemaVersion": "rqc-ops-event-v1",
        "event": "generation.admission",
        "active": 1,
        "waiters": 1,
        "rejections": 1,
    }


def test_inline_replay_retry_and_backlog_rejection_are_text_free(
    caplog: pytest.LogCaptureFixture,
) -> None:
    ready = _job()

    class Repo:
        mode = "ready"

        def generation_job_for_message(self, *_args):
            if self.mode == "backlog":
                return None
            return GenerationJob(
                ready.job_id,
                ready.run_id,
                ready.turn_no,
                ready.client_message_id,
                ready.user_text,
                GenerationStatus.READY,
                ready.attempts,
                execution_mode=ready.execution_mode,
            )

        def generation_terminal_event(self, *_args, **_kwargs):
            return TurnOutputEvent(2, "job", "run", 1, "output_ready", {"attempt": 1})

        def generation_events_after(self, *_args, **_kwargs):
            return (TurnOutputEvent(1, "job", "run", 1, "accepted", {"attempt": 1}),)

        def pending_assessment_count(self, *_args):
            return MAX_PENDING_ASSESSMENTS

    class Capacity:
        async def acquire(self):
            raise AssertionError("must not acquire")

    async def scenario() -> None:
        repo = Repo()
        service = InlineGenerationService(
            repo,
            text=object(),
            capacity=Capacity(),
            calls=_Calls(),
            lease_seconds=10,
            provider_timeout_seconds=5,
        )
        await service.open("run", "message", "private user message")
        repo.mode = "backlog"
        with pytest.raises(Exception, match="backlog"):
            await service.open("run", "second", "another private message")

    with caplog.at_level(logging.INFO):
        asyncio.run(asyncio.wait_for(scenario(), timeout=5))
    payloads = _payloads(caplog)
    assert any(x["event"] == "generation.replayed" and x["resolution"] == "ready" for x in payloads)
    assert any(
        x["event"] == "assessment.backlog_rejected" and x["depth"] == MAX_PENDING_ASSESSMENTS
        for x in payloads
    )
    assert "private user message" not in caplog.text
    assert "another private message" not in caplog.text


def test_inline_success_emits_provider_commit_and_mode_lifecycle(
    caplog: pytest.LogCaptureFixture,
) -> None:
    before = object()
    generated = GeneratedTurnText(
        segments=(TextSegment("segment", "private committed dialogue"),),
        dialogue="private committed dialogue",
        snapshot=before,
        persist_before=before,
        state_version=1,
        provider_telemetry=SimpleNamespace(
            provider="gemini", endpoint="stream-generate", ttft_ms=3, latency_ms=8, chunk_count=2
        ),
    )

    class Text:
        async def stream(self, _job):
            yield "private draft"
            yield generated

    class Repo:
        def commit_generation_text(self, *_args, **_kwargs):
            terminal = TurnOutputEvent(2, "job", "run", 1, "output_ready", {"attempt": 1})
            return SimpleNamespace(sentence_events=(), output_ready=terminal)

    class Runtime:
        def commit_dialogue(self, *_args, **_kwargs):
            return object()

    async def scenario() -> None:
        service = object.__new__(InlineGenerationService)
        service._repository = Repo()
        service._text = Text()
        service._capacity = object()
        service._calls = _Calls()
        service._lease_seconds = 10
        service._provider_timeout = 5
        service._heartbeat = 1
        service._runtime = Runtime()
        service._safety = SimpleNamespace(
            evaluate_output=lambda _text: SimpleNamespace(action="ALLOW")
        )
        session = InlineGenerationSession(service, _job(), _Lease(), None, None)
        assert [item.event async for item in session.events()][-1] == "output_ready"

    with caplog.at_level(logging.INFO):
        asyncio.run(asyncio.wait_for(scenario(), timeout=5))
    payloads = _payloads(caplog)
    assert any(x["event"] == "provider.completed" and x["ttftMs"] == 3 for x in payloads)
    assert any(x["event"] == "generation.commit" for x in payloads)
    assert any(
        x["event"] == "generation.completed" and x["executionMode"] == "inline" for x in payloads
    )
    for private in ("private user message", "private draft", "private committed dialogue"):
        assert private not in caplog.text


def test_presentation_recovery_retry_and_permanent_failure_are_distinct(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class Repo:
        def __init__(self):
            self.recovered = 2

        def recover_expired_presentation_leases(self):
            return self.recovered

        def claim_presentation_jobs(self, **_kwargs):
            return ()

    async def scenario() -> None:
        await PresentationWorker(Repo(), tts=object(), media=object()).run_once()

    with caplog.at_level(logging.INFO):
        asyncio.run(asyncio.wait_for(scenario(), timeout=5))
    assert any(
        x["event"] == "presentation.lease_recovered" and x["recovered"] == 2
        for x in _payloads(caplog)
    )


def test_presentation_retry_and_permanent_fallback_emit_no_payload_text(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class Repo:
        def __init__(self):
            self.failed = []

        def load_run(self, _run_id):
            return SimpleNamespace(
                character_uid=ACTIVE_CHARACTER_UID,
                user_id="user",
                voice_set="1-ai",
                snapshot=SimpleNamespace(dialogue_turns=()),
            )

        def renew_presentation_lease(self, *_args, **_kwargs):
            return None

        def complete_presentation(self, *_args, **_kwargs):
            return ()

        def fail_presentation_job(self, *_args, **kwargs):
            self.failed.append(kwargs)

    class TransientTts:
        def speak(self, _utterance):
            raise TtsHttpError("private provider body", status_code=429, retryable=True)

    class PermanentTts:
        def speak(self, _utterance):
            raise TtsHttpError("private permanent body", status_code=400, retryable=False)

    class Media:
        def render_turn(self, *_args, **_kwargs):
            return SimpleNamespace(video_ref="video")

    job = PresentationJob(
        "job",
        "run",
        1,
        1,
        (TextSegment("segment", "private committed dialogue"),),
        "channel",
        None,
        PresentationStatus.RUNNING,
        1,
        1,
    )

    async def scenario() -> None:
        await PresentationWorker(Repo(), tts=TransientTts(), media=Media())._process(job)
        await PresentationWorker(Repo(), tts=PermanentTts(), media=Media())._process(job)

    with caplog.at_level(logging.INFO):
        asyncio.run(asyncio.wait_for(scenario(), timeout=5))
    payloads = _payloads(caplog)
    assert any(x["event"] == "presentation.retry" for x in payloads)
    assert any(
        x["event"] == "presentation.failed" and x["failureKind"] == "permanent" for x in payloads
    )
    for private in (
        "private provider body",
        "private permanent body",
        "private committed dialogue",
    ):
        assert private not in caplog.text


def test_session_opening_operational_events_are_bounded_and_text_free(
    caplog: pytest.LogCaptureFixture,
) -> None:
    logger = logging.getLogger("tests.session-opening-operations")

    with caplog.at_level(logging.INFO):
        emit_operational_event(
            logger,
            "session_opening.completed",
            source="generated",
            executionMode="inline",
            latencyMs=12,
        )
        emit_operational_event(
            logger,
            "session_opening.failed",
            failureKind="timeout",
            retryable=True,
            executionMode="worker",
            latencyMs=23,
        )
        emit_operational_event(
            logger,
            "session_opening.window_closed",
            executionMode="inline",
        )

    payloads = _payloads(caplog)[-3:]
    assert [payload["event"] for payload in payloads] == [
        "session_opening.completed",
        "session_opening.failed",
        "session_opening.window_closed",
    ]
    assert "dialogue" not in caplog.text
    assert "userId" not in caplog.text


@pytest.mark.parametrize(
    ("event", "fields"),
    [
        (
            "session_opening.completed",
            {"source": "private dialogue", "executionMode": "inline", "latencyMs": 1},
        ),
        (
            "session_opening.failed",
            {
                "failureKind": "timeout",
                "retryable": "yes",
                "executionMode": "worker",
                "latencyMs": 1,
            },
        ),
        (
            "session_opening.completed",
            {
                "source": "generated",
                "executionMode": "inline",
                "latencyMs": 1,
                "dialogue": "private dialogue",
            },
        ),
    ],
)
def test_session_opening_operational_events_reject_unbounded_fields(
    event: str, fields: dict[str, object]
) -> None:
    with pytest.raises(ValueError):
        emit_operational_event(logging.getLogger(__name__), event, **fields)
