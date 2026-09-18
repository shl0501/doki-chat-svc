from __future__ import annotations

import asyncio
import json
import logging
import threading
import time

import pytest

from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
from relationship_quest_chat.assessment_worker.loop import WorkerConfig
from tests.support.content import ACTIVE_CH1_UID, ACTIVE_CHARACTER_UID
from tests.support.worker_harness import (
    WORKER_TURNS,
    TurnKeyedPipeline,
    assessment_store,
    assessment_worker,
    open_runs,
)


def test_forever_refills_a_finished_slot_before_the_slow_job_finishes():
    """A single slow provider must not stop fresh jobs using the other slot."""
    first_started = threading.Event()
    fifth_started = threading.Event()
    release = threading.Event()
    lock = threading.Lock()
    calls = 0

    class Pipeline(TurnKeyedPipeline):
        def assess_turn(self, **kwargs):
            nonlocal calls
            with lock:
                calls += 1
                ordinal = calls
            if ordinal == 1:
                first_started.set()
                assert release.wait(3)
            if ordinal == 5:
                fifth_started.set()
            return super().assess_turn(**kwargs)

    repository = InMemoryChapterRunRepository()
    pipeline = Pipeline()
    open_runs(repository, pipeline, 5)
    worker = assessment_worker(
        repository,
        pipeline,
        config=WorkerConfig(max_in_flight=2, batch_size=2, poll_interval_seconds=0.01),
    )
    stop = threading.Event()
    thread = threading.Thread(target=worker.run_forever, kwargs={"stop": stop})
    thread.start()
    try:
        assert first_started.wait(1)
        assert fifth_started.wait(1), "finished slot waited for the slow batch member"
    finally:
        stop.set()
        release.set()
        thread.join(3)
    assert not thread.is_alive()
    assert repository.pending_assessment_stats()[:2] == (0, 0)


def test_same_run_can_infer_out_of_order_but_projects_in_turn_order():
    first_started = threading.Event()
    second_started = threading.Event()
    release = threading.Event()

    class Pipeline(TurnKeyedPipeline):
        def assess_turn(self, *, prompt_input, **kwargs):
            if prompt_input.current_user_message == WORKER_TURNS[0][0]:
                first_started.set()
                assert release.wait(3)
            else:
                second_started.set()
            return super().assess_turn(prompt_input=prompt_input, **kwargs)

    repository = InMemoryChapterRunRepository()
    pipeline = Pipeline()
    store = assessment_store(repository, pipeline)
    run = store.create(character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH1_UID)["runId"]
    for message, _ in WORKER_TURNS[:2]:
        store.send_message(run, message)
    worker = assessment_worker(repository, pipeline, config=WorkerConfig(max_in_flight=2))
    thread = threading.Thread(target=worker.run_once)
    thread.start()
    try:
        assert first_started.wait(1)
        assert second_started.wait(1), "independent assessment was serialized behind turn 1"
    finally:
        release.set()
        thread.join(3)
    assert not thread.is_alive()
    persisted = repository.load_run(run)
    assert persisted.snapshot.assessed_through_turn == 2
    assert {item.turn_no for item in persisted.snapshot.assessment_submissions} == {1, 2}


def test_claim_never_exceeds_vacant_execution_slots():
    class Repository(InMemoryChapterRunRepository):
        batches: list[int]

        def __init__(self):
            super().__init__()
            self.batches = []

        def claim_assessment_jobs(self, *, batch, lease_seconds):
            self.batches.append(batch)
            return super().claim_assessment_jobs(batch=batch, lease_seconds=lease_seconds)

    repository = Repository()
    pipeline = TurnKeyedPipeline()
    open_runs(repository, pipeline, 4)
    worker = assessment_worker(
        repository, pipeline, config=WorkerConfig(max_in_flight=2, batch_size=4))
    assert worker.run_once() == 4
    assert max(repository.batches) <= 2, "claimed jobs waited in a local queue with a live lease"
    assert repository.pending_assessment_stats()[:2] == (0, 0)


def test_blocked_provider_renews_lease_past_its_original_expiry():
    entered = threading.Event()
    release = threading.Event()

    class Pipeline(TurnKeyedPipeline):
        def assess_turn(self, **kwargs):
            entered.set()
            assert release.wait(3)
            return super().assess_turn(**kwargs)

    repository = InMemoryChapterRunRepository()
    pipeline = Pipeline()
    runs = open_runs(repository, pipeline, 1)
    worker = assessment_worker(repository, pipeline, config=WorkerConfig(lease_seconds=0.09))
    thread = threading.Thread(target=worker.run_once)
    thread.start()
    try:
        assert entered.wait(1)
        time.sleep(0.18)
        assert repository.recover_expired_leases() == 0, "live provider claim was reclaimed"
    finally:
        release.set()
        thread.join(3)
    assert not thread.is_alive()
    assert repository.load_run(runs[0]).snapshot.assessed_through_turn == 1


def test_worker_reports_job_age_provider_and_persistence_separately(caplog):
    caplog.set_level(logging.INFO)
    repository = InMemoryChapterRunRepository()
    pipeline = TurnKeyedPipeline()
    open_runs(repository, pipeline, 1)
    assert assessment_worker(repository, pipeline).run_once() == 1
    events = []
    for record in caplog.records:
        try:
            events.append(json.loads(record.getMessage()))
        except json.JSONDecodeError:
            pass
    started = next(event for event in events if event["event"] == "assessment.started")
    completed = next(event for event in events if event["event"] == "assessment.completed")
    assert started["jobAgeMs"] >= 0
    assert completed["turnNo"] == 1
    assert completed["loadLatencyMs"] >= 0
    assert completed["persistLatencyMs"] >= 0
    projected = next(event for event in events if event["event"] == "assessment.projected")
    assert projected["projectionLagTurns"] == 0
    assert projected["count"] == 1
    assert any(event["event"] == "provider.completed" for event in events)


def test_cancelling_the_waiter_keeps_the_live_provider_owned_until_it_finishes():
    entered = threading.Event()
    release = threading.Event()

    class Pipeline(TurnKeyedPipeline):
        def assess_turn(self, **kwargs):
            entered.set()
            assert release.wait(3)
            return super().assess_turn(**kwargs)

    repository = InMemoryChapterRunRepository()
    pipeline = Pipeline()
    runs = open_runs(repository, pipeline, 1)
    worker = assessment_worker(repository, pipeline, config=WorkerConfig(lease_seconds=0.09))

    async def scenario():
        task = asyncio.create_task(worker._run_once())
        try:
            assert await asyncio.to_thread(entered.wait, 1)
            task.cancel()
            await asyncio.sleep(0.06)
            task.cancel()  # repeated cancellation cannot abandon the blocking thread
            await asyncio.sleep(0.12)
            assert not task.done()
            assert repository.recover_expired_leases() == 0
        finally:
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await task

    asyncio.run(scenario())
    assert repository.load_run(runs[0]).snapshot.assessed_through_turn == 1


@pytest.mark.parametrize("renewal_error", [False, True])
def test_lost_renewal_discards_late_provider_result_and_allows_durable_recovery(renewal_error):
    entered = threading.Event()
    release = threading.Event()
    lost = threading.Event()

    class Repository(InMemoryChapterRunRepository):
        def renew_assessment_lease(self, *args, **kwargs):
            lost.set()
            if renewal_error:
                raise ConnectionError("lease database unavailable")
            return False

    class Pipeline(TurnKeyedPipeline):
        def assess_turn(self, **kwargs):
            entered.set()
            assert release.wait(3)
            return super().assess_turn(**kwargs)

    repository = Repository()
    pipeline = Pipeline()
    runs = open_runs(repository, pipeline, 1)
    worker = assessment_worker(repository, pipeline, config=WorkerConfig(lease_seconds=0.09))
    thread = threading.Thread(target=worker.run_once)
    thread.start()
    try:
        assert entered.wait(1)
        assert lost.wait(1)
        time.sleep(0.11)
        assert thread.is_alive(), "ownership loss must not release a live SDK thread"
    finally:
        release.set()
        thread.join(3)
    assert not thread.is_alive()
    assert repository.load_run(runs[0]).snapshot.assessed_through_turn == 0
    assert repository.recover_expired_leases() == 1
    assert assessment_worker(repository, pipeline).run_once() == 1
    assert repository.load_run(runs[0]).snapshot.assessed_through_turn == 1


@pytest.mark.parametrize(
    "field,value",
    [
        ("max_in_flight", 0),
        ("batch_size", 0),
        ("max_attempts", 0),
        ("lease_seconds", 0),
        ("lease_seconds", float("inf")),
        ("poll_interval_seconds", float("nan")),
    ],
)
def test_scheduler_rejects_non_progressing_or_unbounded_configuration(field, value):
    with pytest.raises(ValueError, match=field):
        WorkerConfig(**{field: value})


def test_parallel_same_run_results_do_not_compete_for_local_projection():
    # 이 테스트가 보는 것은 같은 run의 결과가 로컬 투영을 두고 겹치지 않는다는 것뿐이라
    # 챕터를 PASS까지 끌 필요가 없다. 배리어 인원과 워커 손잡이를 한 수로 묶어 둔다.
    parallel_turns = 4
    inference = threading.Barrier(parallel_turns)
    first_write = threading.Event()
    competing_write = threading.Event()
    release = threading.Event()
    state_lock = threading.Lock()
    writes = 0

    class Repository(InMemoryChapterRunRepository):
        def project_assessment_results(self, *args, **kwargs):
            nonlocal writes
            with state_lock:
                writes += 1
                ordinal = writes
            if ordinal == 1:
                first_write.set()
                assert release.wait(3)
            elif not release.is_set():
                competing_write.set()
            return super().project_assessment_results(*args, **kwargs)

    class Pipeline(TurnKeyedPipeline):
        def assess_turn(self, **kwargs):
            inference.wait(timeout=3)
            return super().assess_turn(**kwargs)

    repository = Repository()
    pipeline = Pipeline()
    store = assessment_store(repository, pipeline)
    run = store.create(character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH1_UID)["runId"]
    for message, _ in WORKER_TURNS[:parallel_turns]:
        store.send_message(run, message)
    worker = assessment_worker(
        repository,
        pipeline,
        config=WorkerConfig(batch_size=parallel_turns, max_in_flight=parallel_turns),
    )
    thread = threading.Thread(target=worker.run_once)
    thread.start()
    try:
        assert first_write.wait(2)
        assert not competing_write.wait(0.1), "multiple local projectors ran at the same time"
    finally:
        release.set()
        thread.join(3)
    assert not thread.is_alive()
    assert len(pipeline.assess_calls) == parallel_turns
    assert repository.pending_assessment_stats()[:2] == (0, 0)
    assert repository.load_run(run).snapshot.assessed_through_turn == parallel_turns
