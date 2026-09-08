"""Finite resume keys stay bound after response loss, close, and later sessions."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
from relationship_quest_chat.application.run_support import _session_run_id
from relationship_quest_chat.domain.chapter.models import ChapterStatus
from relationship_quest_chat.ports.chapter_run_repository import IdempotencyKeyReused, UnknownRun
from tests.content_contracts import ACTIVE_CH1_UID, ACTIVE_CH2_UID, ACTIVE_CHARACTER_UID, DATA
from tests.support.uid_run_store import UidRunStore
from tests.test_poc_live_generation import ScriptedPipeline, ScriptedPipelineFactory

USER = "finite-session-alias"


@pytest.fixture(params=["memory", pytest.param("postgres", marks=pytest.mark.pg)])
def alias_stores(request):
    if request.param == "postgres":
        from relationship_quest_chat.adapters.storage.postgres.repository import (
            PostgresChapterRunRepository,
        )
        from relationship_quest_chat.content_cli.publish import publish

        engine = request.getfixturevalue("pg_clean")
        request.getfixturevalue("pg_content_clean")
        publish(data_dir=DATA, engine=engine)
        repositories = [PostgresChapterRunRepository(engine) for _ in range(2)]
    else:
        repository = InMemoryChapterRunRepository()
        repositories = [repository, repository]
    return [
        UidRunStore(repository=repo, pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()))
        for repo in repositories
    ]


def _session(store, key, *, user=USER):
    return store.resume_or_create_session(
        ACTIVE_CHARACTER_UID, ACTIVE_CH1_UID, user_id=user, idempotency_key=key
    )


def _requested(key):
    return _session_run_id(
        user_id=USER,
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
        idempotency_key=key,
    )


def _forbidden_planner(_runs):
    raise AssertionError("replay must not plan another session")


def test_new_resume_key_replays_closed_original_without_replacing_newer_run(alias_stores):
    first, second = alias_stores
    original = _session(first, "creator")["runId"]
    assert _session(second, "resumer")["runId"] == original
    first.abandon(original, user_id=USER)
    newer = _session(first, "next")["runId"]
    assert newer != original
    assert _session(second, "resumer")["runId"] == original
    assert _session(second, "creator")["runId"] == original
    runs = {
        r.run_id: r
        for r in first._repository.list_runs(user_id=USER, character_uid=ACTIVE_CHARACTER_UID)
    }
    assert set(runs) == {original, newer}
    assert runs[original].snapshot.status is ChapterStatus.ABANDONED
    assert runs[newer].snapshot.status is ChapterStatus.ACTIVE
    assert runs[newer].state_version == 0


def test_response_loss_after_alias_commit_still_replays_same_closed_run(alias_stores, monkeypatch):
    first, second = alias_stores
    original = _session(first, "creator")["runId"]
    with monkeypatch.context() as patch:

        def lose_response(*args, **kwargs):
            raise RuntimeError("injected post-commit response loss")

        patch.setattr(first._query, "get", lose_response)
        with pytest.raises(RuntimeError, match="post-commit"):
            _session(first, "lost")
    second.abandon(original, user_id=USER)
    assert _session(second, "lost")["runId"] == original
    assert len(second._repository.list_runs(user_id=USER, character_uid=ACTIVE_CHARACTER_UID)) == 1


def test_alias_replay_validates_target_owner_and_chapter(alias_stores):
    first, second = alias_stores
    original = _session(first, "creator")["runId"]
    _session(first, "alias")
    repository = second._repository
    with pytest.raises(UnknownRun) as owner_error:
        repository.create_session(
            user_id="another-owner",
            character_uid=ACTIVE_CHARACTER_UID,
            chapter_uid=ACTIVE_CH1_UID,
            run_id=_requested("alias"),
            planner=_forbidden_planner,
        )
    assert original not in str(owner_error.value)
    with pytest.raises(IdempotencyKeyReused):
        repository.create_session(
            user_id=USER,
            character_uid=ACTIVE_CHARACTER_UID,
            chapter_uid=ACTIVE_CH2_UID,
            run_id=_requested("alias"),
            planner=_forbidden_planner,
        )
    other = _session(second, "alias", user="another-owner")["runId"]
    assert other != original
    assert _session(first, "alias")["runId"] == original


def test_concurrent_same_resume_key_commits_one_alias_before_close(alias_stores, monkeypatch):
    first, second = alias_stores
    original = _session(first, "creator")["runId"]
    barrier = Barrier(2)
    with monkeypatch.context() as patch:
        for repo in {first._repository, second._repository}:
            create = repo.create_session

            def together(*args, create=create, **kwargs):
                barrier.wait(timeout=10)
                return create(*args, **kwargs)

            patch.setattr(repo, "create_session", together)
        with ThreadPoolExecutor(max_workers=2) as pool:
            calls = [pool.submit(_session, store, "concurrent") for store in (first, second)]
            assert [call.result(timeout=15)["runId"] for call in calls] == [original, original]
    first.abandon(original, user_id=USER)
    assert _session(second, "concurrent")["runId"] == original


@pytest.mark.pg
def test_alias_insert_failure_rolls_back_without_guessing_missing_binding(
    pg_clean, pg_content_clean
):
    import sqlalchemy as sa

    from relationship_quest_chat.adapters.storage.postgres.repository import (
        PostgresChapterRunRepository,
    )
    from relationship_quest_chat.content_cli.publish import publish

    publish(data_dir=DATA, engine=pg_clean)
    store = UidRunStore(
        repository=PostgresChapterRunRepository(pg_clean),
        pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()),
    )
    original = _session(store, "creator")["runId"]
    key_literal = str(
        sa.literal(_requested("rollback")).compile(
            dialect=pg_clean.dialect,
            compile_kwargs={"literal_binds": True},
        )
    )
    with pg_clean.begin() as conn:
        conn.execute(
            sa.text(
                "ALTER TABLE runtime.session_run_aliases ADD CONSTRAINT "
                f"reject_alias_test CHECK (requested_run_id <> {key_literal})"
            )
        )
    try:
        with pytest.raises(sa.exc.IntegrityError):
            _session(store, "rollback")
        with pg_clean.connect() as conn:
            assert (
                conn.execute(
                    sa.text("SELECT count(*) FROM runtime.session_run_aliases")
                ).scalar_one()
                == 0
            )
        assert (
            store._repository.load_run(original, user_id=USER).snapshot.status
            is ChapterStatus.ACTIVE
        )
    finally:
        with pg_clean.begin() as conn:
            conn.execute(
                sa.text("ALTER TABLE runtime.session_run_aliases DROP CONSTRAINT reject_alias_test")
            )
    store.abandon(original, user_id=USER)
    # Nothing committed this key: it must not be guessed from historical runs.
    assert _session(store, "rollback")["runId"] != original
