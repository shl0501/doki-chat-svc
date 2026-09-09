"""Small, uncached control snapshot; no dialogue or assessment payloads."""

from dataclasses import dataclass
from uuid import UUID

from relationship_quest_chat.domain.chapter.models import ChapterStatus
from relationship_quest_chat.domain.content.aggregates import AggregateVersionRef


@dataclass(frozen=True, slots=True)
class RunControlState:
    run_id: str
    owner_id: str
    character_uid: UUID
    chapter_uid: UUID
    state_version: int
    admission_closed: bool
    status: ChapterStatus
    turn_limit: int | None
    used_turns: int
    assessed_through_turn: int
    cutoff_turn: int | None
    content_ref: AggregateVersionRef

    @property
    def remaining_turns(self) -> int | None:
        return None if self.turn_limit is None else max(self.turn_limit - self.used_turns, 0)
