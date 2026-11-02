"""`assessment.blocked`: a RESOLVING run whose missing assessment will never arrive (LLD-B 4.1)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from relationship_quest_chat.adapters.http.service import RunStore
from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
from relationship_quest_chat.application.assessment_block import (
    AssessmentBlock,
    decide_assessment_block,
    read_assessment_block,
)
from relationship_quest_chat.assessment_worker.projector import project_assessment_results
from relationship_quest_chat.domain.chapter.models import ChapterStatus
from relationship_quest_chat.ports.chapter_run_repository import AssessmentGapObservation
from tests.support.clock import FakeClock
from tests.support.run_scenarios import (
    contract_content_repository,
    resolving_run_with_failed_first_turn,
)
from tests.support.scripted_pipeline import ScriptedPipelineFactory
from tests.support.worker_harness import TurnKeyedPipeline

NOW = datetime(2026, 11, 2, 12, 0, tzinfo=UTC)


def _observation(*, gap_minutes, status, retry_minutes=None):
    return AssessmentGapObservation(
        gap_since=None if gap_minutes is None else NOW - timedelta(minutes=gap_minutes),
        missing_job_status=status,
        missing_job_retry_started_at=(
            None if retry_minutes is None else NOW - timedelta(minutes=retry_minutes)
        ),
        observed_at=NOW,
    )


@pytest.mark.parametrize(
    ("observation", "blocked"),
    [
        (_observation(gap_minutes=31, status="FAILED"), True),
        (_observation(gap_minutes=29, status="FAILED"), False),
        (_observation(gap_minutes=None, status="FAILED"), False),
        (_observation(gap_minutes=31, status="PENDING", retry_minutes=6), True),
        (_observation(gap_minutes=31, status="PENDING", retry_minutes=4), False),
        # A claimed attempt can still store a result.
        (_observation(gap_minutes=31, status="RUNNING", retry_minutes=40), False),
        (_observation(gap_minutes=31, status="DONE", retry_minutes=40), False),
        (_observation(gap_minutes=31, status=None), False),
    ],
)
def test_blocked_requires_a_long_gap_and_a_final_or_expired_missing_turn(observation, blocked):
    decision = decide_assessment_block(observation, retry_budget_seconds=300)
    assert decision.blocked is blocked
    assert decision.since == (observation.gap_since if blocked else None)


def _resolving_gap_run(repository, run_id="run_blocked"):
    resolving_run_with_failed_first_turn(repository, run_id, meeting_context=None)
    outcome = repository.project_assessment_results(run_id, projector=project_assessment_results)
    assert outcome is not None and outcome.pending_gap
    persisted = repository.load_run(run_id)
    assert persisted.snapshot.status is ChapterStatus.RESOLVING
    assert persisted.snapshot.assessed_through_turn == 0
    return run_id


def test_resolving_run_becomes_blocked_after_thirty_minutes_of_gap() -> None:
    clock = FakeClock()
    repository = InMemoryChapterRunRepository(clock=clock)
    run_id = _resolving_gap_run(repository)
    gap_started = datetime.fromtimestamp(clock(), UTC)

    def block() -> AssessmentBlock:
        snapshot = repository.load_run(run_id).snapshot
        return read_assessment_block(repository, run_id, snapshot, retry_budget_seconds=300)

    assert block() == AssessmentBlock(blocked=False, since=None)
    clock.advance(1801)
    assert block() == AssessmentBlock(blocked=True, since=gap_started)


@pytest.mark.parametrize("enabled", [False, True])
def test_run_status_exposes_blocked_only_behind_the_flag(enabled) -> None:
    clock = FakeClock()
    repository = InMemoryChapterRunRepository(clock=clock)
    run_id = _resolving_gap_run(repository)
    clock.advance(1801)
    store = RunStore(
        pipeline_factory=ScriptedPipelineFactory(TurnKeyedPipeline()),
        repository=repository,
        content_repository=contract_content_repository(),
        assessment_blocked_enabled=enabled,
    )

    body = store.get(run_id, user_id="user_alice")

    if not enabled:
        assert "assessment" not in body
        return
    assert body["chapter"]["status"] == "RESOLVING"
    assert body["assessment"] == {
        "blocked": True,
        "blockedSince": datetime.fromtimestamp(clock() - 1801, UTC).isoformat(),
    }

