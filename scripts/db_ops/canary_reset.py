"""Guarded destructive reset of the canary chat database.

Every safety precondition is validated before a connection is opened, and no
message in this module ever renders a database URL, DSN, or credential.
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Any

import sqlalchemy as sa
from psycopg import sql

from relationship_quest_chat.adapters.storage.postgres.admin_schema import ADMIN_SCHEMA
from scripts.db_ops.database_env import (
    DatabaseEnvError,
    DatabaseRole,
    override_variable,
    resolve_database_url,
)
from scripts.db_ops.postgres_database import (
    PostgresAdminError,
    PostgresEndpoint,
    active_client_sessions,
    connect_admin,
    create_database,
    drop_database,
    require_same_server,
)

SYSTEM_DATABASES = frozenset({"postgres", "template0", "template1"})
EXPECTED_MIGRATION_REVISION = "0029_generation_text_fingerprint"

RUNTIME_SCHEMA = "runtime"
CONTENT_SCHEMA = "content"
PUBLIC_SCHEMA = "public"
ALEMBIC_VERSION_TABLE = "alembic_version"
DML = "SELECT, INSERT, UPDATE, DELETE"

# Application schemas the privilege stage covers. `test_every_application_schema_has_
# grant_coverage` fails if a new mapped schema appears without a matching grant.
GRANTED_SCHEMAS = (RUNTIME_SCHEMA, CONTENT_SCHEMA, ADMIN_SCHEMA)

CommandRunner = Callable[[Sequence[str], Mapping[str, str]], None]
AdminConnector = Callable[[PostgresEndpoint], AbstractContextManager[Any]]

MIGRATE_COMMAND: tuple[str, ...] = ("alembic", "upgrade", "head")
CONTENT_RELEASE_COMMAND: tuple[str, ...] = (
    sys.executable,
    "-m",
    "scripts.db_ops.content_release",
)
PUBLISH_COMMAND: tuple[str, ...] = (*CONTENT_RELEASE_COMMAND, "publish")
VERIFY_COMMAND: tuple[str, ...] = (*CONTENT_RELEASE_COMMAND, "verify")


class CanaryResetError(RuntimeError):
    """The canary reset is unsafe or failed verification."""


def _role_endpoint(environ: Mapping[str, str], role: DatabaseRole) -> PostgresEndpoint:
    """Parse a role DSN given as a whole RQC_*_DATABASE_URL or as CHAT_DB_* pieces."""

    url = resolve_database_url(environ, role)
    if url is None:
        raise KeyError(override_variable(role))
    return PostgresEndpoint.parse(url)


@dataclass(frozen=True, slots=True)
class CanaryResetSettings:
    """Validated canary endpoints; construction proves the reset is safe to attempt."""

    admin: PostgresEndpoint
    target: PostgresEndpoint
    migration: PostgresEndpoint
    content: PostgresEndpoint
    control_plane: PostgresEndpoint
    owner: str

    @classmethod
    def from_env(cls, environ: Mapping[str, str], *, confirm_database: str) -> CanaryResetSettings:
        if environ.get("RQC_DEPLOY_ENV") != "canary":
            raise CanaryResetError("reset requires exact RQC_DEPLOY_ENV=canary")
        try:
            admin = PostgresEndpoint.parse(environ["RQC_CANARY_ADMIN_DATABASE_URL"])
            target = _role_endpoint(environ, "runtime")
            migration = _role_endpoint(environ, "migration")
            content = _role_endpoint(environ, "content")
            control_plane = _role_endpoint(environ, "admin")
            owner = environ["RQC_CANARY_DATABASE_OWNER"].strip()
        except (KeyError, DatabaseEnvError, PostgresAdminError) as exc:
            raise CanaryResetError("canary reset database configuration is invalid") from exc
        if not owner:
            raise CanaryResetError("RQC_CANARY_DATABASE_OWNER is required")
        if target.database in SYSTEM_DATABASES:
            raise CanaryResetError("refusing to reset a PostgreSQL system database")
        if confirm_database != target.database:
            raise CanaryResetError("confirmation database name does not match target")
        try:
            for endpoint in (target, migration, content, control_plane):
                require_same_server(admin, endpoint)
        except PostgresAdminError as exc:
            raise CanaryResetError(str(exc)) from exc
        if admin.database == target.database:
            raise CanaryResetError(
                "admin must connect to a separate maintenance database such as postgres"
            )
        # Grants are composed from these usernames, so each must be present before any
        # connection or mutation. The messages name the variable, never its value.
        for variable, endpoint in (
            (override_variable("runtime"), target),
            (override_variable("migration"), migration),
            (override_variable("content"), content),
            (override_variable("admin"), control_plane),
        ):
            username = endpoint.url.username
            if not username or not username.strip():
                raise CanaryResetError(f"{variable} must include a PostgreSQL role")
        if {migration.database, content.database, control_plane.database} != {target.database}:
            raise CanaryResetError(
                "runtime, migration, content, and Admin DSNs must name the same database"
            )
        # The recreated database is owned by RQC_CANARY_DATABASE_OWNER, so migrations
        # can only perform DDL if the migration role is exactly that owner. Falling
        # back to the runtime DML credential would fail after the destructive DROP.
        if migration.url.username != owner:
            raise CanaryResetError(
                "RQC_MIGRATION_DATABASE_URL username must equal RQC_CANARY_DATABASE_OWNER"
            )
        if control_plane.url.username in {
            target.url.username,
            migration.url.username,
            content.url.username,
        }:
            raise CanaryResetError("RQC_ADMIN_DATABASE_URL must use a dedicated PostgreSQL role")
        if (
            len(
                {
                    target.url.username,
                    migration.url.username,
                    content.url.username,
                    control_plane.url.username,
                }
            )
            != 4
        ):
            raise CanaryResetError(
                "runtime, migration, content, and Admin DSNs must use distinct PostgreSQL roles"
            )
        return cls(
            admin=admin,
            target=target,
            migration=migration,
            content=content,
            control_plane=control_plane,
            owner=owner,
        )


def _run_command(command: Sequence[str], env: Mapping[str, str]) -> None:
    subprocess.run(command, check=True, env=dict(env))


def admin_privilege_statements(*, owner: str, admin_role: str) -> tuple[sql.Composed, ...]:
    """Compose the non-destructive Admin grants shared by reset and production startup."""

    for label, role in (("owner", owner), ("Admin role", admin_role)):
        if not role or not role.strip():
            raise ValueError(f"{label} must be a non-empty PostgreSQL role name")

    owner_id = sql.Identifier(owner)
    admin_id = sql.Identifier(admin_role)
    admin_schema = sql.Identifier(ADMIN_SCHEMA)
    dml = sql.SQL(DML)
    return (
        sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(admin_schema, admin_id),
        sql.SQL("GRANT {} ON ALL TABLES IN SCHEMA {} TO {}").format(
            dml,
            admin_schema,
            admin_id,
        ),
        sql.SQL("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA {} TO {}").format(
            admin_schema,
            admin_id,
        ),
        sql.SQL(
            "ALTER DEFAULT PRIVILEGES FOR ROLE {} IN SCHEMA {} GRANT {} ON TABLES TO {}"
        ).format(owner_id, admin_schema, dml, admin_id),
        sql.SQL(
            "ALTER DEFAULT PRIVILEGES FOR ROLE {} IN SCHEMA {} "
            "GRANT USAGE, SELECT ON SEQUENCES TO {}"
        ).format(owner_id, admin_schema, admin_id),
    )


def privilege_statements(
    *,
    database: str,
    owner: str,
    runtime_role: str,
    content_role: str,
    admin_role: str,
) -> tuple[sql.Composed, ...]:
    """Compose the least-privilege grants the recreated database needs.

    `alembic upgrade head` runs as the migration owner, so every schema, table, and
    sequence it creates is owned by that role and is unreachable by the runtime and
    content roles until these grants run. Nothing here grants CREATE, ownership, or
    `WITH GRANT OPTION`; every role name is quoted as an identifier.
    """

    for label, role in (
        ("database", database),
        ("owner", owner),
        ("runtime role", runtime_role),
        ("content role", content_role),
        ("Admin role", admin_role),
    ):
        if not role or not role.strip():
            raise ValueError(f"{label} must be a non-empty PostgreSQL role name")

    database_id = sql.Identifier(database)
    owner_id = sql.Identifier(owner)
    runtime_id = sql.Identifier(runtime_role)
    content_id = sql.Identifier(content_role)
    admin_id = sql.Identifier(admin_role)
    runtime_schema = sql.Identifier(RUNTIME_SCHEMA)
    content_schema = sql.Identifier(CONTENT_SCHEMA)
    public_schema = sql.Identifier(PUBLIC_SCHEMA)
    dml = sql.SQL(DML)

    def grant_schema(schema: sql.Identifier, role: sql.Identifier) -> sql.Composed:
        return sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(schema, role)

    def grant_tables(
        privileges: sql.SQL, schema: sql.Identifier, role: sql.Identifier
    ) -> sql.Composed:
        return sql.SQL("GRANT {} ON ALL TABLES IN SCHEMA {} TO {}").format(privileges, schema, role)

    def grant_sequences(schema: sql.Identifier, role: sql.Identifier) -> sql.Composed:
        return sql.SQL("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA {} TO {}").format(
            schema, role
        )

    def default_tables(
        privileges: sql.SQL, schema: sql.Identifier, role: sql.Identifier
    ) -> sql.Composed:
        return sql.SQL(
            "ALTER DEFAULT PRIVILEGES FOR ROLE {} IN SCHEMA {} GRANT {} ON TABLES TO {}"
        ).format(owner_id, schema, privileges, role)

    def default_sequences(schema: sql.Identifier, role: sql.Identifier) -> sql.Composed:
        return sql.SQL(
            "ALTER DEFAULT PRIVILEGES FOR ROLE {} IN SCHEMA {} "
            "GRANT USAGE, SELECT ON SEQUENCES TO {}"
        ).format(owner_id, schema, role)

    schemas = (
        sql.Identifier(ADMIN_SCHEMA),
        content_schema,
        runtime_schema,
        public_schema,
    )
    application_roles = (runtime_id, content_id, admin_id)

    def revoke_all(
        schema: sql.Identifier,
        role: sql.Identifier | sql.SQL,
    ) -> tuple[sql.Composed, ...]:
        return (
            sql.SQL("REVOKE ALL PRIVILEGES ON SCHEMA {} FROM {}").format(schema, role),
            sql.SQL("REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA {} FROM {}").format(
                schema, role
            ),
            sql.SQL("REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA {} FROM {}").format(
                schema, role
            ),
            sql.SQL(
                "ALTER DEFAULT PRIVILEGES FOR ROLE {} IN SCHEMA {} "
                "REVOKE ALL PRIVILEGES ON TABLES FROM {}"
            ).format(owner_id, schema, role),
            sql.SQL(
                "ALTER DEFAULT PRIVILEGES FOR ROLE {} IN SCHEMA {} "
                "REVOKE ALL PRIVILEGES ON SEQUENCES FROM {}"
            ).format(owner_id, schema, role),
        )

    return (
        # Reset database and object ACLs first so rerunning this stage converges from
        # legacy broad grants and also removes any lingering grant options.
        sql.SQL("REVOKE ALL PRIVILEGES ON DATABASE {} FROM PUBLIC").format(database_id),
        *(statement for schema in schemas for statement in revoke_all(schema, sql.SQL("PUBLIC"))),
        *(
            statement
            for role in application_roles
            for statement in (
                sql.SQL("REVOKE ALL PRIVILEGES ON DATABASE {} FROM {}").format(database_id, role),
                *(item for schema in schemas for item in revoke_all(schema, role)),
            )
        ),
        *(
            sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(database_id, role)
            for role in application_roles
        ),
        # Content publisher: read/write the content schema it maintains.
        grant_schema(content_schema, content_id),
        grant_tables(dml, content_schema, content_id),
        grant_sequences(content_schema, content_id),
        default_tables(dml, content_schema, content_id),
        default_sequences(content_schema, content_id),
        # Runtime: read/write its own schema, read-only on published content.
        grant_schema(runtime_schema, runtime_id),
        grant_schema(content_schema, runtime_id),
        grant_tables(dml, runtime_schema, runtime_id),
        grant_sequences(runtime_schema, runtime_id),
        grant_tables(sql.SQL("SELECT"), content_schema, runtime_id),
        default_tables(dml, runtime_schema, runtime_id),
        default_sequences(runtime_schema, runtime_id),
        default_tables(sql.SQL("SELECT"), content_schema, runtime_id),
        # Admin API: mutable control-plane metadata through a dedicated role.
        *admin_privilege_statements(owner=owner, admin_role=admin_role),
        # Runtime reset invariants and the backoffice startup fence read only the
        # migration revision from public; neither role receives broad public access.
        grant_schema(public_schema, runtime_id),
        grant_schema(public_schema, admin_id),
        sql.SQL("GRANT SELECT ON {}.{} TO {}").format(
            public_schema, sql.Identifier(ALEMBIC_VERSION_TABLE), runtime_id
        ),
        sql.SQL("GRANT SELECT ON {}.{} TO {}").format(
            public_schema, sql.Identifier(ALEMBIC_VERSION_TABLE), admin_id
        ),
    )


def _grant_privileges(
    settings: CanaryResetSettings,
    *,
    connect_target: Callable[[PostgresEndpoint], AbstractContextManager[Any]] = connect_admin,
) -> None:
    """Grant least-privilege access as the migration owner that created the objects."""

    statements = privilege_statements(
        database=settings.target.database,
        owner=settings.owner,
        runtime_role=settings.target.url.username or "",
        content_role=settings.content.url.username or "",
        admin_role=settings.control_plane.url.username or "",
    )
    # connect_admin is autocommit because DROP/CREATE DATABASE cannot run in a
    # transaction, but grants can and must: a partially granted database looks
    # bootstrapped while leaving a role unable to work.
    with connect_target(settings.migration) as connection:
        with connection.transaction(), connection.cursor() as cursor:
            for statement in statements:
                cursor.execute(statement)


def _verify_invariants(
    target_url: str,
    *,
    create_engine: Callable[[str], sa.Engine] = sa.create_engine,
) -> None:
    """Assert the freshly bootstrapped canary database, naming only failed invariants."""

    engine = create_engine(target_url)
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
        if revision != EXPECTED_MIGRATION_REVISION:
            raise CanaryResetError(
                f"invariant failed: alembic_version is not {EXPECTED_MIGRATION_REVISION}"
            )
        if int(snapshots) != 0:
            raise CanaryResetError("invariant failed: runtime.run_content_snapshots is not empty")
        if int(character_memberships) <= 0:
            raise CanaryResetError("invariant failed: release head has no characters")
        if int(chapter_memberships) <= 0:
            raise CanaryResetError("invariant failed: release head has no chapters")
    finally:
        engine.dispose()


def reset_canary(
    settings: CanaryResetSettings,
    *,
    connect: AdminConnector = connect_admin,
    sessions: Callable[..., int] = active_client_sessions,
    drop: Callable[..., None] = drop_database,
    create: Callable[..., None] = create_database,
    run_command: CommandRunner = _run_command,
    verify_invariants: Callable[[str], None] = _verify_invariants,
    grant_privileges: Callable[[CanaryResetSettings], None] = _grant_privileges,
) -> None:
    """Drop, recreate, and re-bootstrap the canary database, stopping at the first failure."""

    try:
        with connect(settings.admin) as connection:
            if sessions(connection, settings.target.database):
                raise CanaryResetError(
                    "target database still has active client sessions; stop API and workers"
                )
            drop(connection, settings.target.database)
            create(connection, settings.target.database, settings.owner)
        target_url = settings.target.url.render_as_string(hide_password=False)
        env = dict(os.environ)
        env.update(
            RQC_DATABASE_URL=target_url,
            RQC_MIGRATION_DATABASE_URL=settings.migration.url.render_as_string(hide_password=False),
            RQC_CONTENT_DATABASE_URL=settings.content.url.render_as_string(hide_password=False),
            RQC_ADMIN_DATABASE_URL=settings.control_plane.url.render_as_string(hide_password=False),
        )
        run_command(MIGRATE_COMMAND, env)
        # Migration ran as the owner, so its objects are unreachable to the runtime and
        # content/Admin roles until this stage grants access. Publish, Admin startup,
        # and the invariants below depend on it.
        grant_privileges(settings)
        run_command(PUBLISH_COMMAND, env)
        run_command(VERIFY_COMMAND, env)
        # Invariants describe what the application role can see, so they use runtime.
        verify_invariants(target_url)
    except CanaryResetError:
        raise
    except Exception as exc:
        raise CanaryResetError("canary database reset failed; traffic must remain stopped") from exc
