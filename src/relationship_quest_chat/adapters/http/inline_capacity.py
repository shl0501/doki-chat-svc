"""Process-local bounded admission for request-coupled generation."""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from dataclasses import dataclass

from relationship_quest_chat.application.errors import GenerationCapacityExceeded
from relationship_quest_chat.operations.events import emit_operational_event

LOGGER = logging.getLogger(__name__)


@dataclass(slots=True)
class InlineGenerationLease:
    _capacity: InlineGenerationCapacity
    _released: bool = False

    async def release(self) -> None:
        await self._capacity._release(self)

    async def __aenter__(self) -> InlineGenerationLease:
        return self

    async def __aexit__(self, *_args: object) -> None:
        await self.release()


class InlineGenerationCapacity:
    def __init__(self, *, max_in_flight: int, max_waiters: int, wait_timeout: float) -> None:
        if min(max_in_flight, max_waiters) < 1 or wait_timeout <= 0:
            raise ValueError("inline generation capacity values must be positive")
        self._max_in_flight = max_in_flight
        self._max_waiters = max_waiters
        self._wait_timeout = wait_timeout
        self._condition = asyncio.Condition()
        self._queue: deque[object] = deque()
        self._active = 0
        self._closed = False
        self._rejections = 0

    @property
    def active(self) -> int:
        return self._active

    @property
    def waiting(self) -> int:
        return len(self._queue)

    @property
    def rejections(self) -> int:
        return self._rejections

    async def acquire(self) -> InlineGenerationLease:
        async with self._condition:
            if self._closed:
                self._reject()
            if self._active < self._max_in_flight and not self._queue:
                self._active += 1
                return InlineGenerationLease(self)
            if len(self._queue) >= self._max_waiters:
                self._reject()
            ticket = object()
            self._queue.append(ticket)
            try:
                async with asyncio.timeout(self._wait_timeout):
                    while not self._closed and (
                        self._queue[0] is not ticket or self._active >= self._max_in_flight
                    ):
                        await self._condition.wait()
                if self._closed:
                    self._queue.remove(ticket)
                    self._reject()
                self._queue.popleft()
                self._active += 1
                self._condition.notify_all()
                return InlineGenerationLease(self)
            except TimeoutError:
                try:
                    self._queue.remove(ticket)
                except ValueError:
                    pass
                self._condition.notify_all()
                self._reject()
            except asyncio.CancelledError:
                try:
                    self._queue.remove(ticket)
                except ValueError:
                    pass
                self._condition.notify_all()
                raise

    def _reject(self) -> None:
        self._rejections += 1
        emit_operational_event(
            LOGGER,
            "generation.admission",
            active=self._active,
            waiters=len(self._queue),
            rejections=self._rejections,
        )
        raise GenerationCapacityExceeded("inline generation capacity exceeded")

    async def _release(self, lease: InlineGenerationLease) -> None:
        async with self._condition:
            if lease._released:
                return
            lease._released = True
            self._active -= 1
            self._condition.notify_all()

    async def close(self) -> None:
        async with self._condition:
            self._closed = True
            self._condition.notify_all()


__all__ = ["InlineGenerationCapacity", "InlineGenerationLease"]
