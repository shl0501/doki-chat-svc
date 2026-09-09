from __future__ import annotations

from contextlib import AbstractContextManager
from datetime import UTC, datetime

import pytest
import sqlalchemy as sa

from relationship_quest_chat.operations.snapshot import (
    LifecycleSnapshot,
    OperationalSnapshot,
    OperationsSnapshotUnavailable,
    QueueSnapshot,
    read_operational_snapshot,
)


class _Result:
    def __init__(self, *, scalar: object | None = None, row: tuple[object, ...] | None = None):
        self._scalar = scalar
        self._row = row

    def scalar_one_or_none(self) -> object | None:
        return self._scalar

    def scalar_one(self) -> object:
        if self._scalar is None:
            raise AssertionError("test result has no scalar")
        return self._scalar

    def one(self) -> tuple[object, ...]:
        if self._row is None:
            raise AssertionError("test result has no row")
        return self._row


class _Connection(AbstractContextManager["_Connection"]):
    def __init__(
        self,
        *,
        include_heads: bool = True,
        notification_queue_usage: object = 0.0,
        notification_queue_usage_error: Exception | None = None,
    ) -> None:
        self.include_heads = include_heads
        self.notification_queue_usage = notification_queue_usage
        self.notification_queue_usage_error = notification_queue_usage_error
        self.statements: list[sa.Executable] = []

    def __exit__(self, *args: object) -> None:
        return None

    def execute(self, statement: sa.Executable) -> _Result:
        self.statements.append(statement)
        sql = str(statement.compile(dialect=sa.dialects.postgresql.dialect()))
        if "assessment_admission_credits" in sql:
            return _Result(row=(0, 0, None, "shadow", 0))
        if "alembic_version" in sql:
            return _Result(scalar="0012_prompt_frame_kind" if self.include_heads else None)
        if "content_release_head" in sql:
            return _Result(scalar="release-20260824" if self.include_heads else None)
        if "pg_notification_queue_usage" in sql:
            if self.notification_queue_usage_error is not None:
                raise self.notification_queue_usage_error
            return _Result(scalar=self.notification_queue_usage)
        if "lifecycle_commands" in sql:
            return _Result(row=(0, 0, 0, None, None, None))
        if "execution_mode" in sql:
            return _Result(row=(4, 2, 1))
        if "generation_jobs" in sql:
            return _Result(row=(2, 1, 125.5))
        if "assessment_jobs" in sql:
            if "assessed_through_turn" in sql:
                return _Result(scalar=7)
            return _Result(row=(3, 2, None))
        if "CURRENT_TIMESTAMP" in sql or "now()" in sql:
            return _Result(scalar=datetime(2026, 8, 24, 12, 0, tzinfo=UTC))
        raise AssertionError(f"unexpected bounded statement: {sql}")


class _Engine:
    def __init__(self, connection: _Connection) -> None:
        self.connection = connection

    def connect(self) -> _Connection:
        return self.connection


def test_read_operational_snapshot_uses_one_bounded_aggregate_per_queue() -> None:
    connection = _Connection()

    snapshot = read_operational_snapshot(_Engine(connection))  # type: ignore[arg-type]

    assert snapshot == OperationalSnapshot(
        observed_at=datetime(2026, 8, 24, 12, 0, tzinfo=UTC),
        migration_head="0012_prompt_frame_kind",
        content_release_id="release-20260824",
        generation=QueueSnapshot(pending=2, failed=1, oldest_pending_seconds=125.5),
        assessment=QueueSnapshot(pending=3, failed=2, oldest_pending_seconds=None),
        lifecycle=LifecycleSnapshot(),
        generation_worker=4,
        generation_inline=2,
        generation_retryable_failed=1,
        assessment_backlog_depth=7,
    )
    compiled = [
        str(statement.compile(dialect=sa.dialects.postgresql.dialect()))
        for statement in connection.statements
    ]
    for table in ("generation_jobs", "assessment_jobs"):
        queue_queries = [sql for sql in compiled if table in sql]
        assert len(queue_queries) == 2
        selected = " ".join(query.partition("FROM")[0].lower() for query in queue_queries)
        for sensitive_column in {
            "user_id",
            "user_text",
            "client_message_id",
            "run_id",
            "job_id",
            "committed_segments",
        }:
            assert sensitive_column not in selected
    lifecycle_queries = [sql for sql in compiled if "lifecycle_commands" in sql]
    assert len(lifecycle_queries) == 1
    lifecycle_selected = lifecycle_queries[0].partition("FROM")[0].lower()
    for sensitive_column in {"result_payload", "claim_token", "operation_id", "run_id"}:
        assert sensitive_column not in lifecycle_selected
    assert sum("pg_notification_queue_usage" in sql for sql in compiled) == 1


@pytest.mark.parametrize(
    ("raw_usage", "expected_usage"),
    [
        (0.375, 0.375),
        (-0.25, 0.0),
        (1.25, 1.0),
    ],
)
def test_notification_queue_usage_is_bounded(raw_usage: object, expected_usage: float) -> None:
    connection = _Connection(notification_queue_usage=raw_usage)

    snapshot = read_operational_snapshot(_Engine(connection))  # type: ignore[arg-type]

    assert snapshot.postgres_notification_queue_usage == expected_usage


@pytest.mark.parametrize(
    "raw_usage",
    [object(), "not-a-number", float("nan"), float("inf"), float("-inf")],
    ids=["object", "non-numeric", "nan", "positive-infinity", "negative-infinity"],
)
def test_malformed_notification_queue_usage_is_unavailable(raw_usage: object) -> None:
    connection = _Connection(notification_queue_usage=raw_usage)

    with pytest.raises(OperationsSnapshotUnavailable) as caught:
        read_operational_snapshot(_Engine(connection))  # type: ignore[arg-type]

    assert str(caught.value) == "operations snapshot is unavailable"


def test_notification_queue_usage_query_failure_is_sanitized() -> None:
    private_detail = "private database failure detail"
    connection = _Connection(
        notification_queue_usage_error=sa.exc.OperationalError(
            "SELECT pg_notification_queue_usage()",
            {},
            RuntimeError(private_detail),
        )
    )

    with pytest.raises(OperationsSnapshotUnavailable) as caught:
        read_operational_snapshot(_Engine(connection))  # type: ignore[arg-type]

    assert str(caught.value) == "operations snapshot is unavailable"
    assert private_detail not in str(caught.value)


def test_snapshot_values_are_immutable_and_negative_clock_skew_is_clamped() -> None:
    connection = _Connection()
    original_execute = connection.execute

    def execute(statement: sa.Executable) -> _Result:
        sql = str(statement.compile(dialect=sa.dialects.postgresql.dialect()))
        if "generation_jobs" in sql:
            connection.statements.append(statement)
            return _Result(row=(1, 0, -3.25))
        return original_execute(statement)

    connection.execute = execute  # type: ignore[method-assign]

    snapshot = read_operational_snapshot(_Engine(connection))  # type: ignore[arg-type]

    assert snapshot.generation.oldest_pending_seconds == 0.0
    with pytest.raises((AttributeError, TypeError)):
        snapshot.generation.pending = 99  # type: ignore[misc]


def test_missing_database_heads_raise_one_non_secret_error() -> None:
    connection = _Connection(include_heads=False)

    with pytest.raises(OperationsSnapshotUnavailable) as caught:
        read_operational_snapshot(_Engine(connection))  # type: ignore[arg-type]

    assert str(caught.value) == "operations snapshot is unavailable"
