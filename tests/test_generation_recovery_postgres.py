import pytest
import sqlalchemy as sa

from tests.test_assessment_admission import start
from tests.test_split_run_repository_contract import _created, postgres_contract_repository
from tests.test_turn_output_repository_contract import _commit_ready

pytestmark = pytest.mark.pg


def _setup(engine):
    repo = postgres_contract_repository(engine)
    _created(repo, "recover-run", user_id="recover-owner")
    repo._inner._run_events_enabled = True
    job = start(repo, "recover-run", "recover-message").job
    reference = dict(
        ownerId="recover-owner",
        runId=job.run_id,
        jobId=job.job_id,
        attempt=job.attempts,
        clientMessageId=job.client_message_id,
        executionMode=job.execution_mode.value,
    )
    return repo, job, reference


def test_recovery_active_and_terminal_are_exact_and_survive_feed_ack(pg_clean):
    from relationship_quest_chat.adapters.storage.postgres.generation_recovery import (
        recover_generations,
    )
    from relationship_quest_chat.adapters.storage.postgres.run_events import PostgresRunEventStore

    repo, job, reference = _setup(pg_clean)
    assert recover_generations(pg_clean, [reference]) == [
        dict(reference=reference, runEvent=None, errorCode=None)
    ]
    _commit_ready(repo, job.run_id, job.job_id, job, text="private full dialogue")
    result = recover_generations(pg_clean, [reference])[0]
    assert result["runEvent"]["outcome"] == "READY"
    assert "private full dialogue" not in str(result)
    store = PostgresRunEventStore(pg_clean)
    for claim in store.claim(limit=20):
        store.ack(claim.reference())
    assert recover_generations(pg_clean, [reference])[0] == result


def test_recovery_preserves_historical_failed_attempt_and_ordered_errors(pg_clean):
    from relationship_quest_chat.adapters.storage.postgres.generation_recovery import (
        recover_generations,
    )

    repo, job, reference = _setup(pg_clean)
    repo.fail_generation(
        job.job_id, error_code="TIMEOUT", retryable=True, message="private failure", claim_attempt=1
    )
    from relationship_quest_chat.domain.turn_output import GenerationExecutionMode

    repo.start_generation_attempt(
        "recover-run",
        "recover-message",
        "hello",
        execution_mode=GenerationExecutionMode.WORKER,
        tts_client_id=None,
        lease_seconds=60,
    )
    refs = [
        reference,
        reference | {"ownerId": "other"},
        reference | {"clientMessageId": "wrong"},
        reference | {"attempt": 99},
    ]
    results = recover_generations(pg_clean, refs)
    assert [r["reference"] for r in results] == refs
    assert results[0]["runEvent"]["outcome"] == "FAILED"
    assert results[0]["runEvent"]["attempt"] == 1
    assert [r["errorCode"] for r in results[1:]] == [
        "GENERATION_NOT_FOUND",
        "GENERATION_IDENTITY_CONFLICT",
        "GENERATION_NOT_FOUND",
    ]

    current = reference | {"attempt": 2, "executionMode": "worker"}
    assert recover_generations(pg_clean, [current])[0] == dict(
        reference=current,
        runEvent=None,
        errorCode=None,
    )


def test_recovery_missing_receipt_and_invalid_batch_fail_closed(pg_clean):
    from relationship_quest_chat.adapters.storage.postgres.generation_recovery import (
        recover_generations,
    )

    repo, job, reference = _setup(pg_clean)
    repo.fail_generation(
        job.job_id, error_code="TIMEOUT", retryable=True, message="", claim_attempt=1
    )
    with pg_clean.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE runtime.generation_events SET payload=payload-'runEvent' "
                "WHERE event_type='failed'"
            )
        )
    assert (
        recover_generations(pg_clean, [reference])[0]["errorCode"]
        == "GENERATION_RECEIPT_UNAVAILABLE"
    )
    for refs in ([], [reference, reference], [reference | {"attempt": True}]):
        with pytest.raises(ValueError):
            recover_generations(pg_clean, refs)


def test_pinned_first_terminal_recovers_without_fabricated_accepted(pg_clean):
    from relationship_quest_chat.adapters.storage.postgres.generation_recovery import (
        recover_generations,
    )
    from relationship_quest_chat.adapters.storage.postgres.repository import (
        PostgresChapterRunRepository,
    )
    from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
    from relationship_quest_chat.domain.turn_output import GenerationExecutionMode
    from tests.content_contracts import start_kwargs
    from tests.test_split_run_repository_contract import _new_run

    repository = postgres_contract_repository(pg_clean)
    snapshot = ChapterRuntime().start(
        "recover-pinned", opening_dialogue="pinned secret", **start_kwargs()
    )
    repository.create_run(_new_run("recover-pinned"), initial_snapshot=snapshot)
    writer = PostgresChapterRunRepository(pg_clean, run_events_enabled=True)
    started = writer.start_opening_attempt(
        "recover-pinned",
        "opening-client",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=None,
        lease_seconds=30,
    )
    assert started.accepted is None
    ref = dict(
        ownerId="user_alice",
        runId="recover-pinned",
        jobId=started.job.job_id,
        attempt=1,
        clientMessageId="opening-client",
        executionMode="inline",
    )
    result = recover_generations(pg_clean, [ref])[0]
    assert result["runEvent"] == started.terminal.payload["runEvent"]
    assert result["runEvent"]["turnNo"] == 0
    assert (
        recover_generations(pg_clean, [ref | {"executionMode": "worker"}])[0]["errorCode"]
        == "GENERATION_IDENTITY_CONFLICT"
    )


def test_recovery_terminal_attempt_index_excludes_historical_retries(pg_clean):
    from relationship_quest_chat.adapters.storage.postgres.generation_recovery import (
        recover_generations,
    )

    repo, job, reference = _setup(pg_clean)
    _commit_ready(repo, job.run_id, job.job_id, job, text="private text")
    with pg_clean.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO runtime.generation_events(job_id,run_id,turn_no,event_type,payload) "
                "SELECT :job,:run,1,'failed',jsonb_build_object('attempt',i) "
                "FROM generate_series(2,1001) i"
            ),
            {"job": job.job_id, "run": job.run_id},
        )
        conn.exec_driver_sql("ANALYZE runtime.generation_events")
    queries = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        if "WITH requested" in statement:
            queries.append((statement, parameters))

    sa.event.listen(pg_clean, "before_cursor_execute", capture)
    try:
        assert recover_generations(pg_clean, [reference])[0]["errorCode"] is None
    finally:
        sa.event.remove(pg_clean, "before_cursor_execute", capture)
    with pg_clean.connect() as conn:
        statement, parameters = queries[0]
        plan = conn.exec_driver_sql(
            "EXPLAIN (ANALYZE,FORMAT JSON) " + statement, parameters
        ).scalar_one()[0]
    nodes, found = [plan["Plan"]], False
    while nodes:
        node = nodes.pop()
        nodes.extend(node.get("Plans", []))
        if node.get("Index Name") == "idx_generation_events_terminal_attempt":
            found = True
            assert node["Actual Rows"] <= 1
            assert node.get("Rows Removed by Filter", 0) == 0
    assert found


def test_recovery_index_migration_has_bounded_atomic_lock_failure(pg_clean):
    import time

    from alembic import command
    from alembic.config import Config

    config = Config("alembic.ini")
    command.downgrade(config, "0020_assessment_counters")
    try:
        with pg_clean.connect() as holder:
            transaction = holder.begin()
            holder.exec_driver_sql("LOCK TABLE runtime.generation_events IN ROW EXCLUSIVE MODE")
            started = time.monotonic()
            with pytest.raises(sa.exc.DBAPIError) as failure:
                command.upgrade(config, "head")
            assert getattr(failure.value.orig, "sqlstate", None) == "55P03"
            assert time.monotonic() - started < 2
            transaction.rollback()
        with pg_clean.connect() as conn:
            assert (
                conn.scalar(sa.text("SELECT version_num FROM alembic_version"))
                == "0020_assessment_counters"
            )
            assert (
                conn.scalar(
                    sa.text("SELECT to_regclass('runtime.idx_generation_events_terminal_attempt')")
                )
                is None
            )
    finally:
        command.upgrade(config, "head")


def test_recovery_preserves_committed_failure_receipt_without_dialogue(pg_clean):
    from relationship_quest_chat.adapters.storage.postgres.generation_recovery import (
        recover_generations,
    )
    from tests.test_canonical_generation_read_postgres import _failed_committed_reference

    _, canonical, failed = _failed_committed_reference(pg_clean)
    reference = dict(
        ownerId="owner-a",
        runId=canonical.run_id,
        jobId=canonical.generation_job_id,
        attempt=canonical.attempt,
        clientMessageId=canonical.client_message_id,
        executionMode="inline",
    )
    result = recover_generations(pg_clean, [reference])[0]
    assert result["runEvent"] == failed.payload["runEvent"]
    assert result["runEvent"]["committedTurnNo"] == 1
    assert "committed words" not in str(result)


def test_recovery_database_lock_deadline_is_explicit(pg_clean):
    import time

    from relationship_quest_chat.adapters.storage.postgres.generation_recovery import (
        RecoveryCapacityUnavailable,
        recover_generations,
    )

    _, _, reference = _setup(pg_clean)
    with pg_clean.connect() as holder:
        transaction = holder.begin()
        holder.exec_driver_sql("LOCK TABLE runtime.generation_events IN ACCESS EXCLUSIVE MODE")
        started = time.monotonic()
        try:
            with pytest.raises(RecoveryCapacityUnavailable):
                recover_generations(pg_clean, [reference])
            assert time.monotonic() - started < 1.5
        finally:
            transaction.rollback()


def test_recovery_ambiguous_accepted_identity_fails_closed(pg_clean):
    from relationship_quest_chat.adapters.storage.postgres.generation_recovery import (
        recover_generations,
    )

    _, job, reference = _setup(pg_clean)
    with pg_clean.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO runtime.generation_events(job_id,run_id,turn_no,event_type,payload) "
                "SELECT job_id,run_id,turn_no,event_type,payload FROM runtime.generation_events "
                "WHERE job_id=:job AND event_type='accepted'"
            ),
            {"job": job.job_id},
        )
    assert (
        recover_generations(pg_clean, [reference])[0]["errorCode"] == "GENERATION_IDENTITY_CONFLICT"
    )
