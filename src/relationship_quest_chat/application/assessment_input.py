from __future__ import annotations

from uuid import UUID

from relationship_quest_chat.application.chapter_runtime import ChapterSnapshot
from relationship_quest_chat.application.errors import RuntimeUseCaseError
from relationship_quest_chat.application.run_support import history_from_turns
from relationship_quest_chat.domain.chapter.models import (
    ChapterOutcome,
    ChapterStatus,
    MeetingContext,
)
from relationship_quest_chat.domain.chapter.transcript import (
    ChapterDialogueArchive,
    build_free_chat_archive,
    build_successful_chapter_archive,
)
from relationship_quest_chat.domain.prompting.split import AssessmentPromptInput
from relationship_quest_chat.ports.chapter_run_repository import (
    ChapterRunRepository,
    PersistedRun,
)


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


def build_pending_assessment_prompt_input(
    snapshot: ChapterSnapshot,
    *,
    user_message: str,
    meeting_context: MeetingContext | None,
    prior_archives: tuple[ChapterDialogueArchive, ...] = (),
) -> AssessmentPromptInput:
    """아직 커밋되지 않은 턴의 assessor 입력(SDD 09 §8.2).

    `build_assessment_prompt_input`과 달리 전사에서 이번 턴을 찾지 않는다 — 아직 없다.
    history는 커밋된 턴 전부이고, 현재 사용자 발화는 admission이 받아 둔 원문이다.
    """

    return AssessmentPromptInput(
        chapter_key=snapshot.contract.chapter_key,
        scene_key=snapshot.contract.scene_key,
        meeting_context=meeting_context,
        history=history_from_turns(snapshot.dialogue_turns),
        current_user_message=user_message,
        character_dialogue=None,
        prior_chapter_transcripts=prior_archives,
    )


def pass_archive_of(
    snapshot: ChapterSnapshot,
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
    return build_successful_chapter_archive(snapshot, chapter_uid=chapter_uid)


def lineage_archive_of(
    snapshot: ChapterSnapshot,
    *,
    chapter_uid: UUID,
) -> ChapterDialogueArchive | None:
    """The archive this run contributes to the carryover lineage, or None.

    One dispatch, on an **absent value**: a run whose contract owns a gate table
    contributes only if it passed that gate (`pass_archive_of`), while a gate-less
    run — a call — has nothing to settle and contributes the dialogue it actually
    played once it is COMPLETED. A call that was ended before a single turn was
    exchanged contributes nothing, which is not corruption but an empty call.

    Callers walking the `carryover_from_run_id` chain use this rather than
    `pass_archive_of`, so a call sits in the lineage like any other chapter.
    """

    if snapshot.contract.gate_table is not None:
        return pass_archive_of(snapshot, chapter_uid=chapter_uid)
    if snapshot.status is not ChapterStatus.COMPLETED or not snapshot.dialogue_turns:
        return None
    return build_free_chat_archive(snapshot, chapter_uid=chapter_uid)


def lineage_archives_for(
    repository: ChapterRunRepository,
    persisted: PersistedRun,
) -> tuple[ChapterDialogueArchive, ...]:
    """The archives `persisted` inherited from its ancestors, oldest first.

    Walks `carryover_from_run_id` through the repository and projects each ancestor
    with `lineage_archive_of`, so a call sits in the chain exactly like a gated
    chapter. Writer preparation and request-owned run projections share this
    iterative walk; neither retains ancestor RunRecords in the process.

    An ancestor that contributes nothing is a lineage that cannot be honoured, not a
    silently shorter chain: the run was told to carry that predecessor over.
    """

    chain: list[ChapterDialogueArchive] = []
    seen: set[str] = set()
    ancestor_id = persisted.carryover_from_run_id
    owner = persisted.user_id
    while ancestor_id is not None:
        if ancestor_id in seen:
            raise ValueError(f"carryover lineage has a cycle at {ancestor_id}")
        seen.add(ancestor_id)
        ancestor = repository.load_run(ancestor_id, user_id=owner)
        content = ancestor.content
        if (
            content.character.character_uid != ancestor.character_uid
            or content.chapter.chapter_uid != ancestor.chapter_uid
            or content.chapter.contract.chapter_key != ancestor.snapshot.contract.chapter_key
        ):
            raise RuntimeUseCaseError("persisted run content differs from the run identity")
        archive = lineage_archive_of(
            ancestor.snapshot,
            chapter_uid=ancestor.chapter_uid,
        )
        if archive is None:
            raise ValueError(f"carryover ancestor has no lineage archive: {ancestor_id}")
        chain.append(archive)
        ancestor_id = ancestor.carryover_from_run_id
    return tuple(reversed(chain))
