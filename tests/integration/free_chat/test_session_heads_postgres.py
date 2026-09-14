"""Scalar session selection must never hydrate historical dialogue or content."""

from __future__ import annotations

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.postgres import schema
from tests.support.run_scenarios import created_run, postgres_contract_repository

pytestmark = pytest.mark.pg


def test_selection_reads_scalar_history_and_is_owner_scoped(pg_clean):
    from relationship_quest_chat.adapters.storage.postgres import session_heads

    bound = postgres_contract_repository(pg_clean)
    created_run(bound, "head-active")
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
    created_run(bound, "head-active")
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
    from tests.support.free_chat_ids import PARK_SERA_CHARACTER_UID, PARK_SERA_VIDEO_CALL_UID
    from tests.support.free_chat_journey import completed_park_sera_playthrough
    from tests.support.free_chat_sessions import USER, resume_session_call, session_store
    from tests.support.free_chat_storage import DATA

    publish(data_dir=DATA, engine=pg_clean)
    repo = PostgresChapterRunRepository(pg_clean)
    store = session_store(repo)
    completed_park_sera_playthrough(store, USER)
    result = resume_session_call(store, "empty")
    # Empty completed FREE calls must not displace the actual lineage tail.
    resume_session_call(store, "new-empty")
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
    created_run(bound, "head-active")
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


def test_keyset_backfill_resumes_without_rewriting_existing_heads(pg_clean):
    from relationship_quest_chat.adapters.storage.postgres import session_heads

    bound = postgres_contract_repository(pg_clean)
    for index in range(3):
        created_run(bound, f"backfill-{index}", user_id=f"backfill-owner-{index}")
    with pg_clean.begin() as conn:
        first = session_heads.backfill_page(conn, limit=1)
    assert len(first) == 1
    # Simulate process exit after commit: next invocation uses only the durable cursor.
    with pg_clean.begin() as conn:
        second = session_heads.backfill_page(conn, after=first[-1], limit=1)
        third = session_heads.backfill_page(conn, after=second[-1], limit=1)
        assert session_heads.backfill_page(conn, after=third[-1], limit=1) == ()
        assert len(session_heads.backfill_page(conn, limit=10)) == 3
        rows = conn.execute(
            sa.select(schema.session_heads).order_by(schema.session_heads.c.user_id)
        ).all()
    assert [row.active_run_id for row in rows] == [f"backfill-{i}" for i in range(3)]
    assert [row.version for row in rows] == [1, 1, 1]


def test_multiple_active_metadata_requires_reconciliation(pg_clean):
    from relationship_quest_chat.adapters.storage.postgres import session_heads
    from relationship_quest_chat.ports.chapter_run_repository import ChapterRepositoryError

    bound = postgres_contract_repository(pg_clean)
    created_run(bound, "head-active")
    run = bound.load_run("head-active")
    with pg_clean.begin() as conn:
        # Transactional DDL rollback restores the production invariant after this probe.
        conn.execute(sa.text("DROP INDEX runtime.uq_chapter_runs_open"))
        template = dict(conn.execute(sa.select(schema.chapter_runs)).mappings().one())
        pin = dict(conn.execute(sa.select(schema.run_content_snapshots)).mappings().one())
        conn.execute(schema.chapter_runs.insert().values(**(template | {"id": "second-active"})))
        conn.execute(
            schema.run_content_snapshots.insert().values(**(pin | {"run_id": "second-active"}))
        )
        with pytest.raises(ChapterRepositoryError, match="reconciliation"):
            session_heads.select_session(
                conn, run.user_id, run.character_uid, run.chapter_uid, run.content.ref.release_id
            )
        conn.rollback()


def test_enabled_session_planner_does_not_hydrate_historical_runs(
    pg_clean, pg_content_clean, monkeypatch
):
    from relationship_quest_chat.adapters.storage.postgres import session_heads
    from relationship_quest_chat.adapters.storage.postgres.repository import (
        PostgresChapterRunRepository,
    )
    from relationship_quest_chat.content_cli.publish import publish
    from tests.support.free_chat_ids import PARK_SERA_CHARACTER_UID
    from tests.support.free_chat_journey import completed_park_sera_playthrough
    from tests.support.free_chat_sessions import USER, resume_session_call, session_store
    from tests.support.free_chat_storage import DATA

    publish(data_dir=DATA, engine=pg_clean)
    repo = PostgresChapterRunRepository(pg_clean)
    store = session_store(repo)
    completed_park_sera_playthrough(store, USER)
    resume_session_call(store, "prior-active-empty")
    historical = {
        run.run_id for run in repo.list_runs(user_id=USER, character_uid=PARK_SERA_CHARACTER_UID)
    }
    with pg_clean.begin() as conn:
        session_heads.backfill_page(conn)
    repo._session_heads_enabled = True
    original = repo._persisted

    def read(conn, header):
        assert header.run_id not in historical, "selection hydrated a historical run"
        return original(conn, header)

    # Query rehydration after the create commit is required and preserves full history.
    with monkeypatch.context() as patch:
        patch.setattr(repo, "_persisted", read)
        # Inspect only the transaction; public response must still read full lineage.
        captured = []
        original_create = repo.create_session

        def create(**kwargs):
            result = original_create(**kwargs)
            captured.append(result.run_id)
            patch.setattr(repo, "_persisted", original)
            return result

        patch.setattr(repo, "create_session", create)
        result = resume_session_call(store, "metadata-create")
    assert captured == [result["runId"]]


@pytest.mark.parametrize("enabled", [False, True])
def test_free_replacement_retries_after_accepted_generation_without_cutoff_loss(
    pg_clean, pg_content_clean, enabled
):
    from relationship_quest_chat.adapters.storage.postgres import session_heads
    from relationship_quest_chat.adapters.storage.postgres.repository import (
        PostgresChapterRunRepository,
    )
    from relationship_quest_chat.application.assessment_input import lineage_archives_for
    from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
    from relationship_quest_chat.content_cli.publish import publish
    from relationship_quest_chat.domain.turn_output import GenerationExecutionMode, TextSegment
    from relationship_quest_chat.ports.chapter_run_repository import GenerationInProgress
    from tests.support.free_chat_journey import completed_park_sera_playthrough
    from tests.support.free_chat_sessions import USER, resume_session_call, session_store
    from tests.support.free_chat_storage import DATA

    publish(data_dir=DATA, engine=pg_clean)
    repo = PostgresChapterRunRepository(pg_clean, session_heads_enabled=enabled)
    store = session_store(repo)
    completed_park_sera_playthrough(store, USER)
    old_id = resume_session_call(store, "old")["runId"]
    with pg_clean.begin() as conn:
        session_heads.backfill_page(conn)
        head_before = dict(conn.execute(sa.select(schema.session_heads)).mappings().one())
    before = repo.load_run(old_id, user_id=USER)
    started = repo.start_generation_attempt(
        old_id,
        "accepted",
        "accepted words",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=None,
        lease_seconds=30,
    )
    with pytest.raises(GenerationInProgress):
        resume_session_call(store, "next-same-key")
    assert repo.load_run(old_id, user_id=USER).snapshot.status.value == "ACTIVE"
    with pg_clean.connect() as conn:
        assert dict(conn.execute(sa.select(schema.session_heads)).mappings().one()) == head_before
    after = ChapterRuntime().commit_dialogue(
        before.snapshot, user_message="accepted words", character_dialogue="included response"
    )
    repo.commit_generation_text(
        started.job.job_id,
        before=before.snapshot,
        after=after,
        expected_state_version=before.state_version,
        claim_attempt=started.job.attempts,
        segments=(TextSegment("s1", "included response"),),
    )
    newer = resume_session_call(store, "next-same-key")
    persisted = repo.load_run(newer["runId"], user_id=USER)
    assert persisted.carryover_from_run_id == old_id
    assert repo.load_run(old_id, user_id=USER).snapshot.status.value == "COMPLETED"
    archive = lineage_archives_for(repo, persisted)[-1]
    assert archive.run_id == old_id
    assert [message.content for message in archive.messages] == [
        "accepted words",
        "included response",
    ]


@pytest.mark.parametrize("history", [0, 10, 100, 1000])
def test_metadata_and_legacy_planners_preserve_full_ordered_lineage(
    pg_clean, pg_content_clean, monkeypatch, history
):
    import hashlib
    from datetime import timedelta

    from relationship_quest_chat.adapters.storage.postgres import session_heads
    from relationship_quest_chat.adapters.storage.postgres.repository import (
        PostgresChapterRunRepository,
    )
    from relationship_quest_chat.application.assessment_input import lineage_archives_for
    from relationship_quest_chat.content_cli.publish import publish
    from tests.support.free_chat_ids import PARK_SERA_CHARACTER_UID
    from tests.support.free_chat_journey import completed_park_sera_playthrough
    from tests.support.free_chat_sessions import USER, resume_session_call, session_store
    from tests.support.free_chat_storage import DATA

    publish(data_dir=DATA, engine=pg_clean)
    repo = PostgresChapterRunRepository(pg_clean)
    store = session_store(repo)
    completed_park_sera_playthrough(store, USER)
    seed_id = resume_session_call(store, "template")["runId"]
    with pg_clean.begin() as conn:
        run = dict(
            conn.execute(sa.select(schema.chapter_runs).where(schema.chapter_runs.c.id == seed_id))
            .mappings()
            .one()
        )
        pin = dict(
            conn.execute(
                sa.select(schema.run_content_snapshots).where(
                    schema.run_content_snapshots.c.run_id == seed_id
                )
            )
            .mappings()
            .one()
        )
        aggregate = dict(
            conn.execute(
                sa.select(schema.chapter_run_aggregate).where(
                    schema.chapter_run_aggregate.c.run_id == seed_id
                )
            )
            .mappings()
            .one()
        )
        conn.execute(
            sa.update(schema.chapter_runs)
            .where(schema.chapter_runs.c.id == seed_id)
            .values(status="COMPLETED")
        )
        ancestor = run["carryover_from_run_id"]
        for index in range(history):
            run_id = f"archive-{index:04d}"
            conn.execute(
                schema.chapter_runs.insert().values(
                    **(
                        run
                        | dict(
                            id=run_id,
                            status="COMPLETED",
                            current_turn_no=1,
                            carryover_from_run_id=ancestor,
                            started_at=run["started_at"] + timedelta(microseconds=index + 1),
                        )
                    )
                )
            )
            conn.execute(
                schema.run_content_snapshots.insert().values(**(pin | dict(run_id=run_id)))
            )
            conn.execute(
                schema.chapter_run_aggregate.insert().values(**(aggregate | dict(run_id=run_id)))
            )
            conn.execute(
                schema.dialogue_turns.insert().values(
                    run_id=run_id,
                    turn_no=1,
                    route="NORMAL",
                    user_message=f"user {index}",
                    character_dialogue=f"reply {index}",
                )
            )
            ancestor = run_id
        session_heads.backfill_page(conn)
    repo._session_heads_enabled = True
    original_create = repo.create_session
    comparisons = []

    def create(**kwargs):
        legacy = kwargs["planner"]
        optimized = kwargs["metadata_planner"]

        def compare(selection, active):
            expected = legacy(repo.list_runs(user_id=USER, character_uid=PARK_SERA_CHARACTER_UID))
            actual = optimized(selection, active)
            assert actual == expected
            comparisons.append(len(selection.runs))
            return actual

        kwargs["metadata_planner"] = compare
        return original_create(**kwargs)

    monkeypatch.setattr(repo, "create_session", create)
    response = resume_session_call(store, "full-history")
    assert comparisons == [history + 4]
    persisted = repo.load_run(response["runId"], user_id=USER)
    archives = lineage_archives_for(repo, persisted)
    assert [archive.run_id for archive in archives[3:]] == [
        f"archive-{i:04d}" for i in range(history)
    ]
    actual = "\n".join(message.content for archive in archives[3:] for message in archive.messages)
    expected = "\n".join(
        text for index in range(history) for text in (f"user {index}", f"reply {index}")
    )
    assert (
        hashlib.sha256(actual.encode()).hexdigest() == hashlib.sha256(expected.encode()).hexdigest()
    )


def test_metadata_matches_legacy_explicit_predecessor_resume_and_rejections(
    pg_clean, pg_content_clean, monkeypatch
):
    from relationship_quest_chat.adapters.storage.postgres import session_heads
    from relationship_quest_chat.adapters.storage.postgres.repository import (
        PostgresChapterRunRepository,
    )
    from relationship_quest_chat.application.errors import BadRequest, ChapterNotAvailable
    from relationship_quest_chat.content_cli.publish import publish
    from tests.support.free_chat_ids import (
        PARK_SERA_CH1_UID,
        PARK_SERA_CH2_UID,
        PARK_SERA_CH3_UID,
        PARK_SERA_CHARACTER_UID,
    )
    from tests.support.free_chat_journey import completed_park_sera_playthrough
    from tests.support.free_chat_sessions import USER, session_store
    from tests.support.free_chat_storage import DATA

    publish(data_dir=DATA, engine=pg_clean)
    repo = PostgresChapterRunRepository(pg_clean, session_heads_enabled=True)
    store = session_store(repo)
    completed_park_sera_playthrough(store, USER)
    first = next(
        run
        for run in repo.list_runs(user_id=USER, character_uid=PARK_SERA_CHARACTER_UID)
        if run.chapter_uid == PARK_SERA_CH1_UID
    )
    original_create = repo.create_session
    checked = []

    def compare_create(**kwargs):
        legacy_runs = repo.list_runs(
            user_id=kwargs["user_id"], character_uid=kwargs["character_uid"]
        )
        with pg_clean.connect() as conn:
            selection = session_heads.select_session(
                conn,
                kwargs["user_id"],
                kwargs["character_uid"],
                kwargs["chapter_uid"],
                kwargs["release_id"],
            )
        active = tuple(
            run for run in legacy_runs if run.snapshot.status.value in ("ACTIVE", "RESOLVING")
        )
        try:
            expected = kwargs["planner"](legacy_runs)
        except (BadRequest, ChapterNotAvailable) as exc:
            with pytest.raises(type(exc)) as captured:
                kwargs["metadata_planner"](selection, active)
            assert str(captured.value) == str(exc)
            checked.append("rejected")
        else:
            assert kwargs["metadata_planner"](selection, active) == expected
            checked.append("accepted")
        return original_create(**kwargs)

    monkeypatch.setattr(repo, "create_session", compare_create)

    def create(chapter_uid, key, **kwargs):
        return store.resume_or_create_session(
            PARK_SERA_CHARACTER_UID, chapter_uid, user_id=USER, idempotency_key=key, **kwargs
        )

    with pytest.raises(BadRequest):
        create(PARK_SERA_CH3_UID, "bad-chain", carryover_from_run_id=first.run_id)
    created = create(PARK_SERA_CH2_UID, "valid-chain", carryover_from_run_id=first.run_id)
    resumed = create(PARK_SERA_CH2_UID, "resume-alias")
    assert resumed["runId"] == created["runId"]
    with pytest.raises(ChapterNotAvailable):
        create(PARK_SERA_CH3_UID, "other-open")
    assert checked == ["rejected", "accepted", "accepted", "rejected"]
    with pytest.raises(BadRequest, match="carryover run not found"):
        store.resume_or_create_session(
            PARK_SERA_CHARACTER_UID,
            PARK_SERA_CH2_UID,
            user_id="wrong-owner",
            idempotency_key="unknown",
            carryover_from_run_id=first.run_id,
        )


@pytest.mark.parametrize("heads", [False, True])
def test_free_replacement_publishes_completed_state_atomically(pg_clean, pg_content_clean, heads):
    from relationship_quest_chat.adapters.storage.postgres.repository import (
        PostgresChapterRunRepository,
    )
    from relationship_quest_chat.adapters.storage.postgres.run_events import PostgresRunEventStore
    from relationship_quest_chat.content_cli.publish import publish
    from tests.support.free_chat_journey import completed_park_sera_playthrough
    from tests.support.free_chat_sessions import USER, resume_session_call, session_store
    from tests.support.free_chat_storage import DATA

    publish(data_dir=DATA, engine=pg_clean)
    repo = PostgresChapterRunRepository(pg_clean, session_heads_enabled=heads)
    store = session_store(repo)
    completed_park_sera_playthrough(store, USER)
    previous = resume_session_call(store, "state-free-before")["runId"]
    repo._run_events_enabled = True
    from relationship_quest_chat.adapters.storage.postgres.capacity_accounting import CapacityFull
    with pg_clean.begin() as conn:
        conn.execute(sa.text(
            "INSERT INTO runtime.capacity_counters(scope,used,hard_limit) "
            "VALUES ('run_state_delivery',0,0) ON CONFLICT(scope) DO UPDATE SET hard_limit=0"
        ))
    with pytest.raises(CapacityFull):
        resume_session_call(store, "state-free-after")
    assert repo.load_run(previous).snapshot.status.value == "ACTIVE"
    with pg_clean.begin() as conn:
        conn.execute(sa.text(
            "UPDATE runtime.capacity_counters SET hard_limit=100 WHERE scope='run_state_delivery'"))
    replacement = resume_session_call(store, "state-free-after")["runId"]
    assert replacement != previous
    events = PostgresRunEventStore(pg_clean).claim(limit=20)
    states = [item.event.to_wire() for item in events if item.event.to_wire()["runId"] == previous]
    assert len(states) == 1
    assert states[0]["status"] == "COMPLETED"
    assert states[0]["admissionClosed"] is True
