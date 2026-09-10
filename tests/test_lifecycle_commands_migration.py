"""Migration rollback cannot discard accepted lifecycle work."""

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config

from tests.support.paths import REPO_ROOT
from tests.test_fresh_migration_path import fresh_database  # noqa: F401
from tests.test_split_run_repository_contract import _created, postgres_contract_repository

pytestmark = pytest.mark.pg


def test_downgrade_refuses_unacknowledged_lifecycle_command(fresh_database):  # noqa: F811
    config = Config(str(REPO_ROOT / "alembic.ini"))
    command.upgrade(config, "0014_lifecycle_commands")
    repository = postgres_contract_repository(fresh_database)
    _created(repository, "migration-lifecycle", user_id="owner")
    with fresh_database.begin() as connection:
        header = connection.execute(
            sa.text(
                "SELECT character_uid, chapter_uid FROM runtime.chapter_runs "
                "WHERE id = 'migration-lifecycle'"
            )
        ).one()
        connection.execute(
            sa.text(
                "INSERT INTO runtime.lifecycle_commands "
                "(operation_id, run_id, user_id, character_uid, chapter_uid, "
                "command_kind, client_action_id, request_fingerprint) VALUES "
                "('migration-operation', 'migration-lifecycle', 'owner', "
                ":character_uid, :chapter_uid, 'FINALIZE', "
                "'migration-operation', :fingerprint)"
            ),
            {
                "character_uid": header.character_uid,
                "chapter_uid": header.chapter_uid,
                "fingerprint": "a" * 64,
            },
        )

    with pytest.raises(RuntimeError, match="drain and acknowledge"):
        command.downgrade(config, "0013_session_aliases")

    with fresh_database.begin() as connection:
        connection.execute(
            sa.text(
                "UPDATE runtime.lifecycle_commands SET acked_at = now() "
                "WHERE operation_id = 'migration-operation'"
            )
        )
    command.downgrade(config, "0013_session_aliases")
    assert "lifecycle_commands" not in sa.inspect(fresh_database).get_table_names(
        schema="runtime"
    )
    command.upgrade(config, "head")
