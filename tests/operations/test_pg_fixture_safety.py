"""Fail-closed safety contracts for destructive PostgreSQL test fixtures."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pytest

from tests.support import postgres as pg_fixtures


def _secret_fragment(label: str) -> str:
    return f"{label}-{'fragment'}"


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
    def __init__(
        self,
        database: str,
        *,
        unreachable: bool = False,
        connection_error: str = "unreachable test server",
    ) -> None:
        self.connection = _FakeConnection(database)
        self.unreachable = unreachable
        self.connection_error = connection_error
        self.disposed = False

    def connect(self) -> _FakeConnection:
        if self.unreachable:
            raise OSError(self.connection_error)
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
        "RQC_ADMIN_DATABASE_URL": target,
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
        {
            **_gate_environment("rqc_test_actual"),
            "RQC_ADMIN_DATABASE_URL": "postgresql+psycopg://role:secret@db:5432/rqc",
        },
    ),
    ids=(
        "gate-name-mismatch",
        "migration-target-mismatch",
        "content-target-mismatch",
        "admin-target-mismatch",
    ),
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
            "RQC_ADMIN_DATABASE_URL",
            "postgresql+psycopg://admin:never-show-host@other:5432/rqc_test_actual",
        ),
        (
            "RQC_MIGRATION_DATABASE_URL",
            "postgresql+psycopg://migration:never-show-port@db:5433/rqc_test_actual",
        ),
        (
            "RQC_CONTENT_DATABASE_URL",
            "postgresql+psycopg://content:never-show-port@db:5433/rqc_test_actual",
        ),
        (
            "RQC_ADMIN_DATABASE_URL",
            "postgresql+psycopg://admin:never-show-port@db:5433/rqc_test_actual",
        ),
    ),
    ids=(
        "migration-host",
        "content-host",
        "admin-host",
        "migration-port",
        "content-port",
        "admin-port",
    ),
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
        RQC_ADMIN_DATABASE_URL=("postgresql+psycopg://admin:admin-secret@db:5432/rqc_test_actual"),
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


def test_guard_malformed_child_url_suppresses_raw_parser_cause_and_full_traceback() -> None:
    engine = _FakeEngine("rqc_test_actual")
    environment = _gate_environment("rqc_test_actual")
    fragments = (
        _secret_fragment("child-user"),
        _secret_fragment("child-password"),
        _secret_fragment("child-query"),
    )
    malformed = f"postgresql://{fragments[0]}:{fragments[1]}@db:not-a-port/rqc_test_actual"
    environment["RQC_MIGRATION_DATABASE_URL"] = f"{malformed}?application_name={fragments[2]}"

    with pytest.raises(
        pg_fixtures.PostgresTestConfigurationError,
        match="refusing destructive PostgreSQL tests",
    ) as failure:
        pg_fixtures.verify_disposable_postgres_database(engine, environment)

    rendered = str(failure.getrepr(style="long"))
    assert failure.value.__cause__ is None
    for fragment in fragments:
        assert fragment not in rendered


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

    fixture = pg_fixtures.open_disposable_engine()
    with pytest.raises(
        pg_fixtures.PostgresTestConfigurationError,
        match="refusing destructive PostgreSQL tests",
    ):
        next(fixture)

    assert upgraded is False
    assert engine.disposed is True


def test_pg_engine_safely_rejects_malformed_runtime_url_before_engine_construction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    environment = _gate_environment("rqc_test_actual")
    fragments = (
        _secret_fragment("runtime-user"),
        _secret_fragment("runtime-password"),
        _secret_fragment("runtime-query"),
    )
    malformed = f"postgresql://{fragments[0]}:{fragments[1]}@db:not-a-port/rqc_test_actual"
    environment["RQC_DATABASE_URL"] = f"{malformed}?application_name={fragments[2]}"
    create_engine_called = False

    def create_engine(*_args: Any, **_kwargs: Any) -> _FakeEngine:
        nonlocal create_engine_called
        create_engine_called = True
        return _FakeEngine("rqc_test_actual")

    for variable, value in environment.items():
        monkeypatch.setenv(variable, value)
    monkeypatch.setattr("sqlalchemy.create_engine", create_engine)

    fixture = pg_fixtures.open_disposable_engine()
    with pytest.raises(
        pg_fixtures.PostgresTestConfigurationError,
        match="refusing destructive PostgreSQL tests",
    ) as failure:
        next(fixture)

    rendered = str(failure.getrepr(style="long"))
    assert create_engine_called is False
    assert failure.value.__cause__ is None
    for fragment in fragments:
        assert fragment not in rendered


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

    fixture = pg_fixtures.open_disposable_engine()
    with pytest.raises(pytest.skip.Exception, match="unreachable"):
        next(fixture)

    assert upgraded is False
    assert engine.disposed is True


def test_pg_engine_unreachable_skip_suppresses_connection_cause_and_traceback_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fragment = _secret_fragment("connection")
    engine = _FakeEngine(
        "not-observed",
        unreachable=True,
        connection_error=f"could not connect with {fragment}",
    )
    for variable, value in _gate_environment("rqc_test_unreachable").items():
        monkeypatch.setenv(variable, value)
    monkeypatch.setattr("sqlalchemy.create_engine", lambda *_args, **_kwargs: engine)

    fixture = pg_fixtures.open_disposable_engine()
    with pytest.raises(pytest.skip.Exception, match="unreachable") as failure:
        next(fixture)

    rendered = str(failure.getrepr(style="long"))
    assert failure.value.__cause__ is None
    assert failure.value.__context__ is None
    assert fragment not in rendered


def test_pg_engine_passes_canonical_tcp_url_to_sqlalchemy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = _FakeEngine("rqc_test_canonical")
    environment = _gate_environment("rqc_test_canonical")
    hostless = "postgresql+psycopg://role:secret@/rqc_test_canonical"
    environment.update(
        RQC_DATABASE_URL=hostless,
        RQC_MIGRATION_DATABASE_URL=hostless,
        RQC_CONTENT_DATABASE_URL=hostless,
        RQC_ADMIN_DATABASE_URL=hostless,
    )
    received_urls: list[Any] = []

    def create_engine(url: Any, **_kwargs: Any) -> _FakeEngine:
        received_urls.append(url)
        return engine

    for variable, value in environment.items():
        monkeypatch.setenv(variable, value)
    monkeypatch.setattr("sqlalchemy.create_engine", create_engine)
    monkeypatch.setattr("sqlalchemy.event.listens_for", lambda *_args, **_kwargs: lambda fn: fn)
    monkeypatch.setattr("alembic.command.upgrade", lambda *_args, **_kwargs: None)

    fixture = pg_fixtures.open_disposable_engine()
    assert next(fixture) is engine
    with pytest.raises(StopIteration):
        next(fixture)

    assert len(received_urls) == 1
    assert received_urls[0].host == "localhost"
    assert received_urls[0].port == 5432


def test_pg_engine_still_skips_when_the_runtime_database_url_is_unset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("RQC_DATABASE_URL", raising=False)

    fixture = pg_fixtures.open_disposable_engine()
    with pytest.raises(pytest.skip.Exception, match="not set"):
        next(fixture)


def test_guard_ignores_chat_db_pieces_and_still_requires_every_whole_dsn() -> None:
    """The destructive-test gate reads whole RQC_*_DATABASE_URL values only."""

    environment = _gate_environment("rqc_test_abc123")
    environment.pop("RQC_MIGRATION_DATABASE_URL")
    environment.update(
        {
            "CHAT_DB_HOST": "db",
            "CHAT_DB_PORT": "5432",
            "CHAT_DB_NAME": "rqc_test_abc123",
            "CHAT_DB_MIGRATION_USER": "role",
            "CHAT_DB_MIGRATION_PASSWORD": "secret",
        }
    )

    with pytest.raises(
        pg_fixtures.PostgresTestConfigurationError,
        match="RQC_MIGRATION_DATABASE_URL",
    ):
        pg_fixtures.verify_disposable_postgres_database(
            _FakeEngine("rqc_test_abc123"),
            environment,
        )
