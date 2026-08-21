from __future__ import annotations

from typing import Any

import pytest

from relationship_quest_chat.admin.postgres_database import (
    PostgresAdminError,
    PostgresEndpoint,
    active_client_sessions,
    create_database,
    drop_database,
    require_same_server,
)


def test_endpoint_parses_sqlalchemy_psycopg_url_without_exposing_password() -> None:
    endpoint = PostgresEndpoint.parse(
        "postgresql+psycopg://admin:super-secret@db.internal:5432/postgres"
    )

    assert endpoint.host == "db.internal"
    assert endpoint.port == 5432
    assert endpoint.database == "postgres"
    assert endpoint.psycopg_dsn.startswith("postgresql://admin:")
    assert "super-secret" not in endpoint.redacted
    assert "***" in endpoint.redacted


@pytest.mark.parametrize("raw", ["sqlite:///tmp.db", "postgresql://db.internal"])
def test_endpoint_rejects_non_postgres_or_missing_database(raw: str) -> None:
    with pytest.raises(PostgresAdminError):
        PostgresEndpoint.parse(raw)


def test_admin_and_target_must_share_host_and_port() -> None:
    admin = PostgresEndpoint.parse("postgresql://u:p@db-a:5432/postgres")
    target = PostgresEndpoint.parse("postgresql://u:p@db-b:5432/chat_canary")

    with pytest.raises(PostgresAdminError, match="same PostgreSQL server"):
        require_same_server(admin, target)


class _RecordingCursor:
    def __init__(self, owner: _RecordingConnection) -> None:
        self._owner = owner

    def __enter__(self) -> _RecordingCursor:
        return self

    def __exit__(self, *_exc_info: object) -> None:
        return None

    def execute(self, query: Any, params: Any = None) -> None:
        self._owner.executions.append((query, params))

    def fetchone(self) -> tuple[Any, ...] | None:
        return (self._owner.scalar,)


class _RecordingConnection:
    """Minimal psycopg-shaped connection that records executed statements."""

    def __init__(self) -> None:
        self.executions: list[tuple[Any, Any]] = []
        self.scalar: Any = 0
        # psycopg's Composable.as_string() reads `context.connection` for the encoding.
        self.connection = None

    def cursor(self) -> _RecordingCursor:
        return _RecordingCursor(self)


@pytest.fixture()
def recording_connection() -> _RecordingConnection:
    return _RecordingConnection()


def test_active_sessions_counts_only_target_client_backends(recording_connection) -> None:
    recording_connection.scalar = 2
    assert active_client_sessions(recording_connection, "chat_canary") == 2
    query, params = recording_connection.executions[-1]
    assert "pg_stat_activity" in str(query)
    assert "client backend" in str(query)
    assert params == ("chat_canary",)


def test_drop_and_create_use_composed_identifiers(recording_connection) -> None:
    drop_database(recording_connection, 'chat"unsafe')
    create_database(recording_connection, 'chat"unsafe', 'owner"unsafe')
    rendered = [
        query.as_string(recording_connection) for query, _ in recording_connection.executions
    ]
    assert rendered == [
        'DROP DATABASE IF EXISTS "chat""unsafe"',
        'CREATE DATABASE "chat""unsafe" OWNER "owner""unsafe"',
    ]
