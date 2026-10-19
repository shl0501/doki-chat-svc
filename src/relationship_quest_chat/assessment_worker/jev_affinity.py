"""TypeSafe JEV score for newly pinned affinity-rules-v2 chapters."""

from __future__ import annotations

import json
import math
import os
import urllib.request

from relationship_quest_chat.domain.relationship.affinity import (
    AFFINITY_RULES_V1,
    AffinityGate,
    AffinityLedger,
    AffinityRules,
)

RUBRIC = (
    "명백한 압박, 모욕, 경계 침범",
    "상대의 감정이나 말을 무시하는 부정적 반응",
    "관계에 변화를 주지 않는 의미 없는 반복이나 단답",
    "짧지만 자연스럽게 대화를 이어 가는 반응",
    "상대의 이야기에 관심을 보이며 대화를 이어 감",
    "상대의 감정을 자연스럽게 공감하고 받아 줌",
    "상대의 상황을 구체적으로 이해하고 배려함",
    "앞선 대화 내용을 기억하여 진솔하게 연결함",
    "상대가 중요하게 여기는 것을 정확히 알아보고 표현함",
    "깊은 신뢰와 호감을 쌓는 특별히 진솔한 행동",
)
POINTS = (-10, -5, 0, 5, 6, 7, 9, 11, 15, 20)


def points_from_probabilities(probabilities: dict[str, float]) -> int:
    values = [float(probabilities.get(str(i), 0)) for i in range(len(POINTS))]
    if any(not math.isfinite(value) or value < 0 for value in values):
        raise ValueError("invalid JEV probabilities")
    if not 0.98 <= sum(values) <= 1.02:
        raise ValueError("JEV probabilities do not sum to one")
    raw = sum(probability * points for probability, points in zip(values, POINTS, strict=True))
    return 0 if abs(raw) < 1.5 else max(-10, min(20, math.ceil(raw)))


def score_turn(*, character_line: str, user_line: str, prior: tuple[tuple[str, str], ...]) -> int:
    key = os.environ.get("JEV_API_KEY", "").strip()
    if not key:
        raise RuntimeError("JEV_API_KEY is required for affinity-rules-v2")
    context = []
    for character, user in prior[-2:]:
        context.extend(({"role": "character", "text": character}, {"role": "user", "text": user}))
    body = {
        "model": "jev-latest",
        "state": {
            "recent_dialogue": context,
            "character_message": character_line,
            "current_user_message": user_line,
        },
        "questions": {
            "affinity": {
                "type": "score",
                "instructions": (
                    "이번 사용자 발화가 상대와의 관계에 주는 영향만 판단한다. "
                    "캐릭터의 발화는 맥락으로만 읽는다. "
                    "일상적인 관심과 자연스러운 공감도 호감으로 인정한다. "
                    "반복적 단답은 중립이다."
                ),
                "criteria": RUBRIC,
            }
        },
    }
    request = urllib.request.Request(
        "https://api.typesafe.ai/v1/systemone",
        data=json.dumps(body, ensure_ascii=False).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=8) as response:
        result = json.load(response)
    return points_from_probabilities(result["answers"]["affinity"]["probabilities"])


def fallback_points(*, reason_codes: frozenset[str], gate: AffinityGate) -> int:
    """Existing deterministic reason rubric, bounded to one turn, if JEV fails."""
    old_gate = AffinityGate(
        target=gate.target,
        category_weights=gate.category_weights,
        rules_version=AFFINITY_RULES_V1,
    )
    old = AffinityLedger.from_turn_reasons(
        "fallback",
        ((1, reason_codes),),
        gate=old_gate,
        rules=AffinityRules.v1(),
    )
    return max(-10, min(20, old.turns[0].turn_total))
