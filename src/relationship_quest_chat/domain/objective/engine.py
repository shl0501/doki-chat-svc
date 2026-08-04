from __future__ import annotations

import hashlib
from dataclasses import replace

from relationship_quest_chat.domain.objective.models import (
    OBJECTIVE_EVENT_RULE_SET_VERSION,
    ObjectiveActor,
    ObjectiveEventCandidate,
    ObjectiveEventLedger,
    ObjectiveEventRecord,
)


class ObjectiveEventRuleViolation(ValueError):
    """Raised when an objective transition is not a contiguous, auditable turn."""


class ObjectiveEventEngine:
    """Records validated objective acts and derives objective keys deterministically."""

    rule_set_version = OBJECTIVE_EVENT_RULE_SET_VERSION

    def apply(
        self,
        *,
        run_id: str,
        turn_no: int,
        ledger: ObjectiveEventLedger,
        candidates: tuple[ObjectiveEventCandidate, ...],
        user_message: str,
        character_dialogue: str,
    ) -> ObjectiveEventLedger:
        if run_id != ledger.run_id:
            raise ObjectiveEventRuleViolation("objective run_id does not match ledger")
        if ledger.rule_set_version != self.rule_set_version:
            raise ObjectiveEventRuleViolation("objective rule set version differs")
        if turn_no != ledger.processed_turns + 1:
            raise ObjectiveEventRuleViolation(
                f"expected objective turn {ledger.processed_turns + 1}, got {turn_no}"
            )
        if not user_message.strip() or not character_dialogue.strip():
            raise ObjectiveEventRuleViolation("objective source messages must not be empty")

        source_messages = {
            ObjectiveActor.USER: user_message.strip(),
            ObjectiveActor.CHARACTER: character_dialogue.strip(),
        }
        records = tuple(
            ObjectiveEventRecord(
                run_id=run_id,
                turn_no=turn_no,
                rule_set_version=self.rule_set_version,
                activity=candidate.activity,
                act=candidate.act,
                actor=candidate.actor,
                evidence=candidate.evidence,
                source_message_digest=hashlib.sha256(
                    source_messages[candidate.actor].encode()
                ).hexdigest(),
            )
            for candidate in candidates
        )
        return replace(
            ledger,
            processed_turns=turn_no,
            records=(*ledger.records, *records),
        )
