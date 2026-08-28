"""Bounded executor for short synchronous repository calls from async HTTP code."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from typing import Any, TypeVar

T = TypeVar("T")


class BoundedCallRunner:
    def __init__(self, max_workers: int) -> None:
        if max_workers < 1:
            raise ValueError("max_workers must be positive")
        self._executor = ThreadPoolExecutor(
            max_workers=max_workers,
            thread_name_prefix="rqc-inline-db",
        )
        self._semaphore = asyncio.Semaphore(max_workers)
        self._futures: set[asyncio.Future[Any]] = set()
        self._closed = False

    async def run(self, operation: Callable[..., T], *args: object, **kwargs: object) -> T:
        if self._closed:
            raise RuntimeError("bounded call runner is closed")
        await self._semaphore.acquire()
        loop = asyncio.get_running_loop()
        future = loop.run_in_executor(self._executor, partial(operation, *args, **kwargs))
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
        if self._closed:
            return
        self._closed = True
        if self._futures:
            await asyncio.gather(*tuple(self._futures), return_exceptions=True)
        self._executor.shutdown(wait=True, cancel_futures=False)


__all__ = ["BoundedCallRunner"]
