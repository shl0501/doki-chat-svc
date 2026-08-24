"""Fail-closed safety contracts for destructive PostgreSQL test fixtures."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pytest

from tests import conftest as pg_fixtures


class _ScalarResult:
    def __init__(self, value: str) -> None:
        self._value = value

    def scalar_one(self) -> str:
        return self._value


class _FakeConnection:
    def __init__(self, database: str) -> None:
        self._database = database
        self.statements: list[str] = []

    def __enter__(self) -> _FakeConnection:
        return self

    def __exit__(self, *_exc_info: object) -> None:
        return None

    def exec_driver_sql(self, statement: str) -> _ScalarResult:
        self.statements.append(statement)
        return _ScalarResult(self._database)


class _FakeEngine:
    def __init__(self, database: str, *, unreachable: bool = False) -> None:
        self.connection = _FakeConnection(database)
        self.unreachable = unreachable
        self.disposed = False

    def connect(self) -> _FakeConnection:
        if self.unreachable:
            raise OSError("unreachable test server")
        return self.connection

    def dispose(self) -> None:
        self.disposed = True


def _gate_environment(database: str) -> dict[str, str]:
    target = f"postgresql+psycopg://role:secret@db:5432/{database}"
    return {
        "RQC_PG_TEST_DATABASE": database,
        "RQC_DATABASE_URL": target,
        "RQC_MIGRATION_DATABASE_URL": target,
        "RQC_CONTENT_DATABASE_URL": target,
    }


def test_guard_reads_identity_in_a_read_only_transaction_and_accepts_exact_gate_database() -> None:
    engine = _FakeEngine("rqc_test_abc123")

    database = pg_fixtures.verify_disposable_postgres_database(
        engine,
        _gate_environment("rqc_test_abc123"),
    )

    assert database == "rqc_test_abc123"
    assert engine.connection.statements == [
        "SET TRANSACTION READ ONLY",
        "SELECT current_database()",
    ]


@pytest.mark.parametrize("database", ("rqc", "postgres", "rqc_test_", "rqc_test_BAD"))
def test_guard_refuses_every_database_outside_the_exact_disposable_identity(
    database: str,
) -> None:
    engine = _FakeEngine(database)

    with pytest.raises(
        pg_fixtures.PostgresTestConfigurationError,
        match="refusing destructive PostgreSQL tests",
    ):
        pg_fixtures.verify_disposable_postgres_database(
            engine,
            _gate_environment(database),
        )

    assert engine.connection.statements == [
        "SET TRANSACTION READ ONLY",
        "SELECT current_database()",
    ]


@pytest.mark.parametrize(
    "environment",
    (
        _gate_environment("rqc_test_other"),
        {
            **_gate_environment("rqc_test_actual"),
            "RQC_MIGRATION_DATABASE_URL": "postgresql+psycopg://role:secret@db:5432/rqc",
        },
        {
            **_gate_environment("rqc_test_actual"),
            "RQC_CONTENT_DATABASE_URL": "postgresql+psycopg://role:secret@db:5432/rqc",
        },
    ),
    ids=("gate-name-mismatch", "migration-target-mismatch", "content-target-mismatch"),
)
def test_guard_refuses_gate_or_child_dsn_identity_mismatch(
    environment: Mapping[str, str],
) -> None:
    engine = _FakeEngine("rqc_test_actual")

    with pytest.raises(
        pg_fixtures.PostgresTestConfigurationError,
        match="refusing destructive PostgreSQL tests",
    ):
        pg_fixtures.verify_disposable_postgres_database(engine, environment)


@pytest.mark.parametrize(
    ("variable", "target"),
    (
        (
            "RQC_MIGRATION_DATABASE_URL",
            "postgresql+psycopg://migration:never-show-host@other:5432/rqc_test_actual",
        ),
        (
            "RQC_CONTENT_DATABASE_URL",
            "postgresql+psycopg://content:never-show-host@other:5432/rqc_test_actual",
        ),
        (
            "RQC_MIGRATION_DATABASE_URL",
            "postgresql+psycopg://migration:never-show-port@db:5433/rqc_test_actual",
        ),
        (
            "RQC_CONTENT_DATABASE_URL",
            "postgresql+psycopg://content:never-show-port@db:5433/rqc_test_actual",
        ),
    ),
    ids=("migration-host", "content-host", "migration-port", "content-port"),
)
def test_guard_refuses_child_dsn_on_a_different_postgres_server_without_leaking_credentials(
    variable: str,
    target: str,
) -> None:
    engine = _FakeEngine("rqc_test_actual")
    environment = _gate_environment("rqc_test_actual")
    environment[variable] = target

    with pytest.raises(
        pg_fixtures.PostgresTestConfigurationError,
        match="refusing destructive PostgreSQL tests",
    ) as failure:
        pg_fixtures.verify_disposable_postgres_database(engine, environment)

    assert "never-show" not in str(failure.value)


def test_guard_accepts_different_postgres_drivers_and_credentials_on_the_same_server() -> None:
    engine = _FakeEngine("rqc_test_actual")
    environment = _gate_environment("rqc_test_actual")
    environment.update(
        RQC_MIGRATION_DATABASE_URL=("postgresql://migration:migration-secret@db/rqc_test_actual"),
        RQC_CONTENT_DATABASE_URL=(
            "postgresql+psycopg://content:content-secret@db:5432/rqc_test_actual"
        ),
    )

    assert pg_fixtures.verify_disposable_postgres_database(engine, environment) == "rqc_test_actual"


def test_guard_refuses_a_non_postgres_child_url_without_echoing_it() -> None:
    engine = _FakeEngine("rqc_test_actual")
    environment = _gate_environment("rqc_test_actual")
    environment["RQC_CONTENT_DATABASE_URL"] = "sqlite:///rqc_test_actual?token=never-show"

    with pytest.raises(
        pg_fixtures.PostgresTestConfigurationError,
        match="refusing destructive PostgreSQL tests",
    ) as failure:
        pg_fixtures.verify_disposable_postgres_database(engine, environment)

    assert "never-show" not in str(failure.value)


def test_pg_engine_refuses_a_reachable_application_database_before_migration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = _FakeEngine("rqc")
    upgraded = False

    def upgrade(*_args: Any, **_kwargs: Any) -> None:
        nonlocal upgraded
        upgraded = True

    for variable, value in _gate_environment("rqc").items():
        monkeypatch.setenv(variable, value)
    monkeypatch.setattr("sqlalchemy.create_engine", lambda *_args, **_kwargs: engine)
    monkeypatch.setattr("alembic.command.upgrade", upgrade)

    fixture = pg_fixtures.pg_engine.__wrapped__()
    with pytest.raises(
        pg_fixtures.PostgresTestConfigurationError,
        match="refusing destructive PostgreSQL tests",
    ):
        next(fixture)

    assert upgraded is False
    assert engine.disposed is True


def test_pg_engine_still_skips_an_unreachable_database_before_identity_is_known(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = _FakeEngine("not-observed", unreachable=True)
    upgraded = False

    def upgrade(*_args: Any, **_kwargs: Any) -> None:
        nonlocal upgraded
        upgraded = True

    for variable, value in _gate_environment("rqc_test_unreachable").items():
        monkeypatch.setenv(variable, value)
    monkeypatch.setattr("sqlalchemy.create_engine", lambda *_args, **_kwargs: engine)
    monkeypatch.setattr("alembic.command.upgrade", upgrade)

    fixture = pg_fixtures.pg_engine.__wrapped__()
    with pytest.raises(pytest.skip.Exception, match="unreachable"):
        next(fixture)

    assert upgraded is False
    assert engine.disposed is True


def test_pg_engine_still_skips_when_the_runtime_database_url_is_unset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("RQC_DATABASE_URL", raising=False)

    fixture = pg_fixtures.pg_engine.__wrapped__()
    with pytest.raises(pytest.skip.Exception, match="not set"):
        next(fixture)
