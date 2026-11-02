from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.chapter_serde import turn_assessment_to_payload
from relationship_quest_chat.adapters.storage.postgres import schema
from relationship_quest_chat.application.assessment_block import (
    AssessmentBlock,
    read_assessment_block,
)
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.assessment_worker.projector import project_assessment_results
from relationship_quest_chat.domain.chapter.models import ChapterStatus
from relationship_quest_chat.ports.chapter_run_repository import (
    ConflictingAssessment,
    StaleAssessmentClaim,
)
from tests.support.assessment_results import stored_result_for_turn
from tests.support.run_scenarios import (
    enqueue_turns,
    postgres_contract_repository,
    resolving_run_with_failed_first_turn,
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


def test_fenced_store_is_atomic_immutable_and_exactly_replayable(pg_clean) -> None:
    repository = postgres_contract_repository(pg_clean)
    run_id = "run_raw_result_store"
    enqueue_turns(repository, run_id, 1)
    (claim,) = repository.claim_assessment_jobs(batch=1, lease_seconds=300)
    result = stored_result_for_turn(repository, run_id, 1)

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
    enqueue_turns(repository, run_id, 1)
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
            result=stored_result_for_turn(repository, run_id, 1),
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
    enqueue_turns(repository, run_id, 1)
    (claim,) = repository.claim_assessment_jobs(batch=1, lease_seconds=300)
    before = repository.load_run(run_id)
    repository.store_claimed_assessment_result(
        run_id,
        result=stored_result_for_turn(repository, run_id, 1),
        claim_version=claim.claim_version,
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
    enqueue_turns(repository, run_id, 2)
    claims = {
        claim.turn_no: claim
        for claim in repository.claim_assessment_jobs(batch=2, lease_seconds=300)
    }
    repository.store_claimed_assessment_result(
        run_id,
        result=stored_result_for_turn(repository, run_id, 2),
        claim_version=claims[2].claim_version,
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
        run_id,
        result=stored_result_for_turn(repository, run_id, 1),
        claim_version=claims[1].claim_version,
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
    enqueue_turns(repository, run_id, 1)
    (claim,) = repository.claim_assessment_jobs(batch=1, lease_seconds=300)
    repository.store_claimed_assessment_result(
        run_id,
        result=stored_result_for_turn(repository, run_id, 1),
        claim_version=claim.claim_version,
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
    enqueue_turns(repository, run_id, 3)
    claims = {
        claim.turn_no: claim
        for claim in repository.claim_assessment_jobs(batch=3, lease_seconds=300)
    }
    repository.store_claimed_assessment_result(
        run_id,
        result=stored_result_for_turn(repository, run_id, 1),
        claim_version=claims[1].claim_version,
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
        enqueue_turns(repository, run_id, 1, user_id=f"projection-user-{index}")
        (claim,) = repository.claim_assessment_jobs(batch=1, lease_seconds=300)
        repository.store_claimed_assessment_result(
            run_id,
            result=stored_result_for_turn(repository, run_id, 1),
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
    enqueue_turns(repository, run_id, 2)
    claims = {
        claim.turn_no: claim
        for claim in repository.claim_assessment_jobs(batch=2, lease_seconds=300)
    }
    before = repository.load_run(run_id).snapshot
    result_two = stored_result_for_turn(repository, run_id, 2)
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
        result=stored_result_for_turn(repository, run_id, 1),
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
    enqueue_turns(repository, run_id, 1)
    (claim,) = repository.claim_assessment_jobs(batch=1, lease_seconds=300)
    result = stored_result_for_turn(repository, run_id, 1)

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
    enqueue_turns(repository, run_id, 2)
    claims = repository.claim_assessment_jobs(batch=2, lease_seconds=300)
    expected = repository.load_run(run_id).snapshot
    for claim in sorted(claims, key=lambda item: item.turn_no):
        result = stored_result_for_turn(repository, run_id, claim.turn_no)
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


def _gap_row(engine, run_id):
    jobs = schema.assessment_projection_jobs
    with engine.connect() as connection:
        return connection.execute(
            sa.select(
                jobs.c.gap_streak,
                jobs.c.gap_since,
                jobs.c.gap_alerted_at,
                sa.extract("epoch", jobs.c.next_retry_at - sa.func.clock_timestamp()).label(
                    "delay"
                ),
            ).where(jobs.c.run_id == run_id)
        ).one()


def _make_due(engine, run_id, **values) -> None:
    jobs = schema.assessment_projection_jobs
    with engine.begin() as connection:
        connection.execute(
            sa.update(jobs)
            .where(jobs.c.run_id == run_id)
            .values(next_retry_at=sa.func.clock_timestamp() - timedelta(seconds=1), **values)
        )


def _ago(**delta):
    return sa.func.clock_timestamp() - timedelta(**delta)


@pytest.mark.parametrize("gap_backoff", [False, True])
def test_gap_backoff_grows_to_sixty_seconds_alerts_hourly_and_resets(
    pg_clean, gap_backoff
) -> None:
    repository = postgres_contract_repository(pg_clean)
    run_id = f"run_gap_backoff_{int(gap_backoff)}"
    enqueue_turns(repository, run_id, 2)
    claims = {
        claim.turn_no: claim
        for claim in repository.claim_assessment_jobs(batch=2, lease_seconds=300)
    }
    repository.store_claimed_assessment_result(
        run_id,
        result=stored_result_for_turn(repository, run_id, 2),
        claim_version=claims[2].claim_version,
    )

    def project():
        outcome = repository.project_assessment_results(
            run_id, projector=project_assessment_results, gap_backoff=gap_backoff
        )
        assert outcome is not None
        return outcome

    expected = [1, 2, 4, 8, 16, 32, 60, 60] if gap_backoff else [1] * 8
    for streak, delay in enumerate(expected, start=1):
        outcome = project()
        assert (outcome.pending_gap, outcome.gap_streak, outcome.gap_alert) == (True, streak, False)
        row = _gap_row(pg_clean, run_id)
        assert row.gap_streak == streak and row.gap_since is not None
        assert delay - 2 < float(row.delay) <= delay
        _make_due(pg_clean, run_id)

    _make_due(pg_clean, run_id, gap_since=_ago(minutes=31))
    alerted = project()
    assert alerted.gap_alert is gap_backoff
    assert alerted.gap_seconds is not None and alerted.gap_seconds >= 1860
    _make_due(pg_clean, run_id)
    assert project().gap_alert is False
    _make_due(pg_clean, run_id, gap_alerted_at=_ago(minutes=61))
    assert project().gap_alert is gap_backoff

    repository.store_claimed_assessment_result(
        run_id,
        result=stored_result_for_turn(repository, run_id, 1),
        claim_version=claims[1].claim_version,
    )
    completed = project()
    assert (completed.assessed_through_turn, completed.pending_gap) == (2, False)
    assert (completed.gap_streak, completed.gap_seconds, completed.gap_alert) == (0, None, False)
    row = _gap_row(pg_clean, run_id)
    assert (row.gap_streak, row.gap_since, row.gap_alerted_at) == (0, None, None)


def test_blocked_reads_the_failed_missing_turn_after_thirty_minutes(pg_clean) -> None:
    repository = postgres_contract_repository(pg_clean)
    run_id = "run_assessment_blocked"
    resolving_run_with_failed_first_turn(repository, run_id)
    outcome = repository.project_assessment_results(run_id, projector=project_assessment_results)
    assert outcome is not None and outcome.pending_gap

    def block():
        snapshot = repository.load_run(run_id).snapshot
        assert snapshot.status is ChapterStatus.RESOLVING
        return read_assessment_block(repository, run_id, snapshot, retry_budget_seconds=300)

    observation = repository.read_assessment_gap(run_id, missing_turn=1)
    assert observation.missing_job_status == "FAILED"
    assert observation.gap_since is not None
    assert block().blocked is False

    _make_due(pg_clean, run_id, gap_since=_ago(minutes=31))
    gap_since = repository.read_assessment_gap(run_id, missing_turn=1).gap_since
    assert block() == AssessmentBlock(blocked=True, since=gap_since)

