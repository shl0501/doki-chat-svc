import asyncio

import pytest

from relationship_quest_chat.application.reply_suggestion_execution import (
    ReplySuggestionExecution,
    SuggestionCapacityExceeded,
)


def test_duplicate_execution_and_bounded_capacity():
    async def scenario():
        owner = ReplySuggestionExecution(max_executions=1)
        release = asyncio.Event()
        first = owner.start(("r", 0), release.wait)
        assert first is owner.start(("r", 0), release.wait)
        assert owner.start(("other", 0), release.wait) is None
        release.set()
        await first
        await owner.aclose()

    asyncio.run(scenario())


def test_observer_cancellation_does_not_cancel_generation():
    async def scenario():
        owner = ReplySuggestionExecution(max_observers=1)
        release = asyncio.Event()
        task = owner.start(("r", 0), release.wait)
        observer = asyncio.create_task(owner.observe(task, timeout=10))
        await asyncio.sleep(0)
        with pytest.raises(SuggestionCapacityExceeded):
            await owner.observe(task, timeout=1)
        observer.cancel()
        with pytest.raises(asyncio.CancelledError):
            await observer
        assert not task.cancelled()
        release.set()
        await task
        await owner.aclose()

    asyncio.run(scenario())


def test_timed_out_provider_retains_capacity_until_cleanup():
    async def scenario():
        owner = ReplySuggestionExecution(max_executions=1)
        cleanup = asyncio.Event()
        timed_out = asyncio.Event()

        async def provider():
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                await cleanup.wait()
                return "late result"

        async def work():
            with pytest.raises(TimeoutError):
                await owner.provider(("r", 0), provider, timeout=0.01)
            timed_out.set()

        task = owner.start(("r", 0), work)
        await timed_out.wait()
        await task
        assert owner.start(("other", 0), cleanup.wait) is None
        cleanup.set()
        await owner.aclose()
        assert owner.pending == 0

    asyncio.run(scenario())


def test_sdk_reported_unconfirmed_cleanup_keeps_capacity_until_restart():
    from relationship_quest_chat.application.reply_suggestion_execution import (
        SuggestionCleanupPending,
    )

    async def scenario():
        owner = ReplySuggestionExecution(max_executions=1)

        async def broken():
            error = RuntimeError("SDK close is unconfirmed")
            error.provider_cleanup_incomplete = True
            raise error

        async def work():
            with pytest.raises(RuntimeError):
                await owner.provider(("r", 0), broken)

        await owner.start(("r", 0), work)
        assert owner.pending == 1
        assert owner.start(("next", 0), broken) is None
        with pytest.raises(SuggestionCleanupPending):
            await owner.aclose()

    asyncio.run(scenario())
