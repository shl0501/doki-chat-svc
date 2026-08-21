"""Real end-to-end canary reset against a nested disposable PostgreSQL database.

This test never touches the local application database. It uses
RQC_PG_TEST_ADMIN_URL purely as an admin server handle, invents its own uniquely
named target database, runs the production reset path with real CREATE/DROP and
real alembic/publish/verify subprocesses, and drops the nested database again in
cleanup even when the reset fails.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator

import pytest
import sqlalchemy as sa

from relationship_quest_chat.admin.canary_reset import (
    EXPECTED_MIGRATION_REVISION,
    CanaryResetSettings,
    reset_canary,
)
from relationship_quest_chat.admin.postgres_database import (
    PostgresEndpoint,
    connect_admin,
    drop_database,
)

pytestmark = pytest.mark.pg

ADMIN_URL_VARIABLE = "RQC_PG_TEST_ADMIN_URL"
DATABASE_PREFIX = "rqc_reset_"


@pytest.fixture()
def admin_endpoint() -> PostgresEndpoint:
    raw = os.environ.get(ADMIN_URL_VARIABLE)
    if not raw:
        pytest.skip(f"{ADMIN_URL_VARIABLE} is not set; the postgres gate provides it")
    return PostgresEndpoint.parse(raw)


@pytest.fixture()
def nested_database(admin_endpoint: PostgresEndpoint) -> Iterator[str]:
    """Name a target database the reset will create, and always drop it afterwards."""

    database = f"{DATABASE_PREFIX}{uuid.uuid4().hex}"
    print(f"canary reset integration: nested disposable database {database}")
    try:
        yield database
    finally:
        with connect_admin(admin_endpoint) as connection:
            drop_database(connection, database)
            print(f"canary reset integration: dropped nested database {database}")


def test_real_reset_bootstraps_a_nested_canary_database(
    admin_endpoint: PostgresEndpoint, nested_database: str
) -> None:
    target_url = admin_endpoint.url.set(
        drivername="postgresql+psycopg", database=nested_database
    ).render_as_string(hide_password=False)
    owner = admin_endpoint.url.username
    assert owner, "admin URL must carry a role to own the recreated database"

    environ = {
        "RQC_DEPLOY_ENV": "canary",
        "RQC_CANARY_ADMIN_DATABASE_URL": admin_endpoint.url.render_as_string(hide_password=False),
        "RQC_DATABASE_URL": target_url,
        "RQC_MIGRATION_DATABASE_URL": target_url,
        "RQC_CONTENT_DATABASE_URL": target_url,
        "RQC_CANARY_DATABASE_OWNER": owner,
    }
    settings = CanaryResetSettings.from_env(environ, confirm_database=nested_database)
    assert settings.target.database == nested_database
    assert settings.target.database.startswith(DATABASE_PREFIX)
    # The reset must bootstrap through the validated migration/content endpoints, and
    # the migration role must be the owner of the database it is about to create.
    assert settings.migration.database == nested_database
    assert settings.content.database == nested_database
    assert settings.migration.url.username == settings.owner

    reset_canary(settings)

    engine = sa.create_engine(target_url)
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
    finally:
        engine.dispose()

    assert revision == EXPECTED_MIGRATION_REVISION
    assert int(settlements) == 0
    assert int(active_quests) > 0
