"""Immutable DB-backed prompt frame — the shared prose blocks of the r5 split wire.

문장은 여기(콘텐츠), 라벨·메시지 순서·파생표(REASON_AXIS_MATRIX 행)·JSON 스키마는 코드다
(docs/superpowers/specs/2026-08-19-prompt-code-separation-design.md §3.3).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

PROMPT_FRAME_SCHEMA_VERSION = "prompt-frame-v1"
PROMPT_FRAME_SCHEMA_VERSION_V2 = "prompt-frame-v2"
PROMPT_FRAME_SCHEMA_VERSIONS = frozenset(
    {PROMPT_FRAME_SCHEMA_VERSION, PROMPT_FRAME_SCHEMA_VERSION_V2}
)

TERMINAL_ACTIONS = ("USER_PROPOSE_ACTIVITY", "USER_CONFIRM_MUTUAL_INTEREST", "USER_CONFESS")

_ROOT_FIELDS = frozenset(
    {
        "schemaVersion",
        "promptFrameRevision",
        "writer",
        "context",
        "assessment",
        "finalDialogue",
        "repair",
        "userFinalMessage",
    }
)
_WRITER_FIELDS = frozenset(
    {
        "authorFrame",
        "acceptance",
        "spokenRegisterNorm",
        "partnerNameBlock",
        "loopApplicationRules",
        "dialogueOutputContract",
        "normalTurnBlock",
    }
)
_WRITER_FIELDS_V2 = _WRITER_FIELDS | {"openingTurnBlock"}
_ACCEPTANCE_FIELDS = frozenset({"author", "service", "output"})
_CONTEXT_FIELDS = frozenset({"pastToCurrentRules"})
_ASSESSMENT_FIELDS = frozenset({"archiveBoundary", "reasonAxisMatrixIntro", "currentTurnTail"})
_ASSESSMENT_OPTIONAL = frozenset({"reasonSemantics"})
_FINAL_FIELDS = frozenset(
    {"loopPriority", "outputContract", "responseFocusTemplate", "writeFinalTurn"}
)
_REPAIR_FIELDS = frozenset({"oneShotOutputRepair"})
_USER_FINAL_FIELDS = frozenset(
    {"system", "userTemplate", "repair", "actionInstructions", "defaultActivityDisplayName"}
)

# 필드 경로 → (필수 플레이스홀더, 허용 플레이스홀더). 표에 없는 필드는 중괄호 금지.
PLACEHOLDERS: dict[str, tuple[frozenset[str], frozenset[str]]] = {
    "writer.authorFrame": (frozenset({"character_name"}), frozenset({"character_name"})),
    "writer.normalTurnBlock": (frozenset({"character_name"}), frozenset({"character_name"})),
    "writer.openingTurnBlock": (frozenset({"character_name"}), frozenset({"character_name"})),
    "writer.partnerNameBlock": (
        frozenset({"user_display_name"}),
        frozenset({"user_display_name"}),
    ),
    "writer.dialogueOutputContract": (
        frozenset({"schema_version"}),
        frozenset({"schema_version"}),
    ),
    "finalDialogue.outputContract": (
        frozenset({"schema_version", "required_act", "character_name"}),
        frozenset({"schema_version", "required_act", "character_name"}),
    ),
    "finalDialogue.responseFocusTemplate": (
        frozenset({"response_focus"}),
        frozenset({"response_focus"}),
    ),
    "repair.oneShotOutputRepair": (
        frozenset({"codes", "violation_details"}),
        frozenset({"codes", "violation_details"}),
    ),
    "userFinalMessage.userTemplate": (
        frozenset({"character_display_name", "action_instruction", "transcript_json"}),
        frozenset({"character_display_name", "action_instruction", "transcript_json"}),
    ),
    "userFinalMessage.actionInstructions.USER_PROPOSE_ACTIVITY": (
        frozenset({"character_display_name"}),
        frozenset({"character_display_name", "activity_display_name"}),
    ),
    "userFinalMessage.actionInstructions.USER_CONFIRM_MUTUAL_INTEREST": (
        frozenset({"character_display_name"}),
        frozenset({"character_display_name"}),
    ),
    "userFinalMessage.actionInstructions.USER_CONFESS": (
        frozenset({"character_display_name"}),
        frozenset({"character_display_name"}),
    ),
}

_PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")


class PromptFrameError(ValueError):
    """An authored prompt frame violates its schema."""


@dataclass(frozen=True, slots=True)
class WriterFrame:
    author_frame: str
    author_acceptance: str
    service_acceptance: str
    output_acceptance: str
    spoken_register_norm: str
    partner_name_block: str
    loop_application_rules: str
    dialogue_output_contract: str
    normal_turn_block: str
    opening_turn_block: str | None


@dataclass(frozen=True, slots=True)
class ContextFrame:
    past_to_current_rules: str


@dataclass(frozen=True, slots=True)
class AssessmentFrame:
    archive_boundary: str
    reason_axis_matrix_intro: str
    current_turn_tail: str
    reason_semantics: str


@dataclass(frozen=True, slots=True)
class FinalFrame:
    loop_priority: str
    output_contract: str
    response_focus_template: str
    write_final_turn: str


@dataclass(frozen=True, slots=True)
class RepairFrame:
    one_shot_output_repair: str


@dataclass(frozen=True, slots=True)
class UserFinalMessageFrame:
    system: str
    user_template: str
    repair: str
    action_instructions: tuple[tuple[str, str], ...]
    default_activity_display_name: str

    def action_instruction_for(self, action: str) -> str:
        try:
            return dict(self.action_instructions)[action]
        except KeyError as exc:
            raise PromptFrameError(f"no action instruction for terminal action: {action}") from exc


@dataclass(frozen=True, slots=True)
class PromptFrame:
    schema_version: str
    revision: str
    source_digest: str
    writer: WriterFrame
    context: ContextFrame
    assessment: AssessmentFrame
    final_dialogue: FinalFrame
    repair: RepairFrame
    user_final_message: UserFinalMessageFrame


def parse_prompt_frame(key: str, payload: dict[str, Any], digest: str) -> PromptFrame:
    _exact(payload, _ROOT_FIELDS, "prompt_frame")
    schema_version = _text(payload["schemaVersion"], "schemaVersion")
    if schema_version not in PROMPT_FRAME_SCHEMA_VERSIONS:
        raise PromptFrameError(f"unsupported prompt frame schema: {schema_version}")
    revision = _text(payload["promptFrameRevision"], "promptFrameRevision")
    if revision != key:
        raise PromptFrameError("file name and promptFrameRevision differ")
    writer = _object(payload["writer"], "writer")
    writer_fields = (
        _WRITER_FIELDS_V2 if schema_version == PROMPT_FRAME_SCHEMA_VERSION_V2 else _WRITER_FIELDS
    )
    _exact(writer, writer_fields, "writer")
    acceptance = _object(writer["acceptance"], "writer.acceptance")
    _exact(acceptance, _ACCEPTANCE_FIELDS, "writer.acceptance")
    context = _object(payload["context"], "context")
    _exact(context, _CONTEXT_FIELDS, "context")
    assessment = _object(payload["assessment"], "assessment")
    _exact_with_optional(assessment, _ASSESSMENT_FIELDS, _ASSESSMENT_OPTIONAL, "assessment")
    final = _object(payload["finalDialogue"], "finalDialogue")
    _exact(final, _FINAL_FIELDS, "finalDialogue")
    repair = _object(payload["repair"], "repair")
    _exact(repair, _REPAIR_FIELDS, "repair")
    user_final = _object(payload["userFinalMessage"], "userFinalMessage")
    _exact(user_final, _USER_FINAL_FIELDS, "userFinalMessage")
    actions = _object(user_final["actionInstructions"], "userFinalMessage.actionInstructions")
    if set(actions) != set(TERMINAL_ACTIONS):
        raise PromptFrameError(
            "userFinalMessage.actionInstructions must cover exactly "
            f"{sorted(TERMINAL_ACTIONS)}; got {sorted(actions)}"
        )

    def field(container: dict[str, Any], name: str, path: str) -> str:
        return _validated_text(container[name], path)

    reason_axis_matrix_intro = field(
        assessment, "reasonAxisMatrixIntro", "assessment.reasonAxisMatrixIntro"
    )
    if not reason_axis_matrix_intro.endswith("\n"):
        # `reason_axis_matrix` in split.py concatenates `intro + "\n".join(rows)` with no
        # separator of its own — a missing trailing newline glues the intro onto the first row.
        raise PromptFrameError('assessment.reasonAxisMatrixIntro must end with "\\n"')

    return PromptFrame(
        schema_version=schema_version,
        revision=revision,
        source_digest=_text(digest, "digest"),
        writer=WriterFrame(
            author_frame=field(writer, "authorFrame", "writer.authorFrame"),
            author_acceptance=field(acceptance, "author", "writer.acceptance.author"),
            service_acceptance=field(acceptance, "service", "writer.acceptance.service"),
            output_acceptance=field(acceptance, "output", "writer.acceptance.output"),
            spoken_register_norm=field(writer, "spokenRegisterNorm", "writer.spokenRegisterNorm"),
            partner_name_block=field(writer, "partnerNameBlock", "writer.partnerNameBlock"),
            loop_application_rules=field(
                writer, "loopApplicationRules", "writer.loopApplicationRules"
            ),
            dialogue_output_contract=field(
                writer, "dialogueOutputContract", "writer.dialogueOutputContract"
            ),
            normal_turn_block=field(writer, "normalTurnBlock", "writer.normalTurnBlock"),
            opening_turn_block=(
                field(writer, "openingTurnBlock", "writer.openingTurnBlock")
                if schema_version == PROMPT_FRAME_SCHEMA_VERSION_V2
                else None
            ),
        ),
        context=ContextFrame(
            past_to_current_rules=field(context, "pastToCurrentRules", "context.pastToCurrentRules")
        ),
        assessment=AssessmentFrame(
            archive_boundary=field(assessment, "archiveBoundary", "assessment.archiveBoundary"),
            reason_axis_matrix_intro=reason_axis_matrix_intro,
            current_turn_tail=field(assessment, "currentTurnTail", "assessment.currentTurnTail"),
            reason_semantics=field(assessment, "reasonSemantics", "assessment.reasonSemantics")
            if "reasonSemantics" in assessment
            else "",
        ),
        final_dialogue=FinalFrame(
            loop_priority=field(final, "loopPriority", "finalDialogue.loopPriority"),
            output_contract=field(final, "outputContract", "finalDialogue.outputContract"),
            response_focus_template=field(
                final, "responseFocusTemplate", "finalDialogue.responseFocusTemplate"
            ),
            write_final_turn=field(final, "writeFinalTurn", "finalDialogue.writeFinalTurn"),
        ),
        repair=RepairFrame(
            one_shot_output_repair=field(
                repair, "oneShotOutputRepair", "repair.oneShotOutputRepair"
            )
        ),
        user_final_message=UserFinalMessageFrame(
            system=field(user_final, "system", "userFinalMessage.system"),
            user_template=field(user_final, "userTemplate", "userFinalMessage.userTemplate"),
            repair=field(user_final, "repair", "userFinalMessage.repair"),
            action_instructions=tuple(
                (
                    action,
                    _validated_text(
                        actions[action], f"userFinalMessage.actionInstructions.{action}"
                    ),
                )
                for action in TERMINAL_ACTIONS
            ),
            default_activity_display_name=field(
                user_final,
                "defaultActivityDisplayName",
                "userFinalMessage.defaultActivityDisplayName",
            ),
        ),
    )


def render_field(template: str, **values: str) -> str:
    """Substitute exactly the declared `{name}` tokens; braces inside values stay literal."""

    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in values:
            raise PromptFrameError(f"unresolved placeholder: {name}")
        return values[name]

    return _PLACEHOLDER.sub(replace, template)


def _validated_text(value: object, path: str) -> str:
    text = _text(value, path)
    required, allowed = PLACEHOLDERS.get(path, (frozenset(), frozenset()))
    names = set(_PLACEHOLDER.findall(text))
    unknown = names - allowed
    if unknown:
        raise PromptFrameError(f"{path} has unknown placeholder(s): {sorted(unknown)}")
    missing = required - names
    if missing:
        raise PromptFrameError(f"{path} is missing required placeholder(s): {sorted(missing)}")
    stripped = _PLACEHOLDER.sub("", text)
    if "{" in stripped or "}" in stripped:
        raise PromptFrameError(f"{path} contains a stray brace")
    return text


def _object(value: object, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise PromptFrameError(f"{path} must be an object")
    return value


def _text(value: object, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PromptFrameError(f"{path} must be non-empty text")
    return value


def _exact(payload: dict[str, Any], expected: frozenset[str], path: str) -> None:
    actual = frozenset(payload)
    if actual != expected:
        raise PromptFrameError(
            f"{path} fields differ; missing={sorted(expected - actual)}, "
            f"unknown={sorted(actual - expected)}"
        )


def _exact_with_optional(
    payload: dict[str, Any], required: frozenset[str], optional: frozenset[str], path: str
) -> None:
    actual = frozenset(payload)
    missing = required - actual
    unknown = actual - required - optional
    if missing or unknown:
        raise PromptFrameError(
            f"{path} fields differ; missing={sorted(missing)}, unknown={sorted(unknown)}"
        )


__all__ = [
    "PLACEHOLDERS",
    "PROMPT_FRAME_SCHEMA_VERSION",
    "PROMPT_FRAME_SCHEMA_VERSION_V2",
    "PROMPT_FRAME_SCHEMA_VERSIONS",
    "TERMINAL_ACTIONS",
    "AssessmentFrame",
    "ContextFrame",
    "FinalFrame",
    "PromptFrame",
    "PromptFrameError",
    "RepairFrame",
    "UserFinalMessageFrame",
    "WriterFrame",
    "parse_prompt_frame",
    "render_field",
]
