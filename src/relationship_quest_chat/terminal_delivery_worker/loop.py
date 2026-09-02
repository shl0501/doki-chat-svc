from __future__ import annotations

import asyncio
import logging
import time

from relationship_quest_chat.domain.turn_output import TerminalDeliveryJob
from relationship_quest_chat.operations.events import emit_operational_event
from relationship_quest_chat.ports.terminal_delivery_repository import (
    TerminalDeliveryClient,
    TerminalDeliveryRepository,
)

LOGGER = logging.getLogger(__name__)


class TerminalDeliveryWorker:
    """Claim outbox rows under a lease and push each to api-svc.

    The row is the only state: a crashed worker leaves an expiring lease that the
    next `run_once` recovers, and a duplicate push is harmless because the platform
    api replays by `(userId, clientMessageId, eventId)`.
    """

    def __init__(
        self,
        repository: TerminalDeliveryRepository,
        *,
        client: TerminalDeliveryClient,
        lease_seconds: float = 60,
        max_in_flight: int = 8,
        poll_seconds: float = 0.5,
        max_attempts: int = 8,
        backoff_base_seconds: float = 2.0,
    ) -> None:
        self._repository = repository
        self._client = client
        self._lease = lease_seconds
        self._batch = max_in_flight
        self._poll = poll_seconds
        self._max_attempts = max_attempts
        self._backoff = backoff_base_seconds

    async def run_once(self) -> int:
        recovered = await asyncio.to_thread(
            self._repository.recover_expired_terminal_delivery_leases
        )
        if recovered:
            emit_operational_event(
                LOGGER, "terminal_delivery.lease_recovered", recovered=min(recovered, 1_000_000)
            )
        jobs = await asyncio.to_thread(
            self._repository.claim_terminal_delivery_jobs,
            batch=self._batch,
            lease_seconds=self._lease,
        )
        await asyncio.gather(*(self._process(job) for job in jobs))
        return len(jobs)

    async def run_forever(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            if not await self.run_once():
                try:
                    await asyncio.wait_for(stop.wait(), self._poll)
                except TimeoutError:
                    pass

    async def _process(self, job: TerminalDeliveryJob) -> None:
        started = time.monotonic()
        heartbeat = asyncio.create_task(self._renew_lease(job))
        try:
            await asyncio.to_thread(self._client.deliver, job)
            await asyncio.to_thread(
                self._repository.complete_terminal_delivery,
                job.event_id,
                claim_version=job.claim_version,
            )
            emit_operational_event(
                LOGGER,
                "terminal_delivery.delivered",
                attempt=job.attempts,
                latencyMs=_latency_ms(started),
            )
        except Exception as exc:
            retryable = _terminal_delivery_retryable(exc)
            delay = None
            if retryable and job.attempts < self._max_attempts:
                delay = self._backoff * (2 ** max(0, job.attempts - 1))
            await asyncio.to_thread(
                self._repository.fail_terminal_delivery_job,
                job.event_id,
                claim_version=job.claim_version,
                error_code=(
                    "TERMINAL_DELIVERY_RETRYABLE" if retryable else "TERMINAL_DELIVERY_PERMANENT"
                ),
                retry_delay_seconds=delay,
            )
            if delay is not None:
                emit_operational_event(
                    LOGGER,
                    "terminal_delivery.retry",
                    attempt=job.attempts,
                    latencyMs=_latency_ms(started),
                )
            else:
                emit_operational_event(
                    LOGGER,
                    "terminal_delivery.failed",
                    attempt=job.attempts,
                    latencyMs=_latency_ms(started),
                    failureKind="unknown" if retryable else "permanent",
                )
        finally:
            heartbeat.cancel()
            await asyncio.gather(heartbeat, return_exceptions=True)

    async def _renew_lease(self, job: TerminalDeliveryJob) -> None:
        interval = max(0.01, self._lease / 3)
        while True:
            await asyncio.sleep(interval)
            await asyncio.to_thread(
                self._repository.renew_terminal_delivery_lease,
                job.event_id,
                claim_version=job.claim_version,
                lease_seconds=self._lease,
            )


def _latency_ms(started: float) -> int:
    return max(0, round((time.monotonic() - started) * 1000))


def _terminal_delivery_retryable(error: BaseException) -> bool:
    retryable = getattr(error, "retryable", None)
    if isinstance(retryable, bool):
        return retryable
    status = getattr(error, "status_code", None)
    if isinstance(status, int) and 400 <= status < 500 and status != 429:
        return False
    return not isinstance(error, (ValueError, TypeError))


__all__ = ["TerminalDeliveryWorker"]
