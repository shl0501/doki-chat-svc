"""Internal scalar session selection; never contains dialogue or prompt content."""

from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True)
class SessionRunMetadata:
    run_id: str
    chapter_uid: UUID
    release_id: str
    predecessor_id: str | None
    status: str
    is_free_chat: bool
    has_archive: bool
    passed: bool
    state_version: int
    used_turns: int


@dataclass(frozen=True)
class SessionSelection:
    active_run_id: str | None
    lineage_tail_id: str | None
    eligible_predecessor_ids: tuple[str, ...]
    version: int | None
    runs: tuple[SessionRunMetadata, ...] = ()
