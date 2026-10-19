"""공략도(affinity) 누적기 — SDD 09 §3.

`TurnEvidenceRecord.reason_codes`만 읽어 챕터 구간 점수를 결정론적으로 재계산한다.
같은 원장·게이트·규칙이면 언제나 같은 결과가 나와야 하므로 정수 산술(basis points와
내림 나눗셈)만 쓴다.

4축 `RelationshipEngine`과는 별개의 누적기이며 서로 건드리지 않는다. 두 감쇠표가 다른
것은 의도다 — 축 감쇠는 4번째부터 0이라 "meaningful" 파생에 쓰이고, 공략도 감쇠는
바닥이 30%라 칩이 "+0"이 되지 않는다(SDD 09 §3.3).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType

from relationship_quest_chat.domain.relationship.errors import RelationshipRuleViolation
from relationship_quest_chat.domain.relationship.evidence import EvidenceLedger
from relationship_quest_chat.domain.relationship.rules import ReasonPolarity, RelationshipRuleSet

AFFINITY_RULES_V1 = "affinity-rules-v1"
AFFINITY_RULES_V2 = "affinity-rules-v2"

_BASIS_POINTS = 10_000
_MIN_CATEGORY_WEIGHT = 5_000
_MAX_CATEGORY_WEIGHT = 15_000
_MIN_TARGET = 1
_MAX_TARGET = 100
_MIN_SCORE = 0
_MAX_SCORE = 100


class AffinityCategory(StrEnum):
    INTEREST = "INTEREST"
    CARE = "CARE"
    CHARM = "CHARM"
    SINCERITY = "SINCERITY"
    CERTAINTY = "CERTAINTY"

    @property
    def display_name(self) -> str:
        return _DISPLAY_NAMES[self]


_DISPLAY_NAMES: Mapping[AffinityCategory, str] = MappingProxyType(
    {
        AffinityCategory.INTEREST: "관심",
        AffinityCategory.CARE: "배려",
        AffinityCategory.CHARM: "매력",
        AffinityCategory.SINCERITY: "진심",
        AffinityCategory.CERTAINTY: "확신",
    }
)

# reason code → 카테고리(SDD 09 §4). 어휘 v3의 긍정 15종을 전부 덮는다 — 모듈 끝의
# 가드가 이를 import 시점에 강제한다.
CATEGORY_OF: Mapping[str, AffinityCategory] = MappingProxyType(
    {
        "RESPECTFUL_CURIOSITY": AffinityCategory.INTEREST,
        "SHARED_INTEREST": AffinityCategory.INTEREST,
        "REMEMBERED_DETAIL": AffinityCategory.INTEREST,
        "EMPATHETIC_RESPONSE": AffinityCategory.CARE,
        "BOUNDARY_RESPECT": AffinityCategory.CARE,
        "CONSIDERATE_GESTURE": AffinityCategory.CARE,
        "PLAYFUL_BANTER": AffinityCategory.CHARM,
        "GENERIC_COMPLIMENT": AffinityCategory.CHARM,
        "OWN_WORLD": AffinityCategory.CHARM,
        "CONFIDENT_STANCE": AffinityCategory.CHARM,
        "THOUGHTFUL_SELF_DISCLOSURE": AffinityCategory.SINCERITY,
        "SINCERE_COMPLIMENT": AffinityCategory.SINCERITY,
        "FLIRTATIOUS_TENSION": AffinityCategory.CERTAINTY,
        "THOUGHTFUL_PROPOSAL": AffinityCategory.CERTAINTY,
        "CLEAR_INTEREST": AffinityCategory.CERTAINTY,
    }
)

# GENERIC_COMPLIMENT는 카테고리는 매력이지만 값싼 칭찬이라 기본 점수가 낮다(§3.2).
_BASE_BY_CODE_V1: Mapping[str, int] = MappingProxyType(
    {code: 4 if code == "GENERIC_COMPLIMENT" else 10 for code in CATEGORY_OF}
)

# 부정 코드는 카테고리가 없고 감쇠도 받지 않는다. 어휘 v3의 7종을 §3.2 표대로 담는다 —
# 규칙 버전이 핀이므로 나중에 값을 바꾸면 v2 규칙이 필요해진다.
_PENALTY_BY_CODE_V1: Mapping[str, int] = MappingProxyType(
    {
        "PRESSURE_OR_HOSTILITY": 10,
        "DISENGAGED_RESPONSE": 5,
        "SELF_ABSORBED": 5,
        "RUSHED_INTIMACY": 5,
        "DISMISSIVE": 5,
        "AWKWARD_OVERSTEP": 3,
        "INCONSISTENT": 3,
    }
)


@dataclass(frozen=True, slots=True)
class AffinityRules:
    """공략도 점수표. 값은 코드가 소유하고, 챕터 정의는 버전만 핀한다."""

    version: str
    base_by_code: Mapping[str, int]
    penalty_by_code: Mapping[str, int]
    novelty_basis_points: tuple[int, ...]
    category_cap: int
    turn_cap: int

    def novelty(self, prior_count: int) -> int:
        """같은 코드가 앞선 턴에 `prior_count`번 나왔을 때의 감쇠율. 마지막 값이 바닥이다."""
        return self.novelty_basis_points[min(prior_count, len(self.novelty_basis_points) - 1)]

    @classmethod
    def v1(cls) -> AffinityRules:
        return cls(
            version=AFFINITY_RULES_V1,
            base_by_code=_BASE_BY_CODE_V1,
            penalty_by_code=_PENALTY_BY_CODE_V1,
            novelty_basis_points=(10_000, 7_000, 5_000, 3_000),
            category_cap=40,
            turn_cap=20,
        )

    @classmethod
    def for_version(cls, version: str) -> AffinityRules:
        if version == AFFINITY_RULES_V1:
            return cls.v1()
        if version == AFFINITY_RULES_V2:
            return cls(
                version=AFFINITY_RULES_V2,
                base_by_code=MappingProxyType({}),
                penalty_by_code=MappingProxyType({}),
                novelty_basis_points=(10_000,),
                category_cap=100,
                turn_cap=20,
            )
        raise RelationshipRuleViolation(f"unknown affinity rules version: {version!r}")


@dataclass(frozen=True, slots=True)
class AffinityGate:
    """챕터 정의가 주는 목표와 카테고리 가중치. 캐릭터 × 챕터 행렬이 여기서 나온다."""

    target: int
    category_weights: Mapping[AffinityCategory, int]
    rules_version: str

    def __post_init__(self) -> None:
        if not _MIN_TARGET <= self.target <= _MAX_TARGET:
            raise ValueError(
                f"affinity target must be between {_MIN_TARGET} and {_MAX_TARGET}, "
                f"got {self.target}"
            )
        if not self.rules_version.strip():
            raise ValueError("affinity rules_version must not be empty")
        weights: dict[AffinityCategory, int] = {}
        for category in AffinityCategory:
            if category not in self.category_weights:
                raise ValueError(f"affinity gate is missing a weight for {category.value}")
            weight = self.category_weights[category]
            if not _MIN_CATEGORY_WEIGHT <= weight <= _MAX_CATEGORY_WEIGHT:
                raise ValueError(
                    f"{category.value} weight must be between {_MIN_CATEGORY_WEIGHT} and "
                    f"{_MAX_CATEGORY_WEIGHT} basis points, got {weight}"
                )
            weights[category] = weight
        object.__setattr__(self, "category_weights", MappingProxyType(weights))

    def __reduce__(self) -> tuple[object, ...]:
        """읽기 전용 뷰를 쓰면서도 직렬화된다.

        `MappingProxyType`은 pickle도 deepcopy도 못 한다. 이 게이트는 `GateTable` →
        `ChapterContract` → `RunContentBundle`에 실려 PostgreSQL 콘텐츠 저장소의 핀 캐시가
        `pickle.dumps`로 재는 대상이 되므로, 뷰를 그대로 두면 핀 조회 전체가 TypeError로
        죽는다. 평범한 dict로 풀었다가 생성자로 되돌려 `__post_init__`의 검증과 뷰 감싸기를
        다시 거치게 한다 — 역직렬화된 게이트도 불변이고 범위가 검증된 값이다.
        """
        return (type(self), (self.target, dict(self.category_weights), self.rules_version))


@dataclass(frozen=True, slots=True)
class TurnAffinity:
    turn_no: int
    gains: tuple[tuple[str, int], ...]
    penalty: int
    turn_total: int
    top_category: AffinityCategory | None
    score_after: int


@dataclass(frozen=True, slots=True)
class AffinityLedger:
    run_id: str
    rules_version: str
    turns: tuple[TurnAffinity, ...]
    category_totals: Mapping[AffinityCategory, int]
    score: int

    @classmethod
    def from_evidence(
        cls,
        ledger: EvidenceLedger,
        *,
        gate: AffinityGate,
        rules: AffinityRules,
    ) -> AffinityLedger:
        return cls.from_turn_reasons(
            ledger.run_id,
            tuple(
                    (record.turn_no, record.reason_codes, getattr(record, "affinity_points", None))
                for record in ledger.records
            ),
            gate=gate,
            rules=rules,
        )

    @classmethod
    def from_turn_reasons(
        cls,
        run_id: str,
        turns: tuple[tuple[int, frozenset[str]] | tuple[int, frozenset[str], int | None], ...],
        *,
        gate: AffinityGate,
        rules: AffinityRules,
    ) -> AffinityLedger:
        """턴 번호와 이유 코드만으로 같은 점수를 낸다.

        실행 상태 경로는 evidence 원장 전체를 읽지 않고 TURN envelope의 이유 코드만 읽는다.
        점수는 이유 코드에서만 나오므로 두 입력은 같은 결과를 낸다.
        """
        if gate.rules_version != rules.version:
            raise RelationshipRuleViolation(
                f"affinity gate pins {gate.rules_version!r} but rules are {rules.version!r}"
            )
        category_totals = dict.fromkeys(AffinityCategory, 0)
        prior_counts: dict[str, int] = {}
        scored: list[TurnAffinity] = []
        score = 0
        for item in sorted(turns, key=lambda item: item[0]):
            turn_no, reason_codes = item[:2]
            if rules.version == AFFINITY_RULES_V2:
                points = item[2] if len(item) == 3 else None
                if points is None:
                    points = _fallback_turn_points(frozenset(reason_codes), gate)
                if isinstance(points, bool) or not -10 <= points <= 20:
                    raise RelationshipRuleViolation("JEV affinity turn has invalid points")
                before = score
                score = max(_MIN_SCORE, min(_MAX_SCORE, score + points))
                applied = score - before
                scored.append(
                    TurnAffinity(
                        turn_no=turn_no,
                        gains=(),
                        penalty=max(0, -applied),
                        turn_total=applied,
                        top_category=None,
                        score_after=score,
                    )
                )
                continue
            gains, penalty = _score_turn(
                frozenset(reason_codes),
                gate=gate,
                rules=rules,
                category_totals=category_totals,
                prior_counts=prior_counts,
            )
            turn_total = sum(gain for _, gain in gains) - penalty
            score = max(_MIN_SCORE, min(_MAX_SCORE, score + turn_total))
            scored.append(
                TurnAffinity(
                    turn_no=turn_no,
                    gains=gains,
                    penalty=penalty,
                    turn_total=turn_total,
                    top_category=_top_category(gains),
                    score_after=score,
                )
            )
        return cls(
            run_id=run_id,
            rules_version=rules.version,
            turns=tuple(scored),
            category_totals=MappingProxyType(dict(category_totals)),
            score=score,
        )


def _fallback_turn_points(reason_codes: frozenset[str], gate: AffinityGate) -> int:
    """Deterministic fallback for legacy submissions without a JEV score."""
    old_gate = AffinityGate(
        target=gate.target,
        category_weights=gate.category_weights,
        rules_version=AFFINITY_RULES_V1,
    )
    old = AffinityLedger.from_turn_reasons(
        "affinity-fallback", ((1, reason_codes),),
        gate=old_gate, rules=AffinityRules.v1(),
    )
    return max(-10, min(20, old.turns[0].turn_total))


def _score_turn(
    reason_codes: frozenset[str],
    *,
    gate: AffinityGate,
    rules: AffinityRules,
    category_totals: dict[AffinityCategory, int],
    prior_counts: dict[str, int],
) -> tuple[tuple[tuple[str, int], ...], int]:
    """한 턴의 gain·penalty를 내고 run 누적기(카테고리 합·등장 횟수)를 그 자리에서 갱신한다.

    순회 순서는 코드 문자열 정렬로 고정한다 — 턴 상한 되돌림과 top_category 동률이
    이 순서에 기댄다.
    """
    gains: list[tuple[str, int]] = []
    penalty = 0
    for code in sorted(reason_codes):
        if code in rules.penalty_by_code:
            penalty += rules.penalty_by_code[code]
            continue
        category = CATEGORY_OF.get(code)
        base = rules.base_by_code.get(code)
        if category is None or base is None:
            raise RelationshipRuleViolation(f"unknown affinity reason code: {code!r}")
        novelty = rules.novelty(prior_counts.get(code, 0))
        prior_counts[code] = prior_counts.get(code, 0) + 1
        # §3.2 1번: 가중치를 먼저, 감쇠를 나중에 — 두 번의 내림 순서가 값을 바꾼다.
        gain = base * gate.category_weights[category] // _BASIS_POINTS
        gain = gain * novelty // _BASIS_POINTS
        gain = max(0, min(gain, rules.category_cap - category_totals[category]))
        category_totals[category] += gain
        gains.append((code, gain))

    excess = sum(gain for _, gain in gains) - rules.turn_cap
    for index in reversed(range(len(gains))):
        if excess <= 0:
            break
        code, gain = gains[index]
        cut = min(gain, excess)
        gains[index] = (code, gain - cut)
        category_totals[CATEGORY_OF[code]] -= cut
        excess -= cut
    return tuple(gains), penalty


def _top_category(gains: tuple[tuple[str, int], ...]) -> AffinityCategory | None:
    if not gains:
        return None
    # max는 첫 최대값을 남기고 gains는 코드 정렬 순이므로 동률은 정렬 앞이 이긴다.
    return CATEGORY_OF[max(gains, key=lambda item: item[1])[0]]


def _assert_vocabulary_is_fully_mapped() -> None:
    """어휘 v3의 모든 코드가 점수표에 있는지 import 시점에 확인한다(SDD 09 §4).

    누락은 런타임에 `from_evidence`가 그 코드를 만나는 순간에야 터진다. 그때는 이미
    사용자 턴이 진행 중이고, 새 코드를 어휘에만 넣고 표에 넣지 않은 실수가 실서비스
    턴에서 드러난다. import에서 막으면 테스트든 부팅이든 첫 줄에서 잡힌다.
    """
    missing_positive = sorted(
        rule.code
        for rule in RelationshipRuleSet.v3().reason_rules
        if rule.polarity is ReasonPolarity.POSITIVE and rule.code not in CATEGORY_OF
    )
    if missing_positive:
        raise RelationshipRuleViolation(
            "CATEGORY_OF is missing affinity categories for reason codes: "
            + ", ".join(missing_positive)
        )
    missing_negative = sorted(
        rule.code
        for rule in RelationshipRuleSet.v3().reason_rules
        if rule.polarity is ReasonPolarity.NEGATIVE and rule.code not in _PENALTY_BY_CODE_V1
    )
    if missing_negative:
        raise RelationshipRuleViolation(
            "penalty_by_code is missing penalties for reason codes: " + ", ".join(missing_negative)
        )


_assert_vocabulary_is_fully_mapped()
