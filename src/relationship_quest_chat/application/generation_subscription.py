"""Non-blocking generation fanout with bounded per-observer retained bytes."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass


class SubscriptionBudget:
    """Event-loop-local budget, including a frame currently yielded to a writer."""

    def __init__(self, max_bytes: int):
        if max_bytes < 1:
            raise ValueError("max_bytes must be positive")
        self.max_bytes = max_bytes
        self.used_bytes = 0

    def reserve(self, size: int) -> bool:
        if size < 0:
            raise ValueError("negative frame size")
        if self.used_bytes + size > self.max_bytes:
            return False
        self.used_bytes += size
        return True

    def release(self, size: int) -> None:
        if not 0 <= size <= self.used_bytes:
            raise RuntimeError("subscription byte accounting underflow")
        self.used_bytes -= size


@dataclass(frozen=True, slots=True)
class _Frame[T]:
    item: T
    size: int
    enqueued_at: float


class GenerationSubscription[T]:
    def __init__(
        self,
        budget: SubscriptionBudget,
        *,
        size_of: Callable[[T], int],
        max_frames: int = 32,
        max_bytes: int = 65536,
        max_age_seconds: float = 10.0,
    ):
        if max_frames < 1 or max_bytes < 1 or not 0 < max_age_seconds < float("inf"):
            raise ValueError("subscription bounds must be positive and finite")
        self._budget = budget
        self._size_of = size_of
        self._max_frames = max_frames
        self._max_bytes = max_bytes
        self._max_age = max_age_seconds
        self._queue: deque[_Frame[T]] = deque()
        self._bytes = 0
        self._inflight: _Frame[T] | None = None
        self._ready = asyncio.Event()
        self.closed = asyncio.Event()
        self.reason: str | None = None
        self._finished = False
        self._reading = False
        self._timer: asyncio.TimerHandle | None = None

    def offer(self, item: T) -> bool:
        if self.closed.is_set() or self._finished:
            return False
        if len(self._queue) + (self._inflight is not None) >= self._max_frames:
            self.detach("frame_capacity")
            return False
        size = self._size_of(item)
        if size < 0:
            raise ValueError("negative frame size")
        if self._bytes + size > self._max_bytes:
            self.detach("byte_capacity")
            return False
        if not self._budget.reserve(size):
            self.detach("process_capacity")
            return False
        self._queue.append(_Frame(item, size, asyncio.get_running_loop().time()))
        self._bytes += size
        self._schedule_expiry()
        self._ready.set()
        return True

    def finish(self) -> None:
        self._finished = True
        self._ready.set()

    def detach(self, reason: str = "detached") -> None:
        if self.closed.is_set():
            return
        self.reason = reason
        self.closed.set()
        while self._queue:
            frame = self._queue.popleft()
            self._budget.release(frame.size)
            self._bytes -= frame.size
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        self._ready.set()

    def _schedule_expiry(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        oldest = self._inflight or (self._queue[0] if self._queue else None)
        if oldest is not None and not self.closed.is_set():
            self._timer = asyncio.get_running_loop().call_at(
                oldest.enqueued_at + self._max_age, self.detach, "frame_age"
            )

    async def events(self) -> AsyncIterator[T]:
        if self._reading:
            raise RuntimeError("a subscription has one reader")
        self._reading = True
        try:
            while not self.closed.is_set():
                if self._queue:
                    frame = self._inflight = self._queue.popleft()
                    try:
                        yield frame.item
                    finally:
                        self._inflight = None
                        self._budget.release(frame.size)
                        self._bytes -= frame.size
                        # Do not retain a delivered payload during the next idle wait.
                        del frame
                        self._schedule_expiry()
                    continue
                if self._finished:
                    return
                self._ready.clear()
                await self._ready.wait()
        finally:
            self.detach("reader_closed")
            self._reading = False
