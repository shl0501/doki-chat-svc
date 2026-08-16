"""Immutable DB-backed split prompt bundle definitions."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

SPLIT_PROMPT_BUNDLE_SCHEMA_VERSION = "split-prompt-bundle-v1"

_ROOT_FIELDS = frozenset(
    {
        "schemaVersion",
        "splitPromptBundleRevision",
        "dialogue",
        "assessment",
        "finalDialogue",
        "beatInstructions",
        "compilerOptions",
    }
)
_ROLE_FIELDS = frozenset(
    {"promptVersion", "responseSchemaVersion", "modelConfigRevision", "contract"}
)
_ASSESSMENT_FIELDS = _ROLE_FIELDS | frozenset({"relationshipRuleSetVersion"})
_FINAL_FIELDS = _ROLE_FIELDS | frozenset({"responseFocus", "responseContexts"})
_COMPILER_FIELDS = frozenset({"writerRegister", "assessorVocabulary"})

# 어휘 라벨과 규칙표 이름은 숫자가 어긋난다(`_r5_assessor_contract` docstring이 정본):
# "v2" = 8코드 rule-set v1, "v3" = 13코드 rule-set v2. 이 표가 두 필드를 묶는 유일한 곳이다.
RULE_SET_VERSION_BY_ASSESSOR_VOCABULARY: dict[str, str] = {
    "v2": "relationship-rules-v1",
    "v3": "relationship-rules-v2",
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
    dialogue: PromptRoleDefinition
    assessment: AssessmentPromptDefinition
    final_dialogue: FinalPromptDefinition
    beat_instructions: tuple[tuple[str, str], ...]
    writer_register: str
    assessor_vocabulary: str
    source_digest: str


def parse_split_prompt_bundle(key: str, payload: dict[str, Any], digest: str) -> SplitPromptBundle:
    _exact(payload, _ROOT_FIELDS, "split_prompt_bundle")
    if payload["schemaVersion"] != SPLIT_PROMPT_BUNDLE_SCHEMA_VERSION:
        raise SplitPromptBundleError(
            f"unsupported split prompt bundle schema: {payload['schemaVersion']}"
        )
    revision = _text(payload["splitPromptBundleRevision"], "splitPromptBundleRevision")
    if revision != key:
        raise SplitPromptBundleError("file name and splitPromptBundleRevision differ")
    dialogue = _object(payload["dialogue"], "dialogue")
    assessment = _object(payload["assessment"], "assessment")
    final = _object(payload["finalDialogue"], "finalDialogue")
    compiler = _object(payload["compilerOptions"], "compilerOptions")
    _exact(dialogue, _ROLE_FIELDS, "dialogue")
    _exact(assessment, _ASSESSMENT_FIELDS, "assessment")
    _exact(final, _FINAL_FIELDS, "finalDialogue")
    _exact(compiler, _COMPILER_FIELDS, "compilerOptions")
    response_contexts = _text_map(final["responseContexts"], "finalDialogue.responseContexts")
    beat_instructions = _text_map(payload["beatInstructions"], "beatInstructions")
    assessor_vocabulary = _choice(
        compiler["assessorVocabulary"], "compilerOptions.assessorVocabulary", {"v2", "v3"}
    )
    rule_set_version = _text(
        assessment["relationshipRuleSetVersion"], "assessment.relationshipRuleSetVersion"
    )
    expected_rule_set = RULE_SET_VERSION_BY_ASSESSOR_VOCABULARY[assessor_vocabulary]
    if rule_set_version != expected_rule_set:
        raise SplitPromptBundleError(
            f"assessment.relationshipRuleSetVersion {rule_set_version!r} does not pair with "
            f"compilerOptions.assessorVocabulary {assessor_vocabulary!r} "
            f"(expected {expected_rule_set!r})"
        )
    return SplitPromptBundle(
        schema_version=SPLIT_PROMPT_BUNDLE_SCHEMA_VERSION,
        revision=revision,
        dialogue=_role(dialogue, "dialogue"),
        assessment=AssessmentPromptDefinition(
            **_role_kwargs(assessment, "assessment"),
            relationship_rule_set_version=rule_set_version,
        ),
        final_dialogue=FinalPromptDefinition(
            **_role_kwargs(final, "finalDialogue"),
            response_focus=_optional_text(final["responseFocus"], "finalDialogue.responseFocus"),
            response_contexts=response_contexts,
        ),
        beat_instructions=beat_instructions,
        writer_register=_choice(
            compiler["writerRegister"], "compilerOptions.writerRegister", {"v1", "v2"}
        ),
        assessor_vocabulary=assessor_vocabulary,
        source_digest=_text(digest, "digest"),
    )


def _role(payload: dict[str, Any], path: str) -> PromptRoleDefinition:
    return PromptRoleDefinition(**_role_kwargs(payload, path))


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
    "RULE_SET_VERSION_BY_ASSESSOR_VOCABULARY",
    "SPLIT_PROMPT_BUNDLE_SCHEMA_VERSION",
    "AssessmentPromptDefinition",
    "FinalPromptDefinition",
    "PromptRoleDefinition",
    "SplitPromptBundle",
    "SplitPromptBundleError",
    "parse_split_prompt_bundle",
]
