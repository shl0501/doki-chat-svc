from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from relationship_quest_chat.domain.chapter.contract import ChapterContract
from relationship_quest_chat.domain.content.locale_field import without_locale
from relationship_quest_chat.domain.prompting.models import SpeechLevel
from relationship_quest_chat.domain.prompting.modular_models import R5Persona, persona_loops
from relationship_quest_chat.domain.relationship.models import Stage
from relationship_quest_chat.domain.relationship.mood import MoodStep

RELATIONSHIP_PROFILE_SCHEMA_VERSION = "chapter-relationship-profile-v2"
#: 고정 공개·애정 한도 대신 매 턴 움직이는 지금 마음을 싣는 스키마(2026-09-25).
RELATIONSHIP_PROFILE_SCHEMA_VERSION_V3 = "chapter-relationship-profile-v3"
RELATIONSHIP_PROFILE_SCHEMA_VERSIONS = frozenset(
    {RELATIONSHIP_PROFILE_SCHEMA_VERSION, RELATIONSHIP_PROFILE_SCHEMA_VERSION_V3}
)

_COMMON_ROOT_FIELDS = frozenset(
    {
        "schemaVersion",
        "profileId",
        "revision",
        "personaId",
        "chapterId",
        "appliesToStage",
        "entryPosture",
        "addresseeStance",
        "speechLevel",
        "initiativePolicy",
        "enabledLoopRefs",
        "loopModifiers",
        "expressionDelta",
    }
)
_ROOT_FIELDS = _COMMON_ROOT_FIELDS | {"disclosureCeiling", "affectionExpressionCeiling"}
_ROOT_FIELDS_V3 = _COMMON_ROOT_FIELDS | {
    "sceneWant",
    "presenceReason",
    "speakingWay",
    "moodRange",
    "trustedStory",
}
_MOOD_RANGE_FIELDS = frozenset({"down", "start", "middle", "top"})
_LOOP_MODIFIER_FIELDS = frozenset({"loopRef", "adjustments"})


@dataclass(frozen=True, slots=True)
class MoodRange:
    """챕터 안에서 지금 마음이 움직이는 범위. 문장마다 캐릭터 이름을 넣어 저작한다.

    `start`만 있으면 단계가 움직이지 않는 챕터(게이트 없는 자유 통화)용이다. 공략도
    게이트가 있는 챕터는 네 단계를 모두 가져야 한다(`validate_for`).
    """

    start: str
    down: str | None = None
    middle: str | None = None
    top: str | None = None

    def __post_init__(self) -> None:
        texts = (self.start, self.down, self.middle, self.top)
        if any(value is not None and not value.strip() for value in texts):
            raise ValueError("moodRange text must not be empty")

    @property
    def complete(self) -> bool:
        return None not in (self.down, self.middle, self.top)

    def text(self, step: MoodStep | None) -> str:
        by_step = {
            MoodStep.DOWN: self.down,
            MoodStep.START: self.start,
            MoodStep.MIDDLE: self.middle,
            MoodStep.TOP: self.top,
        }
        return by_step.get(step or MoodStep.START) or self.start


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
    chapter_key: str
    applies_to_stage: Stage
    entry_posture: tuple[str, ...]
    addressee_stance: str
    speech_level: SpeechLevel
    #: v2만 갖는다. v3에서는 지금 마음(mood_range)이 이 두 한도를 대체한다.
    disclosure_ceiling: str | None
    affection_expression_ceiling: str | None
    initiative_policy: str
    enabled_loop_refs: tuple[str, ...]
    loop_modifiers: tuple[LoopModifier, ...]
    expression_delta: tuple[str, ...]
    source_digest: str
    scene_want: str | None = None
    presence_reason: str | None = None
    speaking_way: str | None = None
    mood_range: MoodRange | None = None
    trusted_story: str | None = None

    def __post_init__(self) -> None:
        identity = (
            self.schema_version,
            self.profile_id,
            self.revision,
            self.persona_id,
            self.chapter_key,
            self.initiative_policy,
            self.source_digest,
        )
        if any(not value.strip() for value in identity):
            raise ValueError("relationship profile text must not be empty")
        if self.schema_version not in RELATIONSHIP_PROFILE_SCHEMA_VERSIONS:
            raise ValueError("unsupported relationship profile schema")
        ceilings = (self.disclosure_ceiling, self.affection_expression_ceiling)
        mood_texts = (self.scene_want, self.presence_reason, self.speaking_way)
        if self.schema_version == RELATIONSHIP_PROFILE_SCHEMA_VERSION:
            if any(value is None or not value.strip() for value in ceilings):
                raise ValueError("relationship profile text must not be empty")
            if any(value is not None for value in (*mood_texts, self.mood_range)):
                raise ValueError("v2 relationship profile cannot carry mood fields")
        else:
            if any(value is not None for value in ceilings):
                raise ValueError("v3 relationship profile replaces the fixed ceilings")
            if any(value is None or not value.strip() for value in mood_texts):
                raise ValueError(
                    "v3 relationship profile needs sceneWant, presenceReason, speakingWay"
                )
            if self.mood_range is None:
                raise ValueError("v3 relationship profile needs moodRange")
        if self.trusted_story is not None and not self.trusted_story.strip():
            raise ValueError("trustedStory must be null or non-empty text")
        _require_non_empty_texts(self.entry_posture, "entryPosture")
        # 행동 loop는 v39 이후 대사 wire에 들어가지 않는다(K6·K51). loop가 없는 v6 persona와
        # 짝지을 관계 설정은 빈 목록을 쓴다. 비어 있지 않다면 각 항목은 텍스트여야 한다.
        if any(not value.strip() for value in self.enabled_loop_refs):
            raise ValueError("enabledLoopRefs must contain non-empty text")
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
        persona: R5Persona,
        contract: ChapterContract,
    ) -> None:
        if self.persona_id != persona.persona_id:
            raise ValueError("relationship profile personaId differs from persona")
        if self.chapter_key != contract.chapter_key:
            raise ValueError("relationship profile chapterId differs from contract")
        if self.applies_to_stage is not contract.entry_stage:
            raise ValueError("relationship profile stage differs from contract entry stage")
        gated = contract.gate_table is not None and contract.gate_table.affinity is not None
        if gated and self.mood_range is not None and not self.mood_range.complete:
            raise ValueError("affinity-gated chapter needs all four moodRange steps")
        persona_loop_ids = {loop.id for loop in persona_loops(persona)}
        unknown = sorted(set(self.enabled_loop_refs) - persona_loop_ids)
        if unknown:
            raise ValueError(f"relationship profile references unknown persona loops: {unknown}")


def parse_relationship_profile(
    key: str, payload: dict[str, Any], digest: str
) -> ChapterRelationshipProfileSpec:
    """저장소 중립 관계 프로필 파서 (설계 §8.1)."""
    payload = without_locale(payload)

    schema_version = _text(payload.get("schemaVersion"), "schemaVersion")
    if schema_version not in RELATIONSHIP_PROFILE_SCHEMA_VERSIONS:
        raise ValueError("unsupported relationship profile schema")
    v3 = schema_version == RELATIONSHIP_PROFILE_SCHEMA_VERSION_V3
    _require_exact_fields(payload, _ROOT_FIELDS_V3 if v3 else _ROOT_FIELDS, "relationship profile")
    if _text(payload["revision"], "revision") != key:
        raise ValueError("relationship profile file name and revision differ")
    if v3:
        version_fields: dict[str, Any] = dict(
            disclosure_ceiling=None,
            affection_expression_ceiling=None,
            scene_want=_text(payload["sceneWant"], "sceneWant"),
            presence_reason=_text(payload["presenceReason"], "presenceReason"),
            speaking_way=_text(payload["speakingWay"], "speakingWay"),
            mood_range=_mood_range(payload["moodRange"]),
            trusted_story=(
                None
                if payload["trustedStory"] is None
                else _text(payload["trustedStory"], "trustedStory")
            ),
        )
    else:
        version_fields = dict(
            disclosure_ceiling=_text(payload["disclosureCeiling"], "disclosureCeiling"),
            affection_expression_ceiling=_text(
                payload["affectionExpressionCeiling"],
                "affectionExpressionCeiling",
            ),
        )
    return ChapterRelationshipProfileSpec(
        schema_version=schema_version,
        profile_id=_text(payload["profileId"], "profileId"),
        revision=payload["revision"],
        persona_id=_text(payload["personaId"], "personaId"),
        chapter_key=_text(payload["chapterId"], "chapterId"),
        applies_to_stage=Stage(_text(payload["appliesToStage"], "appliesToStage")),
        entry_posture=_text_tuple(payload["entryPosture"], "entryPosture"),
        addressee_stance=_text(payload["addresseeStance"], "addresseeStance"),
        speech_level=SpeechLevel(_text(payload["speechLevel"], "speechLevel")),
        initiative_policy=_text(payload["initiativePolicy"], "initiativePolicy"),
        enabled_loop_refs=_text_tuple(payload["enabledLoopRefs"], "enabledLoopRefs"),
        loop_modifiers=tuple(
            _loop_modifier(value, f"loopModifiers[{index}]")
            for index, value in enumerate(_list(payload["loopModifiers"], "loopModifiers"))
        ),
        expression_delta=_text_tuple(payload["expressionDelta"], "expressionDelta"),
        source_digest=digest,
        **version_fields,
    )


def _mood_range(value: object) -> MoodRange:
    payload = _object(value, "moodRange")
    unknown = sorted(set(payload) - _MOOD_RANGE_FIELDS)
    if unknown or "start" not in payload:
        raise ValueError(f"moodRange needs start and only {sorted(_MOOD_RANGE_FIELDS)}")
    optional = {
        key: _text(payload[key], f"moodRange.{key}")
        for key in ("down", "middle", "top")
        if key in payload
    }
    if optional and len(optional) != 3:
        raise ValueError("moodRange must have only start or all four steps")
    return MoodRange(start=_text(payload["start"], "moodRange.start"), **optional)


def _loop_modifier(value: object, path: str) -> LoopModifier:
    payload = _object(value, path)
    _require_exact_fields(payload, _LOOP_MODIFIER_FIELDS, path)
    return LoopModifier(
        loop_ref=_text(payload["loopRef"], f"{path}.loopRef"),
        adjustments=_text_tuple(payload["adjustments"], f"{path}.adjustments"),
    )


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
    "RELATIONSHIP_PROFILE_SCHEMA_VERSIONS",
    "RELATIONSHIP_PROFILE_SCHEMA_VERSION_V3",
    "ChapterRelationshipProfileSpec",
    "LoopModifier",
    "MoodRange",
    "parse_relationship_profile",
]
