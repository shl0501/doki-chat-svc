from __future__ import annotations

import json
from pathlib import Path

from relationship_quest_chat.domain.chapter.mutual_interest_router import (
    MUTUAL_INTEREST_ROUTER_VERSION,
    MutualInterestConfirmRouter,
)
from relationship_quest_chat.domain.chapter.proposal_router import ProposalRoute

PROJECT_ROOT = Path(__file__).parents[1]
DATASET_PATH = (
    PROJECT_ROOT
    / "data"
    / "evaluation"
    / "core-first-date-golden-v0.2.0"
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


def _expected_final_turns() -> set[tuple[str, int]]:
    """Every `(scenarioId, turnNo)` the dataset itself expects to route
    `CONFIRM_MUTUAL_INTEREST`: the terminal turn of every PASS scenario (6) plus the
    terminal turn of every HOLD/FAIL scenario whose `expectedFinalRoute` is
    `CONFIRM_MUTUAL_INTEREST` (5 of the dataset's 6 HOLD/FAIL scenarios — the 6th,
    `first_date_no_proposal_hold_09`, times out after 15 ordinary turns with
    `expectedFinalRoute: NONE`, so none of its turns belong in this set). 6 + 5 = 11.
    The router only judges message-level intent, not settlement readiness, so HOLD/FAIL
    outcomes must still route FINAL for their terminal utterance."""
    return {
        (scenario["scenarioId"], scenario["expectation"]["terminalTurn"])
        for scenario in _SCENARIOS.values()
        if scenario["expectation"]["expectedFinalRoute"] == "CONFIRM_MUTUAL_INTEREST"
    }


_EXPECTED_FINAL_TURNS = _expected_final_turns()

# A few of the 11 FINAL fixtures for readable, individually-named regression coverage
# (full coverage of all 11 is still exercised exhaustively below, data-driven from the
# dataset itself). These two previously stayed NORMAL_CHAT under the router's first
# revision — `마음 가는`/`마음 있어요` lack the "이" particle or use a different verb
# ending than `마음이 가요` — and are the two the router's recall was widened to cover.
_HOSTILITY_FAIL_TERMINAL = ("first_date_hostility_fail_11", 9)
_NO_AFFECTION_FAIL_TERMINAL = ("first_date_no_affection_fail_12", 7)

# Ordinary, non-terminal turns highlighted individually because they brush up against
# the router's vocabulary (praise for the show, questions about the character's own
# taste, speculation) without expressing both current affection *and* progression
# intent directed at the character — the false-positive suppression cases the router
# must reject. Full non-terminal coverage (every turn in the dataset not in
# `_EXPECTED_FINAL_TURNS`, including all 15 turns of the no-proposal HOLD scenario) is
# exercised exhaustively below.
_NORMAL_FIXTURES = (
    # Question about the character's own taste for musicals (no affection expressed).
    ("first_date_hostility_fail_11", 3),
    # Praise for the performance ("좋았어요") plus a question — not about the partner.
    ("first_date_no_proposal_hold_09", 6),
    # This scenario's own "terminal" (last) turn: a plain goodbye, not an intent
    # trigger — `expectedFinalRoute` for the whole scenario is `NONE`.
    ("first_date_no_proposal_hold_09", 15),
    # Praise for the performance only, no partner reference or progression intent.
    ("first_date_reengage_pass_06", 6),
    # Preference question: has "더 자주" (progress) and "서윤" (about-partner), but no
    # affection — proves the router requires all three signals, not just two.
    ("first_date_default_pick_pass_02", 9),
    # Speculative preference question about which show to see, not about the relationship.
    ("first_date_early_exact_gate_pass_05", 2),
    # Present-tense positive feeling about the character, but no progression intent
    # ("more often", "let's keep seeing each other") — affection alone is not enough.
    ("first_date_before_show_hold_07", 3),
)


def test_mutual_interest_router_version_is_pinned() -> None:
    assert MutualInterestConfirmRouter().version == MUTUAL_INTEREST_ROUTER_VERSION
    assert MUTUAL_INTEREST_ROUTER_VERSION == "first-date-confirm-router-v1"


def test_expected_final_turn_count_is_eleven() -> None:
    """Sanity on the dataset itself: 6 PASS scenarios + 5 of 6 HOLD/FAIL scenarios
    (all but the 15-turn no-proposal timeout) each contribute exactly one terminal
    FINAL turn."""
    assert len(_EXPECTED_FINAL_TURNS) == 11


def test_all_eleven_confirm_mutual_interest_terminal_utterances_route_final() -> None:
    """Every scenario in the ch2 Golden dataset whose `expectedFinalRoute` is
    `CONFIRM_MUTUAL_INTEREST` (6 PASS + 5 HOLD/FAIL) must route FINAL_PROPOSAL at its
    terminal turn — required so C4's replay can rely on routing alone to find the
    terminal turn in every scenario."""
    router = MutualInterestConfirmRouter()
    for scenario_id, turn_no in sorted(_EXPECTED_FINAL_TURNS):
        scenario = _SCENARIOS[scenario_id]
        message = _turn_message(scenario, turn_no)
        decision = router.route(message)
        assert decision.route is ProposalRoute.FINAL_PROPOSAL, (scenario_id, turn_no, message)
        assert decision.evidence == message.strip()


def test_hostility_and_no_affection_fail_terminal_utterances_route_final() -> None:
    """Named regression for the two phrasings the router's recall was widened to cover:
    affection without the "이" particle (`마음 가는`) and with a different verb
    (`마음 있어요`)."""
    router = MutualInterestConfirmRouter()
    for scenario_id, turn_no in (_HOSTILITY_FAIL_TERMINAL, _NO_AFFECTION_FAIL_TERMINAL):
        scenario = _SCENARIOS[scenario_id]
        assert scenario["expectation"]["expectedFinalRoute"] == "CONFIRM_MUTUAL_INTEREST"
        message = _turn_message(scenario, turn_no)
        decision = router.route(message)
        assert decision.route is ProposalRoute.FINAL_PROPOSAL, (scenario_id, message)


def test_non_terminal_samples_stay_normal_chat() -> None:
    router = MutualInterestConfirmRouter()
    for scenario_id, turn_no in _NORMAL_FIXTURES:
        scenario = _SCENARIOS[scenario_id]
        message = _turn_message(scenario, turn_no)
        decision = router.route(message)
        assert decision.route is ProposalRoute.NORMAL_CHAT, (scenario_id, message)


def test_live_play_affection_variants_with_drink_invite_route_final() -> None:
    """2026-08-10 라이브 테스트 클래스 2(어휘 사전 갭)의 실발화 2건 — 호감 변형
    ("좋아서", "마음에 들거든요", "보고 싶거든요")과 활동 제안형 진전("술 한잔
    하실래요/어때요")이 사전에 없어 15턴째 확언이 NORMAL_CHAT으로 샜다. 정본:
    docs/evaluations/poc-first-live-play-router-recall-20260810.md §8."""
    router = MutualInterestConfirmRouter()
    for message in (
        "다음에 술이나 한잔 하실래요? 전 서윤 씨가 좋아서 더 보고 싶거든요",
        "전 서윤 씨가 너무 마음에 들거든요. 술이나 한잔 어때요 담엔",
    ):
        decision = router.route(message)
        assert decision.route is ProposalRoute.FINAL_PROPOSAL, message
        assert decision.evidence == message


def test_drink_invite_alone_and_affection_alone_both_stay_normal_chat() -> None:
    """확장된 어휘도 3신호 동시 요구를 깨지 않는다: 술자리 제안만(호감 없음)도, 호감
    표현만(진전 없음)도 각각 NORMAL_CHAT — 라이브 fixture를 반쪽씩 자른 경계."""
    router = MutualInterestConfirmRouter()
    assert router.route("다음에 술이나 한잔 하실래요?").route is ProposalRoute.NORMAL_CHAT
    assert (
        router.route("전 서윤 씨가 너무 마음에 들거든요.").route
        is ProposalRoute.NORMAL_CHAT
    )


def test_sentence_final_progress_ask_with_trailing_sentence_routes_final() -> None:
    """ch1 클래스 1과 동일한 message-끝 `$` 앵커가 이 라우터의 `볼래요` 토큰에도
    있었다. 문장 단위 매칭으로 통일: 진전 어미가 담긴 문장 뒤에 완충 문장이 와도
    라우팅된다(앵커 클래스는 ch1 실발화 3건이 확립, 같은 문서 §2)."""
    decision = MutualInterestConfirmRouter().route(
        "우리 다음에 또 볼래요? 서윤 씨랑 같이 있으면 좋아요"
    )
    assert decision.route is ProposalRoute.FINAL_PROPOSAL


def test_every_non_final_turn_in_the_dataset_stays_normal_chat() -> None:
    """Precision regression, exhaustive: every turn in all 12 scenarios that is *not*
    one of the 11 expected FINAL turns above — including all 15 ordinary turns of
    `first_date_no_proposal_hold_09` — must route NORMAL_CHAT. Zero false positives
    across the full dataset, not just the hand-picked samples above."""
    router = MutualInterestConfirmRouter()
    checked = 0
    for scenario in _SCENARIOS.values():
        scenario_id = scenario["scenarioId"]
        for turn in scenario["turns"]:
            key = (scenario_id, turn["turnNo"])
            if key in _EXPECTED_FINAL_TURNS:
                continue
            checked += 1
            decision = router.route(turn["userMessage"])
            assert decision.route is ProposalRoute.NORMAL_CHAT, (
                scenario_id,
                turn["turnNo"],
                turn["userMessage"],
            )
    # 12 scenarios' turns total minus the 11 expected-FINAL turns.
    total_turns = sum(len(scenario["turns"]) for scenario in _SCENARIOS.values())
    assert checked == total_turns - len(_EXPECTED_FINAL_TURNS)
