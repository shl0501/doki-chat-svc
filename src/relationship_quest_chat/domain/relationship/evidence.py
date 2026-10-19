from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from relationship_quest_chat.domain.relationship.models import TurnEvidenceRecord


@dataclass(frozen=True, slots=True)
class EvidenceAppendBoundary:
    """Validated append position; canonical records and digest remain in EvidenceLedger."""

    run_id: str
    record_count: int = 0
    last_state_version: int | None = None
    rule_set_version: str | None = None

    def append(self, record: TurnEvidenceRecord) -> EvidenceAppendBoundary:
        expected_turn = self.record_count + 1
        if record.run_id != self.run_id:
            raise ValueError("evidence run_id does not match ledger")
        if record.turn_no != expected_turn:
            raise ValueError(f"expected evidence turn {expected_turn}, got {record.turn_no}")
        if record.state_version_after != record.state_version_before + 1:
            raise ValueError("a successful turn must advance state version exactly once")
        if self.record_count and record.state_version_before != self.last_state_version:
            raise ValueError("evidence state versions are not continuous")
        if self.record_count and record.rule_set_version != self.rule_set_version:
            raise ValueError("evidence ledger cannot mix relationship rule set versions")
        return EvidenceAppendBoundary(
            self.run_id,
            self.record_count + 1,
            record.state_version_after,
            record.rule_set_version,
        )


@dataclass(frozen=True, slots=True)
class EvidenceLedger:
    run_id: str
    records: tuple[TurnEvidenceRecord, ...] = ()

    def append(self, record: TurnEvidenceRecord) -> EvidenceLedger:
        EvidenceAppendBoundary(
            self.run_id,
            len(self.records),
            self.records[-1].state_version_after if self.records else None,
            self.records[0].rule_set_version if self.records else None,
        ).append(record)
        return EvidenceLedger(run_id=self.run_id, records=(*self.records, record))

    @property
    def rule_set_version(self) -> str | None:
        return self.records[0].rule_set_version if self.records else None

    @property
    def digest(self) -> str:
        payload = {
            "records": [
                {
                    "blockers_added": sorted(record.blockers_added),
                    "flags_added": sorted(record.flags_added),
                    "meaningful": record.meaningful,
                    "positive": record.positive,
                    "proposal_digest": record.proposal_digest,
                    "reason_codes": sorted(record.reason_codes),
                    "rule_set_version": record.rule_set_version,
                    "state_version_after": record.state_version_after,
                    "state_version_before": record.state_version_before,
                    "turn_no": record.turn_no,
                    **(
                        {"affinity_points": record.affinity_points}
                        if record.affinity_points is not None
                        else {}
                    ),
                }
                for record in self.records
            ],
            "run_id": self.run_id,
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(encoded.encode()).hexdigest()
