from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Callable
from threading import Barrier

import psycopg.errors
import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.postgres import schema
from relationship_quest_chat.adapters.storage.postgres.repository import (
    PostgresTerminalDeliveryRepository,
)
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.domain.turn_output import (
    GenerationExecutionMode,
    TerminalDeliveryStatus,
    TextSegment,
)
from relationship_quest_chat.ports.chapter_run_repository import StaleGenerationClaim
from tests.test_split_run_repository_contract import _created, postgres_contract_repository

pytestmark = pytest.mark.pg


def _enqueue_output(repository, run_id: str, message_id: str) -> int:
    started = repository.start_generation_attempt(
        run_id,
        message_id,
        f"user text {message_id}",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=f"client-{message_id}",
        lease_seconds=30,
    )
    before = repository.load_run(run_id)
    after = ChapterRuntime().commit_dialogue(
        before.snapshot,
        user_message=f"user text {message_id}",
        character_dialogue=f"character text {message_id}",
    )
    committed = repository.commit_generation_text(
        started.job.job_id,
        before=before.snapshot,
        after=after,
        expected_state_version=before.state_version,
        claim_attempt=started.job.attempts,
        segments=(TextSegment("segment-0", f"character text {message_id}"),),
    )
    return committed.output_ready.event_id


def _seed_lanes(pg_clean) -> tuple[list[int], int]:
    repository = postgres_contract_repository(pg_clean)
    _created(repository, "run-ordered-u1", user_id="ordered-u1")
    _created(repository, "run-ordered-u2", user_id="ordered-u2")
    u1_events = [
        _enqueue_output(repository, "run-ordered-u1", "u1-first"),
        _enqueue_output(repository, "run-ordered-u1", "u1-second"),
    ]
    u2_event = _enqueue_output(repository, "run-ordered-u2", "u2-first")
    return u1_events, u2_event


def _row(pg_clean, event_id: int):
    with pg_clean.connect() as conn:
        return (
            conn.execute(
                sa.select(schema.terminal_delivery_jobs).where(
                    schema.terminal_delivery_jobs.c.event_id == event_id
                )
            )
            .mappings()
            .one()
        )


def test_claims_only_oldest_unresolved_event_per_user(pg_clean) -> None:
    u1_events, u2_event = _seed_lanes(pg_clean)
    repositories = (
        PostgresTerminalDeliveryRepository(pg_clean),
        PostgresTerminalDeliveryRepository(pg_clean),
    )
    start = Barrier(len(repositories))

    def claim(repository):
        start.wait(timeout=5)
        return repository.claim_terminal_delivery_jobs(batch=10, lease_seconds=30)

    async def claim_concurrently():
        return await asyncio.gather(
            *(asyncio.to_thread(claim, repository) for repository in repositories)
        )

    claimed_batches = asyncio.run(claim_concurrently())
    claimed = tuple(job for batch in claimed_batches for job in batch)
    claimed_id_counts = Counter(job.event_id for job in claimed)

    assert len(claimed) == 2
    assert claimed_id_counts == Counter({u1_events[0]: 1, u2_event: 1})
    assert u1_events[1] not in claimed_id_counts


def test_next_user_event_waits_for_retrying_head(pg_clean) -> None:
    u1_events, u2_event = _seed_lanes(pg_clean)
    outbox = PostgresTerminalDeliveryRepository(pg_clean)
    claimed = outbox.claim_terminal_delivery_jobs(batch=1, lease_seconds=30)
    assert [job.event_id for job in claimed] == [u1_events[0]]

    outbox.retry_terminal_delivery_job(
        claimed[0].event_id,
        claim_version=claimed[0].claim_version,
        error_code="RETRYABLE",
        last_http_status=503,
        retry_delay_seconds=60,
    )
    assert _row(pg_clean, u1_events[0])["last_http_status"] == 503

    assert {
        job.event_id
        for job in outbox.claim_terminal_delivery_jobs(batch=10, lease_seconds=30)
    } == {u2_event}
    assert _row(pg_clean, u1_events[1])["status"] == TerminalDeliveryStatus.PENDING.value


def test_dead_head_unblocks_next_event(pg_clean) -> None:
    u1_events, _ = _seed_lanes(pg_clean)
    outbox = PostgresTerminalDeliveryRepository(pg_clean)
    claimed = outbox.claim_terminal_delivery_jobs(batch=1, lease_seconds=30)
    assert [job.event_id for job in claimed] == [u1_events[0]]

    outbox.dead_letter_terminal_delivery_job(
        claimed[0].event_id,
        claim_version=claimed[0].claim_version,
        error_code="PERMANENT",
        last_http_status=422,
    )
    assert _row(pg_clean, u1_events[0])["last_http_status"] == 422

    next_claims = outbox.claim_terminal_delivery_jobs(batch=10, lease_seconds=30)
    assert u1_events[1] in {job.event_id for job in next_claims}


def test_stale_claim_version_cannot_complete_retry_or_dead_letter(pg_clean) -> None:
    u1_events, _ = _seed_lanes(pg_clean)
    outbox = PostgresTerminalDeliveryRepository(pg_clean)
    job = outbox.claim_terminal_delivery_jobs(batch=1, lease_seconds=30)[0]
    assert job.event_id == u1_events[0]

    transitions: tuple[tuple[Callable[..., None], dict[str, object]], ...] = (
        (outbox.complete_terminal_delivery, {}),
        (
            outbox.retry_terminal_delivery_job,
            {"error_code": "RETRYABLE", "retry_delay_seconds": 1},
        ),
        (outbox.dead_letter_terminal_delivery_job, {"error_code": "PERMANENT"}),
    )
    for transition, kwargs in transitions:
        with pytest.raises(StaleGenerationClaim):
            transition(job.event_id, claim_version=job.claim_version - 1, **kwargs)
        current = _row(pg_clean, job.event_id)
        assert current["status"] == TerminalDeliveryStatus.RUNNING.value
        assert current["claim_version"] == job.claim_version


def test_queue_snapshot_reports_lane_health(pg_clean) -> None:
    u1_events, u2_event = _seed_lanes(pg_clean)
    repository = postgres_contract_repository(pg_clean)
    _created(repository, "run-ordered-u3", user_id="ordered-u3")
    u3_event = _enqueue_output(repository, "run-ordered-u3", "u3-first")
    jobs = schema.terminal_delivery_jobs
    with pg_clean.begin() as conn:
        conn.execute(
            sa.update(jobs)
            .where(jobs.c.event_id == u1_events[0])
            .values(created_at=sa.func.now() - sa.text("interval '120 seconds'"))
        )
        conn.execute(
            sa.update(jobs)
            .where(jobs.c.event_id == u1_events[1])
            .values(created_at=sa.func.now() - sa.text("interval '90 seconds'"))
        )
        conn.execute(
            sa.update(jobs)
            .where(jobs.c.event_id == u2_event)
            .values(created_at=sa.func.now() - sa.text("interval '60 seconds'"))
        )
        conn.execute(
            sa.update(jobs)
            .where(jobs.c.event_id == u3_event)
            .values(created_at=sa.func.now() - sa.text("interval '30 seconds'"))
        )

    outbox = PostgresTerminalDeliveryRepository(pg_clean)
    active = outbox.claim_terminal_delivery_jobs(batch=1, lease_seconds=30)
    assert [job.event_id for job in active] == [u1_events[0]]

    snapshot = outbox.terminal_delivery_queue_snapshot()

    assert snapshot.pending_count == 3
    assert snapshot.ready_lane_count == 2
    assert snapshot.active_lane_count == 1
    assert snapshot.oldest_unresolved_age_seconds == pytest.approx(120, abs=5)
    assert snapshot.oldest_blocked_lane_age_seconds == pytest.approx(120, abs=5)


def test_database_allows_one_running_delivery_per_user(pg_clean) -> None:
    """`uq_terminal_delivery_running_user` — 사용자 레인당 RUNNING 은 하나다.

    claim 쿼리가 레인 순서를 지키는 것과 별개로, DB 가 두 번째 RUNNING 을 거부해야 두 워커가
    같은 레인을 동시에 잡는 일이 구조적으로 없다. compare_metadata 는 partial index 의 술어를
    비교하지 않으므로 술어(`status = 'RUNNING'`)는 여기서 위반 행으로 확인한다.
    """

    u1_events, u2_event = _seed_lanes(pg_clean)
    jobs = schema.terminal_delivery_jobs

    def set_status(conn: sa.Connection, event_id: int, status: str) -> None:
        conn.execute(sa.update(jobs).where(jobs.c.event_id == event_id).values(status=status))

    with pg_clean.begin() as conn:
        set_status(conn, u1_events[0], "RUNNING")
        # 다른 사용자의 레인은 독립이다.
        set_status(conn, u2_event, "RUNNING")

        with pytest.raises(sa.exc.IntegrityError) as error:
            with conn.begin_nested():
                set_status(conn, u1_events[1], "RUNNING")
        assert isinstance(error.value.orig, psycopg.errors.UniqueViolation)

        # 술어가 RUNNING 에만 걸리므로 앞 잡이 끝나면 레인이 이어진다.
        set_status(conn, u1_events[0], "DONE")
        set_status(conn, u1_events[1], "RUNNING")
