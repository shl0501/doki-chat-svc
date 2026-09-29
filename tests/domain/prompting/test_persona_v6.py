"""v6 persona(일곱 항목 저작 구조): 파싱, frame 섹션 렌더, 말투 재주입, loop 없는 관계 설정."""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path

import pytest

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.content.local_registries import LocalPersonaRegistry
from relationship_quest_chat.domain.content.resolvers import (
    list_quests,
    resolve_persona_v5,
    resolve_prompt_frame,
    resolve_quest_chapter,
    resolve_relationship_profile,
)
from relationship_quest_chat.domain.prompting.frame import PromptFrameError
from relationship_quest_chat.domain.prompting.modular_frames import (
    render_fixed_persona,
    render_fixed_persona_v5,
)
from relationship_quest_chat.domain.prompting.modular_models import (
    PERSONA_V6_SECTIONS,
    PersonaSpecV5,
    PersonaSpecV6,
    persona_loops,
    persona_voice,
)
from tests.support.legacy_personas import last_v5_persona
from tests.support.paths import DATA_DIR

PERSONA_DIRECTORY = DATA_DIR / "personas"
V6_REVISION = "seo-jian-r9"
V6_FRAME_REVISION = "split-frame-r5-v40"
V5_FRAME_REVISION = "split-frame-r5-v39"
SECTION_HEADERS = (
    "[PERSONA / FACTS]",
    "[PERSONA / LIFE_AND_TASTES]",
    "[PERSONA / DISPOSITION]",
    "[PERSONA / WANTS_AND_FEARS]",
    "[PERSONA / READING_AND_TENSION]",
    "[PERSONA / CHOICES]",
    "[PERSONA / VOICE]",
    "[PERSONA / KNOWS_AND_LIMITS]",
)

_SOURCE = FileContentSource(DATA_DIR)


def _payload() -> dict[str, object]:
    return json.loads((PERSONA_DIRECTORY / f"{V6_REVISION}.json").read_text(encoding="utf-8"))


def _resolve(tmp_path: Path, payload: dict[str, object]):
    (tmp_path / f"{V6_REVISION}.json").write_text(json.dumps(payload, ensure_ascii=False))
    return LocalPersonaRegistry(tmp_path).resolve(V6_REVISION)


def _v6() -> PersonaSpecV6:
    persona = LocalPersonaRegistry(PERSONA_DIRECTORY).resolve(V6_REVISION)
    assert isinstance(persona, PersonaSpecV6)
    return persona


def _frame(revision: str):
    return resolve_prompt_frame(_SOURCE, revision)


def test_active_ko_quests_pin_v6_personas() -> None:
    quests = list_quests(_SOURCE)
    assert quests
    for quest in quests:
        persona = resolve_persona_v5(_SOURCE, quest.persona_revision)
        assert isinstance(persona, PersonaSpecV6)
        assert persona_loops(persona) == ()
        for key, _label in PERSONA_V6_SECTIONS:
            assert persona.section(key), (persona.revision, key)


def test_rejects_unknown_or_missing_top_level_fields(tmp_path: Path) -> None:
    extra = _payload() | {"canon": {}}
    with pytest.raises(ValueError):
        _resolve(tmp_path, extra)

    missing = _payload()
    del missing["readingAndTension"]
    with pytest.raises(ValueError):
        _resolve(tmp_path, missing)


@pytest.mark.parametrize("section", [key for key, _ in PERSONA_V6_SECTIONS])
def test_rejects_empty_section(tmp_path: Path, section: str) -> None:
    payload = copy.deepcopy(_payload())
    payload[section] = []
    with pytest.raises(ValueError, match=section):
        _resolve(tmp_path, payload)


def test_renders_eight_sections_in_order_without_item_ids() -> None:
    persona = _v6()
    templates = _frame(V6_FRAME_REVISION).context.character_context
    rendered = render_fixed_persona(persona, templates=templates)

    assert rendered.startswith(f"[ACTOR: {persona.display_name}]")
    positions = [rendered.index(header) for header in SECTION_HEADERS]
    assert positions == sorted(positions)
    for key, _label in PERSONA_V6_SECTIONS:
        for item in persona.section(key):
            assert f"- {item}" in rendered
    # v5의 항목 id(snake_case)와 반응 고리는 v6 wire에 없다.
    assert re.search(r"\b[a-z]+_[a-z_]+\b", rendered) is None
    assert "LOOP" not in rendered


def test_v5_only_frame_refuses_v6_persona() -> None:
    templates = _frame(V5_FRAME_REVISION).context.character_context
    with pytest.raises(PromptFrameError, match="personaSectionsV6"):
        render_fixed_persona(_v6(), templates=templates)


def test_v5_persona_still_renders_through_v5_path() -> None:
    v5 = last_v5_persona(_v6())
    assert isinstance(v5, PersonaSpecV5)
    templates = _frame(V6_FRAME_REVISION).context.character_context
    assert render_fixed_persona(v5, templates=templates) == render_fixed_persona_v5(
        v5, templates=templates
    )
    assert persona_voice(v5) == v5.expression.voice


def test_v6_voice_is_reinjected_into_current_turn() -> None:
    persona = _v6()
    assert persona_voice(persona) == persona.voice
    priority = _frame(V6_FRAME_REVISION).writer.current_response_priority
    assert priority is not None
    # v5에서는 말투 첫 줄이 말높임 소유를 밝혔다. v6은 frame이 그 문장을 대신 싣는다.
    assert "[CURRENT_CHARACTER_VOICE: {character_name}]\n반말과 존댓말과 호칭은" in priority


def test_loopless_profile_validates_against_v6_and_loop_profile_does_not() -> None:
    quest = list_quests(_SOURCE)[0]
    binding = quest.chapters[0]
    resolved = resolve_quest_chapter(_SOURCE, quest, binding.chapter_uid)
    persona = resolve_persona_v5(_SOURCE, quest.persona_revision)
    profile = resolve_relationship_profile(_SOURCE, binding.profile_revision)
    assert profile.enabled_loop_refs == ()
    assert profile.loop_modifiers == ()
    profile.validate_for(persona=persona, contract=resolved.contract)

    base, number = profile.revision.rsplit("-r", 1)
    older = resolve_relationship_profile(_SOURCE, f"{base}-r{int(number) - 1}")
    assert older.enabled_loop_refs
    with pytest.raises(ValueError, match="unknown persona loops"):
        older.validate_for(persona=persona, contract=resolved.contract)
