from __future__ import annotations

import json
from dataclasses import dataclass
from uuid import UUID

from relationship_quest_chat.domain.chapter.contract import ChapterContract, ChapterMode
from relationship_quest_chat.domain.chapter.models import MeetingContext
from relationship_quest_chat.domain.chapter.template_assets import ChapterPromptAssets
from relationship_quest_chat.domain.chapter.transcript import (
    CARRYOVER_POLICIES,
    NO_CARRYOVER_EVALUATION_POLICY,
    SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
    ChapterDialogueArchive,
)
from relationship_quest_chat.domain.prompting.frame import (
    PERSONA_V6_SECTION_KEYS,
    CharacterContextFrame,
    prompt_scene_label,
    render_field,
)
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.modular_models import (
    BehaviorLoop,
    PersonaSpecV5,
    PersonaSpecV6,
    R5Persona,
    persona_loops,
)
from relationship_quest_chat.domain.prompting.policy import meeting_context_fact
from relationship_quest_chat.domain.prompting.relationship_profiles import (
    ChapterRelationshipProfileSpec,
)


@dataclass(frozen=True, slots=True)
class ResolvedCharacterContext:
    persona: R5Persona
    relationship_profile: ChapterRelationshipProfileSpec
    contract: ChapterContract
    assets: ChapterPromptAssets
    prior_chapter_transcripts: tuple[ChapterDialogueArchive, ...]
    enabled_loops: tuple[BehaviorLoop, ...]
    carryover_policy: str = SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION


def resolve_character_context(
    *,
    persona: R5Persona,
    relationship_profile: ChapterRelationshipProfileSpec,
    contract: ChapterContract,
    assets: ChapterPromptAssets,
    prior_chapter_transcripts: tuple[ChapterDialogueArchive, ...],
    carryover_policy: str = SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
    required_predecessors: tuple[UUID, ...] | None = None,
    # FREE_CHAT 챕터에서만 필수다. archive는 chapter_uid로 식별되지만 contract는
    # chapter_key만 알기 때문에, 같은 챕터를 반복 통화한 archive를 구별하려면 호출자가
    # 이 챕터의 UID를 함께 넘겨야 한다.
    chapter_uid: UUID | None = None,
) -> ResolvedCharacterContext:
    relationship_profile.validate_for(persona=persona, contract=contract)
    if assets.chapter_key != contract.chapter_key:
        raise ValueError("chapter assets differ from the chapter contract")
    if carryover_policy not in CARRYOVER_POLICIES:
        raise ValueError(f"unsupported carryover policy: {carryover_policy}")
    free_chat = contract.mode is ChapterMode.FREE_CHAT
    if free_chat and chapter_uid is None:
        raise ValueError("free chat compile requires the chapter uid")

    actual_chapters = tuple(archive.chapter_uid for archive in prior_chapter_transcripts)
    if carryover_policy == NO_CARRYOVER_EVALUATION_POLICY:
        # Pinned off, not merely optional: receiving memory here would silently
        # reintroduce the variable this arm exists to hold at zero.
        if prior_chapter_transcripts:
            raise ValueError(
                f"no-carryover evaluation policy forbids prior archives: actual={actual_chapters}"
            )
    else:
        if required_predecessors is None:
            raise ValueError("carryover compile requires required_predecessors from the quest")
        if free_chat:
            # 자유 통화는 같은 챕터를 몇 번이고 다시 연다. 선행 챕터 계보는 접두사로
            # 그대로 강제하고, 그 뒤 꼬리는 이 챕터의 통화 archive만 허용한다.
            prefix = actual_chapters[: len(required_predecessors)]
            if prefix != required_predecessors:
                raise ValueError(
                    "prior archive chapter order differs from required predecessors: "
                    f"expected={required_predecessors}, actual={prefix}"
                )
            if any(uid != chapter_uid for uid in actual_chapters[len(required_predecessors) :]):
                raise ValueError("free chat archives after the predecessors must be this chapter")
        elif actual_chapters != required_predecessors:
            raise ValueError(
                "prior archive chapter order differs from required predecessors: "
                f"expected={required_predecessors}, actual={actual_chapters}"
            )
    # 중복 금지는 CHAPTER 모드의 규칙이다 — FREE_CHAT의 반복 통화 archive는 위에서
    # 꼬리 규칙으로 이미 검증했다.
    if not free_chat and len(actual_chapters) != len(set(actual_chapters)):
        raise ValueError("prior archive chapters must not contain duplicates")
    if (
        prior_chapter_transcripts
        and prior_chapter_transcripts[-1].resulting_stage is not contract.entry_stage
    ):
        raise ValueError("last prior archive stage differs from contract entry stage")

    loops_by_id = {loop.id: loop for loop in persona_loops(persona)}
    enabled_loops = tuple(
        loops_by_id[loop_ref] for loop_ref in relationship_profile.enabled_loop_refs
    )
    return ResolvedCharacterContext(
        persona=persona,
        relationship_profile=relationship_profile,
        contract=contract,
        assets=assets,
        prior_chapter_transcripts=prior_chapter_transcripts,
        enabled_loops=enabled_loops,
        carryover_policy=carryover_policy,
    )


def render_fixed_persona(
    persona: R5Persona,
    *,
    templates: CharacterContextFrame,
) -> str:
    """고정 persona SYSTEM 블록. 스키마 세대마다 섹션 구성이 다르다.

    frame 은 호출자가 반드시 고른다 — 기본 frame 은 v5 섹션만 알아서 v6 persona 를 못 그리고,
    writer 가 쓰는 frame 과 다른 글을 낸다. 서빙 경로는 run 이 pin 한 generation profile 의
    frame 을, 저작 도구·테스트는 `DEFAULT_CHARACTER_CONTEXT_FRAME` 을 명시해 넘긴다.
    """
    if isinstance(persona, PersonaSpecV6):
        return render_fixed_persona_v6(persona, templates=templates)
    return render_fixed_persona_v5(persona, templates=templates)


def render_fixed_persona_v6(
    persona: PersonaSpecV6,
    *,
    templates: CharacterContextFrame,
) -> str:
    """일곱 항목 저작 구조의 고정 persona 블록.

    섹션 순서와 불릿 모양은 코드, 라벨과 섹션 안내 문구는 frame의 personaSectionsV6가
    준다. 항목 id는 싣지 않는다.
    """
    header = render_field(
        templates.persona_header,
        display_name=persona.display_name,
        revision=persona.revision,
        persona_id=persona.persona_id,
        age=str(persona.identity.age),
        occupation=persona.identity.occupation,
        home_base=persona.identity.home_base,
    )
    return "\n\n".join(
        (
            header,
            *(
                render_field(
                    templates.persona_section_v6(key), items=_bullets(persona.section(key))
                )
                for key in PERSONA_V6_SECTION_KEYS
            ),
        )
    )


def render_fixed_persona_v5(
    persona: PersonaSpecV5,
    *,
    templates: CharacterContextFrame,
) -> str:
    """The fixed persona SYSTEM message.

    Section order and bullet shape are code; every label/prose comes from
    `templates` (`frame.context.character_context`). There is no default: callers that
    do not have a frame at hand (eval blueprint tooling) pass
    `DEFAULT_CHARACTER_CONTEXT_FRAME` explicitly, which is the pre-frame wording
    byte-for-byte.
    """
    canon = persona.canon
    psyche = persona.core_psyche
    life = persona.life_material
    sections: tuple[tuple[str, str], ...] = (
        ("canonFacts", _bullets(canon.facts)),
        ("canonTimeline", _bullets(canon.timeline)),
        ("canonCompetencies", _bullets(canon.competencies)),
        ("canonLimitations", _bullets(canon.limitations)),
        ("corePsycheNeeds", _referenced_bullets(psyche.needs)),
        ("corePsycheFears", _referenced_bullets(psyche.fears)),
        ("corePsycheSelfStories", _bullets(psyche.self_stories)),
        ("corePsycheValues", _bullets(psyche.values)),
        ("corePsycheBlindSpots", _bullets(psyche.blind_spots)),
        ("corePsycheNonNegotiables", _bullets(psyche.non_negotiables)),
        ("baseExpressionVoice", _bullets(persona.expression.voice)),
        (
            "baseExpressionPatterns",
            "\n".join(
                f"- {pattern.id}: {pattern.description}" for pattern in persona.expression.patterns
            ),
        ),
        ("lifeRoutines", _bullets(life.routines)),
        ("lifeResponsibilities", _bullets(life.responsibilities)),
        ("lifeSocialTies", _bullets(life.social_ties)),
        ("lifeInterests", _bullets(life.interests)),
        ("lifeConversationMaterial", _bullets(life.conversation_material)),
    )
    header = render_field(
        templates.persona_header,
        display_name=persona.display_name,
        revision=persona.revision,
        persona_id=persona.persona_id,
        age=str(persona.identity.age),
        occupation=persona.identity.occupation,
        home_base=persona.identity.home_base,
    )
    return "\n\n".join(
        (
            header,
            *(render_field(templates.persona_section(key), items=items) for key, items in sections),
        )
    )


def render_current_relationship_context(
    context: ResolvedCharacterContext,
    *,
    past_to_current_rules: str,
    meeting_context: MeetingContext | None,
    meeting_context_fact_override: str | None = None,
    templates: CharacterContextFrame,
) -> str:
    profile = context.relationship_profile
    meeting_line: str | None = None
    if meeting_context is not None:
        meeting_fact = meeting_context_fact_override
        if meeting_fact is None and context.contract.chapter_key == "FIRST_MEETING_CAFE":
            meeting_fact = meeting_context_fact(meeting_context)
        if meeting_fact is None:
            raise ValueError("meeting_context is only valid when the chapter authored a fact")
        meeting_line = render_field(
            templates.meeting_context,
            meeting_context=meeting_context.value,
            meeting_fact=meeting_fact,
        )

    modifier_map = {modifier.loop_ref: modifier.adjustments for modifier in profile.loop_modifiers}
    loop_blocks = "\n\n".join(
        _render_behavior_loop(loop, modifier_map.get(loop.id, ()), templates)
        for loop in context.enabled_loops
    )
    scene_lines = (
        render_field(
            templates.current_scene,
            chapter_id=prompt_scene_label(
                context.contract.chapter_key,
                context.contract.scene_key,
                context.contract.chapter_key,
            ),
            scene_key=context.contract.scene_key,
        ),
    )
    if meeting_line is not None:
        scene_lines += (meeting_line,)
    scene_lines += tuple(f"- {fact}" for fact in context.assets.scene_facts)
    scene_parts = ["\n".join(scene_lines)]
    if context.assets.scene_boundaries:
        # 행동 제약은 세계 상태 서술과 인식적 역할이 다르다. 사실 불릿 사이에 흩어 두면
        # 긴 턴에서 구속력이 희석되므로, 별도 헤더 아래 한 덩어리로 뭉쳐 낸다.
        scene_parts.append(
            render_field(
                templates.scene_boundaries, rules=_bullets(context.assets.scene_boundaries)
            )
        )
    if context.assets.activity_candidates:
        candidates = "\n".join(
            render_field(templates.activity_candidate, title=candidate.title, canon=candidate.canon)
            for candidate in context.assets.activity_candidates
        )
        scene_parts.append(render_field(templates.activity_candidates, candidates=candidates))

    profile_values: dict[str, str] = dict(
        revision=prompt_scene_label(
            context.contract.chapter_key, context.contract.scene_key, profile.revision
        ),
        profile_id=prompt_scene_label(
            context.contract.chapter_key, context.contract.scene_key, profile.profile_id
        ),
        applies_to_stage=profile.applies_to_stage.value,
        entry_posture=_bullets(profile.entry_posture),
        initiative_policy=profile.initiative_policy,
        expression_delta=_bullets(profile.expression_delta),
    )
    # v3 관계 설정은 고정 한도가 없다. 한도 자리표시자를 쓰는 옛 frame과 짝지으면
    # render_field가 미해결 자리표시자로 실패한다 — 조용히 빈 줄을 내보내지 않는다.
    if profile.disclosure_ceiling is not None:
        profile_values["disclosure_ceiling"] = profile.disclosure_ceiling
    if profile.affection_expression_ceiling is not None:
        profile_values["affection_expression_ceiling"] = profile.affection_expression_ceiling
    if profile.presence_reason is not None:
        profile_values["presence_reason"] = profile.presence_reason
    if templates.speech_level_blocks is not None:
        # 프레임이 값별 블록을 소유하고, 프로파일이 값과 조건(addresseeStance)을 소유한다.
        profile_values["speech_level_block"] = render_field(
            templates.speech_level_block(profile.speech_level.value),
            character_name=context.persona.display_name,
            addressee_stance=profile.addressee_stance,
        )
    else:
        profile_values["speech_level"] = profile.speech_level.value

    return "\n\n".join(
        (
            render_field(
                templates.relationship_profile,
                **profile_values,
            ),
            render_field(
                templates.chapter_start_relationship,
                relationship_stage=context.contract.entry_stage.value,
            ),
            # 켜진 고리가 없으면(고리를 쓰지 않는 frame이거나 v6 persona와 짝지은 관계 설정)
            # 빈 헤더를 남기지 않는다.
            *(
                (render_field(templates.enabled_behavior_loops, loops=loop_blocks),)
                if context.enabled_loops
                else ()
            ),
            *scene_parts,
            past_to_current_rules,
        )
    )


def render_prior_chapter_messages(
    archives: tuple[ChapterDialogueArchive, ...],
    *,
    reference_template: str | None = None,
) -> tuple[ChatMessage, ...]:
    if reference_template is not None:
        return tuple(
            ChatMessage(
                ChatRole.USER,
                render_field(
                    reference_template,
                    archive_json=json.dumps(archive.as_dict(), ensure_ascii=False),
                ),
            )
            for archive in archives
        )

    messages: list[ChatMessage] = []
    for archive in archives:
        messages.append(
            ChatMessage(
                ChatRole.SYSTEM,
                f"PAST_CHAPTER_START: {archive.chapter_uid}",
            )
        )
        messages.extend(archive.messages)
        messages.append(
            ChatMessage(
                ChatRole.SYSTEM,
                f"PAST_CHAPTER_END: {archive.chapter_uid}",
            )
        )
    return tuple(messages)


def _render_behavior_loop(
    loop: BehaviorLoop,
    adjustments: tuple[str, ...],
    templates: CharacterContextFrame,
) -> str:
    lines = [
        render_field(
            templates.behavior_loop,
            id=loop.id,
            trigger=loop.trigger,
            activated_need_refs=",".join(loop.activated_need_refs),
            activated_fear_refs=",".join(loop.activated_fear_refs),
            appraisal=loop.appraisal,
            approach_impulse=loop.approach_impulse,
            defense_impulse=loop.defense_impulse,
            default_choice=loop.default_choice,
            expression_refs=",".join(loop.expression_refs),
            short_term_gain=loop.short_term_gain,
            long_term_cost=loop.long_term_cost,
            flip_conditions=loop.flip_conditions,
            repair=loop.repair,
            forbidden_shortcut=loop.forbidden_shortcut,
        )
    ]
    if adjustments:
        lines.append(
            render_field(templates.behavior_loop_adjustments, adjustments=_bullets(adjustments))
        )
    return "\n".join(lines)


def _referenced_bullets(values) -> str:
    return "\n".join(f"- {item.id}: {item.text}" for item in values)


def _bullets(values: tuple[str, ...]) -> str:
    return "\n".join(f"- {value}" for value in values)


__all__ = [
    "ResolvedCharacterContext",
    "render_current_relationship_context",
    "render_fixed_persona",
    "render_fixed_persona_v5",
    "render_fixed_persona_v6",
    "render_prior_chapter_messages",
    "resolve_character_context",
]
