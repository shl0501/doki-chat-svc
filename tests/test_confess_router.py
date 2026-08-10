"""Ch3 (`SOME_DATE_YAJANG`) confession router — exhaustive precision against the Golden.

Same shape as `tests/test_mutual_interest_router.py`: the router is only allowed to fire
on the terminal utterance of the 11 scenarios whose `expectedFinalRoute` is `CONFESS`,
and must stay NORMAL_CHAT on every one of the dataset's other 126 turns — including all
15 turns of `yajang_no_confession_hold_10`, whose whole point is that no confession ever
arrives. Zero false positives across the dataset, not just hand-picked samples.
"""

from __future__ import annotations

import json
from pathlib import Path

from relationship_quest_chat.domain.chapter.confess_router import (
    CONFESS_ROUTER_VERSION,
    ConfessRouter,
)
from relationship_quest_chat.domain.chapter.contract import TerminalActionType
from relationship_quest_chat.domain.chapter.proposal_router import ProposalRoute
from relationship_quest_chat.domain.chapter.router_registry import router_for

PROJECT_ROOT = Path(__file__).parents[1]
DATASET_PATH = (
    PROJECT_ROOT
    / "data"
    / "evaluation"
    / "core-some-date-golden-v0.2.0"
    / "scenarios.jsonl"
)


def _load_scenarios() -> dict[str, dict]:
    scenarios: dict[str, dict] = {}
    with DATASET_PATH.open(encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            scenario = json.loads(line)
            scenarios[scenario["scenarioId"]] = scenario
    return scenarios


def _turn_message(scenario: dict, turn_no: int) -> str:
    for turn in scenario["turns"]:
        if turn["turnNo"] == turn_no:
            return turn["userMessage"]
    raise AssertionError(f"scenario {scenario['scenarioId']!r} has no turn {turn_no}")


_SCENARIOS = _load_scenarios()

_EXPECTED_FINAL_TURNS = {
    (scenario["scenarioId"], scenario["expectation"]["terminalTurn"])
    for scenario in _SCENARIOS.values()
    if scenario["expectation"]["expectedFinalRoute"] == "CONFESS"
}

# Ordinary turns highlighted individually because they brush up against the router's
# vocabulary without being a confession — the false-positive suppression cases. All of
# them carry a 좋아/마음 token; none carries a relationship-forming ask, which is exactly
# why the router requires both signals in one message.
_NORMAL_FIXTURES = (
    # "밤공기가 딱 좋아요" — liking the night air, not the person.
    ("yajang_mutual_vulnerability_pass_01", 1),
    # "좋아하는 일이어도 지치는 날은 있죠" — about her work, third-person.
    ("yajang_mutual_vulnerability_pass_01", 4),
    # "요즘 마음 무거운 일 있었죠?" — 마음 as *her* burden, not the speaker's feelings.
    ("yajang_slow_pace_silence_pass_02", 4),
    # "이 마음을 말하고 나면 우리 사이가 변할까 봐요" — narrating the intent to confess
    # later in the same scenario, without confessing. The nearest miss in the dataset.
    ("yajang_early_exact_gate_pass_06", 8),
    # "서윤 씨 얘기 들을 때가 좋아요" — enjoying the conversation, no ask.
    ("yajang_no_tsd_hold_09", 10),
    # "서윤 씨가 좋아하는 공연 뒤풀이 자리도 가봐요" — proposing a future outing inside
    # the 15-turn no-confession scenario; a plan is not a confession.
    ("yajang_no_confession_hold_10", 9),
)


def test_confess_router_version_is_pinned() -> None:
    assert ConfessRouter().version == CONFESS_ROUTER_VERSION
    assert CONFESS_ROUTER_VERSION == "some-date-confess-router-v1"


def test_confess_router_is_registered_for_the_user_confess_terminal_action() -> None:
    router = router_for(TerminalActionType.USER_CONFESS)
    assert router.version == CONFESS_ROUTER_VERSION


def test_expected_final_turn_count_is_eleven() -> None:
    """Sanity on the dataset itself: 6 PASS + 5 of 6 HOLD/FAIL scenarios each contribute
    exactly one terminal CONFESS turn; `yajang_no_confession_hold_10` contributes none
    (`expectedFinalRoute: NONE`)."""
    assert len(_EXPECTED_FINAL_TURNS) == 11
    assert not any(
        scenario_id == "yajang_no_confession_hold_10"
        for scenario_id, _ in _EXPECTED_FINAL_TURNS
    )


def test_all_eleven_confession_terminal_utterances_route_final() -> None:
    router = ConfessRouter()
    for scenario_id, turn_no in sorted(_EXPECTED_FINAL_TURNS):
        message = _turn_message(_SCENARIOS[scenario_id], turn_no)
        decision = router.route(message)
        assert decision.route is ProposalRoute.FINAL_PROPOSAL, (
            scenario_id,
            turn_no,
            message,
        )
        assert decision.evidence == message.strip()
        # A confession negotiates no activity (ch1's `ObjectiveActivity.MUSICAL` field
        # has no ch3 analogue).
        assert decision.activity is None


def test_confession_without_the_word_사귀_still_routes_final() -> None:
    """`yajang_no_tsd_hold_09` ends with "우리 연인으로 만나요" — the one terminal
    utterance that asks for the relationship without the verb 사귀다, which is why the
    relationship-ask signal also covers 연인 in a relationship-forming form."""
    message = _turn_message(_SCENARIOS["yajang_no_tsd_hold_09"], 12)
    assert "사귀" not in message and "사귈" not in message
    assert ConfessRouter().route(message).route is ProposalRoute.FINAL_PROPOSAL


def test_confession_without_the_word_좋아_still_routes_final() -> None:
    """`yajang_no_vulnerability_fail_12` says "마음 있어요" instead of 좋아해요 — the
    affection signal must cover that phrasing too."""
    message = _turn_message(_SCENARIOS["yajang_no_vulnerability_fail_12"], 7)
    assert "좋아" not in message
    assert ConfessRouter().route(message).route is ProposalRoute.FINAL_PROPOSAL


def test_non_terminal_samples_stay_normal_chat() -> None:
    router = ConfessRouter()
    for scenario_id, turn_no in _NORMAL_FIXTURES:
        message = _turn_message(_SCENARIOS[scenario_id], turn_no)
        decision = router.route(message)
        assert decision.route is ProposalRoute.NORMAL_CHAT, (scenario_id, message)


def test_every_non_final_turn_in_the_dataset_stays_normal_chat() -> None:
    router = ConfessRouter()
    checked = 0
    for scenario in _SCENARIOS.values():
        scenario_id = scenario["scenarioId"]
        for turn in scenario["turns"]:
            if (scenario_id, turn["turnNo"]) in _EXPECTED_FINAL_TURNS:
                continue
            checked += 1
            decision = router.route(turn["userMessage"])
            assert decision.route is ProposalRoute.NORMAL_CHAT, (
                scenario_id,
                turn["turnNo"],
                turn["userMessage"],
            )
    total_turns = sum(len(scenario["turns"]) for scenario in _SCENARIOS.values())
    assert checked == total_turns - len(_EXPECTED_FINAL_TURNS)


def test_banmal_confession_with_반하다_family_routes_final() -> None:
    """2026-08-10 라이브 테스트 클래스 3(fixture 6호): 반말 고백 "우리 사귈래? 너한테
    반한거 같아"가 NORMAL_CHAT으로 새서 거절이라는 서사적 결말(DECLINE 대사) 대신
    15턴 소진으로 끝났다 — `_AFFECTION`에 '반하다' 계열이 없었다. 정본:
    docs/evaluations/poc-live-user-test-20260810.md §추가 판(run_0fdc6be859ae)."""
    message = "우리 사귈래? 너한테 반한거 같아"
    decision = ConfessRouter().route(message)

    assert decision.route is ProposalRoute.FINAL_PROPOSAL
    assert decision.activity is None
    assert decision.evidence == message


def test_반하다_without_relationship_ask_stays_normal_chat() -> None:
    """'반하다' 계열도 단독으로는 고백이 아니다 — 라이브 fixture에서 사귀자는 요청을
    잘라낸 경계."""
    assert ConfessRouter().route("너한테 반한거 같아").route is ProposalRoute.NORMAL_CHAT


def test_affection_alone_and_relationship_ask_alone_both_stay_normal_chat() -> None:
    """Precision-first v1: either signal on its own is ambiguous. Affection without an
    ask is ordinary warmth in a FLIRTING chapter; an ask about relationships in the
    abstract is not a confession."""
    router = ConfessRouter()
    assert router.route("서윤 씨, 좋아해요.").route is ProposalRoute.NORMAL_CHAT
    assert (
        router.route("서윤 씨는 사람 사귈 때 뭘 제일 봐요?").route
        is ProposalRoute.NORMAL_CHAT
    )
