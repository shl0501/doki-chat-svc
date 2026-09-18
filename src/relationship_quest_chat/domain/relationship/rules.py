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
    #: 크기별 기본점수 커브. v1~v3는 기본값을 쓰고, 새 균형 버전이 필요하면
    #: 클래스 메서드에서 이 필드를 덮어쓴다. 공략도 점수표(affinity.py)와는
    #: 별개다 — 이 커브는 구 4축 경로의 meaningful 파생에만 쓰인다.
    magnitude_points: tuple[tuple[Magnitude, int], ...] = (
        (Magnitude.NO_CHANGE, 0),
        (Magnitude.SMALL, 2),
        (Magnitude.MEDIUM, 5),
        (Magnitude.LARGE, 9),
    )
    #: 같은 사유가 최근 턴에 반복된 횟수별 감쇠율(만분율). 마지막 값이 바닥이다.
    #: affinity.py의 감쇠 표와 값이 다른 것은 의도다(바닥 0% 대 30%).
    novelty_curve: tuple[int, ...] = (10_000, 6_000, 2_500, 0)

    def __post_init__(self) -> None:
        if not self.version.strip():
            raise ValueError("rule set version must not be empty")
        codes = tuple(rule.code for rule in self.reason_rules)
        if len(codes) != len(set(codes)):
            raise ValueError("reason codes must be unique")
        points = dict(self.magnitude_points)
        for magnitude in Magnitude:
            if magnitude not in points:
                raise ValueError(f"magnitude_points is missing {magnitude.value}")
        if any(value < 0 for value in points.values()):
            raise ValueError("magnitude_points must be non-negative")
        if not self.novelty_curve:
            raise ValueError("novelty_curve must not be empty")
        if any(value < 0 for value in self.novelty_curve):
            raise ValueError("novelty_curve must be non-negative")

    def reason(self, code: str) -> ReasonRule:
        for rule in self.reason_rules:
            if rule.code == code:
                return rule
        raise RelationshipRuleViolation(f"unknown reason code: {code}")

    def magnitude_delta(self, magnitude: Magnitude) -> int:
        return dict(self.magnitude_points)[magnitude]

    def novelty_basis_points(self, previous_occurrences: int) -> int:
        return self.novelty_curve[
            max(0, min(previous_occurrences, len(self.novelty_curve) - 1))
        ]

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
    def v3(cls) -> RelationshipRuleSet:
        """Reason vocabulary v3 — the 2026-09-15 affinity rebalance (SDD 09 §4).

        Additive over v2(): the thirteen v2 rules keep byte-identical definitions and
        order, then nine codes name the moves the 공략도 카테고리 표가 필요로 하는데
        v2 어휘로는 구분할 수 없던 것들이다 — 기억·배려·자기 세계·확신 쪽 긍정 다섯과,
        그 각각과 경계를 맞대는 부정 넷(OWN_WORLD↔SELF_ABSORBED, CONFIDENT_STANCE↔
        DISMISSIVE, CLEAR_INTEREST↔RUSHED_INTIMACY, 그리고 말이 매번 뒤집히는
        INCONSISTENT). 극성·최대 크기·허용 축은 SDD 09 §4 표가 정본이다.
        """
        positive = ReasonPolarity.POSITIVE
        negative = ReasonPolarity.NEGATIVE
        axes = RelationshipAxis
        return cls(
            version="core-relationship-rules-v3",
            reason_rules=(
                *cls.v2().reason_rules,
                ReasonRule(
                    "REMEMBERED_DETAIL",
                    positive,
                    Magnitude.MEDIUM,
                    frozenset({axes.FAMILIARITY, axes.TRUST}),
                ),
                ReasonRule(
                    "CONSIDERATE_GESTURE",
                    positive,
                    Magnitude.MEDIUM,
                    frozenset({axes.TRUST, axes.COMFORT}),
                ),
                ReasonRule(
                    "OWN_WORLD",
                    positive,
                    Magnitude.MEDIUM,
                    frozenset({axes.FAMILIARITY, axes.ATTRACTION}),
                ),
                ReasonRule(
                    "CONFIDENT_STANCE",
                    positive,
                    Magnitude.MEDIUM,
                    frozenset({axes.ATTRACTION}),
                ),
                ReasonRule(
                    "CLEAR_INTEREST",
                    positive,
                    Magnitude.MEDIUM,
                    frozenset({axes.ATTRACTION}),
                ),
                ReasonRule(
                    "SELF_ABSORBED",
                    negative,
                    Magnitude.MEDIUM,
                    frozenset({axes.FAMILIARITY, axes.COMFORT}),
                ),
                ReasonRule(
                    "RUSHED_INTIMACY",
                    negative,
                    Magnitude.MEDIUM,
                    frozenset({axes.COMFORT, axes.TRUST}),
                ),
                ReasonRule(
                    "DISMISSIVE",
                    negative,
                    Magnitude.MEDIUM,
                    frozenset({axes.TRUST, axes.COMFORT}),
                ),
                ReasonRule(
                    "INCONSISTENT",
                    negative,
                    Magnitude.SMALL,
                    frozenset({axes.TRUST}),
                ),
            ),
        )

    @classmethod
    def for_version(cls, version: str) -> RelationshipRuleSet:
        """Resolve a *published* rule-set pin to its immutable rule set.

        The input is the string a split prompt bundle carries in
        `assessment.relationshipRuleSetVersion` and a run stores in its assessor
        generation pin (`validator_rule_set_version`) — `relationship-rules-v1|v2|v3`.
        The rule sets' own `version` strings (`core-relationship-rules-v*`) are
        deliberately NOT accepted here: pins and bundles are the only callers, and a
        second spelling would let a caller bypass the bundle pairing check.
        """
        if version == "relationship-rules-v1":
            return cls.bootstrap()
        if version == "relationship-rules-v2":
            return cls.v2()
        if version == "relationship-rules-v3":
            return cls.v3()
        raise RelationshipRuleViolation(f"unknown relationship rule set version: {version!r}")
