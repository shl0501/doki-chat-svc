#!/usr/bin/env python3
"""Deterministic local assessment-worker capacity probe.

This script never constructs a provider adapter. It creates real one-turn runs and
assessment outbox jobs in a fresh ``InMemoryChapterRunRepository``, then drains them
through ``AssessmentWorker.run_forever`` with an event-controlled fake assessor.

The first assessment stays blocked while the other slots finish short calls. Success
requires a later short call to start in a refilled slot before the long call is
released, while observed fake-provider concurrency never exceeds ``K``.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from uuid import UUID

# A direct ``python scripts/...`` invocation must exercise this checkout even when
# the selected virtualenv has another editable checkout installed.
_ROOT = Path(__file__).resolve().parents[1]
_SOURCE_ROOT = str(_ROOT / "src")
if _SOURCE_ROOT not in sys.path:
    sys.path.insert(0, _SOURCE_ROOT)

from relationship_quest_chat.adapters.http.service import (  # noqa: E402
    RunStore,
    default_content_repository,
)
from relationship_quest_chat.adapters.storage.in_memory import (  # noqa: E402
    InMemoryChapterRunRepository,
)
from relationship_quest_chat.assessment_worker.loop import (  # noqa: E402
    AssessmentWorker,
    WorkerConfig,
)
from relationship_quest_chat.domain.assessment.models import TurnAssessment  # noqa: E402
from relationship_quest_chat.domain.relationship.rules import (  # noqa: E402
    RelationshipRuleSet,
)

_LONG_MESSAGE = "capacity probe long assessment"
_SHORT_MESSAGE_PREFIX = "capacity probe short assessment"
_CHARACTER_UID = UUID("c6fca6ba-406f-4ec2-a3dd-9677f7215dfe")
_CHAPTER_UID = UUID("74d2ca6b-83b0-4cc4-94c2-5d61e0962166")


@dataclass(frozen=True, slots=True)
class _GeneratedDialogue:
    dialogue: str


@dataclass(frozen=True, slots=True)
class _GeneratedAssessment:
    assessment: TurnAssessment


@dataclass(frozen=True, slots=True)
class Distribution:
    p50_ms: float
    p95_ms: float
    max_ms: float


@dataclass(frozen=True, slots=True)
class CapacityReport:
    provider_mode: str
    real_provider_calls: int
    repository: str
    workload: str
    jobs: int
    distinct_runs: int
    max_in_flight: int
    batch_size: int
    completed_jobs: int
    elapsed_ms: float
    throughput_jobs_per_second: float
    completion_latency: Distribution
    provider_timing: Distribution
    persistence_timing: Distribution
    observed_provider_in_flight_peak: int
    provider_bound_respected: bool
    short_calls_started_before_long_release: int
    refill_observed_while_long_active: bool
    claim_calls: int
    largest_claim: int

    @property
    def passed(self) -> bool:
        return (
            self.real_provider_calls == 0
            and self.completed_jobs == self.jobs
            and self.distinct_runs == self.jobs
            and self.provider_bound_respected
            and self.refill_observed_while_long_active
        )


class _TimedRepository(InMemoryChapterRunRepository):
    def __init__(self, *, expected_jobs: int) -> None:
        super().__init__()
        self.expected_jobs = expected_jobs
        self.started_at: float | None = None
        self.completed = threading.Event()
        self._measure_lock = threading.Lock()
        self._completion_offsets_ms: list[float] = []
        self._persistence_ms: list[float] = []
        self._claim_sizes: list[int] = []

    def begin_measurement(self) -> None:
        self.started_at = time.perf_counter()

    def claim_assessment_jobs(self, *, batch: int, lease_seconds: float):
        jobs = super().claim_assessment_jobs(batch=batch, lease_seconds=lease_seconds)
        with self._measure_lock:
            self._claim_sizes.append(len(jobs))
        return jobs

    def store_claimed_assessment_result(self, run_id, *, result, claim_version):
        persistence_started = time.perf_counter()
        stored = super().store_claimed_assessment_result(
            run_id, result=result, claim_version=claim_version,
        )
        if stored:
            with self._measure_lock:
                self._persistence_ms.append((time.perf_counter() - persistence_started) * 1000)
        return stored

    def project_assessment_results(self, *args, **kwargs):
        outcome = super().project_assessment_results(*args, **kwargs)
        if outcome is None or not outcome.projected_turns:
            return outcome
        if self.started_at is None:
            raise RuntimeError("capacity measurement was not started")
        with self._measure_lock:
            self._completion_offsets_ms.extend(
                [(time.perf_counter() - self.started_at) * 1000] * outcome.projected_turns
            )
            if len(self._completion_offsets_ms) == self.expected_jobs:
                self.completed.set()
        return outcome

    def measurements(self) -> tuple[tuple[float, ...], tuple[float, ...], tuple[int, ...]]:
        with self._measure_lock:
            return (
                tuple(self._completion_offsets_ms),
                tuple(self._persistence_ms),
                tuple(self._claim_sizes),
            )


class _ProviderSchedule:
    def __init__(self, *, max_in_flight: int, wait_timeout_seconds: float) -> None:
        self.max_in_flight = max_in_flight
        self.wait_timeout_seconds = wait_timeout_seconds
        self.capacity_reached = threading.Event()
        self.refill_observed = threading.Event()
        self.release_long = threading.Event()
        self._lock = threading.Lock()
        self._active = 0
        self._peak = 0
        self._short_started = 0
        self._long_active = False
        self._provider_ms: list[float] = []

    def assess(self, message: str) -> TurnAssessment:
        started = time.perf_counter()
        is_long = message == _LONG_MESSAGE
        with self._lock:
            self._active += 1
            self._peak = max(self._peak, self._active)
            if is_long:
                self._long_active = True
            else:
                self._short_started += 1
                # K-1 short calls fit beside the blocked long call. The Kth short call
                # can begin only after one of those slots has been refilled.
                if self._short_started >= self.max_in_flight and self._long_active:
                    self.refill_observed.set()
            if self._active >= self.max_in_flight:
                self.capacity_reached.set()
            short_ordinal = self._short_started

        try:
            if is_long:
                if not self.release_long.wait(self.wait_timeout_seconds * 2):
                    raise TimeoutError("controller did not release the long fake-provider call")
            elif short_ordinal < self.max_in_flight:
                # Hold the initial short calls only until the worker has filled K slots.
                # Event coordination avoids assuming any scheduler or machine speed.
                if not self.capacity_reached.wait(self.wait_timeout_seconds):
                    raise TimeoutError("worker did not fill the configured provider slots")
            return TurnAssessment()
        finally:
            finished = time.perf_counter()
            with self._lock:
                self._active -= 1
                if is_long:
                    self._long_active = False
                self._provider_ms.append((finished - started) * 1000)

    def snapshot(self) -> tuple[int, int, bool, tuple[float, ...]]:
        with self._lock:
            return self._peak, self._short_started, self._long_active, tuple(self._provider_ms)


class _LocalPipeline:
    def __init__(self, schedule: _ProviderSchedule) -> None:
        self._schedule = schedule
        self.relationship_rules = RelationshipRuleSet.bootstrap()

    def generate_dialogue(self, *, persona, prompt_input, **kwargs) -> _GeneratedDialogue:
        return _GeneratedDialogue("그 이야기, 조금 더 들려주세요.")

    def assess_turn(self, *, persona, prompt_input, **kwargs) -> _GeneratedAssessment:
        return _GeneratedAssessment(self._schedule.assess(prompt_input.current_user_message))


class _LocalPipelineFactory:
    """PipelineFactory-shaped assembly with no SDK, credentials, or provider adapter."""

    user_display_name = "capacity-probe-user"

    def __init__(self, pipeline: _LocalPipeline) -> None:
        self._pipeline = pipeline

    def make(self, *, content, background: str | None = None) -> _LocalPipeline:
        assessment = content.chapter.prompt_bundle.assessment
        if assessment is None:
            raise ValueError("capacity probe requires a chapter with assessment enabled")
        self._pipeline.relationship_rules = RelationshipRuleSet.for_version(
            assessment.relationship_rule_set_version
        )
        return self._pipeline


def _distribution(values: tuple[float, ...]) -> Distribution:
    if not values:
        return Distribution(p50_ms=0.0, p95_ms=0.0, max_ms=0.0)
    ordered = sorted(values)

    def percentile(fraction: float) -> float:
        index = max(0, math.ceil(len(ordered) * fraction) - 1)
        return round(ordered[index], 3)

    return Distribution(
        p50_ms=percentile(0.50),
        p95_ms=percentile(0.95),
        max_ms=round(ordered[-1], 3),
    )


def run_probe(
    *,
    jobs: int = 100,
    max_in_flight: int = 8,
    batch_size: int | None = None,
    timeout_seconds: float = 8.0,
) -> CapacityReport:
    if jobs <= max_in_flight:
        raise ValueError("jobs must exceed max_in_flight to prove slot refill")
    if max_in_flight < 2:
        raise ValueError("max_in_flight must be at least 2 for the long/short scenario")
    resolved_batch_size = max_in_flight if batch_size is None else batch_size
    if resolved_batch_size <= 0:
        raise ValueError("batch_size must be positive")

    repository = _TimedRepository(expected_jobs=jobs)
    schedule = _ProviderSchedule(
        max_in_flight=max_in_flight,
        wait_timeout_seconds=timeout_seconds,
    )
    pipeline_factory = _LocalPipelineFactory(_LocalPipeline(schedule))
    store = RunStore(
        repository=repository,
        content_repository=default_content_repository(),
        pipeline_factory=pipeline_factory,
    )
    run_ids: list[str] = []
    for index in range(jobs):
        run_id = f"assessment-capacity-{index:04d}"
        user_id = f"assessment-capacity-user-{index:04d}"
        message = (
            _LONG_MESSAGE
            if index == 0
            else f"{_SHORT_MESSAGE_PREFIX} {index:04d}"
        )
        store.create(
            run_id=run_id,
            user_id=user_id,
            character_uid=_CHARACTER_UID,
            chapter_uid=_CHAPTER_UID,
        )
        store.send_message(run_id, message, user_id=user_id)
        run_ids.append(run_id)

    worker = AssessmentWorker(
        repository=repository,
        pipeline_factory=pipeline_factory,  # type: ignore[arg-type]
        config=WorkerConfig(
            poll_interval_seconds=0.001,
            batch_size=resolved_batch_size,
            max_in_flight=max_in_flight,
            lease_seconds=max(5.0, timeout_seconds * 3),
        ),
    )
    stop = threading.Event()
    worker_thread = threading.Thread(
        target=worker.run_forever,
        kwargs={"stop": stop},
        name="assessment-capacity-worker",
    )
    repository.begin_measurement()
    started = repository.started_at
    assert started is not None
    worker_thread.start()
    try:
        refill_observed = schedule.refill_observed.wait(timeout_seconds)
        _, short_before_release, long_active, _ = schedule.snapshot()
        refill_while_long_active = refill_observed and long_active
        schedule.release_long.set()
        if not repository.completed.wait(timeout_seconds):
            pending, failed, _ = repository.pending_assessment_stats()
            raise TimeoutError(
                "capacity probe did not drain: "
                f"pending={pending}, failed={failed}, refill={refill_while_long_active}"
            )
    finally:
        schedule.release_long.set()
        stop.set()
        worker_thread.join(timeout_seconds)
    if worker_thread.is_alive():
        raise TimeoutError("assessment worker did not stop after the local probe")

    elapsed = time.perf_counter() - started
    completion_ms, persistence_ms, claims = repository.measurements()
    peak, _, _, provider_ms = schedule.snapshot()
    completed_jobs = len(completion_ms)
    report = CapacityReport(
        provider_mode="LOCAL_FAKE_EVENT_CONTROLLED",
        real_provider_calls=0,
        repository="InMemoryChapterRunRepository",
        workload="one blocked first assessment plus short remaining assessments",
        jobs=jobs,
        distinct_runs=len(set(run_ids)),
        max_in_flight=max_in_flight,
        batch_size=resolved_batch_size,
        completed_jobs=completed_jobs,
        elapsed_ms=round(elapsed * 1000, 3),
        throughput_jobs_per_second=round(completed_jobs / elapsed, 3),
        completion_latency=_distribution(completion_ms),
        provider_timing=_distribution(provider_ms),
        persistence_timing=_distribution(persistence_ms),
        observed_provider_in_flight_peak=peak,
        provider_bound_respected=peak <= max_in_flight,
        short_calls_started_before_long_release=short_before_release,
        refill_observed_while_long_active=refill_while_long_active,
        claim_calls=len(claims),
        largest_claim=max(claims, default=0),
    )
    return report


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs", type=int, default=100)
    parser.add_argument("--max-in-flight", type=int, default=8)
    parser.add_argument("--batch-size", type=int)
    parser.add_argument("--timeout-seconds", type=float, default=8.0)
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    report = run_probe(
        jobs=args.jobs,
        max_in_flight=args.max_in_flight,
        batch_size=args.batch_size,
        timeout_seconds=args.timeout_seconds,
    )
    payload: dict[str, Any] = asdict(report)
    payload["passed"] = report.passed
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
