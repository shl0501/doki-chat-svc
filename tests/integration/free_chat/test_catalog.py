from __future__ import annotations

import json

from relationship_quest_chat.adapters.storage.in_memory import (
    InMemoryChapterRunRepository,
)
from tests.support.active_content import active_chapter_revisions
from tests.support.content import (
    ACTIVE_CHARACTER_UID,
    HAN_SOMIN_CHARACTER_UID,
    OTHER_ACTIVE_CHARACTER_UID,
    SEO_JIAN_CHARACTER_UID,
)
from tests.support.free_chat_ids import PARK_SERA_CHARACTER_UID, PARK_SERA_VIDEO_CALL_UID
from tests.support.paths import DATA_DIR
from tests.support.scripted_pipeline import ScriptedPipeline, ScriptedPipelineFactory
from tests.support.uid_run_store import UidRunStore as RunStore

EXPECTED_FREE_CHAT = {
    "lee-seoyeon": (
        ACTIVE_CHARACTER_UID,
        "0a7c5ad6-a7a4-42aa-b1a7-f582ee0d6afa",
    ),
    "park-sera": (
        PARK_SERA_CHARACTER_UID,
        str(PARK_SERA_VIDEO_CALL_UID),
    ),
    "lee-haeun": (
        OTHER_ACTIVE_CHARACTER_UID,
        "ca9ccf9d-bdf1-428c-b010-9bf2728c06ba",
    ),
    "han-somin": (
        HAN_SOMIN_CHARACTER_UID,
        "754c4f04-d557-4b10-a025-9550766b57e7",
    ),
    "seo-jian": (
        SEO_JIAN_CHARACTER_UID,
        "9780c8c6-9beb-4ed8-af13-1bc067105012",
    ),
}


def _store() -> RunStore:
    return RunStore(
        pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()),
        repository=InMemoryChapterRunRepository(),
    )


def test_all_active_catalogs_expose_three_chapters_and_ledger_owned_free_chat() -> None:
    store = _store()

    for character_slug, (character_uid, free_chat_uid) in EXPECTED_FREE_CHAT.items():
        catalog = store.character_catalog(character_uid)
        chapters = catalog["chapters"]
        assert [chapter["number"] for chapter in chapters] == [1, 2, 3, 4], character_slug
        assert [chapter["mode"] for chapter in chapters] == [
            "CHAPTER",
            "CHAPTER",
            "CHAPTER",
            "FREE_CHAT",
        ], character_slug
        assert chapters[3]["chapterUid"] == free_chat_uid, character_slug
        assert chapters[3]["entryStage"] == "DATING", character_slug
        assert chapters[3]["turnLimit"] is None, character_slug


def test_catalog_exposes_free_chat_mode_and_backgrounds() -> None:
    store = _store()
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
    store = _store()
    content = store._handle.current_content(
        PARK_SERA_CHARACTER_UID, PARK_SERA_VIDEO_CALL_UID,
        locale="ko"
    )
    # 기대값은 활성 통화 챕터 정의가 pin한 배경에서 읽는다. 배경 자산을 새 revision으로
    # 교체해도 이 테스트는 "정의가 고른 자산이 그대로 실린다"만 본다.
    definition = json.loads(
        (
            DATA_DIR
            / "chapter_definitions"
            / f"{active_chapter_revisions(PARK_SERA_CHARACTER_UID)[-1]}.json"
        ).read_text(encoding="utf-8")
    )
    backgrounds = definition["scene"]["backgrounds"]
    assert len(backgrounds) > 1
    assert set(content.chapter.background_assets) == set(backgrounds)
    for key, revision in backgrounds.items():
        assert content.chapter.assets_for(key).chapter_asset_id == revision
        assert content.chapter.assets_for(key).scene_facts
    assert (
        content.chapter.assets_for(None).chapter_asset_id
        == definition["scene"]["chapterAssetRevision"]
    )
