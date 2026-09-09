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
        records = self.project_records(
            run_id=run_id,
            turn_no=turn_no,
            ledger_run_id=ledger.run_id,
            processed_turns=ledger.processed_turns,
            rule_set_version=ledger.rule_set_version,
            candidates=candidates,
            character_dialogue=character_dialogue,
            user_message=user_message,
        )
        return replace(ledger, processed_turns=turn_no, records=(*ledger.records, *records))

    def project_records(
        self,
        *,
        run_id: str,
        turn_no: int,
        ledger_run_id: str,
        processed_turns: int,
        rule_set_version: str,
        candidates: tuple[ObjectiveEventCandidate, ...],
        user_message: str,
        character_dialogue: str,
    ) -> tuple[ObjectiveEventRecord, ...]:
        if run_id != ledger_run_id:
            raise ObjectiveEventRuleViolation("objective run_id does not match ledger")
        if rule_set_version != self.rule_set_version:
            raise ObjectiveEventRuleViolation("objective rule set version differs")
        if turn_no != processed_turns + 1:
            raise ObjectiveEventRuleViolation(
                f"expected objective turn {processed_turns + 1}, got {turn_no}"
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
        return tuple(records)
