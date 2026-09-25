"""지금 마음 단계 — 공략도 원장에서 매 턴 캐릭터의 마음 단계를 정한다.

대사 프롬프트는 숫자를 보지 않는다. 여기서 정한 단계는 챕터 관계 설정의 문장 하나로만
바뀌어 들어간다(설계: docs/superpowers/plans/2026-09-25-mood-ladder-handoff.md §2).
단계는 챕터 목표 점수 대비 비율로 정하고, 가장 최근에 평가된 턴이 벌점으로 점수를 깎았으면
아래 단계로 내린다. 대사 생성은 평가보다 먼저 돌 수 있으므로 끝난 평가까지만 본다.
"""

from __future__ import annotations

from enum import StrEnum

from relationship_quest_chat.domain.relationship.affinity import AffinityGate, AffinityLedger

#: 목표 대비 이 비율(%) 이상이면 중간 단계. 실험으로 조정한다.
MOOD_MIDDLE_FROM_PERCENT = 30
#: 목표 대비 이 비율(%) 이상이면 챕터 상한 단계.
MOOD_TOP_FROM_PERCENT = 70


class MoodStep(StrEnum):
    DOWN = "DOWN"
    START = "START"
    MIDDLE = "MIDDLE"
    TOP = "TOP"


def mood_step(ledger: AffinityLedger, gate: AffinityGate) -> MoodStep:
    """평가가 끝난 턴까지의 원장으로 지금 마음 단계를 고른다."""

    if not ledger.turns:
        return MoodStep.START
    if ledger.turns[-1].turn_total < 0:
        return MoodStep.DOWN
    percent = ledger.score * 100 // gate.target
    if percent >= MOOD_TOP_FROM_PERCENT:
        return MoodStep.TOP
    if percent >= MOOD_MIDDLE_FROM_PERCENT:
        return MoodStep.MIDDLE
    return MoodStep.START


__all__ = [
    "MOOD_MIDDLE_FROM_PERCENT",
    "MOOD_TOP_FROM_PERCENT",
    "MoodStep",
    "mood_step",
]
