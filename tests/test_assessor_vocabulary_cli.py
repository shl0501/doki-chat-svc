from __future__ import annotations

import argparse
import dataclasses
import json
from pathlib import Path

import pytest

from relationship_quest_chat.adapters.llm.stub import StubStructuredAuthorClient
from relationship_quest_chat.application.split_generation import SplitModelPipeline
from relationship_quest_chat.domain.prompting.split import (
    ASSESSOR_PROMPT_VERSION_V3,
    FIRST_DATE_ASSESSOR_PROMPT_VERSION_V3,
    R5_FIRST_DATE_ASSESSOR_PROMPT_VERSION,
    R5_FIRST_DATE_ASSESSOR_PROMPT_VERSION_V2,
    R5_FIRST_MEETING_ASSESSOR_PROMPT_VERSION,
    R5_FIRST_MEETING_ASSESSOR_PROMPT_VERSION_V2,
    R5_SOME_DATE_ASSESSOR_PROMPT_VERSION,
    R5_SOME_DATE_ASSESSOR_PROMPT_VERSION_V2,
    SOME_DATE_ASSESSOR_PROMPT_VERSION_V2,
    SplitPromptCompiler,
)
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet
from relationship_quest_chat.evaluation import split_chapter_live as split_chapter_live_module
from relationship_quest_chat.evaluation.cli import (
    _chapter_arm_summary,
    _resolve_assessor_vocabulary,
    main,
)
from relationship_quest_chat.evaluation.split_chapter_live import (
    SplitChapterLiveEvaluationRequest,
    SplitChapterLiveEvaluationRunner,
)
from relationship_quest_chat.evaluation.split_golden_loader import SplitGoldenDatasetLoader

PROJECT_ROOT = Path(__file__).parents[1]
CH1_DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-split-chapter-golden-v5.3.1"
CH2_DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-first-date-golden-v0.2.0"
CH3_DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-some-date-golden-v0.2.0"

# chapter_id -> (live command, dataset dir, a valid scenario id, legacy v3 ASSESSOR
# constant, r5-v1 ASSESSOR constant, r5-v2 ASSESSOR constant). Each chapter mints its
# own version strings (see domain/prompting/split.py), so a ch2-only pin would miss a
# transposed constant on ch1/ch3.
_CHAPTER_FIXTURES: dict[str, tuple[str, Path, str, str, str, str]] = {
    "FIRST_MEETING_CAFE": (
        "run-split-chapter-live",
        CH1_DATASET_DIR,
        "split_arranged_early_proposal_hold_07",
        ASSESSOR_PROMPT_VERSION_V3,
        R5_FIRST_MEETING_ASSESSOR_PROMPT_VERSION,
        R5_FIRST_MEETING_ASSESSOR_PROMPT_VERSION_V2,
    ),
    "FIRST_DATE_MUSICAL": (
        "run-first-date-live",
        CH2_DATASET_DIR,
        "first_date_select_and_confirm_pass_01",
        FIRST_DATE_ASSESSOR_PROMPT_VERSION_V3,
        R5_FIRST_DATE_ASSESSOR_PROMPT_VERSION,
        R5_FIRST_DATE_ASSESSOR_PROMPT_VERSION_V2,
    ),
    "SOME_DATE_YAJANG": (
        "run-some-date-live",
        CH3_DATASET_DIR,
        "yajang_mutual_vulnerability_pass_01",
        SOME_DATE_ASSESSOR_PROMPT_VERSION_V2,
        R5_SOME_DATE_ASSESSOR_PROMPT_VERSION,
        R5_SOME_DATE_ASSESSOR_PROMPT_VERSION_V2,
    ),
}

# chapter_id -> the SplitPromptCompiler ctor kwarg name that selects this chapter's
# legacy (baseline) per-chapter assessor version (Tasks 3-4).
_BASELINE_COMPILER_KWARG_NAME = {
    "FIRST_MEETING_CAFE": "assessor_prompt_version",
    "FIRST_DATE_MUSICAL": "first_date_assessor_prompt_version",
    "SOME_DATE_YAJANG": "some_date_assessor_prompt_version",
}


def _args(arm: str, vocabulary: str) -> argparse.Namespace:
    return argparse.Namespace(
        arm=arm,
        prompt_label="persona-r5-evaluation-candidate",
        assessor_vocabulary=vocabulary,
    )


# ---------------------------------------------------------------------------------
# Brief Step-1 anchors (ch2), kept verbatim. Before RED we confirmed against the real
# _chapter_arm_summary (cli.py:921) and EvaluationArmRuntimeContext
# (split_chapter_live.py:146) that the guessed call shape and returned keys already
# match production: `_chapter_arm_summary` returns (summary_dict, context_or_none),
# summary["promptVersions"] is a role->version dict keyed "ASSESSOR", and the r5-v1
# default / r5-v2 vocabulary constants are exactly the literals used below. No
# adaptation of the brief's two tests was needed.
# ---------------------------------------------------------------------------------


def test_candidate_arm_v3_swaps_assessor_prompt_to_r5_v2() -> None:
    summary, context = _chapter_arm_summary(
        _args("candidate", "v3"),
        chapter_id="FIRST_DATE_MUSICAL",
        baseline_persona_revision="han-seoyun-musical-r4",
        baseline_prompt_versions={"ASSESSOR": "first-date-turn-assessor-v2"},
        baseline_label="split-runtime-v2",
    )
    assert summary["assessorVocabulary"] == "v3"
    assert summary["promptVersions"]["ASSESSOR"] == "first-date-turn-assessor-r5-v2"
    assert context is not None


def test_candidate_arm_default_vocabulary_keeps_r5_v1() -> None:
    summary, _ = _chapter_arm_summary(
        _args("candidate", "v2"),
        chapter_id="FIRST_DATE_MUSICAL",
        baseline_persona_revision="han-seoyun-musical-r4",
        baseline_prompt_versions={"ASSESSOR": "first-date-turn-assessor-v2"},
        baseline_label="split-runtime-v2",
    )
    assert summary["assessorVocabulary"] == "v2"
    assert summary["promptVersions"]["ASSESSOR"] == "first-date-turn-assessor-r5-v1"


# ---------------------------------------------------------------------------------
# Per-chapter regression over all three live chapters.
# ---------------------------------------------------------------------------------


@pytest.mark.parametrize("chapter_id", sorted(_CHAPTER_FIXTURES))
def test_candidate_arm_v3_uses_this_chapters_r5_v2_assessor_name(chapter_id: str) -> None:
    _, _, _, _, _, r5_v2 = _CHAPTER_FIXTURES[chapter_id]

    summary, context = _chapter_arm_summary(
        _args("candidate", "v3"),
        chapter_id=chapter_id,
        baseline_persona_revision="han-seoyun-musical-r4",
        baseline_prompt_versions={"ASSESSOR": "placeholder-v2"},
        baseline_label="split-runtime-v2",
    )

    assert summary["assessorVocabulary"] == "v3"
    assert summary["promptVersions"]["ASSESSOR"] == r5_v2
    assert context is not None
    assert context.assessor_vocabulary == "v3"


@pytest.mark.parametrize("chapter_id", sorted(_CHAPTER_FIXTURES))
def test_candidate_arm_default_vocabulary_uses_this_chapters_r5_v1_assessor_name(
    chapter_id: str,
) -> None:
    _, _, _, _, r5_v1, _ = _CHAPTER_FIXTURES[chapter_id]

    summary, context = _chapter_arm_summary(
        _args("candidate", "v2"),
        chapter_id=chapter_id,
        baseline_persona_revision="han-seoyun-musical-r4",
        baseline_prompt_versions={"ASSESSOR": "placeholder-v2"},
        baseline_label="split-runtime-v2",
    )

    assert summary["assessorVocabulary"] == "v2"
    assert summary["promptVersions"]["ASSESSOR"] == r5_v1
    assert context is not None
    assert context.assessor_vocabulary == "v2"


@pytest.mark.parametrize("chapter_id", sorted(_CHAPTER_FIXTURES))
def test_baseline_arm_v3_swaps_to_this_chapters_legacy_v3_assessor_name(
    chapter_id: str,
) -> None:
    _, _, _, legacy_v3, _, _ = _CHAPTER_FIXTURES[chapter_id]

    summary, context = _chapter_arm_summary(
        _args("baseline", "v3"),
        chapter_id=chapter_id,
        baseline_persona_revision="han-seoyun-musical-r4",
        baseline_prompt_versions={"ASSESSOR": "placeholder-v2"},
        baseline_label="split-runtime-v2",
    )

    assert summary["experimentArm"] == "baseline"
    assert summary["assessorVocabulary"] == "v3"
    assert summary["promptVersions"]["ASSESSOR"] == legacy_v3
    assert context is None

    # Finding 3(c) (2026-08-11 review round): this test used to lock in display-only
    # behavior — the dict could show the right string while --execute silently kept
    # compiling v2. Cross-check the dict against the resolved bundle that now actually
    # drives --execute, so a future edit to only one of the two computations fails
    # loudly instead of silently reintroducing the display/execution gap.
    plan = _resolve_assessor_vocabulary(
        _args("baseline", "v3"), chapter_id=chapter_id, arm_context=None
    )
    assert summary["promptVersions"]["ASSESSOR"] == plan.display_assessor_version
    assert plan.compiler_kwargs[_BASELINE_COMPILER_KWARG_NAME[chapter_id]] == legacy_v3
    assert plan.relationship_rules == RelationshipRuleSet.v2()
    assert plan.assessment_validator is not None


def test_baseline_arm_default_vocabulary_is_unchanged() -> None:
    """Regression pin: pre-existing baseline callers keep a byte-identical dict."""

    summary, context = _chapter_arm_summary(
        _args("baseline", "v2"),
        chapter_id="FIRST_MEETING_CAFE",
        baseline_persona_revision="han-seoyun-musical-r4",
        baseline_prompt_versions={"ASSESSOR": "first-meeting-turn-assessor-v2"},
        baseline_label="split-runtime-v2",
    )

    assert summary["assessorVocabulary"] == "v2"
    assert summary["promptVersions"] == {"ASSESSOR": "first-meeting-turn-assessor-v2"}
    assert context is None


def test_evaluation_arm_runtime_context_rejects_an_unknown_assessor_vocabulary() -> None:
    _, context = _chapter_arm_summary(
        _args("candidate", "v2"),
        chapter_id="FIRST_MEETING_CAFE",
        baseline_persona_revision="han-seoyun-musical-r4",
        baseline_prompt_versions={"ASSESSOR": "placeholder-v2"},
        baseline_label="split-runtime-v2",
    )
    assert context is not None

    with pytest.raises(ValueError, match="assessor vocabulary"):
        dataclasses.replace(context, assessor_vocabulary="v9")


# ---------------------------------------------------------------------------------
# Full argparse path: proves the three live subparsers actually declare
# --assessor-vocabulary (Step 3.1), not just that the internal helper accepts it.
# ---------------------------------------------------------------------------------


@pytest.mark.parametrize("chapter_id", sorted(_CHAPTER_FIXTURES))
def test_live_command_dry_run_exposes_assessor_vocabulary_v3_for_the_candidate_arm(
    chapter_id: str, capsys
) -> None:
    command, dataset, scenario_id, _, _, r5_v2 = _CHAPTER_FIXTURES[chapter_id]

    exit_code = main(
        [
            command,
            "--dataset",
            str(dataset),
            "--scenario-id",
            scenario_id,
            "--arm",
            "candidate",
            "--assessor-vocabulary",
            "v3",
        ]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert output["runStatus"] == "DRY_RUN"
    assert output["assessorVocabulary"] == "v3"
    assert output["promptVersions"]["ASSESSOR"] == r5_v2


def test_assessor_vocabulary_flag_rejects_an_unknown_choice(capsys) -> None:
    with pytest.raises(SystemExit) as error:
        main(
            [
                "run-split-chapter-live",
                "--dataset",
                str(CH1_DATASET_DIR),
                "--scenario-id",
                "split_arranged_early_proposal_hold_07",
                "--assessor-vocabulary",
                "v9",
            ]
        )

    assert error.value.code == 2
    assert "invalid choice" in capsys.readouterr().err


# ---------------------------------------------------------------------------------
# Finding-driven fixes (2026-08-11 review round). The controller's ruling: the plan's
# own interface line ("baseline arm + --assessor-vocabulary v3 uses the legacy v3
# version string") means baseline+v3 must ACTUALLY EXECUTE the legacy v3 wiring, not
# just display it — and the display/execution split must be structurally impossible to
# reintroduce. `_resolve_assessor_vocabulary` is the single resolution point both
# `_chapter_arm_summary` (display) and every `_run_*_live` (execution) now read.
# ---------------------------------------------------------------------------------


@pytest.mark.parametrize("chapter_id", sorted(_CHAPTER_FIXTURES))
def test_baseline_v3_resolves_this_chapters_legacy_compiler_kwarg(chapter_id: str) -> None:
    """Finding 1: baseline+v3 must configure the compiler, not just the display dict.

    Each chapter exposes a different `SplitPromptCompiler` ctor kwarg for its legacy
    assessor version (Tasks 3-4). This pins the exact kwarg name and value for all
    three chapters, including ch3 — which, before this fix, had no CLI path to this
    kwarg at all (`run-some-date-live` carries no --assessor-prompt-version flag), so
    its baseline+v3 execution silently stayed on the v1 body unconditionally.
    """

    _, _, _, legacy_v3, _, _ = _CHAPTER_FIXTURES[chapter_id]
    kwarg_name = _BASELINE_COMPILER_KWARG_NAME[chapter_id]

    plan = _resolve_assessor_vocabulary(
        _args("baseline", "v3"), chapter_id=chapter_id, arm_context=None
    )

    assert plan.vocabulary == "v3"
    assert plan.compiler_kwargs == {"assessor_vocabulary": "v3", kwarg_name: legacy_v3}
    assert plan.display_assessor_version == legacy_v3
    assert plan.relationship_rules == RelationshipRuleSet.v2()
    assert plan.assessment_validator is not None


def test_baseline_v3_conflicting_explicit_assessor_prompt_version_is_rejected() -> None:
    """Finding 1's conflict guard: explicit-and-mismatching must raise, naming both flags.

    "first-meeting-turn-assessor-v2" would NOT trigger this — it equals
    DEFAULT_ASSESSOR_PROMPT_VERSION, which the guard correctly reads as "operator
    didn't override the flag," not an explicit conflicting choice. The genuine
    conflict case is an explicit value that is neither the default nor the
    vocabulary-derived v3 string — the v1 legacy name below.
    """

    args = _args("baseline", "v3")
    args.assessor_prompt_version = "first-meeting-turn-assessor-v1"

    with pytest.raises(ValueError) as error:
        _resolve_assessor_vocabulary(args, chapter_id="FIRST_MEETING_CAFE", arm_context=None)

    message = str(error.value)
    assert "--assessor-prompt-version" in message
    assert "--assessor-vocabulary" in message


def test_baseline_v3_explicit_and_matching_assessor_prompt_version_is_accepted() -> None:
    """Finding 1: 'explicit-and-matching is fine' — no conflict when they already agree."""

    args = _args("baseline", "v3")
    args.assessor_prompt_version = ASSESSOR_PROMPT_VERSION_V3

    plan = _resolve_assessor_vocabulary(args, chapter_id="FIRST_MEETING_CAFE", arm_context=None)

    assert plan.compiler_kwargs["assessor_prompt_version"] == ASSESSOR_PROMPT_VERSION_V3


@pytest.mark.parametrize("chapter_id", ["FIRST_MEETING_CAFE", "FIRST_DATE_MUSICAL"])
def test_baseline_v2_explicit_v3_family_assessor_prompt_version_is_rejected(
    chapter_id: str,
) -> None:
    """Finding A (2026-08-11 review), the reverse-direction pairing hole.

    An explicit v3-family --assessor-prompt-version with --assessor-vocabulary left at
    the "v2" default used to be accepted silently: compiler_kwargs would carry the
    13-code v3-vocabulary version while assessment_validator/relationship_rules stayed
    None (8-code default) — any new-code assessment gets rejected by the validator,
    triggers a repair attempt, and can abort. Only constructible on this branch, since
    the compiler ctor now accepts v3-family strings at all (Tasks 3-4). ch3 is not
    parametrized here — `run-some-date-live` has no --assessor-prompt-version flag at
    all, so this direction is not constructible for it.
    """

    _, _, _, v3_value, _, _ = _CHAPTER_FIXTURES[chapter_id]
    args = _args("baseline", "v2")
    args.assessor_prompt_version = v3_value

    with pytest.raises(ValueError) as error:
        _resolve_assessor_vocabulary(args, chapter_id=chapter_id, arm_context=None)

    message = str(error.value)
    assert "--assessor-prompt-version" in message
    assert "--assessor-vocabulary" in message


def test_cli_rejects_a_conflicting_assessor_prompt_version_with_vocabulary_v3(capsys) -> None:
    """The guard fires even in dry-run, because _chapter_arm_summary resolves the plan
    unconditionally — an operator gets told about the conflict before spending a
    provider call, not only when they add --execute."""

    exit_code = main(
        [
            "run-split-chapter-live",
            "--dataset",
            str(CH1_DATASET_DIR),
            "--scenario-id",
            "split_arranged_early_proposal_hold_07",
            "--assessor-vocabulary",
            "v3",
            "--assessor-prompt-version",
            "first-meeting-turn-assessor-v1",
        ]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 2
    assert "--assessor-prompt-version" in output["error"]
    assert "--assessor-vocabulary" in output["error"]


def test_candidate_arm_rejects_an_explicit_assessor_prompt_version() -> None:
    """Finding B (2026-08-11 review, minor): the candidate's assessor version comes
    from --assessor-vocabulary alone — the modular/r5 compile path never reads the
    per-chapter --assessor-prompt-version kwarg at all, so an explicit value there was
    silently dropped (the ctor allow-list at least caught garbage strings; a
    well-formed-but-irrelevant one sailed through unnoticed). Reject it instead.
    """

    args = _args("candidate", "v2")
    args.assessor_prompt_version = ASSESSOR_PROMPT_VERSION_V3

    with pytest.raises(ValueError) as error:
        _chapter_arm_summary(
            args,
            chapter_id="FIRST_MEETING_CAFE",
            baseline_persona_revision="han-seoyun-musical-r4",
            baseline_prompt_versions={"ASSESSOR": "placeholder-v2"},
            baseline_label="split-runtime-v2",
        )

    message = str(error.value)
    assert "--assessor-prompt-version" in message
    assert "candidate" in message


@pytest.mark.parametrize("arm", ["baseline", "candidate"])
@pytest.mark.parametrize("vocabulary", ["v2", "v3"])
def test_summary_assessor_version_matches_the_resolved_plan(arm: str, vocabulary: str) -> None:
    """Finding 3(b): the printed dry-run summary and the --execute plan must agree.

    Builds both independently (one call to `_chapter_arm_summary`, one direct call to
    `_resolve_assessor_vocabulary`) with identical inputs and asserts the ASSESSOR
    entry each produces is the same string — the regression trip-wire for "display and
    execution silently computed the version differently."
    """

    summary, context = _chapter_arm_summary(
        _args(arm, vocabulary),
        chapter_id="FIRST_MEETING_CAFE",
        baseline_persona_revision="han-seoyun-musical-r4",
        baseline_prompt_versions={"ASSESSOR": "first-meeting-turn-assessor-v2"},
        baseline_label="split-runtime-v2",
    )
    plan = _resolve_assessor_vocabulary(
        _args(arm, vocabulary), chapter_id="FIRST_MEETING_CAFE", arm_context=context
    )

    assert summary["promptVersions"]["ASSESSOR"] == plan.display_assessor_version
    assert summary["assessorVocabulary"] == plan.vocabulary


# ---------------------------------------------------------------------------------
# Runner-level wiring: proves split_chapter_live.py's run() actually reads the
# resolved plan and constructs SplitChapterRuntime accordingly, not just that the
# plan/context carry the right values unread.
# ---------------------------------------------------------------------------------

_EARLY_HOLD_DIALOGUE_PAYLOAD = {
    "schemaVersion": "character-dialogue-v1",
    "dialogue": "안녕하세요. 저는 쉬는 날에 뮤지컬을 보러 가는 편이에요.",
}
_EARLY_HOLD_ASSESSMENT_PAYLOAD = {
    "schemaVersion": "turn-assessment-v1",
    "impacts": [
        {
            "axis": "FAMILIARITY",
            "direction": "UP",
            "magnitude": "SMALL",
            "reasonCode": "RESPECTFUL_CURIOSITY",
            "evidence": "쉬는 날엔 주로 뭐 하세요",
        }
    ],
    "flagCandidates": [],
    "blockerCandidates": [],
    "topicEventCandidates": [
        {
            "activity": "MUSICAL",
            "kind": "PREFERENCE_DISCLOSED",
            "actor": "CHARACTER",
            "evidence": "뮤지컬을 보러 가는 편이에요",
        }
    ],
    "meaningful": True,
}
_EARLY_HOLD_FINAL_PAYLOAD = {
    "schemaVersion": "final-chapter-dialogue-v1",
    "requiredCharacterAct": "DEFER",
    "dialogue": "조금 더 이야기해 본 뒤에 정해도 괜찮을까요?",
}


def _spy_on_split_chapter_runtime(
    monkeypatch: pytest.MonkeyPatch, captured: dict[str, object]
) -> None:
    real_runtime_cls = split_chapter_live_module.SplitChapterRuntime

    def _spy_runtime(*, relationship_rules=None):
        captured["relationship_rules"] = relationship_rules
        return real_runtime_cls(relationship_rules=relationship_rules)

    monkeypatch.setattr(split_chapter_live_module, "SplitChapterRuntime", _spy_runtime)


def test_candidate_v3_run_wires_relationship_rules_v2_into_the_engine(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _, context = _chapter_arm_summary(
        _args("candidate", "v3"),
        chapter_id="FIRST_MEETING_CAFE",
        baseline_persona_revision="han-seoyun-musical-r4",
        baseline_prompt_versions={"ASSESSOR": "placeholder-v2"},
        baseline_label="split-runtime-v2",
    )
    assert context is not None
    # Post-fix (2026-08-11): the runtime's relationship_rules is no longer derived
    # inside run() from arm_runtime_context — it is an explicit, arm-independent
    # constructor parameter that cli.py fills from the same resolved plan used for
    # --execute. Compute it the same way cli.py would, instead of hardcoding
    # RelationshipRuleSet.v2() directly, so this test also pins that resolution.
    plan = _resolve_assessor_vocabulary(
        _args("candidate", "v3"), chapter_id="FIRST_MEETING_CAFE", arm_context=context
    )

    captured: dict[str, object] = {}
    _spy_on_split_chapter_runtime(monkeypatch, captured)

    snapshot = SplitGoldenDatasetLoader().load(CH1_DATASET_DIR)
    pipeline = SplitModelPipeline(
        dialogue_client=StubStructuredAuthorClient([_EARLY_HOLD_DIALOGUE_PAYLOAD]),
        assessor_client=StubStructuredAuthorClient([_EARLY_HOLD_ASSESSMENT_PAYLOAD]),
        final_dialogue_client=StubStructuredAuthorClient([_EARLY_HOLD_FINAL_PAYLOAD]),
        r5_context=context.r5_generation_context,
    )
    runner = SplitChapterLiveEvaluationRunner(
        project_root=PROJECT_ROOT,
        snapshot=snapshot,
        pipeline=pipeline,
        output_directory=tmp_path / "candidate-v3-runtime-wiring",
        arm_runtime_context=context,
        relationship_rules=plan.relationship_rules,
    )

    runner.run(
        SplitChapterLiveEvaluationRequest(
            run_id="assessor-vocab-v3-wiring-001",
            scenario_id="split_arranged_early_proposal_hold_07",
        )
    )

    assert captured["relationship_rules"] == RelationshipRuleSet.v2()


def test_baseline_run_keeps_the_default_rules_in_the_engine(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Regression pin: omitting relationship_rules (the pre-fix zero-argument shape)
    still means bootstrap rules, whether or not an arm_runtime_context is present."""

    captured: dict[str, object] = {}
    _spy_on_split_chapter_runtime(monkeypatch, captured)

    snapshot = SplitGoldenDatasetLoader().load(CH1_DATASET_DIR)
    pipeline = SplitModelPipeline(
        dialogue_client=StubStructuredAuthorClient([_EARLY_HOLD_DIALOGUE_PAYLOAD]),
        assessor_client=StubStructuredAuthorClient([_EARLY_HOLD_ASSESSMENT_PAYLOAD]),
        final_dialogue_client=StubStructuredAuthorClient([_EARLY_HOLD_FINAL_PAYLOAD]),
    )
    runner = SplitChapterLiveEvaluationRunner(
        project_root=PROJECT_ROOT,
        snapshot=snapshot,
        pipeline=pipeline,
        output_directory=tmp_path / "baseline-default-runtime-wiring",
    )

    runner.run(
        SplitChapterLiveEvaluationRequest(
            run_id="assessor-vocab-baseline-wiring-001",
            scenario_id="split_arranged_early_proposal_hold_07",
        )
    )

    assert captured["relationship_rules"] is None


def test_baseline_v3_run_wires_legacy_v3_body_and_rules_v2_into_the_engine_ch1(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Finding 3(a)/1, ch1: baseline+v3 must ACTUALLY execute with the legacy v3 body
    and RelationshipRuleSet.v2() — not merely display them. Builds the compiler,
    validator, and runtime exactly the way the fixed `_run_split_chapter_live` now
    builds them (from one `_resolve_assessor_vocabulary` plan), runs the real turn
    loop, and inspects both the engine's captured rules and the assessor turn's
    compiled prompt_version that actually reached the (stub) provider request.
    """

    args = _args("baseline", "v3")
    plan = _resolve_assessor_vocabulary(args, chapter_id="FIRST_MEETING_CAFE", arm_context=None)
    assert plan.compiler_kwargs["assessor_prompt_version"] == ASSESSOR_PROMPT_VERSION_V3

    captured: dict[str, object] = {}
    _spy_on_split_chapter_runtime(monkeypatch, captured)

    snapshot = SplitGoldenDatasetLoader().load(CH1_DATASET_DIR)
    pipeline = SplitModelPipeline(
        dialogue_client=StubStructuredAuthorClient([_EARLY_HOLD_DIALOGUE_PAYLOAD]),
        assessor_client=StubStructuredAuthorClient([_EARLY_HOLD_ASSESSMENT_PAYLOAD]),
        final_dialogue_client=StubStructuredAuthorClient([_EARLY_HOLD_FINAL_PAYLOAD]),
        prompt_compiler=SplitPromptCompiler(**plan.compiler_kwargs),
        assessment_validator=plan.assessment_validator,
    )
    runner = SplitChapterLiveEvaluationRunner(
        project_root=PROJECT_ROOT,
        snapshot=snapshot,
        pipeline=pipeline,
        output_directory=tmp_path / "baseline-v3-runtime-wiring-ch1",
        relationship_rules=plan.relationship_rules,
    )

    outcome = runner.run(
        SplitChapterLiveEvaluationRequest(
            run_id="assessor-vocab-baseline-v3-wiring-ch1-001",
            scenario_id="split_arranged_early_proposal_hold_07",
        )
    )

    assert captured["relationship_rules"] == RelationshipRuleSet.v2()
    assert outcome.turn_results[0]["assessment"]["promptVersion"] == ASSESSOR_PROMPT_VERSION_V3


def test_baseline_v3_run_wires_legacy_v2_body_and_rules_v2_into_the_engine_ch3(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Finding 3(a)/1, ch3 — the case that was *unconditionally* broken pre-fix.

    `run-some-date-live` never exposed an --assessor-prompt-version flag at all, and
    cli.py never passed `some_date_assessor_prompt_version` to the compiler, so
    --assessor-vocabulary v3 on baseline silently stayed on the v1 legacy body
    regardless of the flag. This proves the fixed wiring reaches both the compiler and
    the engine for ch3, mirroring the ch1 test above with the ch3 runner/contract.
    """

    from relationship_quest_chat.domain.chapter.contract import some_date_contract
    from relationship_quest_chat.domain.chapter.template_assets import load_chapter_assets
    from relationship_quest_chat.evaluation.some_date_chapter_live import (
        SomeDateChapterLiveEvaluationRunner,
    )
    from relationship_quest_chat.evaluation.some_date_golden_loader import (
        load_some_date_golden,
    )

    args = _args("baseline", "v3")
    plan = _resolve_assessor_vocabulary(args, chapter_id="SOME_DATE_YAJANG", arm_context=None)
    assert (
        plan.compiler_kwargs["some_date_assessor_prompt_version"]
        == SOME_DATE_ASSESSOR_PROMPT_VERSION_V2
    )

    captured: dict[str, object] = {}
    _spy_on_split_chapter_runtime(monkeypatch, captured)

    snapshot = load_some_date_golden(CH3_DATASET_DIR)
    scenario = snapshot.scenario_map()["yajang_no_vulnerability_fail_12"]
    normal_turn_count = len(scenario.turns) - 1
    contract = some_date_contract()
    pipeline = SplitModelPipeline(
        dialogue_client=StubStructuredAuthorClient(
            [
                {
                    "schemaVersion": "character-dialogue-v1",
                    "dialogue": f"야장 대화 {index}에 대한 응답이에요.",
                }
                for index in range(1, normal_turn_count + 1)
            ]
        ),
        assessor_client=StubStructuredAuthorClient(
            [
                {
                    "schemaVersion": "turn-assessment-v1",
                    "impacts": [],
                    "flagCandidates": [],
                    "blockerCandidates": [],
                    "topicEventCandidates": [],
                    "meaningful": False,
                }
                for _ in range(normal_turn_count)
            ]
        ),
        final_dialogue_client=StubStructuredAuthorClient(
            [
                {
                    "schemaVersion": "final-chapter-dialogue-v1",
                    "requiredCharacterAct": "DECLINE",
                    "dialogue": (
                        "고백해 주신 건 감사하지만, 연인이 되자는 제안은 "
                        "받아들이기 어려울 것 같아요."
                    ),
                }
            ]
        ),
        contract=contract,
        assets=load_chapter_assets(contract.chapter_id),
        prompt_compiler=SplitPromptCompiler(**plan.compiler_kwargs),
        assessment_validator=plan.assessment_validator,
    )
    runner = SomeDateChapterLiveEvaluationRunner(
        project_root=PROJECT_ROOT,
        snapshot=snapshot,
        pipeline=pipeline,
        output_directory=tmp_path / "baseline-v3-runtime-wiring-ch3",
        relationship_rules=plan.relationship_rules,
    )

    outcome = runner.run(
        SplitChapterLiveEvaluationRequest(
            run_id="assessor-vocab-baseline-v3-wiring-ch3-001",
            scenario_id=scenario.scenario_id,
        )
    )

    assert captured["relationship_rules"] == RelationshipRuleSet.v2()
    assert (
        outcome.turn_results[0]["assessment"]["promptVersion"]
        == SOME_DATE_ASSESSOR_PROMPT_VERSION_V2
    )
