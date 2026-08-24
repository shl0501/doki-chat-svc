from __future__ import annotations

from contextlib import AbstractContextManager
from datetime import UTC, datetime

import pytest
import sqlalchemy as sa

from relationship_quest_chat.operations.snapshot import (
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
    def __init__(self, *, include_heads: bool = True) -> None:
        self.include_heads = include_heads
        self.statements: list[sa.Executable] = []

    def __exit__(self, *args: object) -> None:
        return None

    def execute(self, statement: sa.Executable) -> _Result:
        self.statements.append(statement)
        sql = str(statement.compile(dialect=sa.dialects.postgresql.dialect()))
        if "alembic_version" in sql:
            return _Result(scalar="0012_prompt_frame_kind" if self.include_heads else None)
        if "content_release_head" in sql:
            return _Result(scalar="release-20260824" if self.include_heads else None)
        if "generation_jobs" in sql:
            return _Result(row=(2, 1, 125.5))
        if "assessment_jobs" in sql:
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
    )
    compiled = [
        str(statement.compile(dialect=sa.dialects.postgresql.dialect()))
        for statement in connection.statements
    ]
    for table in ("generation_jobs", "assessment_jobs"):
        queue_queries = [sql for sql in compiled if table in sql]
        assert len(queue_queries) == 1
        selected = queue_queries[0].partition("FROM")[0].lower()
        for sensitive_column in {
            "user_id",
            "user_text",
            "client_message_id",
            "run_id",
            "job_id",
            "committed_segments",
        }:
            assert sensitive_column not in selected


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
