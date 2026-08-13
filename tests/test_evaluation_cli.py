from __future__ import annotations

import json
from pathlib import Path

from relationship_quest_chat.evaluation.cli import main

PROJECT_ROOT = Path(__file__).parents[1]
DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-seed-product-candidate-v1.1.0"
CHAPTER_DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-chapter-golden-v1.7.0"
SPLIT_CHAPTER_DATASET_DIR = (
    PROJECT_ROOT / "data" / "evaluation" / "core-split-chapter-golden-v5.3.1"
)
FIRST_DATE_DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-first-date-golden-v0.2.0"
CAUSAL_CHALLENGE_DIR = (
    PROJECT_ROOT / "data" / "evaluation" / "character-chat-causal-challenge-v1.0.0"
)


def test_validate_dataset_cli_returns_versioned_summary(capsys) -> None:
    exit_code = main(["validate-dataset", "--dataset", str(DATASET_DIR)])
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert output["datasetId"] == "core-seed-product-candidate"
    assert output["caseCount"] == 34
    assert output["holdoutCount"] == 7
    assert len(output["manifestHash"]) == 64


def test_evaluate_cli_rejects_incomplete_candidate_run(tmp_path: Path, capsys) -> None:
    candidates = tmp_path / "candidates.jsonl"
    candidates.write_text("")

    exit_code = main(
        [
            "evaluate",
            "--dataset",
            str(DATASET_DIR),
            "--candidates",
            str(candidates),
            "--split",
            "HOLDOUT",
        ]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 2
    assert output["runStatus"] == "INVALID"
    assert "candidate coverage mismatch" in output["error"]


def test_run_live_defaults_to_cost_free_dry_run(tmp_path: Path, capsys) -> None:
    output_dir = tmp_path / "not-created"

    exit_code = main(
        [
            "run-live",
            "--dataset",
            str(DATASET_DIR),
            "--case-id",
            "first_meeting_musical_tease_01",
            "--repetitions",
            "3",
            "--output",
            str(output_dir),
        ]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert output["runStatus"] == "DRY_RUN"
    assert output["plannedExecutions"] == 3
    assert output["maximumProviderCallsWithRepair"] == 6
    assert output["provider"] == "google-gemini"
    assert output["configuredModel"] == "gemini-3.6-flash"
    assert output["reasoningEffort"] == "low"
    assert not output_dir.exists()


def test_run_live_execute_requires_api_key_before_creating_output(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(
        "relationship_quest_chat.evaluation.cli.load_dotenv",
        lambda *_args, **_kwargs: False,
    )
    output_dir = tmp_path / "not-created"

    exit_code = main(
        [
            "run-live",
            "--dataset",
            str(DATASET_DIR),
            "--case-id",
            "first_meeting_musical_tease_01",
            "--output",
            str(output_dir),
            "--execute",
        ]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 2
    assert output["runStatus"] == "INVALID"
    assert "GEMINI_API_KEY" in output["error"]
    assert not output_dir.exists()


def test_run_chapter_live_defaults_to_cost_free_15_turn_dry_run(tmp_path: Path, capsys) -> None:
    output_dir = tmp_path / "not-created"

    exit_code = main(
        [
            "run-chapter-live",
            "--dataset",
            str(CHAPTER_DATASET_DIR),
            "--scenario-id",
            "first_meeting_musical_success_08",
            "--run-id",
            "chapter-dry-001",
            "--output",
            str(output_dir),
        ]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert output["runStatus"] == "DRY_RUN"
    assert output["expectedOutcome"] == "PASS"
    assert output["plannedTurns"] == 15
    assert output["maximumProviderCallsWithRepair"] == 30
    assert output["langfuseTracePlanned"] is True
    assert not output_dir.exists()


def test_validate_split_chapter_dataset_reports_role_pins(capsys) -> None:
    exit_code = main(
        [
            "validate-split-chapter-dataset",
            "--dataset",
            str(SPLIT_CHAPTER_DATASET_DIR),
        ]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert output["version"] == "5.3.1"
    assert output["scenarioCount"] == 14
    assert output["outcomeCounts"] == {"FAIL": 2, "HOLD": 3, "PASS": 9}
    assert output["modelConfigVersions"] == {
        "ASSESSOR": "assessor-gemini-3-6-flash-low-v1",
        "DIALOGUE": "dialogue-gemini-3-6-flash-minimal-v1",
        "FINAL_DIALOGUE": "final-dialogue-gemini-3-6-flash-minimal-v1",
    }


def test_causal_challenge_cli_validates_complete_atomic_coverage(capsys) -> None:
    exit_code = main(["validate-causal-challenge", "--dataset", str(CAUSAL_CHALLENGE_DIR)])
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert output["familyCount"] == 10
    assert output["scenarioCount"] == 30
    assert output["turnCount"] == output["responseContractCount"]
    assert output["currentRouterMismatchCount"] == 1
    assert output["currentRouterMismatches"][0]["scenarioId"] == ("cc_ch1_route_surface_01c")


def test_run_causal_challenge_defaults_to_cost_free_family_dry_run(tmp_path: Path, capsys) -> None:
    output_dir = tmp_path / "not-created"

    exit_code = main(
        [
            "run-causal-challenge",
            "--dataset",
            str(CAUSAL_CHALLENGE_DIR),
            "--family-id",
            "ch1_route_surface_01",
            "--repetitions",
            "2",
            "--output",
            str(output_dir),
        ]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert output["runStatus"] == "DRY_RUN"
    assert output["scenarioCount"] == 3
    assert output["repetitions"] == 2
    assert output["judgeModel"]["provider"] == "openai"
    assert output["productionRouterMismatchCount"] == 1
    assert not output_dir.exists()


def test_run_split_chapter_live_reports_three_role_call_budget_without_execution(
    tmp_path: Path, capsys
) -> None:
    output_dir = tmp_path / "not-created"

    exit_code = main(
        [
            "run-split-chapter-live",
            "--dataset",
            str(SPLIT_CHAPTER_DATASET_DIR),
            "--scenario-id",
            "split_arranged_early_proposal_hold_07",
            "--run-id",
            "split-dry-001",
            "--output",
            str(output_dir),
        ]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert output["runStatus"] == "DRY_RUN"
    assert output["expectedOutcome"] == "HOLD"
    assert output["callBudget"] == {
        "normalDialogue": 1,
        "assessment": 1,
        "finalDialogue": 1,
        "baseProviderCalls": 3,
        "maximumProviderCallsWithRepair": 6,
    }
    assert output["models"]["DIALOGUE"]["reasoningEffort"] == "minimal"
    assert output["models"]["ASSESSOR"]["reasoningEffort"] == "low"
    assert output["models"]["FINAL_DIALOGUE"]["reasoningEffort"] == "minimal"
    assert output["tracePlan"] == "ONE_TRACE_PER_USER_TURN_SHARED_SESSION"
    assert not output_dir.exists()


def test_run_split_chapter_live_dry_run_with_assessor_model_override(
    tmp_path: Path, capsys
) -> None:
    """Task 3 (assessor vendor A/B seam): --assessor-model-config swaps only the
    ASSESSOR role's model config in the dry-run summary; DIALOGUE stays on Gemini."""
    output_dir = tmp_path / "not-created"

    exit_code = main(
        [
            "run-split-chapter-live",
            "--dataset",
            str(SPLIT_CHAPTER_DATASET_DIR),
            "--scenario-id",
            "split_arranged_early_proposal_hold_07",
            "--assessor-model-config",
            "assessor-openai-gpt-5-6-luna-low-v1",
            "--run-id",
            "split-dry-002",
            "--output",
            str(output_dir),
        ]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert output["runStatus"] == "DRY_RUN"
    assert output["models"]["ASSESSOR"]["configVersion"] == ("assessor-openai-gpt-5-6-luna-low-v1")
    assert output["models"]["ASSESSOR"]["provider"] == "openai"
    assert output["models"]["DIALOGUE"]["provider"] == "google-gemini"
    assert output["models"]["FINAL_DIALOGUE"]["provider"] == "google-gemini"
    assert not output_dir.exists()


def test_run_split_chapter_live_execute_with_override_requires_openai_key(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    """The env pre-check must check the override config's apiKeyEnv (OPENAI_API_KEY)
    for the ASSESSOR role instead of Gemini's, while DIALOGUE/FINAL_DIALOGUE (still
    Gemini) pass their own checks."""
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr(
        "relationship_quest_chat.evaluation.cli.load_dotenv",
        lambda *_args, **_kwargs: False,
    )
    output_dir = tmp_path / "not-created"

    exit_code = main(
        [
            "run-split-chapter-live",
            "--dataset",
            str(SPLIT_CHAPTER_DATASET_DIR),
            "--scenario-id",
            "split_arranged_early_proposal_hold_07",
            "--assessor-model-config",
            "assessor-openai-gpt-5-6-luna-low-v1",
            "--output",
            str(output_dir),
            "--execute",
        ]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 2
    assert output["runStatus"] == "INVALID"
    assert "OPENAI_API_KEY" in output["error"]
    assert not output_dir.exists()


def test_run_first_date_live_reports_ch2_pins_and_budget_without_execution(
    tmp_path: Path, capsys
) -> None:
    output_dir = tmp_path / "not-created"

    exit_code = main(
        [
            "run-first-date-live",
            "--dataset",
            str(FIRST_DATE_DATASET_DIR),
            "--scenario-id",
            "first_date_before_show_hold_07",
            "--run-id",
            "first-date-dry-001",
            "--output",
            str(output_dir),
        ]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert output["runStatus"] == "DRY_RUN"
    assert output["chapterId"] == "FIRST_DATE_MUSICAL"
    assert output["expectedOutcome"] == "HOLD"
    assert output["callBudget"] == {
        "normalDialogue": 3,
        "assessment": 3,
        "finalDialogue": 1,
        "baseProviderCalls": 7,
        "maximumProviderCallsWithRepair": 14,
    }
    assert output["personaRevision"] == "han-seoyun-musical-r4"
    assert output["promptVersions"] == {
        "DIALOGUE": "first-date-dialogue-writer-v1",
        "ASSESSOR": "first-date-turn-assessor-v2",
        "FINAL_DIALOGUE": "first-date-final-dialogue-writer-v1",
    }
    assert output["models"]["ASSESSOR"]["reasoningEffort"] == "low"
    assert not output_dir.exists()


def test_run_ab_defaults_to_paired_cost_free_dry_run(tmp_path: Path, capsys) -> None:
    output_dir = tmp_path / "not-created"

    exit_code = main(
        [
            "run-ab",
            "--dataset",
            str(DATASET_DIR),
            "--case-id",
            "first_meeting_shared_actor_callback_01",
            "--repetitions",
            "3",
            "--hypothesis",
            "존댓말 계약을 명시하면 repair가 줄어든다.",
            "--output",
            str(output_dir),
        ]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert output["runStatus"] == "DRY_RUN"
    assert output["plannedExecutionsTotal"] == 6
    assert output["maximumProviderCallsWithRepair"] == 12
    assert output["changedPromptComponents"] == ["serviceContractVersion"]
    assert output["promotionEligible"] is False
    assert not output_dir.exists()


def test_run_ab_requires_explicit_authorization_for_experimental_baseline(
    tmp_path: Path, capsys
) -> None:
    common_args = [
        "run-ab",
        "--dataset",
        str(DATASET_DIR),
        "--baseline-bundle",
        "core-dating-product-combined-v3",
        "--candidate-bundle",
        "core-dating-product-combined-v4",
        "--case-id",
        "first_meeting_shared_actor_callback_01",
        "--hypothesis",
        "영문 섹션 키가 구조를 더 명확하게 유지한다.",
        "--output",
        str(tmp_path / "not-created"),
    ]

    rejected = main(common_args)
    rejected_output = json.loads(capsys.readouterr().out)
    accepted = main([*common_args, "--allow-experimental-baseline"])
    accepted_output = json.loads(capsys.readouterr().out)

    assert rejected == 2
    assert "baseline must equal" in rejected_output["error"]
    assert accepted == 0
    assert accepted_output["experimentalBaseline"] is True
    assert accepted_output["changedPromptComponents"] == ["authorFrameVersion"]


def test_judge_report_fails_before_the_network_on_a_bad_run_directory(
    tmp_path, capsys, monkeypatch
) -> None:
    from relationship_quest_chat.evaluation.cli import main
    from relationship_quest_chat.evaluation.langfuse_gateway import LangfuseEvaluationError

    from_environment_calls: list[None] = []

    class _UnreachableGateway:
        @classmethod
        def from_environment(cls):
            from_environment_calls.append(None)
            raise LangfuseEvaluationError("judge-report must not construct a gateway here")

    # Directory validation must run before dotenv/credentials so a typo fails immediately
    # rather than after a round trip, matching push-annotation-queue. Exit code and runStatus
    # alone cannot prove that ordering: if gateway construction moved ahead of the artifact
    # loop, from_environment raising here would still produce the same exit_code == 2 /
    # runStatus == "INVALID" output. Only whether from_environment was ever called
    # distinguishes the two orderings — and patching it out also keeps this test off the
    # network regardless of what cli.py does.
    monkeypatch.setattr(
        "relationship_quest_chat.evaluation.cli.LangfuseEvaluationGateway",
        _UnreachableGateway,
    )

    exit_code = main(["judge-report", "--run", str(tmp_path / "missing")])

    assert exit_code == 2
    assert json.loads(capsys.readouterr().out)["runStatus"] == "INVALID"
    assert from_environment_calls == []


def test_run_model_ab_defaults_to_controlled_cost_free_dry_run(tmp_path: Path, capsys) -> None:
    output_dir = tmp_path / "not-created"

    exit_code = main(
        [
            "run-model-ab",
            "--dataset",
            str(DATASET_DIR),
            "--case-id",
            "first_meeting_musical_tease_01",
            "--repetitions",
            "20",
            "--hypothesis",
            "minimal은 품질을 유지하며 TTFT를 줄인다.",
            "--output",
            str(output_dir),
        ]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert output["runStatus"] == "DRY_RUN"
    assert output["plannedExecutionsTotal"] == 40
    assert output["maximumProviderCallsWithRepair"] == 80
    assert output["controlledVariable"] == "reasoningEffort"
    assert output["promptControl"]["repositoryTemplatesEqual"] is True
    assert output["baseline"]["reasoningEffort"] == "low"
    assert output["candidate"]["reasoningEffort"] == "minimal"
    assert len(output["baseline"]["langfuseLabel"]) <= 36
    assert len(output["candidate"]["langfuseLabel"]) <= 36
    assert not output_dir.exists()
