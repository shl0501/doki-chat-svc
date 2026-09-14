from __future__ import annotations

import pytest

from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
from relationship_quest_chat.assessment_worker import loop
from relationship_quest_chat.ports.author import AuthorClientError, ProviderUnconfigured
from tests.support.clock import FakeClock
from tests.support.worker_harness import (
    WORKER_TURNS,
    TurnKeyedPipeline,
    assessment_store,
    assessment_worker,
    open_run,
)


def error(kind, retryable, retry_after=None):
    exc = AuthorClientError("sanitized provider failure")
    exc.failure_kind = kind
    exc.retryable = retryable
    exc.retry_after_seconds = retry_after
    return exc


@pytest.mark.parametrize(
    "exc",
    [
        error("authentication", False),
        error("invalid_request", False),
        ProviderUnconfigured("unset"),
    ],
)
def test_permanent_provider_failure_does_not_replay(exc):
    clock = FakeClock()
    repository = InMemoryChapterRunRepository(clock=clock)
    pipeline = TurnKeyedPipeline(assess_error=exc)
    store = assessment_store(repository, pipeline)
    run_id = open_run(store)
    store.send_message(run_id, WORKER_TURNS[0][0])
    worker = assessment_worker(repository, pipeline)
    assert worker.run_once() == 1
    clock.advance(100)
    assert worker.run_once() == 0
    assert repository.pending_assessment_stats()[:2] == (0, 1)
    assert len(pipeline.assess_calls) == 1


def test_retry_after_is_respected_and_retry_can_succeed():
    clock = FakeClock()
    repository = InMemoryChapterRunRepository(clock=clock)
    pipeline = TurnKeyedPipeline(assess_error=error("rate_limit", True, 25))
    store = assessment_store(repository, pipeline)
    run_id = open_run(store)
    store.send_message(run_id, WORKER_TURNS[0][0])
    worker = assessment_worker(repository, pipeline)
    assert worker.run_once() == 1
    pipeline._assess_error = None
    clock.advance(24)
    assert worker.run_once() == 0
    clock.advance(1)
    assert worker.run_once() == 1
    assert repository.load_run(run_id).snapshot.assessed_through_turn == 1


def test_elapsed_budget_prevents_provider_call_after_worker_restart():
    clock = FakeClock()
    repository = InMemoryChapterRunRepository(clock=clock)
    pipeline = TurnKeyedPipeline(assess_error=TimeoutError())
    store = assessment_store(repository, pipeline)
    run_id = open_run(store)
    store.send_message(run_id, WORKER_TURNS[0][0])
    config = loop.WorkerConfig(max_attempts=20, retry_budget_seconds=10)
    assert assessment_worker(repository, pipeline, config=config).run_once() == 1
    clock.advance(11)
    assert assessment_worker(repository, pipeline, config=config).run_once() == 1
    assert len(pipeline.assess_calls) == 1
    assert repository.pending_assessment_stats()[:2] == (0, 1)


def test_policy_bounds_backoff_but_does_not_shorten_retry_after():
    from relationship_quest_chat.assessment_worker.failure_policy import AssessmentRetryPolicy

    policy = AssessmentRetryPolicy(max_attempts=99, max_delay_seconds=30, budget_seconds=100)
    for exc in [TimeoutError(), OSError(), error("server", True)]:
        decision = policy.decide(exc, attempts=12, elapsed_seconds=0, jitter=1)
        assert decision.retry_delay_seconds == 30
    assert (
        policy.decide(
            error("rate_limit", True, 80), attempts=1, elapsed_seconds=0, jitter=0
        ).retry_delay_seconds
        == 80
    )
    assert (
        policy.decide(
            error("rate_limit", True, 101), attempts=1, elapsed_seconds=0
        ).retry_delay_seconds
        is None
    )
    assert (
        policy.decide(error("server", True), attempts=1, elapsed_seconds=99.9).retry_delay_seconds
        is None
    )


def test_storage_failure_never_automatically_repeats_provider():
    class Repository(InMemoryChapterRunRepository):
        def store_claimed_assessment_result(self, *args, **kwargs):
            raise OSError("database write unavailable")

    clock = FakeClock()
    repository = Repository(clock=clock)
    pipeline = TurnKeyedPipeline()
    store = assessment_store(repository, pipeline)
    run_id = open_run(store)
    store.send_message(run_id, WORKER_TURNS[0][0])
    worker = assessment_worker(repository, pipeline)
    assert worker.run_once() == 1
    clock.advance(10)
    assert worker.run_once() == 0
    assert len(pipeline.assess_calls) == 1
    assert repository.pending_assessment_stats()[:2] == (0, 1)


def test_worker_fences_changed_input_before_provider_call():
    clock = FakeClock()
    repository = InMemoryChapterRunRepository(clock=clock)
    pipeline = TurnKeyedPipeline()
    store = assessment_store(repository, pipeline)
    run_id = open_run(store)
    store.send_message(run_id, WORKER_TURNS[0][0])
    (job,) = repository.claim_assessment_jobs(batch=1, lease_seconds=300)
    repository.pin_claimed_assessment_input(
        run_id, 1, claim_version=job.claim_version, input_fingerprint="b" * 64
    )
    assessment_worker(repository, pipeline)._process(job)
    assert pipeline.assess_calls == []
    assert repository.pending_assessment_stats()[:2] == (0, 1)


def test_budget_expiring_during_input_persistence_prevents_provider(monkeypatch):
    clock = FakeClock()

    class Repository(InMemoryChapterRunRepository):
        def pin_claimed_assessment_input(self, *args, **kwargs):
            super().pin_claimed_assessment_input(*args, **kwargs)
            clock.advance(11)

    repository = Repository(clock=clock)
    pipeline = TurnKeyedPipeline()
    store = assessment_store(repository, pipeline)
    run_id = open_run(store)
    store.send_message(run_id, WORKER_TURNS[0][0])
    (job,) = repository.claim_assessment_jobs(batch=1, lease_seconds=300)
    monkeypatch.setattr(loop.time, "monotonic", clock)
    worker = assessment_worker(repository, pipeline,
                               config=loop.WorkerConfig(retry_budget_seconds=10))
    worker._process(job)
    assert pipeline.assess_calls == []
    assert repository.pending_assessment_stats()[:2] == (0, 1)
