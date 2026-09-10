"""Inline generation doubles: calls, capacity, leases, blocking providers."""

from __future__ import annotations

import asyncio
import time

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.http.bounded_calls import BoundedCallRunner
from relationship_quest_chat.adapters.http.inline_capacity import InlineGenerationCapacity
from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
from relationship_quest_chat.application.inline_generation import (
    InlineGenerationService,
)
from relationship_quest_chat.chat_generation_worker.dialogue import GeneratedTurnText
from relationship_quest_chat.domain.turn_output import (
    GenerationExecutionMode,
    GenerationJob,
    GenerationStatus,
    TextSegment,
    character_text_segments,
)
from tests.support.paths import DATA_DIR
from tests.support.run_scenarios import created_run


class Calls:
    async def run(self, operation, *args, **kwargs):
        return operation(*args, **kwargs)


class Lease:
    released = False

    async def release(self):
        self.released = True


class Capacity:
    def __init__(self) -> None:
        self.leases: list[Lease] = []

    async def acquire(self) -> Lease:
        lease = Lease()
        self.leases.append(lease)
        return lease


class OpeningText:
    def __init__(
        self,
        repository: InMemoryChapterRunRepository,
        outcome: str | BaseException,
        *,
        draft: str | None = None,
    ) -> None:
        self.repository = repository
        self.outcome = outcome
        self.draft = draft
        self.calls = 0

    async def stream_opening(self, job: GenerationJob):
        self.calls += 1
        if self.draft is not None:
            yield self.draft
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        persisted = self.repository.load_run(job.run_id)
        yield GeneratedTurnText(
            segments=character_text_segments(self.outcome),
            dialogue=self.outcome,
            snapshot=persisted.snapshot,
            persist_before=persisted.snapshot,
            state_version=persisted.state_version,
        )


def opening_repository() -> InMemoryChapterRunRepository:
    repository = InMemoryChapterRunRepository(content_source=FileContentSource(DATA_DIR))
    created_run(repository, "run-opening-inline")
    return repository


class BlockingTextStream:
    def __init__(self):
        self.calls = 0
        self.concurrent = 0
        self.maximum = 0
        self.closed = False
        self.block = asyncio.Event()

    def stream(self, generation_job):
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


def generation_job(status=GenerationStatus.GENERATING_TEXT):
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


class BlockingText:
    def __init__(self):
        self.entered = asyncio.Event()
        self.closed_at = None
        self.close_started = asyncio.Event()
        self.close_release = asyncio.Event()
        self.close_release.set()
        self.calls = 0

    def stream(self, _job):
        owner = self

        class Stream:
            def __aiter__(self):
                return self

            async def __anext__(self):
                owner.calls += 1
                owner.entered.set()
                await asyncio.Future()

            async def aclose(self):
                owner.close_started.set()
                await owner.close_release.wait()
                owner.closed_at = time.monotonic()

        return Stream()

    stream_opening = stream


def inline_service_for(repo, text):
    calls = BoundedCallRunner(2)
    capacity = InlineGenerationCapacity(max_in_flight=1, max_waiters=1, wait_timeout=0.01)
    return (
        InlineGenerationService(
            repo,
            text=text,
            calls=calls,
            capacity=capacity,
            lease_seconds=120,
            provider_timeout_seconds=30,
            heartbeat_seconds=0.02,
        ),
        calls,
        capacity,
    )


class BlockingProvider:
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


def start_inline_lease(repository, run_id, *, lease_seconds=1):
    created_run(repository, run_id, user_id=run_id, meeting_context="ARRANGED_INTRODUCTION")
    return repository.start_generation_attempt(
        run_id,
        "message",
        "hello",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=None,
        lease_seconds=lease_seconds,
    ).job
