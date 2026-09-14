from __future__ import annotations

import threading

import pytest

from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
from relationship_quest_chat.application.errors import AssessmentBarrierTimeout
from relationship_quest_chat.assessment_worker.loop import WorkerConfig
from tests.support.clock import FakeClock
from tests.support.worker_harness import (
    WORKER_TURNS,
    TurnKeyedPipeline,
    assessment_store,
    assessment_worker,
    open_run,
    open_runs,
)


class _FailedProjectionRepository(InMemoryChapterRunRepository):
    broken = True

    def project_assessment_results(self, run_id, *, projector, **kwargs):
        def apply(persisted, results):
            if self.broken:
                raise RuntimeError("injected projection failure")
            return projector(persisted, results)

        return super().project_assessment_results(run_id, projector=apply, **kwargs)


def test_projection_failure_is_recovered_without_another_assessor_call():
    clock = FakeClock()
    repository = _FailedProjectionRepository(clock=clock)
    pipeline = TurnKeyedPipeline()
    run_id, = open_runs(repository, pipeline, 1)
    assert assessment_worker(repository, pipeline).run_once() == 1
    assert repository.load_run(run_id).snapshot.assessed_through_turn == 0
    assert repository.pending_assessment_stats()[:2] == (0, 0)
    assert repository.pending_assessment_count(run_id) == 1
    assert len(pipeline.assess_calls) == 1

    repository.broken = False
    clock.advance(2)
    # A fresh worker with an empty inference queue must find durable projection work.
    assert assessment_worker(repository, pipeline).run_once() == 0
    assert repository.load_run(run_id).snapshot.assessed_through_turn == 1
    assert repository.pending_assessment_count(run_id) == 0
    assert len(pipeline.assess_calls) == 1


def test_already_abandoned_run_does_not_start_an_assessor_call():
    repository = InMemoryChapterRunRepository()
    pipeline = TurnKeyedPipeline()
    store = assessment_store(repository, pipeline)
    run_id = open_run(store)
    store.send_message(run_id, WORKER_TURNS[0][0])
    store.abandon(run_id)
    assert assessment_worker(repository, pipeline).run_once() == 0
    assert pipeline.assess_calls == []
    assert repository.pending_assessment_projection_runs(batch=1) == ()
    assert repository.pending_assessment_stats()[0] == 0


def test_projection_uses_one_separate_slot_and_does_not_hold_inference_slots():
    projection_entered = threading.Event()
    fifth_inferred = threading.Event()
    release = threading.Event()
    lock = threading.Lock()
    active_projection = peak_projection = 0

    class Repository(InMemoryChapterRunRepository):
        def project_assessment_results(self, *args, **kwargs):
            nonlocal active_projection, peak_projection
            with lock:
                active_projection += 1
                peak_projection = max(peak_projection, active_projection)
            projection_entered.set()
            try:
                assert release.wait(5)
                return super().project_assessment_results(*args, **kwargs)
            finally:
                with lock:
                    active_projection -= 1

    class Pipeline(TurnKeyedPipeline):
        def assess_turn(self, **kwargs):
            value = super().assess_turn(**kwargs)
            if len(self.assess_calls) == 5:
                fifth_inferred.set()
            return value

    repository = Repository()
    pipeline = Pipeline()
    open_runs(repository, pipeline, 5)
    worker = assessment_worker(
        repository, pipeline,
        config=WorkerConfig(max_in_flight=2, batch_size=2, poll_interval_seconds=0.01),
    )
    stop = threading.Event()
    thread = threading.Thread(target=worker.run_forever, kwargs={"stop": stop})
    thread.start()
    try:
        assert projection_entered.wait(2), "worker never started a separate projector"
        assert fifth_inferred.wait(2), "projection occupied inference slots"
        assert peak_projection == 1
    finally:
        stop.set()
        release.set()
        thread.join(5)
    assert not thread.is_alive()
    assert active_projection == 0


def test_result_commit_response_loss_does_not_repeat_the_provider():
    class Repository(InMemoryChapterRunRepository):
        lost_response = False

        def store_claimed_assessment_result(self, *args, **kwargs):
            result = super().store_claimed_assessment_result(*args, **kwargs)
            if not self.lost_response:
                self.lost_response = True
                raise OSError("injected lost response after successful commit")
            return result

    repository = Repository()
    pipeline = TurnKeyedPipeline()
    run_id, = open_runs(repository, pipeline, 1)
    worker = assessment_worker(repository, pipeline)
    assert worker.run_once() == 1
    assert repository.lost_response, "worker did not use the durable result boundary"
    assert worker.run_once() == 0
    assert repository.load_run(run_id).snapshot.assessed_through_turn == 1
    assert len(pipeline.assess_calls) == 1


def test_finalize_waits_for_projection_even_when_inference_is_done():
    clock = FakeClock()
    repository = _FailedProjectionRepository(clock=clock)
    pipeline = TurnKeyedPipeline()
    store = assessment_store(repository, pipeline, final_barrier_timeout_seconds=0.01)
    run_id = open_run(store)
    store.send_message(run_id, WORKER_TURNS[0][0])
    assert assessment_worker(repository, pipeline).run_once() == 1
    assert repository.pending_assessment_stats()[:2] == (0, 0)

    with pytest.raises(AssessmentBarrierTimeout):
        store.finalize(run_id, client_action_id="c2-finalize")
    assert repository.load_run(run_id).snapshot.settlement is None

    repository.broken = False
    clock.advance(2)
    assert assessment_worker(repository, pipeline).run_once() == 0
    result = store.finalize(run_id, client_action_id="c2-finalize")
    assert result["chapter"]["status"] == "COMPLETED"
    assert len(pipeline.assess_calls) == 1


def test_ready_projection_batches_drain_without_waiting_for_the_idle_poll():
    stop = threading.Event()
    complete = threading.Event()

    class Repository(_FailedProjectionRepository):
        projected = 0

        def project_assessment_results(self, *args, **kwargs):
            outcome = super().project_assessment_results(*args, **kwargs)
            if outcome is not None:
                self.projected += outcome.projected_turns
                if self.projected == 5:
                    stop.set()
                    complete.set()
            return outcome

    clock = FakeClock()
    repository = Repository(clock=clock)
    pipeline = TurnKeyedPipeline()
    open_runs(repository, pipeline, 5)
    worker = assessment_worker(repository, pipeline, config=WorkerConfig(batch_size=5))
    assert worker.run_once() == 5
    assert repository.projected == 0
    repository.broken = False
    clock.advance(2)
    worker = assessment_worker(
        repository,
        pipeline,
        config=WorkerConfig(batch_size=1, poll_interval_seconds=10),
    )
    thread = threading.Thread(target=worker.run_forever, kwargs={"stop": stop})
    thread.start()
    try:
        assert complete.wait(2), "ready projection work waited for the 10 second idle poll"
    finally:
        stop.set()
        thread.join(12)
    assert not thread.is_alive()
    assert len(pipeline.assess_calls) == 5
