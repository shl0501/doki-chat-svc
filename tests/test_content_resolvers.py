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
