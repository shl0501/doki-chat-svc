from __future__ import annotations

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.postgres import schema
from relationship_quest_chat.ports.chapter_run_repository import UnknownRun
from tests.support.run_scenarios import created_run, postgres_contract_repository

pytestmark = pytest.mark.pg


def test_control_read_is_one_scalar_snapshot_independent_of_history(pg_clean):
    # Use the release-bound wrapper when constructing historical contract content.
    bound = postgres_contract_repository(pg_clean)
    created_run(bound, "control")
    repo = bound._inner
    statements = []
    row_counts = []

    def count_rows(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            row_counts.append(cursor.rowcount)

    def inspect_sql(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)
            for forbidden in (
                "dialogue_turns",
                "turn_assessments",
                "relationship_events",
                "topic_events",
                "objective_events",
                "character_versions",
                "generation_profile_versions",
                ".payload",
                "opening_dialogue",
            ):
                assert forbidden not in statement.lower()

    for length in (10, 100, 1000):
        with pg_clean.begin() as conn:
            conn.execute(sa.delete(schema.dialogue_turns))
            conn.execute(
                sa.insert(schema.dialogue_turns),
                [
                    dict(
                        run_id="control",
                        turn_no=n,
                        route="NORMAL",
                        user_message="user",
                        character_dialogue="reply",
                    )
                    for n in range(1, length + 1)
                ],
            )
        statements.clear()
        row_counts.clear()
        sa.event.listen(pg_clean, "after_cursor_execute", count_rows)
        sa.event.listen(pg_clean, "before_cursor_execute", inspect_sql)
        try:
            state = repo.read_run_control("control", "user_alice")
        finally:
            sa.event.remove(pg_clean, "before_cursor_execute", inspect_sql)
            sa.event.remove(pg_clean, "after_cursor_execute", count_rows)
        assert len(statements) == 1
        assert row_counts == [1]
        assert state.run_id == "control"
        assert state.used_turns == 0
        assert not state.admission_closed
        assert state.content_ref.release_id
    with pytest.raises(UnknownRun):
        repo.read_run_control("control", "other")
    with pytest.raises(UnknownRun):
        repo.read_run_control("missing", "other")


def test_load_run_loads_pinned_content_once(pg_clean, monkeypatch):
    bound = postgres_contract_repository(pg_clean)
    created_run(bound, "control")
    repo = bound._inner
    calls = []
    original = repo._content_repository._load_ref

    def load(conn, ref):
        calls.append(ref)
        return original(conn, ref)

    monkeypatch.setattr(repo._content_repository, "_load_ref", load)
    repo.load_run("control", user_id="user_alice")
    # At most one database load per read; the pinned bundle is immutable, so a
    # ref already remembered by the content cache (creating the run remembered
    # it) is not loaded again, and a second read never reaches the database.
    assert len(calls) <= 1
    repo.load_run("control", user_id="user_alice")
    assert len(calls) <= 1


def test_free_control_has_no_turn_budget(pg_clean):
    from tests.support.free_chat_storage import free_chat_content, new_run

    bound = postgres_contract_repository(pg_clean)
    repo = bound._inner
    content = free_chat_content(repo)
    new_run(repo, "free-control", content)
    state = repo.read_run_control("free-control", "u1")
    assert state.turn_limit is None
    assert state.remaining_turns is None


def test_control_tracks_lifecycle_and_pinned_release(pg_clean):
    from relationship_quest_chat.adapters.storage.postgres.lifecycle import (
        PostgresLifecycleCommandStore,
    )
    from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
    from tests.support.lifecycle_commands import finalize_command

    bound = postgres_contract_repository(pg_clean)
    created_run(bound, "control")
    repo = bound._inner
    initial = repo.read_run_control("control", "user_alice")
    # Contract helper publishes another release after the run's pinned release.
    with pg_clean.begin() as conn:
        from relationship_quest_chat.adapters.storage.postgres.content_schema import (
            content_release_head,
        )

        head = conn.execute(sa.select(content_release_head.c.release_id)).scalar_one()
    assert initial.content_ref.release_id != head
    store = PostgresLifecycleCommandStore(pg_clean, repository=repo, runtime=ChapterRuntime())
    store.accept(finalize_command("control-end", "control"))
    closed = repo.read_run_control("control", "user_alice")
    assert closed.admission_closed
    assert closed.content_ref == initial.content_ref


def test_control_snapshot_does_not_mix_committed_and_inflight_cursor(pg_clean):
    # Hold a projector-shaped cursor transaction open across reads. Both scalar
    # tables become visible at the same commit boundary; no Python hydration.
    bound = postgres_contract_repository(pg_clean)
    created_run(bound, "control")
    repo = bound._inner
    with pg_clean.connect() as writer:
        transaction = writer.begin()
        writer.execute(
            sa.update(schema.chapter_run_aggregate)
            .where(schema.chapter_run_aggregate.c.run_id == "control")
            .values(assessed_through_turn=1)
        )
        writer.execute(
            sa.update(schema.chapter_runs)
            .where(schema.chapter_runs.c.id == "control")
            .values(assessed_through_turn=1, current_turn_no=1, state_version=1)
        )
        before = repo.read_run_control("control", "user_alice")
        assert (before.state_version, before.used_turns, before.assessed_through_turn) == (0, 0, 0)
        transaction.commit()
    after = repo.read_run_control("control", "user_alice")
    assert (after.state_version, after.used_turns, after.assessed_through_turn) == (1, 1, 1)


def test_control_read_lock_deadline_releases_database_work(pg_clean):
    import time

    from relationship_quest_chat.ports.chapter_run_repository import CanonicalReadDeadlineExceeded

    repo = postgres_contract_repository(pg_clean)
    created_run(repo, "control-deadline")
    with pg_clean.begin() as blocker:
        blocker.execute(sa.text("LOCK TABLE runtime.chapter_runs IN ACCESS EXCLUSIVE MODE"))
        started = time.monotonic()
        with pytest.raises(CanonicalReadDeadlineExceeded):
            repo.read_run_control("control-deadline", "user_alice")
        assert time.monotonic() - started < 2.5
    assert repo.read_run_control("control-deadline", "user_alice").run_id == "control-deadline"
