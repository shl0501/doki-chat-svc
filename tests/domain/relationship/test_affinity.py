"""공략도 누적기 — SDD 09 §3.2 계산 규칙을 값으로 고정한다."""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence

import pytest

from relationship_quest_chat.domain.relationship.affinity import (
    CATEGORY_OF,
    AffinityCategory,
    AffinityGate,
    AffinityLedger,
    AffinityRules,
)
from relationship_quest_chat.domain.relationship.errors import RelationshipRuleViolation
from relationship_quest_chat.domain.relationship.rules import ReasonPolarity, RelationshipRuleSet
from tests.support.affinity import evidence_ledger

FLAT_WEIGHTS = {category: 10_000 for category in AffinityCategory}


def flat_gate(target: int = 50) -> AffinityGate:
    """가중치 1.0 게이트 — 계산식에서 base × novelty만 남겨 손으로 검산한다."""
    return AffinityGate(
        target=target,
        category_weights=dict(FLAT_WEIGHTS),
        rules_version="affinity-rules-v1",
    )


def build(turns: Sequence[Iterable[str]], *, gate: AffinityGate | None = None) -> AffinityLedger:
    return AffinityLedger.from_evidence(
        evidence_ledger(turns),
        gate=gate if gate is not None else flat_gate(),
        rules=AffinityRules.v1(),
    )


def snapshot(ledger: AffinityLedger) -> str:
    return json.dumps(
        {
            "category_totals": {
                category.value: total for category, total in ledger.category_totals.items()
            },
            "rules_version": ledger.rules_version,
            "run_id": ledger.run_id,
            "score": ledger.score,
            "turns": [
                {
                    "gains": [list(gain) for gain in turn.gains],
                    "penalty": turn.penalty,
                    "score_after": turn.score_after,
                    "top_category": turn.top_category.value if turn.top_category else None,
                    "turn_no": turn.turn_no,
                    "turn_total": turn.turn_total,
                }
                for turn in ledger.turns
            ],
        },
        ensure_ascii=False,
        sort_keys=True,
    )


def test_rules_v1_matches_sdd_table() -> None:
    rules = AffinityRules.v1()

    assert rules.version == "affinity-rules-v1"
    assert rules.novelty_basis_points == (10_000, 7_000, 5_000, 3_000)
    assert (rules.category_cap, rules.turn_cap) == (40, 20)
    assert dict(rules.base_by_code) == {
        "BOUNDARY_RESPECT": 10,
        "CLEAR_INTEREST": 10,
        "CONFIDENT_STANCE": 10,
        "CONSIDERATE_GESTURE": 10,
        "EMPATHETIC_RESPONSE": 10,
        "FLIRTATIOUS_TENSION": 10,
        "GENERIC_COMPLIMENT": 4,
        "OWN_WORLD": 10,
        "PLAYFUL_BANTER": 10,
        "REMEMBERED_DETAIL": 10,
        "RESPECTFUL_CURIOSITY": 10,
        "SHARED_INTEREST": 10,
        "SINCERE_COMPLIMENT": 10,
        "THOUGHTFUL_PROPOSAL": 10,
        "THOUGHTFUL_SELF_DISCLOSURE": 10,
    }
    assert dict(rules.penalty_by_code) == {
        "AWKWARD_OVERSTEP": 3,
        "DISENGAGED_RESPONSE": 5,
        "DISMISSIVE": 5,
        "INCONSISTENT": 3,
        "PRESSURE_OR_HOSTILITY": 10,
        "RUSHED_INTIMACY": 5,
        "SELF_ABSORBED": 5,
    }
    assert AffinityRules.for_version("affinity-rules-v1") == rules
    with pytest.raises(RelationshipRuleViolation):
        AffinityRules.for_version("affinity-rules-v3")


def test_jev_points_accumulate_with_ceiling_floor_and_no_category_bias() -> None:
    gate = AffinityGate(
        target=50,
        category_weights=dict(FLAT_WEIGHTS),
        rules_version="affinity-rules-v2",
    )
    ledger = AffinityLedger.from_turn_reasons(
        "run", ((1, frozenset(), -5), (2, frozenset(), 6),
                (3, frozenset(), 5), (4, frozenset(), -10)),
        gate=gate,
        rules=AffinityRules.for_version("affinity-rules-v2"),
    )
    assert [turn.score_after for turn in ledger.turns] == [0, 6, 11, 1]
    assert [turn.turn_total for turn in ledger.turns] == [0, 6, 5, -10]
    assert ledger.score == 1
    assert all(turn.top_category is None for turn in ledger.turns)
    fallback = AffinityLedger.from_turn_reasons(
        "run", ((1, frozenset({"RESPECTFUL_CURIOSITY"})),),
        gate=gate, rules=AffinityRules.for_version("affinity-rules-v2"),
    )
    assert fallback.score == 10


def test_category_and_base_tables_cover_the_v3_vocabulary() -> None:
    """CATEGORY_OF는 어휘 v3(22종)의 긍정 코드와 정확히 같고, 부정은 차감 표가 덮는다."""
    rules_v3 = RelationshipRuleSet.v3().reason_rules
    positive = {rule.code for rule in rules_v3 if rule.polarity is ReasonPolarity.POSITIVE}
    negative = {rule.code for rule in rules_v3 if rule.polarity is ReasonPolarity.NEGATIVE}

    assert set(CATEGORY_OF) == positive
    assert set(AffinityRules.v1().base_by_code) == positive
    assert negative == set(AffinityRules.v1().penalty_by_code)


def test_category_display_names_are_korean() -> None:
    assert [category.display_name for category in AffinityCategory] == [
        "관심",
        "배려",
        "매력",
        "진심",
        "확신",
    ]


def test_from_evidence_is_deterministic() -> None:
    turns = [
        {"RESPECTFUL_CURIOSITY"},
        {"EMPATHETIC_RESPONSE", "PLAYFUL_BANTER"},
        {"PRESSURE_OR_HOSTILITY", "RESPECTFUL_CURIOSITY"},
        {"GENERIC_COMPLIMENT"},
    ]

    first = build(turns)
    second = build(turns)

    assert first == second
    assert snapshot(first) == snapshot(second)
    assert first.run_id == "affinity-run"
    assert first.rules_version == "affinity-rules-v1"
    # 10 → +20 → (+7 −10) → +4
    assert [turn.turn_total for turn in first.turns] == [10, 20, -3, 4]
    assert first.score == 31
    assert dict(first.category_totals) == {
        AffinityCategory.INTEREST: 17,
        AffinityCategory.CARE: 10,
        AffinityCategory.CHARM: 14,
        AffinityCategory.SINCERITY: 0,
        AffinityCategory.CERTAINTY: 0,
    }


def test_category_cap_forces_diversity() -> None:
    ledger = build([{"RESPECTFUL_CURIOSITY"}] * 10)

    assert [turn.turn_total for turn in ledger.turns] == [10, 7, 5, 3, 3, 3, 3, 3, 3, 0]
    assert ledger.score == 40
    assert ledger.category_totals[AffinityCategory.INTEREST] == 40
    # 상한에 닿아 0점이 된 턴도 어떤 카테고리였는지는 남는다.
    assert {turn.top_category for turn in ledger.turns} == {AffinityCategory.INTEREST}


def test_turn_cap_rolls_back_category_totals() -> None:
    ledger = build([{"EMPATHETIC_RESPONSE", "PLAYFUL_BANTER", "RESPECTFUL_CURIOSITY"}])
    turn = ledger.turns[0]

    assert turn.turn_total == 20
    assert sum(ledger.category_totals.values()) == 20
    # 깎인 몫은 정렬 마지막 코드에서 되돌린다.
    assert turn.gains == (
        ("EMPATHETIC_RESPONSE", 10),
        ("PLAYFUL_BANTER", 10),
        ("RESPECTFUL_CURIOSITY", 0),
    )
    assert ledger.category_totals[AffinityCategory.INTEREST] == 0
    assert turn.top_category is AffinityCategory.CARE


def test_novelty_floor_never_zero() -> None:
    ledger = build([{"RESPECTFUL_CURIOSITY"}] * 5)

    assert [turn.gains[0][1] for turn in ledger.turns] == [10, 7, 5, 3, 3]
    assert ledger.turns[-1].turn_total == 3


def test_penalty_ignores_novelty() -> None:
    ledger = build([{"PRESSURE_OR_HOSTILITY"}] * 3)

    assert [turn.penalty for turn in ledger.turns] == [10, 10, 10]
    assert [turn.turn_total for turn in ledger.turns] == [-10, -10, -10]
    assert [turn.top_category for turn in ledger.turns] == [None, None, None]
    assert ledger.score == 0


def test_category_weight_scales_gain() -> None:
    gate = AffinityGate(
        target=50,
        category_weights={
            **FLAT_WEIGHTS,
            AffinityCategory.INTEREST: 12_000,
            AffinityCategory.CERTAINTY: 6_000,
        },
        rules_version="affinity-rules-v1",
    )

    ledger = build(
        [{"RESPECTFUL_CURIOSITY", "THOUGHTFUL_PROPOSAL"}, {"RESPECTFUL_CURIOSITY"}],
        gate=gate,
    )

    assert ledger.turns[0].gains == (("RESPECTFUL_CURIOSITY", 12), ("THOUGHTFUL_PROPOSAL", 6))
    # 12 × 70% = 8.4 → 내림 8
    assert ledger.turns[1].gains == (("RESPECTFUL_CURIOSITY", 8),)
    assert ledger.score == 26


def test_two_floors_follow_the_spec_order() -> None:
    """§3.2 1번은 가중치 → 감쇠 순서다. base가 작은 코드에서 두 내림의 순서가 갈린다."""
    gate = AffinityGate(
        target=50,
        category_weights={**FLAT_WEIGHTS, AffinityCategory.CHARM: 12_000},
        rules_version="affinity-rules-v1",
    )

    ledger = build([{"GENERIC_COMPLIMENT"}, {"GENERIC_COMPLIMENT"}], gate=gate)

    # 4 × 1.2 = 4.8 → 4, 그 4의 70% = 2.8 → 2. 한 번에 곱해 내리면 3이라 순서가 계약이다.
    assert [turn.turn_total for turn in ledger.turns] == [4, 2]


def test_unknown_positive_code_raises() -> None:
    # 어휘에 없는 긍정 코드를 조용히 0점으로 흘리지 않는다.
    with pytest.raises(RelationshipRuleViolation, match="UNMAPPED_POSITIVE"):
        build([{"UNMAPPED_POSITIVE"}])
    # 부정도 대칭: 차감 표에 없는 코드를 감점 0으로 넘기지 않는다.
    with pytest.raises(RelationshipRuleViolation, match="UNMAPPED_NEGATIVE"):
        build([{"UNMAPPED_NEGATIVE"}])


def test_gate_rejects_missing_category() -> None:
    weights = dict(FLAT_WEIGHTS)
    del weights[AffinityCategory.CERTAINTY]

    with pytest.raises(ValueError, match="CERTAINTY"):
        AffinityGate(target=50, category_weights=weights, rules_version="affinity-rules-v1")


def test_gate_rejects_out_of_range_target_and_weight() -> None:
    for target in (0, 101):
        with pytest.raises(ValueError, match="target"):
            AffinityGate(
                target=target,
                category_weights=dict(FLAT_WEIGHTS),
                rules_version="affinity-rules-v1",
            )
    for weight in (4_999, 15_001):
        with pytest.raises(ValueError, match="CHARM"):
            AffinityGate(
                target=50,
                category_weights={**FLAT_WEIGHTS, AffinityCategory.CHARM: weight},
                rules_version="affinity-rules-v1",
            )


def test_rules_version_pin_mismatch_raises() -> None:
    """게이트가 핀한 버전과 다른 rules로 점수를 내면 정산 digest가 거짓말을 한다."""
    gate = AffinityGate(
        target=50,
        category_weights=dict(FLAT_WEIGHTS),
        rules_version="affinity-rules-v9",
    )

    with pytest.raises(RelationshipRuleViolation, match="affinity-rules-v9"):
        AffinityLedger.from_evidence(
            evidence_ledger([{"SHARED_INTEREST"}]), gate=gate, rules=AffinityRules.v1()
        )
