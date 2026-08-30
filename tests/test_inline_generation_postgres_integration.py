"""PostgreSQL cross-component contracts for inline and worker generation modes."""

from __future__ import annotations

import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from relationship_quest_chat.adapters.draft_stream.postgres import PostgresDraftEventPublisher
from relationship_quest_chat.adapters.http import app as app_module
from relationship_quest_chat.adapters.http.bounded_calls import BoundedCallRunner
from relationship_quest_chat.adapters.http.generation_sse import inline_generation_stream
from relationship_quest_chat.adapters.http.inline_capacity import InlineGenerationCapacity
from relationship_quest_chat.adapters.http.service import RunStore
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.application.errors import AssessmentBacklog, CharacterNotFound
from relationship_quest_chat.application.inline_generation import InlineGenerationService
from relationship_quest_chat.chat_generation_worker.dialogue import GeneratedTurnText
from relationship_quest_chat.chat_generation_worker.loop import GenerationWorker
from relationship_quest_chat.domain.draft_stream import DRAFT_NOTIFY_CHANNEL
from relationship_quest_chat.domain.turn_output import (
    GenerationExecutionMode,
    TextSegment,
)
from relationship_quest_chat.ports.chapter_run_repository import (
    MAX_PENDING_ASSESSMENTS,
    StaleGenerationClaim,
)
from relationship_quest_chat.ports.turn_output import AudioResult, VideoResult
from relationship_quest_chat.presentation_worker.loop import PresentationWorker
from tests.test_poc_live_generation import ScriptedPipeline, ScriptedPipelineFactory
from tests.test_split_run_repository_contract import (
    _commit,
    _created,
    postgres_contract_repository,
)

pytestmark = pytest.mark.pg


class _BlockingProvider:
    def __init__(self, repository) -> None:
        self.repository = repository
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def stream(self, job):
        persisted = await asyncio.to_thread(self.repository.load_run, job.run_id)
        self.started.set()
        await self.release.wait()
        yield "provisional draft"
        yield GeneratedTurnText(
            segments=(TextSegment("segment-0", "committed answer"),),
            dialogue="committed answer",
            snapshot=persisted.snapshot,
            persist_before=persisted.snapshot,
            state_version=persisted.state_version,
        )


class _ConnectedRequest:
    async def is_disconnected(self) -> bool:
        return False


class _WorkerText:
    def generate(self, _job, *, on_sentence=None, on_text_delta=None):
        if on_text_delta is not None:
            on_text_delta("worker provisional draft")
        segment = TextSegment("segment-0", "worker committed answer")
        if on_sentence is not None:
            on_sentence(segment)
        return (segment,)


class _NoopGenerationTts:
    def speak(self, _utterance):
        return AudioResult(None)


class _NoopGenerationMedia:
    def render_turn(self, *_args, **_kwargs):
        return VideoResult(None)


class _PresentationTts:
    def __init__(self) -> None:
        self.keys: list[str] = []

    def speak(self, utterance):
        self.keys.append(utterance.idempotency_key)
        return AudioResult(f"audio/{utterance.seq}")


class _PresentationMedia:
    def __init__(self) -> None:
        self.keys: list[str] = []

    def render_turn(self, *_args, idempotency_key=None, **_kwargs):
        self.keys.append(idempotency_key)
        return VideoResult("video/turn")


async def _run_presentation(repository) -> tuple[_PresentationTts, _PresentationMedia]:
    tts = _PresentationTts()
    media = _PresentationMedia()
    worker = PresentationWorker(
        repository,
        tts=tts,
        media=media,
        lease_seconds=5,
        backoff_base_seconds=0,
    )
    assert await asyncio.wait_for(worker.run_once(), timeout=3) == 1
    assert await asyncio.wait_for(worker.run_once(), timeout=3) == 0
    return tts, media


def test_pg_inline_sequence_releases_db_while_provider_blocks_and_never_persists_draft(
    pg_clean,
) -> None:
    async def scenario() -> None:
        repository = postgres_contract_repository(pg_clean)
        _created(repository, "run_inline_pg")
        provider = _BlockingProvider(repository)
        event_reads = 0
        read_events = repository.generation_events_after

        def counted_read(*args, **kwargs):
            nonlocal event_reads
            event_reads += 1
            return read_events(*args, **kwargs)

        repository.generation_events_after = counted_read
        calls = BoundedCallRunner(2)
        capacity = InlineGenerationCapacity(max_in_flight=1, max_waiters=1, wait_timeout=0.1)
        service = InlineGenerationService(
            repository,
            text=provider,
            capacity=capacity,
            calls=calls,
            lease_seconds=30,
            provider_timeout_seconds=5,
            heartbeat_seconds=0.05,
        )
        session = await service.open(
            "run_inline_pg", "m-inline", "hello", tts_client_id="voice-client"
        )
        listener_url = pg_clean.url.set(drivername="postgresql").render_as_string(
            hide_password=False
        )
        listener = psycopg.connect(listener_url, autocommit=True)
        listener.execute(f"LISTEN {DRAFT_NOTIFY_CHANNEL}")
        stream = inline_generation_stream(request=_ConnectedRequest(), session=session)
        waiting = None
        try:
            accepted = await anext(stream)
            assert "event: accepted" in accepted
            waiting = asyncio.create_task(anext(stream))
            await asyncio.wait_for(provider.started.wait(), timeout=1)
            assert pg_clean.pool.checkedout() == 0
            assert event_reads == 0
            with pg_clean.connect() as connection:
                durable_types = connection.execute(
                    sa.text(
                        "SELECT event_type FROM runtime.generation_events "
                        "WHERE run_id=:run_id ORDER BY event_id"
                    ),
                    {"run_id": "run_inline_pg"},
                ).scalars().all()
            assert durable_types == ["accepted"]
            provider.release.set()
            first_live = await asyncio.wait_for(waiting, timeout=2)
            waiting = None
            remaining = [item async for item in stream]
            notifications = list(listener.notifies(timeout=0.05, stop_after=1))
        finally:
            provider.release.set()
            if waiting is not None:
                waiting.cancel()
                await asyncio.gather(waiting, return_exceptions=True)
            await asyncio.wait_for(stream.aclose(), timeout=2)
            listener.close()
            await asyncio.wait_for(calls.close(), timeout=2)
            await asyncio.wait_for(capacity.close(), timeout=2)
        assert "event: draft_delta" in first_live
        assert [frame.splitlines()[0] for frame in remaining] == [
            "event: draft_reset",
            "id: 2",
            "id: 3",
        ]
        durable = repository.generation_events_after("run_inline_pg", after_event_id=0)
        assert event_reads == 1
        assert [event.event_type for event in durable] == [
            "accepted",
            "sentence",
            "output_ready",
        ]
        assert all("provisional draft" not in repr(event.payload) for event in durable)
        assert notifications == []
        assert repository.pending_assessment_count("run_inline_pg") == 1
        tts, media = await _run_presentation(repository)
        replay = repository.generation_events_after("run_inline_pg", after_event_id=0)
        assert [event.event_type for event in replay][-2:] == ["audio", "video"]
        assert len(tts.keys) == 1
        assert len(media.keys) == 1

    asyncio.run(asyncio.wait_for(scenario(), timeout=5))


def test_pg_worker_sequence_publishes_draft_then_presents_committed_output(pg_clean) -> None:
    async def scenario() -> None:
        repository = postgres_contract_repository(pg_clean)
        _created(repository, "run_worker_pg")
        repository.enqueue_generation(
            "run_worker_pg", "m-worker", "hello", tts_client_id="voice-client"
        )
        listener_url = pg_clean.url.set(drivername="postgresql").render_as_string(
            hide_password=False
        )
        listener = psycopg.connect(listener_url, autocommit=True)
        listener.execute(f"LISTEN {DRAFT_NOTIFY_CHANNEL}")
        try:
            processed = await asyncio.wait_for(
                asyncio.to_thread(
                    GenerationWorker(
                        repository,
                        text=_WorkerText(),
                        tts=_NoopGenerationTts(),
                        media=_NoopGenerationMedia(),
                        draft_publisher=PostgresDraftEventPublisher(pg_clean),
                        text_only_beta=True,
                        max_attempts=1,
                    ).run_once
                ),
                timeout=5,
            )
            notifications = list(listener.notifies(timeout=1, stop_after=1))
        finally:
            listener.close()
        assert processed == 1
        assert len(notifications) == 1
        assert "worker provisional draft" in notifications[0].payload
        durable = repository.generation_events_after("run_worker_pg", after_event_id=0)
        assert [event.event_type for event in durable] == [
            "accepted",
            "sentence",
            "output_ready",
        ]
        assert all("worker provisional draft" not in repr(event.payload) for event in durable)
        tts, media = await _run_presentation(repository)
        assert len(tts.keys) == 1
        assert len(media.keys) == 1

    asyncio.run(asyncio.wait_for(scenario(), timeout=10))


@pytest.mark.parametrize("race_round", range(8))
def test_pg_attempt_two_commit_fences_stale_attempt_one_cleanup_and_replays_once(
    pg_clean, monkeypatch: pytest.MonkeyPatch, race_round: int
) -> None:
    repository = postgres_contract_repository(pg_clean)
    run_id = f"run_retry_race_pg_{race_round}"
    _created(
        repository,
        run_id,
        user_id="race-user",
        meeting_context=None,
    )
    first = repository.start_generation_attempt(
        run_id,
        "m-retry",
        "hello",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id="voice-client",
        lease_seconds=30,
    )
    assert first.job.attempts == 1
    failed = repository.fail_generation(
        first.job.job_id,
        error_code="CLIENT_DISCONNECTED",
        retryable=True,
        message="attempt one disconnected",
        claim_attempt=1,
    )
    assert failed.event_type == "failed"
    assert failed.payload["attempt"] == 1

    second = repository.start_generation_attempt(
        run_id,
        "m-retry",
        "hello",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id="voice-client",
        lease_seconds=30,
    )
    assert second.job.job_id == first.job.job_id
    assert second.job.attempts == 2
    persisted = repository.load_run(run_id)
    after = ChapterRuntime().commit_dialogue(
        persisted.snapshot,
        user_message="hello",
        character_dialogue="attempt two wins",
    )
    race = threading.Barrier(2, timeout=3)

    def commit() -> None:
        race.wait()
        repository.commit_generation_text(
            second.job.job_id,
            before=persisted.snapshot,
            after=after,
            expected_state_version=persisted.state_version,
            claim_attempt=2,
            segments=(TextSegment("segment-attempt-2", "attempt two wins"),),
        )

    def stale_disconnect_cleanup() -> str:
        race.wait()
        try:
            terminal = repository.fail_generation(
                first.job.job_id,
                error_code="CLIENT_DISCONNECTED",
                retryable=True,
                message="late attempt one cleanup",
                claim_attempt=1,
            )
        except StaleGenerationClaim:
            return "stale_claim"
        assert terminal.event_type == "output_ready"
        assert terminal.payload["attempt"] == 2
        return "current_output_ready"

    with ThreadPoolExecutor(max_workers=2) as pool:
        cleanup_future = pool.submit(stale_disconnect_cleanup)
        commit_future = pool.submit(commit)
        commit_future.result(timeout=5)
        assert cleanup_future.result(timeout=5) in {"stale_claim", "current_output_ready"}

    events = repository.generation_events_after(run_id, after_event_id=0)
    assert [event.event_type for event in events] == ["accepted", "sentence", "output_ready"]
    assert all(event.payload.get("attempt") == 2 for event in events)
    assert not any(
        event.event_type in {"failed", "output_ready"} and event.payload.get("attempt") == 1
        for event in events
    )
    with pg_clean.connect() as connection:
        counts = connection.execute(
            sa.text(
                "SELECT "
                "(SELECT count(*) FROM runtime.dialogue_turns WHERE run_id=:run_id), "
                "(SELECT count(*) FROM runtime.assessment_jobs WHERE run_id=:run_id), "
                "(SELECT count(*) FROM runtime.presentation_jobs WHERE run_id=:run_id)"
            ),
            {"run_id": run_id},
        ).one()
    assert tuple(counts) == (1, 1, 1)

    store = RunStore(
        pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()), repository=repository
    )
    monkeypatch.setenv("RQC_ENV", "development")
    monkeypatch.setenv("RQC_AUTH_MODE", "local")
    monkeypatch.setattr(app_module, "_store", store)
    with TestClient(app_module.app) as client:
        for _ in range(2):
            with client.stream(
                "GET",
                f"/v1/runs/{run_id}/events",
                headers={"X-User-Id": "race-user"},
            ) as response:
                body = "".join(response.iter_text())
            assert response.status_code == 200
            assert "event: failed" not in body
            assert body.count("event: output_ready") == 1
            assert '"attempt":2' in body
            assert '"attempt":1' not in body

    tts, media = asyncio.run(asyncio.wait_for(_run_presentation(repository), timeout=5))
    projected = repository.generation_events_after(run_id, after_event_id=0)
    assert [event.event_type for event in projected].count("output_ready") == 1
    assert [event.event_type for event in projected].count("audio") == 1
    assert [event.event_type for event in projected].count("video") == 1
    assert len(tts.keys) == 1
    assert len(set(tts.keys)) == 1
    assert len(media.keys) == 1
    assert len(set(media.keys)) == 1


def test_pg_assessment_backlog_rejects_before_inline_capacity(pg_clean) -> None:
    class ForbiddenCapacity:
        async def acquire(self):
            raise AssertionError("assessment backlog reached inline capacity")

    async def scenario() -> None:
        repository = postgres_contract_repository(pg_clean)
        runtime, snapshot, version = _created(repository, "run_backlog_pg")
        # 커밋된 턴 수가 한도에 닿아야 backlog가 거절한다 — 리터럴이면 한도 조정 때 어긋난다.
        for turn in range(MAX_PENDING_ASSESSMENTS):
            snapshot, version = _commit(
                repository,
                runtime,
                "run_backlog_pg",
                snapshot,
                version,
                user_message=f"user {turn}",
                character_dialogue=f"character {turn}",
            )
        calls = BoundedCallRunner(2)
        service = InlineGenerationService(
            repository,
            text=object(),
            capacity=ForbiddenCapacity(),
            calls=calls,
            lease_seconds=30,
            provider_timeout_seconds=5,
        )
        try:
            with pytest.raises(AssessmentBacklog):
                await service.open("run_backlog_pg", "m-backlog", "hello")
        finally:
            await asyncio.wait_for(calls.close(), timeout=2)

    asyncio.run(asyncio.wait_for(scenario(), timeout=5))


def test_pg_finalization_waits_for_committed_assessment_backlog(pg_clean) -> None:
    from tests.test_chat_worker import (
        _PROPOSAL,
        TurnKeyedPipeline,
        _send_turns,
        _store,
        _worker,
    )

    repository = postgres_contract_repository(pg_clean)
    _created(
        repository,
        "run_finalize_pg",
        user_id="local-dev-user",
        meeting_context=None,
    )
    pipeline = TurnKeyedPipeline()
    store = _store(repository, pipeline, final_barrier_timeout_seconds=10)
    _send_turns(store, "run_finalize_pg", 4)
    assert repository.pending_assessment_count("run_finalize_pg") == 4

    started = threading.Event()

    def drain() -> None:
        started.set()
        time.sleep(0.2)
        _worker(repository, pipeline).run_once()

    thread = threading.Thread(target=drain)
    thread.start()
    started.wait(timeout=2)
    began = time.monotonic()
    # The archived Han contract fixture is intentionally retired in the current
    # pointer manifest, so settlement stops at content resolution after the barrier.
    # Reaching CharacterNotFound proves the barrier drained first without changing
    # unrelated retired-character fixtures.
    try:
        with pytest.raises(CharacterNotFound):
            store.send_message("run_finalize_pg", _PROPOSAL)
        elapsed = time.monotonic() - began
    finally:
        thread.join(timeout=5)
    assert not thread.is_alive()

    assert elapsed >= 0.2
    assert repository.pending_assessment_count("run_finalize_pg") == 0
