from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from enum import StrEnum

OBJECTIVE_EVENT_RULE_SET_VERSION = "core-objective-event-rules-v1"
NEXT_DATE_PROPOSED_MUSICAL = "NEXT_DATE_PROPOSED:MUSICAL"
NEXT_DATE_ACCEPTED_MUSICAL = "NEXT_DATE_ACCEPTED:MUSICAL"
NEXT_DATE_CONFIRMED_MUSICAL = "NEXT_DATE_CONFIRMED:MUSICAL"


class ObjectiveActivity(StrEnum):
    MUSICAL = "MUSICAL"
    PHOTO = "PHOTO"


class ObjectiveAct(StrEnum):
    PROPOSE = "PROPOSE"
    ACCEPT = "ACCEPT"
    ACCEPT_WITH_CONDITION = "ACCEPT_WITH_CONDITION"
    DEFER = "DEFER"
    DECLINE = "DECLINE"


class ObjectiveActor(StrEnum):
    USER = "USER"
    CHARACTER = "CHARACTER"


class ObjectiveConfirmationPath(StrEnum):
    USER_PROPOSE_CHARACTER_ACCEPT = "USER_PROPOSE_CHARACTER_ACCEPT"
    CHARACTER_PROPOSE = "CHARACTER_PROPOSE"


@dataclass(frozen=True, slots=True)
class ObjectiveEventCandidate:
    activity: ObjectiveActivity
    act: ObjectiveAct
    actor: ObjectiveActor
    evidence: str

    def __post_init__(self) -> None:
        if not self.evidence.strip():
            raise ValueError("objective event evidence must not be empty")


@dataclass(frozen=True, slots=True)
class ObjectiveEventRecord:
    run_id: str
    turn_no: int
    rule_set_version: str
    activity: ObjectiveActivity
    act: ObjectiveAct
    actor: ObjectiveActor
    evidence: str
    source_message_digest: str


@dataclass(frozen=True, slots=True)
class ObjectiveEventLedger:
    run_id: str
    processed_turns: int = 0
    records: tuple[ObjectiveEventRecord, ...] = ()
    rule_set_version: str = OBJECTIVE_EVENT_RULE_SET_VERSION

    def __post_init__(self) -> None:
        if not self.run_id.strip():
            raise ValueError("objective ledger run_id must not be empty")
        if self.processed_turns < 0:
            raise ValueError("processed_turns must be non-negative")
        if any(record.turn_no > self.processed_turns for record in self.records):
            raise ValueError("objective record cannot be newer than the ledger")
        if any(record.run_id != self.run_id for record in self.records):
            raise ValueError("objective ledger contains a foreign run_id")
        if any(record.rule_set_version != self.rule_set_version for record in self.records):
            raise ValueError("objective ledger cannot mix rule set versions")

    @property
    def objective_keys(self) -> frozenset[str]:
        keys: set[str] = set()
        proposed_by_user = False
        confirmed = False
        for record in self.records:
            if record.activity is not ObjectiveActivity.MUSICAL:
                continue
            if record.act is ObjectiveAct.PROPOSE:
                keys.add(NEXT_DATE_PROPOSED_MUSICAL)
                if record.actor is ObjectiveActor.CHARACTER:
                    confirmed = True
                else:
                    proposed_by_user = True
            elif record.act in {ObjectiveAct.ACCEPT, ObjectiveAct.ACCEPT_WITH_CONDITION}:
                if record.actor is ObjectiveActor.CHARACTER and proposed_by_user:
                    keys.add(NEXT_DATE_ACCEPTED_MUSICAL)
                    confirmed = True
            elif record.act in {ObjectiveAct.DEFER, ObjectiveAct.DECLINE}:
                proposed_by_user = False
                confirmed = False
        if confirmed:
            keys.add(NEXT_DATE_CONFIRMED_MUSICAL)
        return frozenset(keys)

    @property
    def confirmation_path(self) -> ObjectiveConfirmationPath | None:
        confirmation = self._confirmation()
        return confirmation[0] if confirmation is not None else None

    @property
    def confirming_character_act(self) -> ObjectiveAct | None:
        confirmation = self._confirmation()
        return confirmation[1] if confirmation is not None else None

    @property
    def confirmation_turn(self) -> int | None:
        confirmation = self._confirmation()
        return confirmation[2] if confirmation is not None else None

    def _confirmation(
        self,
    ) -> tuple[ObjectiveConfirmationPath, ObjectiveAct, int] | None:
        proposed_by_user = False
        confirmation: tuple[ObjectiveConfirmationPath, ObjectiveAct, int] | None = None
        for record in self.records:
            if record.activity is not ObjectiveActivity.MUSICAL:
                continue
            if record.act is ObjectiveAct.PROPOSE:
                if record.actor is ObjectiveActor.CHARACTER:
                    confirmation = (
                        ObjectiveConfirmationPath.CHARACTER_PROPOSE,
                        ObjectiveAct.PROPOSE,
                        record.turn_no,
                    )
                else:
                    proposed_by_user = True
            elif (
                record.act in {ObjectiveAct.ACCEPT, ObjectiveAct.ACCEPT_WITH_CONDITION}
                and record.actor is ObjectiveActor.CHARACTER
                and proposed_by_user
            ):
                confirmation = (
                    ObjectiveConfirmationPath.USER_PROPOSE_CHARACTER_ACCEPT,
                    record.act,
                    record.turn_no,
                )
            elif record.act in {ObjectiveAct.DEFER, ObjectiveAct.DECLINE}:
                proposed_by_user = False
                confirmation = None
        return confirmation

    @property
    def digest(self) -> str:
        payload = {
            "processed_turns": self.processed_turns,
            "records": [
                {
                    "act": record.act.value,
                    "activity": record.activity.value,
                    "actor": record.actor.value,
                    "evidence": record.evidence,
                    "source_message_digest": record.source_message_digest,
                    "turn_no": record.turn_no,
                }
                for record in self.records
            ],
            "rule_set_version": self.rule_set_version,
            "run_id": self.run_id,
        }
        encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(encoded.encode()).hexdigest()
