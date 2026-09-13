import asyncio

import pytest

from relationship_quest_chat.adapters.http.inline_capacity import InlineGenerationCapacity
from relationship_quest_chat.application.errors import GenerationCapacityExceeded


def test_capacity_rejects_beyond_bounded_waiters_and_balances_counters() -> None:
    async def scenario() -> None:
        capacity = InlineGenerationCapacity(max_in_flight=1, max_waiters=1, wait_timeout=1)
        active = None
        waiter = None
        acquired = None
        try:
            active = await capacity.acquire()
            waiter = asyncio.create_task(capacity.acquire())
            await asyncio.sleep(0)
            with pytest.raises(GenerationCapacityExceeded):
                await capacity.acquire()
            await active.release()
            active = None
            acquired = await asyncio.wait_for(waiter, timeout=2)
            waiter = None
            await acquired.release()
            acquired = None
            assert capacity.active == 0
            assert capacity.waiting == 0
        finally:
            if waiter is not None:
                waiter.cancel()
                await asyncio.gather(waiter, return_exceptions=True)
            if acquired is not None:
                await acquired.release()
            if active is not None:
                await active.release()
            await asyncio.wait_for(capacity.close(), timeout=2)

    asyncio.run(asyncio.wait_for(scenario(), timeout=5))


def test_unbounded_wait_mode_queues_instead_of_rejecting() -> None:
    async def scenario() -> None:
        capacity = InlineGenerationCapacity(max_in_flight=1, max_waiters=None, wait_timeout=None)
        active = await capacity.acquire()
        waiters = [asyncio.create_task(capacity.acquire()) for _ in range(5)]
        await asyncio.sleep(0)
        assert capacity.waiting == 5
        assert capacity.rejections == 0
        for lease in list(waiters):
            await active.release()
            active = await lease
        await active.release()
        assert capacity.active == 0
        await capacity.close()

    asyncio.run(asyncio.wait_for(scenario(), timeout=5))


def test_capacity_cancellation_removes_waiter() -> None:
    async def scenario() -> None:
        capacity = InlineGenerationCapacity(max_in_flight=1, max_waiters=1, wait_timeout=1)
        active = None
        waiter = None
        try:
            active = await capacity.acquire()
            waiter = asyncio.create_task(capacity.acquire())
            await asyncio.sleep(0)
            waiter.cancel()
            with pytest.raises(asyncio.CancelledError):
                await waiter
            waiter = None
            await active.release()
            active = None
            assert capacity.active == 0
            assert capacity.waiting == 0
        finally:
            if waiter is not None:
                waiter.cancel()
                await asyncio.gather(waiter, return_exceptions=True)
            if active is not None:
                await active.release()
            await asyncio.wait_for(capacity.close(), timeout=2)

    asyncio.run(asyncio.wait_for(scenario(), timeout=5))
