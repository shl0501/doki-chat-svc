#!/usr/bin/env python3
"""Validate the exact R5 women-100 candidate bundle.

The canonical carryover registries own wire decoding.  This script adds bundle
counts, runtime-contract validation, age/modernity, cross-person uniqueness and
authoring-quality checks without changing application/runtime code.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Final

EXPECTED_PERSONAS: Final = 100
EXPECTED_PROFILES: Final = 300
MIN_AGE: Final = 20
MAX_AGE: Final = 35

RUNTIME_CHAPTERS: Final = {
    "FIRST_MEETING_CAFE": "STRANGER",
    "FIRST_DATE_MUSICAL": "ACQUAINTANCE",
    "SOME_DATE_YAJANG": "FLIRTING",
}
FANTASY_TERMS: Final = (
    "초능력",
    "마법",
    "던전",
    "헌터",
    "각성자",
    "상태창",
    "길드",
    "차원 게이트",
)
PLACEHOLDER_TERMS: Final = ("[교체 필수]", "replace_", "authoring-template")
AUTHORING_META_TERMS: Final = (
    "현재 압력이 생긴다",
    "고유 안전선은 다음과 같다",
    "압력 아래 장부를 만들려는 습관",
    "다음 상황에서 압력을 느낀다",
    "즉각적인 해석은 이렇다",
    "실제로 택하는 행동은 다음과 같다",
    "다음과 같은 현재 경계를 들으면",
    "수습 행동은 구체적이다",
    "지켜야 할 바깥 경계는 분명하다",
    "희생 장부를 만들려는 습관",
    "placeholder",
    "bounded default",
    "primary default",
    "primary failure",
    "hard limit",
    "opt-in",
    "`yes`",
    "`no`",
    "repair 완료",
    "repair 조건",
    "실패 행동",
)
UNFINISHED_ID_PATTERN: Final = re.compile(
    r"(?:placeholder|authoring[-_]?template|replace[_-]|(?:^|[-_])(?:todo|tbd)(?:$|[-_]))",
    re.IGNORECASE,
)
MALFORMED_PROSE_TERMS: Final = (
    "것이다라는",
    "점이다이다",
    "것는",
    "부담한다 이후",
)
MANIFEST_SCHEMA_VERSION: Final = "persona-portfolio-manifest-v1"
PORTFOLIO_ID: Final = "modern-women-100-v1"
HARM_CATEGORY_IDS: Final = frozenset(
    {
        "choice_consent",
        "emotion_meaning",
        "time_contact",
        "disclosure_social_role",
        "body_space_rhythm",
        "repair_closure",
    }
)
PRESENTATION_IDS: Final = frozenset(
    {
        "OUTER_STRONG_INNER_SOFT",
        "OUTER_SOFT_INNER_STRONG",
        "OUTER_SOFT_INNER_SOFT",
        "OUTER_STRONG_INNER_STRONG",
    }
)
SURFACE_ARCHETYPE_IDS: Final = frozenset(
    {
        "adult_social_dominance",
        "attention_option_manipulation",
        "rude_contempt",
        "cold_warm_alternation",
        "menhera_coded",
    }
)
THEORY_LENS_IDS: Final = frozenset(
    {
        "CAPS",
        "SDT",
        "IPC",
        "Mentalization",
        "IER",
        "Attachment",
        "RejectionSensitivity",
        "DemandWithdraw",
        "CPM",
        "Proxemics",
        "RuptureRepair",
        "Reactance",
        "ConsentEthics",
    }
)
NEW_CATEGORY_COUNTS: Final = {
    "choice_consent": 12,
    "emotion_meaning": 11,
    "time_contact": 12,
    "disclosure_social_role": 13,
    "body_space_rhythm": 11,
    "repair_closure": 11,
}
NEW_PRESENTATION_COUNTS: Final = {
    "OUTER_STRONG_INNER_SOFT": 18,
    "OUTER_SOFT_INNER_STRONG": 18,
    "OUTER_SOFT_INNER_SOFT": 17,
    "OUTER_STRONG_INNER_STRONG": 17,
}
ROOT_MANIFEST_FIELDS: Final = frozenset(
    {
        "schemaVersion",
        "portfolioId",
        "revision",
        "expectedCounts",
        "canonicalPins",
        "sourceCohorts",
        "harmCategoryDefinitions",
        "surfaceArchetypeDefinitions",
        "outerInnerPresentationDefinitions",
        "theoryLensDefinitions",
        "assignments",
    }
)
EXPECTED_COUNT_FIELDS: Final = frozenset(
    {"personas", "profilesPerPersona", "profiles"}
)
CANONICAL_PIN_FIELDS: Final = frozenset(
    {
        "carryoverGitCommit",
        "canonicalCodeSha256",
        "personaSchemaVersion",
        "relationshipProfileSchemaVersion",
    }
)
SOURCE_COHORT_FIELDS: Final = frozenset(
    {"id", "expectedAssignments", "profileSourceKind"}
)
DEFINITION_FIELDS: Final = frozenset({"id", "label"})
ARCHETYPE_DEFINITION_FIELDS: Final = frozenset({"id", "label", "nonDiagnostic"})
THEORY_DEFINITION_FIELDS: Final = frozenset({"id", "nonDiagnosticUse"})
ASSIGNMENT_FIELDS: Final = frozenset(
    {
        "rosterNo",
        "personaId",
        "personaRevision",
        "genderIdentity",
        "sourceCohortId",
        "sourcePersonaRevision",
        "profiles",
        "harmCategoryId",
        "surfaceArchetypes",
        "outerInnerPresentation",
        "toxicCoded",
        "toxicityMode",
        "attractionEngine",
        "safetyBoundary",
        "primaryLoopId",
        "theoryLenses",
    }
)
ASSIGNMENT_PROFILE_FIELDS: Final = frozenset(
    {"chapterId", "revision", "sourceChapterId", "sourceRevision"}
)
TOXICITY_FIELDS: Final = frozenset(
    {"observableChoice", "actedOnRight", "shortTermGain", "victimCost"}
)
ATTRACTION_FIELDS: Final = frozenset(
    {"independentAttractor", "harmRemovalTest"}
)
SAFETY_FIELDS: Final = frozenset(
    {"boundedDefault", "forbiddenEscalations", "returnedRight", "paidCost"}
)
ID_FIELDS: Final = frozenset(
    {
        "schemaVersion",
        "personaId",
        "profileId",
        "revision",
        "chapterId",
        "appliesToStage",
        "speechLevel",
        "id",
        "activatedNeedRefs",
        "activatedFearRefs",
        "expressionRefs",
        "enabledLoopRefs",
        "loopRef",
        "qualityScenarioIds",
    }
)
THEORY_MAPPING_ROOT_FIELDS: Final = frozenset(
    {
        "schemaVersion",
        "portfolioId",
        "nonDiagnostic",
        "empiricallyValidatedForCandidates",
        "readingOrder",
        "consentEthicsRole",
        "confidenceMeaning",
        "constructDefinitions",
        "mappings",
    }
)
THEORY_CONSTRUCT_FIELDS: Final = frozenset(
    {"id", "lensId", "label", "definition"}
)
THEORY_MAPPING_FIELDS: Final = frozenset(
    {
        "mappingId",
        "personaId",
        "capsPrimaryLoopId",
        "capsCausalSummary",
        "lensId",
        "constructId",
        "mappingRole",
        "confidence",
        "evidenceGrade",
        "harmCategoryId",
        "harmCategoryLabel",
        "evidenceLoopId",
        "evidenceFields",
        "evidenceParaphrase",
        "counterHypothesis",
        "caveat",
    }
)
THEORY_EVIDENCE_FIELDS: Final = frozenset(
    {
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
    }
)


class DuplicateKeyError(ValueError):
    pass


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise DuplicateKeyError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _read_json(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(), object_pairs_hook=_unique_object)
    if not isinstance(payload, dict):
        raise ValueError("JSON root must be an object")
    return payload


def _canonical_root(cli_value: Path | None) -> Path:
    if cli_value is not None:
        return cli_value.resolve()
    configured = os.environ.get("PERSONA_R5_CANONICAL_ROOT")
    if configured:
        return Path(configured).resolve()
    return (
        Path.home() / ".codex" / "worktrees" / "persona-r5-carryover"
    ).resolve()


def _load_canonical(
    canonical_root: Path,
) -> tuple[type[Any], type[Any], dict[str, Any]]:
    source = canonical_root / "src"
    if not source.is_dir():
        raise RuntimeError(f"canonical source directory not found: {source}")
    sys.path.insert(0, str(source))
    from relationship_quest_chat.adapters.content.chapter_files import (  # noqa: PLC0415
        load_chapter_assets,
    )
    from relationship_quest_chat.domain.chapter.contract import (  # noqa: PLC0415
        first_date_contract,
        first_meeting_contract,
        some_date_contract,
    )
    from relationship_quest_chat.domain.prompting.registry import (  # noqa: PLC0415
        LocalPersonaRegistry,
    )
    from relationship_quest_chat.domain.prompting.relationship_profiles import (  # noqa: PLC0415
        LocalRelationshipProfileRegistry,
    )

    contracts = {
        contract.chapter_id: contract
        for contract in (
            first_meeting_contract(),
            first_date_contract(assets=load_chapter_assets("FIRST_DATE_MUSICAL")),
            some_date_contract(assets=load_chapter_assets("SOME_DATE_YAJANG")),
        )
    }
    for chapter_id, stage_name in RUNTIME_CHAPTERS.items():
        contract = contracts.get(chapter_id)
        if contract is None or contract.entry_stage.value != stage_name:
            raise RuntimeError(
                f"canonical runtime contract mismatch for {chapter_id}: {contract!r}"
            )
    return LocalPersonaRegistry, LocalRelationshipProfileRegistry, contracts


def _walk_strings(value: Any, *, field: str = "") -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    if isinstance(value, dict):
        for key, child in value.items():
            found.extend(_walk_strings(child, field=key))
    elif isinstance(value, list):
        for child in value:
            found.extend(_walk_strings(child, field=field))
    elif isinstance(value, str):
        found.append((field, value))
    return found


def _nonempty_list(payload: dict[str, Any], key: str, path: Path, errors: list[str]) -> None:
    value = payload.get(key)
    if not isinstance(value, list) or not value:
        errors.append(f"{path}: quality minimum requires non-empty {key}")


def _check_persona_quality(
    path: Path, payload: dict[str, Any], errors: list[str]
) -> None:
    identity = payload.get("identity", {})
    if isinstance(identity, dict):
        age = identity.get("age")
        if type(age) is not int or not MIN_AGE <= age <= MAX_AGE:
            errors.append(
                f"{path}: age must be an integer in {MIN_AGE}..{MAX_AGE}, got {age!r}"
            )

    canon = payload.get("canon", {})
    if isinstance(canon, dict):
        for key in ("facts", "timeline", "competencies", "limitations"):
            _nonempty_list(canon, key, path, errors)

    psyche = payload.get("corePsyche", {})
    if isinstance(psyche, dict):
        for key in (
            "needs",
            "fears",
            "selfStories",
            "values",
            "blindSpots",
            "nonNegotiables",
        ):
            _nonempty_list(psyche, key, path, errors)

    behavior = payload.get("relationshipBehavior", {})
    loops = behavior.get("loops", []) if isinstance(behavior, dict) else []
    if not isinstance(loops, list) or len(loops) < 5:
        errors.append(f"{path}: quality minimum requires at least 5 behavior loops")
    else:
        for index, loop in enumerate(loops):
            if not isinstance(loop, dict):
                continue
            for ref_key in (
                "activatedNeedRefs",
                "activatedFearRefs",
                "expressionRefs",
            ):
                refs = loop.get(ref_key)
                if not isinstance(refs, list) or not refs:
                    errors.append(
                        f"{path}: relationshipBehavior.loops[{index}].{ref_key} "
                        "must be non-empty for this portfolio"
                    )

    expression = payload.get("expression", {})
    if isinstance(expression, dict):
        for key in ("voice", "patterns"):
            _nonempty_list(expression, key, path, errors)

    life = payload.get("lifeMaterial", {})
    if isinstance(life, dict):
        for key in (
            "routines",
            "responsibilities",
            "socialTies",
            "interests",
            "conversationMaterial",
        ):
            _nonempty_list(life, key, path, errors)
    _nonempty_list(payload, "qualityScenarioIds", path, errors)


def _check_terms(
    path: Path, payload: dict[str, Any], errors: list[str]
) -> None:
    for field, value in _walk_strings(payload):
        if field in ID_FIELDS:
            continue
        for term in FANTASY_TERMS:
            if term in value:
                errors.append(f"{path}: fantasy term {term!r} appears in prose")
        for term in PLACEHOLDER_TERMS:
            if term in value:
                errors.append(f"{path}: placeholder marker {term!r} remains")
        for term in AUTHORING_META_TERMS:
            if term in value:
                errors.append(
                    f"{path}: authoring meta-language {term!r} remains in prose"
                )
        for term in MALFORMED_PROSE_TERMS:
            if term in value:
                errors.append(
                    f"{path}: malformed Korean phrase {term!r} remains in prose"
                )


def _check_identifier_markers(
    path: Path, payload: dict[str, Any], errors: list[str]
) -> None:
    """Reject unfinished authoring markers even when they only survive in wire IDs."""

    for field, value in _walk_strings(payload):
        if field not in ID_FIELDS:
            continue
        if UNFINISHED_ID_PATTERN.search(value):
            errors.append(
                f"{path}: unfinished marker remains in identifier field "
                f"{field!r}: {value!r}"
            )


def _check_display_name_particles(
    path: Path,
    payload: dict[str, Any],
    *,
    display_name: str,
    errors: list[str],
) -> None:
    """Catch the most visible name-particle errors from generated Korean prose."""

    final = display_name[-1]
    if not ("가" <= final <= "힣"):
        return
    has_batchim = (ord(final) - 0xAC00) % 28 != 0
    wrong_particles = ("는", "가", "를") if has_batchim else ("은", "이", "을")
    occurrences: dict[str, set[str]] = defaultdict(set)
    for field, value in _walk_strings(payload):
        if field in ID_FIELDS:
            continue
        for particle in wrong_particles:
            malformed = f"{display_name}{particle}"
            if malformed in value:
                occurrences[malformed].add(field)
    for malformed, fields in sorted(occurrences.items()):
        preview = sorted(fields)[:5]
        suffix = "..." if len(fields) > len(preview) else ""
        errors.append(
            f"{path}: Korean name-particle mismatch {malformed!r} "
            f"in fields {preview}{suffix}"
        )


def _long_prose(
    payload: dict[str, Any], *, persona_id: str
) -> list[tuple[str, str]]:
    result: list[tuple[str, str]] = []
    for field, value in _walk_strings(payload):
        if field in ID_FIELDS:
            continue
        normalized = re.sub(r"\s+", " ", value).strip()
        if len(normalized) >= 30:
            result.append((persona_id, normalized))
    return result


def _exact_fields(
    value: Any, expected: frozenset[str], label: str, errors: list[str]
) -> bool:
    if not isinstance(value, dict):
        errors.append(f"{label}: expected object")
        return False
    actual = frozenset(value)
    if actual != expected:
        errors.append(
            f"{label}: fields differ; missing={sorted(expected - actual)}, "
            f"unknown={sorted(actual - expected)}"
        )
        return False
    return True


def _required_text(value: Any, label: str, errors: list[str]) -> str | None:
    if not isinstance(value, str) or not value.strip():
        errors.append(f"{label}: expected nonblank string")
        return None
    return value


def _string_list(
    value: Any, label: str, errors: list[str], *, nonempty: bool = True
) -> list[str]:
    if not isinstance(value, list) or (nonempty and not value):
        errors.append(f"{label}: expected {'non-empty ' if nonempty else ''}string array")
        return []
    if any(not isinstance(item, str) or not item.strip() for item in value):
        errors.append(f"{label}: every item must be a nonblank string")
        return []
    if len(value) != len(set(value)):
        errors.append(f"{label}: duplicate values are not allowed")
    return value


def _canonical_code_digest(canonical_root: Path) -> str:
    relative_paths = (
        "src/relationship_quest_chat/domain/prompting/registry.py",
        "src/relationship_quest_chat/domain/prompting/modular_models.py",
        "src/relationship_quest_chat/domain/prompting/relationship_profiles.py",
        "src/relationship_quest_chat/domain/chapter/contract.py",
    )
    digest = hashlib.sha256()
    for relative in relative_paths:
        path = canonical_root / relative
        digest.update(relative.encode())
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def _canonical_git_commit(canonical_root: Path) -> str:
    completed = subprocess.run(
        ["git", "-C", str(canonical_root), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout.strip()


def _validate_structured_text(
    value: Any,
    expected: frozenset[str],
    label: str,
    errors: list[str],
    *,
    list_field: str | None = None,
) -> None:
    if not _exact_fields(value, expected, label, errors):
        return
    for key in expected:
        if key == list_field:
            _string_list(value[key], f"{label}.{key}", errors)
        else:
            _required_text(value[key], f"{label}.{key}", errors)


def _validate_manifest(
    *,
    root: Path,
    canonical_root: Path,
    persona_models: dict[str, Any],
    profile_models: dict[str, Any],
    errors: list[str],
) -> None:
    path = root / "portfolio-manifest.json"
    if not path.is_file():
        errors.append(f"required portfolio manifest is missing: {path}")
        return
    try:
        manifest = _read_json(path)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"{path}: {exc}")
        return
    if not _exact_fields(manifest, ROOT_MANIFEST_FIELDS, str(path), errors):
        return
    _check_terms(path, manifest, errors)
    if manifest["schemaVersion"] != MANIFEST_SCHEMA_VERSION:
        errors.append(f"{path}: unsupported manifest schemaVersion")
    if manifest["portfolioId"] != PORTFOLIO_ID:
        errors.append(f"{path}: portfolioId must be {PORTFOLIO_ID!r}")
    revision = _required_text(manifest["revision"], f"{path}.revision", errors)
    if revision != "modern-women-100-v1-r1":
        errors.append(f"{path}: revision must be 'modern-women-100-v1-r1'")

    counts = manifest["expectedCounts"]
    if _exact_fields(counts, EXPECTED_COUNT_FIELDS, f"{path}.expectedCounts", errors):
        expected_counts = {
            "personas": EXPECTED_PERSONAS,
            "profilesPerPersona": 3,
            "profiles": EXPECTED_PROFILES,
        }
        if counts != expected_counts:
            errors.append(
                f"{path}.expectedCounts: expected {expected_counts}, got {counts}"
            )

    pins = manifest["canonicalPins"]
    if _exact_fields(pins, CANONICAL_PIN_FIELDS, f"{path}.canonicalPins", errors):
        try:
            actual_commit = _canonical_git_commit(canonical_root)
            actual_digest = _canonical_code_digest(canonical_root)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{path}.canonicalPins: cannot compute canonical pins: {exc}")
        else:
            if pins["carryoverGitCommit"] != actual_commit:
                errors.append(
                    f"{path}.canonicalPins.carryoverGitCommit differs from canonical root"
                )
            if pins["canonicalCodeSha256"] != actual_digest:
                errors.append(
                    f"{path}.canonicalPins.canonicalCodeSha256 differs from canonical root"
                )
        if pins["personaSchemaVersion"] != "character-persona-v5":
            errors.append(f"{path}.canonicalPins: persona schema pin differs")
        if (
            pins["relationshipProfileSchemaVersion"]
            != "chapter-relationship-profile-v1"
        ):
            errors.append(f"{path}.canonicalPins: relationship schema pin differs")

    cohort_definitions = manifest["sourceCohorts"]
    cohort_ids: set[str] = set()
    cohort_expected: dict[str, int] = {}
    cohort_kinds: dict[str, str] = {}
    if not isinstance(cohort_definitions, list) or len(cohort_definitions) != 3:
        errors.append(f"{path}.sourceCohorts: expected exactly 3 definitions")
    else:
        for index, cohort in enumerate(cohort_definitions):
            label = f"{path}.sourceCohorts[{index}]"
            if not _exact_fields(cohort, SOURCE_COHORT_FIELDS, label, errors):
                continue
            cohort_id = _required_text(cohort["id"], f"{label}.id", errors)
            count = cohort["expectedAssignments"]
            kind = cohort["profileSourceKind"]
            if cohort_id is None:
                continue
            if cohort_id in cohort_ids:
                errors.append(f"{label}: duplicate cohort id {cohort_id!r}")
            cohort_ids.add(cohort_id)
            if type(count) is not int or count <= 0:
                errors.append(f"{label}.expectedAssignments: expected positive integer")
            else:
                cohort_expected[cohort_id] = count
            if kind not in {"AUTHORING_SLOT_EXPORT", "DIRECT_RUNTIME_ASSET"}:
                errors.append(f"{label}.profileSourceKind: unsupported value {kind!r}")
            else:
                cohort_kinds[cohort_id] = kind
        required_cohorts = {
            "modern-women-10-v1": 10,
            "modern-women-20-v1": 20,
            "modern-women-100-new-70": 70,
        }
        if cohort_expected != required_cohorts:
            errors.append(
                f"{path}.sourceCohorts: expected counts {required_cohorts}, "
                f"got {cohort_expected}"
            )
        required_kinds = {
            "modern-women-10-v1": "AUTHORING_SLOT_EXPORT",
            "modern-women-20-v1": "AUTHORING_SLOT_EXPORT",
            "modern-women-100-new-70": "DIRECT_RUNTIME_ASSET",
        }
        if cohort_kinds != required_kinds:
            errors.append(
                f"{path}.sourceCohorts: expected profile source kinds "
                f"{required_kinds}, got {cohort_kinds}"
            )

    def definition_ids(
        values: Any,
        field_name: str,
        expected_fields: frozenset[str],
    ) -> set[str]:
        result: set[str] = set()
        if not isinstance(values, list) or not values:
            errors.append(f"{path}.{field_name}: expected non-empty definition array")
            return result
        for index, definition in enumerate(values):
            label = f"{path}.{field_name}[{index}]"
            if not _exact_fields(definition, expected_fields, label, errors):
                continue
            identifier = _required_text(definition["id"], f"{label}.id", errors)
            for key in expected_fields - {"id", "nonDiagnostic"}:
                _required_text(definition[key], f"{label}.{key}", errors)
            if "nonDiagnostic" in expected_fields and definition["nonDiagnostic"] is not True:
                errors.append(f"{label}.nonDiagnostic must be true")
            if identifier is not None:
                if identifier in result:
                    errors.append(f"{label}: duplicate id {identifier!r}")
                result.add(identifier)
        return result

    harm_ids = definition_ids(
        manifest["harmCategoryDefinitions"],
        "harmCategoryDefinitions",
        DEFINITION_FIELDS,
    )
    if harm_ids != HARM_CATEGORY_IDS:
        errors.append(
            f"{path}.harmCategoryDefinitions: expected {sorted(HARM_CATEGORY_IDS)}"
        )
    archetype_ids = definition_ids(
        manifest["surfaceArchetypeDefinitions"],
        "surfaceArchetypeDefinitions",
        ARCHETYPE_DEFINITION_FIELDS,
    )
    if archetype_ids != SURFACE_ARCHETYPE_IDS:
        errors.append(
            f"{path}.surfaceArchetypeDefinitions: expected "
            f"{sorted(SURFACE_ARCHETYPE_IDS)}"
        )
    presentation_ids = definition_ids(
        manifest["outerInnerPresentationDefinitions"],
        "outerInnerPresentationDefinitions",
        DEFINITION_FIELDS,
    )
    if presentation_ids != PRESENTATION_IDS:
        errors.append(
            f"{path}.outerInnerPresentationDefinitions: expected "
            f"{sorted(PRESENTATION_IDS)}"
        )
    theory_ids = definition_ids(
        manifest["theoryLensDefinitions"],
        "theoryLensDefinitions",
        THEORY_DEFINITION_FIELDS,
    )
    if theory_ids != THEORY_LENS_IDS:
        errors.append(
            f"{path}.theoryLensDefinitions: expected "
            f"{sorted(THEORY_LENS_IDS)}"
        )

    assignments = manifest["assignments"]
    if not isinstance(assignments, list) or len(assignments) != EXPECTED_PERSONAS:
        errors.append(
            f"{path}.assignments: expected {EXPECTED_PERSONAS}, "
            f"got {len(assignments) if isinstance(assignments, list) else 'non-array'}"
        )
        return

    assignment_personas: list[str] = []
    roster_numbers: list[int] = []
    assignment_cohorts: Counter[str] = Counter()
    toxic_new_count = 0
    new_category_counts: Counter[str] = Counter()
    new_presentation_counts: Counter[str] = Counter()
    attraction_owners: dict[str, str] = {}
    harm_removal_owners: dict[str, str] = {}
    bounded_default_owners: dict[str, str] = {}
    for index, assignment in enumerate(assignments):
        label = f"{path}.assignments[{index}]"
        if not _exact_fields(assignment, ASSIGNMENT_FIELDS, label, errors):
            continue
        roster_no = assignment["rosterNo"]
        if type(roster_no) is not int:
            errors.append(f"{label}.rosterNo: expected integer")
        else:
            roster_numbers.append(roster_no)
        persona_id = _required_text(assignment["personaId"], f"{label}.personaId", errors)
        persona_revision = _required_text(
            assignment["personaRevision"], f"{label}.personaRevision", errors
        )
        source_persona_revision = _required_text(
            assignment["sourcePersonaRevision"],
            f"{label}.sourcePersonaRevision",
            errors,
        )
        cohort_id = _required_text(
            assignment["sourceCohortId"], f"{label}.sourceCohortId", errors
        )
        if assignment["genderIdentity"] != "WOMAN":
            errors.append(f"{label}.genderIdentity must be 'WOMAN'")
        if persona_id is None:
            continue
        assignment_personas.append(persona_id)
        persona = persona_models.get(persona_id)
        if persona is None:
            errors.append(f"{label}: unknown personaId {persona_id!r}")
            continue
        _check_display_name_particles(
            path,
            assignment,
            display_name=persona.display_name,
            errors=errors,
        )
        if persona_revision != persona.revision:
            errors.append(f"{label}: personaRevision differs from loaded persona")
        if cohort_id not in cohort_ids:
            errors.append(f"{label}: unknown sourceCohortId {cohort_id!r}")
        elif cohort_id is not None:
            assignment_cohorts[cohort_id] += 1
            if source_persona_revision is not None and persona_revision is not None:
                if cohort_id == "modern-women-100-new-70":
                    if source_persona_revision != persona_revision:
                        errors.append(
                            f"{label}: direct runtime persona must cite its own revision"
                        )
                else:
                    source_path = (
                        root.parent
                        / cohort_id
                        / "personas"
                        / f"{source_persona_revision}.json"
                    )
                    candidate_path = (
                        root / "personas" / f"{persona_revision}.json"
                    )
                    if not source_path.is_file():
                        errors.append(
                            f"{label}: source persona revision does not exist: "
                            f"{source_path}"
                        )
                    elif not candidate_path.is_file():
                        errors.append(
                            f"{label}: candidate persona revision does not exist: "
                            f"{candidate_path}"
                        )
                    else:
                        source_payload = _read_json(source_path)
                        if source_payload.get("personaId") != persona_id:
                            errors.append(
                                f"{label}: source persona belongs to another persona"
                            )
                        if (
                            persona_revision == source_persona_revision
                            and candidate_path.read_bytes() != source_path.read_bytes()
                        ):
                            errors.append(
                                f"{label}: source revision bytes changed without a new "
                                "candidate revision"
                            )

        profile_assignments = assignment["profiles"]
        assigned_profiles: list[Any] = []
        if not isinstance(profile_assignments, list) or len(profile_assignments) != 3:
            errors.append(f"{label}.profiles: expected exactly 3 entries")
        else:
            profile_chapters: list[str] = []
            for profile_index, profile_ref in enumerate(profile_assignments):
                profile_label = f"{label}.profiles[{profile_index}]"
                if not _exact_fields(
                    profile_ref,
                    ASSIGNMENT_PROFILE_FIELDS,
                    profile_label,
                    errors,
                ):
                    continue
                for key in ASSIGNMENT_PROFILE_FIELDS:
                    _required_text(profile_ref[key], f"{profile_label}.{key}", errors)
                profile_model = profile_models.get(profile_ref["revision"])
                if profile_model is None:
                    errors.append(
                        f"{profile_label}: unknown profile revision "
                        f"{profile_ref['revision']!r}"
                    )
                    continue
                assigned_profiles.append(profile_model)
                if profile_model.persona_id != persona_id:
                    errors.append(f"{profile_label}: profile belongs to another persona")
                if profile_model.chapter_id != profile_ref["chapterId"]:
                    errors.append(f"{profile_label}: chapterId differs from profile")
                profile_chapters.append(profile_ref["chapterId"])
                if cohort_kinds.get(cohort_id) == "DIRECT_RUNTIME_ASSET":
                    if profile_ref["sourceChapterId"] != profile_ref["chapterId"]:
                        errors.append(
                            f"{profile_label}: direct asset sourceChapterId must equal chapterId"
                        )
                    if profile_ref["sourceRevision"] != profile_ref["revision"]:
                        errors.append(
                            f"{profile_label}: direct asset sourceRevision must equal revision"
                        )
            if sorted(profile_chapters) != sorted(RUNTIME_CHAPTERS):
                errors.append(f"{label}.profiles: runtime chapter set is incomplete")

        harm_id = assignment["harmCategoryId"]
        if harm_id not in harm_ids:
            errors.append(f"{label}.harmCategoryId: unknown value {harm_id!r}")
        elif cohort_id == "modern-women-100-new-70":
            new_category_counts[harm_id] += 1
        surface_refs = _string_list(
            assignment["surfaceArchetypes"],
            f"{label}.surfaceArchetypes",
            errors,
            nonempty=False,
        )
        unknown_surface = sorted(set(surface_refs) - archetype_ids)
        if unknown_surface:
            errors.append(f"{label}.surfaceArchetypes: unknown refs {unknown_surface}")
        if assignment["outerInnerPresentation"] not in presentation_ids:
            errors.append(f"{label}.outerInnerPresentation: unknown value")
        elif cohort_id == "modern-women-100-new-70":
            new_presentation_counts[assignment["outerInnerPresentation"]] += 1
        toxic_coded = assignment["toxicCoded"]
        if type(toxic_coded) is not bool:
            errors.append(f"{label}.toxicCoded: expected boolean")
        elif toxic_coded != bool(surface_refs):
            errors.append(
                f"{label}: toxicCoded must equal whether surfaceArchetypes is non-empty"
            )
        elif toxic_coded and cohort_id == "modern-women-100-new-70":
            toxic_new_count += 1

        _validate_structured_text(
            assignment["toxicityMode"], TOXICITY_FIELDS, f"{label}.toxicityMode", errors
        )
        _validate_structured_text(
            assignment["attractionEngine"],
            ATTRACTION_FIELDS,
            f"{label}.attractionEngine",
            errors,
        )
        _validate_structured_text(
            assignment["safetyBoundary"],
            SAFETY_FIELDS,
            f"{label}.safetyBoundary",
            errors,
            list_field="forbiddenEscalations",
        )
        observable_choice = assignment["toxicityMode"].get("observableChoice")
        independent_attractor = assignment["attractionEngine"].get(
            "independentAttractor"
        )
        harm_removal_test = assignment["attractionEngine"].get("harmRemovalTest")
        bounded_default = assignment["safetyBoundary"].get("boundedDefault")
        if observable_choice == independent_attractor:
            errors.append(
                f"{label}: attraction must remain distinct from the harmful choice"
            )
        if observable_choice == bounded_default:
            errors.append(
                f"{label}: boundedDefault must add a boundary/stop condition instead "
                "of duplicating observableChoice"
            )
        for value, owners, field_name in (
            (independent_attractor, attraction_owners, "independentAttractor"),
            (harm_removal_test, harm_removal_owners, "harmRemovalTest"),
            (bounded_default, bounded_default_owners, "boundedDefault"),
        ):
            if not isinstance(value, str) or not value.strip():
                continue
            owner = owners.setdefault(value, persona_id)
            if owner != persona_id:
                errors.append(
                    f"{label}.{field_name}: exact prose is also used by {owner!r}"
                )
        primary_loop_id = _required_text(
            assignment["primaryLoopId"], f"{label}.primaryLoopId", errors
        )
        if primary_loop_id is not None:
            persona_loop_ids = {loop.id for loop in persona.relationship_behavior.loops}
            if primary_loop_id not in persona_loop_ids:
                errors.append(f"{label}: primaryLoopId is absent from persona")
            stage_manifestations: list[str] = []
            for profile_model in assigned_profiles:
                if primary_loop_id not in profile_model.enabled_loop_refs:
                    errors.append(
                        f"{label}: primary loop is disabled in {profile_model.revision}"
                    )
                primary_modifiers = [
                    modifier
                    for modifier in profile_model.loop_modifiers
                    if modifier.loop_ref == primary_loop_id
                ]
                primary_modifier_count = len(primary_modifiers)
                if primary_modifier_count != 1:
                    errors.append(
                        f"{label}: primary loop must be modified exactly once in "
                        f"{profile_model.revision}; found {primary_modifier_count}"
                    )
                else:
                    stage_manifestations.append(
                        " ".join(primary_modifiers[0].adjustments).strip()
                    )
            if len(stage_manifestations) == 3 and len(set(stage_manifestations)) != 3:
                errors.append(
                    f"{label}: the three stage manifestations of the primary loop "
                    "must not be exact duplicates"
                )
        lens_refs = _string_list(
            assignment["theoryLenses"], f"{label}.theoryLenses", errors
        )
        unknown_lenses = sorted(set(lens_refs) - theory_ids)
        if unknown_lenses:
            errors.append(f"{label}.theoryLenses: unknown refs {unknown_lenses}")
        if "CAPS" not in lens_refs:
            errors.append(f"{label}.theoryLenses: CAPS is required")

    if sorted(roster_numbers) != list(range(1, EXPECTED_PERSONAS + 1)):
        errors.append(f"{path}.assignments: rosterNo must be exactly 1..100")
    persona_duplicates = sorted(
        persona_id
        for persona_id, count in Counter(assignment_personas).items()
        if count > 1
    )
    if persona_duplicates:
        errors.append(f"{path}.assignments: duplicate persona IDs {persona_duplicates}")
    if set(assignment_personas) != set(persona_models):
        errors.append(f"{path}.assignments: persona set differs from bundle")
    if dict(assignment_cohorts) != cohort_expected:
        errors.append(
            f"{path}.assignments: cohort counts {dict(assignment_cohorts)} "
            f"differ from {cohort_expected}"
        )
    if toxic_new_count != 28:
        errors.append(
            f"{path}.assignments: expected 28 toxic-coded new personas, "
            f"found {toxic_new_count}"
        )
    if dict(new_category_counts) != NEW_CATEGORY_COUNTS:
        errors.append(
            f"{path}.assignments: new-70 category counts "
            f"{dict(new_category_counts)} differ from {NEW_CATEGORY_COUNTS}"
        )
    if dict(new_presentation_counts) != NEW_PRESENTATION_COUNTS:
        errors.append(
            f"{path}.assignments: new-70 presentation counts "
            f"{dict(new_presentation_counts)} differ from {NEW_PRESENTATION_COUNTS}"
        )


def _validate_theory_mappings(
    *,
    root: Path,
    persona_payloads: dict[str, dict[str, Any]],
    errors: list[str],
) -> None:
    path = root / "theory-mappings.json"
    manifest_path = root / "portfolio-manifest.json"
    manifest_assignments: dict[str, dict[str, Any]] = {}
    if manifest_path.is_file():
        try:
            manifest = _read_json(manifest_path)
            raw_assignments = manifest.get("assignments", [])
            if isinstance(raw_assignments, list):
                manifest_assignments = {
                    item["personaId"]: item
                    for item in raw_assignments
                    if isinstance(item, dict) and "personaId" in item
                }
        except Exception:  # noqa: BLE001
            pass
    if not path.is_file():
        errors.append(f"required theory mapping sidecar is missing: {path}")
        return
    try:
        payload = _read_json(path)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"{path}: {exc}")
        return
    if not _exact_fields(payload, THEORY_MAPPING_ROOT_FIELDS, str(path), errors):
        return
    _check_terms(path, payload, errors)
    if payload["schemaVersion"] != "persona-theory-mapping-sidecar-v1":
        errors.append(f"{path}.schemaVersion: unsupported value")
    if payload["portfolioId"] != PORTFOLIO_ID:
        errors.append(f"{path}.portfolioId: expected {PORTFOLIO_ID!r}")
    if payload["nonDiagnostic"] is not True:
        errors.append(f"{path}.nonDiagnostic must be true")
    if payload["empiricallyValidatedForCandidates"] is not False:
        errors.append(
            f"{path}.empiricallyValidatedForCandidates must be false"
        )
    expected_order = [
        "CAPS_CAUSAL_STRUCTURE",
        "OPTIONAL_PSYCHOLOGICAL_PROCESS_LENSES",
        "AUTHORING_HARM_DOMAIN",
        "CONCRETE_BEHAVIOR_LOOP_EVIDENCE",
    ]
    if payload["readingOrder"] != expected_order:
        errors.append(f"{path}.readingOrder: expected {expected_order}")
    if payload["consentEthicsRole"] != "SEPARATE_RIGHTS_GUARDRAIL":
        errors.append(f"{path}.consentEthicsRole: unsupported value")
    _required_text(payload["confidenceMeaning"], f"{path}.confidenceMeaning", errors)

    construct_ids: set[str] = set()
    construct_lenses: dict[str, str] = {}
    definitions = payload["constructDefinitions"]
    if not isinstance(definitions, list) or not definitions:
        errors.append(f"{path}.constructDefinitions: expected non-empty array")
    else:
        for index, definition in enumerate(definitions):
            label = f"{path}.constructDefinitions[{index}]"
            if not _exact_fields(
                definition, THEORY_CONSTRUCT_FIELDS, label, errors
            ):
                continue
            identifier = _required_text(definition["id"], f"{label}.id", errors)
            lens_id = _required_text(
                definition["lensId"], f"{label}.lensId", errors
            )
            _required_text(definition["label"], f"{label}.label", errors)
            _required_text(definition["definition"], f"{label}.definition", errors)
            if lens_id is not None and lens_id not in THEORY_LENS_IDS:
                errors.append(f"{label}.lensId: unknown lens {lens_id!r}")
            if identifier is not None:
                if identifier in construct_ids:
                    errors.append(f"{label}.id: duplicate {identifier!r}")
                construct_ids.add(identifier)
                if lens_id is not None:
                    construct_lenses[identifier] = lens_id

    mappings = payload["mappings"]
    if not isinstance(mappings, list) or len(mappings) != 400:
        errors.append(
            f"{path}.mappings: expected 400, "
            f"got {len(mappings) if isinstance(mappings, list) else 'non-array'}"
        )
        return
    mappings_by_persona: Counter[str] = Counter()
    lens_sets: dict[str, set[str]] = defaultdict(set)
    mapping_ids: list[str] = []
    for index, mapping in enumerate(mappings):
        label = f"{path}.mappings[{index}]"
        if not _exact_fields(mapping, THEORY_MAPPING_FIELDS, label, errors):
            continue
        for field in THEORY_MAPPING_FIELDS - {"evidenceFields"}:
            _required_text(mapping[field], f"{label}.{field}", errors)
        mapping_id = mapping["mappingId"]
        mapping_ids.append(mapping_id)
        persona_id = mapping["personaId"]
        persona = persona_payloads.get(persona_id)
        if persona is None:
            errors.append(f"{label}.personaId: unknown {persona_id!r}")
            continue
        mappings_by_persona[persona_id] += 1
        assignment = manifest_assignments.get(persona_id)
        lens_id = mapping["lensId"]
        if lens_id not in THEORY_LENS_IDS:
            errors.append(f"{label}.lensId: unknown {lens_id!r}")
        lens_sets[persona_id].add(lens_id)
        construct_id = mapping["constructId"]
        if construct_id not in construct_ids:
            errors.append(f"{label}.constructId: unknown {construct_id!r}")
        elif construct_lenses.get(construct_id) != lens_id:
            errors.append(f"{label}: construct and lens differ")
        if mapping["mappingRole"] not in {"primary", "secondary", "guardrail"}:
            errors.append(f"{label}.mappingRole: unsupported value")
        if mapping["confidence"] not in {"HIGH", "MEDIUM", "LOW"}:
            errors.append(f"{label}.confidence: unsupported value")
        if mapping["evidenceGrade"] not in {
            "DIRECT_PRIMARY_LOOP",
            "INTERPRETIVE_PRIMARY_LOOP",
        }:
            errors.append(f"{label}.evidenceGrade: unsupported value")
        if mapping["harmCategoryId"] not in HARM_CATEGORY_IDS:
            errors.append(f"{label}.harmCategoryId: unknown value")
        elif assignment is not None and (
            mapping["harmCategoryId"] != assignment.get("harmCategoryId")
        ):
            errors.append(f"{label}.harmCategoryId: differs from manifest")
        loop_by_id = {
            loop["id"]: loop
            for loop in persona["relationshipBehavior"]["loops"]
        }
        primary_loop_id = mapping["capsPrimaryLoopId"]
        evidence_loop_id = mapping["evidenceLoopId"]
        if assignment is not None and (
            primary_loop_id != assignment.get("primaryLoopId")
        ):
            errors.append(f"{label}.capsPrimaryLoopId: differs from manifest")
        if primary_loop_id not in loop_by_id:
            errors.append(f"{label}.capsPrimaryLoopId: absent from persona")
        if evidence_loop_id not in loop_by_id:
            errors.append(f"{label}.evidenceLoopId: absent from persona")
        evidence_fields = _string_list(
            mapping["evidenceFields"], f"{label}.evidenceFields", errors
        )
        unknown_fields = sorted(set(evidence_fields) - THEORY_EVIDENCE_FIELDS)
        if unknown_fields:
            errors.append(
                f"{label}.evidenceFields: unknown fields {unknown_fields}"
            )
        if evidence_loop_id in loop_by_id:
            evidence_loop = loop_by_id[evidence_loop_id]
            for field in evidence_fields:
                if not isinstance(evidence_loop.get(field), str) or not evidence_loop[
                    field
                ].strip():
                    errors.append(
                        f"{label}.evidenceFields: {field!r} is not usable"
                    )
        if lens_id == "CAPS":
            if mapping["mappingRole"] != "primary":
                errors.append(f"{label}: CAPS mapping must be primary")
            if mapping["confidence"] != "HIGH":
                errors.append(f"{label}: CAPS mapping must be HIGH")
            if mapping["evidenceGrade"] != "DIRECT_PRIMARY_LOOP":
                errors.append(f"{label}: CAPS mapping must use direct evidence")
        if lens_id == "ConsentEthics" and mapping["mappingRole"] != "guardrail":
            errors.append(f"{label}: ConsentEthics must be a guardrail")

    duplicate_mapping_ids = sorted(
        identifier
        for identifier, count in Counter(mapping_ids).items()
        if count > 1
    )
    if duplicate_mapping_ids:
        errors.append(f"{path}.mappings: duplicate ids {duplicate_mapping_ids}")
    expected_mapping_ids = [f"MAP-{index:03d}" for index in range(1, 401)]
    if mapping_ids != expected_mapping_ids:
        errors.append(f"{path}.mappings: mappingId order must be MAP-001..MAP-400")
    if set(mappings_by_persona) != set(persona_payloads):
        errors.append(f"{path}.mappings: persona set differs from bundle")
    for persona_id in sorted(persona_payloads):
        if mappings_by_persona[persona_id] != 4:
            errors.append(
                f"{path}.mappings: {persona_id} has "
                f"{mappings_by_persona[persona_id]} rows, expected 4"
            )
        if "CAPS" not in lens_sets[persona_id]:
            errors.append(f"{path}.mappings: {persona_id} lacks CAPS")
        if "ConsentEthics" not in lens_sets[persona_id]:
            errors.append(f"{path}.mappings: {persona_id} lacks ConsentEthics")
        assignment = manifest_assignments.get(persona_id)
        if assignment is not None and lens_sets[persona_id] != set(
            assignment.get("theoryLenses", [])
        ):
            errors.append(
                f"{path}.mappings: {persona_id} lens set differs from manifest"
            )


def validate(root: Path, canonical_root: Path) -> list[str]:
    errors: list[str] = []
    persona_dir = root / "personas"
    profile_dir = root / "relationship-profiles"
    persona_paths = sorted(persona_dir.glob("*.json")) if persona_dir.is_dir() else []
    profile_paths = sorted(profile_dir.glob("*.json")) if profile_dir.is_dir() else []

    if len(persona_paths) != EXPECTED_PERSONAS:
        errors.append(
            f"expected {EXPECTED_PERSONAS} personas, found {len(persona_paths)}"
        )
    if len(profile_paths) != EXPECTED_PROFILES:
        errors.append(
            f"expected {EXPECTED_PROFILES} profiles, found {len(profile_paths)}"
        )

    try:
        persona_registry_type, profile_registry_type, contracts = _load_canonical(
            canonical_root
        )
    except Exception as exc:  # noqa: BLE001
        return [*errors, f"failed to load canonical registries: {exc}"]

    persona_registry = persona_registry_type(persona_dir)
    profile_registry = profile_registry_type(profile_dir)
    persona_models: dict[str, Any] = {}
    persona_payloads: dict[str, dict[str, Any]] = {}
    display_names: list[str] = []
    display_name_by_persona: dict[str, str] = {}
    persona_revisions: list[str] = []
    global_item_ids: dict[str, str] = {}
    long_prose: list[tuple[str, str]] = []
    persona_prose_by_id: dict[str, set[str]] = defaultdict(set)
    profile_prose_by_id: dict[str, set[str]] = defaultdict(set)

    for path in persona_paths:
        try:
            payload = _read_json(path)
            revision = payload.get("revision")
            if revision != path.stem:
                errors.append(f"{path}: filename and revision differ")
                continue
            model = persona_registry.resolve(path.stem)
            persona_id = model.persona_id
            if persona_id in persona_models:
                errors.append(f"{path}: duplicate personaId {persona_id!r}")
                continue
            persona_models[persona_id] = model
            persona_payloads[persona_id] = payload
            display_names.append(model.display_name)
            display_name_by_persona[persona_id] = model.display_name
            persona_revisions.append(model.revision)
            _check_persona_quality(path, payload, errors)
            _check_terms(path, payload, errors)
            _check_identifier_markers(path, payload, errors)
            _check_display_name_particles(
                path,
                payload,
                display_name=model.display_name,
                errors=errors,
            )
            persona_long_prose = _long_prose(payload, persona_id=persona_id)
            long_prose.extend(persona_long_prose)
            persona_prose_by_id[persona_id].update(
                prose for _, prose in persona_long_prose
            )
            item_ids = [
                *(item["id"] for item in payload["corePsyche"]["needs"]),
                *(item["id"] for item in payload["corePsyche"]["fears"]),
                *(item["id"] for item in payload["expression"]["patterns"]),
                *(item["id"] for item in payload["relationshipBehavior"]["loops"]),
            ]
            for item_id in item_ids:
                owner = global_item_ids.setdefault(item_id, persona_id)
                if owner != persona_id:
                    errors.append(
                        f"{path}: item id {item_id!r} also belongs to {owner!r}"
                    )
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{path}: {exc}")

    for label, values in (
        ("displayName", display_names),
        ("persona revision", persona_revisions),
    ):
        duplicates = sorted(key for key, count in Counter(values).items() if count > 1)
        if duplicates:
            errors.append(f"duplicate {label} values: {duplicates}")

    profile_ids: list[str] = []
    profile_revisions: list[str] = []
    profile_models: dict[str, Any] = {}
    chapters_by_persona: dict[str, list[str]] = defaultdict(list)
    for path in profile_paths:
        try:
            payload = _read_json(path)
            revision = payload.get("revision")
            if revision != path.stem:
                errors.append(f"{path}: filename and revision differ")
                continue
            model = profile_registry.resolve(path.stem)
            persona = persona_models.get(model.persona_id)
            if persona is None:
                errors.append(
                    f"{path}: unknown personaId {model.persona_id!r} in bundle"
                )
                continue
            contract = contracts.get(model.chapter_id)
            if contract is None:
                errors.append(
                    f"{path}: chapterId {model.chapter_id!r} is not an actual "
                    "three-chapter runtime contract"
                )
                continue
            model.validate_for(persona=persona, contract=contract)
            profile_ids.append(model.profile_id)
            profile_revisions.append(model.revision)
            profile_models[model.revision] = model
            chapters_by_persona[model.persona_id].append(model.chapter_id)
            _check_terms(path, payload, errors)
            _check_identifier_markers(path, payload, errors)
            _check_display_name_particles(
                path,
                payload,
                display_name=persona.display_name,
                errors=errors,
            )
            profile_long_prose = _long_prose(
                payload, persona_id=model.persona_id
            )
            long_prose.extend(profile_long_prose)
            profile_prose_by_id[model.persona_id].update(
                prose for _, prose in profile_long_prose
            )
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{path}: {exc}")

    for label, values in (
        ("profileId", profile_ids),
        ("profile revision", profile_revisions),
    ):
        duplicates = sorted(key for key, count in Counter(values).items() if count > 1)
        if duplicates:
            errors.append(f"duplicate {label} values: {duplicates}")

    expected_chapters = sorted(RUNTIME_CHAPTERS)
    for persona_id in sorted(persona_models):
        actual = sorted(chapters_by_persona.get(persona_id, []))
        if actual != expected_chapters:
            errors.append(
                f"{persona_id}: expected one profile for each runtime chapter; "
                f"found {actual}"
            )

    prose_owners: dict[str, set[str]] = defaultdict(set)
    for persona_id, prose in long_prose:
        prose_owners[prose].add(persona_id)
    for prose, owners in prose_owners.items():
        if len(owners) > 1:
            excerpt = prose if len(prose) <= 90 else f"{prose[:87]}..."
            errors.append(
                f"identical 30+ character prose across personas {sorted(owners)}: "
                f"{excerpt!r}"
            )

    template_owners: dict[str, set[str]] = defaultdict(set)
    for persona_id, prose in long_prose:
        display_name = display_name_by_persona.get(persona_id)
        normalized = prose.replace(display_name, "<NAME>") if display_name else prose
        if len(normalized) >= 30:
            template_owners[normalized].add(persona_id)
    for prose, owners in template_owners.items():
        if len(owners) > 1:
            excerpt = prose if len(prose) <= 90 else f"{prose[:87]}..."
            errors.append(
                f"name-normalized 30+ character template repeats across personas "
                f"{sorted(owners)}: {excerpt!r}"
            )

    # Exact long-sentence equality can miss a repeated authorial cadence embedded
    # inside otherwise different sentences.  Eight lexical tokens is long enough
    # to identify a shared writing formula while still allowing ordinary Korean
    # function words to recur.  Repetition inside one persona is permitted; this
    # is a portfolio-level collision gate across different characters.
    shingle_owners: dict[str, set[str]] = defaultdict(set)
    for persona_id, prose in long_prose:
        display_name = display_name_by_persona.get(persona_id)
        normalized = prose.replace(display_name, "<NAME>") if display_name else prose
        tokens = re.findall(r"[가-힣A-Za-z0-9<>]+", normalized)
        for index in range(len(tokens) - 7):
            shingle_owners[" ".join(tokens[index : index + 8])].add(persona_id)
    for shingle, owners in shingle_owners.items():
        if len(owners) > 1:
            errors.append(
                "name-normalized contiguous 8-token prose repeats across personas "
                f"{sorted(owners)}: {shingle!r}"
            )

    for persona_id in sorted(persona_models):
        copied = sorted(
            persona_prose_by_id[persona_id] & profile_prose_by_id[persona_id]
        )
        for prose in copied:
            excerpt = prose if len(prose) <= 90 else f"{prose[:87]}..."
            errors.append(
                f"{persona_id}: exact 30+ character fixed-persona prose is copied "
                f"into a relationship profile: {excerpt!r}"
            )

    _validate_manifest(
        root=root,
        canonical_root=canonical_root,
        persona_models=persona_models,
        profile_models=profile_models,
        errors=errors,
    )
    _validate_theory_mappings(
        root=root,
        persona_payloads=persona_payloads,
        errors=errors,
    )

    return errors


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument("--canonical-root", type=Path)
    args = parser.parse_args()
    root = args.root.resolve()
    canonical_root = _canonical_root(args.canonical_root)
    errors = validate(root, canonical_root)
    if errors:
        print(f"Candidate validation failed with {len(errors)} error(s):")
        for error in errors:
            print(f"- {error}")
        return 1
    print(
        "Candidate validation passed: 100 PersonaSpecV5 assets, 300 runtime-contract-"
        "valid relationship profiles, ages 20..35."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
