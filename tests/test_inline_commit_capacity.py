"""Only pre-submission saturation may retry an immutable owned commit."""

import asyncio

import pytest

from relationship_quest_chat.adapters.http.bounded_calls import BoundedCallCapacityExceeded
from relationship_quest_chat.application.inline_generation import InlineGenerationService
from tests.support.inline_fakes import Calls as BaseCalls
from tests.support.inline_fakes import Capacity, OpeningText, opening_repository


@pytest.mark.parametrize("opening", [False, True])
def test_owned_commit_retries_pre_submission_capacity_and_keeps_result(opening):
    async def scenario():
        repo = opening_repository()
        attempts = 0
        closed = False

        class Calls(BaseCalls):
            async def run(self, operation, *args, **kwargs):
                nonlocal attempts
                if operation.__name__ in ("commit_generation_text", "commit_opening_text"):
                    assert closed
                    attempts += 1
                    if attempts <= 2:
                        raise BoundedCallCapacityExceeded("queue full")
                return await super().run(operation, *args, **kwargs)

        class Text(OpeningText):
            async def stream(self, job):
                nonlocal closed
                try:
                    async for value in self.stream_opening(job):
                        yield value
                finally:
                    closed = True

            stream_opening_original = OpeningText.stream_opening

            async def stream_opening(self, job):
                nonlocal closed
                try:
                    async for value in self.stream_opening_original(job):
                        yield value
                finally:
                    closed = True

        service = InlineGenerationService(
            repo,
            text=Text(repo, "hello"),
            calls=Calls(),
            capacity=Capacity(),
            lease_seconds=1,
            provider_timeout_seconds=1,
            process_owned=True,
            execution_owner_max_executions=1,
        )
        session = await (
            service.open_opening("run-opening-inline", "opening")
            if opening
            else service.open("run-opening-inline", "message", "hi")
        )
        await service._execution_owner.drain()
        terminal = repo.generation_terminal_event(session.job.job_id, claim_attempt=1)
        assert terminal.event_type == "output_ready"
        assert attempts == 3
        assert service._execution_owner.active_count == 0
        assert not service._sessions

    asyncio.run(asyncio.wait_for(scenario(), 3))


@pytest.mark.parametrize("mode", ["exhausted", "unknown_write", "legacy"])
def test_commit_failure_classification_and_no_unsafe_reexecution(mode):
    async def scenario():
        repo = opening_repository()
        attempts = 0

        class Calls(BaseCalls):
            async def run(self, operation, *args, **kwargs):
                nonlocal attempts
                if operation.__name__ == "commit_generation_text":
                    attempts += 1
                    if mode == "unknown_write":
                        raise RuntimeError("write outcome unknown")
                    raise BoundedCallCapacityExceeded("queue full")
                return await super().run(operation, *args, **kwargs)

        class Text(OpeningText):
            stream = OpeningText.stream_opening

        capacity = Capacity()
        service = InlineGenerationService(
            repo,
            text=Text(repo, "hello"),
            calls=Calls(),
            capacity=capacity,
            lease_seconds=1,
            provider_timeout_seconds=1,
            process_owned=mode != "legacy",
            terminal_commit_wait_seconds=0.025,
        )
        session = await service.open("run-opening-inline", "message", "hi")
        if mode == "legacy":
            with pytest.raises(BoundedCallCapacityExceeded):
                async for _ in session.events():
                    pass
        else:
            await service._execution_owner.drain()
        terminal = repo.generation_terminal_event(session.job.job_id, claim_attempt=1)
        expected = {
            "exhausted": "GENERATION_STORAGE_CAPACITY_EXCEEDED",
            "unknown_write": "GENERATION_EXECUTION_FAILED",
            "legacy": "CLIENT_DISCONNECTED",
        }[mode]
        assert terminal.event_type == "failed"
        assert terminal.payload["errorCode"] == expected
        assert terminal.payload["retryable"] is True
        assert attempts >= 2 if mode == "exhausted" else attempts == 1
        assert capacity.leases[0].released

    asyncio.run(asyncio.wait_for(scenario(), 3))


def test_commit_wait_outlives_provider_deadline_and_renewal_queue_recovers():
    async def scenario():
        repo = opening_repository()
        commit_attempts, renewal_attempts = 0, 0
        commit_started = None

        class Calls(BaseCalls):
            async def run(self, operation, *args, **kwargs):
                nonlocal commit_attempts, renewal_attempts, commit_started
                if operation.__name__ == "commit_generation_text":
                    commit_attempts += 1
                    if commit_started is None:
                        commit_started = asyncio.get_running_loop().time()
                    if asyncio.get_running_loop().time() - commit_started < 0.15:
                        raise BoundedCallCapacityExceeded("commit queue full")
                if operation.__name__ == "renew_generation_lease":
                    renewal_attempts += 1
                    if renewal_attempts == 1:
                        raise BoundedCallCapacityExceeded("renewal queue full")
                return await super().run(operation, *args, **kwargs)

        class Text(OpeningText):
            stream = OpeningText.stream_opening

        service = InlineGenerationService(
            repo,
            text=Text(repo, "hello"),
            calls=Calls(),
            capacity=Capacity(),
            lease_seconds=0.3,
            provider_timeout_seconds=0.05,
            heartbeat_seconds=0.02,
            process_owned=True,
            terminal_commit_wait_seconds=0.5,
        )
        session = await service.open("run-opening-inline", "message", "hi")
        await service._execution_owner.drain()
        terminal = repo.generation_terminal_event(session.job.job_id, claim_attempt=1)
        assert terminal.event_type == "output_ready"
        assert renewal_attempts >= 2
        assert commit_attempts >= 2

    asyncio.run(asyncio.wait_for(scenario(), 3))


def test_real_executor_saturation_keeps_one_counted_commit_owner():
    from threading import Event

    from relationship_quest_chat.adapters.http.bounded_calls import BoundedCallRunner

    async def scenario():
        repo = opening_repository()
        provider_release, provider_closed = asyncio.Event(), asyncio.Event()
        thread_release, thread_entered = Event(), Event()

        class Text(OpeningText):
            async def stream(self, job):
                try:
                    await provider_release.wait()
                    async for value in self.stream_opening(job):
                        yield value
                finally:
                    provider_closed.set()

        calls = BoundedCallRunner(1, max_waiters=0, wait_timeout=0.01)
        capacity = Capacity()
        service = InlineGenerationService(
            repo,
            text=Text(repo, "hello"),
            calls=calls,
            capacity=capacity,
            lease_seconds=10,
            provider_timeout_seconds=1,
            process_owned=True,
            execution_owner_max_executions=1,
            terminal_commit_wait_seconds=0.5,
        )
        session = await service.open("run-opening-inline", "message", "hi")

        def occupy():
            thread_entered.set()
            thread_release.wait(2)

        occupied = asyncio.create_task(calls.run(occupy))
        try:
            while not thread_entered.is_set():
                await asyncio.sleep(0)
            provider_release.set()
            await provider_closed.wait()
            await asyncio.sleep(0.04)
            assert calls.running == 1 and calls.waiting == 0
            assert service._execution_owner.active_count == 1
            assert not capacity.leases[0].released
            assert session._commit_task is not None and not session._commit_task.done()
            thread_release.set()
            await occupied
            await service._execution_owner.drain()
            terminal = repo.generation_terminal_event(session.job.job_id, claim_attempt=1)
            assert terminal.event_type == "output_ready"
            assert calls.retained_futures == 0 and calls.waiting == 0
            assert capacity.leases[0].released
        finally:
            thread_release.set()
            await occupied
            await calls.close()

    asyncio.run(asyncio.wait_for(scenario(), 3))


def test_exhausted_renewal_admission_keeps_truthful_failure_and_closes_provider():
    async def scenario():
        repo = opening_repository()
        closed = False
        renewals = 0

        class Calls(BaseCalls):
            async def run(self, operation, *args, **kwargs):
                nonlocal renewals
                if operation.__name__ == "renew_generation_lease":
                    renewals += 1
                    raise BoundedCallCapacityExceeded("renewal queue full")
                return await super().run(operation, *args, **kwargs)

        class Text(OpeningText):
            async def stream(self, job):
                nonlocal closed
                try:
                    await asyncio.Event().wait()
                    yield "unreachable"
                finally:
                    closed = True

        capacity = Capacity()
        service = InlineGenerationService(
            repo,
            text=Text(repo, "hello"),
            calls=Calls(),
            capacity=capacity,
            lease_seconds=0.15,
            provider_timeout_seconds=1,
            heartbeat_seconds=0.01,
            process_owned=True,
        )
        session = await service.open("run-opening-inline", "message", "hi")
        await service._execution_owner.drain()
        terminal = repo.generation_terminal_event(session.job.job_id, claim_attempt=1)
        assert terminal.event_type == "failed"
        assert terminal.payload["errorCode"] == "GENERATION_LEASE_RENEWAL_FAILED"
        assert renewals >= 2 and closed and capacity.leases[0].released

    asyncio.run(asyncio.wait_for(scenario(), 3))
