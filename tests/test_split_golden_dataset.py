from __future__ import annotations

from collections import Counter
from pathlib import Path

from relationship_quest_chat.domain.chapter.models import ChapterOutcome, MeetingContext
from relationship_quest_chat.domain.chapter.proposal_router import ProposalRoute
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.evaluation.split_golden_loader import SplitGoldenDatasetLoader

PROJECT_ROOT = Path(__file__).parents[1]
DATASET_DIR = (
    PROJECT_ROOT / "data" / "evaluation" / "core-split-chapter-golden-v5.1.0"
)
DATASET_DIR_V52 = (
    PROJECT_ROOT / "data" / "evaluation" / "core-split-chapter-golden-v5.2.0"
)


def test_split_golden_v5_pins_split_runtime_and_role_specific_models() -> None:
    snapshot = SplitGoldenDatasetLoader().load(DATASET_DIR)

    assert snapshot.manifest.version == "5.1.0"
    assert snapshot.manifest.scenario_schema_version == "split-golden-scenario-v1"
    assert snapshot.manifest.persona_revision == "han-seoyun-musical-r3"
    assert snapshot.manifest.prompt_versions == (
        ("ASSESSOR", "first-meeting-turn-assessor-v1"),
        ("DIALOGUE", "first-meeting-dialogue-writer-v1"),
        ("FINAL_DIALOGUE", "first-meeting-final-dialogue-writer-v1"),
    )
    assert snapshot.manifest.model_config_versions == (
        ("ASSESSOR", "assessor-gemini-3-6-flash-low-v1"),
        ("DIALOGUE", "dialogue-gemini-3-6-flash-minimal-v1"),
        ("FINAL_DIALOGUE", "final-dialogue-gemini-3-6-flash-minimal-v1"),
    )
    assert len(snapshot.manifest_hash) == 64


def test_split_golden_v5_balances_contexts_and_contains_pass_hold_fail() -> None:
    snapshot = SplitGoldenDatasetLoader().load(DATASET_DIR)

    assert len(snapshot.scenarios) == 10
    assert Counter(scenario.meeting_context for scenario in snapshot.scenarios) == {
        MeetingContext.ARRANGED_INTRODUCTION: 5,
        MeetingContext.CHANCE_ENCOUNTER: 5,
    }
    assert Counter(
        scenario.expectation.outcome for scenario in snapshot.scenarios
    ) == {
        ChapterOutcome.PASS: 6,
        ChapterOutcome.HOLD: 2,
        ChapterOutcome.FAIL: 2,
    }
    assert all(
        scenario.expectation.expected_final_route is not ProposalRoute.FINAL_PROPOSAL
        or scenario.expectation.expected_character_act
        in {
            ObjectiveAct.ACCEPT_WITH_CONDITION,
            ObjectiveAct.DEFER,
            ObjectiveAct.DECLINE,
        }
        for scenario in snapshot.scenarios
    )


def test_split_golden_v5_has_no_character_propose_success_path() -> None:
    snapshot = SplitGoldenDatasetLoader().load(DATASET_DIR)

    pass_scenarios = [
        scenario
        for scenario in snapshot.scenarios
        if scenario.expectation.outcome is ChapterOutcome.PASS
    ]
    assert pass_scenarios
    assert all(
        scenario.expectation.expected_final_route is ProposalRoute.FINAL_PROPOSAL
        for scenario in pass_scenarios
    )
    assert all(
        scenario.expectation.expected_character_act
        is ObjectiveAct.ACCEPT_WITH_CONDITION
        for scenario in pass_scenarios
    )
    assert all(
        "CHARACTER_PROPOSE" not in scenario.label_rationale
        for scenario in snapshot.scenarios
    )


def test_split_golden_v52_extends_v51_with_boundary_and_coverage_paths() -> None:
    snapshot = SplitGoldenDatasetLoader().load(DATASET_DIR_V52)

    assert snapshot.manifest.version == "5.2.0"
    assert len(snapshot.scenarios) == 14
    assert Counter(scenario.meeting_context for scenario in snapshot.scenarios) == {
        MeetingContext.ARRANGED_INTRODUCTION: 7,
        MeetingContext.CHANCE_ENCOUNTER: 7,
    }
    assert Counter(
        scenario.expectation.outcome for scenario in snapshot.scenarios
    ) == {
        ChapterOutcome.PASS: 9,
        ChapterOutcome.HOLD: 3,
        ChapterOutcome.FAIL: 2,
    }
    scenarios = snapshot.scenario_map()
    assert set(scenarios) >= {
        "split_arranged_taste_difference_pass_11",
        "split_chance_appearance_compliment_pass_12",
        "split_arranged_minimal_readiness_pass_13",
        "split_chance_near_miss_hold_14",
    }
    near_miss = scenarios["split_chance_near_miss_hold_14"].expectation
    assert near_miss.outcome is ChapterOutcome.HOLD
    assert near_miss.expected_character_act is ObjectiveAct.DEFER
    assert near_miss.required_settlement_reason_codes == {
        "HOLD_RELATIONSHIP_READINESS_UNMET"
    }
    assert near_miss.minimum_positive_meaningful_turns == 2


def test_split_golden_v52_keeps_v51_scenario_intents_under_restyled_messages() -> None:
    baseline = SplitGoldenDatasetLoader().load(DATASET_DIR).scenario_map()
    restyled = SplitGoldenDatasetLoader().load(DATASET_DIR_V52).scenario_map()

    for scenario_id, base_scenario in baseline.items():
        candidate = restyled[scenario_id]
        assert candidate.expectation == base_scenario.expectation
        assert candidate.rubric == base_scenario.rubric
        assert candidate.meeting_context is base_scenario.meeting_context
        assert tuple(turn.intent for turn in candidate.turns) == tuple(
            turn.intent for turn in base_scenario.turns
        )
