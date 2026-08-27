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

    A settlement-only PASS run has no terminal pair at all, which the archive builder
    still requires, so **that one shape** projects to `None` rather than raising — the
    same "no archive available" answer the non-PASS branches above give. It must stay
    an answer rather than an error because `pass_archive_of` runs on every run load
    (`RunHandle.sync`/`rehydrate`): raising would make an already-settled chapter
    unreadable, and its completion is durable. Teaching the archive to project an
    ordinary-dialogue-only transcript, and letting such a run serve as a carryover
    source, is Task 5's subject.

    Every **other** `ChapterTranscriptViolation` still propagates. A half-written
    terminal pair, non-contiguous turn numbers, or a settlement whose target stage
    disagrees with the contract are corruption, not an expected shape; swallowing them
    here would convert a loud storage bug into a silently missing archive — precisely
    the visibility this projection exists to provide.
    """

    if snapshot.status is not ChapterStatus.COMPLETED:
        return None
    if snapshot.settlement is None or snapshot.settlement.outcome is not ChapterOutcome.PASS:
        return None
    if snapshot.final_proposal is None and snapshot.final_character_dialogue is None:
        # Settlement-only completion: no terminal pair was ever written. Checked by
        # shape rather than by catching the builder's error, so a violation raised for
        # any other reason cannot be mistaken for this case.
        return None
    return build_successful_chapter_archive(snapshot, quest_session_id)
