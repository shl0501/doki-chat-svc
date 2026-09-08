from __future__ import annotations

import threading

from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
from relationship_quest_chat.assessment_worker.loop import WorkerConfig
from relationship_quest_chat.domain.turn_output import GenerationExecutionMode, GenerationStatus
from tests.test_assessment_scheduler import _runs
from tests.test_chat_worker import FakeClock, TurnKeyedPipeline, _worker
from tests.test_split_run_repository_contract import _created


def _inline(repository, run_id, *, lease_seconds=1):
    _created(repository, run_id, user_id=run_id, meeting_context="ARRANGED_INTRODUCTION")
    return repository.start_generation_attempt(
        run_id,
        "message",
        "hello",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=None,
        lease_seconds=lease_seconds,
    ).job


def test_active_assessment_worker_reaps_orphan_inline_without_client_return():
    clock = FakeClock()
    repository = InMemoryChapterRunRepository(clock=clock)
    job = _inline(repository, "orphan-inline")
    clock.advance(2)
    pipeline = TurnKeyedPipeline(assess_error=AssertionError("no assessment should exist"))
    assert _worker(repository, pipeline).run_once() == 0
    failed = repository.generation_job_for_message(job.run_id, "message")
    assert failed.status is GenerationStatus.FAILED
    assert failed.last_error_code == "INLINE_LEASE_EXPIRED"
    terminal = repository.generation_terminal_event(job.job_id, claim_attempt=job.attempts)
    assert terminal.payload["attempt"] == job.attempts
    assert [
        event.event_type
        for event in repository.generation_events_after(job.run_id, after_event_id=0)
    ] == ["accepted", "failed"]
    assert _worker(repository, pipeline).run_once() == 0
    assert repository.generation_terminal_event(job.job_id, claim_attempt=job.attempts) == terminal


def test_inline_fleet_reaper_is_bounded_and_leaves_worker_mode_untouched():
    clock = FakeClock()
    repository = InMemoryChapterRunRepository(clock=clock)
    jobs = [_inline(repository, f"inline-{index}") for index in range(3)]
    _created(repository, "worker-mode", user_id="worker-mode")
    worker = repository.enqueue_generation("worker-mode", "message", "hello")
    repository.claim_generation_jobs(batch=1, lease_seconds=1)
    clock.advance(2)
    assert repository.recover_expired_inline_generation_leases(batch=2) == 2
    assert (
        sum(
            repository.generation_job_for_message(job.run_id, "message").status
            is GenerationStatus.FAILED
            for job in jobs
        )
        == 2
    )
    assert (
        repository.generation_job_for_message(worker.run_id, "message").status
        is GenerationStatus.GENERATING_TEXT
    )
    assert repository.recover_expired_inline_generation_leases(batch=2) == 1
    assert repository.recover_expired_generation_leases(batch=1) == 1


def test_reconciliation_runs_while_all_inference_slots_are_occupied():
    entered = threading.Event()
    release = threading.Event()
    expired = threading.Event()
    clock = FakeClock()

    class Repository(InMemoryChapterRunRepository):
        def recover_expired_inline_generation_leases(self, *args, **kwargs):
            count = super().recover_expired_inline_generation_leases(*args, **kwargs)
            if count:
                expired.set()
            return count

    class Pipeline(TurnKeyedPipeline):
        def assess_turn(self, **kwargs):
            entered.set()
            assert release.wait(5)
            return super().assess_turn(**kwargs)

    repository = Repository(clock=clock)
    pipeline = Pipeline()
    _runs(repository, pipeline, 1)
    _inline(repository, "expires-during-inference", lease_seconds=10)
    worker = _worker(
        repository,
        pipeline,
        config=WorkerConfig(max_in_flight=1, batch_size=1, poll_interval_seconds=0.01),
    )
    stop = threading.Event()
    thread = threading.Thread(target=worker.run_forever, kwargs={"stop": stop})
    thread.start()
    try:
        assert entered.wait(2)
        clock.advance(11)
        assert expired.wait(2), "inline cleanup waited for an inference slot"
    finally:
        stop.set()
        release.set()
        thread.join(5)
    assert not thread.is_alive()
