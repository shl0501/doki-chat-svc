from __future__ import annotations

from dataclasses import dataclass, field

from relationship_quest_chat.domain.relationship.models import (
    CoreTurnProposal,
    ImpactProposal,
)
from relationship_quest_chat.domain.topic.models import TopicEventCandidate

TURN_ASSESSMENT_SCHEMA_VERSION = "turn-assessment-v1"


@dataclass(frozen=True, slots=True)
class TurnAssessment:
    """Semantic evidence for one committed dialogue turn.

    The assessor never owns dialogue generation, accumulated scores, or chapter outcome.
    """

    impacts: tuple[ImpactProposal, ...] = ()
    flag_candidates: frozenset[str] = field(default_factory=frozenset)
    blocker_candidates: frozenset[str] = field(default_factory=frozenset)
    topic_event_candidates: tuple[TopicEventCandidate, ...] = ()
    meaningful: bool = False
    schema_version: str = TURN_ASSESSMENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.schema_version != TURN_ASSESSMENT_SCHEMA_VERSION:
            raise ValueError("unsupported turn assessment schema")
        if len(self.impacts) > 3:
            raise ValueError("turn assessment allows at most three impacts")

    def relationship_proposal(self, *, dialogue: str) -> CoreTurnProposal:
        """Adapt assessment evidence to the existing deterministic relationship engine."""

        return CoreTurnProposal(
            dialogue=dialogue,
            impacts=self.impacts,
            flag_candidates=self.flag_candidates,
            blocker_candidates=self.blocker_candidates,
            objective_event_candidates=(),
            meaningful=self.meaningful,
        )
