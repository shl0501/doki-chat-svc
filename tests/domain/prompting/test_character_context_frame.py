"""persona / relationship-context SYSTEM 메시지의 라벨은 frame이 준다.

`context.characterContext`가 없는 frame은 DEFAULT_CHARACTER_CONTEXT_FRAME으로 렌더되어
이전(코드 하드코딩) 출력과 byte-동일하고, 저작된 블록은 그대로 wire에 나타난다.
"""

from __future__ import annotations

from dataclasses import replace

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.domain.content.resolvers import (
    list_quests,
    resolve_persona_v5,
    resolve_quest_chapter,
    resolve_relationship_profile,
)
from relationship_quest_chat.domain.prompting.frame import (
    DEFAULT_CHARACTER_CONTEXT_FRAME,
    render_field,
)
from relationship_quest_chat.domain.prompting.modular_frames import (
    render_current_relationship_context,
    render_fixed_persona_v5,
    resolve_character_context,
)
from tests.support.legacy_personas import last_v5_persona
from tests.support.legacy_profiles import last_v2_profile
from tests.support.paths import DATA_DIR

DATA = DATA_DIR


def _first_served_chapter():
    source = FileContentSource(DATA)
    quest = list_quests(source)[0]
    binding = quest.chapters[0]
    resolved = resolve_quest_chapter(source, quest, binding.chapter_uid)
    # 기본 템플릿은 v5 persona 섹션만 렌더하므로 마지막으로 pin됐던 v5 persona와 짝짓는다.
    persona = last_v5_persona(resolve_persona_v5(source, quest.persona_revision))
    # 기본 템플릿(DEFAULT_CHARACTER_CONTEXT_FRAME)은 고정 한도를 렌더하는 옛 모양이다.
    profile = last_v2_profile(resolve_relationship_profile(source, binding.profile_revision))
    context = resolve_character_context(
        persona=persona,
        relationship_profile=profile,
        contract=resolved.contract,
        assets=resolved.assets,
        prior_chapter_transcripts=(),
        required_predecessors=(),
    )
    return resolved, persona, context


def test_persona_renders_from_frame_templates() -> None:
    _resolved, persona, _context = _first_served_chapter()
    default = render_fixed_persona_v5(persona, templates=DEFAULT_CHARACTER_CONTEXT_FRAME)
    assert default.startswith(f"[FIXED_PERSONA_R5: {persona.display_name} / {persona.revision}]")
    assert "[CANON_FACTS]\n- " in default

    authored = replace(
        DEFAULT_CHARACTER_CONTEXT_FRAME,
        persona_header="[WHO: {display_name}]",
        persona_sections=tuple(
            (key, "[FACTS]\n{items}" if key == "canonFacts" else template)
            for key, template in DEFAULT_CHARACTER_CONTEXT_FRAME.persona_sections
        ),
    )
    rendered = render_fixed_persona_v5(persona, templates=authored)
    assert rendered.startswith(f"[WHO: {persona.display_name}]\n\n[FACTS]\n- ")
    assert "[FIXED_PERSONA_R5" not in rendered
    assert "[CANON_FACTS]" not in rendered
    # 나머지 섹션은 그대로다.
    assert rendered.split("\n\n", 2)[2] == default.split("\n\n", 2)[2]


def test_relationship_context_renders_from_frame_templates() -> None:
    resolved, _persona, context = _first_served_chapter()
    rules = resolved.prompt_frame.context.past_to_current_rules
    default = render_current_relationship_context(
        context,
        past_to_current_rules=rules,
        meeting_context=None,
        templates=DEFAULT_CHARACTER_CONTEXT_FRAME,
    )
    assert default.startswith("[CURRENT_CHAPTER_RELATIONSHIP_PROFILE: ")
    assert "\n\n[ENABLED_BEHAVIOR_LOOPS]\n[BEHAVIOR_LOOP: " in default
    assert default.endswith(rules)

    authored = replace(
        DEFAULT_CHARACTER_CONTEXT_FRAME,
        chapter_start_relationship="[START]\nstage={relationship_stage}",
        behavior_loop="[LOOP {id}] trigger={trigger}",
        enabled_behavior_loops="[LOOPS]\n{loops}",
    )
    rendered = render_current_relationship_context(
        context, past_to_current_rules=rules, meeting_context=None, templates=authored
    )
    stage = context.contract.entry_stage.value
    assert f"\n\n[START]\nstage={stage}\n\n[LOOPS]\n" in rendered
    first_loop = context.enabled_loops[0]
    expected_loop = render_field(
        authored.behavior_loop, id=first_loop.id, trigger=first_loop.trigger
    )
    assert expected_loop in rendered
    assert "[BEHAVIOR_LOOP: " not in rendered
    assert "[CHAPTER_START_RELATIONSHIP]" not in rendered
