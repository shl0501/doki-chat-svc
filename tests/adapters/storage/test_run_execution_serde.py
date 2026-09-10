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


@pytest.mark.parametrize("history", [0, 10, 100, 1000])
def test_projection_delta_matches_canonical_rows_with_full_ledger(history):
    from relationship_quest_chat.adapters.storage.chapter_serde import assessment_projection_delta
    from relationship_quest_chat.domain.assessment.models import TurnAssessment
    from tests.support.run_scenarios import MUSICAL_LINE, musical_disclosure

    repository = InMemoryChapterRunRepository()
    snapshot = new_run(repository, "projection_delta", free_chat_content(repository))
    runtime = ChapterRuntime()
    assessment = TurnAssessment(topic_event_candidates=(musical_disclosure(),))
    for turn_no in range(1, history + 2):
        before = runtime.commit_dialogue(
            snapshot, user_message="hello", character_dialogue=MUSICAL_LINE
        )
        snapshot = runtime.submit_assessment(before, turn_no=turn_no, assessment=assessment)
    plan, aggregate = assessment_projection_delta(before, snapshot)
    canonical = snapshot_to_rows(snapshot)
    assert plan == _added_rows(snapshot_to_rows(before), canonical)
    assert aggregate == canonical.aggregate
    assert len(plan["relationship_events"]) == 1
    assert len(plan["topic_events"]) == 1
    assert len(snapshot.evidence_ledger.records) == history + 1


def test_projection_delta_rejects_historical_evidence_rewrite():
    from relationship_quest_chat.adapters.storage.chapter_serde import assessment_projection_delta
    from relationship_quest_chat.domain.assessment.models import TurnAssessment

    repository = InMemoryChapterRunRepository()
    runtime = ChapterRuntime()
    snapshot = new_run(repository, "projection_rewrite", free_chat_content(repository))
    for turn_no in (1, 2):
        before = runtime.commit_dialogue(snapshot, user_message="hi", character_dialogue="hello")
        snapshot = runtime.submit_assessment(before, turn_no=turn_no, assessment=TurnAssessment())
    ledger = snapshot.evidence_ledger
    changed = replace(ledger.records[0], proposal_digest="rewritten")
    after = replace(snapshot, evidence_ledger=replace(ledger, records=(changed, ledger.records[1])))
    with pytest.raises(ChapterSerdeError, match="historical evidence_ledger"):
        assessment_projection_delta(before, after)
