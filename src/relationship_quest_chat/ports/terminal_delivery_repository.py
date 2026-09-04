from __future__ import annotations

from enum import StrEnum
from typing import Protocol

from relationship_quest_chat.domain.turn_output import (
    TerminalDeliveryJob,
    TerminalDeliveryQueueSnapshot,
)


class TerminalDeliveryOutcome(StrEnum):
    APPLIED = "applied"
    OBSOLETE = "obsolete"


class TerminalDeliveryRepository(Protocol):
    """Lease-backed outbox of terminal generation events owed to the platform api."""

    def claim_terminal_delivery_jobs(
        self, *, batch: int, lease_seconds: float
    ) -> tuple[TerminalDeliveryJob, ...]: ...

    def renew_terminal_delivery_lease(
        self, event_id: int, *, claim_version: int, lease_seconds: float
    ) -> TerminalDeliveryJob: ...

    def complete_terminal_delivery(self, event_id: int, *, claim_version: int) -> None: ...

    def retry_terminal_delivery_job(
        self,
        event_id: int,
        *,
        claim_version: int,
        error_code: str,
        retry_delay_seconds: float,
        last_http_status: int | None = None,
    ) -> None: ...

    def dead_letter_terminal_delivery_job(
        self,
        event_id: int,
        *,
        claim_version: int,
        error_code: str,
        last_http_status: int | None = None,
    ) -> None: ...

    def recover_expired_terminal_delivery_leases(self) -> int: ...

    def terminal_delivery_queue_snapshot(self) -> TerminalDeliveryQueueSnapshot: ...


class TerminalDeliveryClient(Protocol):
    """Pushes one terminal event to the platform api; raises on any non-acceptance."""

    def deliver(self, job: TerminalDeliveryJob) -> TerminalDeliveryOutcome: ...


__all__ = [
    "TerminalDeliveryClient",
    "TerminalDeliveryOutcome",
    "TerminalDeliveryRepository",
]
