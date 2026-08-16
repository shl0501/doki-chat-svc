from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import StrEnum

from relationship_quest_chat.domain.objective.models import ObjectiveEventCandidate


class RelationshipAxis(StrEnum):
    FAMILIARITY = "FAMILIARITY"
    TRUST = "TRUST"
    COMFORT = "COMFORT"
    ATTRACTION = "ATTRACTION"


class Direction(StrEnum):
    UP = "UP"
    DOWN = "DOWN"
    NO_CHANGE = "NO_CHANGE"


class Magnitude(StrEnum):
    NO_CHANGE = "NO_CHANGE"
    SMALL = "SMALL"
    MEDIUM = "MEDIUM"
    LARGE = "LARGE"


class Stage(StrEnum):
    STRANGER = "STRANGER"
    ACQUAINTANCE = "ACQUAINTANCE"
    FLIRTING = "FLIRTING"
    # Ch3 (`SOME_DATE_YAJANG`)'s PASS target. No chapter *enters* at DATING yet, so no
    # persona ByStage block or dialogue policy is keyed to it — it exists so
    # `some_date_contract(...).target_stage` can name the stage a confession advances to.
    DATING = "DATING"


@dataclass(frozen=True, slots=True)
class ImpactProposal:
    axis: RelationshipAxis
    direction: Direction
    magnitude: Magnitude
    reason_code: str
    evidence: str

    def __post_init__(self) -> None:
        if not self.reason_code.strip():
            raise ValueError("reason_code must not be empty")
        if not self.evidence.strip():
            raise ValueError("evidence must not be empty")


@dataclass(frozen=True, slots=True)
class CoreTurnProposal:
    dialogue: str
    impacts: tuple[ImpactProposal, ...] = ()
    flag_candidates: frozenset[str] = field(default_factory=frozenset)
    blocker_candidates: frozenset[str] = field(default_factory=frozenset)
    objective_event_candidates: tuple[ObjectiveEventCandidate, ...] = ()
    meaningful: bool = False

    def __post_init__(self) -> None:
        if not self.dialogue.strip():
            raise ValueError("dialogue must not be empty")


@dataclass(frozen=True, slots=True)
class AppliedImpact:
    axis: RelationshipAxis
    direction: Direction
    requested_magnitude: Magnitude
    applied_magnitude: Magnitude
    reason_code: str
    evidence: str
    novelty_basis_points: int
    delta: int


@dataclass(frozen=True, slots=True)
class RelationshipState:
    stage: Stage = Stage.STRANGER
    familiarity: int = 10
    trust: int = 10
    comfort: int = 10
    attraction: int = 5
    flags: frozenset[str] = field(default_factory=frozenset)
    blockers: frozenset[str] = field(default_factory=frozenset)
    recent_turn_reasons: tuple[frozenset[str], ...] = ()
    version: int = 0

    def __post_init__(self) -> None:
        for axis in RelationshipAxis:
            value = self.score(axis)
            if not 0 <= value <= 100:
                raise ValueError(f"{axis.value} must be between 0 and 100")
        if self.version < 0:
            raise ValueError("version must be non-negative")

    def score(self, axis: RelationshipAxis) -> int:
        return {
            RelationshipAxis.FAMILIARITY: self.familiarity,
            RelationshipAxis.TRUST: self.trust,
            RelationshipAxis.COMFORT: self.comfort,
            RelationshipAxis.ATTRACTION: self.attraction,
        }[axis]

    def with_scores(
        self, scores: dict[RelationshipAxis, int], **changes: object
    ) -> RelationshipState:
        return replace(
            self,
            familiarity=scores[RelationshipAxis.FAMILIARITY],
            trust=scores[RelationshipAxis.TRUST],
            comfort=scores[RelationshipAxis.COMFORT],
            attraction=scores[RelationshipAxis.ATTRACTION],
            **changes,
        )


@dataclass(frozen=True, slots=True)
class TurnEvidenceRecord:
    run_id: str
    turn_no: int
    rule_set_version: str
    proposal_digest: str
    applied_impacts: tuple[AppliedImpact, ...]
    reason_codes: frozenset[str]
    flags_added: frozenset[str]
    blockers_added: frozenset[str]
    meaningful: bool
    positive: bool
    state_version_before: int
    state_version_after: int


@dataclass(frozen=True, slots=True)
class RelationshipTransition:
    before: RelationshipState
    after: RelationshipState
    evidence: TurnEvidenceRecord
