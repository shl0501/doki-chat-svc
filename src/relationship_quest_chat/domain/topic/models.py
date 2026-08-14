from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from enum import StrEnum

TOPIC_EVENT_RULE_SET_VERSION = "core-topic-event-rules-v1"
MUSICAL_PREFERENCE_DISCLOSED = "CHARACTER_PREFERENCE_DISCLOSED:MUSICAL"


class TopicActivity(StrEnum):
    MUSICAL = "MUSICAL"
    PHOTO = "PHOTO"


class TopicEventKind(StrEnum):
    PREFERENCE_DISCLOSED = "PREFERENCE_DISCLOSED"
    AFFECTION_DISCLOSED = "AFFECTION_DISCLOSED"
    OPTION_SELECTED = "OPTION_SELECTED"
    # Ch3 (`SOME_DATE_YAJANG`) prerequisite: the character discloses a weak side of
    # herself — a fear, an exhaustion, a night she fell apart. CHARACTER-only, like
    # every kind except OPTION_SELECTED.
    VULNERABILITY_DISCLOSED = "VULNERABILITY_DISCLOSED"


class TopicActor(StrEnum):
    CHARACTER = "CHARACTER"
    USER = "USER"


@dataclass(frozen=True, slots=True)
class TopicEventCandidate:
    activity: TopicActivity
    kind: TopicEventKind
    actor: TopicActor
    evidence: str
    candidate_id: str | None = None

    def __post_init__(self) -> None:
        if not self.evidence.strip():
            raise ValueError("topic event evidence must not be empty")

    @property
    def derived_key(self) -> str:
        if (
            self.activity is TopicActivity.MUSICAL
            and self.kind is TopicEventKind.PREFERENCE_DISCLOSED
            and self.actor is TopicActor.CHARACTER
        ):
            return MUSICAL_PREFERENCE_DISCLOSED
        raise ValueError("unsupported topic event combination")


@dataclass(frozen=True, slots=True)
class TopicEventRecord:
    run_id: str
    turn_no: int
    rule_set_version: str
    activity: TopicActivity
    kind: TopicEventKind
    actor: TopicActor
    evidence: str
    source_message_digest: str
    candidate_id: str | None = None


@dataclass(frozen=True, slots=True)
class TopicEventLedger:
    run_id: str
    processed_turns: int = 0
    records: tuple[TopicEventRecord, ...] = ()
    rule_set_version: str = TOPIC_EVENT_RULE_SET_VERSION

    def __post_init__(self) -> None:
        if not self.run_id.strip():
            raise ValueError("topic ledger run_id must not be empty")
        if self.processed_turns < 0:
            raise ValueError("processed_turns must be non-negative")
        if any(record.run_id != self.run_id for record in self.records):
            raise ValueError("topic ledger contains a foreign run_id")
        if any(record.turn_no > self.processed_turns for record in self.records):
            raise ValueError("topic event cannot be newer than the ledger")
        if any(record.rule_set_version != self.rule_set_version for record in self.records):
            raise ValueError("topic ledger cannot mix rule set versions")

    @property
    def topic_keys(self) -> frozenset[str]:
        keys: set[str] = set()
        for record in self.records:
            if (
                record.activity is TopicActivity.MUSICAL
                and record.kind is TopicEventKind.PREFERENCE_DISCLOSED
                and record.actor is TopicActor.CHARACTER
            ):
                keys.add(MUSICAL_PREFERENCE_DISCLOSED)
        return frozenset(keys)

    @property
    def digest(self) -> str:
        payload = {
            "processed_turns": self.processed_turns,
            "records": [
                {
                    "activity": record.activity.value,
                    "actor": record.actor.value,
                    "candidate_id": record.candidate_id,
                    "evidence": record.evidence,
                    "kind": record.kind.value,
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
