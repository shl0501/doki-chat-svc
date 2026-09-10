from __future__ import annotations

import asyncio

import pytest

from relationship_quest_chat.application.generation_execution_owner import GenerationExecutionOwner


def test_execution_finishes_without_observers_and_keeps_capacity_through_cleanup():
    async def scenario():
        owner = GenerationExecutionOwner(max_executions=1, size_of=len)
        cleanup_started = asyncio.Event()
        cleanup_release = asyncio.Event()

        async def source():
            yield b"hello"

        async def cleanup():
            cleanup_started.set()
            await cleanup_release.wait()

        execution = owner.start(("job", 1), source, cleanup=cleanup)
        await cleanup_started.wait()
        assert owner.active_count == 1
        with pytest.raises(RuntimeError, match="capacity"):
            owner.start(("another", 1), source, cleanup=cleanup)
        cleanup_release.set()
        await execution.wait()
        assert owner.active_count == 0
        assert owner.retained_tasks == 0

    asyncio.run(scenario())


def test_slow_or_cancelled_observer_cannot_stop_producer_or_renewal():
    async def scenario():
        owner = GenerationExecutionOwner(max_executions=1, size_of=len, max_frames=1)
        release = asyncio.Event()
        renewed = asyncio.Event()
        committed = asyncio.Event()

        async def source():
            yield b"a"
            yield b"b"
            await release.wait()
            committed.set()

        async def cleanup():
            pass

        async def renew():
            renewed.set()

        execution = owner.start(
            ("job", 1), source, cleanup=cleanup, renew=renew, renewal_interval=0.01
        )
        observer = execution.subscribe()
        await asyncio.wait_for(renewed.wait(), 1)
        assert observer.closed.is_set()
        assert not committed.is_set()
        release.set()
        await execution.wait()
        assert committed.is_set()
        assert owner.queued_bytes == 0

    asyncio.run(scenario())


def test_waiter_cancel_does_not_cancel_execution_and_errors_are_retrieved():
    async def scenario():
        owner = GenerationExecutionOwner(max_executions=2, size_of=len)
        release = asyncio.Event()

        async def source():
            await release.wait()
            raise ValueError("provider failed")
            yield b"unreachable"

        async def cleanup():
            pass

        execution = owner.start(("job", 1), source, cleanup=cleanup)
        waiter = asyncio.create_task(execution.wait())
        await asyncio.sleep(0)
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter
        assert owner.active_count == 1
        release.set()
        with pytest.raises(ValueError, match="provider failed"):
            await execution.wait()
        assert owner.retained_tasks == 0

    asyncio.run(scenario())
