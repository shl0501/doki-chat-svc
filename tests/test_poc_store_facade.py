from relationship_quest_chat.adapters.http.service import RunStore
from tests.content_contracts import ACTIVE_CHARACTER_IDS
from tests.test_poc_live_generation import ScriptedPipeline, ScriptedPipelineFactory


def test_store_list_characters_still_returns_published_packs() -> None:
    store = RunStore(pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()))
    ids = {row["characterId"] for row in store.list_characters()}
    assert ids == set(ACTIVE_CHARACTER_IDS)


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
