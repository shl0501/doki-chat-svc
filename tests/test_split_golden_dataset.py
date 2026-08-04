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
