from __future__ import annotations

from typing import Any, Protocol

from relationship_quest_chat.application.run_support import RunRecord


class TurnRecovery(Protocol):
    def replay(self, rec: RunRecord, client_message_id: str) -> dict[str, Any] | None: ...

    def retry_pending_assessment(self, rec: RunRecord) -> None: ...


class ChapterSettlement(Protocol):
    def handle_final(
        self,
        rec: RunRecord,
        message: str,
        evidence: str,
        prev: dict[str, int],
        *,
        client_message_id: str | None = None,
    ) -> dict[str, Any]: ...

    def retry_final(
        self, rec: RunRecord, *, client_message_id: str | None = None
    ) -> dict[str, Any]: ...

    def resume_no_proposal_settlement(self, rec: RunRecord) -> dict[str, Any]: ...

    def await_assessment_barrier(
        self, rec: RunRecord, *, cutoff: int, turn_unchanged: bool = False
    ) -> None: ...

    def resume_settlement(
        self, rec: RunRecord, *, terminal_action_present: bool = False
    ) -> None: ...
