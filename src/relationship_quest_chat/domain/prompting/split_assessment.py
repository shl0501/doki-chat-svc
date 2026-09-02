"""r5 turn-assessor compile path and its contract/matrix rendering helpers.

Assessment never renders the writer author frame or reads `writer_register`; its only
knob is `assessor_vocabulary` (reason vocabulary v2/v3), which selects both the
response schema and the near-output reason/axis matrix.
"""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from relationship_quest_chat.domain.chapter.contract import ChapterContract
from relationship_quest_chat.domain.chapter.template_assets import ChapterPromptAssets
from relationship_quest_chat.domain.chapter.transcript import (
    SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
)
from relationship_quest_chat.domain.chapter_output_contracts import (
    FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA,
    FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V2,
    TURN_ASSESSMENT_JSON_SCHEMA,
    TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V2,
)
from relationship_quest_chat.domain.prompting.bundles import SplitPromptBundle
from relationship_quest_chat.domain.prompting.frame import PromptFrame
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV5
from relationship_quest_chat.domain.prompting.relationship_profiles import (
    ChapterRelationshipProfileSpec,
)
from relationship_quest_chat.domain.prompting.split_inputs import (
    AssessmentPromptInput,
    SplitCompiledPrompt,
    compiled_prompt,
    modular_metadata,
    resolve_modular_context,
)
from relationship_quest_chat.domain.prompting.split_writer import (
    MeetingContextFactResolver,
    character_context_messages,
)
from relationship_quest_chat.domain.relationship.models import RelationshipAxis
from relationship_quest_chat.domain.relationship.rules import (
    ReasonPolarity,
    RelationshipRuleSet,
)

# Anchor for the frame's shared reason prose inside the published assessor contract.
# The bundle owns the section headers, so the compiler inserts under this one instead
# of appending after the contract (which would land the prose past [TOPIC_EVIDENCE]).
_RELATIONSHIP_EVIDENCE_MARKER = "[RELATIONSHIP_EVIDENCE]\n"


def compile_assessment_prompt(
    *,
    frame: PromptFrame,
    bundle: SplitPromptBundle,
    assessor_vocabulary: str,
    persona: PersonaSpecV5,
    relationship_profile: ChapterRelationshipProfileSpec,
    prompt_input: AssessmentPromptInput,
    contract: ChapterContract,
    assets: ChapterPromptAssets,
    model_config_version: str,
    meeting_context_fact: MeetingContextFactResolver,
    carryover_policy: str = SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
    required_predecessors: tuple[UUID, ...] | None = None,
) -> SplitCompiledPrompt:
    context = resolve_modular_context(
        persona=persona,
        relationship_profile=relationship_profile,
        contract=contract,
        assets=assets,
        prompt_input=prompt_input,
        carryover_policy=carryover_policy,
        required_predecessors=required_predecessors,
    )
    response_schema = assessment_response_schema(
        contract.dialogue_policy_id,
        vocabulary=assessor_vocabulary,
    )
    # Must track `assessor_vocabulary`: the near-output matrix has to match the
    # published bundle's reason vocabulary, or the prompt would show two different
    # rule sets to the model.
    matrix_rules = (
        RelationshipRuleSet.v2() if assessor_vocabulary == "v3" else RelationshipRuleSet.bootstrap()
    )
    current_pair = json.dumps(
        {
            "characterDialogue": prompt_input.character_dialogue.strip(),
            "userMessage": prompt_input.current_user_message.strip(),
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    messages = (
        *character_context_messages(
            frame=frame,
            persona=persona,
            context=context,
            meeting_context=prompt_input.meeting_context,
            meeting_context_fact=meeting_context_fact,
        ),
        ChatMessage(
            ChatRole.SYSTEM,
            assessment_system_contract(frame, bundle.assessment.contract),
        ),
        *prompt_input.history,
        ChatMessage(
            ChatRole.USER,
            assessment_current_turn_text(current_pair, frame=frame, rules=matrix_rules),
        ),
    )
    return compiled_prompt(
        messages=messages,
        prompt_version=bundle.assessment.prompt_version,
        response_schema_version=bundle.assessment.response_schema_version,
        response_schema=response_schema,
        model_config_version=model_config_version,
        prompt_frame_revision=frame.revision,
        prompt_frame_digest=frame.source_digest,
        **modular_metadata(context, history=prompt_input.history),
    )


def assessment_response_schema(policy_id: str, *, vocabulary: str) -> dict[str, Any]:
    if policy_id == "first-date-v1":
        return (
            FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V2
            if vocabulary == "v3"
            else FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA
        )
    if policy_id in {"first-meeting-v1", "some-date-v1"}:
        return (
            TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V2
            if vocabulary == "v3"
            else TURN_ASSESSMENT_JSON_SCHEMA
        )
    raise ValueError(f"unsupported dialogue policy id: {policy_id}")


def assessment_system_contract(frame: PromptFrame, contract_text: str) -> str:
    """Assessor SYSTEM blob: bundle contract with frame semantics inlined, boundary.

    The shared reason prose is relationship-evidence guidance, so it has to sit
    under the contract's `[RELATIONSHIP_EVIDENCE]` header — appending it to the
    whole contract would push it past `[TOPIC_EVIDENCE]` and leave bundles whose
    local bullets all moved to the frame shipping an empty section header.

    A frame that authors no `reasonSemantics` must produce exactly the pre-slot
    string, so the empty case is skipped rather than joined as a blank part.
    """
    semantics = frame.assessment.reason_semantics
    if semantics.strip():
        contract_text = _inline_reason_semantics(contract_text, semantics)
    return contract_text + "\n\n" + frame.assessment.archive_boundary


def _inline_reason_semantics(contract_text: str, semantics: str) -> str:
    """Insert frame semantics right after the contract's relationship-evidence header.

    Fails loudly instead of appending: a contract without the anchor would silently
    serve the shared bullets under the wrong section.
    """
    marker = _RELATIONSHIP_EVIDENCE_MARKER
    index = contract_text.find(marker)
    if index < 0:
        raise ValueError(
            "assessor contract is missing the "
            f"{marker.strip()} header required to place frame reasonSemantics"
        )
    cut = index + len(marker)
    body = semantics if semantics.endswith("\n") else semantics + "\n"
    return contract_text[:cut] + body + contract_text[cut:]


def assessment_current_turn_text(
    current_pair: str,
    *,
    frame: PromptFrame,
    rules: RelationshipRuleSet | None = None,
) -> str:
    head = f"[CURRENT_COMMITTED_TURN]\n{current_pair}\n\n"
    tail = frame.assessment.current_turn_tail
    return (
        head
        + reason_axis_matrix(
            rules or RelationshipRuleSet.bootstrap(),
            intro=frame.assessment.reason_axis_matrix_intro,
        )
        + "\n\n"
        + tail
    )


def reason_axis_matrix(rules: RelationshipRuleSet, *, intro: str) -> str:
    axis_order = tuple(RelationshipAxis)
    lines = []
    for rule in rules.reason_rules:
        allowed = "|".join(axis.value for axis in axis_order if axis in rule.allowed_axes)
        forbidden = "|".join(axis.value for axis in axis_order if axis not in rule.allowed_axes)
        direction = "UP" if rule.polarity is ReasonPolarity.POSITIVE else "DOWN"
        lines.append(
            f"- {rule.code}: {direction}, 축은 {allowed}만 허용, "
            f"최대 {rule.max_magnitude.value}. 금지 축: {forbidden}."
        )
    return intro + "\n".join(lines)


__all__ = [
    "assessment_current_turn_text",
    "assessment_response_schema",
    "assessment_system_contract",
    "compile_assessment_prompt",
    "reason_axis_matrix",
]
