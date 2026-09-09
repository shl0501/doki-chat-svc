"""Process-owned generation execution, independent of bounded SSE observers."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import aclosing

from relationship_quest_chat.application.generation_subscription import (
    GenerationSubscription,
    SubscriptionBudget,
)


class GenerationExecution[T]:
    def __init__(
        self,
        owner: GenerationExecutionOwner[T],
        identity: tuple[str, int],
        producer: Callable[[], AsyncIterator[T]],
        cleanup: Callable[[], Awaitable[None]],
        renew: Callable[[], Awaitable[None]] | None,
        renewal_interval: float,
    ):
        self.identity = identity
        self._owner = owner
        self._producer = producer
        self._cleanup = cleanup
        self._renew = renew
        self._renewal_interval = renewal_interval
        self._production_done = asyncio.Event()
        self._subscriptions: set[GenerationSubscription[T]] = set()
        self._task: asyncio.Task[None] | None = None

    def subscribe(self) -> GenerationSubscription[T]:
        if self._production_done.is_set():
            raise RuntimeError("execution output finished; read canonical events")
        self._subscriptions = {s for s in self._subscriptions if not s.closed.is_set()}
        if len(self._subscriptions) >= self._owner.max_subscribers:
            raise RuntimeError("subscription capacity exceeded")
        sub = GenerationSubscription(
            self._owner._budget,
            size_of=self._owner._size_of,
            max_frames=self._owner.max_frames,
            max_bytes=self._owner.max_bytes,
            max_age_seconds=self._owner.max_age_seconds,
        )
        self._subscriptions.add(sub)
        return sub

    async def wait(self) -> None:
        assert self._task is not None
        await asyncio.shield(self._task)

    async def _produce(self) -> None:
        try:
            async with aclosing(self._producer()) as events:
                async for event in events:
                    for sub in tuple(self._subscriptions):
                        if not sub.offer(event):
                            self._subscriptions.discard(sub)
                    del event
                    # Yield execution time, never wait for any subscriber to drain.
                    await asyncio.sleep(0)
        finally:
            self._production_done.set()

    async def _renew_until_done(self) -> None:
        assert self._renew is not None
        while not self._production_done.is_set():
            try:
                await asyncio.wait_for(self._production_done.wait(), self._renewal_interval)
                return
            except TimeoutError:
                await self._renew()

    async def _run(self) -> None:
        try:
            if self._renew is None:
                await self._produce()
            else:
                # One execution's failure cancels only its own producer/renewal.
                async with asyncio.TaskGroup() as group:
                    group.create_task(self._produce())
                    group.create_task(self._renew_until_done())
        finally:
            try:
                await self._cleanup()
            finally:
                for sub in self._subscriptions:
                    sub.finish()
                self._subscriptions.clear()


class GenerationExecutionOwner[T]:
    def __init__(
        self,
        *,
        max_executions: int,
        size_of: Callable[[T], int],
        max_subscribers: int = 2,
        max_frames: int = 32,
        max_bytes: int = 65536,
        process_queue_bytes: int = 8 * 1024 * 1024,
        max_age_seconds: float = 10.0,
    ):
        if min(max_executions, max_subscribers, max_frames, max_bytes) < 1:
            raise ValueError("execution/subscription capacities must be positive")
        if not 0 < max_age_seconds < float("inf"):
            raise ValueError("max age must be positive and finite")
        self.max_executions = max_executions
        self.max_subscribers = max_subscribers
        self.max_frames = max_frames
        self.max_bytes = max_bytes
        self.max_age_seconds = max_age_seconds
        self._budget = SubscriptionBudget(process_queue_bytes)
        self._size_of = size_of
        self._executions: dict[tuple[str, int], GenerationExecution[T]] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        self._closed = False
        self._changed = asyncio.Event()

    @property
    def active_count(self) -> int:
        return len(self._executions)

    @property
    def retained_tasks(self) -> int:
        return len(self._tasks)

    @property
    def queued_bytes(self) -> int:
        return self._budget.used_bytes

    def get(self, identity: tuple[str, int]) -> GenerationExecution[T] | None:
        return self._executions.get(identity)

    def start(
        self,
        identity: tuple[str, int],
        producer: Callable[[], AsyncIterator[T]],
        *,
        cleanup: Callable[[], Awaitable[None]],
        renew: Callable[[], Awaitable[None]] | None = None,
        renewal_interval: float = 10.0,
    ) -> GenerationExecution[T]:
        if self._closed:
            raise RuntimeError("execution owner is draining")
        if identity in self._executions:
            raise RuntimeError("generation execution already owned")
        if self.active_count >= self.max_executions:
            raise RuntimeError("generation execution capacity exceeded")
        if not 0 < renewal_interval < float("inf"):
            raise ValueError("renewal interval must be positive and finite")
        execution = GenerationExecution(self, identity, producer, cleanup, renew, renewal_interval)
        self._executions[identity] = execution
        task = execution._task = asyncio.create_task(execution._run())
        self._tasks.add(task)

        def done(completed: asyncio.Task[None]) -> None:
            self._executions.pop(identity, None)
            self._tasks.discard(completed)
            self._changed.set()
            # Retrieve exceptions even when all observers disappeared.
            if not completed.cancelled():
                completed.exception()

        task.add_done_callback(done)
        return execution

    async def wait_available(self) -> None:
        """Wait only with an already-counted admission permit held by the caller.

        Resource release can wake its next permit holder just before the previous
        execution's done callback retires ownership. Bridge that bounded handoff.
        """
        while self.active_count >= self.max_executions and not self._closed:
            self._changed.clear()
            await self._changed.wait()
        if self._closed:
            raise RuntimeError("execution owner is draining")

    async def drain(self) -> None:
        self._closed = True
        self._changed.set()
        tasks = tuple(self._tasks)
        if tasks:
            await asyncio.shield(asyncio.gather(*tasks, return_exceptions=True))
