from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from relationship_quest_chat.adapters.content.local_registries import LocalPersonaRegistry
from relationship_quest_chat.domain.prompting.models import PersonaSpec
from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV5
from relationship_quest_chat.domain.prompting.registry import ImmutableAssetChanged
from tests.support.paths import REPO_ROOT

PROJECT_ROOT = REPO_ROOT
PERSONA_DIRECTORY = PROJECT_ROOT / "data" / "personas"
R5_REVISION = "han-seoyun-musical-r5"
R5_PATH = PERSONA_DIRECTORY / f"{R5_REVISION}.json"
R5_SOURCE_DIGEST = "09c6a3dcadb7d333efa89fed63298788c52c32ed259259eb2a29d203eaf4e386"

EXPECTED_LOOP_IDS = (
    "specific_interest_opens_selective_sharing",
    "respectful_difference_preserves_curiosity",
    "considerate_invitation_invites_practical_reciprocity",
    "personal_disclosure_invites_matched_vulnerability",
    "explicit_affection_is_returned_concretely",
    "premature_relationship_definition_slows_closeness",
    "repeated_pressure_hardens_boundary",
    "accountable_apology_allows_limited_repair",
    "growing_closeness_triggers_protective_distance",
)


def _r5_payload() -> dict[str, object]:
    return json.loads(R5_PATH.read_text())


def _resolve_payload(tmp_path: Path, payload: dict[str, object]) -> PersonaSpecV5:
    path = tmp_path / f"{R5_REVISION}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False))
    persona = LocalPersonaRegistry(tmp_path).resolve(R5_REVISION)
    assert isinstance(persona, PersonaSpecV5)
    return persona


def test_loads_han_seoyun_r5_with_schema_filename_and_digest_pins() -> None:
    persona = LocalPersonaRegistry(PERSONA_DIRECTORY).resolve(R5_REVISION)

    assert isinstance(persona, PersonaSpecV5)
    assert persona.schema_version == "character-persona-v5"
    assert persona.persona_id == "han-seoyun-musical"
    assert persona.revision == R5_REVISION
    assert persona.display_name == "한서윤"
    assert persona.source_digest == R5_SOURCE_DIGEST
    assert hashlib.sha256(R5_PATH.read_bytes()).hexdigest() == R5_SOURCE_DIGEST
    assert tuple(loop.id for loop in persona.relationship_behavior.loops) == EXPECTED_LOOP_IDS


def test_schema_discriminator_preserves_legacy_persona_result() -> None:
    persona = LocalPersonaRegistry(PERSONA_DIRECTORY).resolve("han-seoyun-musical-r4")

    assert type(persona) is PersonaSpec
    assert persona.revision == "han-seoyun-musical-r4"
    assert persona.source_digest == (
        "a801be4a9509e3703b578b35752f6dcaa72259b65cfd42ac8cbe5432eb86b9b5"
    )


def test_r5_models_are_frozen() -> None:
    persona = LocalPersonaRegistry(PERSONA_DIRECTORY).resolve(R5_REVISION)
    assert isinstance(persona, PersonaSpecV5)

    with pytest.raises(FrozenInstanceError):
        persona.display_name = "다른 이름"  # type: ignore[misc]


@pytest.mark.parametrize(
    ("section", "item_key"),
    (
        ("corePsyche", "needs"),
        ("corePsyche", "fears"),
        ("expression", "patterns"),
        ("relationshipBehavior", "loops"),
    ),
)
def test_rejects_empty_referenceable_item_id(
    tmp_path: Path,
    section: str,
    item_key: str,
) -> None:
    payload = _r5_payload()
    section_payload = payload[section]
    assert isinstance(section_payload, dict)
    items = section_payload[item_key]
    assert isinstance(items, list)
    item = items[0]
    assert isinstance(item, dict)
    item["id"] = "  "

    with pytest.raises(ValueError, match="must be a non-empty string"):
        _resolve_payload(tmp_path, payload)


@pytest.mark.parametrize(
    ("section", "field"),
    (
        ("root", "unexpectedRootField"),
        ("identity", "personalitySummary"),
        ("canon", "preferences"),
        ("corePsyche", "catchphrase"),
        ("relationshipBehavior", "loopFunction"),
        ("expression", "decisionRule"),
        ("lifeMaterial", "relationshipScore"),
    ),
)
def test_rejects_unknown_root_and_section_fields(
    tmp_path: Path,
    section: str,
    field: str,
) -> None:
    payload = _r5_payload()
    target = payload if section == "root" else payload[section]
    assert isinstance(target, dict)
    target[field] = "not allowed"

    with pytest.raises(ValueError, match="fields differ"):
        _resolve_payload(tmp_path, payload)


@pytest.mark.parametrize(
    ("section", "item_key", "field"),
    (
        ("corePsyche", "needs", "weight"),
        ("corePsyche", "fears", "stage"),
        ("expression", "patterns", "trigger"),
        ("relationshipBehavior", "loops", "loopFunction"),
    ),
)
def test_rejects_unknown_nested_item_fields(
    tmp_path: Path,
    section: str,
    item_key: str,
    field: str,
) -> None:
    payload = _r5_payload()
    section_payload = payload[section]
    assert isinstance(section_payload, dict)
    items = section_payload[item_key]
    assert isinstance(items, list)
    item = items[0]
    assert isinstance(item, dict)
    item[field] = "not allowed"

    with pytest.raises(ValueError, match="fields differ"):
        _resolve_payload(tmp_path, payload)


def test_rejects_duplicate_ids_across_referenceable_sections(tmp_path: Path) -> None:
    payload = _r5_payload()
    psyche = payload["corePsyche"]
    expression = payload["expression"]
    assert isinstance(psyche, dict)
    assert isinstance(expression, dict)
    needs = psyche["needs"]
    patterns = expression["patterns"]
    assert isinstance(needs, list)
    assert isinstance(patterns, list)
    need = needs[0]
    pattern = patterns[0]
    assert isinstance(need, dict)
    assert isinstance(pattern, dict)
    pattern["id"] = need["id"]

    with pytest.raises(ValueError, match="duplicate persona item id"):
        _resolve_payload(tmp_path, payload)


@pytest.mark.parametrize(
    ("ref_field", "expected_kind"),
    (
        ("activatedNeedRefs", "need"),
        ("activatedFearRefs", "fear"),
        ("expressionRefs", "expression"),
    ),
)
def test_rejects_dangling_behavior_loop_references(
    tmp_path: Path,
    ref_field: str,
    expected_kind: str,
) -> None:
    payload = _r5_payload()
    behavior = payload["relationshipBehavior"]
    assert isinstance(behavior, dict)
    loops = behavior["loops"]
    assert isinstance(loops, list)
    loop = loops[0]
    assert isinstance(loop, dict)
    loop[ref_field] = ["missing-reference"]

    with pytest.raises(ValueError, match=rf"unknown {expected_kind} reference"):
        _resolve_payload(tmp_path, payload)


@pytest.mark.parametrize(
    "field",
    (
        "trigger",
        "appraisal",
        "approachImpulse",
        "defenseImpulse",
        "defaultChoice",
        "shortTermGain",
        "longTermCost",
        "flipConditions",
        "repair",
        "forbiddenShortcut",
    ),
)
def test_rejects_empty_behavior_loop_text(tmp_path: Path, field: str) -> None:
    payload = _r5_payload()
    behavior = payload["relationshipBehavior"]
    assert isinstance(behavior, dict)
    loops = behavior["loops"]
    assert isinstance(loops, list)
    loop = loops[0]
    assert isinstance(loop, dict)
    loop[field] = "  "

    with pytest.raises(ValueError, match="behavior loop text must not be empty"):
        _resolve_payload(tmp_path, payload)


def test_rejects_mismatched_schema_version(tmp_path: Path) -> None:
    payload = _r5_payload()
    payload["schemaVersion"] = "character-persona-v99"

    with pytest.raises(ValueError, match="unsupported persona schema"):
        _resolve_payload(tmp_path, payload)


def test_rejects_v5_body_labelled_v6(tmp_path: Path) -> None:
    payload = _r5_payload()
    payload["schemaVersion"] = "character-persona-v6"

    with pytest.raises(ValueError, match="asset fields differ"):
        _resolve_payload(tmp_path, payload)


def test_rejects_mismatched_revision_and_filename(tmp_path: Path) -> None:
    payload = _r5_payload()
    payload["revision"] = "han-seoyun-musical-r5-other"

    with pytest.raises(ValueError, match="file name and revision differ"):
        _resolve_payload(tmp_path, payload)


def test_rejects_r5_mutation_after_registry_pins_digest(tmp_path: Path) -> None:
    payload = _r5_payload()
    path = tmp_path / f"{R5_REVISION}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False))
    registry = LocalPersonaRegistry(tmp_path)
    registry.resolve(R5_REVISION)

    changed = copy.deepcopy(payload)
    identity = changed["identity"]
    assert isinstance(identity, dict)
    identity["homeBase"] = "서울 연남동"
    path.write_text(json.dumps(changed, ensure_ascii=False))

    with pytest.raises(ImmutableAssetChanged, match=R5_REVISION):
        registry.resolve(R5_REVISION)
