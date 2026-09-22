"""Immutable DB-backed split prompt bundle definitions."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from relationship_quest_chat.domain.content.locale_field import without_locale

SPLIT_PROMPT_BUNDLE_SCHEMA_VERSION = "split-prompt-bundle-v1"
SPLIT_PROMPT_BUNDLE_SCHEMA_VERSION_V2 = "split-prompt-bundle-v2"
SPLIT_PROMPT_BUNDLE_SCHEMA_VERSION_V3 = "split-prompt-bundle-v3"
_SCHEMA_VERSIONS = frozenset(
    {
        SPLIT_PROMPT_BUNDLE_SCHEMA_VERSION,
        SPLIT_PROMPT_BUNDLE_SCHEMA_VERSION_V2,
        SPLIT_PROMPT_BUNDLE_SCHEMA_VERSION_V3,
    }
)

# v1 번들(frameRevision 없음)이 컴파일되는 frame — 불변 revision id다. pointer가 아니므로
# "pin이 권위" 규율을 깨지 않는다. 내용은 v1 시절 파이썬 상수와 byte 동일하다.
LEGACY_IMPLICIT_FRAME_REVISION = "split-frame-r5-v1"

_ROOT_FIELDS = frozenset(
    {
        "schemaVersion",
        "splitPromptBundleRevision",
        "dialogue",
        "assessment",
        "finalDialogue",
        "compilerOptions",
    }
)
_ROOT_FIELDS_V2 = _ROOT_FIELDS | frozenset({"frameRevision"})
_ROLE_FIELDS = frozenset(
    {"promptVersion", "responseSchemaVersion", "modelConfigRevision", "contract"}
)
_DIALOGUE_OPTIONAL = frozenset({"turnBlock", "openingBlock"})
_ASSESSMENT_FIELDS = _ROLE_FIELDS | frozenset({"relationshipRuleSetVersion"})
_FINAL_FIELDS = _ROLE_FIELDS | frozenset({"responseFocus", "responseContexts"})
_COMPILER_FIELDS = frozenset({"writerRegister", "assessorVocabulary"})

# 추천 답변 role이 지키는 출력 스키마는 하나다(domain/reply_suggestions.py가 모델
# 스키마와 validator의 SSOT). 번들이 다른 버전을 적으면 모델이 받는 스키마와
# 실행기의 저장 계약이 어긋난다.
REPLY_SUGGESTION_RESPONSE_SCHEMA_VERSION = "reply-suggestions-v1"

# 어휘 라벨과 규칙표 이름은 숫자가 어긋난다: "v2" = 8코드 rule-set v1, "v3" = 13코드
# rule-set v2, "v4" = 22코드 rule-set v3. 이 표가 두 필드를 묶는 유일한 곳이다.
RULE_SET_VERSION_BY_ASSESSOR_VOCABULARY: dict[str, str] = {
    "v2": "relationship-rules-v1",
    "v3": "relationship-rules-v2",
    "v4": "relationship-rules-v3",
    # "v5"는 어휘가 아니라 wire가 바뀐 세대다 — 코드 22종은 v4와 같은 rule-set v3 그대로고,
    # 평가기가 축·방향·크기를 제안하지 않는 것만 다르다. 라벨이 규칙표 번호보다 둘 앞선다.
    "v5": "relationship-rules-v3",
}

# 어휘 라벨 → assessor 응답 스키마 버전. 22코드 어휘("v4")는 `turn-assessment-v2`로만
# 발행된다 — 스키마 상수(`chapter_output_contracts.*_VOCAB_V3`)가 그 버전을 박아 내보내므로
# 번들이 다른 버전을 적으면 모델이 받는 스키마와 저장 경로의 핀이 어긋난다.
RESPONSE_SCHEMA_VERSION_BY_ASSESSOR_VOCABULARY: dict[str, str] = {
    "v2": "turn-assessment-v1",
    "v3": "turn-assessment-v1",
    "v4": "turn-assessment-v2",
    "v5": "turn-assessment-v3",
}


class SplitPromptBundleError(ValueError):
    """An authored split prompt bundle violates its schema."""


@dataclass(frozen=True, slots=True)
class PromptRoleDefinition:
    prompt_version: str
    response_schema_version: str
    model_config_revision: str
    contract: str


@dataclass(frozen=True, slots=True)
class AssessmentPromptDefinition(PromptRoleDefinition):
    relationship_rule_set_version: str


@dataclass(frozen=True, slots=True)
class DialoguePromptDefinition(PromptRoleDefinition):
    #: FREE_CHAT 챕터가 frame의 normal/opening 턴 블록 대신 쓰는 챕터 소유 블록.
    turn_block: str | None = None
    opening_block: str | None = None


@dataclass(frozen=True, slots=True)
class FinalPromptDefinition(PromptRoleDefinition):
    response_focus: str | None
    response_contexts: tuple[tuple[str, str], ...]

    def response_context_for(self, act: str) -> str:
        try:
            return dict(self.response_contexts)[act]
        except KeyError as exc:
            raise SplitPromptBundleError(f"no final response context for act: {act}") from exc


@dataclass(frozen=True, slots=True)
class SplitPromptBundle:
    schema_version: str
    revision: str
    dialogue: DialoguePromptDefinition
    assessment: AssessmentPromptDefinition | None
    final_dialogue: FinalPromptDefinition | None
    writer_register: str
    assessor_vocabulary: str
    source_digest: str
    frame_revision: str | None
    #: split-prompt-bundle-v3의 선택 role. 없거나 null이면 추천 기능이 없다 —
    #: FREE_CHAT의 null assessment/finalDialogue 규칙과 독립이다.
    reply_suggestions: PromptRoleDefinition | None = None

    @property
    def effective_frame_revision(self) -> str:
        return self.frame_revision or LEGACY_IMPLICIT_FRAME_REVISION


def parse_split_prompt_bundle(key: str, payload: dict[str, Any], digest: str) -> SplitPromptBundle:
    payload = without_locale(payload)
    schema_version = payload.get("schemaVersion")
    if schema_version not in _SCHEMA_VERSIONS:
        raise SplitPromptBundleError(f"unsupported split prompt bundle schema: {schema_version}")
    is_v2 = schema_version == SPLIT_PROMPT_BUNDLE_SCHEMA_VERSION_V2
    is_v3 = schema_version == SPLIT_PROMPT_BUNDLE_SCHEMA_VERSION_V3
    expected_fields = _ROOT_FIELDS_V2 if is_v2 or is_v3 else _ROOT_FIELDS
    if "beatInstructions" in payload:
        # Migration compatibility only. Forced-beat instructions from older
        # bundles never enter the prompt model or compiler.
        expected_fields = expected_fields | {"beatInstructions"}
    if is_v3 and "replySuggestions" in payload:
        # 선택 필드다. v3에서도 값이 없거나 null이면 추천 기능이 없다.
        expected_fields = expected_fields | {"replySuggestions"}
    _exact(payload, expected_fields, "split_prompt_bundle")
    revision = _text(payload["splitPromptBundleRevision"], "splitPromptBundleRevision")
    if revision != key:
        raise SplitPromptBundleError("file name and splitPromptBundleRevision differ")
    dialogue = _object(payload["dialogue"], "dialogue")
    dialogue_expected = _ROLE_FIELDS | {k for k in _DIALOGUE_OPTIONAL if k in dialogue}
    _exact(dialogue, dialogue_expected, "dialogue")
    for name in _DIALOGUE_OPTIONAL:
        if name in dialogue and "{character_name}" not in _text(dialogue[name], f"dialogue.{name}"):
            raise SplitPromptBundleError(f"dialogue.{name} must contain {{character_name}}")

    assessment_raw = payload["assessment"]
    final_raw = payload["finalDialogue"]
    if (assessment_raw is None) != (final_raw is None):
        raise SplitPromptBundleError(
            "assessment and finalDialogue must both be null or both present"
        )
    if assessment_raw is None and not (is_v2 or is_v3):
        raise SplitPromptBundleError("null roles require split-prompt-bundle-v2")

    compiler = _object(payload["compilerOptions"], "compilerOptions")
    _exact(compiler, _COMPILER_FIELDS, "compilerOptions")
    assessor_vocabulary = _choice(
        compiler["assessorVocabulary"],
        "compilerOptions.assessorVocabulary",
        {"v2", "v3", "v4", "v5"},
    )

    assessment: AssessmentPromptDefinition | None = None
    final_dialogue: FinalPromptDefinition | None = None
    if assessment_raw is not None:
        assessment_obj = _object(assessment_raw, "assessment")
        final_obj = _object(final_raw, "finalDialogue")
        _exact(assessment_obj, _ASSESSMENT_FIELDS, "assessment")
        _exact(final_obj, _FINAL_FIELDS, "finalDialogue")
        response_contexts = _text_map(
            final_obj["responseContexts"], "finalDialogue.responseContexts"
        )
        rule_set_version = _text(
            assessment_obj["relationshipRuleSetVersion"], "assessment.relationshipRuleSetVersion"
        )
        expected_rule_set = RULE_SET_VERSION_BY_ASSESSOR_VOCABULARY[assessor_vocabulary]
        if rule_set_version != expected_rule_set:
            raise SplitPromptBundleError(
                f"assessment.relationshipRuleSetVersion {rule_set_version!r} does not pair with "
                f"compilerOptions.assessorVocabulary {assessor_vocabulary!r} "
                f"(expected {expected_rule_set!r})"
            )
        response_schema_version = _text(
            assessment_obj["responseSchemaVersion"], "assessment.responseSchemaVersion"
        )
        expected_schema = RESPONSE_SCHEMA_VERSION_BY_ASSESSOR_VOCABULARY[assessor_vocabulary]
        if response_schema_version != expected_schema:
            raise SplitPromptBundleError(
                f"assessment.responseSchemaVersion {response_schema_version!r} does not pair "
                f"with compilerOptions.assessorVocabulary {assessor_vocabulary!r} "
                f"(expected {expected_schema!r})"
            )
        assessment = AssessmentPromptDefinition(
            **_role_kwargs(assessment_obj, "assessment"),
            relationship_rule_set_version=rule_set_version,
        )
        final_dialogue = FinalPromptDefinition(
            **_role_kwargs(final_obj, "finalDialogue"),
            response_focus=_optional_text(
                final_obj["responseFocus"], "finalDialogue.responseFocus"
            ),
            response_contexts=response_contexts,
        )

    reply_suggestions: PromptRoleDefinition | None = None
    reply_raw = payload.get("replySuggestions")
    if reply_raw is not None:
        reply_obj = _object(reply_raw, "replySuggestions")
        _exact(reply_obj, _ROLE_FIELDS, "replySuggestions")
        reply_schema_version = _text(
            reply_obj["responseSchemaVersion"], "replySuggestions.responseSchemaVersion"
        )
        if reply_schema_version != REPLY_SUGGESTION_RESPONSE_SCHEMA_VERSION:
            raise SplitPromptBundleError(
                f"replySuggestions.responseSchemaVersion {reply_schema_version!r} must be "
                f"{REPLY_SUGGESTION_RESPONSE_SCHEMA_VERSION!r}"
            )
        reply_suggestions = PromptRoleDefinition(**_role_kwargs(reply_obj, "replySuggestions"))

    frame_revision = (
        _text(payload["frameRevision"], "frameRevision") if is_v2 or is_v3 else None
    )
    return SplitPromptBundle(
        schema_version=schema_version,
        revision=revision,
        dialogue=DialoguePromptDefinition(
            **_role_kwargs(dialogue, "dialogue"),
            turn_block=_optional_text(dialogue.get("turnBlock"), "dialogue.turnBlock"),
            opening_block=_optional_text(dialogue.get("openingBlock"), "dialogue.openingBlock"),
        ),
        assessment=assessment,
        final_dialogue=final_dialogue,
        writer_register=_choice(
            compiler["writerRegister"], "compilerOptions.writerRegister", {"v1", "v2", "v3"}
        ),
        assessor_vocabulary=assessor_vocabulary,
        source_digest=_text(digest, "digest"),
        frame_revision=frame_revision,
        reply_suggestions=reply_suggestions,
    )


def _role_kwargs(payload: dict[str, Any], path: str) -> dict[str, str]:
    return {
        "prompt_version": _text(payload["promptVersion"], f"{path}.promptVersion"),
        "response_schema_version": _text(
            payload["responseSchemaVersion"], f"{path}.responseSchemaVersion"
        ),
        "model_config_revision": _text(
            payload["modelConfigRevision"], f"{path}.modelConfigRevision"
        ),
        "contract": _text(payload["contract"], f"{path}.contract"),
    }


def _text_map(value: object, path: str) -> tuple[tuple[str, str], ...]:
    payload = _object(value, path)
    return tuple(
        (key, _text(item, f"{path}.{key}"))
        for key, item in sorted(payload.items())
        if _text(key, f"{path} key")
    )


def _choice(value: object, path: str, allowed: set[str]) -> str:
    result = _text(value, path)
    if result not in allowed:
        raise SplitPromptBundleError(f"unsupported {path}: {result}")
    return result


def _object(value: object, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise SplitPromptBundleError(f"{path} must be an object")
    return value


def _text(value: object, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise SplitPromptBundleError(f"{path} must be non-empty text")
    return value


def _optional_text(value: object, path: str) -> str | None:
    return None if value is None else _text(value, path)


def _exact(payload: dict[str, Any], expected: frozenset[str], path: str) -> None:
    actual = frozenset(payload)
    if actual != expected:
        raise SplitPromptBundleError(
            f"{path} fields differ; missing={sorted(expected - actual)}, "
            f"unknown={sorted(actual - expected)}"
        )


__all__ = [
    "LEGACY_IMPLICIT_FRAME_REVISION",
    "REPLY_SUGGESTION_RESPONSE_SCHEMA_VERSION",
    "RESPONSE_SCHEMA_VERSION_BY_ASSESSOR_VOCABULARY",
    "RULE_SET_VERSION_BY_ASSESSOR_VOCABULARY",
    "SPLIT_PROMPT_BUNDLE_SCHEMA_VERSION",
    "SPLIT_PROMPT_BUNDLE_SCHEMA_VERSION_V2",
    "SPLIT_PROMPT_BUNDLE_SCHEMA_VERSION_V3",
    "AssessmentPromptDefinition",
    "DialoguePromptDefinition",
    "FinalPromptDefinition",
    "PromptRoleDefinition",
    "SplitPromptBundle",
    "SplitPromptBundleError",
    "parse_split_prompt_bundle",
]
