from __future__ import annotations

import json
from pathlib import Path

import pytest

from relationship_quest_chat.evaluation import cli
from relationship_quest_chat.evaluation.cli import main
from relationship_quest_chat.evaluation.cross_chapter_live import (
    CrossChapterLiveEvaluationRunner,
)
from relationship_quest_chat.evaluation.langfuse_gateway import LangfuseEvaluationGateway
from relationship_quest_chat.evaluation.r5_langfuse_gateway import (
    R5JourneyDatasetGateway,
    build_journey_dataset_mirror,
    build_journey_task_output,
)
from tests.test_cross_chapter_live import DeterministicAttemptRuntimeFactory
from tests.test_langfuse_split_prompt_gateway import FakeLangfusePromptClient
from tests.test_r5_langfuse_gateway import FakeLangfuseJourneyClient

PROJECT_ROOT = Path(__file__).parents[1]
JOURNEY_DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-cross-chapter-journey-v1"
ARMS_DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "persona-r5-cross-chapter-candidate-v1"
CONTINUOUS_JOURNEY_ID = "r5_cross_chapter_continuous_acceptance_01"

PLAN_ARGV = [
    "plan-r5-langfuse-evaluation",
    "--journey-dataset",
    str(JOURNEY_DATASET_DIR),
    "--arms",
    str(ARMS_DATASET_DIR),
]


@pytest.fixture
def forbid_external_calls(monkeypatch: pytest.MonkeyPatch, external_call_sentinel):
    """Fail loudly if a command reaches dotenv, Langfuse, or a provider client."""

    monkeypatch.setattr(cli, "load_dotenv", external_call_sentinel.forbidden("dotenv.load"))
    monkeypatch.setattr(
        cli,
        "_r5_langfuse_gateway",
        external_call_sentinel.forbidden("langfuse.gateway"),
    )
    monkeypatch.setattr(
        LangfuseEvaluationGateway,
        "from_environment",
        external_call_sentinel.forbidden("langfuse.from_environment"),
    )
    # cli.py imported this name at module load, so the factory module alone is not enough.
    monkeypatch.setattr(
        cli, "build_author_client", external_call_sentinel.forbidden("provider.build_author_client")
    )
    monkeypatch.setattr(
        "relationship_quest_chat.adapters.llm.factory.build_author_client",
        external_call_sentinel.forbidden("provider.build_author_client"),
    )
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-test")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-test")
    monkeypatch.setenv("LANGFUSE_BASE_URL", "https://example.invalid")
    monkeypatch.setenv("GOOGLE_API_KEY", "test-key")
    return external_call_sentinel


def test_plan_r5_langfuse_evaluation_reports_exact_suite_arm_and_binding_counts(
    capsys, forbid_external_calls
) -> None:
    exit_code = main(PLAN_ARGV)
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert output["runStatus"] == "DRY_RUN"
    assert output["readinessStatus"] == "READY_LOCAL"
    assert output["executionAuthorized"] is False
    assert output["remoteAccessAttempted"] is False
    assert output["journeyCount"] == 14
    assert len(output["journeyIds"]) == 14
    assert output["armCount"] == 2
    assert output["promptBindingCount"] == 18
    assert output["newPromptDefinitionCount"] == 12
    assert len(output["plannedPromptNames"]) == 12
    assert len(set(output["plannedPromptNames"])) == 12
    assert forbid_external_calls.calls == []


def test_plan_r5_langfuse_evaluation_reports_the_exact_two_arm_call_budget(
    capsys, forbid_external_calls
) -> None:
    main(PLAN_ARGV)
    output = json.loads(capsys.readouterr().out)

    assert output["callBudgetByRole"] == {
        "dialogue": 608,
        "assessor": 608,
        "finalDialogue": 56,
    }
    assert output["totalCallBudget"] == 1272
    assert output["maximumProviderCallsWithRepair"] == 2544


def test_plan_r5_langfuse_evaluation_pins_names_hashes_and_remote_null_state(
    capsys, forbid_external_calls
) -> None:
    main(PLAN_ARGV)
    output = json.loads(capsys.readouterr().out)

    assert output["candidateId"] == "han-seoyun-persona-r5-carryover-v1"
    assert output["journeyDataset"]["manifestHash"] == (
        "d22b8a55e07a0e106dff5a1279862f022d57b3af45cd9d6f226214b448e42330"
    )
    assert len(output["arms"]["candidate"]["manifestHash"]) == 64
    assert output["arms"]["baseline"]["personaRevision"] == "han-seoyun-musical-r4"
    assert output["arms"]["candidate"]["personaRevision"] == "han-seoyun-musical-r5"
    assert output["plannedDatasetName"] == "core-cross-chapter-journey-v1-dev"
    assert output["plannedExperimentName"]
    assert set(output["plannedRunNames"]) == {"baseline", "candidate"}
    assert output["remotePromptVersions"] is None
    assert output["remoteDatasetRunId"] is None
    assert output["remoteDatasetRunUrl"] is None
    assert output["remoteLinkVerified"] is False
    assert output["nextGate"] == "APPROVE_REMOTE_SYNC"


def test_plan_r5_langfuse_evaluation_shows_the_output_path_without_creating_it(
    tmp_path: Path, capsys, forbid_external_calls
) -> None:
    output_dir = tmp_path / "not-created"

    main([*PLAN_ARGV, "--output", str(output_dir)])
    output = json.loads(capsys.readouterr().out)

    assert output["artifactOutput"] == str(output_dir)
    assert not output_dir.exists()
    assert list(tmp_path.iterdir()) == []


def test_dry_run_sentinel_covers_the_provider_factory_that_cli_actually_calls(
    forbid_external_calls,
) -> None:
    """The no-provider guard is only real if it patches cli's own module binding.

    cli.py does `from ...factory import build_author_client` at import time, so patching
    the factory module alone leaves cli.build_author_client pointing at the real builder
    and every "zero provider calls" assertion below becomes vacuous.
    """

    with pytest.raises(AssertionError, match="external call forbidden"):
        cli.build_author_client()


def test_plan_r5_langfuse_evaluation_has_no_execute_flag(capsys) -> None:
    with pytest.raises(SystemExit) as error:
        main([*PLAN_ARGV, "--execute"])

    assert error.value.code == 2
    assert "unrecognized arguments: --execute" in capsys.readouterr().err


def test_plan_r5_langfuse_evaluation_rejects_a_production_label_without_a_client(
    capsys, forbid_external_calls
) -> None:
    exit_code = main([*PLAN_ARGV, "--candidate-label", "production"])
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 2
    assert output["runStatus"] == "INVALID"
    assert "non-production" in output["error"]
    assert forbid_external_calls.calls == []


def test_plan_r5_langfuse_evaluation_rejects_a_blank_label_without_a_client(
    capsys, forbid_external_calls
) -> None:
    exit_code = main([*PLAN_ARGV, "--baseline-label", "   "])
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 2
    assert output["runStatus"] == "INVALID"
    assert forbid_external_calls.calls == []


def test_r5_prompt_sync_without_execute_lists_twelve_definitions_and_calls_nothing(
    capsys, forbid_external_calls
) -> None:
    exit_code = main(["sync-r5-langfuse-prompts"])
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert output["runStatus"] == "DRY_RUN"
    assert output["executionAuthorized"] is False
    assert output["newPromptDefinitionCount"] == 12
    assert len(output["prompts"]) == 12
    assert {prompt["label"] for prompt in output["prompts"]} == {
        "persona-r5-evaluation-baseline",
        "persona-r5-evaluation-candidate",
    }
    assert forbid_external_calls.calls == []


def test_r5_prompt_sync_rejects_a_production_label_before_building_a_client(
    capsys, forbid_external_calls
) -> None:
    exit_code = main(
        ["sync-r5-langfuse-prompts", "--candidate-label", "production", "--execute"]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 2
    assert "non-production" in output["error"]
    assert forbid_external_calls.calls == []


def test_r5_prompt_sync_execute_creates_twelve_prompts_with_an_injected_client(
    monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    client = FakeLangfusePromptClient()
    monkeypatch.setattr(
        cli,
        "_r5_langfuse_gateway",
        lambda project_root: LangfuseEvaluationGateway(client),
    )

    exit_code = main(["sync-r5-langfuse-prompts", "--execute"])
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert output["runStatus"] == "COMPLETED"
    assert len(client.create_calls) == 12
    assert {result["syncStatus"] for result in output["prompts"]} == {"CREATED"}


def test_r5_journey_dataset_sync_without_execute_reports_the_mirror_only(
    capsys, forbid_external_calls
) -> None:
    exit_code = main(
        [
            "sync-r5-journey-dataset",
            "--journey-dataset",
            str(JOURNEY_DATASET_DIR),
        ]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert output["runStatus"] == "DRY_RUN"
    assert output["datasetName"] == "core-cross-chapter-journey-v1-dev"
    assert output["itemCount"] == 14
    assert forbid_external_calls.calls == []


def test_r5_journey_dataset_sync_execute_is_created_then_unchanged(
    monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    client = FakeLangfuseJourneyClient()
    monkeypatch.setattr(
        cli,
        "_r5_langfuse_gateway",
        lambda project_root: LangfuseEvaluationGateway(client),
    )
    argv = [
        "sync-r5-journey-dataset",
        "--journey-dataset",
        str(JOURNEY_DATASET_DIR),
        "--execute",
    ]

    assert main(argv) == 0
    created = json.loads(capsys.readouterr().out)
    assert main(argv) == 0
    unchanged = json.loads(capsys.readouterr().out)

    assert created["syncStatus"] == "CREATED"
    assert unchanged["syncStatus"] == "UNCHANGED"
    assert created["itemCount"] == unchanged["itemCount"] == 14


def test_run_r5_journey_experiment_without_execute_reports_the_arm_plan(
    tmp_path: Path, capsys, forbid_external_calls
) -> None:
    output_dir = tmp_path / "not-created"

    exit_code = main(
        [
            "run-r5-journey-experiment",
            "--journey-dataset",
            str(JOURNEY_DATASET_DIR),
            "--arms",
            str(ARMS_DATASET_DIR),
            "--arm",
            "candidate",
            "--output",
            str(output_dir),
        ]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert output["runStatus"] == "DRY_RUN"
    assert output["executionAuthorized"] is False
    assert output["experimentArm"] == "candidate"
    assert output["traceName"] == "evaluate-cross-chapter-journey"
    assert output["environment"] == "evaluation"
    assert output["maxConcurrency"] == 1
    assert output["remoteDatasetRunId"] is None
    assert not output_dir.exists()
    assert forbid_external_calls.calls == []


def test_run_r5_journey_experiment_rejects_a_production_existing_label_without_a_client(
    capsys, forbid_external_calls
) -> None:
    exit_code = main(
        [
            "run-r5-journey-experiment",
            "--journey-dataset",
            str(JOURNEY_DATASET_DIR),
            "--arms",
            str(ARMS_DATASET_DIR),
            "--arm",
            "baseline",
            "--baseline-existing-label",
            "production",
            "--execute",
        ]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 2
    assert "non-production" in output["error"]
    assert forbid_external_calls.calls == []


def test_run_r5_journey_experiment_dry_run_budget_is_scoped_to_the_selection(
    capsys, forbid_external_calls
) -> None:
    main(
        [
            "run-r5-journey-experiment",
            "--journey-dataset",
            str(JOURNEY_DATASET_DIR),
            "--arms",
            str(ARMS_DATASET_DIR),
            "--arm",
            "candidate",
            "--journey-id",
            CONTINUOUS_JOURNEY_ID,
        ]
    )
    output = json.loads(capsys.readouterr().out)

    assert output["journeyCount"] == 1
    assert output["callBudgetByRole"] == {
        "dialogue": 35,
        "assessor": 35,
        "finalDialogue": 4,
    }
    assert output["totalCallBudget"] == 74
    assert output["maximumProviderCallsWithRepair"] == 148


def test_run_r5_journey_experiment_execute_never_syncs_prompts_or_datasets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    client = FakeLangfuseJourneyClient()
    gateway = LangfuseEvaluationGateway(client)
    snapshot = cli.load_cross_chapter_journey(JOURNEY_DATASET_DIR)
    R5JourneyDatasetGateway(client).sync(build_journey_dataset_mirror(snapshot))
    created_datasets_before = len(client.created_datasets)
    task_outputs: list[dict[str, object]] = []
    record_experiment = client.run_experiment

    def fake_run_experiment(**kwargs):
        # Execute exactly one journey through the task so the CLI wiring is proven
        # without re-running the deterministic 14-journey matrix owned by
        # tests/test_cross_chapter_live.py.
        item = next(
            value
            for value in kwargs["data"]
            if value.metadata["journeyId"] == CONTINUOUS_JOURNEY_ID
        )
        task_outputs.append(kwargs["task"](item=item))
        return record_experiment(**kwargs)

    monkeypatch.setattr(client, "run_experiment", fake_run_experiment)
    monkeypatch.setattr(cli, "_r5_langfuse_gateway", lambda project_root: gateway)
    monkeypatch.setattr(
        cli,
        "_r5_attempt_runtime_factory",
        lambda **_kwargs: DeterministicAttemptRuntimeFactory(),
    )

    exit_code = main(
        [
            "run-r5-journey-experiment",
            "--journey-dataset",
            str(JOURNEY_DATASET_DIR),
            "--arms",
            str(ARMS_DATASET_DIR),
            "--arm",
            "candidate",
            "--journey-id",
            CONTINUOUS_JOURNEY_ID,
            "--output",
            str(tmp_path / "runs"),
            "--execute",
        ]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert output["runStatus"] == "COMPLETED"
    assert output["experimentArm"] == "candidate"
    assert len(client.created_datasets) == created_datasets_before
    assert task_outputs[0]["journeyId"] == CONTINUOUS_JOURNEY_ID
    assert task_outputs[0]["completed"] is True
    assert task_outputs[0]["finalStage"] == "DATING"
    assert task_outputs[0]["armPinParity"] is True


CH1_DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-split-chapter-golden-v5.3.1"
CH2_DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-first-date-golden-v0.2.0"
CH3_DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-some-date-golden-v0.2.0"

CHAPTER_COMMANDS = {
    "FIRST_MEETING_CAFE": (
        "run-split-chapter-live",
        CH1_DATASET_DIR,
        "split_arranged_early_proposal_hold_07",
        {
            "DIALOGUE": "first-meeting-dialogue-writer-r5-v1",
            "ASSESSOR": "first-meeting-turn-assessor-r5-v1",
            "FINAL_DIALOGUE": "first-meeting-final-dialogue-writer-r5-v1",
        },
    ),
    "FIRST_DATE_MUSICAL": (
        "run-first-date-live",
        CH2_DATASET_DIR,
        "first_date_select_and_confirm_pass_01",
        {
            "DIALOGUE": "first-date-dialogue-writer-r5-v1",
            "ASSESSOR": "first-date-turn-assessor-r5-v1",
            "FINAL_DIALOGUE": "first-date-final-dialogue-writer-r5-v1",
        },
    ),
    "SOME_DATE_YAJANG": (
        "run-some-date-live",
        CH3_DATASET_DIR,
        "yajang_mutual_vulnerability_pass_01",
        {
            "DIALOGUE": "some-date-dialogue-writer-r5-v1",
            "ASSESSOR": "some-date-turn-assessor-r5-v1",
            "FINAL_DIALOGUE": "some-date-final-dialogue-writer-r5-v1",
        },
    ),
}


@pytest.mark.parametrize("chapter_id", sorted(CHAPTER_COMMANDS))
def test_chapter_live_defaults_to_the_r4_baseline_arm(
    chapter_id: str, capsys, forbid_external_calls
) -> None:
    command, dataset, scenario_id, _ = CHAPTER_COMMANDS[chapter_id]

    exit_code = main(
        [command, "--dataset", str(dataset), "--scenario-id", scenario_id]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert output["runStatus"] == "DRY_RUN"
    assert output["experimentArm"] == "baseline"
    assert output["personaRevision"] == "han-seoyun-musical-r4"
    assert output["transcriptPolicyVersion"] == "legacy-relationship-canon-v1"
    assert forbid_external_calls.calls == []


@pytest.mark.parametrize("chapter_id", sorted(CHAPTER_COMMANDS))
def test_chapter_live_candidate_arm_pins_r5_persona_and_pins_memory_off(
    chapter_id: str, capsys, forbid_external_calls
) -> None:
    command, dataset, scenario_id, r5_prompt_versions = CHAPTER_COMMANDS[chapter_id]

    exit_code = main(
        [
            command,
            "--dataset",
            str(dataset),
            "--scenario-id",
            scenario_id,
            "--arm",
            "candidate",
        ]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert output["experimentArm"] == "candidate"
    assert output["personaRevision"] == "han-seoyun-musical-r5"
    assert output["transcriptPolicyVersion"] == "no-carryover-evaluation-v1"
    assert output["priorChapterTranscriptCount"] == 0
    assert output["promptVersions"] == r5_prompt_versions
    assert output["relationshipProfileRevision"].startswith("han-seoyun-")
    assert output["promptLabel"] == "persona-r5-evaluation-candidate"
    assert forbid_external_calls.calls == []


def test_run_some_date_live_reports_the_ch3_call_budget(
    capsys, forbid_external_calls
) -> None:
    exit_code = main(
        [
            "run-some-date-live",
            "--dataset",
            str(CH3_DATASET_DIR),
            "--scenario-id",
            "yajang_mutual_vulnerability_pass_01",
        ]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert output["chapterId"] == "SOME_DATE_YAJANG"
    assert output["callBudget"]["normalDialogue"] > 0
    assert output["callBudget"]["finalDialogue"] == 1
    assert forbid_external_calls.calls == []


@pytest.mark.parametrize("chapter_id", sorted(CHAPTER_COMMANDS))
def test_chapter_live_candidate_execute_uses_the_r5_gateway_not_the_r4_one(
    chapter_id: str, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    """A candidate run must never silently fall back to the r4 managed prompts."""

    command, dataset, scenario_id, _ = CHAPTER_COMMANDS[chapter_id]
    for gateway in (
        "LangfuseSplitPromptGateway",
        "LangfuseFirstDatePromptGateway",
        "LangfuseSomeDatePromptGateway",
    ):
        monkeypatch.setattr(
            getattr(cli, gateway),
            "from_environment",
            classmethod(lambda cls: pytest.fail("candidate arm resolved r4 prompts")),
        )
    monkeypatch.setattr(cli, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")

    def only_r5(project_root):
        raise ValueError("REACHED_R5_GATEWAY")

    monkeypatch.setattr(cli, "_r5_langfuse_gateway", only_r5)

    exit_code = main(
        [
            command,
            "--dataset",
            str(dataset),
            "--scenario-id",
            scenario_id,
            "--arm",
            "candidate",
            "--execute",
        ]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 2
    assert output["error"] == "REACHED_R5_GATEWAY"


def test_chapter_live_candidate_arm_rejects_a_production_label_before_a_client(
    capsys, forbid_external_calls
) -> None:
    exit_code = main(
        [
            "run-first-date-live",
            "--dataset",
            str(CH2_DATASET_DIR),
            "--scenario-id",
            "first_date_select_and_confirm_pass_01",
            "--arm",
            "candidate",
            "--prompt-label",
            "production",
            "--execute",
        ]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 2
    assert "non-production" in output["error"]
    assert forbid_external_calls.calls == []


@pytest.mark.parametrize("chapter_id", sorted(CHAPTER_COMMANDS))
def test_chapter_live_baseline_arm_default_prompt_label_matches_chapter_id(
    chapter_id: str, capsys, forbid_external_calls
) -> None:
    """Verify that each chapter's default prompt label is correct for its own chapter."""
    command, dataset, scenario_id, _ = CHAPTER_COMMANDS[chapter_id]

    exit_code = main(
        [command, "--dataset", str(dataset), "--scenario-id", scenario_id]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    if chapter_id == "SOME_DATE_YAJANG":
        # Chapter 3 should default to persona-r5-evaluation-baseline
        assert output["promptLabel"] == "persona-r5-evaluation-baseline"
    else:
        # Chapters 1 and 2 should default to split-runtime-v2
        assert output["promptLabel"] == "split-runtime-v2"
    assert forbid_external_calls.calls == []


def test_journey_task_output_matches_the_deterministic_cross_runner(
    tmp_path: Path,
) -> None:
    snapshot = cli.load_cross_chapter_journey(JOURNEY_DATASET_DIR)
    arms = cli.load_r5_experiment_arms(
        ARMS_DATASET_DIR,
        project_root=PROJECT_ROOT,
        journey_snapshot=snapshot,
    )
    output_root = tmp_path / "runs"
    outcome = CrossChapterLiveEvaluationRunner(
        project_root=PROJECT_ROOT,
        snapshot=snapshot,
        experiment_arm=arms.candidate,
        attempt_runtime_factory=DeterministicAttemptRuntimeFactory(),
        output_directory=output_root,
    ).run(CONTINUOUS_JOURNEY_ID)

    payload = build_journey_task_output(
        outcome=outcome,
        experiment_arm=arms.candidate,
        output_root=output_root,
    )

    assert payload["attemptCount"] == 4
    assert payload["archiveCount"] == 3
