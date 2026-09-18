from __future__ import annotations

import json

import pytest

from relationship_quest_chat.domain.prompting.frame import (
    DEFAULT_CHARACTER_CONTEXT_FRAME,
    PERSONA_SECTION_KEYS,
    PromptFrameError,
    parse_prompt_frame,
    render_field,
)
from tests.support.paths import DATA_DIR

DATA = DATA_DIR / "prompt_frames"
REVISION = "split-frame-r5-v1"


def _payload() -> dict:
    return json.loads((DATA / f"{REVISION}.json").read_text(encoding="utf-8"))


def test_parses_the_authored_v1_frame() -> None:
    frame = parse_prompt_frame(REVISION, _payload(), "digest")
    assert frame.revision == REVISION
    assert frame.source_digest == "digest"
    assert frame.assessment.reason_semantics == ""
    assert frame.writer.current_response_priority is None
    # Frames authored before context.characterContext existed render the persona /
    # relationship-context labels from the built-in default, byte-identical to the
    # wording that used to be hardcoded in modular_frames.py.
    assert frame.context.character_context is DEFAULT_CHARACTER_CONTEXT_FRAME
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


_V1_REVISIONS = (
    "split-frame-r5-v1",
    "split-frame-r5-v2",
    "split-frame-r5-v7",
    "split-frame-r5-v8",
)
_OPENING_TURN_BLOCK = (
    "[SESSION_OPENING_TURN]\n"
    "사용자는 아직 이 세션에서 말하지 않았다. 사용자의 말·행동·생각을 만들어 내지 않는다.\n"
    "현재 장면과 CURRENT_CHAPTER_RELATIONSHIP_PROFILE의 관계 단계에 맞춰 {character_name}이 "
    "먼저 건네는 실제 대사 한 턴만 쓴다.\n"
    "이전 챕터가 있으면 모르는 사람처럼 다시 인사하지 않는다.\n"
    "챕터 결과를 결론내리거나 다음 약속·데이트를 먼저 제안하지 않는다.\n"
    "speech_level과 안전 경계를 지킨다."
)

# Opening length is governed by the writer frame's spoken-register norm (a turn does not
# stack several speech acts and hold the floor), not by a sentence count in this block.
# The count that used to live here fought that norm: the norm asks for interjections,
# backchannels and unfinished utterances, which naturally add clauses.
_SPOKEN_REGISTER_FLOOR_RULE = "한 턴에 여러 화행을 쌓아 발언권을 오래 점유하지 않는다."


def _schema_v2_payload(*, opening_turn_block: str | None) -> dict:
    payload = _payload()
    payload["schemaVersion"] = "prompt-frame-v2"
    if opening_turn_block is not None:
        payload["writer"]["openingTurnBlock"] = opening_turn_block
    return payload


@pytest.mark.parametrize("revision", _V1_REVISIONS)
def test_existing_v1_schema_revisions_have_no_opening_turn_block(revision: str) -> None:
    payload = json.loads((DATA / f"{revision}.json").read_text(encoding="utf-8"))
    frame = parse_prompt_frame(revision, payload, "digest")
    assert frame.schema_version == "prompt-frame-v1"
    assert frame.writer.opening_turn_block is None


def test_prompt_frame_v2_requires_opening_turn_block() -> None:
    payload = _schema_v2_payload(opening_turn_block=_OPENING_TURN_BLOCK)
    frame = parse_prompt_frame(REVISION, payload, "digest")
    assert frame.schema_version == "prompt-frame-v2"
    assert frame.writer.opening_turn_block == _OPENING_TURN_BLOCK
    assert frame.writer.current_response_priority is None


def test_prompt_frame_v2_accepts_an_optional_current_response_priority() -> None:
    payload = _schema_v2_payload(opening_turn_block=_OPENING_TURN_BLOCK)
    payload["writer"]["currentResponsePriority"] = "[CURRENT_RESPONSE_PRIORITY]\n현재 응답 우선순위"

    frame = parse_prompt_frame(REVISION, payload, "digest")

    assert frame.writer.current_response_priority == (
        "[CURRENT_RESPONSE_PRIORITY]\n현재 응답 우선순위"
    )


def test_prompt_frame_v2_opening_turn_block_requires_character_name() -> None:
    payload = _schema_v2_payload(
        opening_turn_block="[SESSION_OPENING_TURN]\n먼저 건네는 대사만 쓴다."
    )
    with pytest.raises(PromptFrameError, match="character_name"):
        parse_prompt_frame(REVISION, payload, "digest")


def test_prompt_frame_v2_opening_turn_block_rejects_unknown_placeholder() -> None:
    payload = _schema_v2_payload(
        opening_turn_block="[SESSION_OPENING_TURN]\n{character_name} {oops}"
    )
    with pytest.raises(PromptFrameError, match="writer.openingTurnBlock.*oops"):
        parse_prompt_frame(REVISION, payload, "digest")


def test_v1_schema_rejects_opening_turn_block() -> None:
    payload = _payload()
    payload["writer"]["openingTurnBlock"] = _OPENING_TURN_BLOCK
    with pytest.raises(PromptFrameError, match="writer fields differ"):
        parse_prompt_frame(REVISION, payload, "digest")


def test_v2_schema_rejects_missing_opening_turn_block() -> None:
    payload = _schema_v2_payload(opening_turn_block=None)
    with pytest.raises(PromptFrameError, match="writer fields differ"):
        parse_prompt_frame(REVISION, payload, "digest")


def test_authored_v9_frame_is_v8_plus_opening_turn_block() -> None:
    v8 = json.loads((DATA / "split-frame-r5-v8.json").read_text(encoding="utf-8"))
    v9 = json.loads((DATA / "split-frame-r5-v9.json").read_text(encoding="utf-8"))
    assert v9["schemaVersion"] == "prompt-frame-v2"
    assert v9["promptFrameRevision"] == "split-frame-r5-v9"
    assert v9["writer"]["openingTurnBlock"] == _OPENING_TURN_BLOCK
    v9_writer = dict(v9["writer"])
    del v9_writer["openingTurnBlock"]
    # v9 also extends the shared spoken-register norm with the floor-holding rule that
    # replaced the opening block's sentence count, so that one field is expected to differ.
    assert v9_writer["spokenRegisterNorm"] == (
        v8["writer"]["spokenRegisterNorm"] + "\n" + _SPOKEN_REGISTER_FLOOR_RULE
    )
    del v9_writer["spokenRegisterNorm"]
    v8_writer = {key: value for key, value in v8["writer"].items() if key != "spokenRegisterNorm"}
    assert v9_writer == v8_writer
    for key in ("context", "assessment", "finalDialogue", "repair", "userFinalMessage"):
        assert v9[key] == v8[key]
    frame = parse_prompt_frame("split-frame-r5-v9", v9, "digest")
    assert frame.schema_version == "prompt-frame-v2"
    assert frame.writer.opening_turn_block == _OPENING_TURN_BLOCK


def test_authored_v10_frame_is_v9_plus_character_context_block() -> None:
    v9 = json.loads((DATA / "split-frame-r5-v9.json").read_text(encoding="utf-8"))
    v10 = json.loads((DATA / "split-frame-r5-v10.json").read_text(encoding="utf-8"))
    assert v10["schemaVersion"] == "prompt-frame-v2"
    assert v10["promptFrameRevision"] == "split-frame-r5-v10"
    # v10 only moves the persona/context wording out of code into the frame JSON;
    # the authored block must equal the Python default so the served wire is unchanged.
    assert v10["context"]["characterContext"] == _character_context_payload()
    v10_context = {k: v for k, v in v10["context"].items() if k != "characterContext"}
    assert "characterContext" not in v9["context"]
    assert v10_context == v9["context"]
    for key in ("writer", "assessment", "finalDialogue", "repair", "userFinalMessage"):
        assert v10[key] == v9[key]
    frame = parse_prompt_frame("split-frame-r5-v10", v10, "digest")
    assert frame.context.character_context == DEFAULT_CHARACTER_CONTEXT_FRAME


def _character_context_payload() -> dict:
    default = DEFAULT_CHARACTER_CONTEXT_FRAME
    return {
        "personaHeader": default.persona_header,
        "personaSections": dict(default.persona_sections),
        "relationshipProfile": default.relationship_profile,
        "chapterStartRelationship": default.chapter_start_relationship,
        "enabledBehaviorLoops": default.enabled_behavior_loops,
        "behaviorLoop": default.behavior_loop,
        "behaviorLoopAdjustments": default.behavior_loop_adjustments,
        "currentScene": default.current_scene,
        "meetingContext": default.meeting_context,
        "sceneBoundaries": default.scene_boundaries,
        "activityCandidates": default.activity_candidates,
        "activityCandidate": default.activity_candidate,
    }


def test_parses_an_authored_character_context_block() -> None:
    payload = _payload()
    authored = _character_context_payload()
    authored["personaHeader"] = "[PERSONA: {display_name}]"
    authored["personaSections"]["canonFacts"] = "[FACTS]\n{items}"
    payload["context"]["characterContext"] = authored
    frame = parse_prompt_frame(REVISION, payload, "digest")

    templates = frame.context.character_context
    assert templates is not DEFAULT_CHARACTER_CONTEXT_FRAME
    assert templates.persona_header == "[PERSONA: {display_name}]"
    assert templates.persona_section("canonFacts") == "[FACTS]\n{items}"
    assert tuple(key for key, _ in templates.persona_sections) == PERSONA_SECTION_KEYS


def test_default_character_context_round_trips_through_the_parser() -> None:
    payload = _payload()
    payload["context"]["characterContext"] = _character_context_payload()
    frame = parse_prompt_frame(REVISION, payload, "digest")
    assert frame.context.character_context == DEFAULT_CHARACTER_CONTEXT_FRAME


def test_character_context_persona_sections_must_be_exact() -> None:
    payload = _payload()
    authored = _character_context_payload()
    del authored["personaSections"]["lifeInterests"]
    payload["context"]["characterContext"] = authored
    with pytest.raises(PromptFrameError, match="personaSections.*lifeInterests"):
        parse_prompt_frame(REVISION, payload, "digest")


def test_character_context_rejects_a_dropped_required_placeholder() -> None:
    payload = _payload()
    authored = _character_context_payload()
    authored["currentScene"] = "[CURRENT_SCENE]\nchapter_id={chapter_id}"
    payload["context"]["characterContext"] = authored
    with pytest.raises(PromptFrameError, match="currentScene.*scene_key"):
        parse_prompt_frame(REVISION, payload, "digest")


def test_character_context_rejects_an_unknown_placeholder() -> None:
    payload = _payload()
    authored = _character_context_payload()
    authored["behaviorLoop"] = "[BEHAVIOR_LOOP: {id}] {mood}"
    payload["context"]["characterContext"] = authored
    with pytest.raises(PromptFrameError, match="behaviorLoop.*mood"):
        parse_prompt_frame(REVISION, payload, "digest")


def test_authored_v11_frame_owns_speech_level_blocks() -> None:
    revision = "split-frame-r5-v11"
    payload = json.loads((DATA / f"{revision}.json").read_text(encoding="utf-8"))
    frame = parse_prompt_frame(revision, payload, "digest")

    templates = frame.context.character_context
    assert templates.speech_level_blocks is not None
    assert set(templates.speech_level_blocks) == {
        "POLITE_KOREAN",
        "FLEXIBLE",
        "CASUAL_KOREAN",
    }
    assert "{character_name}" in templates.speech_level_block("POLITE_KOREAN")
    assert "{addressee_stance}" in templates.speech_level_block("FLEXIBLE")
    assert "{speech_level_block}" in templates.relationship_profile
    assert "{speech_level}" not in templates.relationship_profile
    with pytest.raises(PromptFrameError, match="no speech level block"):
        templates.speech_level_block("MISMATCHED")


def test_default_frame_has_no_speech_level_blocks() -> None:
    assert DEFAULT_CHARACTER_CONTEXT_FRAME.speech_level_blocks is None
    with pytest.raises(PromptFrameError, match="no speechLevelBlocks"):
        DEFAULT_CHARACTER_CONTEXT_FRAME.speech_level_block("POLITE_KOREAN")


def test_speech_level_blocks_keys_must_be_exact() -> None:
    payload = json.loads((DATA / "split-frame-r5-v11.json").read_text(encoding="utf-8"))
    blocks = payload["context"]["characterContext"]["speechLevelBlocks"]
    del blocks["FLEXIBLE"]
    blocks["MISMATCHED"] = blocks["POLITE_KOREAN"]
    with pytest.raises(PromptFrameError, match="speechLevelBlocks.*MISMATCHED"):
        parse_prompt_frame("split-frame-r5-v11", payload, "digest")


def test_speech_level_blocks_values_must_use_only_block_placeholders() -> None:
    payload = json.loads((DATA / "split-frame-r5-v11.json").read_text(encoding="utf-8"))
    blocks = payload["context"]["characterContext"]["speechLevelBlocks"]
    blocks["POLITE_KOREAN"] = "반말 금지 {mood}"
    with pytest.raises(PromptFrameError, match="speechLevelBlocks.POLITE_KOREAN"):
        parse_prompt_frame("split-frame-r5-v11", payload, "digest")


def test_frames_with_blocks_require_the_speech_level_block_placeholder() -> None:
    payload = json.loads((DATA / "split-frame-r5-v11.json").read_text(encoding="utf-8"))
    profile = payload["context"]["characterContext"]["relationshipProfile"]
    payload["context"]["characterContext"]["relationshipProfile"] = profile.replace(
        "{speech_level_block}", "{speech_level}"
    )
    with pytest.raises(PromptFrameError, match="speech_level_block"):
        parse_prompt_frame("split-frame-r5-v11", payload, "digest")


def test_frames_without_blocks_require_the_plain_speech_level_placeholder() -> None:
    payload = json.loads((DATA / "split-frame-r5-v11.json").read_text(encoding="utf-8"))
    character_context = payload["context"]["characterContext"]
    del character_context["speechLevelBlocks"]
    with pytest.raises(PromptFrameError, match="speech_level"):
        parse_prompt_frame("split-frame-r5-v11", payload, "digest")


def test_v12_headers_omit_content_revision_placeholders() -> None:
    revision = "split-frame-r5-v12"
    payload = json.loads((DATA / f"{revision}.json").read_text(encoding="utf-8"))
    frame = parse_prompt_frame(revision, payload, "digest")
    header = frame.context.character_context.persona_header
    profile = frame.context.character_context.relationship_profile
    assert "{revision}" not in header
    assert "{display_name}" in header
    assert header.startswith("[FIXED_PERSONA_R5: {display_name}]")
    assert profile.splitlines()[0] == "[CURRENT_CHAPTER_RELATIONSHIP_PROFILE]"
    assert "{revision}" not in profile.split("[ENTRY_POSTURE]", 1)[0]


def test_assessment_context_mode_defaults_to_character() -> None:
    frame = parse_prompt_frame(REVISION, _payload(), "digest")
    assert frame.assessment.context_mode == "character"


def test_assessment_context_mode_accepts_scene() -> None:
    payload = _payload()
    payload["assessment"]["contextMode"] = "scene"
    frame = parse_prompt_frame(REVISION, payload, "digest")
    assert frame.assessment.context_mode == "scene"


def test_assessment_context_mode_rejects_unknown_values() -> None:
    payload = _payload()
    payload["assessment"]["contextMode"] = "persona"
    with pytest.raises(PromptFrameError, match="assessment.contextMode"):
        parse_prompt_frame(REVISION, payload, "digest")


def test_authored_v29_frame_is_v28_plus_scene_context_mode() -> None:
    v28 = json.loads((DATA / "split-frame-r5-v28.json").read_text(encoding="utf-8"))
    v29 = json.loads((DATA / "split-frame-r5-v29.json").read_text(encoding="utf-8"))
    assert v29["promptFrameRevision"] == "split-frame-r5-v29"
    v29_assessment = dict(v29["assessment"])
    assert v29_assessment.pop("contextMode") == "scene"
    assert v29_assessment == v28["assessment"]
    for key in ("schemaVersion", "writer", "context", "finalDialogue", "repair"):
        assert v29[key] == v28[key]
    for key in ("userFinalMessage",):
        assert v29[key] == v28[key]
    frame = parse_prompt_frame("split-frame-r5-v29", v29, "digest")
    assert frame.assessment.context_mode == "scene"


#: 설계 §4.3의 경계 짝 — 같은 행동이 방향만 틀리면 부정이 되는 네 쌍이다.
_V30_BOUNDARY_PAIRS = (
    ("OWN_WORLD", "SELF_ABSORBED"),
    ("CONFIDENT_STANCE", "DISMISSIVE"),
    ("CLEAR_INTEREST", "RUSHED_INTIMACY"),
    ("REMEMBERED_DETAIL", "EMPATHETIC_RESPONSE"),
)

#: 설계 §4.1·§4.2가 어휘 v3에 더한 신규 9종.
_V30_NEW_CODES = (
    "REMEMBERED_DETAIL",
    "CONSIDERATE_GESTURE",
    "OWN_WORLD",
    "CONFIDENT_STANCE",
    "CLEAR_INTEREST",
    "SELF_ABSORBED",
    "RUSHED_INTIMACY",
    "DISMISSIVE",
    "INCONSISTENT",
)


def _v30_semantics() -> str:
    payload = json.loads((DATA / "split-frame-r5-v30.json").read_text(encoding="utf-8"))
    return parse_prompt_frame("split-frame-r5-v30", payload, "digest").assessment.reason_semantics


def test_frame_v30_semantics_name_each_boundary_pair() -> None:
    """네 경계 짝은 각각 한 줄에 나란히 놓여야 한다(설계 §4.3).

    assessor가 짝을 갈라 읽으면 방향 판단이 무너지므로, 두 코드가 문서 어딘가에
    따로 등장하는 것으로는 부족하고 같은 줄에서 마주 보아야 한다.
    """

    semantics = _v30_semantics()
    lines = semantics.splitlines()
    for positive, negative in _V30_BOUNDARY_PAIRS:
        assert [line for line in lines if positive in line and negative in line], (
            f"{positive} ↔ {negative} 짝이 한 줄에 나란히 있지 않다"
        )


def test_frame_v30_semantics_define_every_new_reason_code() -> None:
    semantics = _v30_semantics()
    missing = [code for code in _V30_NEW_CODES if code not in semantics]
    assert missing == []


def test_authored_v30_frame_is_v29_plus_reason_semantics() -> None:
    """v30은 v29에 assessor 이유 의미론만 덧댄 리비전이다.

    writer·final·context·repair 블록이 함께 움직이면 served-wire diff가 assessor
    역할을 넘어가므로, 나머지 키가 v29와 바이트 동일한지까지 여기서 고정한다.
    """

    v29 = json.loads((DATA / "split-frame-r5-v29.json").read_text(encoding="utf-8"))
    v30 = json.loads((DATA / "split-frame-r5-v30.json").read_text(encoding="utf-8"))
    assert v30["promptFrameRevision"] == "split-frame-r5-v30"
    for key in (
        "schemaVersion",
        "writer",
        "context",
        "finalDialogue",
        "repair",
        "userFinalMessage",
    ):
        assert v30[key] == v29[key]
    v30_assessment = dict(v30["assessment"])
    v29_assessment = dict(v29["assessment"])
    extended = v30_assessment.pop("reasonSemantics")
    previous = v29_assessment.pop("reasonSemantics")
    assert v30_assessment == v29_assessment
    assert extended.startswith(previous)
    assert extended != previous
    assert not extended.endswith("\n")
