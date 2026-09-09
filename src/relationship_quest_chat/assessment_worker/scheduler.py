"""Bounded execution and renewable ownership for blocking assessment calls.

There is no leased local backlog: each claimed job owns an execution slot until
its blocking call and lease task have both ended. Cancelling the supervisor only
stops admission; it cannot cancel an SDK thread. The process supervisor supplies
the hard shutdown deadline (Compose currently allows 90 seconds before SIGKILL).
"""

from __future__ import annotations

import asyncio
import functools
import logging
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING

from relationship_quest_chat.operations.events import emit_operational_event
from relationship_quest_chat.ports.chapter_run_repository import AssessmentJob

if TYPE_CHECKING:
    from relationship_quest_chat.assessment_worker.loop import WorkerConfig
    from relationship_quest_chat.ports.chapter_run_repository import ChapterRunRepository

LOGGER = logging.getLogger("relationship_quest_chat.assessment_worker")


class AssessmentScheduler:
    def __init__(
        self,
        *,
        repository: ChapterRunRepository,
        config: WorkerConfig,
        process: Callable[[AssessmentJob, threading.Event], None],
        heartbeat: Callable[[int], None],
        backlog: Callable[[], None],
        stats_interval: float,
        project: Callable[[], int] | None = None,
        reconcile: Callable[[], int] | None = None,
    ) -> None:
        self._repository = repository
        self._config = config
        self._process = process
        self._heartbeat = heartbeat
        self._backlog = backlog
        self._stats_interval = stats_interval
        self._project = project
        self._reconcile = reconcile

    async def run(self, *, stop: threading.Event, limit: int | None) -> int:
        serving = asyncio.create_task(self._serve(stop=stop, limit=limit))
        try:
            return await asyncio.shield(serving)
        except asyncio.CancelledError:
            stop.set()
            # Repeated cancellation must not release a slot or abandon live renewal.
            while not serving.done():
                try:
                    await asyncio.shield(serving)
                except asyncio.CancelledError:
                    continue
                except Exception:
                    break
            if not serving.cancelled():
                serving.exception()  # consume a possible error after draining
            raise

    async def _serve(self, *, stop: threading.Event, limit: int | None) -> int:
        loop = asyncio.get_running_loop()
        active: set[asyncio.Task[None]] = set()
        total = 0
        first_error: BaseException | None = None
        next_poll = next_recovery = next_stats = 0.0
        stats: asyncio.Future[None] | None = None
        projection: asyncio.Future[int] | None = None
        next_projection = 0.0
        reconciliation: asyncio.Future[int] | None = None
        next_reconciliation = 0.0
        # Claim/stat queries cannot occupy the renewal executor. Provider threads
        # cannot occupy either control executor, even during a long SDK request.
        with (
            ThreadPoolExecutor(
                max_workers=self._config.max_in_flight, thread_name_prefix="assessment-call"
            ) as calls,
            ThreadPoolExecutor(
                max_workers=self._config.max_in_flight, thread_name_prefix="assessment-lease"
            ) as leases,
            ThreadPoolExecutor(max_workers=1, thread_name_prefix="assessment-control") as control,
            ThreadPoolExecutor(max_workers=1, thread_name_prefix="assessment-project") as projects,
        ):
            try:
                while active or (not stop.is_set() and (limit is None or total < limit)):
                    done = {task for task in active if task.done()}
                    active -= done
                    for task in done:
                        error = task.exception()
                        if error is not None:
                            if limit is None:
                                LOGGER.error("assessment execution failed", exc_info=error)
                            elif first_error is None:
                                first_error = error
                    if done:
                        next_poll = 0.0
                        next_projection = 0.0
                    now = time.monotonic()
                    self._heartbeat(len(active))
                    if projection is not None and projection.done():
                        if projection.exception() is not None:
                            LOGGER.error(
                                "assessment projection sweep failed",
                                exc_info=projection.exception(),
                            )
                        elif projection.result():
                            # Drain ready batches at DB speed. The poll interval
                            # applies to idle work, not every four completed runs.
                            next_projection = 0.0
                        projection = None
                    # Projection has a separate, single slot. Never queue batches
                    # while a prior one is running, or borrow inference/lease slots.
                    if (
                        self._project is not None
                        and now >= next_projection
                        and projection is None
                    ):
                        projection = loop.run_in_executor(projects, self._project)
                        next_projection = now + self._config.poll_interval_seconds
                    if limit is None and now >= next_stats and (stats is None or stats.done()):
                        if stats is not None and stats.exception() is not None:
                            LOGGER.error(
                                "assessment backlog query failed", exc_info=stats.exception()
                            )
                        stats = loop.run_in_executor(control, self._backlog)
                        next_stats = now + self._stats_interval

                    if reconciliation is not None and reconciliation.done():
                        if reconciliation.exception() is not None:
                            LOGGER.error(
                                "inline lease reconciliation failed",
                                exc_info=reconciliation.exception(),
                            )
                        reconciliation = None
                    # Inline acceptance can outlive an HTTP cancellation/process.
                    # Reconcile even with no assessment jobs or zero inference
                    # vacancies. Only one bounded control task may be queued.
                    if (
                        self._reconcile is not None
                        and not stop.is_set()
                        and reconciliation is None
                        and now >= next_reconciliation
                    ):
                        reconciliation = loop.run_in_executor(control, self._reconcile)
                        next_reconciliation = now + self._config.poll_interval_seconds

                    vacancy = self._config.max_in_flight - len(active)
                    remaining = self._config.batch_size if limit is None else limit - total
                    can_claim = not stop.is_set() and vacancy > 0 and remaining > 0
                    if can_claim and now >= next_poll:
                        try:
                            if now >= next_recovery:
                                recovered = await loop.run_in_executor(
                                    control, self._repository.recover_expired_leases
                                )
                                next_recovery = (
                                    time.monotonic() + self._config.poll_interval_seconds
                                )
                                if recovered:
                                    emit_operational_event(
                                        LOGGER,
                                        "assessment.lease_recovered",
                                        role="assessment",
                                        count=recovered,
                                    )
                            # A stop observed after sweep must prevent a new claim.
                            if stop.is_set():
                                continue
                            jobs = await loop.run_in_executor(
                                control,
                                functools.partial(
                                    self._repository.claim_assessment_jobs,
                                    batch=min(vacancy, remaining, self._config.batch_size),
                                    lease_seconds=self._config.lease_seconds,
                                ),
                            )
                        except Exception:
                            if limit is not None:
                                raise
                            LOGGER.exception(
                                "assessment sweep failed; retrying after poll interval"
                            )
                            jobs = ()
                        next_poll = time.monotonic() + self._config.poll_interval_seconds
                        if jobs:
                            total += len(jobs)
                            emit_operational_event(
                                LOGGER,
                                "assessment.claimed",
                                role="assessment",
                                count=len(jobs),
                            )
                            for job in jobs:
                                active.add(asyncio.create_task(self._execute(job, calls, leases)))
                            # A small claim batch must not leave other free slots idle.
                            next_poll = 0.0
                            continue
                        if limit is not None and not active:
                            break
                    if not active and (stop.is_set() or (limit is not None and total >= limit)):
                        break
                    timeout = min(self._config.poll_interval_seconds, self._stats_interval)
                    waiters = set(active)
                    if projection is not None:
                        waiters.add(projection)
                    if waiters:
                        await asyncio.wait(
                            waiters, timeout=timeout, return_when=asyncio.FIRST_COMPLETED
                        )
                    else:
                        await asyncio.sleep(timeout)
            finally:
                # Executor shutdown alone would stop renewal too early. Drain the
                # async owners while the event loop and all control resources live.
                if active:
                    await asyncio.gather(*active, return_exceptions=True)
                if stats is not None:
                    await asyncio.gather(stats, return_exceptions=True)
                if projection is not None:
                    await asyncio.gather(projection, return_exceptions=True)
                if reconciliation is not None:
                    await asyncio.gather(reconciliation, return_exceptions=True)
                # A finite run may have completed its last raw store after the
                # periodic sweep. Also recovers an empty inference queue on restart.
                if self._project is not None:
                    await loop.run_in_executor(projects, self._project)
                self._heartbeat(0)
        if first_error is not None:
            raise first_error
        return total

    async def _execute(
        self, job: AssessmentJob, calls: ThreadPoolExecutor, leases: ThreadPoolExecutor
    ) -> None:
        loop = asyncio.get_running_loop()
        lost = threading.Event()
        finished = asyncio.Event()
        renewal = asyncio.create_task(self._renew(job, lost, finished, leases))
        try:
            await loop.run_in_executor(calls, self._process, job, lost)
        finally:
            finished.set()
            await renewal

    async def _renew(
        self,
        job: AssessmentJob,
        lost: threading.Event,
        finished: asyncio.Event,
        leases: ThreadPoolExecutor,
    ) -> None:
        loop = asyncio.get_running_loop()
        while True:
            try:
                await asyncio.wait_for(finished.wait(), timeout=self._config.lease_seconds / 3)
                return
            except TimeoutError:
                pass
            try:
                renewed = await loop.run_in_executor(
                    leases,
                    functools.partial(
                        self._repository.renew_assessment_lease,
                        job.run_id,
                        job.turn_no,
                        claim_version=job.claim_version,
                        lease_seconds=self._config.lease_seconds,
                    ),
                )
            except Exception:
                # Unknown ownership is treated as lost. DB fences still decide
                # whether an already-running transaction is allowed to commit.
                LOGGER.exception("assessment lease renewal failed")
                renewed = False
            if not renewed:
                lost.set()
                return
