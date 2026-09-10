"""Canary reset environment and generated-role cleanup."""

from __future__ import annotations

from psycopg import sql

CANARY_BASE_ENV = {
    "RQC_DEPLOY_ENV": "canary",
    "RQC_CANARY_ADMIN_DATABASE_URL": "postgresql://admin:secret@db:5432/postgres",
    "RQC_DATABASE_URL": "postgresql+psycopg://runtime:secret@db:5432/chat_canary",
    "RQC_MIGRATION_DATABASE_URL": "postgresql+psycopg://migrator:secret@db:5432/chat_canary",
    "RQC_CONTENT_DATABASE_URL": "postgresql+psycopg://publisher:secret@db:5432/chat_canary",
    "RQC_ADMIN_DATABASE_URL": "postgresql+psycopg://control:secret@db:5432/chat_canary",
    "RQC_CANARY_DATABASE_OWNER": "migrator",
}


CANARY_ROLE_PREFIX = "rqc_role_"


def drop_generated_role(connection, role: str) -> None:
    """Drop one generated role, tolerating a role that was never created.

    `DROP OWNED BY` errors on a nonexistent role, so existence is checked first;
    otherwise a partially created role set would abort cleanup for the roles that
    do exist. Only names this module generated are ever passed here.
    """

    if not role.startswith(CANARY_ROLE_PREFIX):
        raise AssertionError(f"refusing to drop a role outside the generated set: {role}")
    exists = connection.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone()
    if exists is None:
        return
    # The role may own leftover objects if a previous stage failed, so surrender them
    # first. DROP OWNED BY only covers the current database, which is all that remains
    # once the disposable database itself has been dropped.
    connection.execute(sql.SQL("DROP OWNED BY {} CASCADE").format(sql.Identifier(role)))
    connection.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(role)))
