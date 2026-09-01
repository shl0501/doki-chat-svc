from uuid import UUID

import pytest

from relationship_quest_chat.adapters.http.service import RunStore
from relationship_quest_chat.application.run_support import session_run_id
from tests.content_contracts import ACTIVE_CHARACTER_UIDS
from tests.test_poc_live_generation import ScriptedPipeline, ScriptedPipelineFactory


def test_store_list_characters_still_returns_published_packs() -> None:
    store = RunStore(pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()))
    page = store.list_characters(limit=100)
    uids = {row["characterUid"] for row in page["items"]}
    assert uids == {str(uid) for uid in ACTIVE_CHARACTER_UIDS}
    assert page["nextCursor"] is None


def test_session_run_id_uses_canonical_uid_material() -> None:
    assert session_run_id(
        user_id="user-1",
        character_uid=UUID("11111111-1111-4111-8111-111111111111"),
        chapter_uid=UUID("21111111-1111-4111-8111-111111111111"),
        idempotency_key="open-1",
    ) == "run_571a41cc662a147d16c80e15"


@pytest.mark.parametrize(
    ("field", "value"),
    [("character_uid", "han-seoyun"), ("chapter_uid", "FIRST_MEETING_CAFE")],
)
def test_session_run_id_rejects_slug_identity(field: str, value: str) -> None:
    kwargs = {
        "user_id": "user-1",
        "character_uid": UUID("11111111-1111-4111-8111-111111111111"),
        "chapter_uid": UUID("21111111-1111-4111-8111-111111111111"),
        "idempotency_key": "open-1",
        field: value,
    }
    with pytest.raises(TypeError, match=field):
        session_run_id(**kwargs)  # type: ignore[arg-type]


def test_poc_aliases_are_gone() -> None:
    from relationship_quest_chat.adapters.http import service
    from relationship_quest_chat.application import run_support

    for name in (
        "PocRunStore",
        "DEFAULT_POC_USER_ID",
        "PocFinalBarrierTimeout",
        "PocGenerationFailure",
        "_poc_response_context",
    ):
        assert not hasattr(service, name), name
        assert name not in service.__all__, name
    for name in (
        "DEFAULT_POC_USER_ID",
        "POC_WRITER_REGISTER",
        "POC_ASSESSOR_VOCABULARY",
        "POC_MODEL_CONFIGS",
        "poc_response_context",
        "_poc_response_context",
    ):
        assert not hasattr(run_support, name), name
