from __future__ import annotations

import json
from pathlib import Path

import pytest

from relationship_quest_chat.domain.prompting.frame import (
    PromptFrameError,
    parse_prompt_frame,
    render_field,
)

DATA = Path(__file__).resolve().parents[1] / "data" / "prompt_frames"
REVISION = "split-frame-r5-v1"


def _payload() -> dict:
    return json.loads((DATA / f"{REVISION}.json").read_text(encoding="utf-8"))


def test_parses_the_authored_v1_frame() -> None:
    frame = parse_prompt_frame(REVISION, _payload(), "digest")
    assert frame.revision == REVISION
    assert frame.source_digest == "digest"
    assert frame.assessment.reason_semantics == ""
    assert frame.writer.author_frame.count("{character_name}") >= 3
    assert frame.user_final_message.action_instruction_for("USER_CONFESS").startswith(
        "{character_display_name}"
    )
    assert frame.user_final_message.default_activity_display_name == "뮤지컬"


def test_v7_frame_uses_a_character_neutral_activity_fallback() -> None:
    revision = "split-frame-r5-v7"
    payload = json.loads((DATA / f"{revision}.json").read_text(encoding="utf-8"))
    frame = parse_prompt_frame(revision, payload, "digest")

    assert frame.user_final_message.default_activity_display_name == "둘이 시간을 보낼 만한 곳"


def test_file_name_must_match_revision() -> None:
    with pytest.raises(PromptFrameError, match="promptFrameRevision"):
        parse_prompt_frame("other", _payload(), "digest")


def test_rejects_unknown_placeholder() -> None:
    payload = _payload()
    payload["writer"]["authorFrame"] += " {oops}"
    with pytest.raises(PromptFrameError, match="writer.authorFrame.*oops"):
        parse_prompt_frame(REVISION, payload, "digest")


def test_rejects_missing_required_placeholder() -> None:
    payload = _payload()
    payload["writer"]["partnerNameBlock"] = "[PARTNER_NAME]\n이름 없음"
    with pytest.raises(PromptFrameError, match="user_display_name"):
        parse_prompt_frame(REVISION, payload, "digest")


def test_rejects_stray_brace_in_plain_field() -> None:
    payload = _payload()
    payload["context"]["pastToCurrentRules"] += " {"
    with pytest.raises(PromptFrameError, match="context.pastToCurrentRules"):
        parse_prompt_frame(REVISION, payload, "digest")


def test_rejects_a_reason_axis_matrix_intro_without_a_trailing_newline() -> None:
    # `reason_axis_matrix` in split.py does `intro + "\n".join(rows)` with no separator
    # of its own — a missing trailing newline glues the intro onto the first matrix row.
    payload = _payload()
    payload["assessment"]["reasonAxisMatrixIntro"] = payload["assessment"][
        "reasonAxisMatrixIntro"
    ].rstrip("\n")
    with pytest.raises(PromptFrameError, match="reasonAxisMatrixIntro"):
        parse_prompt_frame(REVISION, payload, "digest")


def test_parses_reason_semantics_when_present() -> None:
    payload = _payload()
    payload["assessment"]["reasonSemantics"] = "- FLIRTATIOUS_TENSION은 테스트다.\n"
    frame = parse_prompt_frame(REVISION, payload, "digest")
    assert "FLIRTATIOUS_TENSION" in frame.assessment.reason_semantics


def test_parses_the_authored_v2_frame() -> None:
    # v2 carries the shared assessor reason prose that the six served bundles dropped.
    # The compiler joins contract/semantics/boundary with "\n\n", so the field must not
    # end with its own newline, and the compact "이유와 최대 크기" line stays retired.
    payload = json.loads((DATA / "split-frame-r5-v2.json").read_text(encoding="utf-8"))
    frame = parse_prompt_frame("split-frame-r5-v2", payload, "digest")
    semantics = frame.assessment.reason_semantics
    assert semantics.startswith("- impact는")
    assert "이유와 최대 크기" not in semantics
    assert not semantics.endswith("\n")


def test_rejects_empty_reason_semantics() -> None:
    payload = _payload()
    payload["assessment"]["reasonSemantics"] = "   "
    with pytest.raises(PromptFrameError, match="reasonSemantics"):
        parse_prompt_frame(REVISION, payload, "digest")


def test_rejects_unknown_assessment_field() -> None:
    payload = _payload()
    payload["assessment"]["extra"] = "x"
    with pytest.raises(PromptFrameError, match="assessment fields differ"):
        parse_prompt_frame(REVISION, payload, "digest")


def test_rejects_extra_and_missing_fields() -> None:
    payload = _payload()
    payload["writer"]["extra"] = "x"
    with pytest.raises(PromptFrameError, match="writer fields differ"):
        parse_prompt_frame(REVISION, payload, "digest")
    payload = _payload()
    del payload["repair"]
    with pytest.raises(PromptFrameError, match="prompt_frame fields differ"):
        parse_prompt_frame(REVISION, payload, "digest")


def test_action_instructions_must_cover_the_three_terminal_actions() -> None:
    payload = _payload()
    del payload["userFinalMessage"]["actionInstructions"]["USER_CONFESS"]
    with pytest.raises(PromptFrameError, match="USER_CONFESS"):
        parse_prompt_frame(REVISION, payload, "digest")


def test_render_field_substitutes_only_declared_names_and_keeps_braces_in_values() -> None:
    assert render_field("A {x} B {y}", x="1", y="{keep}") == "A 1 B {keep}"
    with pytest.raises(PromptFrameError, match="unresolved placeholder"):
        render_field("A {x} {z}", x="1")
