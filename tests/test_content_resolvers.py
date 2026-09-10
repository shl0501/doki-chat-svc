from __future__ import annotations

import hashlib
from copy import deepcopy
from pathlib import Path
from uuid import UUID

import pytest

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.domain.content import resolvers
from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV5
from relationship_quest_chat.domain.quest.models import QuestChapterBinding, QuestSpec
from relationship_quest_chat.ports.content_registry import (
    ContentSourceError,
    UnknownContentPointer,
)
from tests.support.content_tree import (
    REAL_DATA,
    build_fixture_data_tree,
)

_SERVED_CHAPTERS = (
    (UUID("c6fca6ba-406f-4ec2-a3dd-9677f7215dfe"), UUID("74d2ca6b-83b0-4cc4-94c2-5d61e0962166")),
    (UUID("c6fca6ba-406f-4ec2-a3dd-9677f7215dfe"), UUID("4b0be885-922a-406c-9f66-31a048155c93")),
    (UUID("c6fca6ba-406f-4ec2-a3dd-9677f7215dfe"), UUID("d0a2c19d-3ea5-4d37-9f7a-0fcea8a37ac5")),
    (UUID("481c1c0e-d1c8-46c1-bd9c-823660c1e39a"), UUID("4a0d2292-c644-42ad-852f-97a892854fdd")),
    (UUID("481c1c0e-d1c8-46c1-bd9c-823660c1e39a"), UUID("6eb9ae63-edb9-474f-98ce-53157c52098c")),
    (UUID("481c1c0e-d1c8-46c1-bd9c-823660c1e39a"), UUID("d6d0bf24-001e-4b74-9990-a1307f684c57")),
    (UUID("b505a441-2f48-4616-9c87-d6a16589d7b5"), UUID("495aea8d-fd46-474b-a1b3-62d718020e03")),
    (UUID("b505a441-2f48-4616-9c87-d6a16589d7b5"), UUID("e9558ae6-4120-4e5c-a683-9d578d428cf6")),
    (UUID("b505a441-2f48-4616-9c87-d6a16589d7b5"), UUID("75a6e87b-601b-4a5b-90bc-4dd8e71dd9d1")),
    (UUID("79a8a81a-aa02-4a97-b4de-36e37bd923ae"), UUID("8912e677-4f33-47b5-9cc3-a4a5c4c2a9e9")),
    (UUID("79a8a81a-aa02-4a97-b4de-36e37bd923ae"), UUID("e91b589c-5f3a-47eb-a5f7-1cb27fc5ffe1")),
    (UUID("79a8a81a-aa02-4a97-b4de-36e37bd923ae"), UUID("63d777c8-a83c-430f-b58b-8dd2911e3c4a")),
    (UUID("d52fae6c-e439-4b47-beb7-8c00485be58f"), UUID("d999f04d-58ec-47d5-863f-551d92f977b2")),
    (UUID("d52fae6c-e439-4b47-beb7-8c00485be58f"), UUID("a680cd90-ccf9-4e4e-9001-be0b2a9c95b3")),
    (UUID("d52fae6c-e439-4b47-beb7-8c00485be58f"), UUID("290a798c-aa11-4d8b-815f-a69594e25f01")),
)
ACTIVE_CHARACTER_UID = UUID("c6fca6ba-406f-4ec2-a3dd-9677f7215dfe")
ACTIVE_CH1_UID = UUID("74d2ca6b-83b0-4cc4-94c2-5d61e0962166")


@pytest.fixture()
def source(tmp_path: Path) -> FileContentSource:
    return FileContentSource(build_fixture_data_tree(tmp_path))


def test_resolve_persona_v5_returns_the_modular_spec(source: FileContentSource) -> None:
    persona = resolvers.resolve_persona_v5(source, "han-seoyun-musical-r5")

    assert isinstance(persona, PersonaSpecV5)
    assert persona.persona_id == "han-seoyun-musical"
    assert (
        persona.source_digest
        == hashlib.sha256(
            (REAL_DATA / "personas" / "han-seoyun-musical-r5.json").read_bytes()
        ).hexdigest()
    )


def test_resolve_persona_v5_rejects_a_legacy_flat_revision(tmp_path: Path) -> None:
    data_dir = build_fixture_data_tree(tmp_path)
    (data_dir / "personas" / "han-seoyun-musical-r4.json").write_bytes(
        (REAL_DATA / "personas" / "han-seoyun-musical-r4.json").read_bytes()
    )

    with pytest.raises(ContentSourceError, match="character-persona-v5"):
        resolvers.resolve_persona_v5(FileContentSource(data_dir), "han-seoyun-musical-r4")


def test_resolve_relationship_profile(source: FileContentSource) -> None:
    profile = resolvers.resolve_relationship_profile(source, "han-seoyun-first-date-r1")

    assert profile.chapter_key == "FIRST_DATE_MUSICAL"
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
    quest = resolvers.quest_for_character_uid(real_source, ACTIVE_CHARACTER_UID)
    content = resolvers.resolve_quest_chapter(real_source, quest, ACTIVE_CH1_UID)
    assert content.prompt_frame.revision == content.prompt_bundle.effective_frame_revision
    if content.prompt_bundle.frame_revision is None:
        assert "prompt_frame" not in content.content_revisions
    else:
        assert content.content_revisions["prompt_frame"] == content.prompt_frame.revision


@pytest.mark.parametrize("character_uid,chapter_uid", _SERVED_CHAPTERS)
def test_every_served_chapter_pins_the_v2_bundle_and_explicit_frame(
    character_uid: UUID, chapter_uid: UUID
) -> None:
    """서빙되는 모든 챕터가 split-prompt-bundle-v2 + 명시 frameRevision이다(Task 10 bump).

    frame revision 문자열 자체는 pointer-현행이라 다음 frame 재발급에 바뀐다 — 여기서는
    v2 스키마와 self-consistency만 확인한다. 대상 목록은 활성 pointer에서 파생한다.
    """

    real_source = FileContentSource(REAL_DATA)
    quest = resolvers.quest_for_character_uid(real_source, character_uid)
    content = resolvers.resolve_quest_chapter(real_source, quest, chapter_uid)

    assert content.prompt_bundle.schema_version == "split-prompt-bundle-v2"
    assert content.prompt_bundle.frame_revision is not None
    assert content.prompt_bundle.frame_revision == content.prompt_frame.revision
    assert content.content_revisions["prompt_frame"] == content.prompt_frame.revision


@pytest.mark.parametrize("character_uid,chapter_uid", _SERVED_CHAPTERS)
def test_every_active_plain_text_dialogue_uses_fixed_gemini_3_6_native_minimal(
    character_uid: UUID, chapter_uid: UUID
) -> None:
    real_source = FileContentSource(REAL_DATA)
    quest = resolvers.quest_for_character_uid(real_source, character_uid)
    content = resolvers.resolve_quest_chapter(real_source, quest, chapter_uid)

    revision = content.prompt_bundle.dialogue.model_config_revision
    assert revision == "dialogue-gemini-3-6-flash-native-minimal-v1"

    config = resolvers.resolve_model_config(real_source, revision)
    assert config.provider == "google-gemini"
    assert config.endpoint == "generate-content"
    assert config.model == "gemini-3.6-flash"
    assert config.reasoning_effort == "minimal"
    assert config.max_output_tokens == 600


def test_quest_for_character_uid_uses_only_the_uuid_pointer() -> None:
    character_uid = UUID("30000000-0000-4000-8000-000000000001")
    payload = {
        "schemaVersion": "character-quest-v4",
        "questRevision": "fixture-uid-quest-v1",
        "characterUid": str(character_uid),
        "characterSlug": "fixture-slug",
        "display": {"name": "픽스처", "tagline": "UID 조회", "order": 1},
        "personaRevision": "fixture-persona-r1",
        "chapters": [
            {
                "chapterUid": "30000000-0000-4000-8000-000000000101",
                "chapterRevision": "fixture-definition-r1",
                "profileRevision": "fixture-profile-r1",
            }
        ],
    }

    class RecordingSource:
        def __init__(self) -> None:
            self.pointer_calls: list[tuple[str, str]] = []

        def pointer(self, kind: str, key: str) -> str:
            self.pointer_calls.append((kind, key))
            if key == str(character_uid):
                return "fixture-uid-quest-v1"
            raise UnknownContentPointer(key)

        def raw(self, kind: str, revision: str):
            return payload, "digest"

    source = RecordingSource()
    quest = resolvers.quest_for_character_uid(source, character_uid)

    assert quest.quest_revision == "fixture-uid-quest-v1"
    assert source.pointer_calls == [("quest", str(character_uid))]


def test_quest_for_character_uid_does_not_retry_a_slug_pointer() -> None:
    character_uid = UUID("30000000-0000-4000-8000-000000000001")

    class SlugOnlySource:
        def __init__(self) -> None:
            self.pointer_calls: list[tuple[str, str]] = []

        def pointer(self, kind: str, key: str) -> str:
            self.pointer_calls.append((kind, key))
            if key == "fixture-slug":
                return "fixture-uid-quest-v1"
            raise UnknownContentPointer(key)

    source = SlugOnlySource()
    with pytest.raises(UnknownContentPointer, match=str(character_uid)):
        resolvers.quest_for_character_uid(source, character_uid)
    assert source.pointer_calls == [("quest", str(character_uid))]


def test_resolve_quest_chapter_selects_by_uid_and_ignores_changed_slug() -> None:
    chapter_uid = UUID("74d2ca6b-83b0-4cc4-94c2-5d61e0962166")
    quest = QuestSpec(
        schema_version="character-quest-v4",
        quest_revision="changed-slug-quest-v1",
        character_slug="renamed-character",
        display_name="이서연",
        tagline="slug 독립성",
        display_order=1,
        persona_revision="lee-seoyeon-r6",
        chapters=(
            QuestChapterBinding(
                chapter_slug="completely-changed-chapter-slug",
                profile_revision="lee-seoyeon-first-meeting-cafe-r1",
                chapter_revision="lee-seoyeon-first-meeting-cafe-v3",
                chapter_uid=chapter_uid,
            ),
        ),
        source_digest="digest",
        character_uid=UUID("c6fca6ba-406f-4ec2-a3dd-9677f7215dfe"),
    )

    content = resolvers.resolve_quest_chapter(FileContentSource(REAL_DATA), quest, chapter_uid)

    assert content.definition.chapter_key == "LEE_SEOYEON_FIRST_MEETING_CAFE"
    assert content.binding.chapter_slug == "completely-changed-chapter-slug"
    assert content.definition.chapter_revision == "lee-seoyeon-first-meeting-cafe-v3"


def test_list_quests_uses_character_uid_as_the_only_tie_breaker() -> None:
    source = FileContentSource(REAL_DATA)
    quests = resolvers.list_quests(source)

    assert [quest.character_uid for quest in quests] == [
        UUID("c6fca6ba-406f-4ec2-a3dd-9677f7215dfe"),
        UUID("481c1c0e-d1c8-46c1-bd9c-823660c1e39a"),
        UUID("b505a441-2f48-4616-9c87-d6a16589d7b5"),
        UUID("79a8a81a-aa02-4a97-b4de-36e37bd923ae"),
        UUID("d52fae6c-e439-4b47-beb7-8c00485be58f"),
    ]


def test_list_quests_orders_equal_and_none_orders_only_by_uid() -> None:
    rows = (
        ("40000000-0000-4000-8000-000000000004", None, "same-slug"),
        ("40000000-0000-4000-8000-000000000002", 7, None),
        ("40000000-0000-4000-8000-000000000003", None, "changed-z"),
        ("40000000-0000-4000-8000-000000000001", 7, "same-slug"),
    )
    payloads = {}
    pointers = []
    for index, (uid, order, slug) in enumerate(rows):
        revision = f"sorting-fixture-quest-v{index + 1}"
        payload = {
            "schemaVersion": "character-quest-v4",
            "questRevision": revision,
            "characterUid": uid,
            "display": {"name": revision, "tagline": "sort", "order": order},
            "personaRevision": "fixture-persona-r1",
            "chapters": [
                {
                    "chapterUid": f"50000000-0000-4000-8000-{index + 1:012d}",
                    "chapterRevision": "fixture-definition-r1",
                    "profileRevision": "fixture-profile-r1",
                }
            ],
        }
        if slug is not None:
            payload["characterSlug"] = slug
        payloads[revision] = payload
        pointers.append((uid, revision))

    class SortingSource:
        def raw(self, kind: str, revision: str):
            return deepcopy(payloads[revision]), "digest"

        def list_pointers(self, kind: str):
            assert kind == "quest"
            return tuple(pointers)

    assert [str(quest.character_uid) for quest in resolvers.list_quests(SortingSource())] == [
        "40000000-0000-4000-8000-000000000001",
        "40000000-0000-4000-8000-000000000002",
        "40000000-0000-4000-8000-000000000003",
        "40000000-0000-4000-8000-000000000004",
    ]


def test_slug_changes_do_not_change_order_or_resolved_revisions() -> None:
    baseline_source = FileContentSource(REAL_DATA)

    class ChangedSlugSource:
        def raw(self, kind: str, revision: str):
            payload, digest = baseline_source.raw(kind, revision)
            if kind != "quest":
                return payload, digest
            payload = deepcopy(payload)
            payload["characterSlug"] = "duplicate-character-alias"
            for binding in payload["chapters"]:
                binding["chapterSlug"] = "duplicate-chapter-alias"
            return payload, digest

        def pointer(self, kind: str, key: str) -> str:
            return baseline_source.pointer(kind, key)

        def list_pointers(self, kind: str):
            return baseline_source.list_pointers(kind)

    changed_source = ChangedSlugSource()
    baseline_quests = resolvers.list_quests(baseline_source)
    changed_quests = resolvers.list_quests(changed_source)
    assert [quest.character_uid for quest in changed_quests] == [
        quest.character_uid for quest in baseline_quests
    ]

    baseline_quest = resolvers.quest_for_character_uid(baseline_source, ACTIVE_CHARACTER_UID)
    changed_quest = resolvers.quest_for_character_uid(changed_source, ACTIVE_CHARACTER_UID)
    baseline_content = resolvers.resolve_quest_chapter(
        baseline_source, baseline_quest, ACTIVE_CH1_UID
    )
    changed_content = resolvers.resolve_quest_chapter(changed_source, changed_quest, ACTIVE_CH1_UID)

    assert changed_quest.persona_revision == baseline_quest.persona_revision
    assert (
        changed_content.definition.chapter_revision == baseline_content.definition.chapter_revision
    )
    assert changed_content.binding.profile_revision == baseline_content.binding.profile_revision
