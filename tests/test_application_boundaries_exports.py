import importlib.util

from relationship_quest_chat.application.assessment_input import (
    build_assessment_prompt_input,
    pass_archive_of,
)
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime, DialogueTurn
from relationship_quest_chat.application.errors import (
    AssessmentBarrierTimeout,
    GenerationFailure,
)
from relationship_quest_chat.application.run_support import history_from_turns
from relationship_quest_chat.domain.chapter.models import MeetingContext


def test_generation_failure_carries_stage_and_turn_flag() -> None:
    err = GenerationFailure(stage="DIALOGUE", turn_unchanged=True)
    assert err.stage == "DIALOGUE"
    assert err.turn_unchanged is True


def test_history_from_turns_alternates_user_and_character() -> None:
    messages = history_from_turns(
        (
            DialogueTurn(turn_no=1, user_message="안녕", character_dialogue="반가워"),
        )
    )
    assert [item.role.value for item in messages] == ["user", "assistant"]
    assert messages[0].content == "안녕"
    assert messages[1].content == "반가워"


def test_moved_application_names_are_exported() -> None:
    timeout = AssessmentBarrierTimeout(
        run_id="run_1",
        cutoff_turn=1,
        assessed_through_turn=0,
        waited_seconds=0.25,
    )
    assert timeout.run_id == "run_1"
    assert timeout.turn_unchanged is False
    assert callable(build_assessment_prompt_input)
    assert callable(pass_archive_of)
    assert ChapterRuntime is not DialogueTurn
    assert MeetingContext.ARRANGED_INTRODUCTION.value == "ARRANGED_INTRODUCTION"


def test_retired_admin_control_planes_are_not_application_exports() -> None:
    assert importlib.util.find_spec("relationship_quest_chat.application.admin") is None
    assert (
        importlib.util.find_spec("relationship_quest_chat.application.content_control")
        is None
    )
