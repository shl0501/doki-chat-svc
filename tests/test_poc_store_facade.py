from relationship_quest_chat.adapters.http.service import PocRunStore
from tests.test_poc_live_generation import ScriptedPipeline, ScriptedPipelineFactory


def test_store_list_characters_still_returns_published_packs() -> None:
    store = PocRunStore(pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()))
    ids = {row["characterId"] for row in store.list_characters()}
    assert "han-seoyun" in ids
    assert "wang-dagyeong" in ids


def test_run_store_alias_is_the_same_class() -> None:
    from relationship_quest_chat.adapters.http.service import RunStore

    assert PocRunStore is RunStore


def test_local_user_id_alias_matches() -> None:
    from relationship_quest_chat.application.run_support import (
        DEFAULT_LOCAL_USER_ID,
        DEFAULT_POC_USER_ID,
    )

    assert DEFAULT_POC_USER_ID == DEFAULT_LOCAL_USER_ID == "local-dev-user"


def test_run_support_wire_aliases_match() -> None:
    from relationship_quest_chat.application import run_support as rs

    assert rs.POC_WRITER_REGISTER == rs.WRITER_REGISTER
    assert rs.POC_ASSESSOR_VOCABULARY == rs.ASSESSOR_VOCABULARY
    assert rs.POC_MODEL_CONFIGS is rs.MODEL_CONFIGS
    assert rs.poc_response_context is rs.response_context
