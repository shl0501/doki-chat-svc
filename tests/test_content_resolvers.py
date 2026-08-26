from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.domain.content import resolvers
from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV5
from relationship_quest_chat.ports.content_registry import (
    ContentSourceError,
    UnknownContentPointer,
)
from tests.content_fixtures import (
    FIXTURE_CHARACTER_ID,
    FIXTURE_QUEST_REVISION,
    REAL_DATA,
    build_fixture_data_tree,
)


@pytest.fixture()
def source(tmp_path: Path) -> FileContentSource:
    return FileContentSource(build_fixture_data_tree(tmp_path))


def test_resolve_persona_v5_returns_the_modular_spec(source: FileContentSource) -> None:
    persona = resolvers.resolve_persona_v5(source, "han-seoyun-musical-r5")

    assert isinstance(persona, PersonaSpecV5)
    assert persona.persona_id == "han-seoyun-musical"
    assert persona.source_digest == hashlib.sha256(
        (REAL_DATA / "personas" / "han-seoyun-musical-r5.json").read_bytes()
    ).hexdigest()


def test_resolve_persona_v5_rejects_a_legacy_flat_revision(tmp_path: Path) -> None:
    data_dir = build_fixture_data_tree(tmp_path)
    (data_dir / "personas" / "han-seoyun-musical-r4.json").write_bytes(
        (REAL_DATA / "personas" / "han-seoyun-musical-r4.json").read_bytes()
    )

    with pytest.raises(ContentSourceError, match="character-persona-v5"):
        resolvers.resolve_persona_v5(FileContentSource(data_dir), "han-seoyun-musical-r4")


def test_resolve_relationship_profile(source: FileContentSource) -> None:
    profile = resolvers.resolve_relationship_profile(source, "han-seoyun-first-date-r1")

    assert profile.chapter_id == "FIRST_DATE_MUSICAL"
    assert profile.persona_id == "han-seoyun-musical"


def test_resolve_model_config(source: FileContentSource) -> None:
    config = resolvers.resolve_model_config(source, "dialogue-gemini-3-6-flash-minimal-v1")

    assert config.model == "gemini-3.6-flash"
    assert config.api_key_env == "GEMINI_API_KEY"


def test_resolve_prompt_frame(source: FileContentSource) -> None:
    from relationship_quest_chat.domain.content.resolvers import resolve_prompt_frame

    frame = resolve_prompt_frame(source, "split-frame-r5-v1")
    assert frame.revision == "split-frame-r5-v1"
    assert len(frame.source_digest) == 64


def test_resolve_quest_chapter_carries_the_prompt_frame() -> None:
    # 픽스처 트리의 FIRST_MEETING_CAFE 바인딩은 chapterRevision이 없는 archive-only라
    # resolve_quest_chapter를 완주하지 못한다 — 실 데이터로 v1 번들의 암묵 frame 해석을 본다.
    real_source = FileContentSource(REAL_DATA)
    quest = resolvers.quest_for_character(real_source, "han-seoyun")
    content = resolvers.resolve_quest_chapter(real_source, quest, "FIRST_MEETING_CAFE")
    assert content.prompt_frame.revision == content.prompt_bundle.effective_frame_revision
    if content.prompt_bundle.frame_revision is None:
        assert "prompt_frame" not in content.content_revisions
    else:
        assert content.content_revisions["prompt_frame"] == content.prompt_frame.revision


@pytest.mark.parametrize(
    "character_id,chapter_id",
    [
        ("han-seoyun", "FIRST_MEETING_CAFE"),
        ("han-seoyun", "FIRST_DATE_MUSICAL"),
        ("han-seoyun", "SOME_DATE_YAJANG"),
        ("wang-dagyeong", "WANG_FIRST_MEETING_NIGHT_STORE"),
        ("wang-dagyeong", "WANG_FIRST_DATE_PHOTO_BOOTH"),
        ("wang-dagyeong", "WANG_SOME_DATE_POJANG"),
    ],
)
def test_every_served_chapter_pins_the_v2_bundle_and_explicit_frame(
    character_id: str, chapter_id: str
) -> None:
    """서빙되는 6챕터 전부 split-prompt-bundle-v2 + 명시 frameRevision이다(Task 10 bump).

    frame revision 문자열 자체는 pointer-현행이라 다음 frame 재발급에 바뀐다 — 여기서는
    v2 스키마와 self-consistency만 확인한다.
    """

    real_source = FileContentSource(REAL_DATA)
    quest = resolvers.quest_for_character(real_source, character_id)
    content = resolvers.resolve_quest_chapter(real_source, quest, chapter_id)

    assert content.prompt_bundle.schema_version == "split-prompt-bundle-v2"
    assert content.prompt_bundle.frame_revision is not None
    assert content.prompt_bundle.frame_revision == content.prompt_frame.revision
    assert content.content_revisions["prompt_frame"] == content.prompt_frame.revision


@pytest.mark.parametrize(
    "character_id,chapter_id",
    [
        ("han-seoyun", "FIRST_MEETING_CAFE"),
        ("han-seoyun", "FIRST_DATE_MUSICAL"),
        ("han-seoyun", "SOME_DATE_YAJANG"),
        ("wang-dagyeong", "WANG_FIRST_MEETING_NIGHT_STORE"),
        ("wang-dagyeong", "WANG_FIRST_DATE_PHOTO_BOOTH"),
        ("wang-dagyeong", "WANG_SOME_DATE_POJANG"),
        ("moon-haewon", "MOON_FIRST_MEETING_CAFE"),
        ("moon-haewon", "MOON_FIRST_DATE_MUSICAL"),
        ("moon-haewon", "MOON_SOME_DATE_YAJANG"),
    ],
)
def test_every_active_plain_text_dialogue_uses_gemini_3_6_native_minimal(
    character_id: str, chapter_id: str
) -> None:
    real_source = FileContentSource(REAL_DATA)
    quest = resolvers.quest_for_character(real_source, character_id)
    content = resolvers.resolve_quest_chapter(real_source, quest, chapter_id)

    revision = content.prompt_bundle.dialogue.model_config_revision
    assert revision == "dialogue-gemini-3-6-flash-native-minimal-v1"

    config = resolvers.resolve_model_config(real_source, revision)
    assert config.provider == "google-gemini"
    assert config.endpoint == "generate-content"
    assert config.model == "gemini-3.6-flash"
    assert config.reasoning_effort == "minimal"
    assert config.max_output_tokens == 600


def test_chapter_assets_for_chapter_returns_assets_and_revision(source: FileContentSource) -> None:
    assets, revision = resolvers.chapter_assets_for_chapter(source, "FIRST_DATE_MUSICAL")

    assert revision == "first-date-musical-context-v1"
    assert assets.chapter_id == "FIRST_DATE_MUSICAL"
    assert len(assets.activity_candidates) == 2


def test_quest_for_character_resolves_through_the_pointer(source: FileContentSource) -> None:
    quest = resolvers.quest_for_character(source, FIXTURE_CHARACTER_ID)

    assert quest.quest_revision == FIXTURE_QUEST_REVISION
    assert quest.chapter_number("SOME_DATE_YAJANG") == 3


def test_quest_for_an_unknown_character_raises(source: FileContentSource) -> None:
    with pytest.raises(UnknownContentPointer, match="nobody"):
        resolvers.quest_for_character(source, "nobody")


def test_list_quests_sorts_by_display_order_then_character_id(tmp_path: Path) -> None:
    from tests.content_fixtures import FIXTURE_QUEST_PAYLOAD, write_json

    data_dir = build_fixture_data_tree(tmp_path)
    second = dict(FIXTURE_QUEST_PAYLOAD)
    second["questRevision"] = "fixture-aaa-quest-v1"
    second["characterId"] = "fixture-aaa"
    second["display"] = {"name": "에이", "tagline": "정렬용", "order": None}
    write_json(data_dir / "quests" / "fixture-aaa-quest-v1.json", second)

    quests = resolvers.list_quests(FileContentSource(data_dir))

    # order가 있는 캐릭터가 먼저, 없는 캐릭터는 characterId 사전순으로 뒤에 붙는다(§10.1).
    assert [quest.character_id for quest in quests] == [FIXTURE_CHARACTER_ID, "fixture-aaa"]
