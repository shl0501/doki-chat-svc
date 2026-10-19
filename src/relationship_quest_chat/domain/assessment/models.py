from __future__ import annotations

from dataclasses import dataclass, field

from relationship_quest_chat.domain.chapter_output_contracts import (
    SUPPORTED_TURN_ASSESSMENT_SCHEMA_VERSIONS,
    TURN_ASSESSMENT_SCHEMA_VERSION,
)
from relationship_quest_chat.domain.relationship.models import (
    CoreTurnProposal,
    ImpactProposal,
    ReasonProposal,
)
from relationship_quest_chat.domain.topic.models import TopicEventCandidate

# 스키마 버전 문자열의 정본은 `chapter_output_contracts`다. 여기서는 기본값(v1)과 허용
# 집합만 가져와 쓰고, 이름은 기존 import 경로를 위해 다시 내보낸다.
__all__ = [
    "SUPPORTED_TURN_ASSESSMENT_SCHEMA_VERSIONS",
    "TURN_ASSESSMENT_SCHEMA_VERSION",
    "TurnAssessment",
]


@dataclass(frozen=True, slots=True)
class TurnAssessment:
    """Semantic evidence for one committed dialogue turn.

    The assessor never owns dialogue generation, accumulated scores, or chapter outcome.
    """

    impacts: tuple[ImpactProposal, ...] = ()
    #: 축 없는 세대(`turn-assessment-v3`)의 근거. `impacts`와 동시에 채워지지 않는다.
    reasons: tuple[ReasonProposal, ...] = ()
    flag_candidates: frozenset[str] = field(default_factory=frozenset)
    blocker_candidates: frozenset[str] = field(default_factory=frozenset)
    topic_event_candidates: tuple[TopicEventCandidate, ...] = ()
    meaningful: bool = False
    schema_version: str = TURN_ASSESSMENT_SCHEMA_VERSION
    affinity_points: int | None = None

    def __post_init__(self) -> None:
        if self.schema_version not in SUPPORTED_TURN_ASSESSMENT_SCHEMA_VERSIONS:
            raise ValueError("unsupported turn assessment schema")
        if len(self.impacts) > 3:
            raise ValueError("turn assessment allows at most three impacts")
        if len(self.reasons) > 3:
            raise ValueError("turn assessment allows at most three reasons")
        if self.impacts and self.reasons:
            raise ValueError("a turn assessment carries either axis impacts or axis-free reasons")
        if self.affinity_points is not None and (
            isinstance(self.affinity_points, bool)
            or not isinstance(self.affinity_points, int)
            or not -10 <= self.affinity_points <= 20
        ):
            raise ValueError("affinity_points must be an integer between -10 and 20")

    def relationship_proposal(self, *, dialogue: str) -> CoreTurnProposal:
        """Adapt assessment evidence to the existing deterministic relationship engine."""

        return CoreTurnProposal(
            dialogue=dialogue,
            impacts=self.impacts,
            reasons=self.reasons,
            flag_candidates=self.flag_candidates,
            blocker_candidates=self.blocker_candidates,
            objective_event_candidates=(),
            meaningful=self.meaningful,
        )
