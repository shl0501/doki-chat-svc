"""Session transactions obey the same contract in memory and across PG connections."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event

import pytest

from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
from relationship_quest_chat.application.run_support import _session_run_id
from relationship_quest_chat.domain.chapter.models import ChapterStatus
from relationship_quest_chat.ports.chapter_run_repository import ChapterRepositoryError, UnknownRun
from tests.support.free_chat_ids import PARK_SERA_CHARACTER_UID, PARK_SERA_VIDEO_CALL_UID
from tests.support.free_chat_journey import completed_park_sera_playthrough
from tests.support.uid_run_store import UidRunStore
from tests.test_poc_live_generation import ScriptedPipeline, ScriptedPipelineFactory

USER = "atomic-session-owner"


def _store(repository):
    return UidRunStore(
        repository=repository, pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline())
    )


@pytest.fixture(
    params=[
        "memory",
        pytest.param("postgres", marks=pytest.mark.pg),
        pytest.param("postgres-heads", marks=pytest.mark.pg),
    ]
)
def sessions(request):
    if request.param.startswith("postgres"):
        from relationship_quest_chat.adapters.storage.postgres.repository import (
            PostgresChapterRunRepository,
        )
        from relationship_quest_chat.content_cli.publish import publish
        from tests.support.free_chat_storage import DATA

        engine = request.getfixturevalue("pg_clean")
        request.getfixturevalue("pg_content_clean")
        publish(data_dir=DATA, engine=engine)
        repositories = [
            PostgresChapterRunRepository(
                engine, session_heads_enabled=request.param == "postgres-heads"
            )
            for _ in range(2)
        ]
    else:
        repository = InMemoryChapterRunRepository()
        repositories = [repository, repository]
    stores = [_store(repository) for repository in repositories]
    completed_park_sera_playthrough(stores[0], USER)
    return stores


def _call(store, key, *, background="CLUB"):
    return store.resume_or_create_session(
        PARK_SERA_CHARACTER_UID,
        PARK_SERA_VIDEO_CALL_UID,
        user_id=USER,
        idempotency_key=key,
        background=background,
    )


def _runs(store):
    return store._repository.list_runs(user_id=USER, character_uid=PARK_SERA_CHARACTER_UID)


def test_same_key_after_two_initial_misses_keeps_created_run_active(sessions, monkeypatch):
    first, second = sessions
    target = _session_run_id(
        user_id=USER,
        character_uid=PARK_SERA_CHARACTER_UID,
        chapter_uid=PARK_SERA_VIDEO_CALL_UID,
        idempotency_key="same",
    )
    missed = Barrier(2)
    first_done = Event()
    # Both request lookups read absent. B then resumes only after A has committed,
    # which previously made B close A and commit before failing the duplicate insert.
    seen = set()
    from threading import current_thread

    for repo in {first._repository, second._repository}:
        original = repo.load_run

        def load(run_id, *, user_id=None, original=original):
            try:
                return original(run_id, user_id=user_id)
            except UnknownRun:
                role = current_thread().name
                if run_id == target and role not in seen:
                    seen.add(role)
                    missed.wait(timeout=10)
                    if role.endswith("_1"):
                        assert first_done.wait(10)
                raise

        monkeypatch.setattr(repo, "load_run", load)

    def invoke(store, first_request):
        try:
            return _call(store, "same")
        finally:
            if first_request:
                first_done.set()

    with ThreadPoolExecutor(max_workers=2, thread_name_prefix="session") as pool:
        a = pool.submit(invoke, first, True)
        b = pool.submit(invoke, second, False)
        results = [a.result(timeout=15), b.result(timeout=15)]
    assert {result["runId"] for result in results} == {target}
    calls = [run for run in _runs(first) if run.chapter_uid == PARK_SERA_VIDEO_CALL_UID]
    assert len(calls) == 1
    assert calls[0].snapshot.status is ChapterStatus.ACTIVE
    assert calls[0].state_version == 0


def test_insert_failure_rolls_back_automatic_close(sessions, monkeypatch):
    first, _ = sessions
    run_id = _call(first, "first")["runId"]
    original = first._repository.create_run

    def fail_insert(*args, **kwargs):
        raise ChapterRepositoryError("injected insert failure")

    # Adapter implementation uses a same-connection insert helper; memory still
    # calls its ordinary create_run under the reentrant transaction lock.
    name = (
        "_create_run_transaction"
        if hasattr(first._repository, "_create_run_transaction")
        else "create_run"
    )
    monkeypatch.setattr(first._repository, name, fail_insert)
    with pytest.raises((ChapterRepositoryError, ValueError), match="injected insert failure"):
        _call(first, "second")
    monkeypatch.setattr(first._repository, "create_run", original)
    runs = _runs(first)
    calls = [run for run in runs if run.chapter_uid == PARK_SERA_VIDEO_CALL_UID]
    assert [run.run_id for run in calls] == [run_id]
    assert calls[0].snapshot.status is ChapterStatus.ACTIVE
    assert calls[0].state_version == 0
    assert calls[0].completed_at is None


def test_completed_key_replay_preserves_new_call_and_pins(sessions):
    first, second = sessions
    older = _call(first, "older", background="CLUB")
    newer = _call(second, "newer", background="HOTEL_LOUNGE")
    replay = _call(second, "older", background="HOTEL_CAFE")
    assert replay["runId"] == older["runId"]
    runs = {run.run_id: run for run in _runs(first)}
    assert runs[older["runId"]].snapshot.status is ChapterStatus.COMPLETED
    assert runs[older["runId"]].background == "CLUB"
    assert runs[newer["runId"]].snapshot.status is ChapterStatus.ACTIVE
    assert runs[newer["runId"]].state_version == 0
    assert runs[newer["runId"]].background == "HOTEL_LOUNGE"


@pytest.mark.parametrize("second_entrypoint", ["session", "legacy"])
def test_different_keys_serialize_replacement_without_orphan_calls(
    sessions,
    monkeypatch,
    second_entrypoint,
):
    first, second = sessions
    ready = Barrier(2)
    originals = {repo: repo.create_session for repo in {first._repository, second._repository}}
    for repo, original in originals.items():

        def create(*args, original=original, **kwargs):
            ready.wait(timeout=10)
            return original(*args, **kwargs)

        monkeypatch.setattr(repo, "create_session", create)
    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(_call, first, "different-a")
        if second_entrypoint == "session":
            b = pool.submit(_call, second, "different-b")
        else:
            b = pool.submit(
                second.create,
                character_uid=PARK_SERA_CHARACTER_UID,
                chapter_uid=PARK_SERA_VIDEO_CALL_UID,
                user_id=USER,
                run_id="legacy-second",
                background="HOTEL_CAFE",
            )
        ids = {a.result(timeout=15)["runId"], b.result(timeout=15)["runId"]}
    assert len(ids) == 2
    calls = [run for run in _runs(first) if run.chapter_uid == PARK_SERA_VIDEO_CALL_UID]
    assert {run.run_id for run in calls} == ids
    assert [run.snapshot.status for run in calls] == [ChapterStatus.COMPLETED, ChapterStatus.ACTIVE]
    assert [run.state_version for run in calls] == [1, 0]
    assert all(run.carryover_from_run_id is not None for run in calls)


def test_replacement_persists_just_closed_dialogue_lineage(sessions):
    from tests.test_poc_live_generation import StubDialogue

    first, second = sessions
    first._pipeline_factory.pipeline = ScriptedPipeline(dialogue_script=[StubDialogue("hello")])
    older = _call(first, "spoken")
    first.send_message(older["runId"], "hello", user_id=USER)
    newer = _call(second, "next")
    persisted = second._repository.load_run(newer["runId"], user_id=USER)
    assert persisted.carryover_from_run_id == older["runId"]
    rec = second._app.handle.rehydrate(persisted)
    assert rec.prior_archives[-1].run_id == older["runId"]
    assert len(rec.prior_archives) == 4


@pytest.mark.pg
def test_postgres_session_uses_one_connection(pg_clean, pg_content_clean):
    import sqlalchemy as sa

    from relationship_quest_chat.adapters.storage.postgres.repository import (
        PostgresChapterRunRepository,
    )
    from relationship_quest_chat.content_cli.publish import publish
    from tests.support.free_chat_storage import DATA

    publish(data_dir=DATA, engine=pg_content_clean)
    # Assessment setup uses concurrent worker tasks; constrain only session requests.
    completed_park_sera_playthrough(_store(PostgresChapterRunRepository(pg_clean)), USER)
    engine = sa.create_engine(pg_clean.url, pool_size=1, max_overflow=0, pool_timeout=0.1)
    try:
        store = _store(PostgresChapterRunRepository(engine))
        older = _call(store, "pool-one-a")
        newer = _call(store, "pool-one-b")
        assert older["runId"] != newer["runId"]
        assert _call(store, "pool-one-a")["runId"] == older["runId"]
    finally:
        engine.dispose()


@pytest.mark.pg
def test_postgres_content_insert_failure_rolls_back_run_and_close(pg_clean, pg_content_clean):
    import sqlalchemy as sa

    from relationship_quest_chat.adapters.storage.postgres.repository import (
        PostgresChapterRunRepository,
    )
    from relationship_quest_chat.content_cli.publish import publish
    from tests.support.free_chat_storage import DATA

    publish(data_dir=DATA, engine=pg_content_clean)
    store = _store(PostgresChapterRunRepository(pg_clean))
    completed_park_sera_playthrough(store, USER)
    older = _call(store, "before-failure")["runId"]
    new_id = _session_run_id(
        user_id=USER,
        character_uid=PARK_SERA_CHARACTER_UID,
        chapter_uid=PARK_SERA_VIDEO_CALL_UID,
        idempotency_key="reject-content",
    )
    # A real constraint failure after chapter_runs INSERT must also undo the
    # earlier close. A separate connection observes only the committed old call.
    with pg_clean.begin() as conn:
        conn.execute(
            sa.text(
                "ALTER TABLE runtime.run_content_snapshots ADD CONSTRAINT reject_session_test "
                f"CHECK (run_id <> '{new_id}')"
            )
        )
    try:
        with pytest.raises(sa.exc.IntegrityError):
            _call(store, "reject-content")
        with pg_clean.connect() as conn:
            assert conn.execute(
                sa.text(
                    "SELECT status, state_version, completed_at "
                    "FROM runtime.chapter_runs WHERE id=:id"
                ),
                {"id": older},
            ).one() == ("ACTIVE", 0, None)
            assert (
                conn.execute(
                    sa.text("SELECT count(*) FROM runtime.chapter_runs WHERE id=:id"),
                    {"id": new_id},
                ).scalar_one()
                == 0
            )
    finally:
        with pg_clean.begin() as conn:
            conn.execute(
                sa.text(
                    "ALTER TABLE runtime.run_content_snapshots DROP CONSTRAINT reject_session_test"
                )
            )


@pytest.mark.pg
def test_postgres_owner_advisory_lock_is_finite_and_owner_scoped(pg_clean):
    import time
    from uuid import UUID

    from sqlalchemy.exc import OperationalError

    from relationship_quest_chat.adapters.storage.postgres.repository import (
        PostgresChapterRunRepository,
    )

    repo = PostgresChapterRunRepository(pg_clean)
    other_character = UUID("00000000-0000-0000-0000-000000000001")
    with pg_clean.begin() as held:
        repo._lock_session_owner(held, USER, PARK_SERA_CHARACTER_UID)
        with pg_clean.begin() as unrelated:
            repo._lock_session_owner(unrelated, USER, other_character)
        with pg_clean.begin() as unrelated:
            repo._lock_session_owner(unrelated, USER + "-other", PARK_SERA_CHARACTER_UID)
        started = time.monotonic()
        with pytest.raises(OperationalError) as error:
            with pg_clean.begin() as waiting:
                repo._lock_session_owner(waiting, USER, PARK_SERA_CHARACTER_UID)
        assert error.value.orig.sqlstate == "55P03"
        assert time.monotonic() - started < 7


@pytest.mark.pg
def test_postgres_creation_order_follows_owner_lock_not_transaction_start(
    pg_clean,
    pg_content_clean,
    monkeypatch,
):
    from relationship_quest_chat.adapters.storage.postgres.repository import (
        PostgresChapterRunRepository,
    )
    from relationship_quest_chat.content_cli.publish import publish
    from tests.support.free_chat_storage import DATA

    publish(data_dir=DATA, engine=pg_content_clean)
    first, second = [_store(PostgresChapterRunRepository(pg_clean)) for _ in range(2)]
    completed_park_sera_playthrough(first, USER)
    early_transaction = Event()
    first_done = Event()
    original = second._repository._lock_session_owner

    def delayed_lock(conn, user_id, character_uid):
        conn.exec_driver_sql("SELECT now()")
        early_transaction.set()
        assert first_done.wait(10)
        return original(conn, user_id, character_uid)

    monkeypatch.setattr(second._repository, "_lock_session_owner", delayed_lock)
    with ThreadPoolExecutor(max_workers=1) as pool:
        later = pool.submit(_call, second, "created-second")
        assert early_transaction.wait(10)
        try:
            earlier = _call(first, "created-first")
        finally:
            first_done.set()
        newer = later.result(timeout=15)
    calls = [run for run in _runs(first) if run.chapter_uid == PARK_SERA_VIDEO_CALL_UID]
    assert [run.run_id for run in calls] == [earlier["runId"], newer["runId"]]
    assert calls[0].completed_at >= calls[0].started_at
