"""Serving-side relationship-impact builder shared by serving tests and the
evaluation-lane conftest."""

from __future__ import annotations

from relationship_quest_chat.domain.relationship.models import (
    Direction,
    ImpactProposal,
    Magnitude,
    RelationshipAxis,
)


def impact(
    axis: RelationshipAxis,
    reason_code: str,
    *,
    direction: Direction = Direction.UP,
    magnitude: Magnitude = Magnitude.MEDIUM,
) -> ImpactProposal:
    return ImpactProposal(
        axis=axis,
        direction=direction,
        magnitude=magnitude,
        reason_code=reason_code,
        evidence=f"evidence for {reason_code}",
    )
