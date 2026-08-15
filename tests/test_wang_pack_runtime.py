from relationship_quest_chat.adapters.http.service import PocRunStore
from relationship_quest_chat.application.run_support import CHAPTER_OPENING_LINE
from relationship_quest_chat.domain.chapter.models import MeetingContext
from relationship_quest_chat.domain.chapter.module_registry import (
    UnknownChapterModule,
    chapter_module,
)
from tests.chapter_unlock import seed_chapter_unlock
from tests.test_poc_live_generation import (
    ScriptedPipeline,
    ScriptedPipelineFactory,
    StubAssessment,
    StubDialogue,
    simple_assessment,
)


def test_wang_catalog_is_the_photo_pack() -> None:
    store = PocRunStore(pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()))
    body = store.character_catalog("wang-dagyeong")
    assert [c["chapterId"] for c in body["chapters"]] == [
        "WANG_FIRST_MEETING_NIGHT_STORE",
        "WANG_FIRST_DATE_PHOTO_BOOTH",
        "WANG_SOME_DATE_POJANG",
    ]
    assert "FIRST_MEETING_CAFE" not in {c["chapterId"] for c in body["chapters"]}
    assert body["chapters"][0]["title"] == "친해지기"
    # Task 6 card copy: PHOTO lives on ObjectiveActivity, not this string.
    assert body["chapters"][0]["goal"] == "대화를 나누고 다음 만남을 신청해 수락받는다"


def test_wang_session_opens_without_a_module() -> None:
    store = PocRunStore(pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()))
    try:
        chapter_module("WANG_FIRST_MEETING_NIGHT_STORE")
        raise AssertionError("wang chapter must not be registered")
    except UnknownChapterModule:
        pass
    created = store.create(
        character_id="wang-dagyeong",
        chapter_id="WANG_FIRST_MEETING_NIGHT_STORE",
        run_id="run_wang_open",
        user_id="user_wang",
    )
    assert created["messages"] == [
        {"turnNo": 0, "role": "character", "text": CHAPTER_OPENING_LINE}
    ]
    assert created["chapter"]["title"] == "친해지기"


def test_wang_cannot_start_han_seoyun_chapter_id() -> None:
    store = PocRunStore(pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()))
    try:
        store.create(
            character_id="wang-dagyeong",
            chapter_id="FIRST_MEETING_CAFE",
            run_id="run_wang_old",
            user_id="user_wang",
        )
    except ValueError as exc:
        assert "quest" in str(exc).lower() or "chapter" in str(exc).lower()
    else:
        raise AssertionError("shared han id must not create a wang run")


def test_wang_first_meeting_defaults_meeting_context_to_chance_encounter() -> None:
    pipeline = ScriptedPipeline(
        dialogue_script=[StubDialogue("반가워요.")],
        assess_script=[StubAssessment(simple_assessment())],
    )
    store = PocRunStore(pipeline_factory=ScriptedPipelineFactory(pipeline))
    run = store.create(
        character_id="wang-dagyeong",
        chapter_id="WANG_FIRST_MEETING_NIGHT_STORE",
        user_id="user_wang_ctx",
    )

    store.send_message(run["runId"], "안녕하세요.", user_id="user_wang_ctx")

    assert (
        pipeline.dialogue_prompt_inputs[0].meeting_context is MeetingContext.CHANCE_ENCOUNTER
    )


def test_wang_first_meeting_keeps_explicit_arranged_introduction() -> None:
    pipeline = ScriptedPipeline(
        dialogue_script=[StubDialogue("반가워요.")],
        assess_script=[StubAssessment(simple_assessment())],
    )
    store = PocRunStore(pipeline_factory=ScriptedPipelineFactory(pipeline))
    run = store.create(
        character_id="wang-dagyeong",
        chapter_id="WANG_FIRST_MEETING_NIGHT_STORE",
        meeting_context="ARRANGED_INTRODUCTION",
        user_id="user_wang_arranged",
    )

    store.send_message(run["runId"], "안녕하세요.", user_id="user_wang_arranged")

    assert (
        pipeline.dialogue_prompt_inputs[0].meeting_context
        is MeetingContext.ARRANGED_INTRODUCTION
    )


def test_wang_later_chapters_drop_meeting_context() -> None:
    pipeline = ScriptedPipeline(
        dialogue_script=[StubDialogue("사진 찍자.")],
        assess_script=[StubAssessment(simple_assessment())],
    )
    store = PocRunStore(pipeline_factory=ScriptedPipelineFactory(pipeline))
    seed_chapter_unlock(
        store,
        "wang-dagyeong",
        "WANG_FIRST_DATE_PHOTO_BOOTH",
        user_id="user_wang_ch2",
    )
    run = store.create(
        character_id="wang-dagyeong",
        chapter_id="WANG_FIRST_DATE_PHOTO_BOOTH",
        meeting_context="CHANCE_ENCOUNTER",
        user_id="user_wang_ch2",
    )

    store.send_message(run["runId"], "잘 나왔다.", user_id="user_wang_ch2")

    assert pipeline.dialogue_prompt_inputs[0].meeting_context is None
