"""The incremental serializer must match canonical rows without historical copies."""

from dataclasses import replace

import pytest

from relationship_quest_chat.adapters.storage.chapter_serde import (
    ChapterSerdeError,
    dialogue_delta_from_snapshots,
    dialogue_delta_row,
    snapshot_to_rows,
)
from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
from relationship_quest_chat.adapters.storage.postgres.repository import _added_rows
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from tests.support.free_chat_storage import free_chat_content, new_run


@pytest.mark.parametrize("history", [0, 10, 100, 1000])
def test_incremental_dialogue_row_matches_full_serializer(history):
    repository = InMemoryChapterRunRepository()
    before = new_run(repository, "delta", free_chat_content(repository))
    runtime = ChapterRuntime()
    for index in range(history):
        before = runtime.commit_dialogue(
            before, user_message=f"user {index}", character_dialogue=f"reply {index}"
        )
    after = runtime.commit_dialogue(
        before, user_message="last user", character_dialogue="last reply"
    )
    expected = _added_rows(snapshot_to_rows(before), snapshot_to_rows(after))
    delta = dialogue_delta_from_snapshots(before, after)
    assert expected["dialogue_turns"] == [dialogue_delta_row(delta)]
    assert all(not rows for name, rows in expected.items() if name != "dialogue_turns")
    assert delta.status is after.status
    assert delta.turn.turn_no == history + 1


def test_delta_rejects_rewriting_committed_history():
    repository = InMemoryChapterRunRepository()
    runtime = ChapterRuntime()
    before = new_run(repository, "delta", free_chat_content(repository))
    before = runtime.commit_dialogue(
        before, user_message="first user", character_dialogue="first reply"
    )
    after = runtime.commit_dialogue(
        before, user_message="last user", character_dialogue="last reply"
    )
    after = replace(
        after,
        dialogue_turns=(
            replace(after.dialogue_turns[0], user_message="rewritten"),
            after.dialogue_turns[1],
        ),
    )
    with pytest.raises(ChapterSerdeError, match="historical dialogue"):
        dialogue_delta_from_snapshots(before, after)
