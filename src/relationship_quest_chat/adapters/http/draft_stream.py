"""API-local fan-out for ephemeral draft events."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol

from relationship_quest_chat.domain.draft_stream import (
    DraftDelta,
    DraftEvent,
    DraftReset,
    DraftResetReason,
)
from relationship_quest_chat.operations.events import emit_operational_event

LOGGER = logging.getLogger("relationship_quest_chat.adapters.http.draft_stream")


class DraftStreamUnavailable(RuntimeError):
    """Raised when the API-local draft listener is not ready."""

    def __init__(self) -> None:
        super().__init__("draft stream is unavailable")


class DraftEventListener(Protocol):
    async def run(
        self,
        on_event: Callable[[DraftEvent], Awaitable[None]],
        on_availability: Callable[[bool], None],
        stop: asyncio.Event,
    ) -> None: ...


@dataclass(frozen=True, slots=True)
class DraftStreamGap:
    discarded_draft_id: str | None
    reason_code: DraftResetReason = DraftResetReason.STREAM_GAP


def _draft_id(event: DraftEvent) -> str:
    if isinstance(event, DraftDelta):
        return event.draft_id
    if isinstance(event, DraftReset):
        return event.discarded_draft_id
    raise TypeError("event must be a draft event")


class DraftSubscription:
    def __init__(
        self,
        hub: DraftSubscriberHub,
        run_id: str,
        *,
        queue_size: int,
    ) -> None:
        self.run_id = run_id
        self._hub = hub
        self._queue: asyncio.Queue[DraftEvent | DraftStreamGap] = asyncio.Queue(
            maxsize=queue_size
        )
        self._last_draft_id: str | None = None
        self._gapped = False
        self._closed = False

    async def get(self) -> DraftEvent | DraftStreamGap:
        return await self._queue.get()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._hub._remove(self)

    def _publish(self, event: DraftEvent) -> None:
        if self._closed or self._gapped:
            return
        self._last_draft_id = _draft_id(event)
        try:
            self._queue.put_nowait(event)
        except asyncio.QueueFull:
            self._switch_to_gap(overflow=True)

    def _switch_to_gap(self, *, overflow: bool) -> None:
        if self._closed or self._gapped:
            return
        self._gapped = True
        while True:
            try:
                self._queue.get_nowait()
            except asyncio.QueueEmpty:
                break
        self._queue.put_nowait(DraftStreamGap(self._last_draft_id))
        emit_operational_event(
            LOGGER,
            "generation.draft.stream_gap",
            role="api",
            runId=self.run_id,
            reasonCode="QUEUE_OVERFLOW" if overflow else "LISTENER_DISCONNECTED",
        )


class DraftSubscriberHub:
    def __init__(
        self,
        listener: DraftEventListener | None,
        *,
        queue_size: int = 128,
    ) -> None:
        if queue_size < 1:
            raise ValueError("queue_size must be positive")
        self._listener = listener
        self._queue_size = queue_size
        self._subscriptions: dict[str, set[DraftSubscription]] = {}
        self._stop = asyncio.Event()
        self._listener_task: asyncio.Task[None] | None = None
        self._started = False
        self._stopped = False
        self._ready = False

    @property
    def ready(self) -> bool:
        return self._ready

    async def start(self) -> None:
        if self._started:
            return
        self._started = True
        if self._listener is not None:
            self._listener_task = asyncio.create_task(
                self._run_listener(),
                name="relationship-quest-chat-draft-listener",
            )
            await asyncio.sleep(0)

    async def _run_listener(self) -> None:
        assert self._listener is not None
        await self._listener.run(self._dispatch, self._on_availability, self._stop)

    async def stop(self) -> None:
        if self._stopped:
            return
        self._stopped = True
        self._stop.set()
        task = self._listener_task
        try:
            if task is not None:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
        finally:
            self._on_availability(False)

    def subscribe(self, run_id: str) -> DraftSubscription:
        if not self._ready:
            raise DraftStreamUnavailable()
        subscription = DraftSubscription(self, run_id, queue_size=self._queue_size)
        self._subscriptions.setdefault(run_id, set()).add(subscription)
        return subscription

    async def _dispatch(self, event: DraftEvent) -> None:
        for subscription in tuple(self._subscriptions.get(event.run_id, ())):
            subscription._publish(event)

    def _on_availability(self, available: bool) -> None:
        if available:
            self._ready = True
            return
        if not self._ready:
            return
        self._ready = False
        for subscriptions in tuple(self._subscriptions.values()):
            for subscription in tuple(subscriptions):
                subscription._switch_to_gap(overflow=False)

    def _remove(self, subscription: DraftSubscription) -> None:
        subscriptions = self._subscriptions.get(subscription.run_id)
        if subscriptions is None:
            return
        subscriptions.discard(subscription)
        if not subscriptions:
            del self._subscriptions[subscription.run_id]


__all__ = [
    "DraftEventListener",
    "DraftStreamGap",
    "DraftStreamUnavailable",
    "DraftSubscriberHub",
    "DraftSubscription",
]
