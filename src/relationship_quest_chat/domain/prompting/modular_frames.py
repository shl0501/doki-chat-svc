from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from relationship_quest_chat.domain.chapter.contract import ChapterContract
from relationship_quest_chat.domain.chapter.models import MeetingContext
from relationship_quest_chat.domain.chapter.template_assets import ChapterPromptAssets
from relationship_quest_chat.domain.chapter.transcript import (
    CARRYOVER_POLICIES,
    NO_CARRYOVER_EVALUATION_POLICY,
    SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
    ChapterDialogueArchive,
)
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.modular_models import (
    BehaviorLoop,
    PersonaSpecV5,
)
from relationship_quest_chat.domain.prompting.policy import meeting_context_fact
from relationship_quest_chat.domain.prompting.relationship_profiles import (
    ChapterRelationshipProfileSpec,
)


@dataclass(frozen=True, slots=True)
class ResolvedCharacterContext:
    persona: PersonaSpecV5
    relationship_profile: ChapterRelationshipProfileSpec
    contract: ChapterContract
    assets: ChapterPromptAssets
    prior_chapter_transcripts: tuple[ChapterDialogueArchive, ...]
    enabled_loops: tuple[BehaviorLoop, ...]
    carryover_policy: str = SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION


def resolve_character_context(
    *,
    persona: PersonaSpecV5,
    relationship_profile: ChapterRelationshipProfileSpec,
    contract: ChapterContract,
    assets: ChapterPromptAssets,
    prior_chapter_transcripts: tuple[ChapterDialogueArchive, ...],
    carryover_policy: str = SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
    required_predecessors: tuple[UUID, ...] | None = None,
) -> ResolvedCharacterContext:
    relationship_profile.validate_for(persona=persona, contract=contract)
    if assets.chapter_key != contract.chapter_key:
        raise ValueError("chapter assets differ from the chapter contract")
    if carryover_policy not in CARRYOVER_POLICIES:
        raise ValueError(f"unsupported carryover policy: {carryover_policy}")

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
            raise ValueError(
                "carryover compile requires required_predecessors from the quest"
            )
        if actual_chapters != required_predecessors:
            raise ValueError(
                "prior archive chapter order differs from required predecessors: "
                f"expected={required_predecessors}, actual={actual_chapters}"
            )
    if len(actual_chapters) != len(set(actual_chapters)):
        raise ValueError("prior archive chapters must not contain duplicates")
    quest_session_ids = {archive.quest_session_id for archive in prior_chapter_transcripts}
    if len(quest_session_ids) > 1:
        raise ValueError("prior archives must belong to one quest session")
    if (
        prior_chapter_transcripts
        and prior_chapter_transcripts[-1].resulting_stage is not contract.entry_stage
    ):
        raise ValueError("last prior archive stage differs from contract entry stage")

    loops_by_id = {loop.id: loop for loop in persona.relationship_behavior.loops}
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


def render_fixed_persona_v5(persona: PersonaSpecV5) -> str:
    return "\n\n".join(
        (
            (
                f"[FIXED_PERSONA_R5: {persona.display_name} / {persona.revision}]\n"
                f"persona_id={persona.persona_id}\n"
                f"age={persona.identity.age}\n"
                f"occupation={persona.identity.occupation}\n"
                f"home_base={persona.identity.home_base}"
            ),
            _section("CANON_FACTS", persona.canon.facts),
            _section("CANON_TIMELINE", persona.canon.timeline),
            _section("CANON_COMPETENCIES", persona.canon.competencies),
            _section("CANON_LIMITATIONS", persona.canon.limitations),
            _referenced_section("CORE_PSYCHE_NEEDS", persona.core_psyche.needs),
            _referenced_section("CORE_PSYCHE_FEARS", persona.core_psyche.fears),
            _section("CORE_PSYCHE_SELF_STORIES", persona.core_psyche.self_stories),
            _section("CORE_PSYCHE_VALUES", persona.core_psyche.values),
            _section("CORE_PSYCHE_BLIND_SPOTS", persona.core_psyche.blind_spots),
            _section(
                "CORE_PSYCHE_NON_NEGOTIABLES",
                persona.core_psyche.non_negotiables,
            ),
            _section("BASE_EXPRESSION_VOICE", persona.expression.voice),
            _pattern_section(persona),
            _section("LIFE_ROUTINES", persona.life_material.routines),
            _section(
                "LIFE_RESPONSIBILITIES",
                persona.life_material.responsibilities,
            ),
            _section("LIFE_SOCIAL_TIES", persona.life_material.social_ties),
            _section("LIFE_INTERESTS", persona.life_material.interests),
            _section(
                "LIFE_CONVERSATION_MATERIAL",
                persona.life_material.conversation_material,
            ),
        )
    )


def render_current_relationship_context(
    context: ResolvedCharacterContext,
    *,
    past_to_current_rules: str,
    meeting_context: MeetingContext | None,
    meeting_context_fact_override: str | None = None,
) -> str:
    profile = context.relationship_profile
    meeting_fact = None
    if meeting_context is not None:
        meeting_fact = meeting_context_fact_override
        if meeting_fact is None and context.contract.chapter_key == "FIRST_MEETING_CAFE":
            meeting_fact = meeting_context_fact(meeting_context)
        if meeting_fact is None:
            raise ValueError("meeting_context is only valid when the chapter authored a fact")

    modifier_map = {modifier.loop_ref: modifier.adjustments for modifier in profile.loop_modifiers}
    loop_blocks = "\n\n".join(
        _render_behavior_loop(loop, modifier_map.get(loop.id, ())) for loop in context.enabled_loops
    )
    scene_lines = (
        "[CURRENT_SCENE]",
        f"chapter_id={context.contract.chapter_key}",
        f"scene_key={context.contract.scene_key}",
    )
    if meeting_context is not None:
        scene_lines += (
            f"meeting_context={meeting_context.value}",
            f"- {meeting_fact}",
        )
    scene_lines += tuple(f"- {fact}" for fact in context.assets.scene_facts)
    scene_parts = ["\n".join(scene_lines)]
    if context.assets.scene_boundaries:
        # 행동 제약은 세계 상태 서술과 인식적 역할이 다르다. 사실 불릿 사이에 흩어 두면
        # 긴 턴에서 구속력이 희석되므로, 별도 헤더 아래 한 덩어리로 뭉쳐 낸다.
        boundaries = "\n".join(f"- {rule}" for rule in context.assets.scene_boundaries)
        scene_parts.append(f"[SCENE_BOUNDARIES]\n{boundaries}")
    if context.assets.activity_candidates:
        candidates = "\n".join(
            f"- {candidate.title}: {candidate.canon}"
            for candidate in context.assets.activity_candidates
        )
        scene_parts.append(f"[ACTIVITY_CANDIDATES]\n{candidates}")

    return "\n\n".join(
        (
            (
                "[CURRENT_CHAPTER_RELATIONSHIP_PROFILE: "
                f"{profile.revision}]\n"
                f"profile_id={profile.profile_id}\n"
                f"applies_to_stage={profile.applies_to_stage.value}\n"
                f"speech_level={profile.speech_level.value}\n"
                "[ENTRY_POSTURE]\n"
                f"{_bullets(profile.entry_posture)}\n"
                f"disclosure_ceiling={profile.disclosure_ceiling}\n"
                "affection_expression_ceiling="
                f"{profile.affection_expression_ceiling}\n"
                f"initiative_policy={profile.initiative_policy}\n"
                "[EXPRESSION_DELTA]\n"
                f"{_bullets(profile.expression_delta)}"
            ),
            (
                "[CHAPTER_START_RELATIONSHIP]\n"
                f"relationship_stage={context.contract.entry_stage.value}"
            ),
            f"[ENABLED_BEHAVIOR_LOOPS]\n{loop_blocks}",
            *scene_parts,
            past_to_current_rules,
        )
    )


def render_prior_chapter_messages(
    archives: tuple[ChapterDialogueArchive, ...],
) -> tuple[ChatMessage, ...]:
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
) -> str:
    lines = [
        f"[BEHAVIOR_LOOP: {loop.id}]",
        f"trigger={loop.trigger}",
        f"activated_need_refs={','.join(loop.activated_need_refs)}",
        f"activated_fear_refs={','.join(loop.activated_fear_refs)}",
        f"appraisal={loop.appraisal}",
        f"approach_impulse={loop.approach_impulse}",
        f"defense_impulse={loop.defense_impulse}",
        f"default_choice={loop.default_choice}",
        f"expression_refs={','.join(loop.expression_refs)}",
        f"short_term_gain={loop.short_term_gain}",
        f"long_term_cost={loop.long_term_cost}",
        f"flip_conditions={loop.flip_conditions}",
        f"repair={loop.repair}",
        f"forbidden_shortcut={loop.forbidden_shortcut}",
    ]
    if adjustments:
        lines.extend(("profile_adjustments:", _bullets(adjustments)))
    return "\n".join(lines)


def _section(label: str, values: tuple[str, ...]) -> str:
    return f"[{label}]\n{_bullets(values)}"


def _referenced_section(label: str, values) -> str:
    return f"[{label}]\n" + "\n".join(f"- {item.id}: {item.text}" for item in values)


def _pattern_section(persona: PersonaSpecV5) -> str:
    return "[BASE_EXPRESSION_PATTERNS]\n" + "\n".join(
        f"- {pattern.id}: {pattern.description}" for pattern in persona.expression.patterns
    )


def _bullets(values: tuple[str, ...]) -> str:
    return "\n".join(f"- {value}" for value in values)


__all__ = [
    "ResolvedCharacterContext",
    "render_current_relationship_context",
    "render_fixed_persona_v5",
    "render_prior_chapter_messages",
    "resolve_character_context",
]
