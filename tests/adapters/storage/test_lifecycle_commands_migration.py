"""Migration rollback cannot discard accepted lifecycle work."""

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config

from tests.support.paths import REPO_ROOT
from tests.support.postgres import bridge_locale_axis, seed_retired_axis_defaults
from tests.support.run_scenarios import created_run, postgres_contract_repository

pytestmark = pytest.mark.pg


def test_downgrade_refuses_unacknowledged_lifecycle_command(fresh_database):  # noqa: F811
    config = Config(str(REPO_ROOT / "alembic.ini"))
    command.upgrade(config, "0014_lifecycle_commands")
    # 0024 이전 writer가 직접 쓰던 은퇴 축 컬럼을 현재 writer 대신 시험에서 채운다.
    seed_retired_axis_defaults(fresh_database)
    # 현행 writer는 항상 locale을 쓰므로 pre-0025 윈도우에도 0025 DDL을 임시로 올린다.
    undo_locale_bridge = bridge_locale_axis(fresh_database)
    repository = postgres_contract_repository(fresh_database)
    created_run(repository, "migration-lifecycle", user_id="owner")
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
    # 브리지를 치워야 뒤따르는 upgrade(head)가 0025를 다시 적용할 수 있다.
    undo_locale_bridge()
    command.upgrade(config, "head")
