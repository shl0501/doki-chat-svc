from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from relationship_quest_chat.domain.relationship.errors import RelationshipRuleViolation
from relationship_quest_chat.domain.relationship.models import Magnitude, RelationshipAxis


class ReasonPolarity(StrEnum):
    POSITIVE = "POSITIVE"
    NEGATIVE = "NEGATIVE"


@dataclass(frozen=True, slots=True)
class ReasonRule:
    code: str
    polarity: ReasonPolarity
    max_magnitude: Magnitude
    allowed_axes: frozenset[RelationshipAxis]
    weight_basis_points: int = 10_000

    def __post_init__(self) -> None:
        if self.weight_basis_points < 0:
            raise ValueError("weight_basis_points must be non-negative")


@dataclass(frozen=True, slots=True)
class RelationshipRuleSet:
    reason_rules: tuple[ReasonRule, ...]
    version: str = "core-relationship-rules-v1"
    recent_turn_window: int = 5
    per_axis_turn_cap: int = 9

    def __post_init__(self) -> None:
        if not self.version.strip():
            raise ValueError("rule set version must not be empty")
        codes = tuple(rule.code for rule in self.reason_rules)
        if len(codes) != len(set(codes)):
            raise ValueError("reason codes must be unique")

    def reason(self, code: str) -> ReasonRule:
        for rule in self.reason_rules:
            if rule.code == code:
                return rule
        raise RelationshipRuleViolation(f"unknown reason code: {code}")

    @staticmethod
    def magnitude_delta(magnitude: Magnitude) -> int:
        return {
            Magnitude.NO_CHANGE: 0,
            Magnitude.SMALL: 2,
            Magnitude.MEDIUM: 5,
            Magnitude.LARGE: 9,
        }[magnitude]

    @staticmethod
    def novelty_basis_points(previous_occurrences: int) -> int:
        if previous_occurrences <= 0:
            return 10_000
        if previous_occurrences == 1:
            return 6_000
        if previous_occurrences == 2:
            return 2_500
        return 0

    @classmethod
    def bootstrap(cls) -> RelationshipRuleSet:
        positive = ReasonPolarity.POSITIVE
        negative = ReasonPolarity.NEGATIVE
        axes = RelationshipAxis
        return cls(
            reason_rules=(
                ReasonRule(
                    "SHARED_INTEREST",
                    positive,
                    Magnitude.MEDIUM,
                    frozenset({axes.FAMILIARITY, axes.COMFORT, axes.ATTRACTION}),
                ),
                ReasonRule(
                    "RESPECTFUL_CURIOSITY",
                    positive,
                    Magnitude.MEDIUM,
                    frozenset({axes.FAMILIARITY, axes.TRUST, axes.COMFORT}),
                ),
                ReasonRule(
                    "EMPATHETIC_RESPONSE",
                    positive,
                    Magnitude.MEDIUM,
                    frozenset({axes.TRUST, axes.COMFORT}),
                ),
                ReasonRule(
                    "THOUGHTFUL_SELF_DISCLOSURE",
                    positive,
                    Magnitude.LARGE,
                    frozenset({axes.FAMILIARITY, axes.TRUST}),
                ),
                ReasonRule(
                    "THOUGHTFUL_PROPOSAL",
                    positive,
                    Magnitude.LARGE,
                    frozenset({axes.FAMILIARITY, axes.ATTRACTION}),
                ),
                ReasonRule(
                    "PLAYFUL_BANTER",
                    positive,
                    Magnitude.MEDIUM,
                    frozenset({axes.COMFORT, axes.ATTRACTION}),
                ),
                ReasonRule(
                    "GENERIC_COMPLIMENT",
                    positive,
                    Magnitude.SMALL,
                    frozenset({axes.ATTRACTION}),
                ),
                ReasonRule(
                    "PRESSURE_OR_HOSTILITY",
                    negative,
                    Magnitude.LARGE,
                    frozenset({axes.TRUST, axes.COMFORT, axes.ATTRACTION}),
                ),
            )
        )

    @classmethod
    def v2(cls) -> RelationshipRuleSet:
        """Reason vocabulary v2 — the 2026-08-10 rebalance (design spec §3).

        Additive over bootstrap(): the eight v1 rules keep byte-identical
        definitions and order; five new reasons open the paths free play showed
        missing (attraction-only positives, a trust-only positive, the first
        familiarity-lowering negative, and a small-cost mistake negative).
        """
        positive = ReasonPolarity.POSITIVE
        negative = ReasonPolarity.NEGATIVE
        axes = RelationshipAxis
        return cls(
            version="core-relationship-rules-v2",
            reason_rules=(
                *cls.bootstrap().reason_rules,
                ReasonRule(
                    "SINCERE_COMPLIMENT",
                    positive,
                    Magnitude.MEDIUM,
                    frozenset({axes.ATTRACTION}),
                ),
                ReasonRule(
                    "FLIRTATIOUS_TENSION",
                    positive,
                    Magnitude.MEDIUM,
                    frozenset({axes.ATTRACTION}),
                ),
                ReasonRule(
                    "BOUNDARY_RESPECT",
                    positive,
                    Magnitude.MEDIUM,
                    frozenset({axes.TRUST}),
                ),
                ReasonRule(
                    "AWKWARD_OVERSTEP",
                    negative,
                    Magnitude.SMALL,
                    frozenset({axes.COMFORT, axes.ATTRACTION}),
                ),
                ReasonRule(
                    "DISENGAGED_RESPONSE",
                    negative,
                    Magnitude.MEDIUM,
                    frozenset({axes.FAMILIARITY, axes.COMFORT}),
                ),
            ),
        )

    @classmethod
    def for_version(cls, version: str) -> RelationshipRuleSet:
        """Resolve a *published* rule-set pin to its immutable rule set.

        The input is the string a split prompt bundle carries in
        `assessment.relationshipRuleSetVersion` and a run stores in its assessor
        generation pin (`validator_rule_set_version`) — `relationship-rules-v1|v2`.
        The rule sets' own `version` strings (`core-relationship-rules-v*`) are
        deliberately NOT accepted here: pins and bundles are the only callers, and a
        second spelling would let a caller bypass the bundle pairing check.
        """
        if version == "relationship-rules-v1":
            return cls.bootstrap()
        if version == "relationship-rules-v2":
            return cls.v2()
        raise RelationshipRuleViolation(f"unknown relationship rule set version: {version!r}")
