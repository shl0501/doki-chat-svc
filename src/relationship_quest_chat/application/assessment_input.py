from __future__ import annotations

from relationship_quest_chat.application.chapter_runtime import ChapterSnapshot
from relationship_quest_chat.application.run_support import history_from_turns
from relationship_quest_chat.domain.chapter.models import (
    ChapterOutcome,
    ChapterStatus,
    MeetingContext,
)
from relationship_quest_chat.domain.chapter.transcript import (
    ChapterDialogueArchive,
    ChapterTranscriptViolation,
    build_successful_chapter_archive,
)
from relationship_quest_chat.domain.prompting.split import AssessmentPromptInput


def build_assessment_prompt_input(
    snapshot: ChapterSnapshot,
    *,
    turn_no: int,
    meeting_context: MeetingContext | None,
    prior_archives: tuple[ChapterDialogueArchive, ...] = (),
) -> AssessmentPromptInput:
    """The assessor input for one **already committed** turn of `snapshot`.

    Reads everything from the persisted transcript rather than from whatever the
    caller happens to hold: the turn's own user message and character line come from
    the committed `DialogueTurn`, and `history` is every turn before it. That is what
    lets the same builder serve both callers — `RunStore.send_message`, which has
    just committed the turn inline, and the outbox worker, which only ever sees the
    run as the repository stored it (spec §6: the assessor call happens outside the
    transaction that committed the dialogue, possibly in another process).
    """

    turn = next((turn for turn in snapshot.dialogue_turns if turn.turn_no == turn_no), None)
    if turn is None:
        raise ValueError(f"run {snapshot.run_id} has no committed dialogue turn {turn_no}")
    return AssessmentPromptInput(
        chapter_id=snapshot.contract.chapter_id,
        scene_key=snapshot.contract.scene_key,
        meeting_context=meeting_context,
        history=history_from_turns(
            tuple(earlier for earlier in snapshot.dialogue_turns if earlier.turn_no < turn_no)
        ),
        current_user_message=turn.user_message,
        character_dialogue=turn.character_dialogue,
        prior_chapter_transcripts=prior_archives,
    )


def pass_archive_of(
    snapshot: ChapterSnapshot, quest_session_id: str
) -> ChapterDialogueArchive | None:
    """This run's own PASS archive, or None if it did not complete with PASS.

    A pure projection of the run's transcript, so it is rebuilt on rehydration rather
    than stored — the archive can never disagree with the dialogue rows it comes from.

    A settlement-only PASS run has no terminal proposal/final-dialogue pair, which the
    archive builder still requires, so it projects to `None` here rather than raising.
    This is the same "no archive available" answer the non-PASS branches above give,
    and it must stay an answer rather than an error: `pass_archive_of` runs on every
    run load (`RunHandle.sync`/`rehydrate`), so raising would make an already-settled
    chapter unreadable — its completion is durable, and reporting it is not optional.
    Teaching the archive to project an ordinary-dialogue-only transcript, and letting
    such a run serve as a carryover source, is Task 5's subject.
    """

    if snapshot.status is not ChapterStatus.COMPLETED:
        return None
    if snapshot.settlement is None or snapshot.settlement.outcome is not ChapterOutcome.PASS:
        return None
    try:
        return build_successful_chapter_archive(snapshot, quest_session_id)
    except ChapterTranscriptViolation:
        return None
