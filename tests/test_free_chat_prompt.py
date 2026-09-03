"""FREE_CHAT 챕터(박세라 영상통화)의 프롬프트 컴파일 계약.

번들이 실은 턴 블록이 frame 블록을 대체하고, 통화 archive가 선행 챕터 뒤에 반복돼도
계보 검증이 통과한다.
"""

from __future__ import annotations

import pytest

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.application.pipeline import DEFAULT_USER_PROFILE_DISPLAY_NAME
from relationship_quest_chat.domain.content.resolvers import (
    quest_for_character_uid,
    resolve_persona_v5,
    resolve_quest_chapter,
    resolve_relationship_profile,
)
from relationship_quest_chat.domain.prompting.modular_frames import resolve_character_context
from relationship_quest_chat.domain.prompting.split import (
    DialoguePromptInput,
    OpeningPromptInput,
    compiler_for_bundle,
)
from relationship_quest_chat.domain.relationship.models import Stage
from tests.content_contracts import DATA
from tests.free_chat_contracts import (
    PARK_SERA_CH1_UID,
    PARK_SERA_CH2_UID,
    PARK_SERA_CH3_UID,
    PARK_SERA_CHARACTER_UID,
    PARK_SERA_VIDEO_CALL_UID,
)
from tests.support.archives import make_pass_archive


def _resolved(background: str | None = None):
    source = FileContentSource(DATA)
    quest = quest_for_character_uid(source, PARK_SERA_CHARACTER_UID)
    content = resolve_quest_chapter(source, quest, PARK_SERA_VIDEO_CALL_UID)
    persona = resolve_persona_v5(source, quest.persona_revision)
    profile = resolve_relationship_profile(source, content.binding.profile_revision)
    assets = content.background_assets[background] if background else content.assets
    return quest, content, persona, profile, assets


def _chain(*calls: int):
    base = (
        make_pass_archive(PARK_SERA_CH1_UID, Stage.ACQUAINTANCE),
        make_pass_archive(PARK_SERA_CH2_UID, Stage.FLIRTING),
        make_pass_archive(PARK_SERA_CH3_UID, Stage.DATING),
    )
    return base + tuple(make_pass_archive(PARK_SERA_VIDEO_CALL_UID, Stage.DATING) for _ in calls)


def _text(compiled) -> str:
    return "\n".join(message.content for message in compiled.messages)


def test_free_chat_dialogue_uses_bundle_turn_block_and_selected_background() -> None:
    quest, content, persona, profile, assets = _resolved("CLUB")
    compiler = compiler_for_bundle(
        content.prompt_bundle, content.prompt_frame, chapter_definition=content.definition
    )
    compiled = compiler.compile_dialogue(
        persona=persona,
        relationship_profile=profile,
        assets=assets,
        contract=content.contract,
        prompt_input=DialoguePromptInput(
            chapter_key=content.contract.chapter_key,
            scene_key=content.contract.scene_key,
            meeting_context=None,
            history=(),
            current_user_message="뭐 해?",
            user_display_name=DEFAULT_USER_PROFILE_DISPLAY_NAME,
            prior_chapter_transcripts=_chain(1),
        ),
        required_predecessors=quest.predecessors(PARK_SERA_VIDEO_CALL_UID),
        chapter_uid=PARK_SERA_VIDEO_CALL_UID,
    )
    text = _text(compiled)
    assert "[FREE_CHAT_TURN]" in text
    assert "[NORMAL_DIALOGUE_TURN]" not in text
    assert "[LOOP_DECISION_LADDER]" in text
    assert "클럽" in text
    assert "라운지에서 화면 너머로" not in text
    assert text.count(f"PAST_CHAPTER_START: {PARK_SERA_VIDEO_CALL_UID}") == 1
    assert "applies_to_stage=DATING" in text


def test_free_chat_opening_uses_bundle_opening_block() -> None:
    quest, content, persona, profile, assets = _resolved()
    compiler = compiler_for_bundle(
        content.prompt_bundle, content.prompt_frame, chapter_definition=content.definition
    )
    compiled = compiler.compile_opening(
        persona=persona,
        relationship_profile=profile,
        assets=assets,
        contract=content.contract,
        prompt_input=OpeningPromptInput(
            chapter_key=content.contract.chapter_key,
            scene_key=content.contract.scene_key,
            meeting_context=None,
            user_display_name=DEFAULT_USER_PROFILE_DISPLAY_NAME,
            prior_chapter_transcripts=_chain(),
        ),
        required_predecessors=quest.predecessors(PARK_SERA_VIDEO_CALL_UID),
        chapter_uid=PARK_SERA_VIDEO_CALL_UID,
    )
    text = _text(compiled)
    assert "[FREE_CHAT_OPENING_TURN]" in text
    assert "[SESSION_OPENING_TURN]" not in text


def test_free_chat_context_accepts_repeated_call_archives_after_the_prefix() -> None:
    quest, content, persona, profile, assets = _resolved()
    required = quest.predecessors(PARK_SERA_VIDEO_CALL_UID)
    resolve_character_context(
        persona=persona,
        relationship_profile=profile,
        contract=content.contract,
        assets=assets,
        prior_chapter_transcripts=_chain(1, 1),
        required_predecessors=required,
        chapter_uid=PARK_SERA_VIDEO_CALL_UID,
    )
    with pytest.raises(ValueError, match="prior archive chapter order differs"):
        resolve_character_context(
            persona=persona,
            relationship_profile=profile,
            contract=content.contract,
            assets=assets,
            prior_chapter_transcripts=_chain(1)[1:],
            required_predecessors=required,
            chapter_uid=PARK_SERA_VIDEO_CALL_UID,
        )
    foreign = _chain() + (make_pass_archive(PARK_SERA_CH2_UID, Stage.DATING),)
    with pytest.raises(
        ValueError, match="free chat archives after the predecessors must be this chapter"
    ):
        resolve_character_context(
            persona=persona,
            relationship_profile=profile,
            contract=content.contract,
            assets=assets,
            prior_chapter_transcripts=foreign,
            required_predecessors=required,
            chapter_uid=PARK_SERA_VIDEO_CALL_UID,
        )


def test_free_chat_compile_requires_the_chapter_uid() -> None:
    quest, content, persona, profile, assets = _resolved()
    with pytest.raises(ValueError, match="free chat compile requires the chapter uid"):
        resolve_character_context(
            persona=persona,
            relationship_profile=profile,
            contract=content.contract,
            assets=assets,
            prior_chapter_transcripts=_chain(),
            required_predecessors=quest.predecessors(PARK_SERA_VIDEO_CALL_UID),
        )


def test_free_chat_bundle_has_no_assessor_or_final_writer() -> None:
    _, content, persona, profile, assets = _resolved()
    compiler = compiler_for_bundle(
        content.prompt_bundle, content.prompt_frame, chapter_definition=content.definition
    )
    assert content.prompt_bundle.assessment is None
    assert content.prompt_bundle.final_dialogue is None
    with pytest.raises(ValueError, match="this chapter has no assessor"):
        compiler.compile_assessment(
            persona=persona,
            relationship_profile=profile,
            assets=assets,
            contract=content.contract,
            prompt_input=None,  # type: ignore[arg-type]
        )
    with pytest.raises(ValueError, match="this chapter has no final writer"):
        compiler.compile_final_dialogue(
            persona=persona,
            relationship_profile=profile,
            assets=assets,
            contract=content.contract,
            prompt_input=None,  # type: ignore[arg-type]
        )
