"""Active content constrains speech acts during the single actor generation."""

from __future__ import annotations

import json

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.domain.content.resolvers import list_quests, resolve_quest_chapter
from tests.support.content import active_chapter_count, active_frame_revision
from tests.support.paths import DATA_DIR

DATA = DATA_DIR


def test_spoken_frame_restores_turn_yielding_without_a_second_stage() -> None:
    old = json.loads((DATA / "prompt_frames/split-frame-r5-v12.json").read_text())
    new = json.loads((DATA / "prompt_frames/split-frame-r5-v26.json").read_text())
    rule = "한 턴에 여러 화행을 쌓아 발언권을 오래 점유하지 않는다."
    assert rule in old["writer"]["spokenRegisterNorm"]
    assert rule in new["writer"]["spokenRegisterNorm"]
    assert "speechEdit" not in new["writer"]
    assert "보통 2~3문장" in new["writer"]["dialogueOutputContract"]
    assert "상대에게 턴을 넘긴다" in new["writer"]["normalTurnBlock"]


def test_all_twenty_active_chapters_use_single_call_speech_act_contract() -> None:
    source = FileContentSource(DATA)
    chapters = [
        resolve_quest_chapter(source, quest, binding.chapter_uid)
        for quest in list_quests(source)
        for binding in quest.chapters
    ]
    assert len(chapters) == active_chapter_count()
    assert {c.prompt_bundle.effective_frame_revision for c in chapters} == {active_frame_revision()}
    assert all(c.prompt_frame.writer.speech_edit_policy is None for c in chapters)
    for chapter in chapters:
        assert "대개 짧은 1~2문장" in chapter.prompt_bundle.dialogue.contract
        # 2026-09-25: 길이 상한을 3문장으로 내렸다(인계 문서 7-4).
        assert "3문장을 넘기지 않는다" in chapter.prompt_bundle.dialogue.contract
        assert "4문장" not in chapter.prompt_bundle.dialogue.contract
