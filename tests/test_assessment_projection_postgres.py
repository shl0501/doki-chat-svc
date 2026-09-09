from __future__ import annotations

from dataclasses import replace

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.chapter_serde import turn_assessment_to_payload
from relationship_quest_chat.adapters.storage.postgres import schema
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.assessment_worker.projector import project_assessment_results
from relationship_quest_chat.domain.relationship.models import RelationshipAxis
from relationship_quest_chat.ports.chapter_run_repository import (
    ConflictingAssessment,
    StaleAssessmentClaim,
    StoredAssessmentResult,
)
from tests.test_split_run_repository_contract import (
    _assessment,
    _enqueue_turns,
    postgres_contract_repository,
)

pytestmark = pytest.mark.pg


@pytest.fixture(autouse=True, params=[False, True], ids=["full", "thin"])
def projection_execution_lane(request, monkeypatch):
    from relationship_quest_chat.adapters.storage.postgres.repository import (
        PostgresChapterRunRepository,
    )

    original = PostgresChapterRunRepository.__init__

    def initialize(self, *args, **kwargs):
        kwargs.setdefault("execution_state_enabled", request.param)
        original(self, *args, **kwargs)

    monkeypatch.setattr(PostgresChapterRunRepository, "__init__", initialize)


def _result(repository, run_id: str, turn_no: int) -> StoredAssessmentResult:
    persisted = repository.load_run(run_id)
    assessment_pin = persisted.content.chapter.prompt_bundle.assessment
    assert assessment_pin is not None
    return StoredAssessmentResult(
        turn_no=turn_no,
        assessment=_assessment(RelationshipAxis.FAMILIARITY, "SHARED_INTEREST"),
        assessor_version=assessment_pin.prompt_version,
        relationship_rule_set_version=assessment_pin.relationship_rule_set_version,
        input_fingerprint=(f"{turn_no:x}" * 64)[:64],
        content_ref=persisted.content.ref,
    )


def test_fenced_store_is_atomic_immutable_and_exactly_replayable(pg_clean) -> None:
    repository = postgres_contract_repository(pg_clean)
    run_id = "run_raw_result_store"
    _enqueue_turns(repository, run_id, 1)
    (claim,) = repository.claim_assessment_jobs(batch=1, lease_seconds=300)
    result = _result(repository, run_id, 1)

    assert (
        repository.store_claimed_assessment_result(
            run_id, result=result, claim_version=claim.claim_version
        )
        is True
    )
    assert (
        repository.store_claimed_assessment_result(
            run_id, result=result, claim_version=claim.claim_version
        )
        is False
    )

    with pg_clean.connect() as connection:
        raw = (
            connection.execute(
                sa.select(schema.assessment_results).where(
                    schema.assessment_results.c.run_id == run_id
                )
            )
            .mappings()
            .one()
        )
        inference = connection.execute(
            sa.select(
                schema.assessment_jobs.c.status,
                schema.assessment_jobs.c.claim_version,
            ).where(schema.assessment_jobs.c.run_id == run_id)
        ).one()
        projection = connection.execute(
            sa.select(
                schema.assessment_projection_jobs.c.requested_version,
                schema.assessment_projection_jobs.c.processed_version,
            ).where(schema.assessment_projection_jobs.c.run_id == run_id)
        ).one()

    assert raw["payload"] == turn_assessment_to_payload(result.assessment)
    assert raw["accepted_claim_version"] == claim.claim_version
    assert inference == ("DONE", claim.claim_version)
    assert projection == (1, 0)
    assert repository.load_run(run_id).snapshot.assessed_through_turn == 0

    with pytest.raises(ConflictingAssessment):
        repository.store_claimed_assessment_result(
            run_id,
            result=replace(result, input_fingerprint="f" * 64),
            claim_version=claim.claim_version,
        )
    with pytest.raises(StaleAssessmentClaim):
        repository.store_claimed_assessment_result(
            run_id,
            result=result,
            claim_version=claim.claim_version + 1,
        )


def test_result_store_repairs_a_run_created_without_a_projection_row(pg_clean) -> None:
    repository = postgres_contract_repository(pg_clean)
    run_id = "run_projection_rollout_gap"
    _enqueue_turns(repository, run_id, 1)
    (claim,) = repository.claim_assessment_jobs(batch=1, lease_seconds=300)
    with pg_clean.begin() as connection:
        connection.execute(
            sa.delete(schema.assessment_projection_jobs).where(
                schema.assessment_projection_jobs.c.run_id == run_id
            )
        )

    assert (
        repository.store_claimed_assessment_result(
            run_id,
            result=_result(repository, run_id, 1),
            claim_version=claim.claim_version,
        )
        is True
    )
    assert repository.pending_assessment_projection_runs(batch=1) == (run_id,)
    outcome = repository.project_assessment_results(run_id, projector=project_assessment_results)
    assert outcome is not None
    assert outcome.assessed_through_turn == 1


def test_projection_applies_raw_result_without_changing_public_state_version(pg_clean) -> None:
    repository = postgres_contract_repository(pg_clean)
    run_id = "run_project_raw_result"
    _enqueue_turns(repository, run_id, 1)
    (claim,) = repository.claim_assessment_jobs(batch=1, lease_seconds=300)
    before = repository.load_run(run_id)
    repository.store_claimed_assessment_result(
        run_id, result=_result(repository, run_id, 1), claim_version=claim.claim_version
    )

    assert repository.pending_assessment_projection_runs(batch=8) == (run_id,)
    outcome = repository.project_assessment_results(run_id, projector=project_assessment_results)

    assert outcome is not None
    assert outcome.run_id == run_id
    assert outcome.assessed_through_turn == 1
    assert outcome.projected_turns == 1
    assert outcome.pending_gap is False
    projected = repository.load_run(run_id)
    assert projected.state_version == before.state_version
    assert projected.snapshot.assessed_through_turn == 1
    assert repository.pending_assessment_projection_runs(batch=8) == ()
    with pg_clean.connect() as connection:
        versions = connection.execute(
            sa.select(
                schema.assessment_projection_jobs.c.requested_version,
                schema.assessment_projection_jobs.c.processed_version,
            ).where(schema.assessment_projection_jobs.c.run_id == run_id)
        ).one()
    assert versions == (1, 1)


def test_gap_is_delayed_and_a_new_result_makes_the_run_due_immediately(pg_clean) -> None:
    repository = postgres_contract_repository(pg_clean)
    run_id = "run_projection_gap"
    _enqueue_turns(repository, run_id, 2)
    claims = {
        claim.turn_no: claim
        for claim in repository.claim_assessment_jobs(batch=2, lease_seconds=300)
    }
    repository.store_claimed_assessment_result(
        run_id, result=_result(repository, run_id, 2), claim_version=claims[2].claim_version
    )

    outcome = repository.project_assessment_results(
        run_id,
        projector=project_assessment_results,
        retry_delay_seconds=300,
    )
    assert outcome is not None
    assert (outcome.assessed_through_turn, outcome.projected_turns, outcome.pending_gap) == (
        0,
        0,
        True,
    )
    assert repository.pending_assessment_projection_runs(batch=8) == ()

    repository.store_claimed_assessment_result(
        run_id, result=_result(repository, run_id, 1), claim_version=claims[1].claim_version
    )
    assert repository.pending_assessment_projection_runs(batch=8) == (run_id,)
    completed = repository.project_assessment_results(run_id, projector=project_assessment_results)
    assert completed is not None
    assert (completed.assessed_through_turn, completed.projected_turns, completed.pending_gap) == (
        2,
        2,
        False,
    )


def test_callback_failure_rolls_back_projection_and_durably_postpones_retry(pg_clean) -> None:
    repository = postgres_contract_repository(pg_clean)
    run_id = "run_projection_callback_failure"
    _enqueue_turns(repository, run_id, 1)
    (claim,) = repository.claim_assessment_jobs(batch=1, lease_seconds=300)
    repository.store_claimed_assessment_result(
        run_id, result=_result(repository, run_id, 1), claim_version=claim.claim_version
    )

    def fail_projection(_persisted, _results):
        raise RuntimeError("projector failed")

    with pytest.raises(RuntimeError, match="projector failed"):
        repository.project_assessment_results(
            run_id,
            projector=fail_projection,
            retry_delay_seconds=300,
        )

    assert repository.load_run(run_id).snapshot.assessed_through_turn == 0
    assert repository.pending_assessment_projection_runs(batch=8) == ()
    with pg_clean.connect() as connection:
        status, requested, processed, retry_is_future = connection.execute(
            sa.select(
                schema.assessment_jobs.c.status,
                schema.assessment_projection_jobs.c.requested_version,
                schema.assessment_projection_jobs.c.processed_version,
                schema.assessment_projection_jobs.c.next_retry_at > sa.func.clock_timestamp(),
            )
            .select_from(
                schema.assessment_jobs.join(
                    schema.assessment_projection_jobs,
                    schema.assessment_projection_jobs.c.run_id == schema.assessment_jobs.c.run_id,
                )
            )
            .where(schema.assessment_jobs.c.run_id == run_id)
        ).one()
    assert (status, requested, processed, retry_is_future) == ("DONE", 1, 0, True)


def test_backlog_counts_done_raw_and_failed_jobs_beyond_public_cursor(pg_clean) -> None:
    repository = postgres_contract_repository(pg_clean)
    run_id = "run_projection_backlog"
    _enqueue_turns(repository, run_id, 3)
    claims = {
        claim.turn_no: claim
        for claim in repository.claim_assessment_jobs(batch=3, lease_seconds=300)
    }
    repository.store_claimed_assessment_result(
        run_id, result=_result(repository, run_id, 1), claim_version=claims[1].claim_version
    )
    repository.fail_assessment_job(
        run_id,
        2,
        claim_version=claims[2].claim_version,
        retry_delay_seconds=None,
    )

    assert repository.pending_assessment_count(run_id) == 3


def test_pending_projection_scan_skips_a_locked_oldest_run(pg_clean) -> None:
    repository = postgres_contract_repository(pg_clean)
    run_ids = ("run_projection_oldest", "run_projection_next")
    for index, run_id in enumerate(run_ids):
        _enqueue_turns(repository, run_id, 1, user_id=f"projection-user-{index}")
        (claim,) = repository.claim_assessment_jobs(batch=1, lease_seconds=300)
        repository.store_claimed_assessment_result(
            run_id,
            result=_result(repository, run_id, 1),
            claim_version=claim.claim_version,
        )
    with pg_clean.begin() as connection:
        connection.execute(
            sa.update(schema.assessment_projection_jobs)
            .where(schema.assessment_projection_jobs.c.run_id == run_ids[0])
            .values(updated_at=sa.func.now() - sa.text("interval '1 minute'"))
        )
    with pg_clean.begin() as locker:
        locker.execute(
            sa.select(schema.assessment_projection_jobs.c.run_id)
            .where(schema.assessment_projection_jobs.c.run_id == run_ids[0])
            .with_for_update()
        ).one()
        assert repository.pending_assessment_projection_runs(batch=1) == (run_ids[1],)


def test_projection_advances_through_matching_legacy_out_of_order_canonical_row(
    pg_clean,
) -> None:
    repository = postgres_contract_repository(pg_clean)
    run_id = "run_projection_legacy"
    _enqueue_turns(repository, run_id, 2)
    claims = {
        claim.turn_no: claim
        for claim in repository.claim_assessment_jobs(batch=2, lease_seconds=300)
    }
    before = repository.load_run(run_id).snapshot
    result_two = _result(repository, run_id, 2)
    legacy = ChapterRuntime().submit_assessment(
        before,
        turn_no=2,
        assessment=result_two.assessment,
    )
    repository.record_assessment(run_id, turn_no=2, before=before, after=legacy)
    repository.store_claimed_assessment_result(
        run_id,
        result=result_two,
        claim_version=claims[2].claim_version,
    )
    repository.store_claimed_assessment_result(
        run_id,
        result=_result(repository, run_id, 1),
        claim_version=claims[1].claim_version,
    )

    outcome = repository.project_assessment_results(run_id, projector=project_assessment_results)

    assert outcome is not None
    assert (outcome.assessed_through_turn, outcome.projected_turns, outcome.pending_gap) == (
        2,
        2,
        False,
    )
    persisted = repository.load_run(run_id).snapshot
    assert tuple(item.turn_no for item in persisted.assessment_submissions) == (1, 2)
    assert tuple(record.turn_no for record in persisted.evidence_ledger.records) == (1, 2)


@pytest.mark.parametrize("abandon_before_store", (False, True))
def test_abandoned_run_acknowledges_raw_projection_without_mutating_the_snapshot(
    pg_clean,
    abandon_before_store: bool,
) -> None:
    repository = postgres_contract_repository(pg_clean)
    run_id = f"run_projection_abandoned_{int(abandon_before_store)}"
    _enqueue_turns(repository, run_id, 1)
    (claim,) = repository.claim_assessment_jobs(batch=1, lease_seconds=300)
    result = _result(repository, run_id, 1)

    if not abandon_before_store:
        repository.store_claimed_assessment_result(
            run_id, result=result, claim_version=claim.claim_version
        )
    active = repository.load_run(run_id)
    abandoned = ChapterRuntime().abandon_without_settlement(active.snapshot)
    repository.abandon_run(
        run_id,
        expected_state_version=active.state_version,
        before=active.snapshot,
        after=abandoned,
    )
    if abandon_before_store:
        repository.store_claimed_assessment_result(
            run_id, result=result, claim_version=claim.claim_version
        )

    def must_not_project(_persisted, _results):
        raise AssertionError("abandoned projection invoked the callback")

    outcome = repository.project_assessment_results(run_id, projector=must_not_project)

    assert outcome is not None
    assert (outcome.assessed_through_turn, outcome.projected_turns, outcome.pending_gap) == (
        0,
        0,
        False,
    )
    persisted = repository.load_run(run_id)
    assert persisted.snapshot.status.value == "ABANDONED"
    assert persisted.snapshot.assessed_through_turn == 0
    assert repository.pending_assessment_projection_runs(batch=8) == ()
    with pg_clean.connect() as connection:
        assert (
            connection.execute(
                sa.select(sa.func.count())
                .select_from(schema.assessment_results)
                .where(schema.assessment_results.c.run_id == run_id)
            ).scalar_one()
            == 1
        )


@pytest.mark.parametrize("thin", [False, True])
def test_projection_does_not_reserialize_historical_snapshot(pg_clean, monkeypatch, thin):
    from relationship_quest_chat.adapters.storage.postgres import repository as module
    from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet

    repository = postgres_contract_repository(pg_clean)
    run_id = "run_projection_incremental"
    _enqueue_turns(repository, run_id, 2)
    claims = repository.claim_assessment_jobs(batch=2, lease_seconds=300)
    expected = repository.load_run(run_id).snapshot
    for claim in sorted(claims, key=lambda item: item.turn_no):
        result = _result(repository, run_id, claim.turn_no)
        expected = ChapterRuntime().submit_assessment(
            expected,
            turn_no=claim.turn_no,
            assessment=result.assessment,
            relationship_rules=RelationshipRuleSet.for_version(
                result.relationship_rule_set_version
            ),
        )
        repository.store_claimed_assessment_result(
            run_id, result=result, claim_version=claim.claim_version
        )

    def forbidden(*args, **kwargs):
        raise AssertionError("projection serialized historical snapshot")

    monkeypatch.setattr(module, "snapshot_to_rows", forbidden)
    if thin:
        repository._inner._execution_state_enabled = True
        monkeypatch.setattr(repository._inner, "_persisted", forbidden)
    outcome = repository.project_assessment_results(run_id, projector=project_assessment_results)
    assert outcome.assessed_through_turn == 2
    if thin:
        monkeypatch.undo()
    actual = repository.load_run(run_id).snapshot
    assert actual == expected
    assert actual.evidence_ledger.digest == expected.evidence_ledger.digest
