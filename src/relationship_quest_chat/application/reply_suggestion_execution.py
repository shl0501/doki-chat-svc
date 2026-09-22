"""Bounded, process-owned suggestions; observers never own provider cancellation."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import TypeVar

T = TypeVar("T")
type SuggestionKey = tuple[str, int]


class SuggestionCapacityExceeded(RuntimeError):
    pass


class SuggestionCleanupPending(RuntimeError):
    """Shutdown must not close dependencies while provider cleanup is unconfirmed."""


class ReplySuggestionExecution:
    def __init__(self, *, max_executions: int = 4, max_observers: int = 8):
        if min(max_executions, max_observers) < 1:
            raise ValueError("suggestion capacities must be positive")
        self._limit = max_executions
        self._observer_limit = max_observers
        self._observers = 0
        self._tasks: dict[SuggestionKey, asyncio.Task] = {}
        self._cleanup: dict[SuggestionKey, asyncio.Task] = {}
        self._closed = False
        self._uncertain: set[SuggestionKey] = set()

    @property
    def pending(self) -> int:
        return len(set(self._tasks) | set(self._cleanup) | self._uncertain)

    def start(self, key: SuggestionKey, work: Callable[[], Awaitable]) -> asyncio.Task | None:
        if self._closed:
            return None
        if key in self._tasks:
            return self._tasks[key]
        if key in self._cleanup or key in self._uncertain or self.pending >= self._limit:
            return None
        task = asyncio.create_task(work(), name="reply-suggestions")
        self._tasks[key] = task
        task.add_done_callback(lambda done: self._finished(self._tasks, key, done))
        return task

    @staticmethod
    def _finished(collection, key, task):
        if collection.get(key) is task:
            collection.pop(key, None)
        if not task.cancelled():
            task.exception()  # Observe failures even when prefetch has no HTTP observer.

    async def observe(self, task: asyncio.Task, *, timeout: float = 1.2) -> bool:
        if self._observers >= self._observer_limit:
            raise SuggestionCapacityExceeded("suggestion observer capacity exceeded")
        self._observers += 1
        try:
            done, _ = await asyncio.wait({task}, timeout=timeout)
            if done:
                task.result()
            return bool(done)
        finally:
            self._observers -= 1

    async def provider(
        self,
        key: SuggestionKey,
        call: Callable[[], Awaitable[T]],
        *,
        timeout: float = 2.5,
    ) -> T:
        task = asyncio.create_task(call(), name="reply-suggestions-provider")
        try:
            done, _ = await asyncio.wait({task}, timeout=max(0, timeout))
            if done:
                return task.result()
            raise TimeoutError("suggestion provider result deadline exceeded")
        except BaseException as error:
            if getattr(error, "provider_cleanup_incomplete", False):
                self._uncertain.add(key)
            if not task.done():
                task.cancel()
                self._cleanup[key] = task
                task.add_done_callback(lambda done: self._provider_finished(key, done))
            raise

    def _provider_finished(self, key, task):
        self._finished(self._cleanup, key, task)
        if not task.cancelled() and getattr(task.exception(), "provider_cleanup_incomplete", False):
            self._uncertain.add(key)

    async def aclose(self) -> None:
        self._closed = True
        tasks = set(self._tasks.values()) | set(self._cleanup.values())
        if not tasks:
            if self._uncertain:
                raise SuggestionCleanupPending("SDK cleanup unconfirmed; restart process")
            return
        _, pending = await asyncio.wait(tasks, timeout=3.0)
        cleanup = set(self._cleanup.values())
        for task in pending - cleanup:
            task.cancel()
        if pending:
            _, pending = await asyncio.wait(pending, timeout=0.1)
        # Cancellation of an execution may have registered a provider cleanup task.
        pending |= {task for task in self._cleanup.values() if not task.done()}
        if pending or self._uncertain:
            raise SuggestionCleanupPending("suggestion cleanup incomplete; restart process")
