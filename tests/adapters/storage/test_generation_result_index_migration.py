"""The additive lookup index preserves source results and pending work."""

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config

from relationship_quest_chat.adapters.storage.postgres import schema
from tests.support.paths import REPO_ROOT
from tests.support.postgres import (
    bridge_generation_text_fingerprint,
    bridge_locale_axis,
    seed_retired_axis_defaults,
)
from tests.support.run_scenarios import created_run, postgres_contract_repository

pytestmark = pytest.mark.pg


def test_terminal_index_upgrade_preserves_results_pending_jobs_and_replay(fresh_database):  # noqa: F811
    config = Config(str(REPO_ROOT / "alembic.ini"))
    command.upgrade(config, "0009_assessment_projection")
    # 0024 이전 writer가 직접 쓰던 은퇴 축 컬럼을 현재 writer 대신 시험에서 채운다.
    seed_retired_axis_defaults(fresh_database)
    # 현행 writer는 항상 locale을 쓰므로 pre-0025 윈도우에도 0025 DDL을 임시로 올린다.
    undo_locale_bridge = bridge_locale_axis(fresh_database)
    # 현행 repository가 읽는 0029 컬럼도 같은 윈도우에 임시로 올린다.
    undo_fingerprint_bridge = bridge_generation_text_fingerprint(fresh_database)
    repository = postgres_contract_repository(fresh_database)
    created_run(repository, "indexed-ready", user_id="ready-owner")
    created_run(repository, "indexed-pending", user_id="pending-owner")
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
    # Seed the historical dialogue transaction using only columns present at 0009.
    # Current commit_turn also owns later delivery/credit hooks and cannot be used here.
    with fresh_database.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO runtime.dialogue_turns "
                "(run_id,turn_no,route,user_message,character_dialogue,client_message_id) "
                "VALUES ('indexed-ready',1,'NORMAL','hello','stored reply','message')"
            )
        )
        connection.execute(
            sa.text(
                "UPDATE runtime.chapter_runs SET current_turn_no=1,state_version=state_version+1 "
                "WHERE id='indexed-ready'"
            )
        )
        connection.execute(
            sa.text(
                "INSERT INTO runtime.assessment_jobs(run_id,turn_no,status) "
                "VALUES ('indexed-ready',1,'PENDING')"
            )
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
        with fresh_database.connect() as connection:
            historical_rows = (
                tuple(
                    connection.execute(
                        sa.text(
                            "SELECT run_id,turn_no,route,user_message,character_dialogue,"
                            "client_message_id "
                            "FROM runtime.dialogue_turns ORDER BY run_id,turn_no"
                        )
                    )
                ),
                tuple(
                    connection.execute(
                        sa.text(
                            "SELECT run_id,turn_no,status FROM runtime.assessment_jobs "
                            "ORDER BY run_id,turn_no"
                        )
                    )
                ),
            )
        return (
            repository.generation_result_for_message("indexed-ready", "message"),
            repository.generation_result_for_message("indexed-pending", "message"),
            repository.generation_events_after("indexed-ready", after_event_id=0),
            historical_rows,
        )

    before = read()
    assert before[3][1] == (("indexed-ready", 1, "PENDING"),)
    command.upgrade(config, "0010_generation_terminal_index")
    assert read() == before
    assert before[0].terminal.payload["segments"][0]["text"] == "stored reply"
    assert before[1].terminal is None
    command.downgrade(config, "0009_assessment_projection")
    assert read() == before
    # 브리지를 치워야 뒤따르는 upgrade(head)가 0025를 다시 적용할 수 있다.
    undo_locale_bridge()
    undo_fingerprint_bridge()
    command.upgrade(config, "head")
    assert read() == before
