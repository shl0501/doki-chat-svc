"""지금 마음 블록 — 관계 설정 v3의 문장이 사용자 마지막 말 바로 앞 SYSTEM으로 들어간다."""

from __future__ import annotations

from dataclasses import replace

import pytest

from relationship_quest_chat.adapters.content.local_registries import (
    LocalPersonaRegistry,
    LocalRelationshipProfileRegistry,
)
from relationship_quest_chat.domain.prompting.frame import PromptFrameError
from relationship_quest_chat.domain.prompting.models import ChatRole
from relationship_quest_chat.domain.prompting.modular_models import (
    R5_PERSONA_TYPES,
    R5Persona,
)
from relationship_quest_chat.domain.prompting.relationship_profiles import (
    RELATIONSHIP_PROFILE_SCHEMA_VERSION_V3,
    parse_relationship_profile,
)
from relationship_quest_chat.domain.prompting.split import (
    DialoguePromptInput,
    compiler_for_bundle,
)
from relationship_quest_chat.domain.relationship.mood import MoodStep
from tests.support.content import (
    ACTIVE_CH1_UID,
    ACTIVE_CHARACTER_UID,
    chapter_content,
    quest_spec,
)
from tests.support.paths import REPO_ROOT

_QUEST = quest_spec(ACTIVE_CHARACTER_UID)
_CONTENT = chapter_content(ACTIVE_CHARACTER_UID, ACTIVE_CH1_UID)
_PROFILES = LocalRelationshipProfileRegistry(REPO_ROOT / "data" / "relationship_profiles")


def _persona() -> R5Persona:
    persona = LocalPersonaRegistry(REPO_ROOT / "data" / "personas").resolve(_QUEST.persona_revision)
    assert isinstance(persona, R5_PERSONA_TYPES)
    return persona


def _compile(*, mood: MoodStep | None = None, profile=None):
    contract = _CONTENT.contract
    return compiler_for_bundle(
        _CONTENT.prompt_bundle, _CONTENT.prompt_frame, chapter_definition=_CONTENT.definition
    ).compile_dialogue(
        persona=_persona(),
        relationship_profile=profile or _PROFILES.resolve(_CONTENT.binding.profile_revision),
        prompt_input=DialoguePromptInput(
            chapter_key=contract.chapter_key,
            scene_key=contract.scene_key,
            meeting_context=None,
            history=(),
            current_user_message="안녕하세요.",
            mood=mood,
        ),
        contract=contract,
        assets=_CONTENT.assets,
        required_predecessors=(),
    )


def test_active_profile_is_v3_and_wire_has_no_fixed_ceilings() -> None:
    profile = _PROFILES.resolve(_CONTENT.binding.profile_revision)
    assert profile.schema_version == RELATIONSHIP_PROFILE_SCHEMA_VERSION_V3
    wire = "\n".join(message.content for message in _compile().messages)
    assert "disclosure_ceiling" not in wire
    assert "affection_ceiling" not in wire
    assert "상한" not in wire


def test_mood_block_sits_right_before_the_last_user_message() -> None:
    profile = _PROFILES.resolve(_CONTENT.binding.profile_revision)
    messages = _compile().messages
    assert messages[-1].role is ChatRole.USER
    block = messages[-2]
    assert block.role is ChatRole.SYSTEM
    # v39: 매 턴 블록은 지금 마음과 길이만 싣는다. 원하는 것·말하는 방식 문단과 떠올리기
    # 지시를 함께 실은 v38은 대사가 무거워져 원래 서빙에 블라인드 0:3으로 졌다.
    assert block.content.startswith("[지금 마음]\n" + profile.mood_range.start)
    assert "[말하기 전에]" not in block.content
    assert profile.scene_want not in block.content
    # 길이 기준은 앞쪽 계약보다 생성 직전에 둘 때 효과가 있어 블록 맨 끝에 둔다.
    assert block.content.rstrip().endswith("문장 수를 채우려고 말을 보태지 않는다.")
    assert "3문장을 넘기지 않는다" in block.content
    wire = "\n".join(message.content for message in _compile().messages)
    assert "4문장" not in wire


def test_presence_reason_moves_to_the_fixed_relationship_context() -> None:
    # 이유가 없으면 모델이 먼저 다가온 이유를 지어낸다(K26, 7-5). 매 턴 블록 대신 앞쪽
    # 관계 설정에 한 번 둔다.
    profile = _PROFILES.resolve(_CONTENT.binding.profile_revision)
    messages = _compile().messages
    assert "why_here=" + profile.presence_reason in messages[0].content
    assert profile.presence_reason not in messages[-2].content


@pytest.mark.parametrize("step", list(MoodStep))
def test_each_step_renders_its_own_sentence(step: MoodStep) -> None:
    profile = _PROFILES.resolve(_CONTENT.binding.profile_revision)
    block = _compile(mood=step).messages[-2].content
    assert profile.mood_range.text(step) in block
    others = {profile.mood_range.text(other) for other in MoodStep if other is not step}
    assert not any(text in block for text in others)


def test_prefix_before_the_block_does_not_depend_on_mood() -> None:
    down = _compile(mood=MoodStep.DOWN).messages
    top = _compile(mood=MoodStep.TOP).messages
    assert down[:-2] == top[:-2]


def test_frame_block_without_a_v3_profile_is_an_authoring_error() -> None:
    profile = _PROFILES.resolve(_CONTENT.binding.profile_revision)
    v2 = replace(
        profile,
        schema_version="chapter-relationship-profile-v2",
        disclosure_ceiling="옛 공개 한도",
        affection_expression_ceiling="옛 애정 한도",
        scene_want=None,
        presence_reason=None,
        speaking_way=None,
        mood_range=None,
    )
    with pytest.raises(PromptFrameError):
        _compile(profile=v2)


def _v3_payload(**changes):
    payload = {
        "schemaVersion": RELATIONSHIP_PROFILE_SCHEMA_VERSION_V3,
        "profileId": "p",
        "revision": "p-r1",
        "personaId": "x",
        "chapterId": "C",
        "appliesToStage": "STRANGER",
        "entryPosture": ["e"],
        "addresseeStance": "a",
        "speechLevel": "POLITE",
        "initiativePolicy": "i",
        "enabledLoopRefs": ["l"],
        "loopModifiers": [],
        "expressionDelta": ["d"],
        "sceneWant": "w",
        "presenceReason": "r",
        "speakingWay": "s",
        "moodRange": {"start": "st"},
        "trustedStory": None,
    }
    payload.update(changes)
    return payload


def test_v3_parser_accepts_start_only_and_rejects_partial_ranges() -> None:
    parsed = parse_relationship_profile("p-r1", _v3_payload(), "digest")
    assert parsed.mood_range.text(MoodStep.TOP) == "st"
    assert parsed.disclosure_ceiling is None
    with pytest.raises(ValueError):
        parse_relationship_profile(
            "p-r1", _v3_payload(moodRange={"start": "st", "top": "t"}), "digest"
        )
    with pytest.raises(ValueError):
        parse_relationship_profile(
            "p-r1", _v3_payload(disclosureCeiling="old"), "digest"
        )
