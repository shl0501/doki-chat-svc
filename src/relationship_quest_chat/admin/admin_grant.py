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

from relationship_quest_chat.admin.canary_reset import admin_privilege_statements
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
_GRANT_FAILED = "Admin privilege grant failed; Admin API must remain stopped"

AdminConnector = Callable[[PostgresEndpoint], AbstractContextManager[Any]]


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
            runtime = PostgresEndpoint.parse(environ["RQC_DATABASE_URL"].strip())
            migration = PostgresEndpoint.parse(environ["RQC_MIGRATION_DATABASE_URL"].strip())
            content = PostgresEndpoint.parse(environ["RQC_CONTENT_DATABASE_URL"].strip())
            admin = PostgresEndpoint.parse(environ["RQC_ADMIN_DATABASE_URL"].strip())
            for endpoint in (runtime, content, admin):
                require_same_server(migration, endpoint)
        except (KeyError, AttributeError, PostgresAdminError):
            raise AdminGrantError("Admin grant database configuration is invalid") from None
        if len({runtime.database, migration.database, content.database, admin.database}) != 1:
            raise AdminGrantError("Admin grant DSNs must name the same database")
        role_entries = (
            ("RQC_DATABASE_URL", runtime.url.username),
            ("RQC_MIGRATION_DATABASE_URL", migration.url.username),
            ("RQC_CONTENT_DATABASE_URL", content.url.username),
            ("RQC_ADMIN_DATABASE_URL", admin.url.username),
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
    """Grant current and future Admin DML atomically through the migration owner."""

    statements = admin_privilege_statements(
        owner=settings.owner_role,
        admin_role=settings.admin_role,
    )
    try:
        with connect_target(settings.migration) as connection:
            with connection.transaction(), connection.cursor() as cursor:
                cursor.execute(_OWNER_IDENTITY_QUERY)
                identity = cursor.fetchone()
                if identity != (settings.owner_role, settings.owner_role):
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
