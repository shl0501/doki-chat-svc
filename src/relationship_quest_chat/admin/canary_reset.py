"""Guarded destructive reset of the canary chat database.

Every safety precondition is validated before a connection is opened, and no
message in this module ever renders a database URL, DSN, or credential.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Any

import sqlalchemy as sa

from relationship_quest_chat.admin.postgres_database import (
    PostgresAdminError,
    PostgresEndpoint,
    active_client_sessions,
    connect_admin,
    create_database,
    drop_database,
    require_same_server,
)

SYSTEM_DATABASES = frozenset({"postgres", "template0", "template1"})
EXPECTED_MIGRATION_REVISION = "0013_binary_chapter_outcome"

CommandRunner = Callable[[Sequence[str], Mapping[str, str]], None]
AdminConnector = Callable[[PostgresEndpoint], AbstractContextManager[Any]]

MIGRATE_COMMAND: tuple[str, ...] = ("alembic", "upgrade", "head")
PUBLISH_COMMAND: tuple[str, ...] = ("relationship-quest-content", "publish")
VERIFY_COMMAND: tuple[str, ...] = ("relationship-quest-content", "verify")


class CanaryResetError(RuntimeError):
    """The canary reset is unsafe or failed verification."""


@dataclass(frozen=True, slots=True)
class CanaryResetSettings:
    """Validated canary endpoints; construction proves the reset is safe to attempt."""

    admin: PostgresEndpoint
    target: PostgresEndpoint
    migration: PostgresEndpoint
    content: PostgresEndpoint
    owner: str

    @classmethod
    def from_env(cls, environ: Mapping[str, str], *, confirm_database: str) -> CanaryResetSettings:
        if environ.get("RQC_DEPLOY_ENV") != "canary":
            raise CanaryResetError("reset requires exact RQC_DEPLOY_ENV=canary")
        try:
            admin = PostgresEndpoint.parse(environ["RQC_CANARY_ADMIN_DATABASE_URL"])
            target = PostgresEndpoint.parse(environ["RQC_DATABASE_URL"])
            migration = PostgresEndpoint.parse(environ["RQC_MIGRATION_DATABASE_URL"])
            content = PostgresEndpoint.parse(environ["RQC_CONTENT_DATABASE_URL"])
            owner = environ["RQC_CANARY_DATABASE_OWNER"].strip()
        except (KeyError, PostgresAdminError) as exc:
            raise CanaryResetError("canary reset database configuration is invalid") from exc
        if not owner:
            raise CanaryResetError("RQC_CANARY_DATABASE_OWNER is required")
        if target.database in SYSTEM_DATABASES:
            raise CanaryResetError("refusing to reset a PostgreSQL system database")
        if confirm_database != target.database:
            raise CanaryResetError("confirmation database name does not match target")
        try:
            for endpoint in (target, migration, content):
                require_same_server(admin, endpoint)
        except PostgresAdminError as exc:
            raise CanaryResetError(str(exc)) from exc
        if admin.database == target.database:
            raise CanaryResetError(
                "admin must connect to a separate maintenance database such as postgres"
            )
        if {migration.database, content.database} != {target.database}:
            raise CanaryResetError(
                "runtime, migration, and content DSNs must name the same database"
            )
        # The recreated database is owned by RQC_CANARY_DATABASE_OWNER, so migrations
        # can only perform DDL if the migration role is exactly that owner. Falling
        # back to the runtime DML credential would fail after the destructive DROP.
        if migration.url.username != owner:
            raise CanaryResetError(
                "RQC_MIGRATION_DATABASE_URL username must equal RQC_CANARY_DATABASE_OWNER"
            )
        return cls(admin=admin, target=target, migration=migration, content=content, owner=owner)


def _run_command(command: Sequence[str], env: Mapping[str, str]) -> None:
    subprocess.run(command, check=True, env=dict(env))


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
            settlements = connection.execute(
                sa.text("SELECT count(*) FROM runtime.settlements")
            ).scalar_one()
            active_quests = connection.execute(
                sa.text(
                    "SELECT count(*) FROM content.content_pointers "
                    "WHERE kind = 'quest' AND state = 'ACTIVE'"
                )
            ).scalar_one()
        if revision != EXPECTED_MIGRATION_REVISION:
            raise CanaryResetError(
                f"invariant failed: alembic_version is not {EXPECTED_MIGRATION_REVISION}"
            )
        if int(settlements) != 0:
            raise CanaryResetError("invariant failed: runtime.settlements is not empty")
        if int(active_quests) <= 0:
            raise CanaryResetError("invariant failed: content.content_pointers has no ACTIVE quest")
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
            RQC_MIGRATION_DATABASE_URL=settings.migration.url.render_as_string(
                hide_password=False
            ),
            RQC_CONTENT_DATABASE_URL=settings.content.url.render_as_string(hide_password=False),
        )
        run_command(MIGRATE_COMMAND, env)
        run_command(PUBLISH_COMMAND, env)
        run_command(VERIFY_COMMAND, env)
        # Invariants describe what the application role can see, so they use runtime.
        verify_invariants(target_url)
    except CanaryResetError:
        raise
    except Exception as exc:
        raise CanaryResetError("canary database reset failed; traffic must remain stopped") from exc
