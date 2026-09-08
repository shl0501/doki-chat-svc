"""Actual ASGI disconnects must finish provider/DB cleanup before returning capacity."""

from __future__ import annotations

import asyncio
import time

import pytest
from starlette.requests import ClientDisconnect, Request

from relationship_quest_chat.adapters.http.bounded_calls import BoundedCallRunner
from relationship_quest_chat.adapters.http.generation_sse import (
    InlineStreamingResponse,
    inline_generation_stream,
)
from relationship_quest_chat.adapters.http.inline_capacity import InlineGenerationCapacity
from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
from relationship_quest_chat.application.inline_generation import InlineGenerationService
from relationship_quest_chat.domain.turn_output import GenerationStatus
from tests.test_split_run_repository_contract import _created, postgres_contract_repository


@pytest.fixture(params=["memory", pytest.param("postgres", marks=pytest.mark.pg)])
def repository(request):
    repo = (
        postgres_contract_repository(request.getfixturevalue("pg_clean"))
        if request.param == "postgres"
        else InMemoryChapterRunRepository()
    )
    _created(repo, "disconnect-run")
    return repo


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


def service_for(repo, text):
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


@pytest.mark.parametrize("kind", ["message", "opening"])
@pytest.mark.parametrize("phase", ["accepted", "provider", "send_error"])
def test_asgi_disconnect_closes_attempt_in_five_seconds(repository, kind, phase):
    async def scenario():
        text = BlockingText()
        service, calls, capacity = service_for(repository, text)
        session = (
            await service.open("disconnect-run", "m", "hello")
            if kind == "message"
            else await service.open_opening("disconnect-run", "m")
        )
        disconnected = asyncio.Event()
        observed_at = None
        scope = {
            "type": "http",
            "method": "POST",
            "path": "/stream",
            "headers": [],
            "asgi": {"version": "3.0", "spec_version": "2.4" if phase == "send_error" else "2.3"},
        }

        async def receive():
            nonlocal observed_at
            if phase == "provider":
                await text.entered.wait()
            else:
                await disconnected.wait()
            observed_at = time.monotonic()
            return {"type": "http.disconnect"}

        async def send(message):
            nonlocal observed_at
            if message["type"] == "http.response.body" and b"event: accepted" in message["body"]:
                if phase == "send_error":
                    observed_at = time.monotonic()
                    raise OSError("peer went away")
                if phase == "accepted":
                    disconnected.set()

        response = InlineStreamingResponse(
            session,
            inline_generation_stream(
                request=Request(scope, receive),
                session=session,
            ),
            media_type="text/event-stream",
        )
        try:
            try:
                await asyncio.wait_for(response(scope, receive, send), 7)
            except ClientDisconnect:
                pass
            assert observed_at is not None
            assert time.monotonic() - observed_at <= 5
            job = repository.generation_job_for_message("disconnect-run", "m")
            assert job.status is GenerationStatus.FAILED
            assert job.last_error_code == "CLIENT_DISCONNECTED"
            assert capacity.active == 0
            if phase == "provider":
                assert text.closed_at is not None
            if hasattr(repository, "_engine"):
                import sqlalchemy as sa

                with repository._engine.connect() as connection:
                    credits = (
                        connection.execute(
                            sa.text(
                                "SELECT state FROM runtime.assessment_admission_credits "
                                "WHERE run_id=:run"
                            ),
                            {"run": "disconnect-run"},
                        )
                        .scalars()
                        .all()
                    )
                assert all(state == "RELEASED" for state in credits)
        finally:
            text.close_release.set()
            await calls.close()
            await capacity.close()

    asyncio.run(scenario())


def test_outer_iterator_close_after_accepted_closes_attempt(repository):
    async def scenario():
        text = BlockingText()
        service, calls, capacity = service_for(repository, text)
        session = await service.open("disconnect-run", "m", "hello")

        class Connected:
            async def is_disconnected(self):
                return False

        stream = inline_generation_stream(request=Connected(), session=session)
        try:
            assert "event: accepted" in await anext(stream)
            await stream.aclose()
            assert capacity.active == 0
            assert (
                repository.generation_job_for_message("disconnect-run", "m").status
                is GenerationStatus.FAILED
            )
            assert text.calls == 0
        finally:
            await calls.close()
            await capacity.close()

    asyncio.run(scenario())


def test_capacity_release_cancellation_does_not_mark_unreleased_lease():
    async def scenario():
        capacity = InlineGenerationCapacity(max_in_flight=1, max_waiters=1, wait_timeout=0.01)
        lease = await capacity.acquire()
        async with capacity._condition:
            release = asyncio.create_task(lease.release())
            await asyncio.sleep(0)
            release.cancel()
            with pytest.raises(asyncio.CancelledError):
                await release
        assert capacity.active == 1
        await lease.release()
        assert capacity.active == 0

    asyncio.run(scenario())


@pytest.mark.parametrize("opening", [False, True])
def test_repeated_cancel_waits_for_provider_close_before_terminal_and_slot(repository, opening):
    async def scenario():
        text = BlockingText()
        text.close_release.clear()
        service, calls, capacity = service_for(repository, text)
        session = (
            await service.open_opening("disconnect-run", "m")
            if opening
            else await service.open("disconnect-run", "m", "hello")
        )
        events = session.events()

        async def consume():
            async for _ in events:
                pass

        consumer = asyncio.create_task(consume())
        await text.entered.wait()
        started = time.monotonic()
        consumer.cancel()
        await text.close_started.wait()
        consumer.cancel()
        await asyncio.sleep(0)
        assert capacity.active == 1
        assert repository.generation_terminal_event(session.job.job_id, claim_attempt=1) is None
        text.close_release.set()
        try:
            with pytest.raises(asyncio.CancelledError):
                await consumer
            await session.aclose()
            assert capacity.active == 0
            assert text.closed_at is not None
            assert time.monotonic() - started < 5
            assert (
                repository.generation_terminal_event(session.job.job_id, claim_attempt=1).event_type
                == "failed"
            )
        finally:
            text.close_release.set()
            await service.aclose()
            await calls.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("accepted_before_cancel", [False, True])
def test_cancelled_admission_recovers_late_db_result_without_reaper(
    repository, accepted_before_cancel
):
    import threading

    entered, release = threading.Event(), threading.Event()
    original = repository.start_generation_attempt

    class AdmissionBarrier:
        def __getattr__(self, name):
            return getattr(repository, name)

        def start_generation_attempt(self, *args, **kwargs):
            if accepted_before_cancel:
                result = original(*args, **kwargs)
            entered.set()
            assert release.wait(5)
            return result if accepted_before_cancel else original(*args, **kwargs)

    async def scenario():
        text = BlockingText()
        service, calls, capacity = service_for(AdmissionBarrier(), text)
        opening = asyncio.create_task(service.open("disconnect-run", "m", "hello"))
        try:
            assert await asyncio.to_thread(entered.wait, 5)
            opening.cancel()
            await asyncio.sleep(0)
            assert capacity.active == 1
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await opening
            await service.aclose()
            assert capacity.active == 0
            job = repository.generation_job_for_message("disconnect-run", "m")
            assert job.status is GenerationStatus.FAILED
            assert job.last_error_code == "CLIENT_DISCONNECTED"
            assert text.calls == 0
        finally:
            release.set()
            await service.aclose()
            await calls.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("opening", [False, True])
@pytest.mark.parametrize("committed_before_cancel", [False, True])
def test_asgi_disconnect_joins_late_commit_and_keeps_ready(
    repository, committed_before_cancel, opening
):
    import threading

    from tests.test_inline_generation_postgres_integration import _BlockingProvider

    entered, release = threading.Event(), threading.Event()
    original = repository.commit_opening_text if opening else repository.commit_generation_text

    class CommitBarrier:
        def __getattr__(self, name):
            return getattr(repository, name)

        def commit_generation_text(self, *args, **kwargs):
            if committed_before_cancel:
                result = original(*args, **kwargs)
            entered.set()
            assert release.wait(6)
            return result if committed_before_cancel else original(*args, **kwargs)

        commit_opening_text = commit_generation_text

    async def scenario():
        text = _BlockingProvider(repository)
        text.stream_opening = text.stream
        service, calls, capacity = service_for(CommitBarrier(), text)
        session = (
            await service.open_opening("disconnect-run", "m")
            if opening
            else await service.open("disconnect-run", "m", "hello")
        )
        text.release.set()
        disconnected = asyncio.Event()
        observed = asyncio.Event()
        scope = {
            "type": "http",
            "method": "POST",
            "path": "/stream",
            "headers": [],
            "asgi": {"version": "3.0", "spec_version": "2.3"},
        }

        async def receive():
            await disconnected.wait()
            observed.set()
            return {"type": "http.disconnect"}

        async def send(message):
            pass

        response = InlineStreamingResponse(
            session, inline_generation_stream(request=Request(scope, receive), session=session)
        )
        consumer = asyncio.create_task(response(scope, receive, send))
        try:
            assert await asyncio.to_thread(entered.wait, 5)
            disconnected.set()
            await observed.wait()
            await asyncio.sleep(0)
            assert capacity.active == 1
            release.set()
            await asyncio.wait_for(consumer, 5)
            assert capacity.active == 0
            job = repository.generation_job_for_message("disconnect-run", "m")
            assert job.status is GenerationStatus.READY
            events = repository.generation_events_after("disconnect-run", after_event_id=0)
            assert [e.event_type for e in events].count("output_ready") == 1
            assert not any(e.event_type == "failed" for e in events)
        finally:
            release.set()
            await service.aclose()
            await calls.close()

    asyncio.run(scenario())


def test_stalled_close_keeps_counted_owner_after_bounded_request_wait(repository):
    async def scenario():
        text = BlockingText()
        text.close_release.clear()
        service, calls, capacity = service_for(repository, text)
        session = await service.open("disconnect-run", "m", "hello")

        async def consume():
            async for _ in session.events():
                pass

        consumer = asyncio.create_task(consume())
        await text.entered.wait()
        started = time.monotonic()
        consumer.cancel()
        try:
            with pytest.raises(asyncio.CancelledError):
                await consumer
            assert 4.5 <= time.monotonic() - started < 5.5
            assert session in service._sessions
            assert capacity.active == 1
            assert repository.generation_terminal_event(session.job.job_id, claim_attempt=1) is None
            # Nested HTTP/SSE finally blocks share the original five-second join budget.
            await session.aclose()
            assert time.monotonic() - started < 5.5
            text.close_release.set()
            await asyncio.wait_for(asyncio.shield(session._cleanup_task), 2)
            assert capacity.active == 0
            assert (
                repository.generation_terminal_event(session.job.job_id, claim_attempt=1).event_type
                == "failed"
            )
        finally:
            text.close_release.set()
            await service.aclose()
            await calls.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("cancelled", [False, True])
def test_sdk_close_failure_retains_provider_permit_and_session_owner(
    repository, monkeypatch, cancelled
):
    from contextlib import aclosing

    from relationship_quest_chat.adapters.llm import provider_budget as budgets
    from relationship_quest_chat.adapters.llm.gemini_native import GeminiNativeTextAuthorClient
    from tests.test_gemini_native_adapter import (
        BlockingAsyncClient,
        FakeAsyncClient,
        _answer_chunk,
        _config,
        _request,
    )

    async def scenario():
        sdk = BlockingAsyncClient() if cancelled else FakeAsyncClient([_answer_chunk("draft")])

        async def failed_close():
            raise OSError("uncertain transport close")

        sdk.async_stream.aclose = failed_close
        adapter = GeminiNativeTextAuthorClient(config=_config(), client=sdk)
        budget = budgets.ProviderBudget(budgets.ProviderBudgetSettings(max_concurrency=1))
        monkeypatch.setattr(budgets, "_PROCESS_BUDGET", budget)

        class Text:
            async def stream(self, _job):
                async with aclosing(adapter.stream_text(_request())) as stream:
                    async for _ in stream:
                        yield "draft"

        service, calls, capacity = service_for(repository, Text())
        session = await service.open("disconnect-run", "m", "hello")

        async def consume():
            async for _ in session.events():
                pass

        consumer = asyncio.create_task(consume())
        try:
            if cancelled:
                await sdk.async_stream.started.wait()
                consumer.cancel()
            error_type = asyncio.CancelledError if cancelled else budgets.ProviderCleanupIncomplete
            with pytest.raises(error_type):
                await consumer
            assert budget.snapshot()["inFlight"] == capacity.active == 1
            assert session in service._sessions
            assert repository.generation_terminal_event(session.job.job_id, claim_attempt=1) is None
            from relationship_quest_chat.ports.chapter_run_repository import GenerationInProgress

            with pytest.raises(GenerationInProgress):
                await service.open("disconnect-run", "m", "hello")
        finally:
            await service.aclose()
            await calls.close()

    asyncio.run(scenario())


def test_terminal_db_failure_keeps_owner_until_outcome_is_known(repository):
    unavailable = True

    class UnavailableTerminal:
        def __getattr__(self, name):
            return getattr(repository, name)

        def generation_terminal_event(self, *args, **kwargs):
            if unavailable:
                raise OSError("database unavailable")
            return repository.generation_terminal_event(*args, **kwargs)

    async def scenario():
        nonlocal unavailable
        text = BlockingText()
        service, calls, capacity = service_for(UnavailableTerminal(), text)
        session = await service.open("disconnect-run", "m", "hello")
        try:
            closing = asyncio.create_task(session.aclose())
            await asyncio.sleep(0.05)
            assert capacity.active == 1
            assert session in service._sessions
            assert repository.generation_terminal_event(session.job.job_id, claim_attempt=1) is None
            unavailable = False
            await asyncio.wait_for(closing, 2)
            assert capacity.active == 0
            assert (
                repository.generation_terminal_event(session.job.job_id, claim_attempt=1).event_type
                == "failed"
            )
        finally:
            unavailable = False
            await service.aclose()
            await calls.close()

    asyncio.run(scenario())
