"""Bounded executor for short synchronous repository calls from async HTTP code."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from types import FunctionType, MethodType
from typing import Any, TypeVar

from relationship_quest_chat.application.errors import BoundedCallCapacityExceeded
from relationship_quest_chat.operations.events import (
    BOUNDED_CALL_OPERATIONS,
    emit_operational_event,
)

_LOG = logging.getLogger(__name__)
T = TypeVar("T")



class _RoleSlots:
    """Same-total reserved floors; idle reserved slots may be borrowed, never preempted."""

    def __init__(self, limit, *, reservations, max_waiters, wait_timeout, roles):
        unknown = set(reservations) - set(roles)
        if unknown:
            raise ValueError("unknown bounded-call role reservation")
        reserved = {role: int(reservations.get(role, 0)) for role in roles}
        if any(value < 0 for value in reserved.values()) or sum(reserved.values()) > limit:
            raise ValueError("role reservations must fit the shared runner limit")
        self.limit = limit
        self.max_waiters = max_waiters
        self.wait_timeout = wait_timeout
        self.roles = roles
        self.reservations = reserved
        self.active = 0
        self.waiting = 0
        self._active = {role: 0 for role in roles}
        self._waiting = {role: 0 for role in roles}
        self._condition = asyncio.Condition()

    def snapshot(self):
        return {
            "active": self.active,
            "waiting": self.waiting,
            "limit": self.limit,
            "partitions": {
                role: {
                    "limit": self.reservations[role],
                    "active": self._active[role],
                    "waiting": self._waiting[role],
                }
                for role in self.roles
            },
        }

    def _can_acquire(self, role):
        if self.active >= self.limit:
            return False
        if self._active[role] < self.reservations[role]:
            return True
        held = sum(
            max(0, self.reservations[other] - self._active[other])
            for other in self.roles
            if other != role and self._waiting[other] > 0
        )
        return self.active < self.limit - held

    def _held_waiter_slots(self, role):
        return sum(
            1
            for other in self.roles
            if other != role
            and self.reservations[other] > self._active[other]
            and self._waiting[other] == 0
        )

    def _can_wait(self, role):
        if self.max_waiters is not None and self.waiting >= self.max_waiters:
            return False
        if self._active[role] < self.reservations[role]:
            return True
        if self.max_waiters is None:
            return True
        return self.waiting < self.max_waiters - self._held_waiter_slots(role)

    async def acquire(self, role):
        if role not in self.roles:
            raise ValueError("unknown bounded-call role")
        async with self._condition:
            if not self._can_acquire(role):
                if not self._can_wait(role):
                    raise BoundedCallCapacityExceeded("bounded call queue is full")
                self.waiting += 1
                self._waiting[role] += 1
                self._condition.notify_all()
                try:
                    try:
                        async with asyncio.timeout(self.wait_timeout):
                            while not self._can_acquire(role):
                                await self._condition.wait()
                    except TimeoutError as error:
                        raise BoundedCallCapacityExceeded(
                            "bounded call queue wait expired"
                        ) from error
                finally:
                    self.waiting -= 1
                    self._waiting[role] -= 1
                    self._condition.notify_all()
            self.active += 1
            self._active[role] += 1

    async def release(self, role):
        async with self._condition:
            self.active -= 1
            self._active[role] -= 1
            self._condition.notify_all()


class BoundedCallRunner:
    def __init__(
        self,
        max_workers: int,
        *,
        max_waiters: int | None = None,
        wait_timeout: float | None = None,
        thread_name_prefix: str = "rqc-inline-db",
        reservations: dict[str, int] | None = None,
        roles: tuple[str, ...] | None = None,
        default_role: str | None = None,
        on_acquired: Callable[[], None] | None = None,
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
        self._max_workers = max_workers
        self._semaphore = asyncio.Semaphore(max_workers)
        self._max_waiters = max_waiters
        self._wait_timeout = wait_timeout
        self._waiting = 0
        self._futures: set[asyncio.Future[Any]] = set()
        self._rejection_counts: dict[tuple[str, str], int] = {}
        self._closed = False
        self._close_task: asyncio.Task[None] | None = None
        self._slots: _RoleSlots | None = None
        self._default_role = default_role
        # Called once per call, after the permit is granted and before the
        # executor runs. Diagnostics only; it never sees the operation or args.
        self._on_acquired = on_acquired
        self._release_tasks: set[asyncio.Task[None]] = set()
        if reservations:
            if not roles:
                raise ValueError("role reservations require an explicit role set")
            self._slots = _RoleSlots(
                max_workers,
                reservations=reservations,
                max_waiters=max_waiters,
                wait_timeout=wait_timeout,
                roles=roles,
            )
            if default_role is None or default_role not in roles:
                raise ValueError("default role must belong to the runner role set")

    @property
    def running(self) -> int:
        return len(self._futures)

    @property
    def waiting(self) -> int:
        return self._slots.waiting if self._slots is not None else self._waiting

    @property
    def retained_futures(self) -> int:
        return len(self._futures)

    @property
    def closed(self) -> bool:
        return self._closed

    def _record_rejection(self, operation: Callable[..., Any], reason: str) -> None:
        # Never stringify a callable, its arguments, or a user-controlled name.
        name = operation.__name__ if isinstance(operation, (FunctionType, MethodType)) else "other"
        if name not in BOUNDED_CALL_OPERATIONS:
            name = "other"
        key = (name, reason)
        count = min(self._rejection_counts.get(key, 0) + 1, 1_000_000)
        self._rejection_counts[key] = count
        emit_operational_event(
            _LOG,
            "db.call_rejected",
            operationName=name,
            rejectionReason=reason,
            count=count,
            active=min(self.running, 10_000),
            waiters=min(self.waiting, 10_000),
        )

    def _release_permit(self, role: str | None) -> None:
        if self._slots is None:
            self._semaphore.release()
            return
        if role is None:
            raise RuntimeError("partitioned runner release requires a role")
        task = asyncio.get_running_loop().create_task(self._slots.release(role))
        self._release_tasks.add(task)
        task.add_done_callback(self._release_tasks.discard)

    async def run(
        self,
        operation: Callable[..., T],
        *args: object,
        role: str | None = None,
        **kwargs: object,
    ) -> T:
        if self._closed:
            raise RuntimeError("bounded call runner is closed")
        selected_role = role or self._default_role
        if self._slots is not None:
            if selected_role is None:
                raise ValueError("partitioned runner requires a role")
            try:
                await self._slots.acquire(selected_role)
            except BoundedCallCapacityExceeded as error:
                reason = (
                    "queue_full"
                    if str(error) == "bounded call queue is full"
                    else "wait_timeout"
                )
                self._record_rejection(operation, reason)
                raise
        elif self._semaphore.locked():
            if self._max_waiters is not None and self._waiting >= self._max_waiters:
                self._record_rejection(operation, "queue_full")
                raise BoundedCallCapacityExceeded("bounded call queue is full")
            self._waiting += 1
            try:
                try:
                    async with asyncio.timeout(self._wait_timeout):
                        await self._semaphore.acquire()
                except TimeoutError as error:
                    self._record_rejection(operation, "wait_timeout")
                    raise BoundedCallCapacityExceeded("bounded call queue wait expired") from error
            finally:
                self._waiting -= 1
        else:
            await self._semaphore.acquire()
        # Shutdown may begin while this call waits for a permit. Acquiring it
        # does not authorize new work after the executor started draining.
        if self._closed:
            self._release_permit(selected_role)
            raise RuntimeError("bounded call runner is closed")
        loop = asyncio.get_running_loop()
        try:
            if self._on_acquired is not None:
                # The permit is in hand and the executor has not started yet, so
                # this is exactly where waiting for a runner ends and running
                # begins. Diagnostics must never change the outcome of real work,
                # but anything the hook cannot swallow still has to return the
                # permit, which is why it sits inside this block.
                try:
                    self._on_acquired()
                except Exception:
                    _LOG.exception("bounded call acquisition hook failed")
            future = loop.run_in_executor(self._executor, partial(operation, *args, **kwargs))
        except BaseException:
            self._release_permit(selected_role)
            raise
        self._futures.add(future)
        released = False

        def release(_future: asyncio.Future[Any]) -> None:
            nonlocal released
            self._futures.discard(_future)
            if not released:
                released = True
                self._release_permit(selected_role)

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
        if self._release_tasks:
            await asyncio.gather(*tuple(self._release_tasks), return_exceptions=True)
        # Permit release wakes queued callers, which reject on the closed flag.
        # Let their accounting settle before reporting shutdown completion.
        while self._waiting:
            await asyncio.sleep(0)
        self._executor.shutdown(wait=True, cancel_futures=False)


__all__ = ["BoundedCallCapacityExceeded", "BoundedCallRunner"]
