from __future__ import annotations

from uuid import UUID

from relationship_quest_chat.application.chapter_runtime import ChapterSnapshot
from relationship_quest_chat.application.run_support import history_from_turns
from relationship_quest_chat.domain.chapter.models import (
    ChapterOutcome,
    ChapterStatus,
    MeetingContext,
)
from relationship_quest_chat.domain.chapter.transcript import (
    ChapterDialogueArchive,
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
        chapter_key=snapshot.contract.chapter_key,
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
    snapshot: ChapterSnapshot,
    quest_session_id: str,
    *,
    chapter_uid: UUID,
) -> ChapterDialogueArchive | None:
    """This run's own PASS archive, or None if it did not complete with PASS.

    A pure projection of the run's transcript, so it is rebuilt on rehydration rather
    than stored — the archive can never disagree with the dialogue rows it comes from.

    Both completed shapes project. A legacy run carries its terminal proposal and the
    character's reply; a settlement-only run, closed by the finalize command, carries
    only the ordinary turns it really played. `None` therefore means exactly one
    thing — this run did not complete with PASS — and a durable settlement-only
    completion is a full carryover source rather than a run with no memory.

    `ChapterTranscriptViolation` propagates. A half-written terminal pair,
    non-contiguous turn numbers, a PASS with no dialogue at all, or a settlement whose
    target stage disagrees with the contract are corruption, not an expected shape;
    swallowing them here would convert a loud storage bug into a silently missing
    archive — precisely the visibility this projection exists to provide.
    """

    if snapshot.status is not ChapterStatus.COMPLETED:
        return None
    if snapshot.settlement is None or snapshot.settlement.outcome is not ChapterOutcome.PASS:
        return None
    return build_successful_chapter_archive(
        snapshot, quest_session_id, chapter_uid=chapter_uid
    )
