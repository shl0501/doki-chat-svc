from __future__ import annotations

from pathlib import Path

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.storage.split_in_memory import (
    InMemorySplitRunRepository,
)
from relationship_quest_chat.application.assembly import assemble_application
from relationship_quest_chat.application.errors import CharacterNotFound
from tests.test_poc_live_generation import (
    ScriptedPipeline,
    ScriptedPipelineFactory,
)

REPO = Path(__file__).resolve().parents[1]


def application_services(
    pipeline: ScriptedPipeline | None = None,
    *,
    assessment_mode: str = "inline",
):
    source = FileContentSource(REPO / "data")
    repository = InMemorySplitRunRepository(content_source=source)
    return assemble_application(
        pipeline_factory=ScriptedPipelineFactory(pipeline or ScriptedPipeline()),
        content_source=source,
        repository=repository,
        assessment_mode=assessment_mode,
    )


def test_catalog_lists_published_packs_without_poc_run_store() -> None:
    services = application_services()
    ids = [row["characterId"] for row in services.catalog.list_characters()]
    assert ids == ["han-seoyun", "wang-dagyeong"]


def test_journey_create_returns_chapter_dto() -> None:
    services = application_services()
    created = services.journey.create(
        character_id="han-seoyun",
        chapter_id="FIRST_MEETING_CAFE",
        meeting_context="ARRANGED_INTRODUCTION",
    )
    assert created["characterId"] == "han-seoyun"
    assert created["chapterId"] == "FIRST_MEETING_CAFE"
    assert created["runId"]


def test_journey_unknown_character_is_character_not_found() -> None:
    services = application_services()
    try:
        services.journey.create(
            character_id="no-such-character",
            chapter_id="FIRST_MEETING_CAFE",
        )
    except CharacterNotFound as exc:
        assert "no-such-character" in str(exc)
    else:
        raise AssertionError("expected CharacterNotFound")
