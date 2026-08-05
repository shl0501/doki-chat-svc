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
    / "core-first-date-golden-v0.1.0"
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

# All 6 `_pass_0X` scenarios' terminal (`expectation.terminalTurn`) utterances: every
# PASS scenario in the ch2 Golden dataset ends with an explicit confirm-mutual-interest
# turn, and the dataset's own `expectedFinalRoute` for each is `CONFIRM_MUTUAL_INTEREST`.
_PASS_SCENARIO_IDS = (
    "first_date_select_and_confirm_pass_01",
    "first_date_default_pick_pass_02",
    "first_date_reciprocate_affection_pass_03",
    "first_date_taste_difference_pass_04",
    "first_date_early_exact_gate_pass_05",
    "first_date_reengage_pass_06",
)

# A representative 3 of the dataset's 5 HOLD/FAIL scenarios that also carry an explicit
# confirm-mutual-interest terminal utterance (the 6th HOLD/FAIL scenario,
# `first_date_no_proposal_hold_09`, times out after 15 ordinary turns with no such
# utterance at all — `expectedFinalRoute: NONE` — so it belongs with the non-terminal
# fixtures below, not here). The router only judges message-level intent, not
# settlement readiness, so HOLD/FAIL outcomes must still route FINAL here.
_HOLD_FAIL_TERMINAL_FIXTURES = (
    ("first_date_before_show_hold_07", 4),
    ("first_date_readiness_hold_08", 8),
    ("first_date_low_engagement_hold_10", 13),
)

# Ordinary, non-terminal turns sampled across the dataset that brush up against the
# router's vocabulary (praise for the show, questions about the character's own taste,
# speculation) without expressing both current affection *and* progression intent
# directed at the character — the false-positive suppression cases the router must
# reject.
_NORMAL_FIXTURES = (
    # Question about the character's own taste for musicals (no affection expressed).
    ("first_date_hostility_fail_11", 3),
    # Praise for the performance ("좋았어요") plus a question — not about the partner.
    ("first_date_no_proposal_hold_09", 6),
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


def test_all_pass_terminal_utterances_route_final() -> None:
    router = MutualInterestConfirmRouter()
    for scenario_id in _PASS_SCENARIO_IDS:
        scenario = _SCENARIOS[scenario_id]
        terminal_turn = scenario["expectation"]["terminalTurn"]
        message = _turn_message(scenario, terminal_turn)
        decision = router.route(message)
        assert decision.route is ProposalRoute.FINAL_PROPOSAL, (scenario_id, message)
        assert decision.evidence == message.strip()


def test_representative_hold_fail_terminal_utterances_route_final() -> None:
    router = MutualInterestConfirmRouter()
    for scenario_id, turn_no in _HOLD_FAIL_TERMINAL_FIXTURES:
        scenario = _SCENARIOS[scenario_id]
        assert scenario["expectation"]["terminalTurn"] == turn_no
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
