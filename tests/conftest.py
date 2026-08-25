from __future__ import annotations

import os
import re
from collections.abc import Mapping
from pathlib import Path

import pytest

from relationship_quest_chat.admin.postgres_database import (
    PostgresAdminError,
    PostgresEndpoint,
    require_same_server,
)

_REPO_ROOT = Path(__file__).resolve().parents[1]
_DISPOSABLE_DATABASE = re.compile(r"rqc_test_[a-z0-9]+")
_GATE_DATABASE_VARIABLE = "RQC_PG_TEST_DATABASE"
_CHILD_DATABASE_URL_VARIABLES = (
    "RQC_DATABASE_URL",
    "RQC_MIGRATION_DATABASE_URL",
    "RQC_CONTENT_DATABASE_URL",
    "RQC_ADMIN_DATABASE_URL",
)


class PostgresTestConfigurationError(pytest.UsageError):
    """A reachable PostgreSQL target was not proven to be gate-owned and disposable."""


def _validated_postgres_endpoint(raw: str, *, variable: str) -> PostgresEndpoint:
    try:
        return PostgresEndpoint.parse(raw)
    except PostgresAdminError:
        raise PostgresTestConfigurationError(
            f"refusing destructive PostgreSQL tests: {variable} must be a valid "
            "PostgreSQL database URL"
        ) from None


def _read_current_database_read_only(engine) -> str:
    with engine.connect() as connection:
        connection.exec_driver_sql("SET TRANSACTION READ ONLY")
        return connection.exec_driver_sql("SELECT current_database()").scalar_one()


def _require_disposable_postgres_identity(
    database: str,
    environ: Mapping[str, str],
    *,
    runtime: PostgresEndpoint | None = None,
) -> str:
    expected = environ.get(_GATE_DATABASE_VARIABLE)
    if (
        not isinstance(database, str)
        or _DISPOSABLE_DATABASE.fullmatch(database) is None
        or expected != database
    ):
        raise PostgresTestConfigurationError(
            "refusing destructive PostgreSQL tests: current_database() must be the exact "
            "gate-created rqc_test_* database"
        )

    runtime = runtime or _validated_postgres_endpoint(
        environ.get("RQC_DATABASE_URL", ""),
        variable="RQC_DATABASE_URL",
    )

    for variable in _CHILD_DATABASE_URL_VARIABLES:
        endpoint = (
            runtime
            if variable == "RQC_DATABASE_URL"
            else _validated_postgres_endpoint(environ.get(variable, ""), variable=variable)
        )
        if endpoint.database != database:
            raise PostgresTestConfigurationError(
                f"refusing destructive PostgreSQL tests: {variable} does not target the "
                "verified gate database"
            )
        try:
            require_same_server(runtime, endpoint)
        except PostgresAdminError:
            raise PostgresTestConfigurationError(
                f"refusing destructive PostgreSQL tests: {variable} does not target the "
                "verified runtime PostgreSQL server"
            ) from None
    return database


def verify_disposable_postgres_database(engine, environ: Mapping[str, str]) -> str:
    """Read the live identity without writes and bind every child DSN to that identity."""

    database = _read_current_database_read_only(engine)
    return _require_disposable_postgres_identity(database, environ)


@pytest.fixture(scope="session")
def pg_engine():
    """Session-scoped engine against a live PostgreSQL, migrated to head.

    Tests using it must carry the ``pg`` marker. Skips when ``RQC_DATABASE_URL``
    is unset or unreachable before an identity is known. A reachable target that
    is not the exact gate-owned ``rqc_test_*`` database fails closed.
    """

    url = os.environ.get("RQC_DATABASE_URL")
    if not url:
        pytest.skip("RQC_DATABASE_URL is not set; start compose postgres to run pg tests")
    import sqlalchemy as sa
    from alembic import command
    from alembic.config import Config

    runtime = _validated_postgres_endpoint(url, variable="RQC_DATABASE_URL")
    engine = sa.create_engine(runtime.url, future=True)

    unreachable = False
    try:
        database = _read_current_database_read_only(engine)
    except Exception:  # noqa: BLE001 - unreachable DB must skip, not error
        engine.dispose()
        unreachable = True
    if unreachable:
        pytest.skip("RQC_DATABASE_URL is set but unreachable")
    try:
        _require_disposable_postgres_identity(database, os.environ, runtime=runtime)
    except PostgresTestConfigurationError:
        engine.dispose()
        raise

    @sa.event.listens_for(engine, "checkout")
    def _test_search_path(dbapi_connection, _connection_record, _connection_proxy) -> None:
        # Legacy SQL fixtures can address one table name unqualified while production
        # code remains schema-qualified. During 0001, nonexistent schemas are skipped
        # and objects still land in public until 0005 moves them.
        with dbapi_connection.cursor() as cursor:
            cursor.execute("SET search_path TO runtime, content, public")

    command.upgrade(Config(str(_REPO_ROOT / "alembic.ini")), "head")
    yield engine
    engine.dispose()


@pytest.fixture()
def pg_clean(pg_engine):
    """`pg_engine` with every chat table truncated before and after the test."""

    import sqlalchemy as sa

    from relationship_quest_chat.adapters.storage.postgres.schema import metadata

    tables = ", ".join(f'"{table.schema}"."{table.name}"' for table in metadata.sorted_tables)
    with pg_engine.begin() as conn:
        conn.execute(sa.text(f"TRUNCATE {tables} CASCADE"))
    yield pg_engine
    with pg_engine.begin() as conn:
        conn.execute(sa.text(f"TRUNCATE {tables} CASCADE"))


def truncate_content_tables(engine) -> None:
    """Mutable test content/release state only; registry rows remain seeded.

    설계 §5.1의 "UPDATE·DELETE 없음"은 **애플리케이션과 publish 경로의 규약**이며 테스트
    하네스에는 적용되지 않는다(§11.3).
    """

    import sqlalchemy as sa

    with engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM content.content_pointers"))
        conn.execute(sa.text("DELETE FROM content.content_release_head"))
        conn.execute(sa.text("DELETE FROM content.content_release_pointers"))
        conn.execute(sa.text("DELETE FROM content.content_release_definitions"))
        conn.execute(sa.text("DELETE FROM content.content_releases"))
        conn.execute(sa.text("DELETE FROM content.content_definitions"))


def truncate_admin_tables(engine) -> None:
    """Mutable Admin test state only; runtime and published content are untouched."""

    import sqlalchemy as sa

    from relationship_quest_chat.adapters.storage.postgres.admin_schema import admin_metadata

    tables = ", ".join(f'"{table.schema}"."{table.name}"' for table in admin_metadata.sorted_tables)
    with engine.begin() as conn:
        conn.execute(sa.text(f"TRUNCATE {tables} CASCADE"))


@pytest.fixture()
def pg_content_clean(pg_engine):
    """`pg_engine` with the content store emptied before *and after* the test body runs.

    `pg_clean`(chat metadata)과 담당이 겹치지 않으므로 함께 요청해도 된다. 세션 스코프
    `pg_engine`을 여러 테스트가 공유하므로, teardown 정리가 없으면 세션의 마지막 pg 테스트가
    남긴 행이 다음 실행(또는 실제 `data/` 트리 publish)까지 그대로 남는다.
    """

    truncate_content_tables(pg_engine)
    yield pg_engine
    truncate_content_tables(pg_engine)


@pytest.fixture()
def pg_admin_clean(pg_engine):
    """`pg_engine` with only Admin control-plane rows cleared around the test."""

    truncate_admin_tables(pg_engine)
    yield pg_engine
    truncate_admin_tables(pg_engine)
