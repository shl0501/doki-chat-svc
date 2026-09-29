from __future__ import annotations

from typing import Any

from relationship_quest_chat.domain.content.locale_field import without_locale
from relationship_quest_chat.domain.prompting.models import (
    PersonaSpec,
    ReactionRule,
    SpeechLevel,
)
from relationship_quest_chat.domain.prompting.modular_models import (
    PERSONA_SCHEMA_VERSION_V5,
    PERSONA_SCHEMA_VERSION_V6,
    PERSONA_V6_SECTIONS,
    BehaviorLoop,
    CorePsyche,
    ExpressionPattern,
    LifeMaterial,
    PersonaCanon,
    PersonaExpression,
    PersonaIdentity,
    PersonaSpecV5,
    PersonaSpecV6,
    ReferencedPersonaText,
    RelationshipBehavior,
)


class ImmutableAssetChanged(RuntimeError):
    """Raised when a pinned version changes during the current process.

    Raised by authoring-only file loaders in ``adapters.content.local_registries``.
    Production serving instead relies on immutable Aggregate versions published to DB.
    """


def _require_exact_fields(payload: dict[str, Any], expected: frozenset[str]) -> None:
    actual = frozenset(payload)
    if actual != expected:
        missing = sorted(expected - actual)
        unknown = sorted(actual - expected)
        raise ValueError(f"asset fields differ; missing={missing}, unknown={unknown}")


class PersonaParser:
    """Storage-neutral persona parser (v1~v4 flat, v5 modular, v6 decision-model schema).

    Only `parse` is public. The file-backed loader lives in
    `adapters/content/local_registries.LocalPersonaRegistry`.
    """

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
    _FIELDS_V6 = frozenset(
        {
            "schemaVersion",
            "personaId",
            "revision",
            "displayName",
            "identity",
            "qualityScenarioIds",
            *(key for key, _ in PERSONA_V6_SECTIONS),
        }
    )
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

    @classmethod
    def parse(
        cls, key: str, payload: dict[str, Any], digest: str
    ) -> PersonaSpec | PersonaSpecV5 | PersonaSpecV6:
        payload = without_locale(payload)
        if "schemaVersion" in payload:
            if payload["schemaVersion"] == PERSONA_SCHEMA_VERSION_V6:
                return cls._parse_v6(key, payload, digest)
            return cls._parse_v5(key, payload, digest)
        actual_fields = frozenset(payload)
        if actual_fields not in cls._LEGACY_FIELD_SETS and actual_fields != cls._FIELDS_V4:
            missing = sorted(cls._FIELDS_V1 - actual_fields)
            unknown = sorted(actual_fields - cls._FIELDS_V4)
            raise ValueError(f"persona asset fields differ; missing={missing}, unknown={unknown}")
        if payload["revision"] != key:
            raise ValueError("persona file name and revision differ")
        reaction_rules = tuple(
            cls._reaction_rule(raw_rule) for raw_rule in payload["reactionRules"]
        )
        if actual_fields == cls._FIELDS_V4:
            relationship_expression_common = tuple(payload["relationshipExpressionCommon"])
            relationship_expression_by_stage = cls._stage_bullet_map(
                payload["relationshipExpressionByStage"]
            )
            reaction_rules_by_stage = cls._stage_reaction_rule_map(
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

    @classmethod
    def _parse_v6(
        cls,
        key: str,
        payload: dict[str, Any],
        digest: str,
    ) -> PersonaSpecV6:
        _require_exact_fields(payload, cls._FIELDS_V6)
        if payload["revision"] != key:
            raise ValueError("persona file name and revision differ")
        identity_payload = cls._object(payload["identity"], "identity")
        _require_exact_fields(identity_payload, cls._IDENTITY_FIELDS_V5)
        age = identity_payload["age"]
        if type(age) is not int:
            raise ValueError("identity.age must be an integer")
        return PersonaSpecV6(
            schema_version=cls._text(payload["schemaVersion"], "schemaVersion"),
            persona_id=cls._text(payload["personaId"], "personaId"),
            revision=cls._text(payload["revision"], "revision"),
            display_name=cls._text(payload["displayName"], "displayName"),
            identity=PersonaIdentity(
                age=age,
                occupation=cls._text(identity_payload["occupation"], "identity.occupation"),
                home_base=cls._text(identity_payload["homeBase"], "identity.homeBase"),
            ),
            facts=cls._text_tuple(payload["facts"], "facts"),
            life_and_tastes=cls._text_tuple(payload["lifeAndTastes"], "lifeAndTastes"),
            disposition=cls._text_tuple(payload["disposition"], "disposition"),
            wants_and_fears=cls._text_tuple(payload["wantsAndFears"], "wantsAndFears"),
            reading_and_tension=cls._text_tuple(
                payload["readingAndTension"], "readingAndTension"
            ),
            choices=cls._text_tuple(payload["choices"], "choices"),
            voice=cls._text_tuple(payload["voice"], "voice"),
            boundaries=cls._text_tuple(payload["boundaries"], "boundaries"),
            quality_scenario_ids=cls._text_tuple(
                payload["qualityScenarioIds"], "qualityScenarioIds"
            ),
            source_digest=digest,
        )

    @classmethod
    def _parse_v5(
        cls,
        key: str,
        payload: dict[str, Any],
        digest: str,
    ) -> PersonaSpecV5:
        schema_version = payload["schemaVersion"]
        if schema_version != PERSONA_SCHEMA_VERSION_V5:
            raise ValueError(f"unsupported persona schema: {schema_version}")
        _require_exact_fields(payload, cls._FIELDS_V5)
        if payload["revision"] != key:
            raise ValueError("persona file name and revision differ")

        identity_payload = cls._object(payload["identity"], "identity")
        _require_exact_fields(identity_payload, cls._IDENTITY_FIELDS_V5)
        age = identity_payload["age"]
        if type(age) is not int:
            raise ValueError("identity.age must be an integer")

        canon_payload = cls._object(payload["canon"], "canon")
        _require_exact_fields(canon_payload, cls._CANON_FIELDS_V5)
        psyche_payload = cls._object(payload["corePsyche"], "corePsyche")
        _require_exact_fields(psyche_payload, cls._CORE_PSYCHE_FIELDS_V5)
        behavior_payload = cls._object(
            payload["relationshipBehavior"], "relationshipBehavior"
        )
        _require_exact_fields(behavior_payload, cls._RELATIONSHIP_BEHAVIOR_FIELDS_V5)
        expression_payload = cls._object(payload["expression"], "expression")
        _require_exact_fields(expression_payload, cls._EXPRESSION_FIELDS_V5)
        life_payload = cls._object(payload["lifeMaterial"], "lifeMaterial")
        _require_exact_fields(life_payload, cls._LIFE_MATERIAL_FIELDS_V5)

        return PersonaSpecV5(
            schema_version=cls._text(payload["schemaVersion"], "schemaVersion"),
            persona_id=cls._text(payload["personaId"], "personaId"),
            revision=cls._text(payload["revision"], "revision"),
            display_name=cls._text(payload["displayName"], "displayName"),
            identity=PersonaIdentity(
                age=age,
                occupation=cls._text(identity_payload["occupation"], "identity.occupation"),
                home_base=cls._text(identity_payload["homeBase"], "identity.homeBase"),
            ),
            canon=PersonaCanon(
                facts=cls._text_tuple(canon_payload["facts"], "canon.facts"),
                timeline=cls._text_tuple(canon_payload["timeline"], "canon.timeline"),
                competencies=cls._text_tuple(
                    canon_payload["competencies"], "canon.competencies"
                ),
                limitations=cls._text_tuple(
                    canon_payload["limitations"], "canon.limitations"
                ),
            ),
            core_psyche=CorePsyche(
                needs=cls._referenced_text_tuple(psyche_payload["needs"], "corePsyche.needs"),
                fears=cls._referenced_text_tuple(psyche_payload["fears"], "corePsyche.fears"),
                self_stories=cls._text_tuple(
                    psyche_payload["selfStories"], "corePsyche.selfStories"
                ),
                values=cls._text_tuple(psyche_payload["values"], "corePsyche.values"),
                blind_spots=cls._text_tuple(
                    psyche_payload["blindSpots"], "corePsyche.blindSpots"
                ),
                non_negotiables=cls._text_tuple(
                    psyche_payload["nonNegotiables"], "corePsyche.nonNegotiables"
                ),
            ),
            relationship_behavior=RelationshipBehavior(
                loops=cls._behavior_loop_tuple(behavior_payload["loops"])
            ),
            expression=PersonaExpression(
                voice=cls._text_tuple(expression_payload["voice"], "expression.voice"),
                patterns=cls._expression_pattern_tuple(expression_payload["patterns"]),
            ),
            life_material=LifeMaterial(
                routines=cls._text_tuple(life_payload["routines"], "lifeMaterial.routines"),
                responsibilities=cls._text_tuple(
                    life_payload["responsibilities"], "lifeMaterial.responsibilities"
                ),
                social_ties=cls._text_tuple(
                    life_payload["socialTies"], "lifeMaterial.socialTies"
                ),
                interests=cls._text_tuple(life_payload["interests"], "lifeMaterial.interests"),
                conversation_material=cls._text_tuple(
                    life_payload["conversationMaterial"], "lifeMaterial.conversationMaterial"
                ),
            ),
            quality_scenario_ids=cls._text_tuple(
                payload["qualityScenarioIds"], "qualityScenarioIds"
            ),
            source_digest=digest,
        )

    @classmethod
    def _referenced_text_tuple(
        cls,
        payload: object,
        label: str,
    ) -> tuple[ReferencedPersonaText, ...]:
        values = cls._list(payload, label)
        items: list[ReferencedPersonaText] = []
        for index, raw_item in enumerate(values):
            item = cls._object(raw_item, f"{label}[{index}]")
            _require_exact_fields(item, cls._REFERENCED_TEXT_FIELDS_V5)
            items.append(
                ReferencedPersonaText(
                    id=cls._text(item["id"], f"{label}[{index}].id"),
                    text=cls._text(item["text"], f"{label}[{index}].text"),
                )
            )
        return tuple(items)

    @classmethod
    def _behavior_loop_tuple(cls, payload: object) -> tuple[BehaviorLoop, ...]:
        values = cls._list(payload, "relationshipBehavior.loops")
        loops: list[BehaviorLoop] = []
        for index, raw_loop in enumerate(values):
            label = f"relationshipBehavior.loops[{index}]"
            loop = cls._object(raw_loop, label)
            _require_exact_fields(loop, cls._BEHAVIOR_LOOP_FIELDS_V5)
            loops.append(
                BehaviorLoop(
                    id=cls._text(loop["id"], f"{label}.id"),
                    trigger=cls._text_value(loop["trigger"], f"{label}.trigger"),
                    activated_need_refs=cls._text_tuple(
                        loop["activatedNeedRefs"], f"{label}.activatedNeedRefs"
                    ),
                    activated_fear_refs=cls._text_tuple(
                        loop["activatedFearRefs"], f"{label}.activatedFearRefs"
                    ),
                    appraisal=cls._text_value(loop["appraisal"], f"{label}.appraisal"),
                    approach_impulse=cls._text_value(
                        loop["approachImpulse"], f"{label}.approachImpulse"
                    ),
                    defense_impulse=cls._text_value(
                        loop["defenseImpulse"], f"{label}.defenseImpulse"
                    ),
                    default_choice=cls._text_value(
                        loop["defaultChoice"], f"{label}.defaultChoice"
                    ),
                    expression_refs=cls._text_tuple(
                        loop["expressionRefs"], f"{label}.expressionRefs"
                    ),
                    short_term_gain=cls._text_value(
                        loop["shortTermGain"], f"{label}.shortTermGain"
                    ),
                    long_term_cost=cls._text_value(
                        loop["longTermCost"], f"{label}.longTermCost"
                    ),
                    flip_conditions=cls._text_value(
                        loop["flipConditions"], f"{label}.flipConditions"
                    ),
                    repair=cls._text_value(loop["repair"], f"{label}.repair"),
                    forbidden_shortcut=cls._text_value(
                        loop["forbiddenShortcut"], f"{label}.forbiddenShortcut"
                    ),
                )
            )
        return tuple(loops)

    @classmethod
    def _expression_pattern_tuple(cls, payload: object) -> tuple[ExpressionPattern, ...]:
        values = cls._list(payload, "expression.patterns")
        patterns: list[ExpressionPattern] = []
        for index, raw_pattern in enumerate(values):
            label = f"expression.patterns[{index}]"
            pattern = cls._object(raw_pattern, label)
            _require_exact_fields(pattern, cls._EXPRESSION_PATTERN_FIELDS_V5)
            patterns.append(
                ExpressionPattern(
                    id=cls._text(pattern["id"], f"{label}.id"),
                    description=cls._text(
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

    @classmethod
    def _reaction_rule(cls, raw_rule: object) -> ReactionRule:
        if not isinstance(raw_rule, dict):
            raise ValueError("reaction rule must be an object")
        _require_exact_fields(raw_rule, cls._REACTION_FIELDS)
        return ReactionRule(
            trigger=raw_rule["trigger"],
            appraisal=raw_rule["appraisal"],
            impulse=raw_rule["impulse"],
            expression=raw_rule["expression"],
            softening_conditions=tuple(raw_rule["softeningConditions"]),
            forbidden_shortcut=raw_rule["forbiddenShortcut"],
        )

    @classmethod
    def _stage_bullet_map(
        cls, payload: dict[str, Any]
    ) -> tuple[tuple[str, tuple[str, ...]], ...]:
        if not isinstance(payload, dict):
            raise ValueError("relationshipExpressionByStage must be an object")
        return tuple((stage, tuple(items)) for stage, items in payload.items())

    @classmethod
    def _stage_reaction_rule_map(
        cls, payload: dict[str, Any]
    ) -> tuple[tuple[str, tuple[ReactionRule, ...]], ...]:
        if not isinstance(payload, dict):
            raise ValueError("reactionRulesByStage must be an object")
        return tuple(
            (stage, tuple(cls._reaction_rule(raw_rule) for raw_rule in raw_rules))
            for stage, raw_rules in payload.items()
        )


def parse_persona(key: str, payload: dict[str, Any], digest: str) -> PersonaSpec | PersonaSpecV5:
    """저장소 중립 persona 파서 (설계 §8.1).

    `key`는 파일 adapter에서는 파일 stem, pg adapter에서는 `(kind, revision)`의 revision이다.
    "파일명 == payload revision" 검사를 여기 남기는 이유는, 그것이 DB 경로에서도 §14-4의 오타
    클래스를 막는 유일한 방어선이기 때문이다.
    """

    return PersonaParser.parse(key, payload, digest)
