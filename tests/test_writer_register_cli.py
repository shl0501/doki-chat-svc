"""Task W2 — `--writer-register` CLI knob on the three run-*-live commands.

Mirrors `tests/test_assessor_vocabulary_cli.py`'s shape (same repo precedent for a
`SplitPromptCompiler` ctor knob exposed through a CLI flag), scaled down to writer
register's genuinely simpler axis: unlike `--assessor-vocabulary`, there is no
baseline-arm legacy equivalent (only the r5/modular compile path ever reads
`SplitPromptCompiler`'s `writer_register` kwarg — see
`domain/prompting/split.py::_compile_modular_dialogue`/`_compile_modular_final_dialogue`),
so one resolution serves both arms and all three chapters uniformly, with no
per-chapter kwarg-name table and no conflict-guard branching to test.

What these tests protect: the "Task 7 lesson" this task was briefed to avoid
repeating — dry-run display and `--execute` construction reading the flag through
two different, potentially-diverging code paths. `_resolve_writer_register` is the
single function both `_chapter_arm_summary` (display) and every `_run_*_live`
(execution) call.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from relationship_quest_chat.adapters.observability.langfuse_split_prompt import (
    SplitPromptKind,
)
from relationship_quest_chat.evaluation import cli
from relationship_quest_chat.evaluation.cli import (
    _chapter_arm_summary,
    _resolve_writer_register,
    main,
)

PROJECT_ROOT = Path(__file__).parents[1]
CH1_DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-split-chapter-golden-v5.3.1"
CH2_DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-first-date-golden-v0.2.0"
CH3_DATASET_DIR = PROJECT_ROOT / "data" / "evaluation" / "core-some-date-golden-v0.2.0"

# chapter_id -> (live command, dataset dir, a valid scenario id). Each chapter's own
# dataset/scenario, mirroring test_assessor_vocabulary_cli.py's _CHAPTER_FIXTURES, so
# a chapter-specific wiring mistake (e.g. only ch1 gets the flag) cannot hide.
_CHAPTER_FIXTURES: dict[str, tuple[str, Path, str]] = {
    "FIRST_MEETING_CAFE": (
        "run-split-chapter-live",
        CH1_DATASET_DIR,
        "split_arranged_early_proposal_hold_07",
    ),
    "FIRST_DATE_MUSICAL": (
        "run-first-date-live",
        CH2_DATASET_DIR,
        "first_date_select_and_confirm_pass_01",
    ),
    "SOME_DATE_YAJANG": (
        "run-some-date-live",
        CH3_DATASET_DIR,
        "yajang_mutual_vulnerability_pass_01",
    ),
}


def _args(arm: str = "baseline", writer_register: str = "v1") -> argparse.Namespace:
    return argparse.Namespace(
        arm=arm,
        prompt_label="persona-r5-evaluation-candidate",
        writer_register=writer_register,
    )


# ---------------------------------------------------------------------------------
# `_resolve_writer_register` — the single resolution point.
# ---------------------------------------------------------------------------------


def test_resolve_writer_register_defaults_to_v1_when_absent_from_args() -> None:
    """A hand-built Namespace that never sets the attribute (e.g. a test fixture
    written before this flag existed) resolves to the byte-invariant default."""
    assert _resolve_writer_register(argparse.Namespace()) == "v1"


def test_resolve_writer_register_reads_the_explicit_flag() -> None:
    assert _resolve_writer_register(_args(writer_register="v2")) == "v2"


# ---------------------------------------------------------------------------------
# `_chapter_arm_summary` — dry-run/report dict exposes `writerRegister`, for both
# arms and all three chapters (writer register has no baseline-specific legacy
# behavior, so both arms read the exact same resolved value).
# ---------------------------------------------------------------------------------


@pytest.mark.parametrize("chapter_id", sorted(_CHAPTER_FIXTURES))
@pytest.mark.parametrize("arm", ["baseline", "candidate"])
def test_chapter_arm_summary_default_writer_register_is_v1(arm: str, chapter_id: str) -> None:
    summary, _ = _chapter_arm_summary(
        _args(arm),
        chapter_id=chapter_id,
        baseline_persona_revision="han-seoyun-musical-r4",
        baseline_prompt_versions={"ASSESSOR": "placeholder-v2"},
        baseline_label="split-runtime-v2",
    )
    assert summary["writerRegister"] == "v1"


@pytest.mark.parametrize("chapter_id", sorted(_CHAPTER_FIXTURES))
@pytest.mark.parametrize("arm", ["baseline", "candidate"])
def test_chapter_arm_summary_exposes_explicit_writer_register_v2(
    arm: str, chapter_id: str
) -> None:
    summary, _ = _chapter_arm_summary(
        _args(arm, "v2"),
        chapter_id=chapter_id,
        baseline_persona_revision="han-seoyun-musical-r4",
        baseline_prompt_versions={"ASSESSOR": "placeholder-v2"},
        baseline_label="split-runtime-v2",
    )
    assert summary["writerRegister"] == "v2"


# ---------------------------------------------------------------------------------
# Full argparse path: proves the three live subparsers actually declare
# --writer-register, not just that the internal helper accepts it.
# ---------------------------------------------------------------------------------


@pytest.mark.parametrize("chapter_id", sorted(_CHAPTER_FIXTURES))
def test_live_command_dry_run_exposes_explicit_writer_register_v2(
    chapter_id: str, capsys
) -> None:
    command, dataset, scenario_id = _CHAPTER_FIXTURES[chapter_id]

    exit_code = main(
        [
            command,
            "--dataset",
            str(dataset),
            "--scenario-id",
            scenario_id,
            "--writer-register",
            "v2",
        ]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert output["runStatus"] == "DRY_RUN"
    assert output["writerRegister"] == "v2"


@pytest.mark.parametrize("chapter_id", sorted(_CHAPTER_FIXTURES))
def test_live_command_dry_run_default_writer_register_is_v1(chapter_id: str, capsys) -> None:
    """Invariance companion: omitting the flag must still show "v1" explicitly in
    the dry-run JSON, not omit the key."""
    command, dataset, scenario_id = _CHAPTER_FIXTURES[chapter_id]

    exit_code = main(
        [command, "--dataset", str(dataset), "--scenario-id", scenario_id]
    )
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert output["writerRegister"] == "v1"


def test_writer_register_flag_rejects_an_unknown_choice(capsys) -> None:
    with pytest.raises(SystemExit) as error:
        main(
            [
                "run-split-chapter-live",
                "--dataset",
                str(CH1_DATASET_DIR),
                "--scenario-id",
                "split_arranged_early_proposal_hold_07",
                "--writer-register",
                "v9",
            ]
        )

    assert error.value.code == 2
    assert "invalid choice" in capsys.readouterr().err


# ---------------------------------------------------------------------------------
# --execute wiring: the actual `_run_*_live` body must construct
# `SplitPromptCompiler` with the SAME resolved value the dry-run summary displayed.
# Spies on `_chapter_prompt_bindings`/`build_author_client`/`SplitPromptCompiler`
# directly (mirroring test_assessor_vocabulary_cli.py's `_StopAfterBindings`
# pattern) so this is fully offline — no real Langfuse or provider credentials.
# ---------------------------------------------------------------------------------


class _StopAfterCompilerConstruction(Exception):
    """Raised by the `SplitPromptCompiler` spy right after capturing its kwargs.
    `main()`'s except clause only names domain error types, so this propagates
    straight to `pytest.raises` (same reasoning as `_StopAfterBindings` in
    test_assessor_vocabulary_cli.py)."""


def _fake_chapter_prompt_bindings(**_kwargs: object) -> tuple[object, dict[object, object]]:
    """A `_chapter_prompt_bindings`-shaped fake returning harmless stand-ins for
    every `SplitPromptKind`, so execution reaches the `SplitPromptCompiler(...)`
    call without any real Langfuse network access."""
    return object(), {kind: SimpleNamespace(prompt_client=None) for kind in SplitPromptKind}


def _patch_offline_execute_path(monkeypatch: pytest.MonkeyPatch, captured: dict[str, object]):
    def _fake_compiler(**kwargs: object) -> None:
        captured.update(kwargs)
        raise _StopAfterCompilerConstruction

    monkeypatch.setattr(cli, "load_dotenv", lambda *_a, **_k: None)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(cli, "_chapter_prompt_bindings", _fake_chapter_prompt_bindings)
    monkeypatch.setattr(cli, "build_author_client", lambda **_kwargs: object())
    monkeypatch.setattr(cli, "SplitPromptCompiler", _fake_compiler)


@pytest.mark.parametrize("chapter_id", sorted(_CHAPTER_FIXTURES))
def test_live_command_execute_wires_explicit_writer_register_v2_into_the_compiler(
    chapter_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    command, dataset, scenario_id = _CHAPTER_FIXTURES[chapter_id]
    captured: dict[str, object] = {}
    _patch_offline_execute_path(monkeypatch, captured)

    with pytest.raises(_StopAfterCompilerConstruction):
        main(
            [
                command,
                "--dataset",
                str(dataset),
                "--scenario-id",
                scenario_id,
                "--writer-register",
                "v2",
                "--execute",
            ]
        )

    assert captured["writer_register"] == "v2"


@pytest.mark.parametrize("chapter_id", sorted(_CHAPTER_FIXTURES))
def test_live_command_execute_default_writer_register_reaches_the_compiler_too(
    chapter_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Invariance companion: no --writer-register flag must still thread "v1"
    explicitly into the compiler construction, not omit the kwarg."""
    command, dataset, scenario_id = _CHAPTER_FIXTURES[chapter_id]
    captured: dict[str, object] = {}
    _patch_offline_execute_path(monkeypatch, captured)

    with pytest.raises(_StopAfterCompilerConstruction):
        main(
            [
                command,
                "--dataset",
                str(dataset),
                "--scenario-id",
                scenario_id,
                "--execute",
            ]
        )

    assert captured["writer_register"] == "v1"
