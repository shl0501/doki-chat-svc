from __future__ import annotations

from copy import deepcopy
from typing import Any

import pytest

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.domain.content.character_pack import (
    CharacterPackValidationError,
    resolve_character_pack,
)
from tests.support.content import (
    ACTIVE_CH1_UID,
    ACTIVE_CH2_UID,
    ACTIVE_CH3_UID,
    ACTIVE_CHARACTER_UID,
)
from tests.support.paths import DATA_DIR

DATA = DATA_DIR
QUEST_REVISION = "lee-seoyeon-quest-v7"
FRAME_REVISION = "split-frame-r5-v10"
CHARACTER_UID = ACTIVE_CHARACTER_UID
CHAPTER_UIDS = (
    ACTIVE_CH1_UID,
    ACTIVE_CH2_UID,
    ACTIVE_CH3_UID,
)


class OverlaySource:
    def __init__(self, base: FileContentSource) -> None:
        self._base = base
        self._overrides: dict[tuple[str, str], dict[str, Any]] = {}
        self._pointer_overrides: dict[str, tuple[tuple[str, str], ...]] = {}

    def override(self, kind: str, revision: str, payload: dict[str, Any]) -> None:
        self._overrides[kind, revision] = payload

    def override_pointers(self, kind: str, pointers: tuple[tuple[str, str], ...]) -> None:
        self._pointer_overrides[kind] = pointers

    def raw(self, kind: str, revision: str) -> tuple[dict[str, Any], str]:
        override = self._overrides.get((kind, revision))
        if override is not None:
            return override, f"overlay-{kind}-{revision}"
        return self._base.raw(kind, revision)

    def pointer(self, kind: str, key: str, *, locale: str = "ko") -> str:
        for pointer_key, revision in self.list_pointers(kind, locale=locale):
            if pointer_key == key:
                return revision
        return self._base.pointer(kind, key, locale=locale)

    def list_pointers(
        self, kind: str, *, locale: str = "ko"
    ) -> tuple[tuple[str, str], ...]:
        return self._pointer_overrides.get(kind, self._base.list_pointers(kind, locale=locale))


@pytest.fixture
def source() -> FileContentSource:
    return FileContentSource(DATA)


def test_active_v4_pack_closure_uses_uid_identity(source: FileContentSource) -> None:
    closure = resolve_character_pack(source, QUEST_REVISION, FRAME_REVISION)

    assert closure.schema_version == "character-pack-closure-v1"
    assert closure.character_uid == CHARACTER_UID
    assert closure.chapter_uids == CHAPTER_UIDS
    assert closure.persona_revision == "lee-seoyeon-r6"
    assert closure.prompt_frame_revision == FRAME_REVISION


def test_pack_rejects_an_active_pre_v4_quest(source: FileContentSource) -> None:
    with pytest.raises(CharacterPackValidationError, match="schemaVersion"):
        resolve_character_pack(source, "lee-seoyeon-quest-v4", FRAME_REVISION)


def test_pack_rejects_wrong_chapter_count(source: FileContentSource) -> None:
    overlay = OverlaySource(source)
    payload, _ = source.raw("quest", QUEST_REVISION)
    payload = deepcopy(payload)
    payload["chapters"] = payload["chapters"][:2]
    overlay.override("quest", QUEST_REVISION, payload)

    with pytest.raises(CharacterPackValidationError, match="three gated chapters"):
        resolve_character_pack(overlay, QUEST_REVISION, FRAME_REVISION)


def test_pack_rejects_duplicate_character_uid_across_active_quests(
    source: FileContentSource,
) -> None:
    overlay = OverlaySource(source)
    duplicate_revision = "fixture-duplicate-character-quest-v1"
    duplicate, _ = source.raw("quest", "lee-haeun-quest-v7")
    duplicate = deepcopy(duplicate)
    duplicate["questRevision"] = duplicate_revision
    duplicate["characterUid"] = str(CHARACTER_UID)
    overlay.override("quest", duplicate_revision, duplicate)
    overlay.override_pointers(
        "quest",
        (
            *source.list_pointers("quest"),
            ("30000000-0000-4000-8000-000000000001", duplicate_revision),
        ),
    )

    with pytest.raises(CharacterPackValidationError, match="characterUid"):
        resolve_character_pack(overlay, QUEST_REVISION, FRAME_REVISION)


def test_pack_rejects_duplicate_chapter_uid_across_active_quests(source: FileContentSource) -> None:
    overlay = OverlaySource(source)
    duplicate_revision = "fixture-duplicate-chapter-quest-v1"
    duplicate, _ = source.raw("quest", "lee-haeun-quest-v7")
    duplicate = deepcopy(duplicate)
    duplicate["questRevision"] = duplicate_revision
    duplicate["characterUid"] = "30000000-0000-4000-8000-000000000001"
    duplicate["chapters"][0]["chapterUid"] = str(CHAPTER_UIDS[0])
    overlay.override("quest", duplicate_revision, duplicate)
    overlay.override_pointers(
        "quest",
        (*source.list_pointers("quest"), (duplicate["characterUid"], duplicate_revision)),
    )

    with pytest.raises(CharacterPackValidationError, match="chapterUid"):
        resolve_character_pack(overlay, QUEST_REVISION, FRAME_REVISION)


def test_missing_and_duplicate_slugs_do_not_change_pack_closure(source: FileContentSource) -> None:
    baseline = resolve_character_pack(source, QUEST_REVISION, FRAME_REVISION)
    overlay = OverlaySource(source)
    candidate, _ = source.raw("quest", QUEST_REVISION)
    candidate = deepcopy(candidate)
    candidate.pop("characterSlug")
    candidate["chapters"][0].pop("chapterSlug")
    candidate["chapters"][1]["chapterSlug"] = "duplicate-alias"
    candidate["chapters"][2]["chapterSlug"] = "duplicate-alias"
    overlay.override("quest", QUEST_REVISION, candidate)

    changed = resolve_character_pack(overlay, QUEST_REVISION, FRAME_REVISION)

    assert changed.character_uid == baseline.character_uid
    assert changed.chapter_uids == baseline.chapter_uids
    assert changed.persona_revision == baseline.persona_revision
    assert changed.chapter_definition_revisions == baseline.chapter_definition_revisions
    assert changed.relationship_profile_revisions == baseline.relationship_profile_revisions


def test_pack_rejects_authoring_placeholder_markers(source: FileContentSource) -> None:
    overlay = OverlaySource(source)
    revision = "lee-seoyeon-first-date-exhibition-v5"
    payload, _ = source.raw("chapter_definition", revision)
    payload = deepcopy(payload)
    payload["display"]["title"] = "[교체 필수]"
    overlay.override("chapter_definition", revision, payload)

    with pytest.raises(CharacterPackValidationError, match="placeholder"):
        resolve_character_pack(overlay, QUEST_REVISION, FRAME_REVISION)


def test_pack_report_contains_uid_fields_and_no_definition_bodies(
    source: FileContentSource,
) -> None:
    report = resolve_character_pack(source, QUEST_REVISION, FRAME_REVISION).as_dict()

    assert report["characterUid"] == str(CHARACTER_UID)
    assert report["chapterUids"] == [str(value) for value in CHAPTER_UIDS]
    assert "characterId" not in report
    assert "chapterIds" not in report
    assert all(set(pin) == {"kind", "revision", "digest"} for pin in report["definitionDigests"])
