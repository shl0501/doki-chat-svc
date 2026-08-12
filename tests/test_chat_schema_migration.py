from __future__ import annotations

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg

EXPECTED_TABLES = {
    "quest_sessions",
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
    assert EXPECTED_TABLES <= set(inspector.get_table_names())


def test_open_run_partial_unique_index_exists(pg_engine):
    inspector = sa.inspect(pg_engine)
    names = {ix["name"] for ix in inspector.get_indexes("chapter_runs")}
    assert "uq_chapter_runs_open" in names


def test_relationship_events_kind_check_includes_turn_envelope(pg_engine):
    # relationship_events는 CHECK가 둘(kind, axis)이라 이름으로 특정한다.
    with pg_engine.connect() as conn:
        row = conn.execute(
            sa.text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conrelid = 'relationship_events'::regclass AND contype = 'c' "
                "AND conname = 'ck_relationship_events_kind'"
            )
        ).scalar_one()
    assert "TURN" in row
