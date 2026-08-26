from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.domain.content.character_pack import (
    CharacterPackValidationError,
    active_shared_prompt_frame_revision,
    resolve_character_pack,
)

DATA = Path(__file__).parents[1] / "data"


class OverlaySource:
    def __init__(self, base: FileContentSource) -> None:
        self._base = base
        self._overrides: dict[tuple[str, str], dict[str, Any]] = {}
        self._pointer_overrides: dict[str, tuple[tuple[str, str], ...]] = {}

    def override(self, kind: str, revision: str, payload: dict[str, Any]) -> None:
        self._overrides[kind, revision] = payload

    def override_pointers(
        self, kind: str, pointers: tuple[tuple[str, str], ...]
    ) -> None:
        self._pointer_overrides[kind] = pointers

    def raw(self, kind: str, revision: str) -> tuple[dict[str, Any], str]:
        override = self._overrides.get((kind, revision))
        if override is not None:
            return override, f"overlay-{kind}-{revision}"
        return self._base.raw(kind, revision)

    def pointer(self, kind: str, key: str) -> str:
        for pointer_key, revision in self.list_pointers(kind):
            if pointer_key == key:
                return revision
        return self._base.pointer(kind, key)

    def list_pointers(self, kind: str) -> tuple[tuple[str, str], ...]:
        return self._pointer_overrides.get(kind, self._base.list_pointers(kind))


class ReorderedSource:
    """Same source facts with intentionally different decoded/pointer ordering."""

    def __init__(self, base: FileContentSource) -> None:
        self._base = base

    def raw(self, kind: str, revision: str) -> tuple[dict[str, Any], str]:
        payload, digest = self._base.raw(kind, revision)
        reordered = _reverse_mapping_order(payload)
        assert isinstance(reordered, dict)
        return reordered, digest

    def pointer(self, kind: str, key: str) -> str:
        return self._base.pointer(kind, key)

    def list_pointers(self, kind: str) -> tuple[tuple[str, str], ...]:
        return tuple(reversed(self._base.list_pointers(kind)))


def _reverse_mapping_order(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: _reverse_mapping_order(child)
            for key, child in reversed(tuple(value.items()))
        }
    if isinstance(value, list):
        return [_reverse_mapping_order(child) for child in value]
    return value


@pytest.fixture
def source() -> FileContentSource:
    return FileContentSource(DATA)


def test_han_pack_closure_has_one_persona_and_three_ordered_chapters(
    source: FileContentSource,
) -> None:
    frame = active_shared_prompt_frame_revision(source)

    closure = resolve_character_pack(source, "han-seoyun-quest-v9", frame)

    assert closure.schema_version == "character-pack-closure-v1"
    assert closure.character_id == "han-seoyun"
    assert closure.persona_revision == "han-seoyun-musical-r6"
    assert closure.chapter_ids == (
        "FIRST_MEETING_CAFE",
        "FIRST_DATE_MUSICAL",
        "SOME_DATE_YAJANG",
    )
    assert closure.prompt_frame_revision == "split-frame-r5-v8"
    assert len(closure.relationship_profile_revisions) == 3
    assert len(closure.chapter_definition_revisions) == 3


def test_closure_digest_is_deterministic_across_source_and_pointer_order(
    source: FileContentSource,
) -> None:
    frame = active_shared_prompt_frame_revision(source)

    normal = resolve_character_pack(source, "han-seoyun-quest-v9", frame)
    reordered = resolve_character_pack(
        ReorderedSource(source),
        "han-seoyun-quest-v9",
        frame,
    )

    assert reordered.definition_pins == normal.definition_pins
    assert reordered.closure_digest == normal.closure_digest


def test_wang_pack_has_distinct_chapters_and_same_shared_frame(
    source: FileContentSource,
) -> None:
    frame = active_shared_prompt_frame_revision(source)

    closure = resolve_character_pack(source, "wang-dagyeong-quest-v10", frame)

    assert closure.chapter_ids == (
        "WANG_FIRST_MEETING_NIGHT_STORE",
        "WANG_FIRST_DATE_PHOTO_BOOTH",
        "WANG_SOME_DATE_POJANG",
    )
    assert closure.prompt_frame_revision == frame == "split-frame-r5-v8"


def test_pack_rejects_a_different_prompt_frame(source: FileContentSource) -> None:
    with pytest.raises(CharacterPackValidationError, match="prompt frame"):
        resolve_character_pack(source, "han-seoyun-quest-v7", "split-frame-other-v1")


def test_pack_rejects_non_v5_persona(source: FileContentSource) -> None:
    overlay = OverlaySource(source)
    payload, _ = source.raw("persona", "han-seoyun-musical-r4")
    overlay.override("persona", "han-seoyun-musical-r5", deepcopy(payload))

    with pytest.raises(CharacterPackValidationError, match="persona"):
        resolve_character_pack(overlay, "han-seoyun-quest-v7", "split-frame-r5-v7")


def test_pack_rejects_wrong_chapter_count(source: FileContentSource) -> None:
    overlay = OverlaySource(source)
    payload, _ = source.raw("quest", "han-seoyun-quest-v7")
    payload = deepcopy(payload)
    payload["chapters"] = payload["chapters"][:2]
    overlay.override("quest", "han-seoyun-quest-v7", payload)

    with pytest.raises(CharacterPackValidationError, match="three chapters"):
        resolve_character_pack(overlay, "han-seoyun-quest-v7", "split-frame-r5-v7")


@pytest.mark.parametrize(
    ("candidate_revision", "donor_revision"),
    [
        ("first-meeting-cafe-han-musical-v6", "first-date-musical-v6"),
        ("first-date-musical-v6", "some-date-yajang-v6"),
        ("some-date-yajang-v6", "first-meeting-cafe-han-musical-v6"),
    ],
)
def test_pack_rejects_a_valid_terminal_block_in_the_wrong_fixed_slot(
    source: FileContentSource,
    candidate_revision: str,
    donor_revision: str,
) -> None:
    overlay = OverlaySource(source)
    candidate, _ = source.raw("chapter_definition", candidate_revision)
    donor, _ = source.raw("chapter_definition", donor_revision)
    candidate = deepcopy(candidate)
    candidate["runtime"]["terminalAction"] = deepcopy(
        donor["runtime"]["terminalAction"]
    )
    overlay.override("chapter_definition", candidate_revision, candidate)

    with pytest.raises(CharacterPackValidationError, match="terminal action"):
        resolve_character_pack(overlay, "han-seoyun-quest-v7", "split-frame-r5-v7")


def test_pack_rejects_a_chapter_id_owned_by_another_active_quest(
    source: FileContentSource,
) -> None:
    overlay = OverlaySource(source)
    duplicate_revision = "fixture-duplicate-active-quest-r1"
    duplicate, _ = source.raw("quest", "wang-dagyeong-quest-v8")
    duplicate = deepcopy(duplicate)
    duplicate["questRevision"] = duplicate_revision
    duplicate["characterId"] = "fixture-duplicate-active-character"
    duplicate["chapters"][0]["chapterId"] = "FIRST_MEETING_CAFE"
    overlay.override("quest", duplicate_revision, duplicate)
    overlay.override_pointers(
        "quest",
        (*source.list_pointers("quest"), (duplicate["characterId"], duplicate_revision)),
    )

    with pytest.raises(CharacterPackValidationError, match="active quest chapterId"):
        resolve_character_pack(overlay, "han-seoyun-quest-v7", "split-frame-r5-v7")


def test_pack_excludes_the_candidates_own_active_quest_from_chapter_id_comparison(
    source: FileContentSource,
) -> None:
    overlay = OverlaySource(source)
    candidate_revision = "han-seoyun-quest-candidate-r1"
    candidate, _ = source.raw("quest", "han-seoyun-quest-v7")
    candidate = deepcopy(candidate)
    candidate["questRevision"] = candidate_revision
    overlay.override("quest", candidate_revision, candidate)

    closure = resolve_character_pack(
        overlay,
        candidate_revision,
        "split-frame-r5-v7",
    )

    assert closure.chapter_ids == (
        "FIRST_MEETING_CAFE",
        "FIRST_DATE_MUSICAL",
        "SOME_DATE_YAJANG",
    )


@pytest.mark.parametrize(
    ("field", "value"),
    [("appliesToStage", "FLIRTING"), ("personaId", "other-persona")],
)
def test_pack_rejects_profile_stage_or_persona_drift(
    source: FileContentSource,
    field: str,
    value: str,
) -> None:
    overlay = OverlaySource(source)
    payload, _ = source.raw("relationship_profile", "han-seoyun-first-meeting-r1")
    payload = deepcopy(payload)
    payload[field] = value
    overlay.override("relationship_profile", "han-seoyun-first-meeting-r1", payload)

    with pytest.raises(CharacterPackValidationError, match="profile"):
        resolve_character_pack(overlay, "han-seoyun-quest-v7", "split-frame-r5-v7")


def test_pack_rejects_authoring_placeholder_markers(source: FileContentSource) -> None:
    overlay = OverlaySource(source)
    payload, _ = source.raw("chapter_definition", "first-date-musical-v6")
    payload = deepcopy(payload)
    payload["display"]["title"] = "[교체 필수]"
    overlay.override("chapter_definition", "first-date-musical-v6", payload)

    with pytest.raises(CharacterPackValidationError, match="placeholder"):
        resolve_character_pack(overlay, "han-seoyun-quest-v7", "split-frame-r5-v7")


def test_pack_rejects_authoring_placeholder_markers_in_dictionary_keys(
    source: FileContentSource,
) -> None:
    overlay = OverlaySource(source)
    payload, _ = source.raw(
        "chapter_definition", "first-meeting-cafe-han-musical-v6"
    )
    payload = deepcopy(payload)
    payload["scene"]["meetingContexts"]["replace_context"] = "safe context fact"
    overlay.override(
        "chapter_definition", "first-meeting-cafe-han-musical-v6", payload
    )

    with pytest.raises(CharacterPackValidationError, match="placeholder"):
        resolve_character_pack(overlay, "han-seoyun-quest-v7", "split-frame-r5-v7")


def test_pack_report_contains_no_definition_bodies(source: FileContentSource) -> None:
    closure = resolve_character_pack(
        source,
        "han-seoyun-quest-v9",
        active_shared_prompt_frame_revision(source),
    )

    report = closure.as_dict()
    assert set(report) == {
        "schemaVersion",
        "characterId",
        "questRevision",
        "personaRevision",
        "chapterIds",
        "relationshipProfileRevisions",
        "chapterDefinitionRevisions",
        "chapterAssetRevisions",
        "splitPromptBundleRevisions",
        "promptFrameRevision",
        "modelConfigRevisions",
        "activityRevisions",
        "definitionDigests",
        "closureDigest",
    }
    assert all(set(pin) == {"kind", "revision", "digest"} for pin in report["definitionDigests"])
