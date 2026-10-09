"""Execution metadata and immutable dialogue deltas, separate from full history."""

from dataclasses import dataclass
from uuid import UUID

from relationship_quest_chat.domain.chapter.models import ChapterStatus
from relationship_quest_chat.domain.chapter.snapshot import DialogueTurn
from relationship_quest_chat.domain.content.aggregates import (
    DEFAULT_CONTENT_LOCALE,
    AggregateVersionRef,
)


@dataclass(frozen=True, slots=True)
class RunAggregateState:
    meaningful_count: int
    distinct_positive_reasons: tuple[str, ...]
    flags: frozenset[str]
    blockers: frozenset[str]
    recent_turn_reasons: tuple[frozenset[str], ...]
    assessed_through_turn: int


@dataclass(frozen=True, slots=True)
class RunExecutionState:
    run_id: str
    owner_id: str
    character_uid: UUID
    chapter_uid: UUID
    state_version: int
    control_version: int
    status: ChapterStatus
    used_turns: int
    assessed_through_turn: int
    turn_limit: int | None
    admission_closed: bool
    cutoff_turn: int | None
    content_ref: AggregateVersionRef
    aggregate: RunAggregateState
    meeting_context: str | None = None
    background: str | None = None
    user_display_name: str | None = None
    opening_dialogue: str | None = None
    carryover_from_run_id: str | None = None
    #: 이 run이 pin한 콘텐츠 언어(chapter_runs.locale). 턴 관찰 블록의 언어를 고른다.
    locale: str = DEFAULT_CONTENT_LOCALE


@dataclass(frozen=True, slots=True)
class DialogueDelta:
    run_id: str
    status: ChapterStatus
    turn: DialogueTurn


@dataclass(frozen=True, slots=True)
class StoredDialogue:
    turn_no: int
    route: str
    user_message: str
    character_dialogue: str


def append_dialogue_delta(
    state: RunExecutionState, *, user_message: str, character_dialogue: str
) -> DialogueDelta:
    """Normal-turn scalar transition, matching ChapterRuntime.commit_dialogue."""
    if state.status is not ChapterStatus.ACTIVE:
        raise ValueError(f"dialogue cannot be committed while chapter is {state.status.value}")
    turn_no = state.used_turns + 1
    if state.turn_limit is not None and turn_no > state.turn_limit:
        raise ValueError("dialogue exceeds the chapter turn limit")
    status = (
        ChapterStatus.RESOLVING
        if state.turn_limit is not None and turn_no == state.turn_limit
        else ChapterStatus.ACTIVE
    )
    return DialogueDelta(
        state.run_id,
        status,
        DialogueTurn(turn_no, user_message.strip(), character_dialogue.strip()),
    )
