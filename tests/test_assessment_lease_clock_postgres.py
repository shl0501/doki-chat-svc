from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.postgres import schema
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.domain.relationship.models import RelationshipAxis
from relationship_quest_chat.ports.chapter_run_repository import StaleAssessmentClaim
from tests.test_split_run_repository_contract import (
    _assessment,
    _enqueue_turns,
    postgres_contract_repository,
)

pytestmark = pytest.mark.pg


@pytest.mark.parametrize("operation", ["renew", "record", "fail", "record_aggregate"])
def test_assessment_lease_fence_uses_job_lock_acquisition_time(pg_clean, operation):
    repository = postgres_contract_repository(pg_clean)
    _enqueue_turns(repository, "run_renew_lock_wait", 1)
    (job,) = repository.claim_assessment_jobs(batch=1, lease_seconds=30)
    before = repository.load_run(job.run_id).snapshot
    after = ChapterRuntime().submit_assessment(
        before,
        turn_no=1,
        assessment=_assessment(RelationshipAxis.FAMILIARITY, "SHARED_INTEREST"),
    )

    def mutate():
        if operation == "renew":
            return repository.renew_assessment_lease(
                job.run_id,
                job.turn_no,
                claim_version=job.claim_version,
                lease_seconds=30,
            )
        if operation == "fail":
            return repository.fail_assessment_job(
                job.run_id,
                job.turn_no,
                claim_version=job.claim_version,
                retry_delay_seconds=None,
            )
        return repository.record_claimed_assessment(
            job.run_id,
            turn_no=job.turn_no,
            claim_version=job.claim_version,
            before=before,
            after=after,
        )

    with ThreadPoolExecutor(max_workers=1) as executor:
        with pg_clean.begin() as locker:
            # Set a short lease, then hold only a row lock in the next transaction.
            locker.execute(
                sa.update(schema.assessment_jobs).values(
                    lease_expires_at=sa.func.clock_timestamp() + sa.text("interval '1 second'")
                )
            )
        with pg_clean.begin() as locker:
            locked_table = (
                schema.chapter_run_aggregate
                if operation == "record_aggregate"
                else schema.assessment_jobs
            )
            locker.execute(sa.select(locked_table).with_for_update())
            result = executor.submit(mutate)
            deadline = time.monotonic() + 5
            while True:
                locker.execute(sa.text("SELECT pg_stat_clear_snapshot()"))
                waiting = locker.execute(
                    sa.text("""
                SELECT EXISTS (
                    SELECT 1 FROM pg_stat_activity
                    WHERE datname = current_database() AND pid <> pg_backend_pid()
                      AND wait_event_type = 'Lock' AND query LIKE :table_pattern
                )
                """),
                    {"table_pattern": f"%{locked_table.name}%"},
                ).scalar_one()
                if waiting:
                    break
                assert time.monotonic() < deadline, "renewal did not wait on row lock"
                time.sleep(0.01)
            # Wait on the authoritative clock, not on assumptions about thread startup.
            deadline = time.monotonic() + 5
            while not locker.execute(
                sa.select(schema.assessment_jobs.c.lease_expires_at < sa.func.clock_timestamp())
            ).scalar_one():
                assert time.monotonic() < deadline
                time.sleep(0.01)
        if operation == "renew":
            assert result.result(timeout=5) is False
        elif operation == "record_aggregate":
            # This transaction already acquired/validated the live job lock before
            # waiting on the aggregate. Recovery cannot overtake its atomic commit.
            assert result.result(timeout=5) is None
        else:
            with pytest.raises(StaleAssessmentClaim):
                result.result(timeout=5)
    if operation == "record_aggregate":
        assert repository.recover_expired_leases() == 0
        assert repository.load_run(job.run_id).snapshot == after
        return
    assert repository.recover_expired_leases() == 1
    assert repository.load_run(job.run_id).snapshot.assessed_through_turn == 0
    assert repository.load_run(job.run_id).snapshot.assessment_submissions == ()
