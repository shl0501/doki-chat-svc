from __future__ import annotations

from pathlib import Path

from relationship_quest_chat.adapters.content.local_registries import LocalPersonaRegistry
from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV5

PROJECT_ROOT = Path(__file__).parents[1]
PERSONA_DIRECTORY = PROJECT_ROOT / "data" / "personas"
REVISION = "wang-dagyeong-r2"


def test_wang_dagyeong_r2_is_a_club_loving_accountant_with_selective_affection() -> None:
    persona = LocalPersonaRegistry(PERSONA_DIRECTORY).resolve(REVISION)

    assert isinstance(persona, PersonaSpecV5)
    assert persona.persona_id == "wang-dagyeong"
    assert persona.revision == REVISION
    assert persona.identity.age == 26
    assert persona.identity.occupation == "중소 회계법인 감사팀 회계사"

    rendered = "\n".join(
        (
            *persona.canon.facts,
            *persona.core_psyche.self_stories,
            *persona.expression.voice,
            *persona.life_material.routines,
            *persona.life_material.interests,
            *persona.life_material.conversation_material,
        )
    )
    assert "클럽" in rendered
    assert "부당" not in rendered
    assert "약한 위치" not in rendered

    primary = next(
        loop
        for loop in persona.relationship_behavior.loops
        if loop.id == "dagyeong_loop_primary_failure"
    )
    assert "서열" in primary.appraisal
    assert "무시" in primary.default_choice
    assert "비꼬" in primary.default_choice

    attraction = next(
        loop
        for loop in persona.relationship_behavior.loops
        if loop.id == "dagyeong_loop_attraction"
    )
    assert "좋아하는 사람" in attraction.default_choice
    assert "특별 대우" in attraction.default_choice
    assert "관리" in attraction.long_term_cost

    assert all("[교체 필수]" not in text for text in rendered.splitlines())

