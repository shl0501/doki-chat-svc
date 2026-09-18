"""실제 세션 5개의 공략도 궤적 — 설계 §5.1 보정 표를 값으로 고정한다.

픽스처는 활성 5캐릭터의 챕터 1 실제 세션을 assessor-gemini-3-6-flash-minimal-v1 + scene
모드로 평가한 결과다(scripts/affinity/build_session_fixture.py로 재생성한다). 설계 §5.1
표는 카테고리 가중치 없이 만든 값이므로 여기서도 1.0 행렬로 비교한다.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from relationship_quest_chat.domain.relationship.affinity import (
    AffinityCategory,
    AffinityGate,
    AffinityLedger,
    AffinityRules,
)
from tests.support.affinity import evidence_ledger
from tests.support.paths import FIXTURES_DIR

FIXTURE_PATH = FIXTURES_DIR / "affinity" / "sessions-2026-09-15.json"
TURNS_PER_SESSION = 10
CHAPTER_1_TARGET = 50
FLAT_WEIGHTS = {category: 10_000 for category in AffinityCategory}

# 설계 §5.1 "10턴 궤적 (base 10, novelty 100/70/50/30, cap 40/20)".
DESIGN_TRAJECTORIES: dict[str, tuple[int, ...]] = {
    "han-somin-ch1": (20, 20, 17, 17, 17, 24, 29, 32, 35, 45),  # 한소민
    "lee-haeun-ch1": (10, 20, 27, 34, 39, 44, 50, 56, 59, 59),  # 이하은
    "lee-seoyeon-ch1": (0, 10, 10, 17, 32, 39, 42, 47, 57, 60),  # 이서연
    "park-sera-ch1": (10, 20, 27, 34, 39, 44, 54, 57, 60, 60),  # 박세라
    "seo-jian-ch1": (0, 10, 20, 30, 40, 47, 52, 52, 59, 59),  # 서지안
}

# 같은 표의 "카테고리 수" 열 — 한 카테고리만 파서 쌓은 점수가 아님을 같이 고정한다.
DESIGN_CATEGORY_COUNTS: dict[str, int] = {
    "han-somin-ch1": 3,
    "lee-haeun-ch1": 2,
    "lee-seoyeon-ch1": 3,
    "park-sera-ch1": 3,
    "seo-jian-ch1": 3,
}

# 목표 50에 처음 닿는 턴. None은 10턴 예산 안에 못 닿았다는 뜻이다(한소민 45).
TARGET_REACH_TURNS: dict[str, int | None] = {
    "han-somin-ch1": None,
    "lee-haeun-ch1": 7,
    "lee-seoyeon-ch1": 9,
    "park-sera-ch1": 7,
    "seo-jian-ch1": 7,
}


def load_sessions() -> dict[str, Any]:
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def flat_gate() -> AffinityGate:
    """가중치 1.0 게이트 — 설계 §5.1 표가 가중치 없이 만든 값이라 같은 조건으로 맞춘다."""
    return AffinityGate(
        target=CHAPTER_1_TARGET,
        category_weights=dict(FLAT_WEIGHTS),
        rules_version="affinity-rules-v1",
    )


def ledger_for(session_key: str, session: Any) -> AffinityLedger:
    turns = [turn["reasonCodes"] for turn in session["turns"]]
    return AffinityLedger.from_evidence(
        evidence_ledger(turns, run_id=session_key),
        gate=flat_gate(),
        rules=AffinityRules.v1(),
    )


def reach_turn(ledger: AffinityLedger, target: int) -> int | None:
    for turn in ledger.turns:
        if turn.score_after >= target:
            return turn.turn_no
    return None


def test_fixture_holds_five_sessions_of_ten_turns() -> None:
    sessions = load_sessions()

    assert sorted(sessions) == sorted(DESIGN_TRAJECTORIES)
    for session_key, session in sessions.items():
        turn_numbers = [turn["turnNo"] for turn in session["turns"]]
        assert turn_numbers == list(range(1, TURNS_PER_SESSION + 1)), session_key
        for turn in session["turns"]:
            codes = turn["reasonCodes"]
            assert codes == sorted(set(codes)), (session_key, turn["turnNo"])


@pytest.mark.parametrize("session_key", sorted(DESIGN_TRAJECTORIES))
def test_real_session_trajectory_matches_design_table(session_key: str) -> None:
    ledger = ledger_for(session_key, load_sessions()[session_key])

    trajectory = tuple(turn.score_after for turn in ledger.turns)
    categories = sum(1 for total in ledger.category_totals.values() if total > 0)

    assert trajectory == DESIGN_TRAJECTORIES[session_key]
    assert ledger.score == DESIGN_TRAJECTORIES[session_key][-1]
    assert categories == DESIGN_CATEGORY_COUNTS[session_key]
    assert ledger.rules_version == "affinity-rules-v1"


def test_target_50_is_reached_by_four_sessions() -> None:
    """네 세션이 7·7·7·9턴에 목표 50을 넘고 한소민만 45로 못 넘는다.

    계획서는 서지안을 8턴으로 적었지만 §5.1 표의 서지안 7턴 값이 52라 그 표대로면 이미
    목표를 넘는다. 계산과 §5.1 표가 일치하므로 계산값을 핀하고 계획서 쪽을 스펙 정정으로
    남긴다(Task 7).
    """
    sessions = load_sessions()

    reached = {
        session_key: reach_turn(ledger_for(session_key, session), CHAPTER_1_TARGET)
        for session_key, session in sessions.items()
    }
    somin = ledger_for("han-somin-ch1", sessions["han-somin-ch1"])

    assert reached == TARGET_REACH_TURNS
    assert somin.score == 45
    assert somin.score < CHAPTER_1_TARGET


def test_negative_codes_are_kept_in_the_fixture() -> None:
    """한소민 3턴의 AWKWARD_OVERSTEP(−3)이 픽스처에 남아 점수를 깎는다."""
    somin = load_sessions()["han-somin-ch1"]

    assert somin["turns"][2]["reasonCodes"] == ["AWKWARD_OVERSTEP"]

    ledger = ledger_for("han-somin-ch1", somin)
    third = ledger.turns[2]

    assert (third.penalty, third.turn_total, third.gains) == (3, -3, ())
    assert third.top_category is None
