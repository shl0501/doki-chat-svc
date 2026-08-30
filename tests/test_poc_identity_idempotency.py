"""Task 5 identity and session idempotency at the application boundary."""

from __future__ import annotations

import pytest

from relationship_quest_chat.application.errors import RunNotFound
from tests.content_contracts import (
    ACTIVE_CH1_UID,
    ACTIVE_CHARACTER_UID,
    OTHER_ACTIVE_CH1_UID,
    OTHER_ACTIVE_CHARACTER_UID,
)
from tests.support.uid_run_store import UidRunStore
from tests.test_poc_live_generation import ScriptedPipeline, ScriptedPipelineFactory


def _store() -> UidRunStore:
    return UidRunStore(
        pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline())
    )


def test_same_uid_request_and_idempotency_key_reuses_the_run() -> None:
    store = _store()

    first = store.resume_or_create_session(
        ACTIVE_CHARACTER_UID,
        ACTIVE_CH1_UID,
        user_id="owner-a",
        idempotency_key="same-request",
    )
    replay = store.resume_or_create_session(
        ACTIVE_CHARACTER_UID,
        ACTIVE_CH1_UID,
        user_id="owner-a",
        idempotency_key="same-request",
    )

    assert replay["runId"] == first["runId"]
    assert replay["characterUid"] == str(ACTIVE_CHARACTER_UID)
    assert replay["chapterUid"] == str(ACTIVE_CH1_UID)


def test_different_uid_material_does_not_collide() -> None:
    store = _store()

    first = store.resume_or_create_session(
        ACTIVE_CHARACTER_UID,
        ACTIVE_CH1_UID,
        user_id="owner-a",
        idempotency_key="shared-key",
    )
    other = store.resume_or_create_session(
        OTHER_ACTIVE_CHARACTER_UID,
        OTHER_ACTIVE_CH1_UID,
        user_id="owner-a",
        idempotency_key="shared-key",
    )

    assert other["runId"] != first["runId"]
    assert other["characterUid"] == str(OTHER_ACTIVE_CHARACTER_UID)
    assert other["chapterUid"] == str(OTHER_ACTIVE_CH1_UID)


def test_cached_run_remains_owner_scoped() -> None:
    store = _store()
    created = store.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
        user_id="owner-a",
    )

    with pytest.raises(RunNotFound):
        store.get(created["runId"], user_id="owner-b")
