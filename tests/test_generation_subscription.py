from __future__ import annotations

import asyncio

from relationship_quest_chat.application.generation_subscription import (
    GenerationSubscription,
    SubscriptionBudget,
)


def test_slow_subscriber_detaches_without_blocking_other_subscriber():
    async def scenario():
        budget = SubscriptionBudget(100)
        slow = GenerationSubscription(budget, size_of=len, max_frames=1, max_bytes=10)
        fast = GenerationSubscription(budget, size_of=len, max_frames=2, max_bytes=10)
        assert slow.offer(b"a") and fast.offer(b"a")
        assert not slow.offer(b"b")
        assert slow.reason == "frame_capacity"
        assert fast.offer(b"b")
        fast.finish()
        assert [item async for item in fast.events()] == [b"a", b"b"]
        assert budget.used_bytes == 0

    asyncio.run(scenario())


def test_budget_counts_yielded_frame_until_consumer_releases_it():
    async def scenario():
        budget = SubscriptionBudget(4)
        first = GenerationSubscription(budget, size_of=len)
        other = GenerationSubscription(budget, size_of=len)
        assert first.offer(b"abcd")
        iterator = first.events()
        assert await anext(iterator) == b"abcd"
        assert not other.offer(b"x")
        assert other.reason == "process_capacity"
        first.detach("disconnect")
        assert budget.used_bytes == 4
        await iterator.aclose()
        assert budget.used_bytes == 0

    asyncio.run(scenario())


def test_age_expiry_clears_unread_queue_even_after_producer_finishes():
    async def scenario():
        budget = SubscriptionBudget(100)
        sub = GenerationSubscription(budget, size_of=len, max_age_seconds=0.01)
        assert sub.offer(b"hello")
        sub.finish()
        await asyncio.wait_for(sub.closed.wait(), timeout=1)
        assert sub.reason == "frame_age"
        assert budget.used_bytes == 0
        assert [item async for item in sub.events()] == []

    asyncio.run(scenario())


def test_single_oversized_frame_and_cancelled_reader_leave_no_budget():
    async def scenario():
        budget = SubscriptionBudget(100)
        sub = GenerationSubscription(budget, size_of=len, max_bytes=2)
        assert not sub.offer(b"abc")
        assert budget.used_bytes == 0
        pending = GenerationSubscription(budget, size_of=len)
        iterator = pending.events()
        reader = asyncio.create_task(anext(iterator))
        await asyncio.sleep(0)
        reader.cancel()
        try:
            await reader
        except asyncio.CancelledError:
            pass
        assert pending.closed.is_set()
        assert budget.used_bytes == 0

    asyncio.run(scenario())
