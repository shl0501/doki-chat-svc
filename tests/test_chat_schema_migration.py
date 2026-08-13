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


def test_chapter_runs_status_check_matches_domain_enum(pg_engine) -> None:
    with pg_engine.connect() as conn:
        definition = conn.execute(
            sa.text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conrelid = 'chapter_runs'::regclass AND contype = 'c' "
                "AND conname = 'ck_chapter_runs_status'"
            )
        ).scalar_one()
    assert "ABANDONED" in definition
    assert "ABORTED" not in definition


def test_postgres_accepts_abandoned_and_rejects_aborted(pg_clean) -> None:
    """abandon 쓰기가 CHECK에서 막히지 않는지, 옛 철자는 거부하는지."""

    from relationship_quest_chat.adapters.storage.postgres.repository import (
        PostgresSplitRunRepository,
    )
    from tests.test_split_run_repository_contract import _created

    repository = PostgresSplitRunRepository(pg_clean)
    _created(repository, "run_abandoned_status")

    with pg_clean.begin() as conn:
        conn.execute(
            sa.text("UPDATE chapter_runs SET status = 'ABANDONED' WHERE id = :id"),
            {"id": "run_abandoned_status"},
        )
        stored = conn.execute(
            sa.text("SELECT status FROM chapter_runs WHERE id = :id"),
            {"id": "run_abandoned_status"},
        ).scalar_one()
    assert stored == "ABANDONED"

    with pytest.raises(sa.exc.IntegrityError):
        with pg_clean.begin() as conn:
            conn.execute(
                sa.text("UPDATE chapter_runs SET status = 'ABORTED' WHERE id = :id"),
                {"id": "run_abandoned_status"},
            )
