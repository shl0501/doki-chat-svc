from __future__ import annotations

import uuid

import pytest
import sqlalchemy as sa
from psycopg import sql

from relationship_quest_chat.adapters.http.admin_main import bootstrap_admin
from relationship_quest_chat.adapters.storage.postgres.admin_repository import (
    PostgresAdminRepository,
)
from relationship_quest_chat.admin.admin_grant import (
    AdminGrantSettings,
    grant_admin_privileges,
)

pytestmark = pytest.mark.pg

ROLE_PREFIX = "rqc_admin_grant_"
ROLE_PASSWORD = "rqc-admin-grant-disposable-only"


def _driver_cursor(engine: sa.Engine):
    raw = engine.raw_connection()
    return raw, raw.cursor()


def _execute_identifier_statement(engine: sa.Engine, statement: sql.Composed) -> None:
    raw, cursor = _driver_cursor(engine)
    try:
        cursor.execute(statement)
        raw.commit()
    finally:
        cursor.close()
        raw.close()


def test_real_admin_grant_is_repeatable_and_covers_existing_and_future_objects(
    pg_admin_clean: sa.Engine,
) -> None:
    owner_url = pg_admin_clean.url
    owner_role = owner_url.username
    assert owner_role
    admin_role = f"{ROLE_PREFIX}{uuid.uuid4().hex}"
    admin_url = owner_url.set(username=admin_role, password=ROLE_PASSWORD)
    _execute_identifier_statement(
        pg_admin_clean,
        sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
            sql.Identifier(admin_role),
            sql.Literal(ROLE_PASSWORD),
        ),
    )
    admin_engine: sa.Engine | None = None
    repository: PostgresAdminRepository | None = None
    try:
        settings = AdminGrantSettings.from_env(
            {
                "RQC_MIGRATION_DATABASE_URL": owner_url.render_as_string(hide_password=False),
                "RQC_ADMIN_DATABASE_URL": admin_url.render_as_string(hide_password=False),
            }
        )

        first = grant_admin_privileges(settings)
        second = grant_admin_privileges(settings)

        assert first == second
        assert first.statement_count == 5
        with pg_admin_clean.begin() as connection:
            connection.execute(
                sa.text(
                    "CREATE TABLE admin.admin_grant_probe "
                    "(id BIGSERIAL PRIMARY KEY, value TEXT NOT NULL)"
                )
            )

        admin_engine = sa.create_engine(admin_url)
        with admin_engine.begin() as connection:
            identifier = connection.execute(
                sa.text(
                    "INSERT INTO admin.admin_grant_probe (value) "
                    "VALUES ('future-default-grant') RETURNING id"
                )
            ).scalar_one()
            assert identifier == 1
            assert (
                connection.execute(
                    sa.text("SELECT value FROM admin.admin_grant_probe WHERE id = :id"),
                    {"id": identifier},
                ).scalar_one()
                == "future-default-grant"
            )

        repository = PostgresAdminRepository(admin_engine)
        bootstrap_admin(repository, owner_id="grant-owner")
        bootstrap_admin(repository, owner_id="grant-owner")
        with admin_engine.connect() as connection:
            assert (
                connection.execute(sa.text("SELECT count(*) FROM admin.principals")).scalar_one()
                == 1
            )
            assert (
                connection.execute(sa.text("SELECT count(*) FROM admin.audit_events")).scalar_one()
                == 1
            )
    finally:
        if repository is not None:
            repository.dispose()
        if admin_engine is not None:
            admin_engine.dispose()
        with pg_admin_clean.begin() as connection:
            connection.execute(sa.text("DROP TABLE IF EXISTS admin.admin_grant_probe"))
        for statement in (
            sql.SQL("DROP OWNED BY {} CASCADE").format(sql.Identifier(admin_role)),
            sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(admin_role)),
        ):
            _execute_identifier_statement(pg_admin_clean, statement)
