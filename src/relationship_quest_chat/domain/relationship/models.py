from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from relationship_quest_chat.domain.objective.models import ObjectiveEventCandidate


class RelationshipAxis(StrEnum):
    """옛 wire(`ImpactProposal`)가 고른 축 이름. 누적 값은 상태에서 사라졌지만 이름은
    남는다 — 아카이브 계약이 delta를 낼 때 턴당 상한을 축마다 따로 세기 때문이다."""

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
    # the ch3 definition's `target_stage` can name the stage a confession advances to.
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
class ReasonProposal:
    """What the assessor observed, with no axis attached.

    The axis-carrying `ImpactProposal` above asked the assessor to pick an axis, a
    direction, and a magnitude for every observation. None of those three reached a
    verdict: the relationship stage comes from cleared chapters and settlement reads
    공략도 plus terminal blockers, both of which are functions of the reason code alone.
    This is the same evidence with the unused three dropped.
    """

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
    #: 축 없는 세대(`core-turn-proposal-v3`)의 근거. `impacts`와 동시에 채우지 않는다 —
    #: 둘 중 어느 쪽이 비어 있지 않은지가 엔진이 고르는 경로다.
    reasons: tuple[ReasonProposal, ...] = ()
    flag_candidates: frozenset[str] = field(default_factory=frozenset)
    blocker_candidates: frozenset[str] = field(default_factory=frozenset)
    objective_event_candidates: tuple[ObjectiveEventCandidate, ...] = ()
    meaningful: bool = False

    def __post_init__(self) -> None:
        if not self.dialogue.strip():
            raise ValueError("dialogue must not be empty")
        if self.impacts and self.reasons:
            raise ValueError("a proposal carries either axis impacts or axis-free reasons")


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
    """한 run의 관계 상태. 네 축 정수(친밀도·신뢰·편안함·끌림)가 여기 있었다. 어떤
    판정도 그것을 읽지 않았고(단계는 깬 챕터에서, 정산은 공략도와 terminal blocker에서
    나온다) 평가기가 축을 제안하지 않게 된 뒤로는 초기값에서 움직이지도 않아 걷어냈다."""

    stage: Stage = Stage.STRANGER
    flags: frozenset[str] = field(default_factory=frozenset)
    blockers: frozenset[str] = field(default_factory=frozenset)
    recent_turn_reasons: tuple[frozenset[str], ...] = ()
    version: int = 0

    def __post_init__(self) -> None:
        if self.version < 0:
            raise ValueError("version must be non-negative")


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
    affinity_points: int | None = None


@dataclass(frozen=True, slots=True)
class RelationshipTransition:
    before: RelationshipState
    after: RelationshipState
    evidence: TurnEvidenceRecord
