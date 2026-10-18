"""r5 turn-assessor compile path and its contract/matrix rendering helpers.

Assessment never renders the writer author frame or reads `writer_register`; its only
knob is `assessor_vocabulary` (reason vocabulary v2/v3/v4), which selects both the
response schema and the near-output reason/axis matrix. The label is one ahead of the
rule-set number it selects — see `bundles.RULE_SET_VERSION_BY_ASSESSOR_VOCABULARY`.
"""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from relationship_quest_chat.domain.chapter.contract import ChapterContract
from relationship_quest_chat.domain.chapter.models import MeetingContext
from relationship_quest_chat.domain.chapter.template_assets import ChapterPromptAssets
from relationship_quest_chat.domain.chapter.transcript import (
    SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
)
from relationship_quest_chat.domain.chapter_output_contracts import (
    FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA,
    FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V2,
    FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V3,
    FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V4,
    TURN_ASSESSMENT_JSON_SCHEMA,
    TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V2,
    TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V3,
    TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V4,
)
from relationship_quest_chat.domain.prompting.bundles import SplitPromptBundle
from relationship_quest_chat.domain.prompting.frame import (
    PromptFrame,
    prompt_scene_label,
    render_field,
)
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.modular_frames import ResolvedCharacterContext
from relationship_quest_chat.domain.prompting.modular_models import R5Persona
from relationship_quest_chat.domain.prompting.policy import (
    meeting_context_fact as legacy_meeting_context_fact,
)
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

# 어휘 라벨 → 매트릭스에 렌더할 규칙표. `assessment_response_schema`가 고르는 스키마와
# 반드시 같은 세대여야 프롬프트가 모델에게 두 벌의 규칙을 보여주지 않는다.
_MATRIX_RULES_BY_VOCABULARY = {
    "v2": RelationshipRuleSet.bootstrap,
    "v3": RelationshipRuleSet.v2,
    "v4": RelationshipRuleSet.v3,
    # 축 없는 세대. 어휘는 v4와 같은 22종이고 wire만 줄었으므로 규칙표도 같다.
    "v5": RelationshipRuleSet.v3,
}

# 평가기에게 축을 보여 주지 않는 어휘. 이 세대에서는 축 표 대신 코드와 극성만 렌더한다 —
# 축을 모르는 평가기는 축을 제안할 수 없고, 그것이 이 세대의 목적이다.
_AXIS_FREE_VOCABULARIES = frozenset({"v5"})


def compile_assessment_prompt(
    *,
    frame: PromptFrame,
    bundle: SplitPromptBundle,
    assessor_vocabulary: str,
    persona: R5Persona,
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
    matrix_rules = _MATRIX_RULES_BY_VOCABULARY[assessor_vocabulary]()
    pair_fields: dict[str, str] = {"userMessage": prompt_input.current_user_message.strip()}
    if prompt_input.character_dialogue is not None:
        pair_fields["characterDialogue"] = prompt_input.character_dialogue.strip()
    # sort_keys=True라서 두 키가 모두 있을 때의 출력은 기존과 바이트 동일하다.
    current_pair = json.dumps(pair_fields, ensure_ascii=False, sort_keys=True)
    if frame.assessment.context_mode == "scene":
        context_messages: tuple[ChatMessage, ...] = (
            ChatMessage(
                ChatRole.SYSTEM,
                assessment_scene_context(
                    frame=frame,
                    context=context,
                    meeting_context=prompt_input.meeting_context,
                    meeting_context_fact_override=meeting_context_fact(
                        prompt_input.meeting_context
                    ),
                ),
            ),
        )
    else:
        context_messages = character_context_messages(
            frame=frame,
            persona=persona,
            context=context,
            meeting_context=prompt_input.meeting_context,
            meeting_context_fact=meeting_context_fact,
        )
    messages = (
        *context_messages,
        ChatMessage(
            ChatRole.SYSTEM,
            prompt_scene_label(
                context.contract.chapter_key,
                context.contract.scene_key,
                assessment_system_contract(frame, bundle.assessment.contract),
            ),
        ),
        *prompt_input.history,
        ChatMessage(
            ChatRole.USER,
            assessment_current_turn_text(
                current_pair,
                frame=frame,
                rules=matrix_rules,
                vocabulary=assessor_vocabulary,
            ),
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


def assessment_scene_context(
    *,
    frame: PromptFrame,
    context: ResolvedCharacterContext,
    meeting_context: MeetingContext | None,
    meeting_context_fact_override: str | None,
) -> str:
    """The `scene` context block: what a behavior classifier needs and nothing else.

    Renders the actor name (to read the transcript), chapter/scene/stage, the authored
    meeting-context line, scene facts, scene boundaries, and the chapter's prerequisite
    topic event. Persona canon, behavior loops, the relationship profile prose, and
    prior-chapter references are deliberately absent: the assessor classifies what the
    user did, and how much this character cares is the weight table's job.
    """
    templates = frame.context.character_context
    lines = [
        f"actor={context.persona.display_name}",
        render_field(
            templates.current_scene,
            chapter_id=prompt_scene_label(
                context.contract.chapter_key,
                context.contract.scene_key,
                context.contract.chapter_key,
            ),
            scene_key=context.contract.scene_key,
        ),
        f"stage={context.contract.entry_stage.value}",
    ]
    if meeting_context is not None:
        fact = meeting_context_fact_override
        if fact is None and context.contract.chapter_key == "FIRST_MEETING_CAFE":
            fact = _legacy_meeting_fact(meeting_context)
        if fact is None:
            raise ValueError("meeting_context is only valid when the chapter authored a fact")
        lines.append(
            render_field(
                templates.meeting_context,
                meeting_context=meeting_context.value,
                meeting_fact=fact,
            )
        )
    lines.extend(f"- {fact}" for fact in context.assets.scene_facts)
    parts = [frame.assessment.scene_context_intro.rstrip("\n") + "\n" + "\n".join(lines)]
    if context.assets.scene_boundaries:
        rules = "\n".join(f"- {rule}" for rule in context.assets.scene_boundaries)
        parts.append(render_field(templates.scene_boundaries, rules=rules))
    gate = context.contract.gate_table
    if gate.prerequisite_kind is not None:
        event = gate.prerequisite_kind.value
        if gate.prerequisite_activity is not None:
            event = f"{event}:{gate.prerequisite_activity.value}"
        parts.append(
            "[CHAPTER_PREREQUISITE]\n"
            f"이 챕터의 통과 전제는 캐릭터의 {event} 사건이다. "
            "topic evidence는 캐릭터가 실제 대사에서 그것을 공개했을 때만 기록한다."
        )
    return "\n\n".join(parts)


def _legacy_meeting_fact(meeting_context: MeetingContext) -> str:
    return legacy_meeting_context_fact(meeting_context)


def assessment_response_schema(policy_id: str, *, vocabulary: str) -> dict[str, Any]:
    if policy_id == "first-date-v1":
        if vocabulary == "v5":
            return FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V4
        if vocabulary == "v4":
            return FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V3
        return (
            FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V2
            if vocabulary == "v3"
            else FIRST_DATE_TURN_ASSESSMENT_JSON_SCHEMA
        )
    if policy_id in {"first-meeting-v1", "some-date-v1"}:
        if vocabulary == "v5":
            return TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V4
        if vocabulary == "v4":
            return TURN_ASSESSMENT_JSON_SCHEMA_VOCAB_V3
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
    vocabulary: str = "v2",
) -> str:
    head = f"[CURRENT_COMMITTED_TURN]\n{current_pair}\n\n"
    tail = frame.assessment.current_turn_tail
    resolved = rules or RelationshipRuleSet.bootstrap()
    if vocabulary in _AXIS_FREE_VOCABULARIES:
        intro = frame.assessment.reason_code_list_intro
        if not intro:
            # 축 없는 어휘인데 프레임이 코드 목록 문구를 저작하지 않았다. 조용히 축 표로
            # 되돌아가면 평가기가 다시 축을 배우므로 여기서 멈춘다.
            raise ValueError(
                "assessment.reasonCodeListIntro is required to compile an axis-free "
                f"assessor vocabulary ({vocabulary})"
            )
        near_output = reason_code_list(resolved, intro=intro)
    else:
        near_output = reason_axis_matrix(
            resolved,
            intro=frame.assessment.reason_axis_matrix_intro,
        )
    return head + near_output + "\n\n" + tail


def reason_code_list(rules: RelationshipRuleSet, *, intro: str) -> str:
    """Near-output reason table for the axis-free generation: code and polarity only.

    The axis matrix this replaces spent one line per code on allowed axes, forbidden
    axes, and a magnitude cap. All three described a proposal the assessor no longer
    makes, and printing them is what taught the assessor to make it.
    """
    lines = [
        f"- {rule.code}: {'긍정' if rule.polarity is ReasonPolarity.POSITIVE else '부정'}"
        for rule in rules.reason_rules
    ]
    return intro + "\n".join(lines)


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
    "assessment_scene_context",
    "assessment_system_contract",
    "compile_assessment_prompt",
    "reason_axis_matrix",
    "reason_code_list",
]
