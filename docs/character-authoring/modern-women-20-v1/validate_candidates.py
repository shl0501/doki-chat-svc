#!/usr/bin/env python3
"""Validate the standalone modern-women-20 PersonaSpecV5 authoring candidates.

This validator intentionally uses only the Python standard library and does not
import application/runtime modules.  By default it validates the sibling
``personas/`` and ``relationship-profiles/`` directories.  A different candidate
root can be supplied with ``--root`` for an isolated dry run.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

EXPECTED_PERSONA_COUNT: Final = 20
EXPECTED_PROFILE_COUNT: Final = 60
MIN_AGE: Final = 20
MAX_AGE: Final = 35

PRIMARY_LOOP_BY_PERSONA: Final = {
    "gang-hyerin": "one_yes_absorbs_adjacent_permissions",
    "seo-mingyeong": "unwanted_option_disappears_before_joint_view",
    "yun-bora": "anxiety_builds_an_indirect_risk_veto",
    "jo-hyerim": "hypothetical_future_is_promoted_to_confirmed_plan",
    "go-eunchae": "neutral_mood_is_claimed_as_a_verdict_about_her",
    "ma-jisu": "jisu_grief_is_mined_for_a_growth_return",
    "baek-suhyeon": "suhyeon_asymmetric_harm_is_flattened_into_shared_misunderstanding",
    "shin-rahee": "rahee_emotion_volume_escalates_until_it_is_matched",
    "kwon-mijeong": "mijeong_ordinary_request_is_marked_urgent",
    "cha-yewon": "yewon_exit_threshold_receives_a_high_stakes_issue",
    "jin-seoha": "seoha_silence_expands_contact_channels",
    "song-areum": "areum_private_care_becomes_social_proof",
    "ham-yejin": "yejin_introduced_bond_keeps_her_in_middle",
    "jang-seyeong": "seyeong_one_off_help_becomes_standing_group_labor",
    "yu-dami": "dami_secret_is_preemptively_disclosed",
    "sim-harin": "harin_one_touch_is_generalized_beyond_scope",
    "na-gyeonga": "gyeonga_small_storage_permission_spreads_belongings",
    "pyo-jeongwon": "jeongwon_shared_route_enforces_one_pace",
    "min-haesol": "haesol_apology_is_spent_on_contact_access",
    "gu-dajeong": "dajeong_courtesy_is_declared_as_closure",
}

PERSONA_SCHEMA_VERSION: Final = "character-persona-v5"
PROFILE_SCHEMA_VERSION: Final = "chapter-relationship-profile-v1"
TAXONOMY_SCHEMA_VERSION: Final = "persona-causal-taxonomy-v1"

CHAPTER_SLOT_TO_STAGE: Final = {
    "CHAPTER_1": "STRANGER",
    "CHAPTER_2": "ACQUAINTANCE",
    "CHAPTER_3": "FLIRTING",
}
SPEECH_LEVELS: Final = {
    "POLITE_KOREAN",
    "CASUAL_KOREAN",
    "FLEXIBLE",
}
FANTASY_KEYWORDS: Final = (
    "초능력",
    "마법",
    "던전",
    "헌터",
    "각성자",
    "상태창",
)
NON_PROSE_FIELDS: Final = frozenset(
    {
        "schemaVersion",
        "personaId",
        "revision",
        "displayName",
        "id",
        "activatedNeedRefs",
        "activatedFearRefs",
        "expressionRefs",
        "qualityScenarioIds",
    }
)

PERSONA_ROOT_FIELDS: Final = frozenset(
    {
        "schemaVersion",
        "personaId",
        "revision",
        "displayName",
        "identity",
        "canon",
        "corePsyche",
        "relationshipBehavior",
        "expression",
        "lifeMaterial",
        "qualityScenarioIds",
    }
)
IDENTITY_FIELDS: Final = frozenset({"age", "occupation", "homeBase"})
CANON_FIELDS: Final = frozenset(
    {"facts", "timeline", "competencies", "limitations"}
)
CORE_PSYCHE_FIELDS: Final = frozenset(
    {"needs", "fears", "selfStories", "values", "blindSpots", "nonNegotiables"}
)
REFERENCED_TEXT_FIELDS: Final = frozenset({"id", "text"})
RELATIONSHIP_BEHAVIOR_FIELDS: Final = frozenset({"loops"})
BEHAVIOR_LOOP_FIELDS: Final = frozenset(
    {
        "id",
        "trigger",
        "activatedNeedRefs",
        "activatedFearRefs",
        "appraisal",
        "approachImpulse",
        "defenseImpulse",
        "defaultChoice",
        "expressionRefs",
        "shortTermGain",
        "longTermCost",
        "flipConditions",
        "repair",
        "forbiddenShortcut",
    }
)
BEHAVIOR_LOOP_TEXT_FIELDS: Final = (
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
)
EXPRESSION_FIELDS: Final = frozenset({"voice", "patterns"})
EXPRESSION_PATTERN_FIELDS: Final = frozenset({"id", "description"})
LIFE_MATERIAL_FIELDS: Final = frozenset(
    {"routines", "responsibilities", "socialTies", "interests", "conversationMaterial"}
)

PROFILE_ROOT_FIELDS: Final = frozenset(
    {
        "schemaVersion",
        "profileId",
        "revision",
        "personaId",
        "chapterId",
        "appliesToStage",
        "entryPosture",
        "speechLevel",
        "disclosureCeiling",
        "affectionExpressionCeiling",
        "initiativePolicy",
        "enabledLoopRefs",
        "loopModifiers",
        "expressionDelta",
    }
)
LOOP_MODIFIER_FIELDS: Final = frozenset({"loopRef", "adjustments"})
TAXONOMY_ROOT_FIELDS: Final = frozenset(
    {
        "schemaVersion",
        "taxonomyId",
        "revision",
        "scope",
        "categoryDefinitions",
        "axisDefinitions",
        "assignments",
    }
)
TAXONOMY_SCOPE_FIELDS: Final = frozenset(
    {"candidateSetId", "personaIds", "crosswalkDocument"}
)
CATEGORY_DEFINITION_FIELDS: Final = frozenset(
    {"id", "label", "classificationQuestion", "mechanism", "exclusions"}
)
AXIS_DEFINITION_FIELDS: Final = frozenset({"id", "label", "values"})
AXIS_VALUE_FIELDS: Final = frozenset({"id", "label", "definition"})
TAXONOMY_ASSIGNMENT_FIELDS: Final = frozenset(
    {
        "personaId",
        "primaryCategoryId",
        "secondaryAxisValues",
        "rationale",
        "confidence",
    }
)
SECONDARY_AXIS_VALUE_FIELDS: Final = frozenset({"axisId", "valueId"})
TAXONOMY_CONFIDENCE_VALUES: Final = frozenset({"HIGH", "MEDIUM"})

_MISSING: Final = object()


class DuplicateJsonKey(ValueError):
    """Raised when a JSON object repeats a key."""


@dataclass(frozen=True)
class PersonaRecord:
    path: Path
    persona_id: str | None
    revision: str | None
    loop_ids: frozenset[str]
    prose_strings: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class ProfileRecord:
    path: Path
    profile_id: str | None
    revision: str | None
    persona_id: str | None
    chapter_id: str | None
    applies_to_stage: str | None
    enabled_loop_refs: tuple[str, ...]
    modifier_refs: tuple[str, ...]
    stage_delta_signature: tuple[str, str, str, tuple[str, ...]] | None


class CandidateValidator:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.errors: list[str] = []
        self.warnings: list[str] = []

    def validate(self) -> list[str]:
        persona_dir = self.root / "personas"
        profile_dir = self.root / "relationship-profiles"

        persona_paths = self._json_files(
            persona_dir,
            expected_count=EXPECTED_PERSONA_COUNT,
            label="persona",
        )
        profile_paths = self._json_files(
            profile_dir,
            expected_count=EXPECTED_PROFILE_COUNT,
            label="relationship profile",
        )

        personas = [
            self._validate_persona(path)
            for path in persona_paths
        ]
        profiles = [
            self._validate_profile(path)
            for path in profile_paths
        ]
        self._validate_collection_invariants(personas, profiles)
        self._validate_taxonomy_manifest(personas)
        return self.errors

    def _validate_taxonomy_manifest(
        self,
        personas: list[PersonaRecord],
    ) -> None:
        path = self.root / "taxonomy-manifest.json"
        if not path.exists():
            return
        payload = self._load_object(path)
        if payload is None:
            return

        self._exact_fields(path, "$", payload, TAXONOMY_ROOT_FIELDS)
        schema_version = self._text(
            path,
            "$.schemaVersion",
            self._field(payload, "schemaVersion"),
        )
        if (
            schema_version is not None
            and schema_version != TAXONOMY_SCHEMA_VERSION
        ):
            self._error(
                path,
                "$.schemaVersion",
                f"must equal {TAXONOMY_SCHEMA_VERSION!r}, got {schema_version!r}",
            )
        self._text(path, "$.taxonomyId", self._field(payload, "taxonomyId"))
        self._text(path, "$.revision", self._field(payload, "revision"))

        known_persona_ids = {
            record.persona_id
            for record in personas
            if record.persona_id is not None
        }
        scope = self._object(path, "$.scope", self._field(payload, "scope"))
        scope_persona_ids: list[str] = []
        if scope is not None:
            self._exact_fields(path, "$.scope", scope, TAXONOMY_SCOPE_FIELDS)
            candidate_set_id = self._text(
                path,
                "$.scope.candidateSetId",
                self._field(scope, "candidateSetId"),
            )
            if candidate_set_id is not None and candidate_set_id != "modern-women-20-v1":
                self._error(
                    path,
                    "$.scope.candidateSetId",
                    "must equal 'modern-women-20-v1'",
                )
            scope_persona_ids = self._text_array(
                path,
                "$.scope.personaIds",
                self._field(scope, "personaIds"),
                min_items=EXPECTED_PERSONA_COUNT,
                unique=True,
            )
            crosswalk = self._text(
                path,
                "$.scope.crosswalkDocument",
                self._field(scope, "crosswalkDocument"),
            )
            if crosswalk is not None:
                crosswalk_reference = Path(crosswalk)
                if crosswalk_reference.is_absolute():
                    self._error(
                        path,
                        "$.scope.crosswalkDocument",
                        "must be a relative path",
                    )
                if crosswalk_reference.suffix.lower() != ".md":
                    self._error(
                        path,
                        "$.scope.crosswalkDocument",
                        "must reference a Markdown (.md) document",
                    )
                crosswalk_path = (self.root / crosswalk_reference).resolve()
                try:
                    crosswalk_path.relative_to(self.root)
                except ValueError:
                    self._error(
                        path,
                        "$.scope.crosswalkDocument",
                        "must resolve inside the candidate root",
                    )
                else:
                    if not crosswalk_path.is_file():
                        self._error(
                            path,
                            "$.scope.crosswalkDocument",
                            f"referenced document does not exist: {crosswalk!r}",
                        )
        if set(scope_persona_ids) != known_persona_ids:
            missing = sorted(known_persona_ids - set(scope_persona_ids))
            unknown = sorted(set(scope_persona_ids) - known_persona_ids)
            self._error(
                path,
                "$.scope.personaIds",
                f"must exactly match candidate personas; missing={missing}, unknown={unknown}",
            )

        categories = self._array(
            path,
            "$.categoryDefinitions",
            self._field(payload, "categoryDefinitions"),
            min_items=4,
        )
        category_ids: list[str] = []
        for index, item in enumerate(categories):
            location = f"$.categoryDefinitions[{index}]"
            category = self._object(path, location, item)
            if category is None:
                continue
            self._exact_fields(path, location, category, CATEGORY_DEFINITION_FIELDS)
            category_id = self._text(
                path,
                f"{location}.id",
                self._field(category, "id"),
            )
            self._text(path, f"{location}.label", self._field(category, "label"))
            self._text(
                path,
                f"{location}.classificationQuestion",
                self._field(category, "classificationQuestion"),
            )
            self._text(
                path,
                f"{location}.mechanism",
                self._field(category, "mechanism"),
            )
            self._text_array(
                path,
                f"{location}.exclusions",
                self._field(category, "exclusions"),
                min_items=1,
                unique=True,
            )
            if category_id is not None:
                category_ids.append(category_id)
        self._unique_values(
            path,
            "$.categoryDefinitions",
            category_ids,
            "category id",
        )

        axes = self._array(
            path,
            "$.axisDefinitions",
            self._field(payload, "axisDefinitions"),
            min_items=3,
        )
        axis_ids: list[str] = []
        axis_values: dict[str, set[str]] = {}
        for index, item in enumerate(axes):
            location = f"$.axisDefinitions[{index}]"
            axis = self._object(path, location, item)
            if axis is None:
                continue
            self._exact_fields(path, location, axis, AXIS_DEFINITION_FIELDS)
            axis_id = self._text(path, f"{location}.id", self._field(axis, "id"))
            self._text(path, f"{location}.label", self._field(axis, "label"))
            values = self._array(
                path,
                f"{location}.values",
                self._field(axis, "values"),
                min_items=2,
            )
            value_ids: list[str] = []
            for value_index, value_item in enumerate(values):
                value_location = f"{location}.values[{value_index}]"
                axis_value = self._object(path, value_location, value_item)
                if axis_value is None:
                    continue
                self._exact_fields(
                    path,
                    value_location,
                    axis_value,
                    AXIS_VALUE_FIELDS,
                )
                value_id = self._text(
                    path,
                    f"{value_location}.id",
                    self._field(axis_value, "id"),
                )
                self._text(
                    path,
                    f"{value_location}.label",
                    self._field(axis_value, "label"),
                )
                self._text(
                    path,
                    f"{value_location}.definition",
                    self._field(axis_value, "definition"),
                )
                if value_id is not None:
                    value_ids.append(value_id)
            self._unique_values(
                path,
                f"{location}.values",
                value_ids,
                "axis value id",
            )
            if axis_id is not None:
                axis_ids.append(axis_id)
                axis_values[axis_id] = set(value_ids)
        self._unique_values(path, "$.axisDefinitions", axis_ids, "axis id")

        assignments = self._array(
            path,
            "$.assignments",
            self._field(payload, "assignments"),
            min_items=EXPECTED_PERSONA_COUNT,
        )
        if len(assignments) != EXPECTED_PERSONA_COUNT:
            self._error(
                path,
                "$.assignments",
                f"must contain exactly {EXPECTED_PERSONA_COUNT} assignments",
            )
        assigned_persona_ids: list[str] = []
        used_categories: list[str] = []
        for index, item in enumerate(assignments):
            location = f"$.assignments[{index}]"
            assignment = self._object(path, location, item)
            if assignment is None:
                continue
            self._exact_fields(
                path,
                location,
                assignment,
                TAXONOMY_ASSIGNMENT_FIELDS,
            )
            persona_id = self._text(
                path,
                f"{location}.personaId",
                self._field(assignment, "personaId"),
            )
            primary_category_id = self._text(
                path,
                f"{location}.primaryCategoryId",
                self._field(assignment, "primaryCategoryId"),
            )
            self._text(
                path,
                f"{location}.rationale",
                self._field(assignment, "rationale"),
            )
            confidence = self._text(
                path,
                f"{location}.confidence",
                self._field(assignment, "confidence"),
            )
            if confidence is not None and confidence not in TAXONOMY_CONFIDENCE_VALUES:
                self._error(
                    path,
                    f"{location}.confidence",
                    f"must be one of {sorted(TAXONOMY_CONFIDENCE_VALUES)}",
                )
            if persona_id is not None:
                assigned_persona_ids.append(persona_id)
            if primary_category_id is not None:
                used_categories.append(primary_category_id)
                if primary_category_id not in set(category_ids):
                    self._error(
                        path,
                        f"{location}.primaryCategoryId",
                        f"unknown category reference {primary_category_id!r}",
                    )

            secondary_values = self._array(
                path,
                f"{location}.secondaryAxisValues",
                self._field(assignment, "secondaryAxisValues"),
                min_items=3,
            )
            assigned_axis_ids: list[str] = []
            for value_index, value_item in enumerate(secondary_values):
                value_location = f"{location}.secondaryAxisValues[{value_index}]"
                secondary_value = self._object(path, value_location, value_item)
                if secondary_value is None:
                    continue
                self._exact_fields(
                    path,
                    value_location,
                    secondary_value,
                    SECONDARY_AXIS_VALUE_FIELDS,
                )
                axis_id = self._text(
                    path,
                    f"{value_location}.axisId",
                    self._field(secondary_value, "axisId"),
                )
                value_id = self._text(
                    path,
                    f"{value_location}.valueId",
                    self._field(secondary_value, "valueId"),
                )
                if axis_id is not None:
                    assigned_axis_ids.append(axis_id)
                    if axis_id not in axis_values:
                        self._error(
                            path,
                            f"{value_location}.axisId",
                            f"unknown axis reference {axis_id!r}",
                        )
                    elif value_id is not None and value_id not in axis_values[axis_id]:
                        self._error(
                            path,
                            f"{value_location}.valueId",
                            f"unknown value {value_id!r} for axis {axis_id!r}",
                        )
            self._unique_values(
                path,
                f"{location}.secondaryAxisValues",
                assigned_axis_ids,
                "assigned axis id",
            )

        self._unique_values(
            path,
            "$.assignments",
            assigned_persona_ids,
            "assigned persona id",
        )
        if set(assigned_persona_ids) != known_persona_ids:
            missing = sorted(known_persona_ids - set(assigned_persona_ids))
            unknown = sorted(set(assigned_persona_ids) - known_persona_ids)
            self._error(
                path,
                "$.assignments",
                f"must exactly cover candidate personas; missing={missing}, unknown={unknown}",
            )
        category_counts = Counter(used_categories)
        unused_categories = sorted(set(category_ids) - set(used_categories))
        singleton_categories = sorted(
            category_id
            for category_id, count in category_counts.items()
            if count == 1
        )
        if unused_categories:
            self._error(
                path,
                "$.assignments",
                f"defined categories have no assignments: {unused_categories}",
            )
        if singleton_categories:
            self._error(
                path,
                "$.assignments",
                f"primary categories must not be singletons: {singleton_categories}",
            )
        concentrated_categories = sorted(
            category_id
            for category_id, count in category_counts.items()
            if count > EXPECTED_PERSONA_COUNT / 2
        )
        if concentrated_categories:
            self._warning(
                path,
                "$.assignments",
                "more than half of personas share one primary category; "
                f"review taxonomy concentration: {concentrated_categories}",
            )

    def _json_files(
        self,
        directory: Path,
        *,
        expected_count: int,
        label: str,
    ) -> list[Path]:
        if not directory.exists():
            self._error(
                directory,
                "$",
                f"directory is missing; expected {expected_count} {label} JSON files",
            )
            return []
        if not directory.is_dir():
            self._error(directory, "$", "expected a directory")
            return []
        paths = sorted(directory.glob("*.json"))
        if len(paths) != expected_count:
            self._error(
                directory,
                "$",
                f"expected exactly {expected_count} {label} JSON files, found {len(paths)}",
            )
        return paths

    def _validate_persona(self, path: Path) -> PersonaRecord:
        payload = self._load_object(path)
        if payload is None:
            return PersonaRecord(path, None, None, frozenset(), ())

        self._scan_fantasy_keywords(path, payload)

        self._exact_fields(path, "$", payload, PERSONA_ROOT_FIELDS)
        schema_version = self._text(path, "$.schemaVersion", self._field(payload, "schemaVersion"))
        if schema_version is not None and schema_version != PERSONA_SCHEMA_VERSION:
            self._error(
                path,
                "$.schemaVersion",
                f"must equal {PERSONA_SCHEMA_VERSION!r}, got {schema_version!r}",
            )
        persona_id = self._text(path, "$.personaId", self._field(payload, "personaId"))
        revision = self._text(path, "$.revision", self._field(payload, "revision"))
        self._text(path, "$.displayName", self._field(payload, "displayName"))
        if revision is not None and revision != path.stem:
            self._error(
                path,
                "$.revision",
                f"must match filename stem {path.stem!r}, got {revision!r}",
            )

        identity = self._object(path, "$.identity", self._field(payload, "identity"))
        if identity is not None:
            self._exact_fields(path, "$.identity", identity, IDENTITY_FIELDS)
            age = self._integer(path, "$.identity.age", self._field(identity, "age"))
            if age is not None and not MIN_AGE <= age <= MAX_AGE:
                self._error(
                    path,
                    "$.identity.age",
                    f"must be between {MIN_AGE} and {MAX_AGE} inclusive, got {age}",
                )
            self._text(path, "$.identity.occupation", self._field(identity, "occupation"))
            self._text(path, "$.identity.homeBase", self._field(identity, "homeBase"))

        canon = self._object(path, "$.canon", self._field(payload, "canon"))
        if canon is not None:
            self._exact_fields(path, "$.canon", canon, CANON_FIELDS)
            for field in sorted(CANON_FIELDS):
                self._text_array(
                    path,
                    f"$.canon.{field}",
                    self._field(canon, field),
                    min_items=2,
                )

        psyche = self._object(path, "$.corePsyche", self._field(payload, "corePsyche"))
        need_ids: list[str] = []
        fear_ids: list[str] = []
        if psyche is not None:
            self._exact_fields(path, "$.corePsyche", psyche, CORE_PSYCHE_FIELDS)
            need_ids = self._referenced_text_ids(
                path,
                "$.corePsyche.needs",
                self._field(psyche, "needs"),
                min_items=4,
            )
            fear_ids = self._referenced_text_ids(
                path,
                "$.corePsyche.fears",
                self._field(psyche, "fears"),
                min_items=4,
            )
            for field in ("selfStories", "values", "blindSpots", "nonNegotiables"):
                self._text_array(
                    path,
                    f"$.corePsyche.{field}",
                    self._field(psyche, field),
                    min_items=3,
                )

        expression = self._object(path, "$.expression", self._field(payload, "expression"))
        expression_ids: list[str] = []
        if expression is not None:
            self._exact_fields(path, "$.expression", expression, EXPRESSION_FIELDS)
            self._text_array(
                path,
                "$.expression.voice",
                self._field(expression, "voice"),
                min_items=4,
            )
            expression_ids = self._expression_pattern_ids(
                path,
                self._field(expression, "patterns"),
                min_items=5,
            )

        behavior = self._object(
            path,
            "$.relationshipBehavior",
            self._field(payload, "relationshipBehavior"),
        )
        loop_ids: list[str] = []
        loop_refs: list[tuple[str, tuple[str, ...], tuple[str, ...], tuple[str, ...]]] = []
        if behavior is not None:
            self._exact_fields(
                path,
                "$.relationshipBehavior",
                behavior,
                RELATIONSHIP_BEHAVIOR_FIELDS,
            )
            loop_ids, loop_refs = self._behavior_loops(
                path,
                self._field(behavior, "loops"),
            )

        life_material = self._object(
            path,
            "$.lifeMaterial",
            self._field(payload, "lifeMaterial"),
        )
        if life_material is not None:
            self._exact_fields(path, "$.lifeMaterial", life_material, LIFE_MATERIAL_FIELDS)
            for field in sorted(LIFE_MATERIAL_FIELDS):
                self._text_array(
                    path,
                    f"$.lifeMaterial.{field}",
                    self._field(life_material, field),
                    min_items=2,
                )

        self._text_array(
            path,
            "$.qualityScenarioIds",
            self._field(payload, "qualityScenarioIds"),
            min_items=5,
            unique=True,
        )

        all_item_ids = need_ids + fear_ids + expression_ids + loop_ids
        self._unique_values(
            path,
            "$",
            all_item_ids,
            "persona item id across needs/fears/expression/loops",
        )

        known_needs = set(need_ids)
        known_fears = set(fear_ids)
        known_expressions = set(expression_ids)
        for loop_id, need_refs, fear_refs, pattern_refs in loop_refs:
            self._known_refs(
                path,
                f"$.relationshipBehavior.loops[{loop_id}].activatedNeedRefs",
                need_refs,
                known_needs,
                "need",
            )
            self._known_refs(
                path,
                f"$.relationshipBehavior.loops[{loop_id}].activatedFearRefs",
                fear_refs,
                known_fears,
                "fear",
            )
            self._known_refs(
                path,
                f"$.relationshipBehavior.loops[{loop_id}].expressionRefs",
                pattern_refs,
                known_expressions,
                "expression pattern",
            )

        return PersonaRecord(
            path,
            persona_id,
            revision,
            frozenset(loop_ids),
            tuple(self._collect_prose_strings(payload)),
        )

    def _validate_profile(self, path: Path) -> ProfileRecord:
        payload = self._load_object(path)
        if payload is None:
            return ProfileRecord(path, None, None, None, None, None, (), (), None)

        self._scan_fantasy_keywords(path, payload)

        self._exact_fields(path, "$", payload, PROFILE_ROOT_FIELDS)
        schema_version = self._text(path, "$.schemaVersion", self._field(payload, "schemaVersion"))
        if schema_version is not None and schema_version != PROFILE_SCHEMA_VERSION:
            self._error(
                path,
                "$.schemaVersion",
                f"must equal {PROFILE_SCHEMA_VERSION!r}, got {schema_version!r}",
            )
        profile_id = self._text(path, "$.profileId", self._field(payload, "profileId"))
        revision = self._text(path, "$.revision", self._field(payload, "revision"))
        persona_id = self._text(path, "$.personaId", self._field(payload, "personaId"))
        chapter_id = self._text(path, "$.chapterId", self._field(payload, "chapterId"))
        stage = self._text(path, "$.appliesToStage", self._field(payload, "appliesToStage"))
        if revision is not None and revision != path.stem:
            self._error(
                path,
                "$.revision",
                f"must match filename stem {path.stem!r}, got {revision!r}",
            )

        expected_stage = CHAPTER_SLOT_TO_STAGE.get(chapter_id) if chapter_id else None
        if chapter_id is not None and expected_stage is None:
            allowed = ", ".join(CHAPTER_SLOT_TO_STAGE)
            self._error(
                path,
                "$.chapterId",
                f"must be an authoring slot in {{{allowed}}}, got {chapter_id!r}",
            )
        elif stage is not None and stage != expected_stage:
            self._error(
                path,
                "$.appliesToStage",
                f"slot {chapter_id!r} requires {expected_stage!r}, got {stage!r}",
            )

        speech_level = self._text(path, "$.speechLevel", self._field(payload, "speechLevel"))
        if speech_level is not None and speech_level not in SPEECH_LEVELS:
            self._error(
                path,
                "$.speechLevel",
                f"must be one of {sorted(SPEECH_LEVELS)}, got {speech_level!r}",
            )
        self._text_array(
            path,
            "$.entryPosture",
            self._field(payload, "entryPosture"),
            min_items=2,
        )
        disclosure_ceiling = self._text(
            path,
            "$.disclosureCeiling",
            self._field(payload, "disclosureCeiling"),
        )
        affection_ceiling = self._text(
            path,
            "$.affectionExpressionCeiling",
            self._field(payload, "affectionExpressionCeiling"),
        )
        initiative_policy = self._text(
            path,
            "$.initiativePolicy",
            self._field(payload, "initiativePolicy"),
        )

        enabled_loop_refs = tuple(
            self._text_array(
                path,
                "$.enabledLoopRefs",
                self._field(payload, "enabledLoopRefs"),
                min_items=3,
                unique=True,
            )
        )
        modifier_refs = self._loop_modifiers(
            path,
            self._field(payload, "loopModifiers"),
        )
        self._unique_values(path, "$.loopModifiers", modifier_refs, "loopRef")
        disabled_modifier_refs = sorted(set(modifier_refs) - set(enabled_loop_refs))
        if disabled_modifier_refs:
            self._error(
                path,
                "$.loopModifiers",
                "modifier loopRef values must be enabled; disabled references="
                f"{disabled_modifier_refs}",
            )
        expression_delta = tuple(
            self._text_array(
                path,
                "$.expressionDelta",
                self._field(payload, "expressionDelta"),
                min_items=2,
            )
        )
        stage_delta_signature = None
        if (
            disclosure_ceiling is not None
            and affection_ceiling is not None
            and initiative_policy is not None
        ):
            stage_delta_signature = (
                disclosure_ceiling,
                affection_ceiling,
                initiative_policy,
                expression_delta,
            )

        return ProfileRecord(
            path,
            profile_id,
            revision,
            persona_id,
            chapter_id,
            stage,
            enabled_loop_refs,
            tuple(modifier_refs),
            stage_delta_signature,
        )

    def _validate_collection_invariants(
        self,
        personas: list[PersonaRecord],
        profiles: list[ProfileRecord],
    ) -> None:
        self._validate_cross_persona_prose(personas)

        persona_ids = [item.persona_id for item in personas if item.persona_id is not None]
        persona_revisions = [item.revision for item in personas if item.revision is not None]
        profile_ids = [item.profile_id for item in profiles if item.profile_id is not None]
        profile_revisions = [item.revision for item in profiles if item.revision is not None]

        self._unique_values(
            self.root / "personas",
            "$",
            persona_ids,
            "personaId across persona files",
        )
        self._unique_values(
            self.root / "personas",
            "$",
            persona_revisions,
            "revision across persona files",
        )
        self._unique_values(
            self.root / "relationship-profiles",
            "$",
            profile_ids,
            "profileId across relationship profiles",
        )
        self._unique_values(
            self.root / "relationship-profiles",
            "$",
            profile_revisions,
            "revision across relationship profiles",
        )

        if len(set(persona_ids)) != EXPECTED_PERSONA_COUNT:
            self._error(
                self.root / "personas",
                "$",
                f"expected {EXPECTED_PERSONA_COUNT} unique personaId values, "
                f"found {len(set(persona_ids))}",
            )
        if len(set(profile_ids)) != EXPECTED_PROFILE_COUNT:
            self._error(
                self.root / "relationship-profiles",
                "$",
                f"expected {EXPECTED_PROFILE_COUNT} unique profileId values, "
                f"found {len(set(profile_ids))}",
            )
        if len(set(profile_revisions)) != EXPECTED_PROFILE_COUNT:
            self._error(
                self.root / "relationship-profiles",
                "$",
                f"expected {EXPECTED_PROFILE_COUNT} unique profile revisions, "
                f"found {len(set(profile_revisions))}",
            )

        persona_records_by_id: dict[str, list[PersonaRecord]] = defaultdict(list)
        for persona in personas:
            if persona.persona_id is not None:
                persona_records_by_id[persona.persona_id].append(persona)

        profile_records_by_persona: dict[str, list[ProfileRecord]] = defaultdict(list)
        for profile in profiles:
            if profile.persona_id is not None:
                profile_records_by_persona[profile.persona_id].append(profile)

        known_persona_ids = set(persona_records_by_id)
        referenced_persona_ids = set(profile_records_by_persona)
        unknown_personas = sorted(referenced_persona_ids - known_persona_ids)
        missing_personas = sorted(known_persona_ids - referenced_persona_ids)
        if unknown_personas:
            self._error(
                self.root / "relationship-profiles",
                "$.personaId",
                f"profiles reference unknown personaId values: {unknown_personas}",
            )
        if missing_personas:
            self._error(
                self.root / "relationship-profiles",
                "$.personaId",
                f"personas have no relationship profiles: {missing_personas}",
            )
        if len(referenced_persona_ids) != EXPECTED_PERSONA_COUNT:
            self._error(
                self.root / "relationship-profiles",
                "$.personaId",
                f"expected profiles for exactly {EXPECTED_PERSONA_COUNT} personas, "
                f"found {len(referenced_persona_ids)}",
            )

        for persona_id in sorted(known_persona_ids):
            assigned_profiles = profile_records_by_persona.get(persona_id, [])
            primary_loop_id = PRIMARY_LOOP_BY_PERSONA.get(persona_id)
            if primary_loop_id is None:
                self._error(
                    self.root / "personas",
                    "$.personaId",
                    f"persona {persona_id!r} has no primary-loop audit assignment",
                )
            else:
                matching_personas = persona_records_by_id[persona_id]
                if (
                    len(matching_personas) == 1
                    and primary_loop_id not in matching_personas[0].loop_ids
                ):
                    self._error(
                        matching_personas[0].path,
                        "$.relationshipBehavior.loops",
                        f"primary audit loop {primary_loop_id!r} is not defined",
                    )
            if len(assigned_profiles) != 3:
                self._error(
                    self.root / "relationship-profiles",
                    "$.personaId",
                    f"persona {persona_id!r} must have exactly 3 profiles, "
                    f"found {len(assigned_profiles)}",
                )
            slot_counts = Counter(
                profile.chapter_id
                for profile in assigned_profiles
                if profile.chapter_id is not None
            )
            for slot in CHAPTER_SLOT_TO_STAGE:
                if slot_counts[slot] != 1:
                    self._error(
                        self.root / "relationship-profiles",
                        "$.chapterId",
                        f"persona {persona_id!r} must have exactly one {slot} "
                        f"profile, found {slot_counts[slot]}",
                    )

            if primary_loop_id is not None:
                for profile in assigned_profiles:
                    if primary_loop_id not in profile.enabled_loop_refs:
                        self._error(
                            profile.path,
                            "$.enabledLoopRefs",
                            f"must enable primary audit loop {primary_loop_id!r}",
                        )
                    if primary_loop_id not in profile.modifier_refs:
                        self._error(
                            profile.path,
                            "$.loopModifiers",
                            "must include a bounded stage modifier for primary audit "
                            f"loop {primary_loop_id!r}",
                        )

            profiles_by_slot: dict[str, list[ProfileRecord]] = defaultdict(list)
            for profile in assigned_profiles:
                if profile.chapter_id is not None:
                    profiles_by_slot[profile.chapter_id].append(profile)
            if all(len(profiles_by_slot[slot]) == 1 for slot in CHAPTER_SLOT_TO_STAGE):
                ordered_profiles = [
                    profiles_by_slot[slot][0] for slot in CHAPTER_SLOT_TO_STAGE
                ]
                signatures = [
                    profile.stage_delta_signature for profile in ordered_profiles
                ]
                if all(signature is not None for signature in signatures) and len(
                    set(signatures)
                ) == 1:
                    self._error(
                        self.root / "relationship-profiles",
                        "$",
                        f"persona {persona_id!r} has no stage delta: disclosure, "
                        "affection, initiative, and expressionDelta are identical "
                        "across CHAPTER_1/2/3",
                    )

        for profile in profiles:
            if profile.persona_id is None:
                continue
            matching_personas = persona_records_by_id.get(profile.persona_id, [])
            if len(matching_personas) != 1:
                # Unknown and duplicate persona IDs are reported above; there is no
                # unambiguous loop namespace against which to resolve this profile.
                continue
            known_loop_ids = matching_personas[0].loop_ids
            unknown_loop_refs = sorted(set(profile.enabled_loop_refs) - known_loop_ids)
            if unknown_loop_refs:
                self._error(
                    profile.path,
                    "$.enabledLoopRefs",
                    f"references unknown loops for persona {profile.persona_id!r}: "
                    f"{unknown_loop_refs}",
                )

    def _validate_cross_persona_prose(
        self,
        personas: list[PersonaRecord],
    ) -> None:
        occurrences: dict[str, list[tuple[Path, str]]] = defaultdict(list)
        for persona in personas:
            for location, text in persona.prose_strings:
                occurrences[text].append((persona.path, location))

        for prose, prose_occurrences in sorted(occurrences.items()):
            distinct_paths = {path for path, _location in prose_occurrences}
            if len(distinct_paths) < 2:
                continue
            rendered_occurrences = ", ".join(
                f"{self._display_path(path)}:{location}"
                for path, location in sorted(
                    set(prose_occurrences),
                    key=lambda item: (str(item[0]), item[1]),
                )
            )
            self._error(
                self.root / "personas",
                "$",
                "identical prose string of at least 30 characters is reused across "
                f"persona files: {prose!r}; occurrences={rendered_occurrences}",
            )

    def _behavior_loops(
        self,
        path: Path,
        value: object,
    ) -> tuple[
        list[str],
        list[tuple[str, tuple[str, ...], tuple[str, ...], tuple[str, ...]]],
    ]:
        values = self._array(path, "$.relationshipBehavior.loops", value, min_items=5)
        loop_ids: list[str] = []
        loop_refs: list[tuple[str, tuple[str, ...], tuple[str, ...], tuple[str, ...]]] = []
        for index, item in enumerate(values):
            location = f"$.relationshipBehavior.loops[{index}]"
            loop = self._object(path, location, item)
            if loop is None:
                continue
            self._exact_fields(path, location, loop, BEHAVIOR_LOOP_FIELDS)
            loop_id = self._text(path, f"{location}.id", self._field(loop, "id"))
            for field in BEHAVIOR_LOOP_TEXT_FIELDS:
                self._text(path, f"{location}.{field}", self._field(loop, field))
            need_refs = tuple(
                self._text_array(
                    path,
                    f"{location}.activatedNeedRefs",
                    self._field(loop, "activatedNeedRefs"),
                    min_items=1,
                    unique=True,
                )
            )
            fear_refs = tuple(
                self._text_array(
                    path,
                    f"{location}.activatedFearRefs",
                    self._field(loop, "activatedFearRefs"),
                    min_items=1,
                    unique=True,
                )
            )
            expression_refs = tuple(
                self._text_array(
                    path,
                    f"{location}.expressionRefs",
                    self._field(loop, "expressionRefs"),
                    min_items=1,
                    unique=True,
                )
            )
            if loop_id is not None:
                loop_ids.append(loop_id)
                loop_refs.append((loop_id, need_refs, fear_refs, expression_refs))
        return loop_ids, loop_refs

    def _referenced_text_ids(
        self,
        path: Path,
        location: str,
        value: object,
        *,
        min_items: int,
    ) -> list[str]:
        values = self._array(path, location, value, min_items=min_items)
        ids: list[str] = []
        for index, item in enumerate(values):
            item_location = f"{location}[{index}]"
            referenced_text = self._object(path, item_location, item)
            if referenced_text is None:
                continue
            self._exact_fields(path, item_location, referenced_text, REFERENCED_TEXT_FIELDS)
            item_id = self._text(
                path,
                f"{item_location}.id",
                self._field(referenced_text, "id"),
            )
            self._text(
                path,
                f"{item_location}.text",
                self._field(referenced_text, "text"),
            )
            if item_id is not None:
                ids.append(item_id)
        return ids

    def _expression_pattern_ids(
        self,
        path: Path,
        value: object,
        *,
        min_items: int,
    ) -> list[str]:
        location = "$.expression.patterns"
        values = self._array(path, location, value, min_items=min_items)
        ids: list[str] = []
        for index, item in enumerate(values):
            item_location = f"{location}[{index}]"
            pattern = self._object(path, item_location, item)
            if pattern is None:
                continue
            self._exact_fields(path, item_location, pattern, EXPRESSION_PATTERN_FIELDS)
            pattern_id = self._text(
                path,
                f"{item_location}.id",
                self._field(pattern, "id"),
            )
            self._text(
                path,
                f"{item_location}.description",
                self._field(pattern, "description"),
            )
            if pattern_id is not None:
                ids.append(pattern_id)
        return ids

    def _loop_modifiers(self, path: Path, value: object) -> list[str]:
        location = "$.loopModifiers"
        values = self._array(path, location, value, min_items=1)
        refs: list[str] = []
        for index, item in enumerate(values):
            item_location = f"{location}[{index}]"
            modifier = self._object(path, item_location, item)
            if modifier is None:
                continue
            self._exact_fields(path, item_location, modifier, LOOP_MODIFIER_FIELDS)
            loop_ref = self._text(
                path,
                f"{item_location}.loopRef",
                self._field(modifier, "loopRef"),
            )
            self._text_array(
                path,
                f"{item_location}.adjustments",
                self._field(modifier, "adjustments"),
                min_items=1,
            )
            if loop_ref is not None:
                refs.append(loop_ref)
        return refs

    def _load_object(self, path: Path) -> dict[str, Any] | None:
        try:
            with path.open("r", encoding="utf-8") as handle:
                payload = json.load(handle, object_pairs_hook=self._reject_duplicate_keys)
        except OSError as exc:
            self._error(path, "$", f"cannot read file: {exc}")
            return None
        except UnicodeError as exc:
            self._error(path, "$", f"must be valid UTF-8: {exc}")
            return None
        except json.JSONDecodeError as exc:
            self._error(
                path,
                "$",
                f"invalid JSON at line {exc.lineno}, column {exc.colno}: {exc.msg}",
            )
            return None
        except DuplicateJsonKey as exc:
            self._error(path, "$", str(exc))
            return None
        if not isinstance(payload, dict):
            self._error(path, "$", f"must be an object, got {self._type_name(payload)}")
            return None
        return payload

    @staticmethod
    def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise DuplicateJsonKey(f"JSON object contains duplicate key {key!r}")
            result[key] = value
        return result

    def _exact_fields(
        self,
        path: Path,
        location: str,
        payload: dict[str, Any],
        expected: frozenset[str],
    ) -> None:
        actual = frozenset(payload)
        missing = sorted(expected - actual)
        unknown = sorted(actual - expected)
        if missing or unknown:
            self._error(
                path,
                location,
                f"fields differ; missing={missing}, unknown={unknown}",
            )

    @staticmethod
    def _field(payload: dict[str, Any], field: str) -> object:
        return payload[field] if field in payload else _MISSING

    def _object(
        self,
        path: Path,
        location: str,
        value: object,
    ) -> dict[str, Any] | None:
        if value is _MISSING:
            return None
        if not isinstance(value, dict):
            self._error(path, location, f"must be an object, got {self._type_name(value)}")
            return None
        return value

    def _array(
        self,
        path: Path,
        location: str,
        value: object,
        *,
        min_items: int = 0,
    ) -> list[object]:
        if value is _MISSING:
            return []
        if not isinstance(value, list):
            self._error(path, location, f"must be an array, got {self._type_name(value)}")
            return []
        if len(value) < min_items:
            self._error(path, location, f"must contain at least {min_items} item(s)")
        return value

    def _text(
        self,
        path: Path,
        location: str,
        value: object,
    ) -> str | None:
        if value is _MISSING:
            return None
        if not isinstance(value, str) or not value.strip():
            self._error(path, location, "must be non-empty text")
            return None
        return value

    def _integer(
        self,
        path: Path,
        location: str,
        value: object,
    ) -> int | None:
        if value is _MISSING:
            return None
        if type(value) is not int:
            self._error(path, location, f"must be an integer, got {self._type_name(value)}")
            return None
        return value

    def _text_array(
        self,
        path: Path,
        location: str,
        value: object,
        *,
        min_items: int = 0,
        unique: bool = False,
    ) -> list[str]:
        values = self._array(path, location, value, min_items=min_items)
        texts: list[str] = []
        for index, item in enumerate(values):
            text = self._text(path, f"{location}[{index}]", item)
            if text is not None:
                texts.append(text)
        if unique:
            self._unique_values(path, location, texts, "text value")
        return texts

    def _unique_values(
        self,
        path: Path,
        location: str,
        values: list[str] | tuple[str, ...],
        label: str,
    ) -> None:
        duplicates = sorted(value for value, count in Counter(values).items() if count > 1)
        if duplicates:
            self._error(path, location, f"duplicate {label} value(s): {duplicates}")

    def _known_refs(
        self,
        path: Path,
        location: str,
        refs: tuple[str, ...],
        known: set[str],
        kind: str,
    ) -> None:
        unknown = sorted(set(refs) - known)
        if unknown:
            self._error(path, location, f"unknown {kind} reference(s): {unknown}")

    def _scan_fantasy_keywords(self, path: Path, payload: object) -> None:
        for location, text in self._collect_all_strings(payload):
            found = [keyword for keyword in FANTASY_KEYWORDS if keyword in text]
            if found:
                self._error(
                    path,
                    location,
                    f"modern-world candidate contains fantasy keyword(s): {found}",
                )

    def _collect_prose_strings(
        self,
        payload: object,
    ) -> list[tuple[str, str]]:
        prose: list[tuple[str, str]] = []

        def visit(value: object, location: str, field: str | None) -> None:
            if field in NON_PROSE_FIELDS:
                return
            if isinstance(value, dict):
                for key, child in value.items():
                    visit(child, f"{location}.{key}", key)
                return
            if isinstance(value, list):
                for index, child in enumerate(value):
                    visit(child, f"{location}[{index}]", field)
                return
            if isinstance(value, str):
                normalized = value.strip()
                if len(normalized) >= 30:
                    prose.append((location, normalized))

        visit(payload, "$", None)
        return prose

    def _collect_all_strings(
        self,
        payload: object,
    ) -> list[tuple[str, str]]:
        strings: list[tuple[str, str]] = []

        def visit(value: object, location: str) -> None:
            if isinstance(value, dict):
                for key, child in value.items():
                    visit(child, f"{location}.{key}")
                return
            if isinstance(value, list):
                for index, child in enumerate(value):
                    visit(child, f"{location}[{index}]")
                return
            if isinstance(value, str):
                strings.append((location, value))

        visit(payload, "$")
        return strings

    def _display_path(self, path: Path) -> Path:
        try:
            return path.resolve().relative_to(self.root)
        except ValueError:
            return path

    def _error(self, path: Path, location: str, message: str) -> None:
        display_path = self._display_path(path)
        self.errors.append(f"{display_path}:{location}: {message}")

    def _warning(self, path: Path, location: str, message: str) -> None:
        display_path = self._display_path(path)
        self.warnings.append(f"{display_path}:{location}: {message}")

    @staticmethod
    def _type_name(value: object) -> str:
        if value is None:
            return "null"
        if isinstance(value, bool):
            return "boolean"
        if isinstance(value, dict):
            return "object"
        if isinstance(value, list):
            return "array"
        return type(value).__name__


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parent,
        help="candidate root containing personas/ and relationship-profiles/",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    validator = CandidateValidator(args.root)
    errors = validator.validate()
    if errors:
        print(
            f"Candidate validation failed with {len(errors)} error(s):",
            file=sys.stderr,
        )
        for index, error in enumerate(errors, start=1):
            print(f"{index:>3}. {error}", file=sys.stderr)
        return 1

    if validator.warnings:
        print(
            f"Candidate validation passed with {len(validator.warnings)} warning(s):"
        )
        for index, warning in enumerate(validator.warnings, start=1):
            print(f"{index:>3}. {warning}")

    print(
        "Candidate validation passed: "
        f"{EXPECTED_PERSONA_COUNT} personas, "
        f"{EXPECTED_PROFILE_COUNT} relationship profiles, "
        f"3 authoring slots per persona, ages {MIN_AGE}..{MAX_AGE}."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
