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
)
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet
from relationship_quest_chat.evaluation import split_chapter_live as split_chapter_live_module
from relationship_quest_chat.evaluation.cli import _chapter_arm_summary, main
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
# Runner-level wiring: proves split_chapter_live.py's run() actually reads the
# threaded vocabulary and constructs SplitChapterRuntime accordingly, not just that
# EvaluationArmRuntimeContext carries the field around unread.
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
