"""Committed result reads remain coherent while another process retries."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.http.service import RunStore
from relationship_quest_chat.adapters.storage.postgres import schema
from relationship_quest_chat.adapters.storage.postgres.repository import (
    PostgresChapterRunRepository,
)
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.domain.turn_output import TextSegment
from tests.support.generation_jobs import commit_ready_text, start_inline_attempt
from tests.support.run_scenarios import created_run, postgres_contract_repository
from tests.support.scripted_pipeline import ScriptedPipeline, ScriptedPipelineFactory

pytestmark = pytest.mark.pg


def test_cold_generation_result_completes_with_a_single_connection_pool(pg_clean):
    """Catch result GET holding one connection while whole-run content needs another."""

    repository = postgres_contract_repository(pg_clean)
    created_run(repository, "result-single-connection", user_id="owner-a")
    job = start_inline_attempt(repository, "result-single-connection", "message-1").job
    commit_ready_text(
        repository,
        "result-single-connection",
        job.job_id,
        job,
        text="stored reply",
    )
    engine = sa.create_engine(
        pg_clean.url,
        pool_size=1,
        max_overflow=0,
        pool_timeout=0.1,
    )
    checkouts = 0

    @sa.event.listens_for(engine, "checkout")
    def count_checkout(*_args):
        nonlocal checkouts
        checkouts += 1

    bounded_repository = PostgresChapterRunRepository(engine)
    store = RunStore(
        pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()),
        content_repository=bounded_repository.content_repository,
        repository=bounded_repository,
    )
    try:
        result = store.generation_result(
            "result-single-connection", "message-1", user_id="owner-a"
        )
    finally:
        engine.dispose()

    assert result["status"] == "ready"
    assert result["terminal"]["data"]["segments"][0]["text"] == "stored reply"
    assert checkouts == 1


def test_generation_result_does_not_wait_for_run_or_aggregate_write_locks(pg_clean):
    """Catch the thin GET taking a shared lock on the hydrated aggregate scope."""

    repository = postgres_contract_repository(pg_clean)
    run_id = "result-unrelated-locks"
    created_run(repository, run_id, user_id="owner-a")
    start_inline_attempt(repository, run_id, "message-1")
    read_engine = sa.create_engine(pg_clean.url)
    reader = PostgresChapterRunRepository(read_engine)
    holder = pg_clean.connect()
    transaction = holder.begin()
    holder.execute(
        sa.select(schema.chapter_runs.c.id)
        .where(schema.chapter_runs.c.id == run_id)
        .with_for_update()
    ).one()
    holder.execute(
        sa.select(schema.chapter_run_aggregate.c.run_id)
        .where(schema.chapter_run_aggregate.c.run_id == run_id)
        .with_for_update()
    ).one()
    pool = ThreadPoolExecutor(max_workers=1)
    future = pool.submit(
        reader.generation_result_for_message,
        run_id,
        "message-1",
        user_id="owner-a",
    )
    try:
        result = future.result(timeout=5)
    finally:
        transaction.rollback()
        holder.close()
        pool.shutdown(wait=True)
        read_engine.dispose()

    assert result is not None
    assert result.job.run_id == run_id
    assert result.terminal is None


def test_generation_result_retains_source_timestamp_and_committed_segments(pg_clean):
    repository = postgres_contract_repository(pg_clean)
    created_run(repository, "result-read")
    job = start_inline_attempt(repository, "result-read", "message-1").job
    commit_ready_text(repository, "result-read", job.job_id, job, text="stored reply")

    first = repository.generation_result_for_message("result-read", "message-1")
    second = PostgresChapterRunRepository(pg_clean).generation_result_for_message(
        "result-read", "message-1"
    )
    with pg_clean.connect() as connection:
        stored_time = connection.scalar(
            sa.select(schema.generation_events.c.created_at).where(
                schema.generation_events.c.event_id == first.terminal.event_id
            )
        )
    assert first == second
    assert first.terminal.created_at == stored_time
    assert first.job.user_text == "hello"
    assert first.terminal.payload["segments"][0]["text"] == "stored reply"


def test_retry_cannot_change_attempt_between_job_and_terminal_read(pg_clean):
    repository = postgres_contract_repository(pg_clean)
    created_run(repository, "result-race")
    job = start_inline_attempt(repository, "result-race", "message-1").job
    repository.fail_generation(
        job.job_id, error_code="TIMEOUT", retryable=True, message="",
        claim_attempt=job.attempts,
    )
    read_engine = sa.create_engine(pg_clean.url)
    retry_engine = sa.create_engine(pg_clean.url)
    reader = PostgresChapterRunRepository(read_engine)
    writer = PostgresChapterRunRepository(retry_engine)
    read_locked, retry_attempted = Event(), Event()

    def hold_read(_conn, _cursor, statement, _parameters, _context, _executemany):
        if "generation_jobs" in statement and "FOR SHARE" in statement:
            read_locked.set()
            assert retry_attempted.wait(timeout=5)

    def observe_retry(_conn, _cursor, statement, _parameters, _context, _executemany):
        if "generation_jobs" in statement and "FOR UPDATE" in statement:
            retry_attempted.set()

    sa.event.listen(read_engine, "after_cursor_execute", hold_read)
    sa.event.listen(retry_engine, "before_cursor_execute", observe_retry)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            snapshot_future = pool.submit(
                reader.generation_result_for_message, "result-race", "message-1"
            )
            try:
                assert read_locked.wait(timeout=5)
                retry_future = pool.submit(start_inline_attempt, writer, "result-race", "message-1")
                snapshot = snapshot_future.result(timeout=5)
                retried = retry_future.result(timeout=5)
            finally:
                retry_attempted.set()
    finally:
        read_engine.dispose()
        retry_engine.dispose()

    assert snapshot.job.attempts == snapshot.terminal.payload["attempt"] == 1
    assert snapshot.terminal.event_type == "failed"
    assert retried.job.attempts == 2
    current = repository.generation_result_for_message("result-race", "message-1")
    assert current.job.attempts == 2
    assert current.terminal is None


def test_generation_commit_cannot_split_job_and_terminal_read(pg_clean):
    repository = postgres_contract_repository(pg_clean)
    created_run(repository, "result-commit-race")
    job = start_inline_attempt(repository, "result-commit-race", "message-1").job
    before = repository.load_run("result-commit-race")
    after = ChapterRuntime().commit_dialogue(
        before.snapshot,
        user_message=job.user_text,
        character_dialogue="committed reply",
    )
    read_engine = sa.create_engine(pg_clean.url)
    commit_engine = sa.create_engine(pg_clean.url)
    reader = PostgresChapterRunRepository(read_engine)
    writer = PostgresChapterRunRepository(commit_engine)
    read_locked, commit_attempted = Event(), Event()

    def hold_read(_conn, _cursor, statement, _parameters, _context, _executemany):
        if "generation_jobs" in statement and "FOR SHARE" in statement:
            read_locked.set()
            assert commit_attempted.wait(timeout=5)

    def observe_commit(_conn, _cursor, statement, _parameters, _context, _executemany):
        if "generation_jobs" in statement and "FOR UPDATE" in statement:
            commit_attempted.set()

    sa.event.listen(read_engine, "after_cursor_execute", hold_read)
    sa.event.listen(commit_engine, "before_cursor_execute", observe_commit)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            snapshot_future = pool.submit(
                reader.generation_result_for_message,
                "result-commit-race",
                "message-1",
            )
            try:
                assert read_locked.wait(timeout=5)
                commit_future = pool.submit(
                    writer.commit_generation_text,
                    job.job_id,
                    before=before.snapshot,
                    after=after,
                    expected_state_version=before.state_version,
                    claim_attempt=job.attempts,
                    segments=(TextSegment("segment-1", "committed reply"),),
                )
                snapshot = snapshot_future.result(timeout=5)
                committed = commit_future.result(timeout=5)
            finally:
                commit_attempted.set()
    finally:
        read_engine.dispose()
        commit_engine.dispose()

    assert snapshot.job.attempts == 1
    assert snapshot.terminal is None
    assert committed.output_ready.event_type == "output_ready"
    current = repository.generation_result_for_message(
        "result-commit-race", "message-1"
    )
    assert current.job.attempts == current.terminal.payload["attempt"] == 1
    assert current.terminal.event_type == "output_ready"
