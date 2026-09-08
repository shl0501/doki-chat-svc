"""Committed result reads remain coherent while another process retries."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.postgres import schema
from relationship_quest_chat.adapters.storage.postgres.repository import (
    PostgresChapterRunRepository,
)
from tests.test_split_run_repository_contract import _created, postgres_contract_repository
from tests.test_turn_output_repository_contract import _commit_ready, _start_inline

pytestmark = pytest.mark.pg


def test_generation_result_retains_source_timestamp_and_committed_segments(pg_clean):
    repository = postgres_contract_repository(pg_clean)
    _created(repository, "result-read")
    job = _start_inline(repository, "result-read", "message-1").job
    _commit_ready(repository, "result-read", job.job_id, job, text="stored reply")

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
    _created(repository, "result-race")
    job = _start_inline(repository, "result-race", "message-1").job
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
                retry_future = pool.submit(_start_inline, writer, "result-race", "message-1")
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
