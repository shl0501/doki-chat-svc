"""quest 자산 스키마 (`character-quest-v1`, 설계 §6.1).

**Phase 2에는 `data/quests/` 파일이 없다** — 저작은 Phase 3이다. 여기서는 payload를 손으로
만들어 파서만 고정한다.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import pytest

from relationship_quest_chat.domain.quest.models import (
    QUEST_SCHEMA_VERSION,
    QUEST_SCHEMA_VERSION_V4,
    QuestSpecError,
    parse_quest,
)
from tests.support.character_pack_template import TemplateCharacterIds
from tests.support.content import (
    HAN_SOMIN_CH1_UID,
    HAN_SOMIN_CH2_UID,
    HAN_SOMIN_CH3_UID,
    HAN_SOMIN_CHARACTER_UID,
)

DIGEST = "0" * 64
REVISION = "fixture-quest-v1"
V4_REVISION = "fixture-quest-v4"
V4_CHAR_UID = "11111111-1111-4111-8111-111111111111"
V4_CHAPTER_UIDS = (
    "21111111-1111-4111-8111-111111111111",
    "31111111-1111-4111-8111-111111111111",
    "41111111-1111-4111-8111-111111111111",
)
V3_CHAR_UID = str(HAN_SOMIN_CHARACTER_UID)
V3_CHAPTER_UIDS = (
    str(HAN_SOMIN_CH1_UID),
    str(HAN_SOMIN_CH2_UID),
    str(HAN_SOMIN_CH3_UID),
)


def _payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "schemaVersion": QUEST_SCHEMA_VERSION,
        "questRevision": REVISION,
        "characterId": "fixture-character",
        "display": {"name": "픽스처", "tagline": "테스트 전용", "order": 2},
        "personaRevision": "han-seoyun-musical-r5",
        "chapters": [
            {"chapterId": "FIRST_MEETING_CAFE", "profileRevision": "p1"},
            {"chapterId": "FIRST_DATE_MUSICAL", "profileRevision": "p2"},
            {"chapterId": "SOME_DATE_YAJANG", "profileRevision": "p3"},
        ],
    }
    payload.update(overrides)
    return payload


def _v2_payload() -> dict[str, Any]:
    payload = _payload(schemaVersion="character-quest-v2")
    for index, binding in enumerate(payload["chapters"], start=1):
        binding["chapterRevision"] = f"fixture-chapter-v{index}"
    return payload


def _v3_payload() -> dict[str, Any]:
    payload = _v2_payload()
    payload["schemaVersion"] = "character-quest-v3"
    payload["characterUid"] = V3_CHAR_UID
    for binding, uid in zip(payload["chapters"], V3_CHAPTER_UIDS, strict=True):
        binding["chapterUid"] = uid
    return payload


def _v4_payload() -> dict[str, Any]:
    return {
        "schemaVersion": QUEST_SCHEMA_VERSION_V4,
        "questRevision": V4_REVISION,
        "characterUid": V4_CHAR_UID,
        "characterSlug": "fixture-character",
        "display": {"name": "픽스처", "tagline": "테스트 전용", "order": 2},
        "personaRevision": "han-seoyun-musical-r5",
        "chapters": [
            {
                "chapterUid": V4_CHAPTER_UIDS[0],
                "chapterSlug": "fixture-first-meeting",
                "chapterRevision": "fixture-chapter-v1",
                "profileRevision": "p1",
            },
            {
                "chapterUid": V4_CHAPTER_UIDS[1],
                "chapterSlug": "fixture-first-date",
                "chapterRevision": "fixture-chapter-v2",
                "profileRevision": "p2",
            },
            {
                "chapterUid": V4_CHAPTER_UIDS[2],
                "chapterSlug": "fixture-some-date",
                "chapterRevision": "fixture-chapter-v3",
                "profileRevision": "p3",
            },
        ],
    }


def test_parses_the_reference_payload() -> None:
    quest = parse_quest(REVISION, _payload(), DIGEST)

    assert quest.quest_revision == REVISION
    assert quest.character_slug == "fixture-character"
    assert quest.display_name == "픽스처"
    assert quest.tagline == "테스트 전용"
    assert quest.display_order == 2
    assert quest.persona_revision == "han-seoyun-musical-r5"
    assert quest.source_digest == DIGEST
    assert tuple(b.chapter_slug for b in quest.chapters) == (
        "FIRST_MEETING_CAFE",
        "FIRST_DATE_MUSICAL",
        "SOME_DATE_YAJANG",
    )


def test_chapter_number_is_one_based_array_position() -> None:
    quest = parse_quest(V4_REVISION, _v4_payload(), DIGEST)

    assert quest.chapter_number(UUID(V4_CHAPTER_UIDS[0])) == 1
    assert quest.chapter_number(UUID(V4_CHAPTER_UIDS[2])) == 3


def test_predecessors_are_everything_earlier_in_the_array() -> None:
    quest = parse_quest(V4_REVISION, _v4_payload(), DIGEST)

    assert quest.predecessors(UUID(V4_CHAPTER_UIDS[0])) == ()
    assert quest.predecessors(UUID(V4_CHAPTER_UIDS[2])) == (
        UUID(V4_CHAPTER_UIDS[0]),
        UUID(V4_CHAPTER_UIDS[1]),
    )


def test_binding_for_returns_the_chapter_profile_revision() -> None:
    quest = parse_quest(V4_REVISION, _v4_payload(), DIGEST)

    assert quest.binding_for(UUID(V4_CHAPTER_UIDS[1])).profile_revision == "p2"


def test_binding_for_rejects_a_chapter_outside_the_quest() -> None:
    quest = parse_quest(V4_REVISION, _v4_payload(), DIGEST)

    with pytest.raises(QuestSpecError, match="chapter is not in this quest"):
        quest.binding_for(UUID("51111111-1111-4111-8111-111111111111"))


def test_rejects_a_key_that_differs_from_the_payload_revision() -> None:
    with pytest.raises(QuestSpecError, match="file name and questRevision differ"):
        parse_quest("fixture-quest-v2", _payload(), DIGEST)


def test_rejects_an_unsupported_schema_version() -> None:
    with pytest.raises(QuestSpecError, match="unsupported quest schema"):
        parse_quest(REVISION, _payload(schemaVersion="character-quest-v99"), DIGEST)


def test_missing_schema_version_uses_the_normal_missing_field_diagnostic() -> None:
    payload = _v4_payload()
    del payload["schemaVersion"]

    with pytest.raises(
        QuestSpecError,
        match=r"quest fields differ; missing=\['schemaVersion'\], unknown=\[\]",
    ):
        parse_quest(V4_REVISION, payload, DIGEST)


def test_rejects_unknown_or_missing_root_fields() -> None:
    payload = _payload()
    payload["extra"] = 1

    with pytest.raises(QuestSpecError, match="fields differ"):
        parse_quest(REVISION, payload, DIGEST)


def test_rejects_a_repeated_chapter_id() -> None:
    payload = _payload(
        chapters=[
            {"chapterId": "FIRST_MEETING_CAFE", "profileRevision": "p1"},
            {"chapterId": "FIRST_MEETING_CAFE", "profileRevision": "p2"},
        ]
    )

    with pytest.raises(QuestSpecError, match="must not repeat a chapterId"):
        parse_quest(REVISION, payload, DIGEST)


def test_rejects_an_empty_chapter_array() -> None:
    with pytest.raises(QuestSpecError, match="at least one chapter"):
        parse_quest(REVISION, _payload(chapters=[]), DIGEST)


def test_display_order_may_be_null_but_the_key_is_required() -> None:
    quest = parse_quest(
        REVISION,
        _payload(display={"name": "픽스처", "tagline": "테스트 전용", "order": None}),
        DIGEST,
    )
    assert quest.display_order is None

    with pytest.raises(QuestSpecError, match="fields differ"):
        parse_quest(REVISION, _payload(display={"name": "a", "tagline": "b"}), DIGEST)


def test_rejects_a_non_integer_display_order() -> None:
    payload = _payload(display={"name": "픽스처", "tagline": "테스트 전용", "order": "2"})

    with pytest.raises(QuestSpecError, match="display.order must be null or an integer"):
        parse_quest(REVISION, payload, DIGEST)


def test_v3_quest_parses_uids_and_legacy_metadata_without_id_attributes() -> None:
    quest = parse_quest(REVISION, _v3_payload(), DIGEST)

    assert quest.character_uid == UUID(V3_CHAR_UID)
    assert quest.character_slug == "fixture-character"
    assert tuple(binding.chapter_uid for binding in quest.chapters) == tuple(
        UUID(uid) for uid in V3_CHAPTER_UIDS
    )
    assert tuple(binding.chapter_slug for binding in quest.chapters) == (
        "FIRST_MEETING_CAFE",
        "FIRST_DATE_MUSICAL",
        "SOME_DATE_YAJANG",
    )
    assert not hasattr(quest, "character_id")
    assert all(not hasattr(binding, "chapter_id") for binding in quest.chapters)


def test_v2_quest_uid_accessors_are_none() -> None:
    quest = parse_quest(REVISION, _v2_payload(), DIGEST)

    assert quest.character_uid is None
    assert all(binding.chapter_uid is None for binding in quest.chapters)


def test_v3_requires_character_uid() -> None:
    payload = _v3_payload()
    del payload["characterUid"]

    with pytest.raises(QuestSpecError):
        parse_quest(REVISION, payload, DIGEST)


def test_v4_parses_uuid_identity_separately_from_optional_slugs() -> None:
    payload = _v4_payload()

    quest = parse_quest(V4_REVISION, payload, "a" * 64)

    assert quest.character_uid == UUID("11111111-1111-4111-8111-111111111111")
    assert quest.character_slug == "fixture-character"
    assert quest.chapters[0].chapter_uid == UUID(
        "21111111-1111-4111-8111-111111111111"
    )
    assert quest.chapters[0].chapter_slug == "fixture-first-meeting"
    assert not hasattr(quest, "character_id")
    assert not hasattr(quest.chapters[0], "chapter_id")
    assert quest.binding_for(UUID(V4_CHAPTER_UIDS[1])).profile_revision == "p2"
    assert quest.predecessors(UUID(V4_CHAPTER_UIDS[2])) == tuple(
        UUID(uid) for uid in V4_CHAPTER_UIDS[:2]
    )


@pytest.mark.parametrize("missing", ["characterUid", "chapterUid"])
def test_v4_requires_character_and_chapter_uids(missing: str) -> None:
    payload = _v4_payload()
    if missing == "characterUid":
        del payload[missing]
    else:
        del payload["chapters"][0][missing]

    with pytest.raises(QuestSpecError, match="fields differ"):
        parse_quest(V4_REVISION, payload, DIGEST)


@pytest.mark.parametrize(
    "slug_value", [pytest.param(None, id="null"), pytest.param("", id="empty")]
)
def test_v4_optional_slugs_accept_null_or_any_string(slug_value: str | None) -> None:
    payload = _v4_payload()
    payload["characterSlug"] = slug_value
    payload["chapters"][0]["chapterSlug"] = slug_value

    quest = parse_quest(V4_REVISION, payload, DIGEST)

    assert quest.character_slug == slug_value
    assert quest.chapters[0].chapter_slug == slug_value


def test_v4_optional_slugs_may_be_omitted() -> None:
    payload = _v4_payload()
    del payload["characterSlug"]
    for binding in payload["chapters"]:
        del binding["chapterSlug"]

    quest = parse_quest(V4_REVISION, payload, DIGEST)

    assert quest.character_slug is None
    assert all(binding.chapter_slug is None for binding in quest.chapters)


@pytest.mark.parametrize(
    "invalid_uid",
    [
        "11111111-1111-4111-8111-11111111111A",
        "11111111111141118111111111111111",
        "not-a-uuid",
    ],
)
@pytest.mark.parametrize("field", ["characterUid", "chapterUid"])
def test_v4_rejects_noncanonical_or_malformed_uids(
    field: str, invalid_uid: str
) -> None:
    payload = _v4_payload()
    if field == "characterUid":
        payload[field] = invalid_uid
    else:
        payload["chapters"][0][field] = invalid_uid

    with pytest.raises(QuestSpecError, match="lowercase RFC 4122 UUID"):
        parse_quest(V4_REVISION, payload, DIGEST)


def test_v4_rejects_duplicate_chapter_uids() -> None:
    payload = _v4_payload()
    payload["chapters"][1]["chapterUid"] = payload["chapters"][0]["chapterUid"]

    with pytest.raises(QuestSpecError, match="must not repeat chapterUid"):
        parse_quest(V4_REVISION, payload, DIGEST)


def test_v4_allows_duplicate_chapter_slugs() -> None:
    payload = _v4_payload()
    payload["chapters"][1]["chapterSlug"] = payload["chapters"][0]["chapterSlug"]

    quest = parse_quest(V4_REVISION, payload, DIGEST)

    assert quest.chapters[0].chapter_slug == quest.chapters[1].chapter_slug


def test_v4_slug_changes_and_duplicates_do_not_change_uid_domain_behavior() -> None:
    original_payload = _v4_payload()
    changed_payload = _v4_payload()
    long_duplicate_slug = "slug-metadata-" * 1_000
    changed_payload["characterSlug"] = long_duplicate_slug
    for binding in changed_payload["chapters"]:
        binding["chapterSlug"] = long_duplicate_slug

    original = parse_quest(V4_REVISION, original_payload, DIGEST)
    changed = parse_quest(V4_REVISION, changed_payload, DIGEST)
    target_uid = UUID(V4_CHAPTER_UIDS[2])

    assert changed.character_slug == long_duplicate_slug
    assert changed.binding_for(target_uid).chapter_uid == target_uid
    assert changed.binding_for(target_uid).profile_revision == (
        original.binding_for(target_uid).profile_revision
    )
    assert changed.chapter_number(target_uid) == original.chapter_number(target_uid)
    assert changed.predecessors(target_uid) == original.predecessors(target_uid)


def test_character_pack_fixture_requires_explicit_uids() -> None:
    with pytest.raises(TypeError, match="character_uid.*chapter_uids"):
        TemplateCharacterIds(
            character_id="fixture-character",
            persona_revision="fixture-persona-r1",
            quest_revision="fixture-quest-r1",
            chapter_ids=("CHAPTER_ONE", "CHAPTER_TWO", "CHAPTER_THREE"),
            profile_revisions=("profile-1", "profile-2", "profile-3"),
            chapter_definition_revisions=("definition-1", "definition-2", "definition-3"),
            chapter_asset_revisions=("asset-1", "asset-2", "asset-3"),
        )


def test_v3_rejects_malformed_uuid() -> None:
    payload = _v3_payload()
    payload["characterUid"] = "B505A441-2F48-4616-9C87-D6A16589D7B5"

    with pytest.raises(QuestSpecError):
        parse_quest(REVISION, payload, DIGEST)


def test_v3_rejects_duplicate_chapter_uid() -> None:
    payload = _v3_payload()
    payload["chapters"][1]["chapterUid"] = payload["chapters"][0]["chapterUid"]

    with pytest.raises(QuestSpecError):
        parse_quest(REVISION, payload, DIGEST)


def test_v2_rejects_uid_fields() -> None:
    payload = _v2_payload()
    payload["characterUid"] = V3_CHAR_UID

    with pytest.raises(QuestSpecError):
        parse_quest(REVISION, payload, DIGEST)
