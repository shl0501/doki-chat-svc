from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Event

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.postgres import schema
from relationship_quest_chat.adapters.storage.postgres.repository import (
    PostgresChapterRunRepository,
)
from relationship_quest_chat.domain.turn_output import GenerationExecutionMode
from relationship_quest_chat.ports.chapter_run_repository import (
    CanonicalResultsConflict,
    CanonicalResultsTooLarge,
    CanonicalResultsUnavailable,
    GenerationReference,
)
from tests.test_split_run_repository_contract import _created, postgres_contract_repository
from tests.test_turn_output_repository_contract import _commit_ready

pytestmark = pytest.mark.pg


def _ready_reference(repository, run_id: str, message_id: str, index: int = 1):
    job = repository.start_generation_attempt(
        run_id,
        message_id,
        f'user "한글😀" {index}',
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=None,
        lease_seconds=30,
    ).job
    _commit_ready(
        repository,
        run_id,
        job.job_id,
        job,
        text=f"stored reply {index}\ncontrol",
    )
    return GenerationReference(
        run_id=run_id,
        client_message_id=message_id,
        generation_job_id=job.job_id,
        attempt=job.attempts,
        terminal_event_id=repository.generation_result_for_message(
            run_id, message_id
        ).terminal.event_id,
        execution_mode=GenerationExecutionMode.INLINE,
    )


def test_postgres_batch_returns_twenty_exact_results_in_order(pg_clean) -> None:
    repository = postgres_contract_repository(pg_clean)
    _created(repository, "batch-twenty", user_id="owner-a")
    seeded: list[GenerationReference] = []
    with pg_clean.begin() as connection:
        for index in range(1, 21):
            job_id = f"batch-job-{index}"
            connection.execute(
                schema.generation_jobs.insert().values(
                    job_id=job_id,
                    run_id="batch-twenty",
                    turn_no=index,
                    client_message_id=f"message-{index}",
                    user_text=f'user "한글😀" {index}',
                    status="READY",
                    attempts=index,
                    execution_mode="inline",
                )
            )
            event_id = connection.scalar(
                schema.generation_events.insert()
                .values(
                    job_id=job_id,
                    run_id="batch-twenty",
                    turn_no=index,
                    event_type="output_ready",
                    payload={
                        "attempt": index,
                        "turnNo": index,
                        "segments": [{"text": f"stored reply {index}\ncontrol"}],
                    },
                )
                .returning(schema.generation_events.c.event_id)
            )
            seeded.append(
                GenerationReference(
                    run_id="batch-twenty",
                    client_message_id=f"message-{index}",
                    generation_job_id=job_id,
                    attempt=index,
                    terminal_event_id=event_id,
                    execution_mode=GenerationExecutionMode.INLINE,
                )
            )
    references = tuple(seeded)

    selects = 0

    def count_select(_conn, _cursor, statement, _params, _context, _many):
        nonlocal selects
        if statement.lstrip().upper().startswith("SELECT"):
            selects += 1

    sa.event.listen(pg_clean, "before_cursor_execute", count_select)
    try:
        results = repository.canonical_generation_results(
            references,
            user_id="owner-a",
            deadline_monotonic=time.monotonic() + 3,
        )
    finally:
        sa.event.remove(pg_clean, "before_cursor_execute", count_select)

    assert tuple(result.reference for result in results) == references
    assert [result.body["userMessage"] for result in results] == [
        f'user "한글😀" {index}' for index in range(1, 21)
    ]
    assert all(result.body["status"] == "ready" for result in results)
    assert selects == 2


def test_postgres_batch_accepts_past_worker_result_and_maximum_user_text(pg_clean) -> None:
    repository = postgres_contract_repository(pg_clean)
    _created(repository, "batch-worker", user_id="owner-a")
    user_text = ('"\\\n한😀' * 800)[:4000]
    job = repository.start_generation_attempt(
        "batch-worker",
        "message-1",
        user_text,
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=None,
        lease_seconds=30,
    ).job
    _commit_ready(repository, "batch-worker", job.job_id, job, text='reply "한글😀"\n')
    snapshot = repository.generation_result_for_message("batch-worker", "message-1")
    with pg_clean.begin() as connection:
        connection.execute(
            schema.generation_jobs.update()
            .where(schema.generation_jobs.c.job_id == job.job_id)
            .values(execution_mode="worker")
        )
    reference = GenerationReference(
        run_id=job.run_id,
        client_message_id=job.client_message_id,
        generation_job_id=job.job_id,
        attempt=job.attempts,
        terminal_event_id=snapshot.terminal.event_id,
        execution_mode=GenerationExecutionMode.WORKER,
    )

    result = repository.canonical_generation_results(
        (reference,),
        user_id="owner-a",
        deadline_monotonic=time.monotonic() + 2,
    )[0]

    assert result.body["userMessage"] == user_text
    assert result.body["executionMode"] == "worker"
    assert (
        len(json.dumps(result.body, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        <= 48 * 1024
    )


def test_postgres_batch_rejects_a_nonready_current_result(pg_clean) -> None:
    repository = postgres_contract_repository(pg_clean)
    _created(repository, "batch-nonready", user_id="owner-a")
    reference = _ready_reference(repository, "batch-nonready", "message-1")
    with pg_clean.begin() as connection:
        connection.execute(
            schema.generation_jobs.update()
            .where(schema.generation_jobs.c.job_id == reference.generation_job_id)
            .values(status="FAILED", last_error_code="TIMEOUT", last_error_retryable=True)
        )

    with pytest.raises(CanonicalResultsConflict):
        repository.canonical_generation_results(
            (reference,),
            user_id="owner-a",
            deadline_monotonic=time.monotonic() + 2,
        )


@pytest.mark.parametrize(
    "mutation",
    [
        lambda ref: replace(ref, generation_job_id="wrong-job"),
        lambda ref: replace(ref, client_message_id="wrong-message"),
        lambda ref: replace(ref, attempt=ref.attempt + 1),
        lambda ref: replace(ref, terminal_event_id=ref.terminal_event_id + 1),
        lambda ref: replace(ref, execution_mode=GenerationExecutionMode.WORKER),
    ],
)
def test_postgres_batch_rejects_every_identity_mismatch(pg_clean, mutation) -> None:
    repository = postgres_contract_repository(pg_clean)
    _created(repository, "batch-mismatch", user_id="owner-a")
    reference = _ready_reference(repository, "batch-mismatch", "message-1")

    error = (
        CanonicalResultsUnavailable
        if mutation(reference).client_message_id == "wrong-message"
        else CanonicalResultsConflict
    )
    with pytest.raises(error):
        repository.canonical_generation_results(
            (mutation(reference),),
            user_id="owner-a",
            deadline_monotonic=time.monotonic() + 2,
        )


def test_postgres_batch_hides_foreign_and_missing_results_with_same_error(pg_clean) -> None:
    repository = postgres_contract_repository(pg_clean)
    _created(repository, "batch-private", user_id="owner-a")
    reference = _ready_reference(repository, "batch-private", "message-1")

    for user_id, candidate in [
        ("owner-b", reference),
        ("owner-a", replace(reference, run_id="missing-run")),
    ]:
        with pytest.raises(CanonicalResultsUnavailable):
            repository.canonical_generation_results(
                (candidate,),
                user_id=user_id,
                deadline_monotonic=time.monotonic() + 2,
            )


def test_postgres_batch_returns_nothing_when_a_later_reference_is_missing(pg_clean) -> None:
    repository = postgres_contract_repository(pg_clean)
    _created(repository, "batch-atomic", user_id="owner-a")
    valid = _ready_reference(repository, "batch-atomic", "message-1")
    missing = replace(valid, client_message_id="missing")

    with pytest.raises(CanonicalResultsUnavailable):
        repository.canonical_generation_results(
            (valid, missing),
            user_id="owner-a",
            deadline_monotonic=time.monotonic() + 2,
        )


def test_postgres_oversize_is_rejected_before_payload_select(pg_clean) -> None:
    repository = postgres_contract_repository(pg_clean)
    _created(repository, "batch-large", user_id="owner-a")
    reference = _ready_reference(repository, "batch-large", "message-1")
    with pg_clean.begin() as connection:
        connection.execute(
            schema.generation_events.update()
            .where(schema.generation_events.c.event_id == reference.terminal_event_id)
            .values(payload={"attempt": 1, "segments": [{"text": "가" * 60_000}]})
        )
    selects = 0

    def count_select(_conn, _cursor, statement, _params, _context, _many):
        nonlocal selects
        if statement.lstrip().upper().startswith("SELECT"):
            selects += 1

    sa.event.listen(pg_clean, "before_cursor_execute", count_select)
    try:
        with pytest.raises(CanonicalResultsTooLarge):
            repository.canonical_generation_results(
                (reference,),
                user_id="owner-a",
                deadline_monotonic=time.monotonic() + 2,
            )
    finally:
        sa.event.remove(pg_clean, "before_cursor_execute", count_select)

    assert selects == 1


def test_postgres_batch_uses_one_repeatable_read_snapshot(pg_clean) -> None:
    repository = postgres_contract_repository(pg_clean)
    _created(repository, "batch-snapshot", user_id="owner-a")
    reference = _ready_reference(repository, "batch-snapshot", "message-1")
    read_engine = sa.create_engine(pg_clean.url)
    reader = PostgresChapterRunRepository(read_engine)
    first_query_done = Event()
    writer_done = Event()
    select_count = 0

    def pause_after_metadata(_conn, _cursor, statement, _params, _context, _many):
        nonlocal select_count
        if statement.lstrip().upper().startswith("SELECT"):
            select_count += 1
            if select_count == 1:
                first_query_done.set()
                assert writer_done.wait(timeout=5)

    sa.event.listen(read_engine, "after_cursor_execute", pause_after_metadata)

    def replace_current_attempt() -> None:
        assert first_query_done.wait(timeout=5)
        with pg_clean.begin() as connection:
            connection.execute(
                schema.generation_jobs.update()
                .where(schema.generation_jobs.c.job_id == reference.generation_job_id)
                .values(attempts=2)
            )
            connection.execute(
                schema.generation_events.insert().values(
                    job_id=reference.generation_job_id,
                    run_id=reference.run_id,
                    turn_no=1,
                    event_type="output_ready",
                    payload={"attempt": 2, "turnNo": 1, "segments": []},
                )
            )
        writer_done.set()

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            writer = pool.submit(replace_current_attempt)
            result = reader.canonical_generation_results(
                (reference,),
                user_id="owner-a",
                deadline_monotonic=time.monotonic() + 5,
            )
            writer.result(timeout=5)
    finally:
        writer_done.set()
        sa.event.remove(read_engine, "after_cursor_execute", pause_after_metadata)
        read_engine.dispose()

    assert result[0].body["attempt"] == 1
    assert result[0].body["terminal"]["eventId"] == reference.terminal_event_id


def test_postgres_batch_does_not_wait_for_run_lock(pg_clean) -> None:
    repository = postgres_contract_repository(pg_clean)
    _created(repository, "batch-unlocked", user_id="owner-a")
    reference = _ready_reference(repository, "batch-unlocked", "message-1")
    holder = pg_clean.connect()
    transaction = holder.begin()
    holder.execute(
        sa.select(schema.chapter_runs.c.id)
        .where(schema.chapter_runs.c.id == reference.run_id)
        .with_for_update()
    ).one()
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(
                repository.canonical_generation_results,
                (reference,),
                user_id="owner-a",
                deadline_monotonic=time.monotonic() + 2,
            ).result(timeout=2)
    finally:
        transaction.rollback()
        holder.close()

    assert result[0].reference == reference


def _failed_committed_reference(engine):
    from relationship_quest_chat.domain.turn_output import TextSegment

    repository = postgres_contract_repository(engine)
    runtime, before, version = _created(repository, "failed-committed", user_id="owner-a")
    writer = PostgresChapterRunRepository(engine, run_events_enabled=True)
    started = writer.start_generation_attempt(
        "failed-committed",
        "message",
        "hello",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=None,
        lease_seconds=30,
    )
    after = runtime.commit_dialogue(
        before, user_message="hello", character_dialogue="committed words"
    )
    writer.project_generation_text(
        started.job.job_id,
        before=before,
        after=after,
        expected_state_version=version,
        claim_attempt=1,
        segments=(TextSegment("segment-1", "committed words"),),
    )
    failed = writer.fail_generation(
        started.job.job_id,
        error_code="OUTPUT_INTERRUPTED",
        retryable=True,
        message="",
        claim_attempt=1,
    )
    ref = GenerationReference(
        run_id="failed-committed",
        client_message_id="message",
        generation_job_id=started.job.job_id,
        attempt=1,
        terminal_event_id=failed.event_id,
        execution_mode=GenerationExecutionMode.INLINE,
    )
    return writer, ref, failed


def test_failed_committed_batch_hydrates_exact_original_dialogue_and_cannot_retry(pg_clean):
    from relationship_quest_chat.application.canonical_generation_read import (
        CanonicalGenerationRead,
    )
    from relationship_quest_chat.ports.chapter_run_repository import TurnSuperseded

    writer, ref, failed = _failed_committed_reference(pg_clean)
    body = CanonicalGenerationRead(writer).read(
        (ref,), user_id="owner-a", deadline_monotonic=time.monotonic() + 2
    )[0]
    assert body["status"] == "failed"
    assert body["terminal"]["eventType"] == "failed"
    assert body["terminal"]["data"]["committedTurnNo"] == 1
    assert body["terminal"]["data"]["segments"] == [
        {"segmentId": "segment-1", "text": "committed words"}
    ]
    assert body["terminal"]["data"]["runEvent"] == failed.payload["runEvent"]
    with pytest.raises(TurnSuperseded):
        writer.start_generation_attempt(
            "failed-committed",
            "message",
            "hello",
            execution_mode=GenerationExecutionMode.INLINE,
            tts_client_id=None,
            lease_seconds=30,
            target_attempt=2,
        )
    assert writer.generation_result_for_message("failed-committed", "message").job.attempts == 1


@pytest.mark.parametrize("mutation", ["owner", "job", "attempt", "terminal"])
def test_failed_committed_batch_preserves_identity_fences(pg_clean, mutation):
    writer, ref, _ = _failed_committed_reference(pg_clean)
    owner = "owner-a"
    if mutation == "owner":
        owner = "owner-b"
    elif mutation == "job":
        ref = replace(ref, generation_job_id="different")
    elif mutation == "attempt":
        ref = replace(ref, attempt=2)
    else:
        ref = replace(ref, terminal_event_id=ref.terminal_event_id + 1)
    with pytest.raises((CanonicalResultsConflict, CanonicalResultsUnavailable)):
        writer.canonical_generation_results(
            (ref,), user_id=owner, deadline_monotonic=time.monotonic() + 2
        )


def test_failed_committed_oversize_rejected_before_dialogue_hydration(pg_clean):
    writer, ref, _ = _failed_committed_reference(pg_clean)
    with pg_clean.begin() as conn:
        conn.execute(
            schema.generation_jobs.update()
            .where(schema.generation_jobs.c.job_id == ref.generation_job_id)
            .values(committed_segments=[{"segmentId": "s", "text": "한" * 60_000}])
        )
    selects = []

    def record(_conn, _cursor, statement, _params, _context, _many):
        if statement.lstrip().upper().startswith("SELECT"):
            selects.append(statement)

    sa.event.listen(pg_clean, "before_cursor_execute", record)
    try:
        with pytest.raises(CanonicalResultsTooLarge):
            writer.canonical_generation_results(
                (ref,), user_id="owner-a", deadline_monotonic=time.monotonic() + 2
            )
    finally:
        sa.event.remove(pg_clean, "before_cursor_execute", record)
    assert len(selects) == 1


def test_failed_without_commit_is_not_a_canonical_dialogue_result(pg_clean):
    repository = postgres_contract_repository(pg_clean)
    _created(repository, "failed-no-commit", user_id="owner-a")
    job = repository.start_generation_attempt(
        "failed-no-commit",
        "message",
        "hello",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=None,
        lease_seconds=30,
    ).job
    terminal = repository.fail_generation(
        job.job_id, error_code="TIMEOUT", retryable=True, message="", claim_attempt=1
    )
    ref = GenerationReference(
        run_id=job.run_id,
        client_message_id=job.client_message_id,
        generation_job_id=job.job_id,
        attempt=1,
        terminal_event_id=terminal.event_id,
        execution_mode=GenerationExecutionMode.INLINE,
    )
    with pytest.raises(CanonicalResultsConflict):
        repository.canonical_generation_results(
            (ref,), user_id="owner-a", deadline_monotonic=time.monotonic() + 2
        )
