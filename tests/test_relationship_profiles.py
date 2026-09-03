from __future__ import annotations

import copy
import json
from dataclasses import FrozenInstanceError, replace
from pathlib import Path

import pytest

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.adapters.content.local_registries import (
    LocalPersonaRegistry,
    LocalRelationshipProfileRegistry,
)
from relationship_quest_chat.domain.chapter.contract import (
    first_date_contract,
    first_meeting_contract,
    some_date_contract,
)
from relationship_quest_chat.domain.prompting.models import SpeechLevel
from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV5
from relationship_quest_chat.domain.prompting.registry import ImmutableAssetChanged
from relationship_quest_chat.domain.prompting.relationship_profiles import (
    ChapterRelationshipProfileSpec,
)
from relationship_quest_chat.domain.relationship.models import Stage

PROJECT_ROOT = Path(__file__).parents[1]
PROFILE_DIRECTORY = PROJECT_ROOT / "data" / "relationship_profiles"
PERSONA_DIRECTORY = PROJECT_ROOT / "data" / "personas"

PROFILE_CASES = (
    (
        "han-seoyun-first-meeting-r1",
        first_meeting_contract,
        Stage.STRANGER,
        "74a5923922f872893b380507a7d0d37c00341a9c47de6b4ab6c8e30ed13eeb52",
    ),
    (
        "han-seoyun-first-date-r1",
        first_date_contract,
        Stage.ACQUAINTANCE,
        "8a71d292067d50c8555d42d0e90dac7790a71bfa12d1f3584c9a4f2eb52a6687",
    ),
    (
        "han-seoyun-some-date-r1",
        some_date_contract,
        Stage.FLIRTING,
        "a812893e76dfb3d399d95032c0331b2b3f3993aa6bb7b20557b9600726cf4f04",
    ),
)

EXPECTED_ENABLED_LOOPS = {
    "han-seoyun-first-meeting-r1": (
        "specific_interest_opens_selective_sharing",
        "respectful_difference_preserves_curiosity",
        "considerate_invitation_invites_practical_reciprocity",
        "personal_disclosure_invites_matched_vulnerability",
        "premature_relationship_definition_slows_closeness",
        "repeated_pressure_hardens_boundary",
        "accountable_apology_allows_limited_repair",
    ),
    "han-seoyun-first-date-r1": (
        "specific_interest_opens_selective_sharing",
        "respectful_difference_preserves_curiosity",
        "personal_disclosure_invites_matched_vulnerability",
        "explicit_affection_is_returned_concretely",
        "premature_relationship_definition_slows_closeness",
        "repeated_pressure_hardens_boundary",
        "accountable_apology_allows_limited_repair",
        "growing_closeness_triggers_protective_distance",
    ),
    "han-seoyun-some-date-r1": (
        "respectful_difference_preserves_curiosity",
        "personal_disclosure_invites_matched_vulnerability",
        "explicit_affection_is_returned_concretely",
        "premature_relationship_definition_slows_closeness",
        "repeated_pressure_hardens_boundary",
        "accountable_apology_allows_limited_repair",
        "growing_closeness_triggers_protective_distance",
    ),
}
EXPECTED_MODIFIER_REFS = {
    "han-seoyun-first-meeting-r1": (
        "personal_disclosure_invites_matched_vulnerability",
        "considerate_invitation_invites_practical_reciprocity",
    ),
    "han-seoyun-first-date-r1": (
        "explicit_affection_is_returned_concretely",
        "growing_closeness_triggers_protective_distance",
    ),
    "han-seoyun-some-date-r1": (
        "personal_disclosure_invites_matched_vulnerability",
        "explicit_affection_is_returned_concretely",
    ),
}


def _persona() -> PersonaSpecV5:
    persona = LocalPersonaRegistry(PERSONA_DIRECTORY).resolve("han-seoyun-musical-r5")
    assert isinstance(persona, PersonaSpecV5)
    return persona


def _payload(revision: str = "han-seoyun-first-meeting-r1") -> dict[str, object]:
    return json.loads((PROFILE_DIRECTORY / f"{revision}.json").read_text())


def _resolve_payload(
    tmp_path: Path,
    payload: dict[str, object],
    revision: str = "han-seoyun-first-meeting-r1",
) -> ChapterRelationshipProfileSpec:
    (tmp_path / f"{revision}.json").write_text(json.dumps(payload, ensure_ascii=False))
    return LocalRelationshipProfileRegistry(tmp_path).resolve(revision)


@pytest.mark.parametrize(
    ("revision", "contract_factory", "stage", "digest"), PROFILE_CASES
)
def test_loads_profile_with_revision_digest_and_cross_asset_pins(
    revision: str,
    contract_factory,
    stage: Stage,
    digest: str,
) -> None:
    profile = LocalRelationshipProfileRegistry(PROFILE_DIRECTORY).resolve(revision)
    chapter_id = {
        first_meeting_contract: "FIRST_MEETING_CAFE",
        first_date_contract: "FIRST_DATE_MUSICAL",
        some_date_contract: "SOME_DATE_YAJANG",
    }[contract_factory]
    contract = contract_factory(assets=load_chapter_assets(chapter_id))

    profile.validate_for(persona=_persona(), contract=contract)

    assert profile.schema_version == "chapter-relationship-profile-v2"
    assert profile.revision == revision
    assert profile.persona_id == "han-seoyun-musical"
    assert profile.chapter_key == contract.chapter_key
    assert profile.applies_to_stage is stage
    assert profile.speech_level is SpeechLevel.POLITE_KOREAN
    assert profile.addressee_stance == "상대에게 존댓말을 유지한다."
    assert profile.source_digest == digest


def test_rejects_v1_schema_version(tmp_path: Path) -> None:
    payload = _payload()
    payload["schemaVersion"] = "chapter-relationship-profile-v1"

    with pytest.raises(ValueError, match="unsupported relationship profile schema"):
        _resolve_payload(tmp_path, payload)


def test_rejects_missing_or_empty_addressee_stance(tmp_path: Path) -> None:
    missing = _payload()
    del missing["addresseeStance"]
    with pytest.raises(ValueError, match="fields differ"):
        _resolve_payload(tmp_path, missing)

    empty = _payload()
    empty["addresseeStance"] = "  "
    with pytest.raises(ValueError, match="addresseeStance"):
        _resolve_payload(tmp_path, empty)


def test_enabled_loop_refs_are_ordered_unique_and_fixed_without_beat_fields() -> None:
    registry = LocalRelationshipProfileRegistry(PROFILE_DIRECTORY)
    for revision, expected_refs in EXPECTED_ENABLED_LOOPS.items():
        profile = registry.resolve(revision)
        assert profile.enabled_loop_refs == expected_refs
        assert tuple(
            modifier.loop_ref for modifier in profile.loop_modifiers
        ) == EXPECTED_MODIFIER_REFS[revision]
        assert not hasattr(profile, "beat")
        assert not hasattr(profile, "beats")
        assert not hasattr(profile, "speech_level_by_stage")
        assert all("존댓말" not in item for item in profile.expression_delta)
        with pytest.raises(FrozenInstanceError):
            profile.revision = "mutated"  # type: ignore[misc]


def test_profiles_do_not_embed_runtime_authority_or_legacy_relationship_facts() -> None:
    for revision in EXPECTED_ENABLED_LOOPS:
        profile = LocalRelationshipProfileRegistry(PROFILE_DIRECTORY).resolve(revision)
        wire = repr(profile)
        for forbidden in (
            "엔진",
            "engine",
            "terminal",
            "final act",
            "다음 챕터",
            "relationship_canon",
        ):
            assert forbidden not in wire


def test_rejects_duplicate_enabled_loop_refs(tmp_path: Path) -> None:
    payload = _payload()
    refs = payload["enabledLoopRefs"]
    assert isinstance(refs, list)
    refs.append(refs[0])

    with pytest.raises(ValueError, match="enabledLoopRefs.*duplicates"):
        _resolve_payload(tmp_path, payload)


def test_rejects_unknown_persona_loop_ref(tmp_path: Path) -> None:
    payload = _payload()
    refs = payload["enabledLoopRefs"]
    assert isinstance(refs, list)
    refs[0] = "missing-persona-loop"
    profile = _resolve_payload(tmp_path, payload)

    with pytest.raises(ValueError, match="unknown persona loops"):
        profile.validate_for(persona=_persona(), contract=first_meeting_contract())


def test_rejects_modifier_for_disabled_loop(tmp_path: Path) -> None:
    payload = _payload()
    modifiers = payload["loopModifiers"]
    assert isinstance(modifiers, list)
    modifier = modifiers[0]
    assert isinstance(modifier, dict)
    modifier["loopRef"] = "explicit_affection_is_returned_concretely"

    with pytest.raises(ValueError, match="disabled loops"):
        _resolve_payload(tmp_path, payload)


def test_rejects_duplicate_modifier_refs(tmp_path: Path) -> None:
    payload = _payload()
    modifiers = payload["loopModifiers"]
    assert isinstance(modifiers, list)
    modifiers.append(copy.deepcopy(modifiers[0]))

    with pytest.raises(ValueError, match="duplicate loopRef"):
        _resolve_payload(tmp_path, payload)


def test_rejects_empty_modifier_adjustments(tmp_path: Path) -> None:
    payload = _payload()
    modifiers = payload["loopModifiers"]
    assert isinstance(modifiers, list)
    modifier = modifiers[0]
    assert isinstance(modifier, dict)
    modifier["adjustments"] = []

    with pytest.raises(ValueError, match="adjustments"):
        _resolve_payload(tmp_path, payload)


def test_rejects_unknown_modifier_field(tmp_path: Path) -> None:
    payload = _payload()
    modifiers = payload["loopModifiers"]
    assert isinstance(modifiers, list)
    modifier = modifiers[0]
    assert isinstance(modifier, dict)
    modifier["beat"] = "not owned here"

    with pytest.raises(ValueError, match="fields differ"):
        _resolve_payload(tmp_path, payload)


@pytest.mark.parametrize("field", ("personality", "relationshipHistory", "beat"))
def test_rejects_profile_fields_that_copy_persona_history_or_beat(
    tmp_path: Path, field: str
) -> None:
    payload = _payload()
    payload[field] = "not owned by a relationship profile"

    with pytest.raises(ValueError, match="fields differ"):
        _resolve_payload(tmp_path, payload)


@pytest.mark.parametrize(
    ("profile_change", "contract_factory", "message"),
    (
        ({"persona_id": "different-persona"}, first_meeting_contract, "personaId"),
        ({"chapter_key": "FIRST_DATE_MUSICAL"}, first_meeting_contract, "chapterId"),
        ({"applies_to_stage": Stage.FLIRTING}, first_meeting_contract, "stage"),
    ),
)
def test_rejects_persona_chapter_and_stage_mismatches(
    profile_change: dict[str, object], contract_factory, message: str
) -> None:
    profile = LocalRelationshipProfileRegistry(PROFILE_DIRECTORY).resolve(
        "han-seoyun-first-meeting-r1"
    )

    with pytest.raises(ValueError, match=message):
        replace(profile, **profile_change).validate_for(
            persona=_persona(),
            contract=contract_factory(assets=load_chapter_assets("FIRST_MEETING_CAFE")),
        )


def test_rejects_revision_filename_mismatch(tmp_path: Path) -> None:
    payload = _payload()
    payload["revision"] = "han-seoyun-first-meeting-r2"

    with pytest.raises(ValueError, match="file name and revision differ"):
        _resolve_payload(tmp_path, payload)


def test_rejects_mutation_after_profile_digest_is_pinned(tmp_path: Path) -> None:
    payload = _payload()
    path = tmp_path / "han-seoyun-first-meeting-r1.json"
    path.write_text(json.dumps(payload, ensure_ascii=False))
    registry = LocalRelationshipProfileRegistry(tmp_path)
    registry.resolve("han-seoyun-first-meeting-r1")

    changed = copy.deepcopy(payload)
    changed["disclosureCeiling"] = "changed after pin"
    path.write_text(json.dumps(changed, ensure_ascii=False))

    with pytest.raises(ImmutableAssetChanged, match="han-seoyun-first-meeting-r1"):
        registry.resolve("han-seoyun-first-meeting-r1")
