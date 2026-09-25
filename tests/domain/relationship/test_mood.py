"""지금 마음 단계 — 목표 대비 비율과 직전 벌점으로 단계를 고른다."""

from __future__ import annotations

from relationship_quest_chat.domain.relationship.affinity import (
    AffinityCategory,
    AffinityGate,
    AffinityLedger,
    AffinityRules,
)
from relationship_quest_chat.domain.relationship.mood import MoodStep, mood_step
from tests.support.affinity import evidence_ledger

GATE = AffinityGate(
    target=50,
    category_weights={category: 10_000 for category in AffinityCategory},
    rules_version="affinity-rules-v1",
)


def step(*turns: tuple[str, ...]) -> MoodStep:
    ledger = AffinityLedger.from_evidence(
        evidence_ledger(turns), gate=GATE, rules=AffinityRules.v1()
    )
    return mood_step(ledger, GATE)


def test_no_assessed_turn_starts_at_start() -> None:
    assert step() is MoodStep.START


def test_ratio_of_target_picks_start_middle_top() -> None:
    # 가중치 1.0이면 코드 하나가 10점이다. 목표 50의 30%=15, 70%=35.
    assert step(("RESPECTFUL_CURIOSITY",)) is MoodStep.START
    assert step(("RESPECTFUL_CURIOSITY", "EMPATHETIC_RESPONSE")) is MoodStep.MIDDLE
    assert (
        step(
            ("RESPECTFUL_CURIOSITY", "EMPATHETIC_RESPONSE"),
            ("PLAYFUL_BANTER", "SINCERE_COMPLIMENT"),
        )
        is MoodStep.TOP
    )


def test_penalty_on_latest_turn_steps_down_even_with_a_high_score() -> None:
    assert (
        step(
            ("RESPECTFUL_CURIOSITY", "EMPATHETIC_RESPONSE"),
            ("PLAYFUL_BANTER", "SINCERE_COMPLIMENT"),
            ("DISMISSIVE",),
        )
        is MoodStep.DOWN
    )


def test_recovery_after_penalty_uses_the_ratio_again() -> None:
    assert (
        step(
            ("RESPECTFUL_CURIOSITY", "EMPATHETIC_RESPONSE"),
            ("DISMISSIVE",),
            ("PLAYFUL_BANTER",),
        )
        is MoodStep.MIDDLE
    )


def test_turn_reason_codes_score_like_the_evidence_ledger() -> None:
    turns = (("RESPECTFUL_CURIOSITY",), ("DISMISSIVE", "PLAYFUL_BANTER"), ("SHARED_INTEREST",))
    rules = AffinityRules.v1()
    from_evidence = AffinityLedger.from_evidence(evidence_ledger(turns), gate=GATE, rules=rules)
    from_codes = AffinityLedger.from_turn_reasons(
        from_evidence.run_id,
        tuple((index + 1, frozenset(codes)) for index, codes in enumerate(turns)),
        gate=GATE,
        rules=rules,
    )
    assert from_codes == from_evidence
