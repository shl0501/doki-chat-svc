"""Chapter catalog copy comes from published definitions, not `poc_api.chapters`.

Start-state Golden pin checks and contract literals live in
`tests/test_chapter_module_registry.py` / `tests/test_content_runtime_definitions.py`.
"""

from __future__ import annotations

from relationship_quest_chat.adapters.http.service import RunStore
from relationship_quest_chat.domain.relationship.models import Stage
from tests.content_contracts import ACTIVE_CH3_UID, ACTIVE_CHARACTER_UID, chapter_content
from tests.test_poc_live_generation import ScriptedPipeline, ScriptedPipelineFactory


def test_active_chapter_display_comes_from_the_definition() -> None:
    ch3 = chapter_content(ACTIVE_CHARACTER_UID, ACTIVE_CH3_UID)
    assert ch3.definition.chapter_key == "LEE_SEOYEON_SOME_DATE_YAJANG"
    assert ch3.definition.display.title == "고백하기"
    assert (
        ch3.definition.display.goal_summary
        == "정돈되지 않은 일상을 나누고 서연의 속도를 존중하며 관계를 확정한다"
    )
    assert ch3.definition.initial_state.stage is Stage.FLIRTING
    assert ch3.contract.chapter_key == "LEE_SEOYEON_SOME_DATE_YAJANG"


def test_catalog_exposes_uid_revision_and_nullable_slug_metadata() -> None:
    store = RunStore(pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()))
    catalog = store.character_catalog(ACTIVE_CHARACTER_UID)
    chapter = next(
        item for item in catalog["chapters"] if item["chapterUid"] == str(ACTIVE_CH3_UID)
    )
    resolved = chapter_content(ACTIVE_CHARACTER_UID, ACTIVE_CH3_UID)

    assert catalog["characterUid"] == str(ACTIVE_CHARACTER_UID)
    assert "characterSlug" in catalog
    assert chapter["chapterRevision"] == resolved.binding.chapter_revision
    assert "chapterSlug" in chapter
