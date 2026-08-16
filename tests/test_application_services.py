from __future__ import annotations

from pathlib import Path

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.storage.split_in_memory import (
    InMemoryChapterRunRepository,
)
from relationship_quest_chat.application.assembly import assemble_application
from relationship_quest_chat.application.errors import CharacterNotFound
from tests.test_poc_live_generation import (
    ScriptedPipeline,
    ScriptedPipelineFactory,
    StubAssessment,
    StubDialogue,
    StubUserFinalMessage,
    simple_assessment,
)

REPO = Path(__file__).resolve().parents[1]


def application_services(
    pipeline: ScriptedPipeline | None = None,
    *,
    assessment_mode: str = "inline",
):
    source = FileContentSource(REPO / "data")
    repository = InMemoryChapterRunRepository(content_source=source)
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


def test_turn_replay_returns_stored_dialogue_without_new_turn() -> None:
    pipeline = ScriptedPipeline(
        dialogue_script=[StubDialogue("저도 그 생각 자주 해요.")],
        assess_script=[StubAssessment(simple_assessment())],
    )
    services = application_services(pipeline)
    created = services.journey.create(
        character_id="han-seoyun",
        chapter_id="FIRST_MEETING_CAFE",
    )
    run_id = created["runId"]
    sent = services.turns.send_message(
        run_id,
        "오늘 날씨가 참 좋네요.",
        client_message_id="cmid-replay-1",
    )
    rec = services.handle.require(run_id)
    replayed = services.turns.replay(rec, "cmid-replay-1")
    missing = services.turns.replay(rec, "cmid-never")

    assert sent["characterDialogue"] == "저도 그 생각 자주 해요."
    assert replayed is not None
    assert replayed["characterDialogue"] == sent["characterDialogue"]
    assert replayed["turn"]["used"] == sent["turn"]["used"]
    assert all(delta == 0 for delta in replayed["relationship"]["deltas"].values())
    assert missing is None
    assert pipeline.dialogue_prompt_inputs  # send만 소비. replay는 provider를 안 부름
    assert len(pipeline.dialogue_prompt_inputs) == 1


def test_finalize_replays_the_same_client_action_id() -> None:
    pipeline = ScriptedPipeline(
        user_final_script=[StubUserFinalMessage("다음에 같이 뮤지컬 보러 가실래요?")],
        final_script=[StubDialogue("좋아요. 작품이랑 일정은 맞춰 봐요.")],
    )
    services = application_services(pipeline)
    created = services.journey.create(
        character_id="han-seoyun",
        chapter_id="FIRST_MEETING_CAFE",
    )
    run_id = created["runId"]
    first = services.close.finalize(run_id, client_action_id="action-1")
    second = services.close.finalize(run_id, client_action_id="action-1")

    assert first["characterDialogue"] == "좋아요. 작품이랑 일정은 맞춰 봐요."
    assert second["characterDialogue"] == first["characterDialogue"]
    assert first["settlement"] is not None
    assert second["settlement"]["digest"] == first["settlement"]["digest"]
    assert len(pipeline.user_final_calls) == 1
    assert len(pipeline.final_prompt_inputs) == 1
