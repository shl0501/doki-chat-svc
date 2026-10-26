"""Assessment chips reuse the durable run-events claim/ack feed."""

from __future__ import annotations

import asyncio
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor

import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from fastapi.testclient import TestClient

from relationship_quest_chat.adapters.http.bounded_calls import BoundedCallRunner
from relationship_quest_chat.adapters.http.generation_sse import generation_event_frame
from relationship_quest_chat.adapters.http.run_events import create_run_events_router
from relationship_quest_chat.adapters.storage.postgres import schema
from relationship_quest_chat.adapters.storage.postgres.run_events import PostgresRunEventStore
from relationship_quest_chat.assessment_worker.loop import WorkerConfig
from relationship_quest_chat.domain.run_event import RunEventV1
from relationship_quest_chat.domain.turn_output import GenerationExecutionMode
from tests.support.generation_jobs import commit_ready_text
from tests.support.run_scenarios import postgres_contract_repository
from tests.support.settings import settings_from
from tests.support.worker_harness import (
    WORKER_TURNS,
    TurnKeyedPipeline,
    assessment_store,
    assessment_worker,
    open_run,
)

pytestmark = pytest.mark.pg

# 칩 outbox 발행은 기본 꺼짐(api-svc 소비자와 짝). 발행 경로를 보는 테스트는 켜서 넘긴다.
_PUBLISHING = WorkerConfig(batch_size=len(WORKER_TURNS), chip_run_events_publish=True)


@pytest.fixture
def chip_run(pg_clean):
    repository = postgres_contract_repository(pg_clean, run_events_enabled=False)
    pipeline = TurnKeyedPipeline()
    store = assessment_store(
        repository, pipeline, content_repository=repository.content_repository
    )
    return repository, pipeline, open_run(store)


def _commit_turn(repository, run_id, index=0):
    user, dialogue = WORKER_TURNS[index]
    job = repository.start_generation_attempt(
        run_id, f"message-{index}", user,
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=None, lease_seconds=30,
    ).job
    commit_ready_text(repository, run_id, job.job_id, job, text=dialogue)
    return job


def _chips(repository, run_id):
    return [
        event for event in repository.generation_events_after(run_id, after_event_id=0)
        if event.event_type == "assessment_ready"
    ]


def _outbox(engine):
    with engine.connect() as conn:
        return conn.execute(
            sa.select(schema.run_events).order_by(
                schema.run_events.c.available_at, schema.run_events.c.event_id
            )
        ).mappings().all()


def test_projected_chip_is_persisted_and_claimed_through_the_internal_feed(pg_clean, chip_run):
    repository, pipeline, run_id = chip_run
    job = _commit_turn(repository, run_id)
    assert assessment_worker(repository, pipeline, config=_PUBLISHING).run_once() == 1

    chip, = _chips(repository, run_id)
    sse_payload = json.loads(next(
        line.removeprefix("data: ") for line in generation_event_frame(chip).splitlines()
        if line.startswith("data: ")
    ))
    row, = _outbox(pg_clean)
    persisted = repository.load_run(run_id)
    assert row["event_kind"] == "ASSESSMENT_READY"
    assert row["run_id"] == run_id
    assert row["payload"]["affinity"] == sse_payload["affinity"]
    assert set(row["payload"]["affinity"]) == {
        "score", "target", "rulesVersion", "categoryTotals", "lastTurn",
    }
    assert row["payload"]["affinity"]["score"] == 10
    assert row["payload"]["affinity"]["target"] == 50
    assert row["payload"]["affinity"]["rulesVersion"] == "affinity-rules-v2"
    assert row["payload"]["affinity"]["lastTurn"]["topCategory"] is None
    assert row["payload"]["affinity"]["lastTurn"]["turnNo"] == 1
    assert row["payload"]["ownerId"] == persisted.user_id
    assert row["payload"]["characterUid"] == str(persisted.character_uid)
    assert row["payload"]["chapterUid"] == str(persisted.chapter_uid)
    assert row["payload"]["jobId"] == job.job_id
    assert row["payload"]["attempt"] == job.attempts
    assert row["payload"]["turnNo"] == 1
    assert row["payload"]["schemaVersion"] == 1
    assert row["payload"]["stateVersion"] == row["state_version"]
    assert row["payload"]["committedAt"] == chip.created_at.isoformat().replace("+00:00", "Z")
    unsigned = {key: value for key, value in row["payload"].items() if key != "digest"}
    canonical = json.dumps(unsigned, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    assert row["digest"] == hashlib.sha256(canonical.encode()).hexdigest()
    assert row["payload"]["digest"] == row["digest"]
    assert row["payload"]["eventId"] == row["event_id"]

    runner = BoundedCallRunner(1, max_waiters=1, wait_timeout=0.1)
    app = FastAPI()
    app.include_router(create_run_events_router(
        PostgresRunEventStore(pg_clean), internal_token=lambda: "secret", runner=runner,
    ))
    try:
        with TestClient(app) as client:
            response = client.post(
                "/internal/run-events:claim", json={"limit": 20},
                headers={"X-RQC-Internal-Token": "secret"},
            )
        assert response.status_code == 200
        claimed, = response.json()["events"]
        assert claimed["event"] == row["payload"]
        assert claimed["claimToken"]
        assert claimed["claimDeadline"].endswith("Z")
    finally:
        asyncio.run(runner.close())


def test_chip_publish_switch_off_keeps_the_sse_chip(pg_clean, chip_run):
    repository, pipeline, run_id = chip_run
    _commit_turn(repository, run_id)
    settings = settings_from({"RQC_CHIP_RUN_EVENTS_PUBLISH": "false"})
    worker = assessment_worker(repository, pipeline, config=WorkerConfig.from_settings(settings))

    assert worker.run_once() == 1

    chip, = _chips(repository, run_id)
    assert chip.payload["affinity"]["score"] == 10
    assert _outbox(pg_clean) == []


def test_same_turn_publication_is_idempotent_even_after_ack(pg_clean, chip_run):
    repository, pipeline, run_id = chip_run
    _commit_turn(repository, run_id)
    assessment_worker(
        repository, pipeline, config=WorkerConfig(chip_run_events_publish=False),
    ).run_once()
    chip, = _chips(repository, run_id)

    def publish(_):
        repository.publish_assessment_ready(run_id, turn_no=1, payload=chip.payload)
        repository.publish_assessment_run_event(run_id, turn_no=1)

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(publish, range(4)))
    original, = _outbox(pg_clean)
    publish(0)
    assert _outbox(pg_clean) == [original]
    assert len(_chips(repository, run_id)) == 1
    with pg_clean.connect() as conn:
        assert conn.scalar(sa.select(sa.func.count()).select_from(
            schema.capacity_reservations
        ).where(schema.capacity_reservations.c.scope == "generation_delivery")) == 1

    store = PostgresRunEventStore(pg_clean)
    claimed, = store.claim()
    assert store.ack(claimed.reference())
    publish(0)
    assert _outbox(pg_clean) == []
    with pg_clean.connect() as conn:
        assert conn.scalar(sa.select(schema.capacity_counters.c.used).where(
            schema.capacity_counters.c.scope == "generation_delivery"
        )) == 0


def test_no_outbox_chip_is_published_before_the_sse_chip(pg_clean, chip_run):
    repository, _pipeline, run_id = chip_run
    _commit_turn(repository, run_id)

    repository.publish_assessment_run_event(run_id, turn_no=1)

    assert _outbox(pg_clean) == []


def test_chips_are_fifo_and_do_not_wait_for_a_run_state_predecessor(pg_clean, chip_run):
    repository, pipeline, run_id = chip_run
    persisted = repository.load_run(run_id)
    store = PostgresRunEventStore(pg_clean)

    def state(version):
        return RunEventV1.create(dict(
            eventId=f"state:{version}", eventKind="RUN_STATE", schemaVersion=1,
            ownerId=persisted.user_id, runId=run_id,
            characterUid=str(persisted.character_uid), chapterUid=str(persisted.chapter_uid),
            stateVersion=version, committedAt="2026-09-18T00:00:00Z",
            admissionClosed=False, status="ACTIVE", turnLimit=None, usedTurns=version,
            assessedThroughTurn=0, cutoffTurn=None, contentRef="release",
        ))

    with pg_clean.begin() as conn:
        store.persist_state(conn, state(0))
    predecessor, = store.claim()
    with pg_clean.begin() as conn:
        store.persist_state(conn, state(1))

    worker = assessment_worker(repository, pipeline, config=_PUBLISHING)
    for index in range(2):
        _commit_turn(repository, run_id, index)
        assert worker.run_once() == 1

    chips = store.claim()
    assert [item.event.to_wire()["eventKind"] for item in chips] == [
        "ASSESSMENT_READY", "ASSESSMENT_READY",
    ]
    assert [item.event.to_wire()["turnNo"] for item in chips] == [1, 2]
    assert chips[1].event.to_wire()["affinity"]["score"] == 20
    assert chips[1].event.to_wire()["affinity"]["lastTurn"]["turnTotal"] == 10
    assert store.claim() == ()
    assert store.ack(predecessor.reference())
    successor, = store.claim()
    assert successor.event.to_wire()["eventKind"] == "RUN_STATE"
    assert successor.event.to_wire()["stateVersion"] == 1
