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

    def resolve(self, revision: str) -> PersonaSpec:
        path = self._directory / f"{revision}.json"
        payload, digest = _load_json(path)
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
