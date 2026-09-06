"""The active local graph opts into editing without changing actor instructions."""

from __future__ import annotations

import json
from pathlib import Path

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.domain.content.resolvers import list_quests, resolve_quest_chapter

DATA = Path(__file__).resolve().parents[1] / "data"


def test_spoken_frame_changes_only_optional_edit_policy() -> None:
    old = json.loads((DATA / "prompt_frames/split-frame-r5-v15.json").read_text())
    new = json.loads((DATA / "prompt_frames/split-frame-r5-v25.json").read_text())
    policy = new["writer"].pop("speechEdit")
    assert policy["targetSentenceCount"] == 3
    assert policy["targetCharacters"] == 120
    assert policy["maxSentenceCount"] == 4
    assert policy["maxCharacters"] == 400
    assert "원문의 문장을 그대로 선택한다" in policy["instruction"]
    assert "거절·보류·동의·약속·말 놓기 제안" in policy["instruction"]
    new["promptFrameRevision"] = old["promptFrameRevision"]
    assert new == old


def test_all_twenty_active_chapters_pin_spoken_frame() -> None:
    source = FileContentSource(DATA)
    chapters = [
        resolve_quest_chapter(source, quest, binding.chapter_uid)
        for quest in list_quests(source)
        for binding in quest.chapters
    ]
    assert len(chapters) == 20
    assert {c.prompt_bundle.effective_frame_revision for c in chapters} == {"split-frame-r5-v25"}
    assert all(c.prompt_frame.writer.speech_edit_policy is not None for c in chapters)
