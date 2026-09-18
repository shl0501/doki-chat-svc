"""병렬 assessor(SDD 09 §8.2)에서 이번 턴 캐릭터 대사가 없는 입력을 본다."""

from __future__ import annotations

import json

import pytest

from relationship_quest_chat.domain.prompting.split import AssessmentPromptInput
from tests.support.prompting import compile_active_assessment


@pytest.fixture
def compiled_assessment_prompt():
    return compile_active_assessment


def _input(**overrides):
    base = dict(
        chapter_key="FIRST_MEETING_CAFE",
        scene_key="CAFE_WINDOW_SEAT",
        meeting_context=None,
        history=(),
        current_user_message="오늘 커피 맛이 어때요?",
    )
    base.update(overrides)
    return AssessmentPromptInput(**base)


def test_character_dialogue_defaults_to_none():
    assert _input().character_dialogue is None


def test_blank_character_dialogue_is_still_rejected():
    with pytest.raises(ValueError, match="character dialogue"):
        _input(character_dialogue="   ")


def test_compiled_pair_omits_the_key_when_dialogue_is_absent(compiled_assessment_prompt):
    """병렬 호출에서는 이번 턴 캐릭터 대사가 아예 존재하지 않는다."""
    text = compiled_assessment_prompt(_input()).messages[-1].content
    payload = json.loads(text[text.index("{") : text.rindex("}") + 1])
    assert "characterDialogue" not in payload
    assert payload["userMessage"] == "오늘 커피 맛이 어때요?"


def test_compiled_pair_is_byte_identical_when_dialogue_is_present(compiled_assessment_prompt):
    """기존 커밋 경로의 wire는 한 바이트도 움직이면 안 된다."""
    with_dialogue = _input(character_dialogue="괜찮네요.")
    text = compiled_assessment_prompt(with_dialogue).messages[-1].content
    assert '"characterDialogue": "괜찮네요.", "userMessage"' in text
