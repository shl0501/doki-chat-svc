"""Projection gap: retry backoff, throttled `assessment.projected` and a stuck alert (LLD-B 3장)."""

from __future__ import annotations

import json
import logging

import pytest

from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
from relationship_quest_chat.assessment_worker.loop import WorkerConfig
from relationship_quest_chat.domain.relationship.models import RelationshipAxis
from tests.support.assessment_results import stored_assessment_result
from tests.support.clock import FakeClock
from tests.support.scripted_pipeline import simple_assessment
from tests.support.worker_harness import (
    WORKER_TURNS,
    TurnKeyedPipeline,
    assessment_store,
    assessment_worker,
    open_run,
)

LOGGER_NAME = "relationship_quest_chat.assessment_worker"


def _gap_run(repository):
    """Turn 1 FAILED and turn 2 stored, the shape of the stuck production run."""

    pipeline = TurnKeyedPipeline()
    store = assessment_store(repository, pipeline)
    run_id = open_run(store)
    for user_message, _ in WORKER_TURNS[:2]:
        store.send_message(run_id, user_message)
    jobs = {job.turn_no: job for job in repository.claim_assessment_jobs(batch=2, lease_seconds=30)}
    repository.fail_assessment_job(
        run_id, 1, retry_delay_seconds=None, claim_version=jobs[1].claim_version
    )
    second = jobs[2]
    result = stored_assessment_result(
        repository,
        second,
        simple_assessment("RESPECTFUL_CURIOSITY", RelationshipAxis.FAMILIARITY),
        input_fingerprint=f"{2:064x}",
    )
    repository.store_claimed_assessment_result(
        run_id, result=result, claim_version=second.claim_version
    )
    return run_id, pipeline


def _events(caplog, name):
    events = []
    for record in caplog.records:
        if record.name != LOGGER_NAME:
            continue
        try:
            payload = json.loads(record.getMessage())
        except ValueError:
            continue
        if payload.get("event") == name:
            events.append(payload)
    return events


@pytest.mark.parametrize("gap_backoff", [False, True])
def test_stuck_gap_logs_progress_markers_and_one_alert(caplog, gap_backoff) -> None:
    clock = FakeClock()
    repository = InMemoryChapterRunRepository(clock=clock)
    run_id, pipeline = _gap_run(repository)
    worker = assessment_worker(
        repository, pipeline, config=WorkerConfig(projection_gap_backoff=gap_backoff)
    )
    attempts = 60 if gap_backoff else 10
    with caplog.at_level(logging.INFO, logger=LOGGER_NAME):
        for _ in range(attempts):
            assert worker._project_batch() == 1
            clock.now = repository._assessment_projection_jobs[run_id].next_retry_at

    projected = _events(caplog, "assessment.projected")
    stuck = _events(caplog, "assessment.projection_gap_stuck")
    assert all(event["runId"] == run_id and event["retryable"] for event in projected)
    if not gap_backoff:
        assert len(projected) == attempts
        assert stuck == []
        return
    # streak 1 and 60 only; about 54 minutes passed, so the 30 minute alert fired once.
    assert [event["gapStreak"] for event in projected] == [1, 60]
    assert len(stuck) == 1
    assert stuck[0]["turnNo"] == 0
    assert stuck[0]["gapSeconds"] >= 1800
    assert pipeline.assess_calls == []

