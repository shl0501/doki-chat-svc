from __future__ import annotations

from dataclasses import replace

import pytest

from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
from relationship_quest_chat.ports.chapter_run_repository import StaleAssessmentClaim
from tests.support.assessment_results import stored_result_for_turn
from tests.support.clock import FakeClock
from tests.support.run_scenarios import enqueue_turns, postgres_contract_repository
from tests.support.worker_harness import TurnKeyedPipeline, assessment_worker


@pytest.fixture(params=["memory", pytest.param("postgres", marks=pytest.mark.pg)])
def recovery_repository(request):
    if request.param == "postgres":
        return postgres_contract_repository(request.getfixturevalue("pg_clean"))
    return InMemoryChapterRunRepository(clock=FakeClock())


def recover(repository, run_id, claim_version, **overrides):
    from relationship_quest_chat.application.assessment_recovery import recover_assessment
    from relationship_quest_chat.ports.chapter_run_repository import (
        AssessmentRecoveryRequest,
    )

    request = AssessmentRecoveryRequest(
        recovery_id="operator-retry-1",
        run_id=run_id,
        turn_no=1,
        expected_claim_version=claim_version,
        user_id=repository.load_run(run_id).user_id,
        actor="operator@example.test",
        reason="Provider credentials repaired",
    )
    return recover_assessment(repository, replace(request, **overrides))


def test_failed_inference_recovery_is_audited_idempotent_and_preserves_pins(recovery_repository):
    repository = recovery_repository
    enqueue_turns(repository, "recovery-run", 2, meeting_context="ARRANGED_INTRODUCTION")
    jobs = repository.claim_assessment_jobs(batch=2, lease_seconds=300)
    job = next(job for job in jobs if job.turn_no == 1)
    repository.fail_assessment_job(
        job.run_id, 1, claim_version=job.claim_version, retry_delay_seconds=None
    )
    before = repository.load_run(job.run_id)
    outcome = recover(repository, job.run_id, job.claim_version)
    assert outcome.action == "REQUEUE_INFERENCE"
    assert recover(repository, job.run_id, job.claim_version) == outcome
    assert repository.load_run(job.run_id).content.ref == before.content.ref
    assert repository.load_run(job.run_id).snapshot.assessed_through_turn == 0
    assert repository.pending_assessment_count(job.run_id) == 2
    (replay,) = repository.claim_assessment_jobs(batch=1, lease_seconds=300)
    assert replay.claim_version > job.claim_version
    assert replay.attempts == 0
    assert replay.retry_elapsed_seconds < 1
    with pytest.raises(StaleAssessmentClaim):
        repository.fail_assessment_job(
            job.run_id, 1, claim_version=job.claim_version, retry_delay_seconds=None
        )
    (audit,) = repository.assessment_recovery_history(job.run_id, 1)
    assert audit.request.actor == "operator@example.test"
    assert audit.request.reason == "Provider credentials repaired"
    assert audit.request.expected_claim_version == job.claim_version
    assert audit.prior_attempts == 1
    assert audit.input_fingerprint == outcome.input_fingerprint


def test_saved_raw_recovery_only_requests_projection(recovery_repository):
    repository = recovery_repository
    enqueue_turns(repository, "saved-raw-run", 1, meeting_context="ARRANGED_INTRODUCTION")
    (job,) = repository.claim_assessment_jobs(batch=1, lease_seconds=300)
    from relationship_quest_chat.application.assessment_recovery import recovery_input_fingerprint

    raw = replace(
        stored_result_for_turn(repository, job.run_id, 1),
        input_fingerprint=recovery_input_fingerprint(
            repository, repository.load_run(job.run_id), 1
        ),
    )
    repository.store_claimed_assessment_result(
        job.run_id, result=raw, claim_version=job.claim_version
    )
    outcome = recover(repository, job.run_id, job.claim_version)
    assert outcome.action == "PROJECT_SAVED_RESULT"
    pipeline = TurnKeyedPipeline(assess_error=AssertionError("provider must never be replayed"))
    assert assessment_worker(repository, pipeline).run_once() == 0
    assert repository.load_run(job.run_id).snapshot.assessed_through_turn == 1
    assert recover(repository, job.run_id, job.claim_version) == outcome
    assert len(repository.assessment_recovery_history(job.run_id, 1)) == 1


@pytest.mark.parametrize("change", ["owner", "claim", "reason", "active", "abandoned"])
def test_recovery_rejects_wrong_owner_stale_claim_active_or_abandoned(recovery_repository, change):
    from relationship_quest_chat.ports.chapter_run_repository import AssessmentRecoveryRejected

    repository = recovery_repository
    enqueue_turns(repository, "guarded-run", 1, meeting_context="ARRANGED_INTRODUCTION")
    (job,) = repository.claim_assessment_jobs(batch=1, lease_seconds=300)
    if change != "active":
        repository.fail_assessment_job(
            job.run_id, 1, claim_version=job.claim_version, retry_delay_seconds=None
        )
    overrides = {}
    if change == "owner":
        overrides["user_id"] = "different-owner"
    elif change == "claim":
        overrides["expected_claim_version"] = job.claim_version + 1
    elif change == "reason":
        overrides["reason"] = " "
    elif change == "abandoned":
        persisted = repository.load_run(job.run_id)
        from relationship_quest_chat.domain.chapter.models import ChapterStatus

        repository.abandon_run(
            job.run_id,
            expected_state_version=persisted.state_version,
            before=persisted.snapshot,
            after=replace(persisted.snapshot, status=ChapterStatus.ABANDONED),
        )
    with pytest.raises((AssessmentRecoveryRejected, ValueError)):
        recover(repository, job.run_id, job.claim_version, **overrides)
    assert repository.assessment_recovery_history(job.run_id, 1) == ()


def test_recovery_id_cannot_be_rebound_to_another_actor(recovery_repository):
    from relationship_quest_chat.ports.chapter_run_repository import AssessmentRecoveryRejected

    repository = recovery_repository
    enqueue_turns(repository, "idempotency-run", 1, meeting_context="ARRANGED_INTRODUCTION")
    (job,) = repository.claim_assessment_jobs(batch=1, lease_seconds=300)
    repository.fail_assessment_job(
        job.run_id, 1, claim_version=job.claim_version, retry_delay_seconds=None
    )
    recover(repository, job.run_id, job.claim_version)
    with pytest.raises(AssessmentRecoveryRejected):
        recover(repository, job.run_id, job.claim_version, actor="different-operator")


def test_recovery_checks_original_inference_input_and_counts_terminal_failure(recovery_repository):
    from relationship_quest_chat.ports.chapter_run_repository import AssessmentRecoveryRejected

    repository = recovery_repository
    enqueue_turns(repository, "pinned-recovery-run", 1, meeting_context="ARRANGED_INTRODUCTION")
    (job,) = repository.claim_assessment_jobs(batch=1, lease_seconds=300)
    repository.pin_claimed_assessment_input(
        job.run_id, 1, claim_version=job.claim_version, input_fingerprint="b" * 64
    )
    repository.fail_assessment_job(
        job.run_id,
        1,
        claim_version=job.claim_version,
        retry_delay_seconds=None,
        failure_kind="authentication",
    )
    with pytest.raises(AssessmentRecoveryRejected, match="fingerprint"):
        recover(repository, job.run_id, job.claim_version)
    assert repository.assessment_recovery_history(job.run_id, 1) == ()


def test_expired_running_attempt_must_not_be_reset_by_operator():
    from relationship_quest_chat.ports.chapter_run_repository import AssessmentRecoveryRejected

    clock = FakeClock()
    repository = InMemoryChapterRunRepository(clock=clock)
    enqueue_turns(repository, "expired-running", 1, meeting_context="ARRANGED_INTRODUCTION")
    (job,) = repository.claim_assessment_jobs(batch=1, lease_seconds=1)
    clock.advance(2)
    with pytest.raises(AssessmentRecoveryRejected, match="running"):
        recover(repository, job.run_id, job.claim_version)
    assert repository.assessment_recovery_history(job.run_id, 1) == ()


def test_failed_gap_recovers_in_order_with_only_missing_inference(recovery_repository):
    from relationship_quest_chat.domain.assessment.models import TurnAssessment
    from tests.support.scripted_pipeline import StubAssessment

    class Pipeline:
        def __init__(self):
            self.calls = []

        def assess_turn(self, *, persona, prompt_input):
            self.calls.append(prompt_input)
            return StubAssessment(TurnAssessment())

    repository = recovery_repository
    enqueue_turns(repository, "ordered-recovery", 2, meeting_context="ARRANGED_INTRODUCTION")
    jobs = {
        job.turn_no: job for job in repository.claim_assessment_jobs(batch=2, lease_seconds=300)
    }
    repository.fail_assessment_job(
        "ordered-recovery", 1, claim_version=jobs[1].claim_version, retry_delay_seconds=None
    )
    repository.store_claimed_assessment_result(
        "ordered-recovery",
        result=stored_result_for_turn(repository, "ordered-recovery", 2),
        claim_version=jobs[2].claim_version,
    )
    assert repository.load_run("ordered-recovery").snapshot.assessed_through_turn == 0
    outcome = recover(repository, "ordered-recovery", jobs[1].claim_version)
    pipeline = Pipeline()
    assert assessment_worker(repository, pipeline).run_once() == 1
    snapshot = repository.load_run("ordered-recovery").snapshot
    assert snapshot.assessed_through_turn == 2
    assert [item.turn_no for item in snapshot.assessment_submissions] == [1, 2]
    assert len(pipeline.calls) == 1
    assert recover(repository, "ordered-recovery", jobs[1].claim_version) == outcome
    assert assessment_worker(repository, pipeline).run_once() == 0
    assert len(pipeline.calls) == 1


@pytest.mark.pg
def test_concurrent_operator_recovery_has_one_durable_receipt(pg_clean):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    repository = postgres_contract_repository(pg_clean)
    enqueue_turns(repository, "concurrent-recovery", 1, meeting_context="ARRANGED_INTRODUCTION")
    (job,) = repository.claim_assessment_jobs(batch=1, lease_seconds=300)
    repository.fail_assessment_job(
        job.run_id, 1, claim_version=job.claim_version, retry_delay_seconds=None
    )
    start = threading.Barrier(2)

    def request():
        start.wait(5)
        return recover(repository, job.run_id, job.claim_version)

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(request) for _ in range(2)]
        first, second = [future.result(timeout=10) for future in futures]
    assert first == second
    assert len(repository.assessment_recovery_history(job.run_id, 1)) == 1
    (replay,) = repository.claim_assessment_jobs(batch=1, lease_seconds=300)
    assert replay.attempts == 0
    assert replay.claim_version == job.claim_version + 2


@pytest.mark.pg
def test_database_elapsed_budget_survives_worker_restart(pg_clean):
    import sqlalchemy as sa

    from relationship_quest_chat.adapters.storage.postgres import schema
    from relationship_quest_chat.assessment_worker.loop import WorkerConfig

    repository = postgres_contract_repository(pg_clean)
    enqueue_turns(repository, "elapsed-recovery", 1, meeting_context="ARRANGED_INTRODUCTION")
    (job,) = repository.claim_assessment_jobs(batch=1, lease_seconds=300)
    repository.fail_assessment_job(
        job.run_id,
        1,
        claim_version=job.claim_version,
        retry_delay_seconds=0,
        failure_kind="timeout",
    )
    with pg_clean.begin() as conn:
        conn.execute(
            sa.update(schema.assessment_jobs)
            .where(
                schema.assessment_jobs.c.run_id == job.run_id,
            )
            .values(retry_started_at=sa.func.clock_timestamp() - sa.text("interval '301 seconds'"))
        )
    pipeline = TurnKeyedPipeline(assess_error=AssertionError("elapsed attempt called provider"))
    worker = assessment_worker(repository, pipeline, config=WorkerConfig(max_attempts=99))
    assert worker.run_once() == 1
    assert repository.pending_assessment_stats()[:2] == (0, 1)
    with pg_clean.connect() as conn:
        assert (
            conn.scalar(
                sa.select(schema.assessment_jobs.c.last_failure_kind).where(
                    schema.assessment_jobs.c.run_id == job.run_id,
                )
            )
            == "retry_budget"
        )
