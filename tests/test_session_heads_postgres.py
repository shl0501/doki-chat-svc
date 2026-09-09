"""Scalar session selection must never hydrate historical dialogue or content."""

from __future__ import annotations

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.postgres import schema
from tests.test_split_run_repository_contract import _created, postgres_contract_repository

pytestmark = pytest.mark.pg


def test_selection_reads_scalar_history_and_is_owner_scoped(pg_clean):
    from relationship_quest_chat.adapters.storage.postgres import session_heads

    bound = postgres_contract_repository(pg_clean)
    _created(bound, "head-active")
    persisted = bound.load_run("head-active")
    with pg_clean.begin() as conn:
        template = dict(conn.execute(sa.select(schema.chapter_runs)).mappings().one())
        pin = dict(conn.execute(sa.select(schema.run_content_snapshots)).mappings().one())
        for length in (0, 10, 100, 1000):
            existing = (
                conn.execute(
                    sa.select(sa.func.count()).select_from(schema.chapter_runs)
                ).scalar_one()
                - 1
            )
            for index in range(existing, length):
                run_id = f"history-{index:04d}"
                conn.execute(
                    schema.chapter_runs.insert().values(
                        **(template | {"id": run_id, "status": "COMPLETED"})
                    )
                )
                conn.execute(
                    schema.run_content_snapshots.insert().values(**(pin | {"run_id": run_id}))
                )
            statements = []

            def inspect(
                conn, cursor, statement, parameters, context, executemany, statements=statements
            ):
                statements.append(statement)
                for forbidden in (
                    "dialogue_turns",
                    ".payload",
                    "opening_dialogue",
                    "turn_assessments",
                    "relationship_events",
                ):
                    assert forbidden not in statement.lower()

            sa.event.listen(pg_clean, "before_cursor_execute", inspect)
            try:
                result = session_heads.select_session(
                    conn,
                    persisted.user_id,
                    persisted.character_uid,
                    persisted.chapter_uid,
                    persisted.content.ref.release_id,
                )
                wrong = session_heads.select_session(
                    conn,
                    "another-owner",
                    persisted.character_uid,
                    persisted.chapter_uid,
                    persisted.content.ref.release_id,
                )
            finally:
                sa.event.remove(pg_clean, "before_cursor_execute", inspect)
            assert result.active_run_id == "head-active"
            assert result.eligible_predecessor_ids == ()
            assert result.lineage_tail_id is None
            assert wrong.active_run_id is None
            assert wrong.eligible_predecessor_ids == ()
            assert len(statements) == 2


def test_head_compare_and_swap_rejects_stale_writer_and_rolls_back(pg_clean):
    from relationship_quest_chat.adapters.storage.postgres import session_heads

    bound = postgres_contract_repository(pg_clean)
    _created(bound, "head-active")
    run = bound.load_run("head-active")
    with pg_clean.begin() as conn:
        assert (
            session_heads.compare_and_swap(
                conn,
                run.user_id,
                run.character_uid,
                expected_version=None,
                active_run_id=run.run_id,
                lineage_tail_id=None,
            )
            == 1
        )
        assert (
            session_heads.compare_and_swap(
                conn,
                run.user_id,
                run.character_uid,
                expected_version=None,
                active_run_id=None,
                lineage_tail_id=None,
            )
            is None
        )
        assert (
            session_heads.compare_and_swap(
                conn,
                run.user_id,
                run.character_uid,
                expected_version=1,
                active_run_id=None,
                lineage_tail_id=None,
            )
            == 2
        )
        assert (
            session_heads.compare_and_swap(
                conn,
                run.user_id,
                run.character_uid,
                expected_version=1,
                active_run_id=run.run_id,
                lineage_tail_id=None,
            )
            is None
        )
    with pg_clean.connect() as conn:
        transaction = conn.begin()
        assert (
            session_heads.compare_and_swap(
                conn,
                run.user_id,
                run.character_uid,
                expected_version=2,
                active_run_id=run.run_id,
                lineage_tail_id=None,
            )
            == 3
        )
        transaction.rollback()
        row = conn.execute(sa.select(schema.session_heads)).one()
        assert row.version == 2
        assert row.active_run_id is None


def test_scalar_selection_matches_legacy_pass_and_free_archives(pg_clean, pg_content_clean):
    from relationship_quest_chat.adapters.storage.postgres import session_heads
    from relationship_quest_chat.adapters.storage.postgres.repository import (
        PostgresChapterRunRepository,
    )
    from relationship_quest_chat.application.assessment_input import lineage_archive_of
    from relationship_quest_chat.content_cli.publish import publish
    from tests.free_chat_contracts import PARK_SERA_CHARACTER_UID, PARK_SERA_VIDEO_CALL_UID
    from tests.support.free_chat_journey import completed_park_sera_playthrough
    from tests.support.free_chat_storage import DATA
    from tests.test_free_chat_session_concurrency_postgres import USER, _call, _store

    publish(data_dir=DATA, engine=pg_clean)
    repo = PostgresChapterRunRepository(pg_clean)
    store = _store(repo)
    completed_park_sera_playthrough(store, USER)
    result = _call(store, "empty")
    # Empty completed FREE calls must not displace the actual lineage tail.
    _call(store, "new-empty")
    legacy = repo.list_runs(user_id=USER, character_uid=PARK_SERA_CHARACTER_UID)
    with pg_clean.begin() as conn:
        selected = session_heads.select_session(
            conn,
            USER,
            PARK_SERA_CHARACTER_UID,
            PARK_SERA_VIDEO_CALL_UID,
            legacy[-1].content.ref.release_id,
        )
    assert selected.active_run_id == legacy[-1].run_id
    assert selected.lineage_tail_id == legacy[-3].run_id
    assert result["runId"] not in selected.eligible_predecessor_ids
    actual = {run.run_id: run for run in selected.runs}
    for run in legacy:
        assert actual[run.run_id].has_archive == (
            lineage_archive_of(run.snapshot, chapter_uid=run.chapter_uid) is not None
        )
    assert selected.eligible_predecessor_ids == tuple(
        run.run_id
        for run in legacy
        if run.snapshot.settlement is not None and run.snapshot.settlement.outcome.value == "PASS"
    )


def test_concurrent_head_initialization_has_one_winner(pg_clean):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from relationship_quest_chat.adapters.storage.postgres import session_heads

    bound = postgres_contract_repository(pg_clean)
    _created(bound, "head-active")
    run = bound.load_run("head-active")
    ready = Barrier(2)

    def initialize():
        with pg_clean.begin() as conn:
            ready.wait(timeout=5)
            return session_heads.compare_and_swap(
                conn,
                run.user_id,
                run.character_uid,
                expected_version=None,
                active_run_id=run.run_id,
                lineage_tail_id=None,
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: initialize(), range(2)))
    assert sorted(results, key=lambda value: value or 0) == [None, 1]
