from relationship_quest_chat.adapters.http.service import PocRunStore
from tests.test_poc_live_generation import ScriptedPipeline, ScriptedPipelineFactory


def test_store_list_characters_still_returns_published_packs() -> None:
    store = PocRunStore(pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()))
    ids = {row["characterId"] for row in store.list_characters()}
    assert "han-seoyun" in ids
    assert "wang-dagyeong" in ids
