import asyncio
import threading

from relationship_quest_chat.adapters.http.bounded_calls import BoundedCallRunner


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
