"""Fail-closed, non-destructive Admin privilege bootstrap for deployment startup."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Any

from relationship_quest_chat.admin.canary_reset import privilege_statements
from relationship_quest_chat.admin.database_env import (
    DatabaseEnvError,
    DatabaseRole,
    override_variable,
    resolve_database_url,
)
from relationship_quest_chat.admin.postgres_database import (
    PostgresAdminError,
    PostgresEndpoint,
    connect_admin,
    require_same_server,
)

_OWNER_IDENTITY_QUERY = (
    "SELECT current_user, pg_get_userbyid(datdba) "
    "FROM pg_database WHERE datname = current_database()"
)
_APPLICATION_ROLE_SAFETY_QUERY = """
WITH RECURSIVE memberships(member, granted_role) AS (
    SELECT member, roleid
    FROM pg_auth_members
    UNION
    SELECT memberships.member, inherited.roleid
    FROM memberships
    JOIN pg_auth_members AS inherited ON inherited.member = memberships.granted_role
)
SELECT
    application_role.rolname,
    application_role.rolsuper,
    application_role.rolcreatedb,
    application_role.rolcreaterole,
    application_role.rolreplication,
    application_role.rolbypassrls,
    EXISTS (
        SELECT 1
        FROM memberships
        WHERE memberships.member = application_role.oid
    ) AS has_membership
FROM pg_roles AS application_role
WHERE application_role.rolname = ANY(%s)
ORDER BY application_role.rolname
"""
_APPLICATION_SCHEMAS = ("admin", "content", "runtime", "public")
_APPLICATION_OWNERSHIP_QUERY = """
WITH expected_owner AS (
    SELECT oid
    FROM pg_roles
    WHERE rolname = %s
),
current_database_record AS (
    SELECT oid, datdba
    FROM pg_database
    WHERE datname = current_database()
),
application_roles AS (
    SELECT oid
    FROM pg_roles
    WHERE rolname = ANY(%s)
),
requested_schemas(nspname) AS (
    SELECT unnest(%s::text[])
),
application_schemas AS (
    SELECT namespace.oid, namespace.nspname, namespace.nspowner
    FROM pg_namespace AS namespace
    JOIN requested_schemas USING (nspname)
)
SELECT COALESCE(
    (
        SELECT database_record.datdba = owner_role.oid
        FROM current_database_record AS database_record
        CROSS JOIN expected_owner AS owner_role
    )
    AND (
        SELECT count(*) FROM application_schemas
    ) = (
        SELECT count(*) FROM requested_schemas
    )
    AND NOT EXISTS (
        SELECT 1
        FROM application_schemas AS namespace
        CROSS JOIN expected_owner AS owner_role
        WHERE namespace.nspowner <> owner_role.oid
          AND NOT (
              namespace.nspname = 'public'
              AND pg_get_userbyid(namespace.nspowner) = 'pg_database_owner'
          )
    )
    AND NOT EXISTS (
        SELECT 1
        FROM pg_class AS relation
        JOIN application_schemas AS namespace ON namespace.oid = relation.relnamespace
        CROSS JOIN expected_owner AS owner_role
        WHERE namespace.nspname <> 'public'
          AND relation.relowner <> owner_role.oid
    )
    AND NOT EXISTS (
        SELECT 1
        FROM pg_proc AS routine
        JOIN application_schemas AS namespace ON namespace.oid = routine.pronamespace
        CROSS JOIN expected_owner AS owner_role
        WHERE namespace.nspname <> 'public'
          AND routine.proowner <> owner_role.oid
    )
    AND NOT EXISTS (
        SELECT 1
        FROM pg_type AS type_record
        JOIN application_schemas AS namespace ON namespace.oid = type_record.typnamespace
        CROSS JOIN expected_owner AS owner_role
        WHERE namespace.nspname <> 'public'
          AND type_record.typowner <> owner_role.oid
    )
    AND NOT EXISTS (
        SELECT 1
        FROM pg_shdepend AS dependency
        JOIN application_roles AS application_role
          ON application_role.oid = dependency.refobjid
        CROSS JOIN current_database_record AS database_record
        WHERE dependency.refclassid = 'pg_authid'::regclass
          AND dependency.deptype = 'o'
          AND (
              dependency.dbid = database_record.oid
              OR (
                  dependency.dbid = 0
                  AND dependency.classid = 'pg_database'::regclass
                  AND dependency.objid = database_record.oid
              )
          )
    ),
    FALSE
) AS ownership_safe
"""
_GRANT_FAILED = "Admin privilege grant failed; Admin API must remain stopped"

AdminConnector = Callable[[PostgresEndpoint], AbstractContextManager[Any]]


def _endpoint(environ: Mapping[str, str], role: DatabaseRole) -> PostgresEndpoint:
    """Parse the role DSN from either the whole-URL or the CHAT_DB_* pieces form."""

    url = resolve_database_url(environ, role)
    if url is None:
        raise KeyError(override_variable(role))
    return PostgresEndpoint.parse(url)


class AdminGrantError(RuntimeError):
    """Admin privilege configuration or execution failed without exposing a DSN."""


@dataclass(frozen=True, slots=True)
class AdminGrantSettings:
    runtime: PostgresEndpoint
    migration: PostgresEndpoint
    content: PostgresEndpoint
    admin: PostgresEndpoint
    database: str
    runtime_role: str
    owner_role: str
    content_role: str
    admin_role: str

    @classmethod
    def from_env(cls, environ: Mapping[str, str]) -> AdminGrantSettings:
        try:
            runtime = _endpoint(environ, "runtime")
            migration = _endpoint(environ, "migration")
            content = _endpoint(environ, "content")
            admin = _endpoint(environ, "admin")
            for endpoint in (runtime, content, admin):
                require_same_server(migration, endpoint)
        except (KeyError, AttributeError, DatabaseEnvError, PostgresAdminError):
            raise AdminGrantError("Admin grant database configuration is invalid") from None
        if len({runtime.database, migration.database, content.database, admin.database}) != 1:
            raise AdminGrantError("Admin grant DSNs must name the same database")
        role_entries = (
            (override_variable("runtime"), runtime.url.username),
            (override_variable("migration"), migration.url.username),
            (override_variable("content"), content.url.username),
            (override_variable("admin"), admin.url.username),
        )
        for variable, role in role_entries:
            if not role or not role.strip():
                raise AdminGrantError(f"{variable} must include a PostgreSQL role")
        roles = tuple(role for _variable, role in role_entries)
        if len(set(roles)) != len(roles):
            raise AdminGrantError(
                "runtime, migration, content, and Admin DSNs must use distinct PostgreSQL roles"
            )
        runtime_role, owner_role, content_role, admin_role = roles
        return cls(
            runtime=runtime,
            migration=migration,
            content=content,
            admin=admin,
            database=migration.database,
            runtime_role=runtime_role,
            owner_role=owner_role,
            content_role=content_role,
            admin_role=admin_role,
        )


@dataclass(frozen=True, slots=True)
class AdminGrantReport:
    event: str
    database: str
    owner_role: str
    admin_role: str
    statement_count: int

    def as_dict(self) -> dict[str, object]:
        return {
            "event": self.event,
            "database": self.database,
            "ownerRole": self.owner_role,
            "adminRole": self.admin_role,
            "statementCount": self.statement_count,
        }


def grant_admin_privileges(
    settings: AdminGrantSettings,
    *,
    connect_target: AdminConnector = connect_admin,
) -> AdminGrantReport:
    """Converge all application roles to the least-privilege deployment policy."""

    statements = privilege_statements(
        database=settings.database,
        owner=settings.owner_role,
        runtime_role=settings.runtime_role,
        content_role=settings.content_role,
        admin_role=settings.admin_role,
    )
    try:
        with connect_target(settings.migration) as connection:
            with connection.transaction(), connection.cursor() as cursor:
                cursor.execute(_OWNER_IDENTITY_QUERY)
                identity = cursor.fetchone()
                if identity != (settings.owner_role, settings.owner_role):
                    raise AdminGrantError(_GRANT_FAILED)
                application_roles = {
                    settings.runtime_role,
                    settings.content_role,
                    settings.admin_role,
                }
                cursor.execute(_APPLICATION_ROLE_SAFETY_QUERY, (list(application_roles),))
                role_safety = cursor.fetchall()
                if {row[0] for row in role_safety} != application_roles or any(
                    any(row[1:]) for row in role_safety
                ):
                    raise AdminGrantError(_GRANT_FAILED)
                cursor.execute(
                    _APPLICATION_OWNERSHIP_QUERY,
                    (
                        settings.owner_role,
                        list(application_roles),
                        list(_APPLICATION_SCHEMAS),
                    ),
                )
                if cursor.fetchone() != (True,):
                    raise AdminGrantError(_GRANT_FAILED)
                for statement in statements:
                    cursor.execute(statement)
    except Exception:
        raise AdminGrantError(_GRANT_FAILED) from None
    return AdminGrantReport(
        event="admin_privileges_granted",
        database=settings.database,
        owner_role=settings.owner_role,
        admin_role=settings.admin_role,
        statement_count=len(statements),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Grant Admin PostgreSQL privileges before starting the private Admin API.",
    )
    parser.parse_args(argv)
    try:
        settings = AdminGrantSettings.from_env(os.environ)
        report = grant_admin_privileges(settings)
    except AdminGrantError as error:
        print(str(error), file=sys.stderr)
        return 1
    print(json.dumps(report.as_dict(), ensure_ascii=True, sort_keys=True, separators=(",", ":")))
    return 0


__all__ = [
    "AdminGrantError",
    "AdminGrantReport",
    "AdminGrantSettings",
    "grant_admin_privileges",
    "main",
]


if __name__ == "__main__":
    raise SystemExit(main())
