import asyncio
import threading

import pytest

from relationship_quest_chat.adapters.http.bounded_calls import BoundedCallRunner
from relationship_quest_chat.application.errors import BoundedCallCapacityExceeded


def test_runner_bounds_short_repository_calls_and_closes() -> None:
    async def scenario() -> None:
        runner = BoundedCallRunner(2)
        lock = threading.Lock()
        active = 0
        maximum = 0

        def operation() -> None:
            nonlocal active, maximum
            with lock:
                active += 1
                maximum = max(maximum, active)
            threading.Event().wait(0.01)
            with lock:
                active -= 1

        try:
            await asyncio.gather(*(runner.run(operation) for _ in range(6)))
            assert maximum == 2
        finally:
            await asyncio.wait_for(runner.close(), timeout=2)

    asyncio.run(asyncio.wait_for(scenario(), timeout=5))


from relationship_quest_chat.application.errors import BoundedCallCapacityExceeded



def test_partitioned_runner_keeps_receipt_floor_in_same_total() -> None:
    async def scenario() -> None:
        runner = BoundedCallRunner(
            2,
            max_waiters=2,
            wait_timeout=0.05,
            reservations={"receipt": 1, "lifecycle": 1},
            roles=("receipt", "lifecycle"),
            default_role="lifecycle",
        )
        hold = threading.Event()
        started = threading.Barrier(3)

        def blocking() -> None:
            started.wait(1)
            hold.wait(1)

        try:
            owners = [asyncio.create_task(runner.run(blocking, role="lifecycle")) for _ in range(2)]
            await asyncio.to_thread(started.wait, 1)
            waiter = asyncio.create_task(runner.run(lambda: None, role="lifecycle"))
            await asyncio.sleep(0)
            assert runner._slots.snapshot()["partitions"]["lifecycle"]["waiting"] == 1
            with pytest.raises(BoundedCallCapacityExceeded):
                await runner.run(lambda: None, role="lifecycle")
            receipt = asyncio.create_task(runner.run(lambda: None, role="receipt"))
            await asyncio.sleep(0)
            assert runner._slots.snapshot()["partitions"]["receipt"]["waiting"] == 1
            hold.set()
            await asyncio.wait_for(receipt, 1)
            waiter.cancel()
            await asyncio.gather(*owners, waiter, return_exceptions=True)
        finally:
            hold.set()
            await asyncio.wait_for(runner.close(), timeout=2)

    asyncio.run(asyncio.wait_for(scenario(), timeout=5))


def test_idle_reserved_slot_is_borrowed_then_returned_without_cancel() -> None:
    async def scenario() -> None:
        runner = BoundedCallRunner(
            2,
            max_waiters=2,
            wait_timeout=0.05,
            reservations={"receipt": 1, "lifecycle": 1},
            roles=("receipt", "lifecycle"),
            default_role="lifecycle",
        )
        hold = threading.Event()
        started = threading.Barrier(3)

        def blocking() -> None:
            started.wait(1)
            hold.wait(1)

        try:
            tasks = [asyncio.create_task(runner.run(blocking, role="lifecycle")) for _ in range(2)]
            await asyncio.to_thread(started.wait, 1)
            assert runner._slots.snapshot()["partitions"]["lifecycle"]["active"] == 2
            assert runner._slots.snapshot()["partitions"]["receipt"]["active"] == 0
            receipt = asyncio.create_task(runner.run(lambda: None, role="receipt"))
            await asyncio.sleep(0.02)
            assert not receipt.done()
            assert runner._slots.snapshot()["partitions"]["receipt"]["waiting"] == 1
            assert all(not task.done() for task in tasks)
            hold.set()
            await asyncio.wait_for(receipt, 1)
            await asyncio.gather(*tasks)
        finally:
            hold.set()
            await asyncio.wait_for(runner.close(), timeout=2)

    asyncio.run(asyncio.wait_for(scenario(), timeout=5))
