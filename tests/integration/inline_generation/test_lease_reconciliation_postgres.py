"""Fleet cleanup must survive an absent HTTP owner and fence every DB attempt."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.http.bounded_calls import BoundedCallRunner
from relationship_quest_chat.adapters.http.inline_capacity import InlineGenerationCapacity
from relationship_quest_chat.adapters.storage.postgres import schema
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.application.inline_generation import InlineGenerationService
from relationship_quest_chat.domain.turn_output import (
    GenerationExecutionMode,
    GenerationStatus,
    TextSegment,
)
from tests.support.assessment_results import stored_result_for_turn
from tests.support.inline_fakes import start_inline_lease
from tests.support.run_scenarios import created_run, postgres_contract_repository
from tests.support.worker_harness import TurnKeyedPipeline, assessment_worker

pytestmark = pytest.mark.pg


def _expire(engine, *job_ids):
    with engine.begin() as connection:
        connection.execute(
            sa.update(schema.generation_jobs)
            .where(schema.generation_jobs.c.job_id.in_(job_ids))
            .values(lease_expires_at=sa.func.clock_timestamp() - sa.text("interval '1 second'"))
        )


def _credit(repository, job):
    with repository._engine.connect() as connection:
        return dict(
            connection.execute(
                sa.select(schema.assessment_admission_credits).where(
                    schema.assessment_admission_credits.c.run_id == job.run_id,
                    schema.assessment_admission_credits.c.turn_no == job.turn_no,
                )
            )
            .mappings()
            .one()
        )


def _assert_failed(repository, job):
    failed = repository.generation_job_for_message(job.run_id, job.client_message_id)
    assert failed.status is GenerationStatus.FAILED
    assert failed.attempts == job.attempts
    assert failed.last_error_code == "INLINE_LEASE_EXPIRED"
    credit = _credit(repository, job)
    assert credit["state"] == "RELEASED"
    assert credit["release_reason"] == "generation_failed"
    assert credit["generation_attempt"] == job.attempts
    terminal = repository.generation_terminal_event(job.job_id, claim_attempt=job.attempts)
    assert terminal.event_type == "failed"
    assert terminal.payload["attempt"] == job.attempts
    assert [
        event.event_type
        for event in repository.generation_events_after(job.run_id, after_event_id=0)
    ] == ["accepted", "failed"]


@pytest.mark.parametrize("accepted_before_cancel", [False, True])
def test_cancelled_open_recovers_its_late_commit_without_worker(
    pg_clean, accepted_before_cancel
):
    repository = postgres_contract_repository(pg_clean)
    created_run(repository, "cancelled-acceptance", meeting_context="ARRANGED_INTRODUCTION")
    entered = threading.Event()
    release = threading.Event()

    class AcceptanceBarrier:
        def __getattr__(self, name):
            return getattr(repository, name)

        def start_generation_attempt(self, *args, **kwargs):
            if accepted_before_cancel:
                accepted = repository.start_generation_attempt(*args, **kwargs)
            entered.set()
            assert release.wait(5)
            if not accepted_before_cancel:
                accepted = repository.start_generation_attempt(*args, **kwargs)
            return accepted

    async def scenario():
        calls = BoundedCallRunner(2)
        capacity = InlineGenerationCapacity(max_in_flight=1, max_waiters=1, wait_timeout=0.1)
        service = InlineGenerationService(
            AcceptanceBarrier(),
            text=object(),
            calls=calls,
            capacity=capacity,
            lease_seconds=30,
            provider_timeout_seconds=5,
            heartbeat_seconds=1,
        )
        opening = asyncio.create_task(service.open("cancelled-acceptance", "message", "hello"))
        try:
            assert await asyncio.to_thread(entered.wait, 5)
            opening.cancel()
            await asyncio.sleep(0)
            assert capacity.active == 1
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await opening
        finally:
            release.set()
            await service.aclose()
            await calls.close()
            await capacity.close()

    asyncio.run(asyncio.wait_for(scenario(), 10))
    job = repository.generation_job_for_message("cancelled-acceptance", "message")
    assert job.status is GenerationStatus.FAILED
    assert job.last_error_code == "CLIENT_DISCONNECTED"
    assert _credit(repository, job)["state"] == "RELEASED"
    assert pg_clean.pool.checkedout() == 0
    assert [event.event_type for event in repository.generation_events_after(
        job.run_id, after_event_id=0,
    )] == ["accepted", "failed"]


def test_api_process_exit_after_acceptance_needs_no_client_return(pg_clean):
    repository = postgres_contract_repository(pg_clean)
    created_run(repository, "crashed-owner", meeting_context="ARRANGED_INTRODUCTION")
    # A distinct process commits acceptance then exits without service/session cleanup.
    program = """
import os
import sqlalchemy as sa
from relationship_quest_chat.adapters.storage.postgres.repository import (
    PostgresChapterRunRepository,
)
from relationship_quest_chat.domain.turn_output import GenerationExecutionMode
engine = sa.create_engine(os.environ['RQC_CRASH_TEST_URL'])
repository = PostgresChapterRunRepository(engine)
repository.start_generation_attempt('crashed-owner', 'message', 'hello',
    execution_mode=GenerationExecutionMode.INLINE, tts_client_id=None, lease_seconds=30)
os._exit(71)
"""
    child = subprocess.run(
        [sys.executable, "-c", program],
        env={
            **os.environ,
            "RQC_CRASH_TEST_URL": pg_clean.url.render_as_string(hide_password=False),
        },
        capture_output=True,
        timeout=15,
    )
    assert child.returncode == 71
    job = repository.generation_job_for_message("crashed-owner", "message")
    assert job.status is GenerationStatus.GENERATING_TEXT
    assert _credit(repository, job)["state"] == "RESERVED"
    _expire(pg_clean, job.job_id)
    assert assessment_worker(repository, TurnKeyedPipeline()).run_once() == 0
    _assert_failed(repository, job)


def test_reaper_limits_batch_and_commits_each_job_in_a_distinct_transaction(pg_clean):
    repository = postgres_contract_repository(pg_clean)
    jobs = [start_inline_lease(repository, f"batch-{index}", lease_seconds=30)
            for index in range(3)]
    _expire(pg_clean, *(job.job_id for job in jobs))
    transactions = []

    def capture_transaction(connection, cursor, statement, parameters, context, executemany):
        if statement.startswith("UPDATE runtime.generation_jobs"):
            transactions.append(connection.scalar(sa.text("SELECT txid_current()")))

    sa.event.listen(pg_clean, "after_cursor_execute", capture_transaction)
    try:
        assert repository.recover_expired_inline_generation_leases(batch=2) == 2
    finally:
        sa.event.remove(pg_clean, "after_cursor_execute", capture_transaction)
    assert len(transactions) == len(set(transactions)) == 2
    assert (
        sum(
            repository.generation_job_for_message(job.run_id, "message").status
            is GenerationStatus.FAILED
            for job in jobs
        )
        == 2
    )
    assert repository.recover_expired_inline_generation_leases(batch=2) == 1
    assert repository.recover_expired_inline_generation_leases(batch=2) == 0


def test_locked_candidate_does_not_block_another_expired_run(pg_clean):
    repository = postgres_contract_repository(pg_clean)
    locked = start_inline_lease(repository, "locked-candidate", lease_seconds=30)
    free = start_inline_lease(repository, "free-candidate", lease_seconds=30)
    _expire(pg_clean, locked.job_id, free.job_id)
    with ThreadPoolExecutor(max_workers=1) as executor:
        with pg_clean.begin() as connection:
            connection.execute(
                sa.select(schema.generation_jobs)
                .where(schema.generation_jobs.c.job_id == locked.job_id)
                .with_for_update()
            )
            sweep = executor.submit(repository.recover_expired_inline_generation_leases, batch=2)
            assert sweep.result(timeout=2) == 1
            _assert_failed(repository, free)
    assert repository.recover_expired_inline_generation_leases(batch=2) == 1
    _assert_failed(repository, locked)


def test_stale_candidate_cannot_expire_a_new_attempt_even_if_new_lease_expired(pg_clean):
    repository = postgres_contract_repository(pg_clean)
    first = start_inline_lease(repository, "retry-fence", lease_seconds=30)
    _expire(pg_clean, first.job_id)
    assert repository.recover_expired_inline_generation_leases(batch=1) == 1
    second = repository.start_generation_attempt(
        first.run_id,
        "message",
        "hello",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=None,
        lease_seconds=30,
    ).job
    _expire(pg_clean, second.job_id)
    credit = _credit(repository, second)
    assert credit["state"] == "RESERVED" and credit["generation_attempt"] == second.attempts
    assert repository._expire_generation_candidate(first.job_id, first.attempts) is False
    assert repository.generation_job_for_message(first.run_id, "message").status is (
        GenerationStatus.GENERATING_TEXT
    )
    assert _credit(repository, second) == credit
    assert repository.recover_expired_inline_generation_leases(batch=1) == 1
    _assert_failed(repository, second)


def test_renewed_candidate_remains_live_and_concurrent_reapers_emit_one_terminal(pg_clean):
    repository = postgres_contract_repository(pg_clean)
    job = start_inline_lease(repository, "renewed-candidate", lease_seconds=30)
    _expire(pg_clean, job.job_id)
    # Renewal won before the candidate acquired its row lock.
    with pg_clean.begin() as connection:
        connection.execute(
            sa.update(schema.generation_jobs)
            .where(schema.generation_jobs.c.job_id == job.job_id)
            .values(lease_expires_at=sa.func.clock_timestamp() + sa.text("interval '30 seconds'"))
        )
    assert repository._expire_generation_candidate(job.job_id, job.attempts) is False
    _expire(pg_clean, job.job_id)
    barrier = threading.Barrier(2)

    def sweep():
        barrier.wait(timeout=2)
        return repository.recover_expired_inline_generation_leases(batch=1)

    with ThreadPoolExecutor(max_workers=2) as executor:
        first, second = executor.submit(sweep), executor.submit(sweep)
        assert first.result(timeout=3) + second.result(timeout=3) == 1
    _assert_failed(repository, job)


def test_failed_event_error_rolls_back_the_failure_transaction(pg_clean):
    repository = postgres_contract_repository(pg_clean)
    job = start_inline_lease(repository, "rollback-failure", lease_seconds=30)
    _expire(pg_clean, job.job_id)

    def fail_event(connection, cursor, statement, parameters, context, executemany):
        if statement.startswith("INSERT INTO runtime.generation_events"):
            raise RuntimeError("event persistence unavailable")

    sa.event.listen(pg_clean, "before_cursor_execute", fail_event)
    try:
        with pytest.raises(RuntimeError, match="event persistence unavailable"):
            repository.recover_expired_inline_generation_leases(batch=1)
    finally:
        sa.event.remove(pg_clean, "before_cursor_execute", fail_event)
    assert repository.generation_job_for_message(job.run_id, "message").status is (
        GenerationStatus.GENERATING_TEXT
    )
    assert repository.generation_terminal_event(job.job_id, claim_attempt=job.attempts) is None
    assert _credit(repository, job)["state"] == "RESERVED"
    assert repository.recover_expired_inline_generation_leases(batch=1) == 1
    _assert_failed(repository, job)


def test_expired_inline_cleanup_preserves_committed_dialogue_and_raw_assessment(pg_clean):
    repository = postgres_contract_repository(pg_clean)
    job = start_inline_lease(repository, "committed-inline", lease_seconds=30)
    before = repository.load_run(job.run_id)
    after = ChapterRuntime().commit_dialogue(
        before.snapshot, user_message="hello", character_dialogue="durable answer"
    )
    repository.project_generation_text(
        job.job_id,
        before=before.snapshot,
        after=after,
        expected_state_version=before.state_version,
        claim_attempt=job.attempts,
        segments=(TextSegment("segment", "durable answer"),),
    )
    (claim,) = repository.claim_assessment_jobs(batch=1, lease_seconds=30)
    repository.store_claimed_assessment_result(
        job.run_id,
        result=stored_result_for_turn(repository, job.run_id, 1),
        claim_version=claim.claim_version,
    )
    with pg_clean.connect() as connection:
        raw_before = connection.execute(sa.select(schema.assessment_results)).mappings().all()
        assessment_before = connection.execute(sa.select(schema.assessment_jobs)).mappings().all()
    committed = repository.load_run(job.run_id)
    credit = _credit(repository, job)
    assert credit["state"] == "ASSESSMENT"
    _expire(pg_clean, job.job_id)
    assert repository.recover_expired_inline_generation_leases(batch=1) == 1
    assert repository.load_run(job.run_id) == committed
    assert _credit(repository, job) == credit
    with pg_clean.connect() as connection:
        assert (
            connection.execute(sa.select(schema.assessment_results)).mappings().all() == raw_before
        )
        assert (
            connection.execute(sa.select(schema.assessment_jobs)).mappings().all()
            == assessment_before
        )
    assert repository.generation_job_for_message(job.run_id, "message").committed_segments == (
        TextSegment("segment", "durable answer"),
    )
