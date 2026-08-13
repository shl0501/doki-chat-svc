from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from relationship_quest_chat.domain.chapter.contract import ChapterContract
from relationship_quest_chat.domain.prompting.models import SpeechLevel
from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV5
from relationship_quest_chat.domain.prompting.registry import ImmutableAssetChanged
from relationship_quest_chat.domain.relationship.models import Stage

RELATIONSHIP_PROFILE_SCHEMA_VERSION = "chapter-relationship-profile-v1"

_ROOT_FIELDS = frozenset(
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
_LOOP_MODIFIER_FIELDS = frozenset({"loopRef", "adjustments"})


@dataclass(frozen=True, slots=True)
class LoopModifier:
    loop_ref: str
    adjustments: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.loop_ref.strip():
            raise ValueError("loop modifier reference must not be empty")
        if not self.adjustments or any(not item.strip() for item in self.adjustments):
            raise ValueError("loop modifier adjustments must not be empty")


@dataclass(frozen=True, slots=True)
class ChapterRelationshipProfileSpec:
    schema_version: str
    profile_id: str
    revision: str
    persona_id: str
    chapter_id: str
    applies_to_stage: Stage
    entry_posture: tuple[str, ...]
    speech_level: SpeechLevel
    disclosure_ceiling: str
    affection_expression_ceiling: str
    initiative_policy: str
    enabled_loop_refs: tuple[str, ...]
    loop_modifiers: tuple[LoopModifier, ...]
    expression_delta: tuple[str, ...]
    source_digest: str

    def __post_init__(self) -> None:
        identity = (
            self.schema_version,
            self.profile_id,
            self.revision,
            self.persona_id,
            self.chapter_id,
            self.disclosure_ceiling,
            self.affection_expression_ceiling,
            self.initiative_policy,
            self.source_digest,
        )
        if any(not value.strip() for value in identity):
            raise ValueError("relationship profile text must not be empty")
        if self.schema_version != RELATIONSHIP_PROFILE_SCHEMA_VERSION:
            raise ValueError("unsupported relationship profile schema")
        _require_non_empty_texts(self.entry_posture, "entryPosture")
        _require_non_empty_texts(self.enabled_loop_refs, "enabledLoopRefs")
        _require_non_empty_texts(self.expression_delta, "expressionDelta")
        if len(self.enabled_loop_refs) != len(set(self.enabled_loop_refs)):
            raise ValueError("enabledLoopRefs must not contain duplicates")
        modifier_refs = tuple(modifier.loop_ref for modifier in self.loop_modifiers)
        if len(modifier_refs) != len(set(modifier_refs)):
            raise ValueError("loopModifiers must not contain duplicate loopRef values")
        disabled = sorted(set(modifier_refs) - set(self.enabled_loop_refs))
        if disabled:
            raise ValueError(f"loop modifier references disabled loops: {disabled}")

    def validate_for(
        self,
        *,
        persona: PersonaSpecV5,
        contract: ChapterContract,
    ) -> None:
        if self.persona_id != persona.persona_id:
            raise ValueError("relationship profile personaId differs from persona")
        if self.chapter_id != contract.chapter_id:
            raise ValueError("relationship profile chapterId differs from contract")
        if self.applies_to_stage is not contract.entry_stage:
            raise ValueError("relationship profile stage differs from contract entry stage")
        persona_loop_ids = {loop.id for loop in persona.relationship_behavior.loops}
        unknown = sorted(set(self.enabled_loop_refs) - persona_loop_ids)
        if unknown:
            raise ValueError(f"relationship profile references unknown persona loops: {unknown}")


class LocalRelationshipProfileRegistry:
    def __init__(self, directory: Path) -> None:
        self._directory = directory
        self._digests: dict[str, str] = {}

    def resolve(self, revision: str) -> ChapterRelationshipProfileSpec:
        payload, digest = _load_json(self._directory / f"{revision}.json")
        spec = parse_relationship_profile(revision, payload, digest)
        previous_digest = self._digests.setdefault(revision, digest)
        if previous_digest != digest:
            raise ImmutableAssetChanged(
                f"relationship profile {revision} changed after it was pinned"
            )
        return spec


def parse_relationship_profile(
    key: str, payload: dict[str, Any], digest: str
) -> ChapterRelationshipProfileSpec:
    """저장소 중립 관계 프로필 파서 (설계 §8.1)."""

    _require_exact_fields(payload, _ROOT_FIELDS, "relationship profile")
    if _text(payload["schemaVersion"], "schemaVersion") != RELATIONSHIP_PROFILE_SCHEMA_VERSION:
        raise ValueError("unsupported relationship profile schema")
    if _text(payload["revision"], "revision") != key:
        raise ValueError("relationship profile file name and revision differ")
    return ChapterRelationshipProfileSpec(
        schema_version=payload["schemaVersion"],
        profile_id=_text(payload["profileId"], "profileId"),
        revision=payload["revision"],
        persona_id=_text(payload["personaId"], "personaId"),
        chapter_id=_text(payload["chapterId"], "chapterId"),
        applies_to_stage=Stage(_text(payload["appliesToStage"], "appliesToStage")),
        entry_posture=_text_tuple(payload["entryPosture"], "entryPosture"),
        speech_level=SpeechLevel(_text(payload["speechLevel"], "speechLevel")),
        disclosure_ceiling=_text(payload["disclosureCeiling"], "disclosureCeiling"),
        affection_expression_ceiling=_text(
            payload["affectionExpressionCeiling"],
            "affectionExpressionCeiling",
        ),
        initiative_policy=_text(payload["initiativePolicy"], "initiativePolicy"),
        enabled_loop_refs=_text_tuple(payload["enabledLoopRefs"], "enabledLoopRefs"),
        loop_modifiers=tuple(
            _loop_modifier(value, f"loopModifiers[{index}]")
            for index, value in enumerate(_list(payload["loopModifiers"], "loopModifiers"))
        ),
        expression_delta=_text_tuple(payload["expressionDelta"], "expressionDelta"),
        source_digest=digest,
    )


def _loop_modifier(value: object, path: str) -> LoopModifier:
    payload = _object(value, path)
    _require_exact_fields(payload, _LOOP_MODIFIER_FIELDS, path)
    return LoopModifier(
        loop_ref=_text(payload["loopRef"], f"{path}.loopRef"),
        adjustments=_text_tuple(payload["adjustments"], f"{path}.adjustments"),
    )


def _load_json(path: Path) -> tuple[dict[str, Any], str]:
    raw = path.read_bytes()
    payload = json.loads(raw)
    return _object(payload, str(path)), hashlib.sha256(raw).hexdigest()


def _require_exact_fields(
    payload: dict[str, Any], expected: frozenset[str], path: str
) -> None:
    actual = frozenset(payload)
    if actual != expected:
        missing = sorted(expected - actual)
        unknown = sorted(actual - expected)
        raise ValueError(f"{path} fields differ; missing={missing}, unknown={unknown}")


def _object(value: object, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{path} must be an object")
    return value


def _list(value: object, path: str) -> list[object]:
    if not isinstance(value, list):
        raise ValueError(f"{path} must be a list")
    return value


def _text(value: object, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{path} must be non-empty text")
    return value


def _text_tuple(value: object, path: str) -> tuple[str, ...]:
    return tuple(_text(item, f"{path}[{index}]") for index, item in enumerate(_list(value, path)))


def _require_non_empty_texts(values: tuple[str, ...], path: str) -> None:
    if not values or any(not value.strip() for value in values):
        raise ValueError(f"{path} must contain non-empty text")


__all__ = [
    "RELATIONSHIP_PROFILE_SCHEMA_VERSION",
    "ChapterRelationshipProfileSpec",
    "LocalRelationshipProfileRegistry",
    "LoopModifier",
    "parse_relationship_profile",
]
