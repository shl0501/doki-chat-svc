from __future__ import annotations

from dataclasses import dataclass

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
from relationship_quest_chat.adapters.storage.postgres import schema
from relationship_quest_chat.domain.relationship.models import RelationshipAxis
from relationship_quest_chat.ports.chapter_run_repository import AssessmentJob
from tests.support.run_scenarios import (
    MUSICAL_LINE,
    commit_turn,
    created_run,
    enqueue_turns,
    postgres_contract_repository,
    turn_assessment,
)


@dataclass
class MutableClock:
    now: float

    def __call__(self) -> float:
        return self.now


def _memory_repository_with_job(
    run_id: str, *, clock: MutableClock
) -> InMemoryChapterRunRepository:
    repository = InMemoryChapterRunRepository(clock=clock)
    enqueue_turns(repository, run_id, 1)
    return repository


def test_assessment_job_keeps_legacy_positional_construction() -> None:
    job = AssessmentJob("run_legacy", 3, 2, 7)

    assert job.queue_age_seconds is None


def test_in_memory_claim_age_is_total_age_including_retries() -> None:
    clock = MutableClock(100.0)
    repository = _memory_repository_with_job("run_lease_age_mem", clock=clock)

    clock.now = 115.0
    (first,) = repository.claim_assessment_jobs(batch=1, lease_seconds=30.0)
    assert first.queue_age_seconds == 15.0

    repository.fail_assessment_job(
        first.run_id,
        first.turn_no,
        retry_delay_seconds=0.0,
        claim_version=first.claim_version,
    )
    clock.now = 125.0
    (retried,) = repository.claim_assessment_jobs(batch=1, lease_seconds=30.0)

    assert retried.attempts == 1
    assert retried.queue_age_seconds == 25.0


def test_in_memory_renewal_crosses_original_expiry_without_shortening_lease() -> None:
    clock = MutableClock(100.0)
    repository = _memory_repository_with_job("run_lease_extend_mem", clock=clock)
    (claim,) = repository.claim_assessment_jobs(batch=1, lease_seconds=10.0)

    clock.now = 105.0
    assert repository.renew_assessment_lease(
        claim.run_id,
        claim.turn_no,
        claim_version=claim.claim_version,
        lease_seconds=20.0,
    )

    clock.now = 111.0  # Past the original expiry at t=110.
    assert repository.renew_assessment_lease(
        claim.run_id,
        claim.turn_no,
        claim_version=claim.claim_version,
        lease_seconds=1.0,
    )
    clock.now = 113.0  # A short renewal at t=111 must not have shortened the t=125 lease.
    assert repository.renew_assessment_lease(
        claim.run_id,
        claim.turn_no,
        claim_version=claim.claim_version,
        lease_seconds=1.0,
    )

    clock.now = 125.0
    assert not repository.renew_assessment_lease(
        claim.run_id,
        claim.turn_no,
        claim_version=claim.claim_version,
        lease_seconds=10.0,
    )


def test_in_memory_renewal_rejects_exact_expiry_and_replaced_claim() -> None:
    clock = MutableClock(0.0)
    repository = _memory_repository_with_job("run_lease_fence_mem", clock=clock)
    (stale,) = repository.claim_assessment_jobs(batch=1, lease_seconds=1.0)

    clock.now = 1.0
    assert not repository.renew_assessment_lease(
        stale.run_id,
        stale.turn_no,
        claim_version=stale.claim_version,
        lease_seconds=10.0,
    )
    assert repository.recover_expired_leases() == 1
    (current,) = repository.claim_assessment_jobs(batch=1, lease_seconds=10.0)

    assert current.claim_version == stale.claim_version + 1
    assert not repository.renew_assessment_lease(
        stale.run_id,
        stale.turn_no,
        claim_version=stale.claim_version,
        lease_seconds=10.0,
    )
    assert repository.renew_assessment_lease(
        current.run_id,
        current.turn_no,
        claim_version=current.claim_version,
        lease_seconds=10.0,
    )


def test_in_memory_renewal_rejects_done_failed_and_missing_jobs() -> None:
    clock = MutableClock(100.0)
    repository = InMemoryChapterRunRepository(clock=clock)

    runtime, before, version = created_run(repository, "run_lease_done_mem")
    before, _ = commit_turn(
        repository,
        runtime,
        "run_lease_done_mem",
        before,
        version,
        user_message="저도 뮤지컬 좋아해요.",
        character_dialogue=MUSICAL_LINE,
    )
    (done_claim,) = repository.claim_assessment_jobs(batch=1, lease_seconds=30.0)
    after = runtime.submit_assessment(
        before,
        turn_no=1,
        assessment=turn_assessment(RelationshipAxis.FAMILIARITY, "SHARED_INTEREST"),
    )
    repository.record_claimed_assessment(
        done_claim.run_id,
        turn_no=done_claim.turn_no,
        before=before,
        after=after,
        claim_version=done_claim.claim_version,
    )
    assert not repository.renew_assessment_lease(
        done_claim.run_id,
        done_claim.turn_no,
        claim_version=done_claim.claim_version,
        lease_seconds=10.0,
    )

    enqueue_turns(repository, "run_lease_failed_mem", 1, user_id="user_bob")
    (failed_claim,) = repository.claim_assessment_jobs(batch=1, lease_seconds=30.0)
    repository.fail_assessment_job(
        failed_claim.run_id,
        failed_claim.turn_no,
        retry_delay_seconds=None,
        claim_version=failed_claim.claim_version,
    )
    assert not repository.renew_assessment_lease(
        failed_claim.run_id,
        failed_claim.turn_no,
        claim_version=failed_claim.claim_version,
        lease_seconds=10.0,
    )
    assert not repository.renew_assessment_lease(
        "missing",
        99,
        claim_version=1,
        lease_seconds=10.0,
    )


@pytest.mark.parametrize("lease_seconds", [0.0, -1.0, float("nan"), float("inf"), -float("inf")])
def test_in_memory_renewal_rejects_non_positive_or_non_finite_duration(
    lease_seconds: float,
) -> None:
    clock = MutableClock(0.0)
    repository = _memory_repository_with_job("run_lease_invalid_mem", clock=clock)
    (claim,) = repository.claim_assessment_jobs(batch=1, lease_seconds=30.0)

    with pytest.raises(ValueError, match="positive finite"):
        repository.renew_assessment_lease(
            claim.run_id,
            claim.turn_no,
            claim_version=claim.claim_version,
            lease_seconds=lease_seconds,
        )


@pytest.mark.pg
def test_postgres_claim_age_uses_database_created_at_across_retries(pg_clean) -> None:
    repository = postgres_contract_repository(pg_clean)
    run_id = "run_lease_age_pg"
    enqueue_turns(repository, run_id, 1)
    with pg_clean.begin() as connection:
        connection.execute(
            sa.update(schema.assessment_jobs)
            .where(
                schema.assessment_jobs.c.run_id == run_id,
                schema.assessment_jobs.c.turn_no == 1,
            )
            .values(created_at=sa.func.now() - sa.text("interval '2 minutes'"))
        )

    (first,) = repository.claim_assessment_jobs(batch=1, lease_seconds=30.0)
    assert first.queue_age_seconds is not None
    assert 120.0 <= first.queue_age_seconds < 125.0
    repository.fail_assessment_job(
        first.run_id,
        first.turn_no,
        retry_delay_seconds=0.0,
        claim_version=first.claim_version,
    )
    (retried,) = repository.claim_assessment_jobs(batch=1, lease_seconds=30.0)

    assert retried.attempts == 1
    assert retried.queue_age_seconds is not None
    assert retried.queue_age_seconds >= first.queue_age_seconds


@pytest.mark.pg
def test_postgres_renewal_uses_database_time_and_preserves_expiry(pg_clean) -> None:
    repository = postgres_contract_repository(pg_clean)
    run_id = "run_lease_extend_pg"
    enqueue_turns(repository, run_id, 1)
    (claim,) = repository.claim_assessment_jobs(batch=1, lease_seconds=300.0)

    with pg_clean.connect() as connection:
        original_expiry = connection.execute(
            sa.select(schema.assessment_jobs.c.lease_expires_at).where(
                schema.assessment_jobs.c.run_id == run_id,
                schema.assessment_jobs.c.turn_no == 1,
            )
        ).scalar_one()

    assert repository.renew_assessment_lease(
        claim.run_id,
        claim.turn_no,
        claim_version=claim.claim_version,
        lease_seconds=1.0,
    )
    with pg_clean.connect() as connection:
        after_short_renewal = connection.execute(
            sa.select(schema.assessment_jobs.c.lease_expires_at).where(
                schema.assessment_jobs.c.run_id == run_id,
                schema.assessment_jobs.c.turn_no == 1,
            )
        ).scalar_one()
    assert after_short_renewal >= original_expiry

    assert repository.renew_assessment_lease(
        claim.run_id,
        claim.turn_no,
        claim_version=claim.claim_version,
        lease_seconds=600.0,
    )
    with pg_clean.connect() as connection:
        after_long_renewal = connection.execute(
            sa.select(schema.assessment_jobs.c.lease_expires_at).where(
                schema.assessment_jobs.c.run_id == run_id,
                schema.assessment_jobs.c.turn_no == 1,
            )
        ).scalar_one()
    assert after_long_renewal > original_expiry


@pytest.mark.pg
def test_postgres_renewal_rejects_expired_replaced_finished_and_missing_claims(pg_clean) -> None:
    repository = postgres_contract_repository(pg_clean)
    run_id = "run_lease_fence_pg"
    enqueue_turns(repository, run_id, 2)
    stale, failed = repository.claim_assessment_jobs(batch=2, lease_seconds=300.0)

    with pg_clean.begin() as connection:
        connection.execute(
            sa.update(schema.assessment_jobs)
            .where(
                schema.assessment_jobs.c.run_id == stale.run_id,
                schema.assessment_jobs.c.turn_no == stale.turn_no,
            )
            .values(lease_expires_at=sa.func.now())
        )
    assert not repository.renew_assessment_lease(
        stale.run_id,
        stale.turn_no,
        claim_version=stale.claim_version,
        lease_seconds=30.0,
    )
    assert repository.recover_expired_leases() == 1
    (current,) = repository.claim_assessment_jobs(batch=1, lease_seconds=300.0)
    assert not repository.renew_assessment_lease(
        stale.run_id,
        stale.turn_no,
        claim_version=stale.claim_version,
        lease_seconds=30.0,
    )
    assert repository.renew_assessment_lease(
        current.run_id,
        current.turn_no,
        claim_version=current.claim_version,
        lease_seconds=30.0,
    )
    with pg_clean.begin() as connection:
        connection.execute(
            sa.update(schema.assessment_jobs)
            .where(
                schema.assessment_jobs.c.run_id == current.run_id,
                schema.assessment_jobs.c.turn_no == current.turn_no,
            )
            .values(status="DONE", lease_expires_at=None)
        )
    assert not repository.renew_assessment_lease(
        current.run_id,
        current.turn_no,
        claim_version=current.claim_version,
        lease_seconds=30.0,
    )

    repository.fail_assessment_job(
        failed.run_id,
        failed.turn_no,
        retry_delay_seconds=None,
        claim_version=failed.claim_version,
    )
    assert not repository.renew_assessment_lease(
        failed.run_id,
        failed.turn_no,
        claim_version=failed.claim_version,
        lease_seconds=30.0,
    )
    assert not repository.renew_assessment_lease(
        "missing",
        99,
        claim_version=1,
        lease_seconds=30.0,
    )


@pytest.mark.pg
@pytest.mark.parametrize("lease_seconds", [0.0, -1.0, float("nan"), float("inf")])
def test_postgres_renewal_rejects_non_positive_or_non_finite_duration(
    pg_clean, lease_seconds: float
) -> None:
    repository = postgres_contract_repository(pg_clean)
    enqueue_turns(repository, "run_lease_invalid_pg", 1)
    (claim,) = repository.claim_assessment_jobs(batch=1, lease_seconds=30.0)

    with pytest.raises(ValueError, match="positive finite"):
        repository.renew_assessment_lease(
            claim.run_id,
            claim.turn_no,
            claim_version=claim.claim_version,
            lease_seconds=lease_seconds,
        )
