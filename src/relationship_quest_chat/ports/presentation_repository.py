from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from relationship_quest_chat.domain.turn_output import (
    PresentationJob,
    TurnOutput,
    TurnOutputEvent,
)


@dataclass(frozen=True, slots=True)
class PresentationRunContext:
    """Transcript and voice projection required by presentation, without content."""

    character_uid: UUID
    user_id: str
    voice_set: str | None
    transcript: tuple[dict[str, str], ...]


class PresentationRepository(Protocol):
    def load_presentation_context(self, run_id: str) -> PresentationRunContext: ...

    def claim_presentation_jobs(
        self, *, batch: int, lease_seconds: float
    ) -> tuple[PresentationJob, ...]: ...

    def renew_presentation_lease(
        self, job_id: str, *, claim_version: int, lease_seconds: float
    ) -> PresentationJob: ...

    def complete_presentation(
        self, job_id: str, output: TurnOutput, *, claim_version: int
    ) -> tuple[TurnOutputEvent, ...]: ...

    def fail_presentation_job(
        self,
        job_id: str,
        *,
        claim_version: int,
        error_code: str,
        retry_delay_seconds: float | None,
    ) -> None: ...

    def recover_expired_presentation_leases(self) -> int: ...


__all__ = ["PresentationRepository", "PresentationRunContext"]
