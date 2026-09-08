"""Real end-to-end canary reset against a nested disposable PostgreSQL database.

This test never touches the local application database. It uses
RQC_PG_TEST_ADMIN_URL purely as an admin server handle, invents its own uniquely
named target database and four genuinely distinct LOGIN roles, runs the
production reset path with real CREATE/DROP and real alembic/publish/verify
subprocesses, and drops the nested database and roles again in cleanup even when
the reset fails.

Separate migration, runtime, content, and Admin roles are the whole point: owner
parity alone lets migrations succeed while leaving application roles without any
grant on the migration-owned schemas.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator

import pytest
import sqlalchemy as sa
from psycopg import sql

from scripts.db_ops.canary_reset import (
    EXPECTED_MIGRATION_REVISION,
    CanaryResetSettings,
    reset_canary,
)
from scripts.db_ops.postgres_database import (
    PostgresEndpoint,
    connect_admin,
    drop_database,
)

pytestmark = pytest.mark.pg

ADMIN_URL_VARIABLE = "RQC_PG_TEST_ADMIN_URL"
DATABASE_PREFIX = "rqc_test_reset"
ROLE_PREFIX = "rqc_role_"
ROLE_PASSWORD = "rqc-disposable-test-only"


@pytest.fixture()
def admin_endpoint() -> PostgresEndpoint:
    raw = os.environ.get(ADMIN_URL_VARIABLE)
    if not raw:
        pytest.skip(f"{ADMIN_URL_VARIABLE} is not set; the postgres gate provides it")
    return PostgresEndpoint.parse(raw)


def drop_generated_role(connection, role: str) -> None:
    """Drop one generated role, tolerating a role that was never created.

    `DROP OWNED BY` errors on a nonexistent role, so existence is checked first;
    otherwise a partially created role set would abort cleanup for the roles that
    do exist. Only names this module generated are ever passed here.
    """

    if not role.startswith(ROLE_PREFIX):
        raise AssertionError(f"refusing to drop a role outside the generated set: {role}")
    exists = connection.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone()
    if exists is None:
        return
    # The role may own leftover objects if a previous stage failed, so surrender them
    # first. DROP OWNED BY only covers the current database, which is all that remains
    # once the disposable database itself has been dropped.
    connection.execute(sql.SQL("DROP OWNED BY {} CASCADE").format(sql.Identifier(role)))
    connection.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(role)))


@pytest.fixture()
def separated_roles(
    admin_endpoint: PostgresEndpoint,
) -> Iterator[tuple[str, str, str, str]]:
    """Create four distinct LOGIN roles and always drop them again.

    A gate role without CREATEROLE fails here rather than skipping: CI's postgres
    role must prove the separated-role contract, and a skip would prove nothing.
    """

    suffix = uuid.uuid4().hex
    roles = (
        f"{ROLE_PREFIX}mig_{suffix}",
        f"{ROLE_PREFIX}run_{suffix}",
        f"{ROLE_PREFIX}con_{suffix}",
        f"{ROLE_PREFIX}adm_{suffix}",
    )
    created: list[str] = []
    try:
        with connect_admin(admin_endpoint) as connection:
            for role in roles:
                connection.execute(
                    sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                        sql.Identifier(role), sql.Literal(ROLE_PASSWORD)
                    )
                )
                created.append(role)
        yield roles
    finally:
        # Every successfully created role is dropped even if one drop fails, so a
        # partial CREATE or a mid-test error cannot strand a role on the server.
        failures: list[Exception] = []
        with connect_admin(admin_endpoint) as connection:
            for role in created:
                try:
                    drop_generated_role(connection, role)
                except Exception as exc:  # noqa: BLE001 - report after trying them all
                    failures.append(exc)
        if failures:
            raise RuntimeError(f"failed to drop {len(failures)} disposable test role(s)")


@pytest.fixture()
def nested_database(
    admin_endpoint: PostgresEndpoint, separated_roles: tuple[str, str, str, str]
) -> Iterator[str]:
    """Name a target database the reset will create, and always drop it afterwards.

    This depends on `separated_roles` purely for teardown ordering: the database is
    owned by the migration role, so it must be dropped before that role can be.
    """

    database = f"{DATABASE_PREFIX}{uuid.uuid4().hex}"
    try:
        yield database
    finally:
        with connect_admin(admin_endpoint) as connection:
            drop_database(connection, database)


def _role_url(admin: PostgresEndpoint, role: str, database: str) -> str:
    return admin.url.set(
        drivername="postgresql+psycopg",
        username=role,
        password=ROLE_PASSWORD,
        database=database,
    ).render_as_string(hide_password=False)


def test_real_reset_bootstraps_a_nested_canary_database_for_separated_roles(
    admin_endpoint: PostgresEndpoint,
    nested_database: str,
    separated_roles: tuple[str, str, str, str],
) -> None:
    migration_role, runtime_role, content_role, admin_role = separated_roles
    assert len({migration_role, runtime_role, content_role, admin_role}) == 4

    runtime_url = _role_url(admin_endpoint, runtime_role, nested_database)
    migration_url = _role_url(admin_endpoint, migration_role, nested_database)
    content_url = _role_url(admin_endpoint, content_role, nested_database)
    admin_url = _role_url(admin_endpoint, admin_role, nested_database)

    environ = {
        "RQC_DEPLOY_ENV": "canary",
        "RQC_CANARY_ADMIN_DATABASE_URL": admin_endpoint.url.render_as_string(hide_password=False),
        "RQC_DATABASE_URL": runtime_url,
        "RQC_MIGRATION_DATABASE_URL": migration_url,
        "RQC_CONTENT_DATABASE_URL": content_url,
        "RQC_ADMIN_DATABASE_URL": admin_url,
        "RQC_CANARY_DATABASE_OWNER": migration_role,
    }
    settings = CanaryResetSettings.from_env(environ, confirm_database=nested_database)
    assert settings.target.database == nested_database
    assert settings.target.database.startswith(DATABASE_PREFIX)
    assert settings.migration.url.username == settings.owner
    assert settings.target.url.username != settings.migration.url.username
    assert settings.content.url.username != settings.migration.url.username
    assert settings.control_plane.url.username == admin_role

    # Publish runs as the content role and the invariants run as the runtime role,
    # so this only succeeds if the privilege bootstrap actually granted access.
    reset_canary(settings)

    engine = sa.create_engine(runtime_url)
    try:
        with engine.connect() as connection:
            revision = connection.execute(
                sa.text("SELECT version_num FROM alembic_version")
            ).scalar_one()
            snapshots = connection.execute(
                sa.text("SELECT count(*) FROM runtime.run_content_snapshots")
            ).scalar_one()
            character_memberships = connection.execute(
                sa.text(
                    "SELECT count(*) FROM content.release_characters rc "
                    "JOIN content.content_release_head h ON h.release_id = rc.release_id"
                )
            ).scalar_one()
            chapter_memberships = connection.execute(
                sa.text(
                    "SELECT count(*) FROM content.release_chapters rc "
                    "JOIN content.content_release_head h ON h.release_id = rc.release_id"
                )
            ).scalar_one()
            connection.execute(sa.text("SELECT count(*) FROM runtime.dialogue_turns")).scalar_one()
    finally:
        engine.dispose()

    assert revision == EXPECTED_MIGRATION_REVISION
    assert int(snapshots) == 0
    assert int(character_memberships) > 0
    assert int(chapter_memberships) > 0

    # The repository operation must leave the dedicated backoffice credential able
    # to mutate only the shared Admin schema. Bootstrap behavior lives in backoffice.
    admin_engine = sa.create_engine(admin_url)
    try:
        with admin_engine.begin() as connection:
            connection.execute(
                sa.text(
                    "INSERT INTO admin.principals "
                    "(actor_id, status, created_at, updated_at) "
                    "VALUES ('canary-owner', 'ACTIVE', now(), now())"
                )
            )
            connection.execute(
                sa.text(
                    "INSERT INTO admin.audit_events "
                    "(id, actor_id, action, target_type, target_id, metadata, created_at) "
                    "VALUES ('audit-canary-owner', 'canary-owner', 'ROLE_GRANTED', "
                    "'PRINCIPAL', 'canary-owner', '{}'::jsonb, now())"
                )
            )
            principals = connection.execute(
                sa.text("SELECT count(*) FROM admin.principals")
            ).scalar_one()
            audits = connection.execute(
                sa.text("SELECT count(*) FROM admin.audit_events")
            ).scalar_one()
    finally:
        admin_engine.dispose()
    assert int(principals) == 1
    assert int(audits) == 1


def test_runtime_role_cannot_write_published_content(
    admin_endpoint: PostgresEndpoint,
    nested_database: str,
    separated_roles: tuple[str, str, str, str],
) -> None:
    """Least privilege is a claim, so prove the runtime role is genuinely read-only."""

    migration_role, runtime_role, content_role, admin_role = separated_roles
    runtime_url = _role_url(admin_endpoint, runtime_role, nested_database)
    environ = {
        "RQC_DEPLOY_ENV": "canary",
        "RQC_CANARY_ADMIN_DATABASE_URL": admin_endpoint.url.render_as_string(hide_password=False),
        "RQC_DATABASE_URL": runtime_url,
        "RQC_MIGRATION_DATABASE_URL": _role_url(admin_endpoint, migration_role, nested_database),
        "RQC_CONTENT_DATABASE_URL": _role_url(admin_endpoint, content_role, nested_database),
        "RQC_ADMIN_DATABASE_URL": _role_url(admin_endpoint, admin_role, nested_database),
        "RQC_CANARY_DATABASE_OWNER": migration_role,
    }
    reset_canary(CanaryResetSettings.from_env(environ, confirm_database=nested_database))

    engine = sa.create_engine(runtime_url)
    try:
        with engine.connect() as connection, pytest.raises(Exception) as excinfo:
            connection.execute(sa.text("DELETE FROM content.character_versions"))
    finally:
        engine.dispose()
    assert "permission denied" in str(excinfo.value).lower()
