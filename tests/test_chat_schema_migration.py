from __future__ import annotations

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg

EXPECTED_TABLES = {
    "quest_playthroughs",
    "chapter_runs",
    "dialogue_turns",
    "turn_assessments",
    "relationship_events",
    "topic_events",
    "objective_events",
    "chapter_run_aggregate",
    "final_proposals",
    "settlements",
    "assessment_jobs",
}


def test_migration_creates_all_tables(pg_engine):
    inspector = sa.inspect(pg_engine)
    assert EXPECTED_TABLES <= set(inspector.get_table_names(schema="runtime"))


def test_settlements_schema_is_binary(pg_engine) -> None:
    """Migration 0013's head schema: a renamed failure column and a two-value check."""

    inspector = sa.inspect(pg_engine)
    columns = {c["name"] for c in inspector.get_columns("settlements", schema="runtime")}
    assert "failure_reason" in columns
    assert "hold_reason" not in columns

    with pg_engine.connect() as conn:
        definition = conn.execute(
            sa.text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conrelid = 'runtime.settlements'::regclass "
                "AND conname = 'ck_settlements_outcome'"
            )
        ).scalar_one()
    assert "PASS" in definition
    assert "FAIL" in definition
    assert "HOLD" not in definition


def test_open_run_partial_unique_index_exists(pg_engine):
    inspector = sa.inspect(pg_engine)
    names = {
        ix["name"] for ix in inspector.get_indexes("chapter_runs", schema="runtime")
    }
    assert "uq_chapter_runs_open" in names


def test_canonical_active_playthrough_index_exists(pg_engine) -> None:
    indexes = {
        index["name"]: index
        for index in sa.inspect(pg_engine).get_indexes(
            "quest_playthroughs", schema="runtime"
        )
    }
    assert indexes["uq_quest_playthroughs_active"]["unique"] is True
    assert "status = 'ACTIVE'" in indexes["uq_quest_playthroughs_active"][
        "dialect_options"
    ]["postgresql_where"]


def test_playthrough_completion_timestamp_check_exists(pg_engine) -> None:
    with pg_engine.connect() as conn:
        definition = conn.execute(
            sa.text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conrelid = 'runtime.quest_playthroughs'::regclass "
                "AND conname = 'ck_quest_playthroughs_completion'"
            )
        ).scalar_one()
    assert "completed_at IS NOT NULL" in definition


def test_relationship_events_kind_check_includes_turn_envelope(pg_engine):
    # relationship_events는 CHECK가 둘(kind, axis)이라 이름으로 특정한다.
    with pg_engine.connect() as conn:
        row = conn.execute(
            sa.text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conrelid = 'runtime.relationship_events'::regclass AND contype = 'c' "
                "AND conname = 'ck_relationship_events_kind'"
            )
        ).scalar_one()
    assert "TURN" in row


def test_chapter_runs_status_check_matches_domain_enum(pg_engine) -> None:
    with pg_engine.connect() as conn:
        definition = conn.execute(
            sa.text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conrelid = 'runtime.chapter_runs'::regclass AND contype = 'c' "
                "AND conname = 'ck_chapter_runs_status'"
            )
        ).scalar_one()
    assert "ABANDONED" in definition
    assert "ABORTED" not in definition


def test_postgres_accepts_abandoned_and_rejects_aborted(pg_clean) -> None:
    """abandon 쓰기가 CHECK에서 막히지 않는지, 옛 철자는 거부하는지."""

    with pg_clean.begin() as conn:
        release_id = conn.execute(
            sa.text("SELECT release_id FROM content.content_release_head WHERE singleton = 1")
        ).scalar_one_or_none()
        if release_id is None:
            release_id = "fixture-status-release"
            conn.execute(
                sa.text(
                    "INSERT INTO content.content_releases "
                    "(id, manifest_hash, published_by) "
                    "VALUES (:id, repeat('0', 64), 'test')"
                ),
                {"id": release_id},
            )
        conn.execute(
            sa.text(
                "INSERT INTO runtime.quest_playthroughs "
                "(id, user_id, character_id, content_release_id) "
                "VALUES ('playthrough-status', 'user', 'character', :release_id)"
            ),
            {"release_id": release_id},
        )
        conn.execute(
            sa.text(
                "INSERT INTO runtime.chapter_runs "
                "(id, playthrough_id, content_release_id, chapter_id) "
                "VALUES ('run_abandoned_status', 'playthrough-status', "
                ":release_id, 'FIRST_MEETING_CAFE')"
            ),
            {"release_id": release_id},
        )
        conn.execute(
            sa.text("UPDATE runtime.chapter_runs SET status = 'ABANDONED' WHERE id = :id"),
            {"id": "run_abandoned_status"},
        )
        stored = conn.execute(
            sa.text("SELECT status FROM runtime.chapter_runs WHERE id = :id"),
            {"id": "run_abandoned_status"},
        ).scalar_one()
    assert stored == "ABANDONED"

    with pytest.raises(sa.exc.IntegrityError):
        with pg_clean.begin() as conn:
            conn.execute(
                sa.text("UPDATE runtime.chapter_runs SET status = 'ABORTED' WHERE id = :id"),
                {"id": "run_abandoned_status"},
            )
