"""The additive lookup index preserves source results and pending work."""

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config

from relationship_quest_chat.adapters.storage.postgres import schema
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from tests.conftest import _REPO_ROOT
from tests.test_fresh_migration_path import fresh_database  # noqa: F401
from tests.test_split_run_repository_contract import _created, postgres_contract_repository

pytestmark = pytest.mark.pg


def test_terminal_index_upgrade_preserves_results_pending_jobs_and_replay(fresh_database):  # noqa: F811
    config = Config(str(_REPO_ROOT / "alembic.ini"))
    command.upgrade(config, "0009_assessment_projection")
    repository = postgres_contract_repository(fresh_database)
    _created(repository, "indexed-ready", user_id="ready-owner")
    _created(repository, "indexed-pending", user_id="pending-owner")
    # Historical 0009 writers had no admission function. Seed their accepted
    # generation rows explicitly instead of running the current writer on an old DB.
    with fresh_database.begin() as connection:
        for run_id in ("indexed-ready", "indexed-pending"):
            connection.execute(
                sa.insert(schema.generation_jobs).values(
                    job_id=f"job-{run_id}",
                    run_id=run_id,
                    turn_no=1,
                    client_message_id="message",
                    user_text="hello",
                    attempts=1,
                    execution_mode="inline",
                    status="GENERATING_TEXT",
                    lease_expires_at=sa.func.now() + sa.text("interval '30 seconds'"),
                )
            )
    before_run = repository.load_run("indexed-ready")
    after = ChapterRuntime().commit_dialogue(
        before_run.snapshot, user_message="hello", character_dialogue="stored reply"
    )
    repository.commit_turn(
        "indexed-ready",
        before=before_run.snapshot,
        after=after,
        expected_state_version=before_run.state_version,
        client_message_id="message",
        enqueue_assessment=True,
    )
    segments = [{"segmentId": "s1", "text": "stored reply"}]
    with fresh_database.begin() as connection:
        connection.execute(
            sa.update(schema.generation_jobs)
            .where(schema.generation_jobs.c.run_id == "indexed-ready")
            .values(
                status="READY",
                committed_turn_no=1,
                committed_segments=segments,
                lease_expires_at=None,
            )
        )
        connection.execute(
            sa.insert(schema.generation_events).values(
                job_id="job-indexed-ready",
                run_id="indexed-ready",
                turn_no=1,
                event_type="output_ready",
                payload={"attempt": 1, "turnNo": 1, "segments": segments},
            )
        )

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
