from __future__ import annotations

import asyncio
import json
import threading

import pytest
from starlette.requests import Request

from relationship_quest_chat.adapters.http.bounded_calls import (
    BoundedCallCapacityExceeded,
    BoundedCallRunner,
)
from relationship_quest_chat.adapters.http.canonical_generation_read import (
    canonical_generation_batch_response,
)
from relationship_quest_chat.config import RuntimeSettings


def test_cancelled_observers_keep_database_slots_until_futures_finish() -> None:
    async def scenario() -> None:
        runner = BoundedCallRunner(2, max_waiters=8, wait_timeout=0.25)
        started = threading.Barrier(3)
        release = threading.Event()

        def database_operation() -> str:
            started.wait(timeout=2)
            release.wait(timeout=2)
            return "done"

        first = asyncio.create_task(runner.run(database_operation))
        second = asyncio.create_task(runner.run(database_operation))
        await asyncio.to_thread(started.wait, 2)
        assert runner.running == 2

        first.cancel()
        second.cancel()
        await asyncio.gather(first, second, return_exceptions=True)
        assert runner.running == 2
        assert runner.retained_futures == 2

        third = asyncio.create_task(runner.run(database_operation))
        await asyncio.sleep(0.05)
        assert runner.running == 2
        assert runner.waiting == 1
        third.cancel()
        await asyncio.gather(third, return_exceptions=True)

        release.set()
        await asyncio.wait_for(runner.close(), timeout=2)
        assert runner.running == 0
        assert runner.waiting == 0
        assert runner.retained_futures == 0

    asyncio.run(asyncio.wait_for(scenario(), timeout=5))


def test_runner_rejects_waiters_after_finite_queue_and_timeout() -> None:
    async def scenario() -> None:
        runner = BoundedCallRunner(1, max_waiters=1, wait_timeout=0.03)
        started = threading.Event()
        release = threading.Event()

        def blocked() -> None:
            started.set()
            release.wait(timeout=2)

        active = asyncio.create_task(runner.run(blocked))
        await asyncio.to_thread(started.wait, 2)
        waiter = asyncio.create_task(runner.run(blocked))
        await asyncio.sleep(0)
        with pytest.raises(BoundedCallCapacityExceeded):
            await runner.run(blocked)
        with pytest.raises(BoundedCallCapacityExceeded):
            await waiter
        release.set()
        await active
        await runner.close()

    asyncio.run(asyncio.wait_for(scenario(), timeout=5))


def test_canonical_read_capacity_has_bounded_defaults_and_env_overrides() -> None:
    defaults = RuntimeSettings.from_env({})
    configured = RuntimeSettings.from_env(
        {
            "RQC_CANONICAL_READ_MAX_CONCURRENCY": "3",
            "RQC_CANONICAL_READ_MAX_WAITERS": "5",
            "RQC_CANONICAL_READ_WAIT_TIMEOUT_SECONDS": "0.4",
        }
    )

    assert (
        defaults.canonical_read_max_concurrency,
        defaults.canonical_read_max_waiters,
        defaults.canonical_read_wait_timeout_seconds,
    ) == (2, 8, 0.25)
    assert (
        configured.canonical_read_max_concurrency,
        configured.canonical_read_max_waiters,
        configured.canonical_read_wait_timeout_seconds,
    ) == (3, 5, 0.4)


def test_cancelled_http_batch_observers_do_not_release_running_database_futures() -> None:
    async def scenario() -> None:
        runner = BoundedCallRunner(2, max_waiters=8, wait_timeout=0.25)
        started = threading.Barrier(3)
        release = threading.Event()

        class Store:
            def canonical_generation_results(self, *_args, **_kwargs):
                started.wait(timeout=2)
                release.wait(timeout=2)
                return ()

        payload = json.dumps(
            {
                "references": [
                    {
                        "runId": "run-1",
                        "clientMessageId": "message-1",
                        "generationJobId": "job-1",
                        "attempt": 1,
                        "terminalEventId": 1,
                        "executionMode": "worker",
                    }
                ]
            }
        ).encode()

        def request() -> Request:
            delivered = False

            async def receive():
                nonlocal delivered
                if delivered:
                    return {"type": "http.disconnect"}
                delivered = True
                return {"type": "http.request", "body": payload, "more_body": False}

            return Request(
                {
                    "type": "http",
                    "method": "POST",
                    "path": "/v1/generation-results:batchGet",
                    "headers": [],
                },
                receive,
            )

        observers = [
            asyncio.create_task(
                canonical_generation_batch_response(
                    request(), store=Store(), runner=runner, user_id="owner"
                )
            )
            for _ in range(2)
        ]
        await asyncio.to_thread(started.wait, 2)
        assert runner.running == 2
        for observer in observers:
            observer.cancel()
        await asyncio.gather(*observers, return_exceptions=True)
        assert runner.running == 2
        assert runner.retained_futures == 2

        release.set()
        await asyncio.wait_for(runner.close(), timeout=2)
        assert runner.running == 0
        assert runner.retained_futures == 0

    asyncio.run(asyncio.wait_for(scenario(), timeout=5))


def test_shutdown_rejects_already_queued_calls_without_submitting_after_close():
    async def scenario():
        from threading import Event
        entered, finish = Event(), Event()
        calls = []
        runner = BoundedCallRunner(1, max_waiters=1, wait_timeout=1)
        def first():
            calls.append("first")
            entered.set()
            finish.wait(2)
        active = asyncio.create_task(runner.run(first))
        while not entered.is_set():
            await asyncio.sleep(0)
        queued = asyncio.create_task(runner.run(lambda: calls.append("queued")))
        while runner.waiting != 1:
            await asyncio.sleep(0)
        closing = asyncio.create_task(runner.close())
        await asyncio.sleep(0)
        finish.set()
        await active
        await closing
        with pytest.raises(RuntimeError, match="closed"):
            await queued
        assert calls == ["first"]
        assert runner.running == runner.waiting == runner.retained_futures == 0

    asyncio.run(scenario())


def test_cancelled_shutdown_drains_real_future_and_can_be_repeated():
    async def scenario():
        from threading import Event
        entered, finish = Event(), Event()
        runner = BoundedCallRunner(1, max_waiters=1, wait_timeout=1)
        def operation():
            entered.set()
            finish.wait(2)
        active = asyncio.create_task(runner.run(operation))
        while not entered.is_set():
            await asyncio.sleep(0)
        closing = asyncio.create_task(runner.close())
        await asyncio.sleep(0)
        closing.cancel()
        await asyncio.sleep(0)
        assert runner.running == 1
        finish.set()
        with pytest.raises(asyncio.CancelledError):
            await closing
        await active
        await runner.close()
        assert runner.running == runner.waiting == runner.retained_futures == 0

    asyncio.run(scenario())
