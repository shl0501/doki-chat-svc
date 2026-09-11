from __future__ import annotations

import asyncio

import pytest

from relationship_quest_chat.application.inline_generation import InlineGenerationService
from tests.support.inline_fakes import Calls, Capacity, OpeningText, opening_repository
from tests.support.inline_fakes import Calls as BaseCalls
from tests.support.run_scenarios import created_run, postgres_contract_repository


@pytest.fixture(params=["memory", pytest.param("postgres", marks=pytest.mark.pg)])
def repository(request):
    if request.param == "memory":
        return opening_repository()
    repo = postgres_contract_repository(request.getfixturevalue("pg_clean"))
    created_run(repo, "run-opening-inline")
    return repo


def test_disconnect_before_read_still_commits_and_releases_generation(repository):
    async def scenario():
        text = OpeningText(repository, "안녕하세요", draft="안녕")
        capacity = Capacity()
        service = InlineGenerationService(
            repository,
            text=text,
            capacity=capacity,
            calls=Calls(),
            lease_seconds=10,
            provider_timeout_seconds=5,
            process_owned=True,
            execution_owner_max_executions=1,
        )
        session = await service.open_opening("run-opening-inline", "opening")
        await session.aclose()
        await service._execution_owner.drain()
        terminal = repository.generation_terminal_event(
            session.job.job_id, claim_attempt=session.job.attempts
        )
        assert terminal.event_type == "output_ready"
        assert all(lease.released for lease in capacity.leases)
        assert not service._sessions
        assert service._execution_owner.active_count == 0
        assert service._execution_owner.queued_bytes == 0

    asyncio.run(asyncio.wait_for(scenario(), 5))


def test_unread_drafts_do_not_block_generation_or_renewal(repository):
    async def scenario():
        release = asyncio.Event()
        renewed = asyncio.Event()
        original_renew = repository.renew_generation_lease

        def renew(*args, **kwargs):
            original_renew(*args, **kwargs)
            renewed.set()

        repository.renew_generation_lease = renew

        class Text(OpeningText):
            async def stream(self, job):
                for _ in range(100):
                    yield "draft"
                await release.wait()
                async for item in self.stream_opening(job):
                    yield item

        capacity = Capacity()
        text = Text(repository, "안녕하세요")
        service = InlineGenerationService(
            repository,
            text=text,
            capacity=capacity,
            calls=Calls(),
            lease_seconds=1,
            provider_timeout_seconds=3,
            heartbeat_seconds=0.01,
            process_owned=True,
            execution_owner_max_executions=1,
        )
        session = await service.open("run-opening-inline", "message", "안녕")
        await asyncio.wait_for(renewed.wait(), 1)
        assert session._subscription.closed.is_set()
        assert not capacity.leases[0].released
        assert service._execution_owner.queued_bytes == 0
        release.set()
        await session._execution.wait()
        terminal = repository.generation_terminal_event(
            session.job.job_id,
            claim_attempt=session.job.attempts,
        )
        assert terminal.event_type == "output_ready"
        assert capacity.leases[0].released
        assert service._execution_owner.active_count == 0

    asyncio.run(asyncio.wait_for(scenario(), 5))


def test_blocked_asgi_send_is_bounded_and_cannot_cancel_commit(repository):
    from relationship_quest_chat.adapters.http.generation_sse import (
        InlineStreamingResponse,
        inline_generation_stream,
    )

    async def scenario():
        service = InlineGenerationService(
            repository,
            text=OpeningText(repository, "안녕하세요"),
            capacity=Capacity(),
            calls=Calls(),
            lease_seconds=10,
            provider_timeout_seconds=5,
            process_owned=True,
            observer_write_timeout_seconds=0.02,
        )
        session = await service.open_opening("run-opening-inline", "opening")

        class Request:
            async def is_disconnected(self):
                return False

        body = inline_generation_stream(request=Request(), session=session)

        blocked = asyncio.Event()
        send_closed = asyncio.Event()

        async def send(message):
            if message["type"] == "http.response.body":
                blocked.set()
                try:
                    await asyncio.Event().wait()
                finally:
                    send_closed.set()

        async def receive():
            await asyncio.Event().wait()

        response = InlineStreamingResponse(session, body, media_type="text/event-stream")
        await asyncio.wait_for(
            response({"type": "http", "asgi": {"spec_version": "2.4"}}, receive, send), 0.5
        )
        assert blocked.is_set() and send_closed.is_set()
        await session._execution.wait()
        assert (
            repository.generation_terminal_event(
                session.job.job_id,
                claim_attempt=session.job.attempts,
            ).event_type
            == "output_ready"
        )
        assert service._execution_owner.queued_bytes == 0

    asyncio.run(asyncio.wait_for(scenario(), 5))


def test_cancelled_admission_handoff_and_terminal_retry_do_not_duplicate_generation(repository):
    async def scenario():
        committed = asyncio.Event()
        return_value = asyncio.Event()

        class Calls(BaseCalls):
            async def run(self, operation, *args, **kwargs):
                result = operation(*args, **kwargs)
                if operation.__name__ == "start_generation_attempt":
                    committed.set()
                    await return_value.wait()
                return result

        class Text(OpeningText):
            stream = OpeningText.stream_opening

        text = Text(repository, "안녕하세요")
        capacity = Capacity()
        service = InlineGenerationService(
            repository,
            text=text,
            capacity=capacity,
            calls=Calls(),
            lease_seconds=10,
            provider_timeout_seconds=5,
            process_owned=True,
        )
        opening = asyncio.create_task(service.open("run-opening-inline", "message", "안녕"))
        await committed.wait()
        opening.cancel()
        return_value.set()
        with pytest.raises(asyncio.CancelledError):
            await opening
        await service.aclose()
        assert text.calls == 1
        assert capacity.leases[0].released
        replay = await service.open("run-opening-inline", "message", "안녕")
        assert [event.event async for event in replay.events()] == ["accepted", "output_ready"]
        assert text.calls == 1
        assert len(capacity.leases) == 1
        assert not service._sessions

    asyncio.run(asyncio.wait_for(scenario(), 5))


def test_shutdown_waits_for_uncertain_admission_receipt_handoff(repository, monkeypatch):
    import relationship_quest_chat.application.inline_generation as inline

    original_wait = inline.wait_for_cleanup
    original_start = repository.start_generation_attempt

    async def short_wait(task, **kwargs):
        return await original_wait(task, timeout_seconds=0.01)

    monkeypatch.setattr(inline, "wait_for_cleanup", short_wait)

    def lost_start(*args, **kwargs):
        original_start(*args, **kwargs)
        raise OSError("commit response lost")

    monkeypatch.setattr(repository, "start_generation_attempt", lost_start)

    async def scenario():
        checking = asyncio.Event()
        confirm = asyncio.Event()

        class Calls(BaseCalls):
            async def run(self, operation, *args, **kwargs):
                if operation.__name__ == "confirm_generation_admission":
                    checking.set()
                    await confirm.wait()
                return operation(*args, **kwargs)

        class Text(OpeningText):
            stream = OpeningText.stream_opening

        capacity = Capacity()
        text = Text(repository, "안녕하세요")
        service = InlineGenerationService(
            repository,
            text=text,
            capacity=capacity,
            calls=Calls(),
            lease_seconds=10,
            provider_timeout_seconds=5,
            process_owned=True,
        )
        with pytest.raises(OSError, match="commit response lost"):
            await service.open("run-opening-inline", "message", "안녕")
        await checking.wait()
        shutdown = asyncio.create_task(service.aclose())
        await asyncio.sleep(0.02)
        assert not shutdown.done()
        assert not capacity.leases[0].released
        confirm.set()
        await shutdown
        job = repository.generation_job_for_message("run-opening-inline", "message")
        assert (
            repository.generation_terminal_event(
                job.job_id,
                claim_attempt=job.attempts,
            ).event_type
            == "output_ready"
        )
        assert text.calls == 1
        assert capacity.leases[0].released
        assert not service._sessions

    asyncio.run(asyncio.wait_for(scenario(), 5))


def test_renewal_failure_is_durable_and_is_not_a_transport_disconnect(repository, monkeypatch):
    from tests.support.inline_fakes import BlockingText

    def failed_renew(*args, **kwargs):
        raise OSError("renewal DB unavailable")

    monkeypatch.setattr(repository, "renew_generation_lease", failed_renew)

    async def scenario():
        capacity = Capacity()
        service = InlineGenerationService(
            repository,
            text=BlockingText(),
            capacity=capacity,
            calls=Calls(),
            lease_seconds=1,
            provider_timeout_seconds=5,
            heartbeat_seconds=0.01,
            process_owned=True,
        )
        session = await service.open("run-opening-inline", "message", "안녕")
        with pytest.raises(ExceptionGroup):
            await session._execution.wait()
        terminal = repository.generation_terminal_event(
            session.job.job_id,
            claim_attempt=session.job.attempts,
        )
        assert terminal.event_type == "failed"
        assert terminal.payload["errorCode"] == "GENERATION_LEASE_RENEWAL_FAILED"
        assert capacity.leases[0].released
        await session.aclose()
        assert service._execution_owner.active_count == 0

    asyncio.run(asyncio.wait_for(scenario(), 5))


def test_waiting_admission_survives_owner_slot_turnover(repository):
    from relationship_quest_chat.adapters.http.inline_capacity import InlineGenerationCapacity

    created_run(repository, "second-run", user_id="other")

    async def scenario():
        entered = asyncio.Event()
        release = asyncio.Event()

        class Text(OpeningText):
            async def stream(self, job):
                if job.run_id == "run-opening-inline":
                    entered.set()
                    await release.wait()
                async for item in self.stream_opening(job):
                    yield item

        capacity = InlineGenerationCapacity(max_in_flight=1, max_waiters=1, wait_timeout=1)
        service = InlineGenerationService(
            repository,
            text=Text(repository, "안녕하세요"),
            capacity=capacity,
            calls=Calls(),
            lease_seconds=10,
            provider_timeout_seconds=5,
            process_owned=True,
            execution_owner_max_executions=1,
        )
        first = await service.open("run-opening-inline", "message", "안녕")
        await entered.wait()
        waiting = asyncio.create_task(service.open("second-run", "message", "안녕"))
        while not capacity.waiting:
            await asyncio.sleep(0)
        release.set()
        second = await waiting
        await first.aclose()
        await second.aclose()
        await service.aclose()
        for session in (first, second):
            assert (
                repository.generation_terminal_event(
                    session.job.job_id,
                    claim_attempt=session.job.attempts,
                ).event_type
                == "output_ready"
            )
        assert capacity.active == 0
        assert service._execution_owner.active_count == 0

    asyncio.run(asyncio.wait_for(scenario(), 5))


def test_owned_generation_configuration_defaults_to_enabled():
    from relationship_quest_chat.config import RuntimeSettings

    default = RuntimeSettings.from_env({})
    assert default.process_owned_generation_enabled is True
    assert default.generation_observer_write_timeout_seconds == 5
    overridden = RuntimeSettings.from_env(
        {
            "RQC_PROCESS_OWNED_GENERATION_ENABLED": "false",
            "RQC_GENERATION_OBSERVER_WRITE_TIMEOUT_SECONDS": ".25",
        }
    )
    assert overridden.process_owned_generation_enabled is False
    assert overridden.generation_observer_write_timeout_seconds == 0.25
