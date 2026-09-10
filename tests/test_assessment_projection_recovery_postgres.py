from __future__ import annotations

import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from multiprocessing import get_context

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.postgres import schema
from relationship_quest_chat.adapters.storage.postgres.repository import (
    PostgresChapterRunRepository,
)
from relationship_quest_chat.assessment_worker.loop import AssessmentWorker, WorkerConfig
from relationship_quest_chat.assessment_worker.projector import project_assessment_results
from relationship_quest_chat.domain.assessment.models import TurnAssessment
from tests.support.assessment_results import stored_result_for_turn
from tests.support.run_scenarios import enqueue_turns, postgres_contract_repository

pytestmark = pytest.mark.pg


@dataclass(frozen=True)
class _Assessment:
    assessment: TurnAssessment


class _CountedFakePipeline:
    def __init__(self, counter):
        self.counter = counter

    def assess_turn(self, **kwargs):
        with self.counter.get_lock():
            self.counter.value += 1
        return _Assessment(TurnAssessment())


class _LocalFactory:
    user_display_name = None

    def __init__(self, counter):
        self.counter = counter

    def make(self, **kwargs):
        return _CountedFakePipeline(self.counter)


class _StopAfterResultCommit(PostgresChapterRunRepository):
    def pending_assessment_projection_runs(self, *, batch):
        # Make the crash boundary deterministic: this process only runs inference.
        return ()

    def store_claimed_assessment_result(self, *args, **kwargs):
        super().store_claimed_assessment_result(*args, **kwargs)
        os._exit(73)


def _worker_process(database_url, counter, crash):
    engine = sa.create_engine(database_url, pool_pre_ping=True)
    repository = _StopAfterResultCommit(engine) if crash else PostgresChapterRunRepository(engine)
    AssessmentWorker(
        repository=repository,
        pipeline_factory=_LocalFactory(counter),
        config=WorkerConfig(batch_size=1, max_in_flight=1),
    ).run_once()
    engine.dispose()


def _crash_during_projection(database_url, run_id):
    from relationship_quest_chat.assessment_worker.projector import project_assessment_results

    engine = sa.create_engine(database_url, pool_pre_ping=True)

    @sa.event.listens_for(engine, "after_cursor_execute")
    def stop_after_canonical_append(connection, cursor, statement, parameters, context, many):
        if statement.lstrip().upper().startswith("INSERT INTO") and "turn_assessments" in statement:
            os._exit(74)

    PostgresChapterRunRepository(engine).project_assessment_results(
        run_id, projector=project_assessment_results,
    )
    # Fail deterministically if the expected transactional boundary was not reached.
    os._exit(75)


def _run_child(context, target, arguments, expected_exit):
    child = context.Process(target=target, args=arguments)
    child.start()
    try:
        child.join(30)
        assert not child.is_alive(), "assessment child did not reach its transaction boundary"
        assert child.exitcode == expected_exit
    finally:
        if child.is_alive():
            child.terminate()
            child.join(5)


def _assert_raw_commit_without_projection(engine, repository, run_id):
    assert repository.load_run(run_id).snapshot.assessed_through_turn == 0
    assert repository.pending_assessment_count(run_id) == 1
    assert repository.pending_assessment_stats()[:2] == (0, 0)
    with engine.connect() as connection:
        assert connection.scalar(
            sa.select(sa.func.count()).select_from(schema.assessment_results).where(
                schema.assessment_results.c.run_id == run_id,
            )
        ) == 1
        assert connection.scalar(
            sa.select(sa.func.count()).select_from(schema.turn_assessments).where(
                schema.turn_assessments.c.run_id == run_id,
            )
        ) == 0
        row = connection.execute(sa.select(schema.assessment_projection_jobs).where(
            schema.assessment_projection_jobs.c.run_id == run_id,
        )).mappings().one()
        assert row["requested_version"] > row["processed_version"]


@pytest.mark.parametrize("crash_projection", [False, True])
def test_process_restart_projects_committed_results_without_provider_replay(
    pg_clean, crash_projection,
):
    repository = postgres_contract_repository(pg_clean)
    run_id = "run_c2_process_recovery"
    enqueue_turns(repository, run_id, 1, meeting_context="ARRANGED_INTRODUCTION")
    context = get_context("spawn")
    counter = context.Value("i", 0)
    database_url = pg_clean.url.render_as_string(hide_password=False)

    _run_child(context, _worker_process, (database_url, counter, True), 73)
    assert counter.value == 1
    _assert_raw_commit_without_projection(pg_clean, repository, run_id)

    if crash_projection:
        _run_child(context, _crash_during_projection, (database_url, run_id), 74)
        _assert_raw_commit_without_projection(pg_clean, repository, run_id)

    _run_child(context, _worker_process, (database_url, counter, False), 0)
    assert counter.value == 1, "durable result recovery called the provider again"
    snapshot = repository.load_run(run_id).snapshot
    assert snapshot.assessed_through_turn == 1
    assert len(snapshot.assessment_submissions) == 1
    assert repository.pending_assessment_count(run_id) == 0
    assert repository.pending_assessment_projection_runs(batch=1) == ()

    # A further restart cannot append duplicate evidence or advance anything twice.
    _run_child(context, _worker_process, (database_url, counter, False), 0)
    assert counter.value == 1
    assert repository.load_run(run_id).snapshot == snapshot


def test_result_arrival_during_projection_keeps_the_next_version_dirty(pg_clean):
    repository = postgres_contract_repository(pg_clean)
    run_id = "run_c2_concurrent_projection"
    enqueue_turns(repository, run_id, 2)
    jobs = {
        job.turn_no: job
        for job in repository.claim_assessment_jobs(batch=2, lease_seconds=300)
    }
    first, second = (stored_result_for_turn(repository, run_id, turn) for turn in (1, 2))
    repository.store_claimed_assessment_result(
        run_id, result=first, claim_version=jobs[1].claim_version,
    )
    prevalidated = threading.Event()
    allow_write = threading.Event()
    writer_owns_job = threading.Event()
    projecting = threading.Event()
    finish_projection = threading.Event()

    class Writer(PostgresChapterRunRepository):
        def load_run(self, *args, **kwargs):
            value = super().load_run(*args, **kwargs)
            prevalidated.set()
            assert allow_write.wait(10)
            return value

        def _lock_assessment_job(self, *args, **kwargs):
            row = super()._lock_assessment_job(*args, **kwargs)
            writer_owns_job.set()
            return row

    def project_while_writer_arrives(persisted, results):
        projecting.set()
        assert finish_projection.wait(10)
        return project_assessment_results(persisted, results)

    with ThreadPoolExecutor(max_workers=2) as executor:
        storing = executor.submit(
            Writer(pg_clean).store_claimed_assessment_result,
            run_id, result=second, claim_version=jobs[2].claim_version,
        )
        try:
            assert prevalidated.wait(5)
            applying = executor.submit(
                repository.project_assessment_results,
                run_id, projector=project_while_writer_arrives,
            )
            assert projecting.wait(5)
            allow_write.set()
            assert writer_owns_job.wait(5)
            assert not storing.done(), "raw store bypassed the locked projection version"
            # Another projector must skip immediately, not apply the same evidence.
            assert repository.project_assessment_results(
                run_id, projector=project_assessment_results,
            ) is None
        finally:
            allow_write.set()
            finish_projection.set()
        assert applying.result(timeout=5).assessed_through_turn == 1
        assert storing.result(timeout=5) is True

    with pg_clean.connect() as connection:
        row = connection.execute(sa.select(schema.assessment_projection_jobs).where(
            schema.assessment_projection_jobs.c.run_id == run_id,
        )).mappings().one()
        assert (row["requested_version"], row["processed_version"]) == (2, 1)
    assert repository.pending_assessment_projection_runs(batch=1) == (run_id,)
    outcome = repository.project_assessment_results(run_id, projector=project_assessment_results)
    assert outcome.assessed_through_turn == 2
    snapshot = repository.load_run(run_id).snapshot
    assert tuple(item.turn_no for item in snapshot.assessment_submissions) == (1, 2)
    assert tuple(item.turn_no for item in snapshot.evidence_ledger.records) == (1, 2)
    assert repository.pending_assessment_projection_runs(batch=1) == ()


def test_run_list_uses_a_coherent_snapshot_while_projection_commits(pg_clean):
    repository = postgres_contract_repository(pg_clean)
    run_id = "run_c2_list_snapshot"
    enqueue_turns(repository, run_id, 1)
    job, = repository.claim_assessment_jobs(batch=1, lease_seconds=300)
    identity = repository.load_run(run_id)
    repository.store_claimed_assessment_result(
        run_id,
        result=stored_result_for_turn(repository, run_id, 1),
        claim_version=job.claim_version,
    )
    header_read = threading.Event()
    finish_read = threading.Event()

    class Reader(PostgresChapterRunRepository):
        def _persisted(self, connection, header):
            header_read.set()
            assert finish_read.wait(10)
            return super()._persisted(connection, header)

    with ThreadPoolExecutor(max_workers=2) as executor:
        reading = executor.submit(
            Reader(pg_clean).list_runs,
            user_id=identity.user_id,
            character_uid=identity.character_uid,
        )
        try:
            if not header_read.wait(5):
                # Surface an early DB/isolation error instead of hiding it behind
                # the coordination timeout.
                reading.result(timeout=1)
                pytest.fail("run list did not reach snapshot hydration")
            projecting = executor.submit(
                repository.project_assessment_results,
                run_id,
                projector=project_assessment_results,
            )
            assert projecting.result(timeout=5).assessed_through_turn == 1
        finally:
            finish_read.set()
        (listed,) = reading.result(timeout=5)

    # The query began before projection. Its header, aggregate and evidence must
    # all describe that same snapshot, while a new request sees the committed one.
    assert listed.snapshot.assessed_through_turn == 0
    assert listed.snapshot.assessment_submissions == ()
    assert repository.load_run(run_id).snapshot.assessed_through_turn == 1


@pytest.mark.parametrize("fails", [False, True])
def test_projection_retry_delay_uses_post_attempt_database_time(pg_clean, fails):
    repository = postgres_contract_repository(pg_clean)
    run_id = "run_c2_retry_clock"
    enqueue_turns(repository, run_id, 2)
    jobs = repository.claim_assessment_jobs(batch=2, lease_seconds=300)
    second = next(job for job in jobs if job.turn_no == 2)
    repository.store_claimed_assessment_result(
        run_id,
        result=stored_result_for_turn(repository, run_id, 2),
        claim_version=second.claim_version,
    )

    def slow_attempt(persisted, results):
        # Model a slow transaction; transaction-start now() is older than its retry
        # interval by the time the projector decides that it must retry.
        time.sleep(1.1)
        if fails:
            raise RuntimeError("slow projection failure")
        return project_assessment_results(persisted, results)

    if fails:
        with pytest.raises(RuntimeError, match="slow projection failure"):
            repository.project_assessment_results(run_id, projector=slow_attempt)
    else:
        outcome = repository.project_assessment_results(run_id, projector=slow_attempt)
        assert outcome.pending_gap is True
    assert repository.pending_assessment_projection_runs(batch=1) == ()
    with pg_clean.connect() as connection:
        assert (
            connection.scalar(
                sa.select(
                    schema.assessment_projection_jobs.c.next_retry_at > sa.func.clock_timestamp(),
                ).where(schema.assessment_projection_jobs.c.run_id == run_id)
            )
            is True
        )
