from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from relationship_quest_chat.domain.prompting.models import (
    PersonaSpec,
    PromptBundle,
    ReactionRule,
    SpeechLevel,
)
from relationship_quest_chat.domain.prompting.modular_models import (
    PERSONA_SCHEMA_VERSION_V5,
    BehaviorLoop,
    CorePsyche,
    ExpressionPattern,
    LifeMaterial,
    PersonaCanon,
    PersonaExpression,
    PersonaIdentity,
    PersonaSpecV5,
    ReferencedPersonaText,
    RelationshipBehavior,
)


class ImmutableAssetChanged(RuntimeError):
    """Raised when a pinned version changes during the current process."""


def _load_json(path: Path) -> tuple[dict[str, Any], str]:
    raw = path.read_bytes()
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise ValueError(f"asset root must be an object: {path}")
    return payload, hashlib.sha256(raw).hexdigest()


def _require_exact_fields(payload: dict[str, Any], expected: frozenset[str]) -> None:
    actual = frozenset(payload)
    if actual != expected:
        missing = sorted(expected - actual)
        unknown = sorted(actual - expected)
        raise ValueError(f"asset fields differ; missing={missing}, unknown={unknown}")


class LocalPromptRegistry:
    _FIELDS = frozenset(
        {
            "bundleVersion",
            "authorFrameVersion",
            "serviceContractVersion",
            "personaRevision",
            "relationshipPolicyVersion",
            "responseSchemaVersion",
            "compilerVersion",
            "modelConfigVersion",
            "ruleSetVersion",
        }
    )

    def __init__(self, directory: Path) -> None:
        self._directory = directory
        self._digests: dict[str, str] = {}

    def resolve(self, version: str) -> PromptBundle:
        path = self._directory / f"{version}.json"
        payload, digest = _load_json(path)
        _require_exact_fields(payload, self._FIELDS)
        if payload["bundleVersion"] != version:
            raise ValueError("bundle file name and bundleVersion differ")
        previous_digest = self._digests.setdefault(version, digest)
        if previous_digest != digest:
            raise ImmutableAssetChanged(f"prompt bundle {version} changed after it was pinned")
        return PromptBundle(
            bundle_version=payload["bundleVersion"],
            author_frame_version=payload["authorFrameVersion"],
            service_contract_version=payload["serviceContractVersion"],
            persona_revision=payload["personaRevision"],
            relationship_policy_version=payload["relationshipPolicyVersion"],
            response_schema_version=payload["responseSchemaVersion"],
            compiler_version=payload["compilerVersion"],
            model_config_version=payload["modelConfigVersion"],
            rule_set_version=payload["ruleSetVersion"],
            source_digest=digest,
        )


class LocalPersonaRegistry:
    _FIELDS_V1 = frozenset(
        {
            "personaId",
            "revision",
            "displayName",
            "identityAndBackground",
            "valuesAndPreferences",
            "voiceSpec",
            "relationshipExpressionPolicy",
            "reactionRules",
            "forbiddenShortcuts",
            "qualityScenarioIds",
        }
    )
    _FIELDS_V2 = _FIELDS_V1 | frozenset(
        {
            "profileDetails",
            "latentConflicts",
            "conversationDrivers",
        }
    )
    _FIELDS_V3 = _FIELDS_V2 | frozenset({"speechLevelByStage"})
    _FIELDS_V4 = (_FIELDS_V3 - {"relationshipExpressionPolicy"}) | frozenset(
        {
            "relationshipExpressionCommon",
            "relationshipExpressionByStage",
            "reactionRulesByStage",
        }
    )
    _FIELDS_V5 = frozenset(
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
    _IDENTITY_FIELDS_V5 = frozenset({"age", "occupation", "homeBase"})
    _CANON_FIELDS_V5 = frozenset({"facts", "timeline", "competencies", "limitations"})
    _CORE_PSYCHE_FIELDS_V5 = frozenset(
        {"needs", "fears", "selfStories", "values", "blindSpots", "nonNegotiables"}
    )
    _REFERENCED_TEXT_FIELDS_V5 = frozenset({"id", "text"})
    _RELATIONSHIP_BEHAVIOR_FIELDS_V5 = frozenset({"loops"})
    _BEHAVIOR_LOOP_FIELDS_V5 = frozenset(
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
    _EXPRESSION_FIELDS_V5 = frozenset({"voice", "patterns"})
    _EXPRESSION_PATTERN_FIELDS_V5 = frozenset({"id", "description"})
    _LIFE_MATERIAL_FIELDS_V5 = frozenset(
        {"routines", "responsibilities", "socialTies", "interests", "conversationMaterial"}
    )
    _LEGACY_FIELD_SETS = frozenset({_FIELDS_V1, _FIELDS_V2, _FIELDS_V3})
    _REACTION_FIELDS = frozenset(
        {
            "trigger",
            "appraisal",
            "impulse",
            "expression",
            "softeningConditions",
            "forbiddenShortcut",
        }
    )

    def __init__(self, directory: Path) -> None:
        self._directory = directory
        self._digests: dict[str, str] = {}

    def resolve(self, revision: str) -> PersonaSpec | PersonaSpecV5:
        path = self._directory / f"{revision}.json"
        payload, digest = _load_json(path)
        if "schemaVersion" in payload:
            return self._resolve_v5(revision, payload, digest)
        actual_fields = frozenset(payload)
        if actual_fields not in self._LEGACY_FIELD_SETS and actual_fields != self._FIELDS_V4:
            missing = sorted(self._FIELDS_V1 - actual_fields)
            unknown = sorted(actual_fields - self._FIELDS_V4)
            raise ValueError(f"persona asset fields differ; missing={missing}, unknown={unknown}")
        if payload["revision"] != revision:
            raise ValueError("persona file name and revision differ")
        previous_digest = self._digests.setdefault(revision, digest)
        if previous_digest != digest:
            raise ImmutableAssetChanged(f"persona {revision} changed after it was pinned")
        reaction_rules = tuple(
            self._reaction_rule(raw_rule) for raw_rule in payload["reactionRules"]
        )
        if actual_fields == self._FIELDS_V4:
            relationship_expression_common = tuple(payload["relationshipExpressionCommon"])
            relationship_expression_by_stage = self._stage_bullet_map(
                payload["relationshipExpressionByStage"]
            )
            reaction_rules_by_stage = self._stage_reaction_rule_map(
                payload["reactionRulesByStage"]
            )
        else:
            relationship_expression_common = tuple(payload["relationshipExpressionPolicy"])
            relationship_expression_by_stage = ()
            reaction_rules_by_stage = ()
        return PersonaSpec(
            persona_id=payload["personaId"],
            revision=payload["revision"],
            display_name=payload["displayName"],
            identity_and_background=payload["identityAndBackground"],
            profile_details=tuple(payload.get("profileDetails", ())),
            speech_level_by_stage=tuple(
                (stage, SpeechLevel(level))
                for stage, level in payload.get("speechLevelByStage", {}).items()
            ),
            values_and_preferences=tuple(payload["valuesAndPreferences"]),
            voice_spec=tuple(payload["voiceSpec"]),
            relationship_expression_common=relationship_expression_common,
            relationship_expression_by_stage=relationship_expression_by_stage,
            latent_conflicts=tuple(payload.get("latentConflicts", ())),
            conversation_drivers=tuple(payload.get("conversationDrivers", ())),
            reaction_rules=reaction_rules,
            reaction_rules_by_stage=reaction_rules_by_stage,
            forbidden_shortcuts=tuple(payload["forbiddenShortcuts"]),
            quality_scenario_ids=tuple(payload["qualityScenarioIds"]),
            source_digest=digest,
        )

    def _resolve_v5(
        self,
        revision: str,
        payload: dict[str, Any],
        digest: str,
    ) -> PersonaSpecV5:
        schema_version = payload["schemaVersion"]
        if schema_version != PERSONA_SCHEMA_VERSION_V5:
            raise ValueError(f"unsupported persona schema: {schema_version}")
        _require_exact_fields(payload, self._FIELDS_V5)
        if payload["revision"] != revision:
            raise ValueError("persona file name and revision differ")
        previous_digest = self._digests.setdefault(revision, digest)
        if previous_digest != digest:
            raise ImmutableAssetChanged(f"persona {revision} changed after it was pinned")

        identity_payload = self._object(payload["identity"], "identity")
        _require_exact_fields(identity_payload, self._IDENTITY_FIELDS_V5)
        age = identity_payload["age"]
        if type(age) is not int:
            raise ValueError("identity.age must be an integer")

        canon_payload = self._object(payload["canon"], "canon")
        _require_exact_fields(canon_payload, self._CANON_FIELDS_V5)
        psyche_payload = self._object(payload["corePsyche"], "corePsyche")
        _require_exact_fields(psyche_payload, self._CORE_PSYCHE_FIELDS_V5)
        behavior_payload = self._object(
            payload["relationshipBehavior"], "relationshipBehavior"
        )
        _require_exact_fields(behavior_payload, self._RELATIONSHIP_BEHAVIOR_FIELDS_V5)
        expression_payload = self._object(payload["expression"], "expression")
        _require_exact_fields(expression_payload, self._EXPRESSION_FIELDS_V5)
        life_payload = self._object(payload["lifeMaterial"], "lifeMaterial")
        _require_exact_fields(life_payload, self._LIFE_MATERIAL_FIELDS_V5)

        return PersonaSpecV5(
            schema_version=self._text(payload["schemaVersion"], "schemaVersion"),
            persona_id=self._text(payload["personaId"], "personaId"),
            revision=self._text(payload["revision"], "revision"),
            display_name=self._text(payload["displayName"], "displayName"),
            identity=PersonaIdentity(
                age=age,
                occupation=self._text(identity_payload["occupation"], "identity.occupation"),
                home_base=self._text(identity_payload["homeBase"], "identity.homeBase"),
            ),
            canon=PersonaCanon(
                facts=self._text_tuple(canon_payload["facts"], "canon.facts"),
                timeline=self._text_tuple(canon_payload["timeline"], "canon.timeline"),
                competencies=self._text_tuple(
                    canon_payload["competencies"], "canon.competencies"
                ),
                limitations=self._text_tuple(
                    canon_payload["limitations"], "canon.limitations"
                ),
            ),
            core_psyche=CorePsyche(
                needs=self._referenced_text_tuple(psyche_payload["needs"], "corePsyche.needs"),
                fears=self._referenced_text_tuple(psyche_payload["fears"], "corePsyche.fears"),
                self_stories=self._text_tuple(
                    psyche_payload["selfStories"], "corePsyche.selfStories"
                ),
                values=self._text_tuple(psyche_payload["values"], "corePsyche.values"),
                blind_spots=self._text_tuple(
                    psyche_payload["blindSpots"], "corePsyche.blindSpots"
                ),
                non_negotiables=self._text_tuple(
                    psyche_payload["nonNegotiables"], "corePsyche.nonNegotiables"
                ),
            ),
            relationship_behavior=RelationshipBehavior(
                loops=self._behavior_loop_tuple(behavior_payload["loops"])
            ),
            expression=PersonaExpression(
                voice=self._text_tuple(expression_payload["voice"], "expression.voice"),
                patterns=self._expression_pattern_tuple(expression_payload["patterns"]),
            ),
            life_material=LifeMaterial(
                routines=self._text_tuple(life_payload["routines"], "lifeMaterial.routines"),
                responsibilities=self._text_tuple(
                    life_payload["responsibilities"], "lifeMaterial.responsibilities"
                ),
                social_ties=self._text_tuple(
                    life_payload["socialTies"], "lifeMaterial.socialTies"
                ),
                interests=self._text_tuple(life_payload["interests"], "lifeMaterial.interests"),
                conversation_material=self._text_tuple(
                    life_payload["conversationMaterial"], "lifeMaterial.conversationMaterial"
                ),
            ),
            quality_scenario_ids=self._text_tuple(
                payload["qualityScenarioIds"], "qualityScenarioIds"
            ),
            source_digest=digest,
        )

    def _referenced_text_tuple(
        self,
        payload: object,
        label: str,
    ) -> tuple[ReferencedPersonaText, ...]:
        values = self._list(payload, label)
        items: list[ReferencedPersonaText] = []
        for index, raw_item in enumerate(values):
            item = self._object(raw_item, f"{label}[{index}]")
            _require_exact_fields(item, self._REFERENCED_TEXT_FIELDS_V5)
            items.append(
                ReferencedPersonaText(
                    id=self._text(item["id"], f"{label}[{index}].id"),
                    text=self._text(item["text"], f"{label}[{index}].text"),
                )
            )
        return tuple(items)

    def _behavior_loop_tuple(self, payload: object) -> tuple[BehaviorLoop, ...]:
        values = self._list(payload, "relationshipBehavior.loops")
        loops: list[BehaviorLoop] = []
        for index, raw_loop in enumerate(values):
            label = f"relationshipBehavior.loops[{index}]"
            loop = self._object(raw_loop, label)
            _require_exact_fields(loop, self._BEHAVIOR_LOOP_FIELDS_V5)
            loops.append(
                BehaviorLoop(
                    id=self._text(loop["id"], f"{label}.id"),
                    trigger=self._text_value(loop["trigger"], f"{label}.trigger"),
                    activated_need_refs=self._text_tuple(
                        loop["activatedNeedRefs"], f"{label}.activatedNeedRefs"
                    ),
                    activated_fear_refs=self._text_tuple(
                        loop["activatedFearRefs"], f"{label}.activatedFearRefs"
                    ),
                    appraisal=self._text_value(loop["appraisal"], f"{label}.appraisal"),
                    approach_impulse=self._text_value(
                        loop["approachImpulse"], f"{label}.approachImpulse"
                    ),
                    defense_impulse=self._text_value(
                        loop["defenseImpulse"], f"{label}.defenseImpulse"
                    ),
                    default_choice=self._text_value(
                        loop["defaultChoice"], f"{label}.defaultChoice"
                    ),
                    expression_refs=self._text_tuple(
                        loop["expressionRefs"], f"{label}.expressionRefs"
                    ),
                    short_term_gain=self._text_value(
                        loop["shortTermGain"], f"{label}.shortTermGain"
                    ),
                    long_term_cost=self._text_value(
                        loop["longTermCost"], f"{label}.longTermCost"
                    ),
                    flip_conditions=self._text_value(
                        loop["flipConditions"], f"{label}.flipConditions"
                    ),
                    repair=self._text_value(loop["repair"], f"{label}.repair"),
                    forbidden_shortcut=self._text_value(
                        loop["forbiddenShortcut"], f"{label}.forbiddenShortcut"
                    ),
                )
            )
        return tuple(loops)

    def _expression_pattern_tuple(self, payload: object) -> tuple[ExpressionPattern, ...]:
        values = self._list(payload, "expression.patterns")
        patterns: list[ExpressionPattern] = []
        for index, raw_pattern in enumerate(values):
            label = f"expression.patterns[{index}]"
            pattern = self._object(raw_pattern, label)
            _require_exact_fields(pattern, self._EXPRESSION_PATTERN_FIELDS_V5)
            patterns.append(
                ExpressionPattern(
                    id=self._text(pattern["id"], f"{label}.id"),
                    description=self._text(
                        pattern["description"], f"{label}.description"
                    ),
                )
            )
        return tuple(patterns)

    @staticmethod
    def _object(payload: object, label: str) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError(f"{label} must be an object")
        return payload

    @staticmethod
    def _list(payload: object, label: str) -> list[object]:
        if not isinstance(payload, list):
            raise ValueError(f"{label} must be an array")
        return payload

    @classmethod
    def _text_tuple(cls, payload: object, label: str) -> tuple[str, ...]:
        return tuple(
            cls._text(item, f"{label}[{index}]")
            for index, item in enumerate(cls._list(payload, label))
        )

    @staticmethod
    def _text(payload: object, label: str) -> str:
        if not isinstance(payload, str) or not payload.strip():
            raise ValueError(f"{label} must be a non-empty string")
        return payload

    @staticmethod
    def _text_value(payload: object, label: str) -> str:
        if not isinstance(payload, str):
            raise ValueError(f"{label} must be a string")
        return payload

    def _reaction_rule(self, raw_rule: object) -> ReactionRule:
        if not isinstance(raw_rule, dict):
            raise ValueError("reaction rule must be an object")
        _require_exact_fields(raw_rule, self._REACTION_FIELDS)
        return ReactionRule(
            trigger=raw_rule["trigger"],
            appraisal=raw_rule["appraisal"],
            impulse=raw_rule["impulse"],
            expression=raw_rule["expression"],
            softening_conditions=tuple(raw_rule["softeningConditions"]),
            forbidden_shortcut=raw_rule["forbiddenShortcut"],
        )

    def _stage_bullet_map(
        self, payload: dict[str, Any]
    ) -> tuple[tuple[str, tuple[str, ...]], ...]:
        if not isinstance(payload, dict):
            raise ValueError("relationshipExpressionByStage must be an object")
        return tuple((stage, tuple(items)) for stage, items in payload.items())

    def _stage_reaction_rule_map(
        self, payload: dict[str, Any]
    ) -> tuple[tuple[str, tuple[ReactionRule, ...]], ...]:
        if not isinstance(payload, dict):
            raise ValueError("reactionRulesByStage must be an object")
        return tuple(
            (stage, tuple(self._reaction_rule(raw_rule) for raw_rule in raw_rules))
            for stage, raw_rules in payload.items()
        )
