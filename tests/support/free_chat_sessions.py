"""FREE_CHAT session-store builders for concurrency tests."""

from __future__ import annotations

from tests.support.free_chat_ids import PARK_SERA_CHARACTER_UID, PARK_SERA_VIDEO_CALL_UID
from tests.support.scripted_pipeline import ScriptedPipeline, ScriptedPipelineFactory
from tests.support.uid_run_store import UidRunStore

USER = "atomic-session-owner"


def session_store(repository):
    return UidRunStore(
        repository=repository, pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline())
    )


def resume_session_call(store, key, *, background="CLUB"):
    return store.resume_or_create_session(
        PARK_SERA_CHARACTER_UID,
        PARK_SERA_VIDEO_CALL_UID,
        user_id=USER,
        idempotency_key=key,
        background=background,
    )
