"""Two-phase, snapshot-consistent PostgreSQL read for canonical generation batches."""

from __future__ import annotations

import time

import sqlalchemy as sa
from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import TimeoutError as SATimeoutError

from relationship_quest_chat.adapters.storage.postgres import schema
from relationship_quest_chat.domain.generation_result_read import (
    CANONICAL_RESULT_ENVELOPE_RESERVE_BYTES,
    MAX_CANONICAL_RESULT_BYTES,
    generation_result_body,
)
from relationship_quest_chat.domain.turn_output import (
    GenerationExecutionMode,
    GenerationJob,
    GenerationResultSnapshot,
    GenerationStatus,
    TextSegment,
    TurnOutputEvent,
)
from relationship_quest_chat.ports.chapter_run_repository import (
    CanonicalGenerationResult,
    CanonicalReadCapacityExceeded,
    CanonicalReadDeadlineExceeded,
    CanonicalResultsConflict,
    CanonicalResultsTooLarge,
    CanonicalResultsUnavailable,
    GenerationReference,
    validate_canonical_generation_request,
)

_MAX_STATEMENT_TIMEOUT_MS = 1500


def canonical_generation_results(
    engine: sa.Engine,
    references: tuple[GenerationReference, ...],
    *,
    user_id: str,
    deadline_monotonic: float,
) -> tuple[CanonicalGenerationResult, ...]:
    """Read only the requested jobs and terminals from one repeatable-read snapshot."""

    validate_canonical_generation_request(
        references,
        user_id=user_id,
        deadline_monotonic=deadline_monotonic,
    )
    try:
        with engine.connect() as conn:
            if time.monotonic() >= deadline_monotonic:
                raise CanonicalReadDeadlineExceeded("canonical read deadline expired")
            with conn.begin():
                conn.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                _set_statement_timeout(conn, deadline_monotonic)
                metadata = conn.execute(_metadata_query(references, user_id)).mappings().all()
                _validate_metadata(metadata, references)

                _set_statement_timeout(conn, deadline_monotonic)
                payload_rows = conn.execute(_payload_query(references, user_id)).mappings().all()
                if len(payload_rows) != len(references):
                    raise CanonicalResultsConflict("canonical payload set changed in snapshot")
                results = tuple(
                    _result_from_row(reference, row)
                    for reference, row in zip(references, payload_rows, strict=True)
                )
                if any(
                    result.reference != requested
                    for requested, result in zip(references, results, strict=True)
                ):
                    raise CanonicalResultsConflict("canonical payload order changed in snapshot")
                return results
    except (
        CanonicalReadDeadlineExceeded,
        CanonicalResultsUnavailable,
        CanonicalResultsConflict,
        CanonicalResultsTooLarge,
    ):
        raise
    except (DBAPIError, SATimeoutError) as error:
        sqlstate = getattr(getattr(error, "orig", None), "sqlstate", None)
        if sqlstate == "57014" or time.monotonic() >= deadline_monotonic:
            raise CanonicalReadDeadlineExceeded("canonical read deadline expired") from error
        raise CanonicalReadCapacityExceeded("canonical database read is unavailable") from error


def _requested(references: tuple[GenerationReference, ...]) -> sa.Values:
    return sa.values(
        sa.column("ordinal", sa.Integer),
        sa.column("run_id", sa.Text),
        sa.column("client_message_id", sa.Text),
        sa.column("generation_job_id", sa.Text),
        sa.column("attempt", sa.Integer),
        sa.column("terminal_event_id", sa.BigInteger),
        sa.column("execution_mode", sa.Text),
        name="requested",
    ).data(
        [
            (
                ordinal,
                ref.run_id,
                ref.client_message_id,
                ref.generation_job_id,
                ref.attempt,
                ref.terminal_event_id,
                ref.execution_mode.value,
            )
            for ordinal, ref in enumerate(references)
        ]
    )


def _latest_terminal(jobs: sa.FromClause) -> sa.Lateral:
    events = schema.generation_events
    return sa.lateral(
        sa.select(
            events.c.event_id,
            events.c.event_type,
            events.c.payload,
            events.c.created_at,
        )
        .where(
            events.c.job_id == jobs.c.job_id,
            events.c.event_type.in_(["output_ready", "failed"]),
            events.c.payload["attempt"].as_integer() == jobs.c.attempts,
        )
        .order_by(events.c.event_id.desc())
        .limit(1)
    ).alias("terminal")


def _base(references: tuple[GenerationReference, ...], user_id: str):
    requested = _requested(references).alias("requested")
    runs = schema.chapter_runs
    jobs = schema.generation_jobs
    terminal = _latest_terminal(jobs)
    source = (
        requested.outerjoin(
            runs,
            sa.and_(runs.c.id == requested.c.run_id, runs.c.user_id == user_id),
        )
        .outerjoin(
            jobs,
            sa.and_(
                jobs.c.run_id == runs.c.id,
                jobs.c.client_message_id == requested.c.client_message_id,
            ),
        )
        .outerjoin(terminal, sa.true())
    )
    return requested, runs, jobs, terminal, source, user_id


def _metadata_query(references: tuple[GenerationReference, ...], user_id: str):
    requested, runs, jobs, terminal, source, owner = _base(references, user_id)
    payload_size = sa.func.coalesce(sa.func.octet_length(sa.cast(terminal.c.payload, sa.Text)), 0)
    committed_size = sa.case(
        (
            jobs.c.status == GenerationStatus.FAILED.value,
            sa.func.coalesce(sa.func.octet_length(sa.cast(jobs.c.committed_segments, sa.Text)), 0),
        ),
        else_=0,
    )
    user_size = sa.func.coalesce(
        sa.func.octet_length(sa.cast(sa.func.to_jsonb(jobs.c.user_text), sa.Text)), 0
    )
    return (
        sa.select(
            requested.c.ordinal,
            runs.c.id.label("found_run_id"),
            runs.c.id.is_not(None).label("owner_matches"),
            jobs.c.job_id,
            jobs.c.attempts,
            jobs.c.execution_mode,
            jobs.c.status,
            jobs.c.committed_turn_no,
            terminal.c.event_id,
            terminal.c.event_type,
            terminal.c.payload["attempt"].as_integer().label("event_attempt"),
            (
                payload_size + committed_size + user_size + CANONICAL_RESULT_ENVELOPE_RESERVE_BYTES
            ).label("serialized_size"),
        )
        .select_from(source)
        .order_by(requested.c.ordinal)
    )


def _payload_query(references: tuple[GenerationReference, ...], user_id: str):
    requested, runs, jobs, terminal, source, owner = _base(references, user_id)
    return (
        sa.select(
            requested.c.ordinal,
            jobs.c.job_id,
            jobs.c.run_id,
            jobs.c.turn_no,
            jobs.c.client_message_id,
            jobs.c.user_text,
            jobs.c.status,
            jobs.c.committed_turn_no,
            sa.case(
                (jobs.c.status == GenerationStatus.FAILED.value, jobs.c.committed_segments),
                else_=None,
            ).label("committed_segments"),
            jobs.c.attempts,
            jobs.c.execution_mode,
            terminal.c.event_id,
            terminal.c.event_type,
            terminal.c.payload,
            terminal.c.created_at,
        )
        .select_from(source)
        .where(runs.c.user_id == owner)
        .order_by(requested.c.ordinal)
    )


def _validate_metadata(rows, references: tuple[GenerationReference, ...]) -> None:
    if len(rows) != len(references):
        raise CanonicalResultsUnavailable("canonical results are unavailable")
    unavailable = False
    conflict = False
    oversized = False
    for reference, row in zip(references, rows, strict=True):
        if row["found_run_id"] is None or row["owner_matches"] is not True or row["job_id"] is None:
            unavailable = True
            continue
        canonical_terminal = (
            row["status"] == GenerationStatus.READY.value and row["event_type"] == "output_ready"
        ) or (
            row["status"] == GenerationStatus.FAILED.value
            and row["event_type"] == "failed"
            and row["committed_turn_no"] is not None
        )
        if (
            row["job_id"] != reference.generation_job_id
            or row["attempts"] != reference.attempt
            or row["execution_mode"] != reference.execution_mode.value
            or not canonical_terminal
            or row["event_id"] != reference.terminal_event_id
            or row["event_attempt"] != reference.attempt
        ):
            conflict = True
        if row["serialized_size"] > MAX_CANONICAL_RESULT_BYTES:
            oversized = True
    if unavailable:
        raise CanonicalResultsUnavailable("canonical results are unavailable")
    if conflict:
        raise CanonicalResultsConflict("canonical results do not match references")
    if oversized:
        raise CanonicalResultsTooLarge("canonical result exceeds 48 KiB")


def _result_from_row(reference: GenerationReference, row) -> CanonicalGenerationResult:
    if row["ordinal"] is None:
        raise CanonicalResultsConflict("canonical result has no ordinal")
    job = GenerationJob(
        job_id=row["job_id"],
        run_id=row["run_id"],
        turn_no=row["turn_no"],
        client_message_id=row["client_message_id"],
        user_text=row["user_text"],
        status=GenerationStatus(row["status"]),
        attempts=row["attempts"],
        execution_mode=GenerationExecutionMode(row["execution_mode"]),
        committed_turn_no=row["committed_turn_no"],
        committed_segments=tuple(
            TextSegment(item["segmentId"], item["text"])
            for item in (row["committed_segments"] or [])
        ),
    )
    event = TurnOutputEvent(
        event_id=row["event_id"],
        job_id=row["job_id"],
        run_id=row["run_id"],
        turn_no=row["turn_no"],
        event_type=row["event_type"],
        payload=row["payload"],
        created_at=row["created_at"],
    )
    return CanonicalGenerationResult(
        reference,
        generation_result_body(GenerationResultSnapshot(job, event)),
    )


def _set_statement_timeout(conn: sa.Connection, deadline_monotonic: float) -> None:
    remaining = deadline_monotonic - time.monotonic()
    if remaining <= 0:
        raise CanonicalReadDeadlineExceeded("canonical read deadline expired")
    timeout_ms = min(_MAX_STATEMENT_TIMEOUT_MS, max(1, int(remaining * 1000)))
    conn.exec_driver_sql(f"SET LOCAL statement_timeout = {timeout_ms}")


__all__ = ["canonical_generation_results"]
