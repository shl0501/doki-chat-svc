from __future__ import annotations

import pytest

from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.assessment_worker.projector import project_assessment_results
from relationship_quest_chat.domain.relationship.models import RelationshipAxis
from relationship_quest_chat.operations.snapshot import read_operational_snapshot
from tests.support.assessment_results import stored_assessment_result
from tests.test_split_run_repository_contract import (
    _assessment,
    _enqueue_turns,
    postgres_contract_repository,
)

pytestmark = pytest.mark.pg


@pytest.mark.parametrize("disposition", ["pending", "failed", "abandoned"])
def test_operational_backlog_includes_raw_done_until_cursor_advances(pg_clean, disposition):
    repository = postgres_contract_repository(pg_clean)
    run_id = "run_operations_projection_backlog"
    _enqueue_turns(repository, run_id, 2)
    claims = {
        claim.turn_no: claim
        for claim in repository.claim_assessment_jobs(batch=2, lease_seconds=300)
    }

    def store(turn_no):
        job = claims[turn_no]
        repository.store_claimed_assessment_result(
            run_id,
            result=stored_assessment_result(
                repository,
                job,
                _assessment(RelationshipAxis.FAMILIARITY, "SHARED_INTEREST"),
            ),
            claim_version=job.claim_version,
        )

    store(2)
    if disposition != "pending":
        repository.fail_assessment_job(
            run_id, 1, claim_version=claims[1].claim_version, retry_delay_seconds=None
        )
    if disposition == "abandoned":
        active = repository.load_run(run_id)
        repository.abandon_run(
            run_id,
            expected_state_version=active.state_version,
            before=active.snapshot,
            after=ChapterRuntime().abandon_without_settlement(active.snapshot),
        )
        repository.project_assessment_results(run_id, projector=project_assessment_results)
        snapshot = read_operational_snapshot(pg_clean)
        assert snapshot.assessment_backlog_depth == 0
        assert snapshot.assessment.failed == 1
        return
    assert read_operational_snapshot(pg_clean).assessment_backlog_depth == 2

    gap = repository.project_assessment_results(run_id, projector=project_assessment_results)
    assert gap is not None and gap.pending_gap
    snapshot = read_operational_snapshot(pg_clean)
    assert snapshot.assessment_backlog_depth == 2
    assert snapshot.assessment.failed == int(disposition == "failed")
    if disposition == "failed":
        return

    store(1)
    assert read_operational_snapshot(pg_clean).assessment_backlog_depth == 2
    projected = repository.project_assessment_results(
        run_id, projector=project_assessment_results
    )
    assert projected is not None and projected.assessed_through_turn == 2
    assert read_operational_snapshot(pg_clean).assessment_backlog_depth == 0
