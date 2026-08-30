"""Chapter catalog copy comes from published definitions, not `poc_api.chapters`.

Start-state Golden pin checks and contract literals live in
`tests/test_chapter_module_registry.py` / `tests/test_content_runtime_definitions.py`.
"""

from __future__ import annotations

from relationship_quest_chat.domain.relationship.models import Stage
from tests.content_contracts import chapter_content


def test_han_chapter_display_comes_from_the_definition() -> None:
    ch3 = chapter_content("han-seoyun", "SOME_DATE_YAJANG")
    assert ch3.definition.chapter_key == "SOME_DATE_YAJANG"
    assert ch3.definition.display.title == "야장 술자리"
    assert ch3.definition.display.goal_summary == "고백으로 연인 관계를 확정한다"
    assert ch3.definition.initial_state.stage is Stage.FLIRTING
    assert ch3.contract.chapter_key == "SOME_DATE_YAJANG"
