"""Disposable PostgreSQL identity checks and table cleanup shared by pg fixtures.

`tests/conftest.py` only declares fixtures; every reusable piece lives here so tests
and tooling never import `tests.conftest`.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping

import pytest

from scripts.db_ops.postgres_database import (
    PostgresAdminError,
    PostgresEndpoint,
    require_same_server,
)
from tests.support.paths import REPO_ROOT

DISPOSABLE_DATABASE = re.compile(r"rqc_test_[a-z0-9]+")
GATE_DATABASE_VARIABLE = "RQC_PG_TEST_DATABASE"
CHILD_DATABASE_URL_VARIABLES = (
    "RQC_DATABASE_URL",
    "RQC_MIGRATION_DATABASE_URL",
    "RQC_CONTENT_DATABASE_URL",
    "RQC_ADMIN_DATABASE_URL",
)
RETIRED_AXIS_DEFAULTS = (
    ("familiarity", 10),
    ("trust", 10),
    ("comfort", 10),
    ("attraction", 5),
)


class PostgresTestConfigurationError(pytest.UsageError):
    """A reachable PostgreSQL target was not proven to be gate-owned and disposable."""


def validated_postgres_endpoint(raw: str, *, variable: str) -> PostgresEndpoint:
    try:
        return PostgresEndpoint.parse(raw)
    except PostgresAdminError:
        raise PostgresTestConfigurationError(
            f"refusing destructive PostgreSQL tests: {variable} must be a valid "
            "PostgreSQL database URL"
        ) from None


def read_current_database_read_only(engine) -> str:
    with engine.connect() as connection:
        connection.exec_driver_sql("SET TRANSACTION READ ONLY")
        return connection.exec_driver_sql("SELECT current_database()").scalar_one()


def require_disposable_postgres_identity(
    database: str,
    environ: Mapping[str, str],
    *,
    runtime: PostgresEndpoint | None = None,
) -> str:
    expected = environ.get(GATE_DATABASE_VARIABLE)
    if (
        not isinstance(database, str)
        or DISPOSABLE_DATABASE.fullmatch(database) is None
        or expected != database
    ):
        raise PostgresTestConfigurationError(
            "refusing destructive PostgreSQL tests: current_database() must be the exact "
            "gate-created rqc_test_* database"
        )

    runtime = runtime or validated_postgres_endpoint(
        environ.get("RQC_DATABASE_URL", ""),
        variable="RQC_DATABASE_URL",
    )

    for variable in CHILD_DATABASE_URL_VARIABLES:
        endpoint = (
            runtime
            if variable == "RQC_DATABASE_URL"
            else validated_postgres_endpoint(environ.get(variable, ""), variable=variable)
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

    database = read_current_database_read_only(engine)
    return require_disposable_postgres_identity(database, environ)


def seed_retired_axis_defaults(engine) -> None:
    """Make current run creation work against a pre-0024 schema.

    Those columns were ``NOT NULL`` without server defaults. The retired writer
    supplied the values directly, while the current writer no longer knows about
    them, so migration-window tests temporarily restore the old values here.
    """

    import sqlalchemy as sa

    with engine.begin() as connection:
        for name, default in RETIRED_AXIS_DEFAULTS:
            connection.execute(
                sa.text(
                    "ALTER TABLE runtime.chapter_run_aggregate "
                    f"ALTER COLUMN {name} SET DEFAULT {default}"
                )
            )


def open_disposable_engine():
    """Yield an engine against the gate-owned disposable PostgreSQL, migrated to head.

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

    runtime = validated_postgres_endpoint(url, variable="RQC_DATABASE_URL")
    engine = sa.create_engine(runtime.url, future=True)

    unreachable = False
    try:
        database = read_current_database_read_only(engine)
    except Exception:  # noqa: BLE001 - unreachable DB must skip, not error
        engine.dispose()
        unreachable = True
    if unreachable:
        pytest.skip("RQC_DATABASE_URL is set but unreachable")
    try:
        require_disposable_postgres_identity(database, os.environ, runtime=runtime)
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

    command.upgrade(Config(str(REPO_ROOT / "alembic.ini")), "head")
    yield engine
    engine.dispose()


def truncate_content_tables(engine) -> None:
    """Clear the immutable aggregate store between PostgreSQL tests.

    설계 §5.1의 "UPDATE·DELETE 없음"은 **애플리케이션과 publish 경로의 규약**이며 테스트
    하네스에는 적용되지 않는다(§11.3).
    """

    import sqlalchemy as sa

    with engine.begin() as conn:
        conn.execute(sa.text("TRUNCATE content.content_releases CASCADE"))
        conn.execute(sa.text("TRUNCATE content.chapters, content.characters CASCADE"))
        conn.execute(sa.text("TRUNCATE content.generation_profile_versions CASCADE"))


def truncate_admin_tables(engine) -> None:
    """Mutable Admin test state only; runtime and published content are untouched."""

    import sqlalchemy as sa

    from relationship_quest_chat.adapters.storage.postgres.admin_schema import admin_metadata

    tables = ", ".join(f'"{table.schema}"."{table.name}"' for table in admin_metadata.sorted_tables)
    with engine.begin() as conn:
        conn.execute(sa.text(f"TRUNCATE {tables} CASCADE"))


def content_clean_scope(engine):
    """Truncate the content store before and after the caller's body (fixture core)."""

    truncate_content_tables(engine)
    yield engine
    truncate_content_tables(engine)


__all__ = [
    "CHILD_DATABASE_URL_VARIABLES",
    "DISPOSABLE_DATABASE",
    "GATE_DATABASE_VARIABLE",
    "PostgresTestConfigurationError",
    "RETIRED_AXIS_DEFAULTS",
    "content_clean_scope",
    "open_disposable_engine",
    "read_current_database_read_only",
    "require_disposable_postgres_identity",
    "seed_retired_axis_defaults",
    "truncate_admin_tables",
    "truncate_content_tables",
    "validated_postgres_endpoint",
    "verify_disposable_postgres_database",
]
