"""Run projections belong to a request, not the lifetime of the HTTP process."""

import gc
import weakref
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier

import pytest

from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
from relationship_quest_chat.application.errors import RunNotFound, RuntimeUseCaseError
from relationship_quest_chat.application.run_support import RunRecord
from relationship_quest_chat.domain.chapter.models import ChapterStatus
from relationship_quest_chat.ports.chapter_run_repository import NewRun, UnknownRun
from tests.support.content import ACTIVE_CH1_UID, ACTIVE_CHARACTER_UID, DATA
from tests.support.free_chat_ids import (
    PARK_SERA_CH1_UID,
    PARK_SERA_CH2_UID,
    PARK_SERA_CHARACTER_UID,
    PARK_SERA_VIDEO_CALL_UID,
)
from tests.support.free_chat_journey import (
    PASS_TURNS,
    _pass_pipeline,
    completed_park_sera_playthrough,
)
from tests.support.free_chat_storage import _compiled_repository, free_chat_content, new_run
from tests.support.scripted_pipeline import ScriptedPipeline, ScriptedPipelineFactory
from tests.support.uid_run_store import UidRunStore

USER = "projection-owner"


@pytest.fixture(params=["memory", pytest.param("postgres", marks=pytest.mark.pg)])
def store(request):
    if request.param == "postgres":
        from relationship_quest_chat.adapters.storage.postgres.repository import (
            PostgresChapterRunRepository,
        )
        from relationship_quest_chat.content_cli.publish import publish

        engine = request.getfixturevalue("pg_clean")
        request.getfixturevalue("pg_content_clean")
        publish(data_dir=DATA, engine=engine)
        repository = PostgresChapterRunRepository(engine)
        content_repository = repository.content_repository
    else:
        repository = InMemoryChapterRunRepository()
        content_repository = _compiled_repository()
    return UidRunStore(
        repository=repository,
        content_repository=content_repository,
        pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()),
    )


def _session(store, key, *, user=USER):
    return store.resume_or_create_session(
        ACTIVE_CHARACTER_UID, ACTIVE_CH1_UID, user_id=user, idempotency_key=key
    )["runId"]


def _append(store, run_id, user_text, reply):
    persisted = store._repository.load_run(run_id, user_id=USER)
    after = store._runtime.commit_dialogue(
        persisted.snapshot, user_message=user_text, character_dialogue=reply
    )
    store._repository.commit_turn(
        run_id,
        expected_state_version=persisted.state_version,
        before=persisted.snapshot,
        after=after,
        client_message_id=f"{run_id}-turn-{len(after.dialogue_turns)}",
        enqueue_assessment=False,
    )


def test_completed_free_session_get_end_projections_are_released(store, monkeypatch):
    """Keeping the process store alive must not keep completed request records alive."""
    completed_park_sera_playthrough(store, USER)
    refs = []
    original = store._handle.rehydrate

    def observe(*args, **kwargs):
        record = original(*args, **kwargs)
        refs.append(weakref.ref(record))
        return record

    monkeypatch.setattr(store._handle, "rehydrate", observe)
    call_ids = []
    for number in range(24):
        result = store.resume_or_create_session(
            PARK_SERA_CHARACTER_UID,
            PARK_SERA_VIDEO_CALL_UID,
            user_id=USER,
            idempotency_key=f"free-{number}",
        )
        run_id = result["runId"]
        call_ids.append(run_id)
        _append(store, run_id, f"user-{number}", f"reply-{number}")
        assert store.get(run_id, user_id=USER)["runId"] == run_id
        assert (
            store.end(run_id, user_id=USER, client_action_id=f"end-{number}")["chapter"]["status"]
            == "COMPLETED"
        )
    del result
    gc.collect()
    assert len(refs) >= 24
    assert all(ref() is None for ref in refs), "HTTP store retained completed request projections"
    # Eviction/release is not deletion: the full canonical lineage remains readable.
    latest = store._handle.require(call_ids[-1], user_id=USER)
    assert [archive.run_id for archive in latest.prior_archives][-23:] == call_ids[:-1]
    assert latest.pass_archive.messages[-1].content == "reply-23"
    assert len(store._pipelines) <= 64


def test_concurrent_requests_do_not_share_mutable_projection_state(store):
    run_id = _session(store, "same-run")
    ready = Barrier(2)

    def read():
        record = store._handle.require(run_id, user_id=USER)
        ready.wait(timeout=5)
        return record

    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(read)
        second = executor.submit(read)
        left, right = first.result(timeout=10), second.result(timeout=10)
    assert left is not right
    assert left.pipeline is right.pipeline
    left.state_version = 999
    left.snapshot = replace(left.snapshot, status=ChapterStatus.ABANDONED)
    assert right.state_version != 999
    assert right.snapshot.status is ChapterStatus.ACTIVE


def test_new_read_sees_durable_update_without_mutating_prior_projection(store):
    run_id = _session(store, "fresh")
    previous = store._handle.require(run_id, user_id=USER)
    store.abandon(run_id, user_id=USER)
    current = store._handle.require(run_id, user_id=USER)
    assert current.snapshot.status is ChapterStatus.ABANDONED
    assert previous.snapshot.status is ChapterStatus.ACTIVE
    assert current.state_version > previous.state_version


def test_missing_durable_run_cannot_fall_back_to_prior_projection(store, monkeypatch):
    run_id = _session(store, "removed")
    assert store.get(run_id, user_id=USER)["runId"] == run_id
    original = store._repository.load_run

    def absent(target, **kwargs):
        if target == run_id:
            raise UnknownRun("removed from durable storage")
        return original(target, **kwargs)

    # Simulate a durable missing-row answer without destructive PG fixture surgery.
    monkeypatch.setattr(store._repository, "load_run", absent)
    with pytest.raises(RunNotFound):
        store.get(run_id, user_id=USER)


def test_records_for_returns_only_current_durable_owner_character_rows(store, monkeypatch):
    _session(store, "old")
    original = store._repository.list_runs

    def no_rows(*, user_id, character_uid):
        if user_id == USER and character_uid == ACTIVE_CHARACTER_UID:
            return ()
        return original(user_id=user_id, character_uid=character_uid)

    monkeypatch.setattr(store._repository, "list_runs", no_rows)
    assert store._handle.records_for(ACTIVE_CHARACTER_UID, user_id=USER) == {}


def test_carryover_options_uses_completion_validated_after_initial_list(store, monkeypatch):
    store._pipeline_factory.pipeline = _pass_pipeline()
    run_id = store.resume_or_create_session(
        PARK_SERA_CHARACTER_UID, PARK_SERA_CH1_UID, user_id=USER, idempotency_key="finish-race"
    )["runId"]
    for number in range(PASS_TURNS):
        store.send_message(run_id, f"user-{number}", user_id=USER)
    store.drain_assessments()
    original = store._handle.records_for

    def list_before_completion(*args, **kwargs):
        records = original(*args, **kwargs)
        assert records[run_id].pass_archive is None
        result = store.finalize(run_id, user_id=USER, client_action_id="complete-after-list")
        assert result["settlement"]["outcome"] == "PASS"
        return records

    monkeypatch.setattr(store._handle, "records_for", list_before_completion)
    result = store.carryover_options(PARK_SERA_CHARACTER_UID, PARK_SERA_CH2_UID, user_id=USER)
    option = next(row for row in result["options"] if row["runId"] == run_id)
    assert option["resultingStage"] == "ACQUAINTANCE"
    assert option["turnCount"] == PASS_TURNS


def _deep_store(count):
    repository = InMemoryChapterRunRepository()
    content = free_chat_content(repository)
    result = UidRunStore(
        repository=repository,
        content_repository=_compiled_repository(),
        pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()),
    )
    ancestor = None
    for number in range(count):
        run_id = f"ancestor-{number}"
        snapshot = result._runtime.start(
            run_id,
            contract=content.chapter.contract,
            assets=content.chapter.assets,
            initial_state=content.chapter.definition.initial_state,
        )
        snapshot = result._runtime.commit_dialogue(
            snapshot, user_message=f"user-{number}", character_dialogue=f"reply-{number}"
        )
        repository.create_run(
            NewRun(
                run_id=run_id,
                user_id=USER,
                character_uid=PARK_SERA_CHARACTER_UID,
                chapter_uid=PARK_SERA_VIDEO_CALL_UID,
                content=content,
                meeting_context=None,
                carryover_from_run_id=ancestor,
            ),
            initial_snapshot=result._runtime.end_without_settlement(snapshot),
        )
        ancestor = run_id
    new_run(repository, "current", content, user_id=USER, carryover_from_run_id=ancestor)
    return result


def test_deep_free_lineage_is_iterative_and_preserves_every_utterance():
    store = _deep_store(1100)
    record = store._handle.require("current", user_id=USER)
    assert isinstance(record, RunRecord)
    assert len(record.prior_archives) == 1100
    assert [archive.run_id for archive in record.prior_archives] == [
        f"ancestor-{number}" for number in range(1100)
    ]
    assert record.prior_archives[0].messages[0].content == "user-0"
    assert record.prior_archives[-1].messages[-1].content == "reply-1099"


@pytest.mark.parametrize("corruption", ["cycle", "different-owner"])
def test_iterative_lineage_rejects_corruption(corruption):
    store = _deep_store(2)
    if corruption == "cycle":
        store._repository._runs["ancestor-0"].carryover_from_run_id = "ancestor-1"
        with pytest.raises(ValueError, match="cycle"):
            store._handle.require("current", user_id=USER)
    else:
        store._repository._runs["ancestor-0"].user_id = "another-owner"
        with pytest.raises(RuntimeUseCaseError, match="carryover run not found"):
            store._handle.require("current", user_id=USER)


@pytest.mark.parametrize("field", ["character_uid", "chapter_uid", "snapshot_contract"])
def test_iterative_lineage_preserves_ancestor_identity_validation(field, monkeypatch):
    store = _deep_store(2)
    original = store._repository.load_run

    def inconsistent_header(run_id, **kwargs):
        persisted = original(run_id, **kwargs)
        if run_id != "ancestor-0":
            return persisted
        if field == "snapshot_contract":
            return replace(
                persisted,
                snapshot=replace(
                    persisted.snapshot,
                    contract=replace(persisted.snapshot.contract, chapter_key="different-key"),
                ),
            )
        return replace(persisted, **{field: ACTIVE_CHARACTER_UID})

    monkeypatch.setattr(store._repository, "load_run", inconsistent_header)
    with pytest.raises(RuntimeUseCaseError, match="persisted run content differs"):
        store._handle.require("current", user_id=USER)
