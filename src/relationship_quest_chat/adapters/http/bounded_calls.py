"""Bounded executor for short synchronous repository calls from async HTTP code."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from typing import Any, TypeVar

T = TypeVar("T")


class BoundedCallRunner:
    def __init__(
        self,
        max_workers: int,
        *,
        max_waiters: int | None = None,
        wait_timeout: float | None = None,
        thread_name_prefix: str = "rqc-inline-db",
    ) -> None:
        if max_workers < 1:
            raise ValueError("max_workers must be positive")
        if max_waiters is not None and max_waiters < 0:
            raise ValueError("max_waiters must be non-negative")
        if wait_timeout is not None and wait_timeout <= 0:
            raise ValueError("wait_timeout must be positive")
        self._executor = ThreadPoolExecutor(
            max_workers=max_workers,
            thread_name_prefix=thread_name_prefix,
        )
        self._semaphore = asyncio.Semaphore(max_workers)
        self._max_waiters = max_waiters
        self._wait_timeout = wait_timeout
        self._waiting = 0
        self._futures: set[asyncio.Future[Any]] = set()
        self._closed = False
        self._close_task: asyncio.Task[None] | None = None

    @property
    def running(self) -> int:
        return len(self._futures)

    @property
    def waiting(self) -> int:
        return self._waiting

    @property
    def retained_futures(self) -> int:
        return len(self._futures)

    @property
    def closed(self) -> bool:
        return self._closed

    async def run(self, operation: Callable[..., T], *args: object, **kwargs: object) -> T:
        if self._closed:
            raise RuntimeError("bounded call runner is closed")
        if self._semaphore.locked():
            if self._max_waiters is not None and self._waiting >= self._max_waiters:
                raise BoundedCallCapacityExceeded("bounded call queue is full")
            self._waiting += 1
            try:
                try:
                    async with asyncio.timeout(self._wait_timeout):
                        await self._semaphore.acquire()
                except TimeoutError as error:
                    raise BoundedCallCapacityExceeded(
                        "bounded call queue wait expired"
                    ) from error
            finally:
                self._waiting -= 1
        else:
            await self._semaphore.acquire()
        # Shutdown may begin while this call waits for a permit. Acquiring it
        # does not authorize new work after the executor started draining.
        if self._closed:
            self._semaphore.release()
            raise RuntimeError("bounded call runner is closed")
        loop = asyncio.get_running_loop()
        try:
            future = loop.run_in_executor(self._executor, partial(operation, *args, **kwargs))
        except BaseException:
            self._semaphore.release()
            raise
        self._futures.add(future)
        released = False

        def release(_future: asyncio.Future[Any]) -> None:
            nonlocal released
            self._futures.discard(_future)
            if not released:
                released = True
                self._semaphore.release()

        future.add_done_callback(release)
        return await asyncio.shield(future)

    async def close(self) -> None:
        if self._close_task is None:
            self._closed = True
            self._close_task = asyncio.create_task(self._drain())
        cancelled = False
        while not self._close_task.done():
            try:
                await asyncio.shield(self._close_task)
            except asyncio.CancelledError:
                cancelled = True
        try:
            self._close_task.result()
        finally:
            if cancelled:
                raise asyncio.CancelledError

    async def _drain(self) -> None:
        if self._futures:
            await asyncio.gather(*tuple(self._futures), return_exceptions=True)
        # Permit release wakes queued callers, which reject on the closed flag.
        # Let their accounting settle before reporting shutdown completion.
        while self._waiting:
            await asyncio.sleep(0)
        self._executor.shutdown(wait=True, cancel_futures=False)


class BoundedCallCapacityExceeded(RuntimeError):
    """A finite bounded-call wait queue cannot admit another observer."""

    retry_after_seconds = 1


__all__ = ["BoundedCallCapacityExceeded", "BoundedCallRunner"]
