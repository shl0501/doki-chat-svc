from __future__ import annotations

import asyncio
import logging
import random
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from relationship_quest_chat.domain.turn_output import (
    TerminalDeliveryJob,
    TerminalDeliveryQueueSnapshot,
)
from relationship_quest_chat.operations.events import emit_operational_event
from relationship_quest_chat.ports.terminal_delivery_repository import (
    TerminalDeliveryClient,
    TerminalDeliveryOutcome,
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
        max_backoff_seconds: float = 60.0,
        jitter: Callable[[float, float], float] = random.uniform,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        monotonic_clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._repository = repository
        self._client = client
        self._lease = lease_seconds
        self._batch = max_in_flight
        self._poll = poll_seconds
        _ = max_attempts  # Retained temporarily for caller compatibility; policy ignores it.
        self._base_backoff_seconds = backoff_base_seconds
        self._max_backoff_seconds = max_backoff_seconds
        self._jitter = jitter
        self._now = now
        self._monotonic = monotonic_clock
        self._last_queue_snapshot_at: float | None = None
        self._queue_snapshot_timeout = max(0.01, min(1.0, lease_seconds / 3))
        self._queue_snapshot_tasks: set[asyncio.Task[None]] = set()
        self._queue_snapshot_query: asyncio.Task[TerminalDeliveryQueueSnapshot] | None = None

    async def run_once(self) -> int:
        recovered = await asyncio.to_thread(
            self._repository.recover_expired_terminal_delivery_leases
        )
        if recovered:
            _emit_operational_event_best_effort(
                LOGGER,
                "turn_result_delivery.lease_recovered",
                recovered=min(recovered, 1_000_000),
            )
        jobs = await asyncio.to_thread(
            self._repository.claim_terminal_delivery_jobs,
            batch=self._batch,
            lease_seconds=self._lease,
        )
        processing = tuple(asyncio.create_task(self._process(job)) for job in jobs)
        self._start_queue_snapshot_if_due()
        if processing:
            await asyncio.gather(*processing)
        return len(jobs)

    async def run_forever(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            if not await self.run_once():
                try:
                    await asyncio.wait_for(stop.wait(), self._poll)
                except TimeoutError:
                    pass

    async def _process(self, job: TerminalDeliveryJob) -> None:
        started = self._monotonic()
        heartbeat = asyncio.create_task(self._renew_lease(job))
        try:
            outcome = await asyncio.to_thread(self._client.deliver, job)
            resolution = _outcome_value(outcome)
            await asyncio.to_thread(
                self._repository.complete_terminal_delivery,
                job.event_id,
                claim_version=job.claim_version,
            )
        except Exception as exc:
            error_code = getattr(exc, "code", "UNEXPECTED_ERROR")
            status_class = _status_class(exc)
            last_http_status = _http_status(exc)
            delay = min(
                self._base_backoff_seconds
                * (2 ** min(max(0, job.attempts - 1), 16))
                * self._jitter(0.8, 1.2),
                self._max_backoff_seconds,
            )

            async def retry() -> None:
                await asyncio.to_thread(
                    self._repository.retry_terminal_delivery_job,
                    job.event_id,
                    claim_version=job.claim_version,
                    error_code=error_code,
                    retry_delay_seconds=delay,
                    last_http_status=last_http_status,
                )
                _emit_operational_event_best_effort(
                    LOGGER,
                    "turn_result_delivery.retry",
                    attempt=_event_attempt(job.attempts),
                    latencyMs=self._latency_ms(started),
                    statusClass=status_class,
                    resolution="retry",
                )

            async def dead_letter() -> None:
                await asyncio.to_thread(
                    self._repository.dead_letter_terminal_delivery_job,
                    job.event_id,
                    claim_version=job.claim_version,
                    error_code=error_code,
                    last_http_status=last_http_status,
                )
                _emit_operational_event_best_effort(
                    LOGGER,
                    "turn_result_delivery.dead_letter",
                    attempt=_event_attempt(job.attempts),
                    latencyMs=self._latency_ms(started),
                    statusClass=status_class,
                    resolution="dead_letter",
                )

            if error_code == "UNKNOWN_TURN":
                now = self._now()
                age = now - _terminal_job_created_at(job, fallback=now)
                if age < timedelta(minutes=5):
                    await retry()
                else:
                    await dead_letter()
            elif _terminal_delivery_retryable(exc):
                await retry()
            else:
                await dead_letter()
        else:
            _emit_operational_event_best_effort(
                LOGGER,
                "turn_result_delivery.delivered",
                attempt=_event_attempt(job.attempts),
                latencyMs=self._latency_ms(started),
                statusClass="2xx",
                resolution=resolution,
            )
        finally:
            heartbeat.cancel()
            await asyncio.gather(heartbeat, return_exceptions=True)

    def _start_queue_snapshot_if_due(self) -> None:
        if self._queue_snapshot_query is not None:
            return
        if not self._queue_snapshot_due():
            return
        query = asyncio.create_task(
            asyncio.to_thread(self._repository.terminal_delivery_queue_snapshot)
        )
        self._queue_snapshot_query = query
        query.add_done_callback(self._finish_queue_snapshot_query)
        task = asyncio.create_task(self._emit_queue_snapshot(query))
        self._queue_snapshot_tasks.add(task)
        task.add_done_callback(self._queue_snapshot_tasks.discard)

    def _finish_queue_snapshot_query(
        self, task: asyncio.Task[TerminalDeliveryQueueSnapshot]
    ) -> None:
        if self._queue_snapshot_query is task:
            self._queue_snapshot_query = None
        if not task.cancelled():
            task.exception()  # Retrieve a late failure after the bounded emitter stopped waiting.

    def _queue_snapshot_due(self) -> bool:
        current = self._monotonic()
        if (
            self._last_queue_snapshot_at is not None
            and current - self._last_queue_snapshot_at < 30
        ):
            return False
        self._last_queue_snapshot_at = current
        return True

    async def _emit_queue_snapshot(
        self, query: asyncio.Task[TerminalDeliveryQueueSnapshot]
    ) -> None:
        try:
            done, _ = await asyncio.wait(
                (query,), timeout=self._queue_snapshot_timeout
            )
            if not done:
                return
            snapshot = query.result()
            fields: dict[str, object] = {
                "pending": min(snapshot.pending_count, 1_000_000),
                "readyLanes": min(snapshot.ready_lane_count, 10_000),
                "activeLanes": min(snapshot.active_lane_count, 10_000),
            }
            if snapshot.oldest_unresolved_age_seconds is not None:
                fields["oldestPendingSeconds"] = min(
                    snapshot.oldest_unresolved_age_seconds, 31_536_000
                )
            if snapshot.oldest_blocked_lane_age_seconds is not None:
                fields["oldestBlockedLaneSeconds"] = min(
                    snapshot.oldest_blocked_lane_age_seconds, 31_536_000
                )
            emit_operational_event(LOGGER, "turn_result_delivery.queue", **fields)
        except Exception:
            pass

    def _latency_ms(self, started: float) -> int:
        return min(max(0, round((self._monotonic() - started) * 1000)), 86_400_000)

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


def _outcome_value(outcome: TerminalDeliveryOutcome | str) -> str:
    value = outcome.value if isinstance(outcome, TerminalDeliveryOutcome) else outcome
    if value not in {"applied", "obsolete"}:
        raise ValueError("invalid terminal delivery outcome")
    return value


def _event_attempt(attempts: int) -> int:
    return min(max(attempts, 0), 1_000_000)


def _emit_operational_event_best_effort(
    logger: logging.Logger,
    event: str,
    **fields: object,
) -> None:
    try:
        emit_operational_event(logger, event, **fields)
    except Exception:
        pass


def _terminal_job_created_at(job: TerminalDeliveryJob, *, fallback: datetime) -> datetime:
    value = job.created_at
    if isinstance(value, datetime):
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return datetime.fromtimestamp(value, tz=UTC)
    return fallback


def _status_class(error: BaseException) -> str:
    status = _http_status(error)
    if status is not None:
        return f"{status // 100}xx"
    return "5xx"


def _http_status(error: BaseException) -> int | None:
    status = getattr(error, "status_code", None)
    if isinstance(status, int) and not isinstance(status, bool) and 100 <= status <= 599:
        return status
    return None


def _terminal_delivery_retryable(error: BaseException) -> bool:
    retryable = getattr(error, "retryable", None)
    if isinstance(retryable, bool):
        return retryable
    status = getattr(error, "status_code", None)
    if isinstance(status, int) and 400 <= status < 500 and status != 429:
        return False
    return not isinstance(error, (ValueError, TypeError))


__all__ = ["TerminalDeliveryWorker"]
