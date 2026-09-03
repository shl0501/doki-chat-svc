from __future__ import annotations

from relationship_quest_chat.adapters.storage.in_memory import (
    InMemoryChapterRunRepository,
)
from tests.free_chat_contracts import (
    PARK_SERA_CHARACTER_UID,
    PARK_SERA_VIDEO_CALL_UID,
)
from tests.support.uid_run_store import UidRunStore as RunStore
from tests.test_poc_live_generation import ScriptedPipeline, ScriptedPipelineFactory


def test_catalog_exposes_free_chat_mode_and_backgrounds() -> None:
    store = RunStore(
        pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()),
        repository=InMemoryChapterRunRepository(),
    )
    catalog = store.character_catalog(PARK_SERA_CHARACTER_UID)
    card = next(
        c for c in catalog["chapters"] if c["chapterUid"] == str(PARK_SERA_VIDEO_CALL_UID)
    )
    assert card["number"] == 4
    assert card["turnLimit"] is None
    assert card["mode"] == "FREE_CHAT"
    assert card["backgrounds"] == ["CLUB", "HOTEL_CAFE", "HOTEL_LOUNGE"]
    ch3 = next(c for c in catalog["chapters"] if c["number"] == 3)
    assert ch3["mode"] == "CHAPTER"
    assert ch3["backgrounds"] == []
    assert ch3["turnLimit"] == 10


def test_pinned_content_carries_background_assets() -> None:
    store = RunStore(
        pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()),
        repository=InMemoryChapterRunRepository(),
    )
    content = store._handle.current_content(
        PARK_SERA_CHARACTER_UID, PARK_SERA_VIDEO_CALL_UID
    )
    assert set(content.chapter.background_assets) == {
        "CLUB",
        "HOTEL_CAFE",
        "HOTEL_LOUNGE",
    }
    assert content.chapter.assets_for("CLUB").scene_facts[0].startswith(
        "세라는 지금 처음 만났던 클럽"
    )
    assert (
        content.chapter.assets_for(None).chapter_asset_id
        == "park-sera-video-call-hotel-lounge-context-r1"
    )
