from __future__ import annotations

import hashlib
from dataclasses import replace

from relationship_quest_chat.domain.topic.models import (
    TOPIC_EVENT_RULE_SET_VERSION,
    TopicActor,
    TopicEventCandidate,
    TopicEventKind,
    TopicEventLedger,
    TopicEventRecord,
)


class TopicEventRuleViolation(ValueError):
    """Raised when a topic event is not contiguous or grounded in committed dialogue."""


class TopicEventEngine:
    rule_set_version = TOPIC_EVENT_RULE_SET_VERSION

    def apply(
        self,
        *,
        run_id: str,
        turn_no: int,
        ledger: TopicEventLedger,
        candidates: tuple[TopicEventCandidate, ...],
        character_dialogue: str,
        user_message: str = "",
        allowed_candidate_ids: frozenset[str] = frozenset(),
    ) -> TopicEventLedger:
        records = self.project_records(
            run_id=run_id,
            turn_no=turn_no,
            ledger_run_id=ledger.run_id,
            processed_turns=ledger.processed_turns,
            rule_set_version=ledger.rule_set_version,
            candidates=candidates,
            character_dialogue=character_dialogue,
            user_message=user_message,
            allowed_candidate_ids=allowed_candidate_ids,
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
        candidates: tuple[TopicEventCandidate, ...],
        character_dialogue: str,
        user_message: str = "",
        allowed_candidate_ids: frozenset[str] = frozenset(),
    ) -> tuple[TopicEventRecord, ...]:
        if run_id != ledger_run_id:
            raise TopicEventRuleViolation("topic run_id does not match ledger")
        if rule_set_version != self.rule_set_version:
            raise TopicEventRuleViolation("topic rule set version differs")
        if turn_no != processed_turns + 1:
            raise TopicEventRuleViolation(
                f"expected topic turn {processed_turns + 1}, got {turn_no}"
            )
        character_source = character_dialogue.strip()
        if not character_source:
            raise TopicEventRuleViolation("topic source dialogue must not be empty")
        user_source = user_message.strip()
        records: list[TopicEventRecord] = []
        for candidate in candidates:
            if candidate.kind is TopicEventKind.OPTION_SELECTED:
                # OPTION_SELECTED is the one topic event the user (not the
                # character) authors: the user picks one of the chapter's
                # offered activity candidates.
                if candidate.actor is not TopicActor.USER:
                    raise TopicEventRuleViolation("OPTION_SELECTED topic actor must be USER")
                if candidate.candidate_id not in allowed_candidate_ids:
                    # Unresolved selection: the candidate id is outside this
                    # chapter's offered options. This is not a rule violation —
                    # the event simply does not happen.
                    continue
                if not user_source:
                    raise TopicEventRuleViolation("topic source user message must not be empty")
                source = user_source
            else:
                if candidate.actor is not TopicActor.CHARACTER:
                    raise TopicEventRuleViolation("first-meeting topic actor must be CHARACTER")
                source = character_source
            evidence = candidate.evidence.strip()
            if evidence not in source:
                raise TopicEventRuleViolation(
                    "topic evidence must be an exact substring of the source message"
                )
            records.append(
                TopicEventRecord(
                    run_id=run_id,
                    turn_no=turn_no,
                    rule_set_version=self.rule_set_version,
                    activity=candidate.activity,
                    kind=candidate.kind,
                    actor=candidate.actor,
                    evidence=evidence,
                    source_message_digest=hashlib.sha256(source.encode()).hexdigest(),
                    candidate_id=candidate.candidate_id,
                )
            )
        return tuple(records)
