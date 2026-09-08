"""The additive lookup index preserves source results and pending work."""

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config

from tests.conftest import _REPO_ROOT
from tests.test_fresh_migration_path import fresh_database  # noqa: F401
from tests.test_split_run_repository_contract import _created, postgres_contract_repository
from tests.test_turn_output_repository_contract import _commit_ready, _start_inline

pytestmark = pytest.mark.pg


def test_terminal_index_upgrade_preserves_results_pending_jobs_and_replay(fresh_database):  # noqa: F811
    config = Config(str(_REPO_ROOT / "alembic.ini"))
    command.upgrade(config, "0009_assessment_projection")
    repository = postgres_contract_repository(fresh_database)
    _created(repository, "indexed-ready", user_id="ready-owner")
    ready = _start_inline(repository, "indexed-ready", "message").job
    _commit_ready(repository, "indexed-ready", ready.job_id, ready, text="stored reply")
    _created(repository, "indexed-pending", user_id="pending-owner")
    _start_inline(repository, "indexed-pending", "message")

    def read():
        return (
            repository.generation_result_for_message("indexed-ready", "message"),
            repository.generation_result_for_message("indexed-pending", "message"),
            repository.generation_events_after("indexed-ready", after_event_id=0),
        )

    before = read()
    command.upgrade(config, "0010_generation_terminal_index")
    assert read() == before
    with fresh_database.connect() as connection:
        definition = connection.scalar(
            sa.text(
                "SELECT pg_get_indexdef(indexrelid) FROM pg_index "
                "WHERE indexrelid = to_regclass('runtime.idx_generation_events_terminal') "
                "AND indisvalid"
            )
        )
    assert definition is not None
    assert before[0].terminal.payload["segments"][0]["text"] == "stored reply"
    assert before[1].terminal is None
    command.downgrade(config, "0009_assessment_projection")
    assert read() == before
    command.upgrade(config, "head")
    assert read() == before
