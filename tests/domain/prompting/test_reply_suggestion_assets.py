"""추천 답변의 콘텐츠 자산 계약 — bundle·frame의 새 schema와 선택 role 타입.

구 payload의 exact-field 검사와 파싱 결과는 그대로 유지된다. 새 기능은
`split-prompt-bundle-v3`와 `prompt-frame-v3`에만 열리고, 두 역할(null roles와
추천)은 서로 독립이다.
"""

from __future__ import annotations

import json

import pytest

from relationship_quest_chat.domain.content.aggregates import (
    GenerationModelConfigSelection,
)
from relationship_quest_chat.domain.prompting.bundles import (
    SPLIT_PROMPT_BUNDLE_SCHEMA_VERSION,
    SPLIT_PROMPT_BUNDLE_SCHEMA_VERSION_V2,
    SPLIT_PROMPT_BUNDLE_SCHEMA_VERSION_V3,
    PromptRoleDefinition,
    SplitPromptBundleError,
    parse_split_prompt_bundle,
)
from relationship_quest_chat.domain.prompting.frame import (
    PROMPT_FRAME_SCHEMA_VERSION_V2,
    PROMPT_FRAME_SCHEMA_VERSION_V3,
    PromptFrameError,
    ReplySuggestionFrame,
    parse_prompt_frame,
)
from tests.support.paths import DATA_DIR

BUNDLES = DATA_DIR / "split_prompt_bundles"
FRAMES = DATA_DIR / "prompt_frames"
BUNDLE_REVISION = "first-meeting-generic-r5-v3"
FRAME_REVISION = "split-frame-r5-v31"
FREE_CHAT_REVISION = "test-free-chat-reply-suggestions-r1"


def _bundle_payload(schema_version: str) -> dict:
    payload = json.loads(
        (BUNDLES / f"{BUNDLE_REVISION}.json").read_text(encoding="utf-8")
    )
    payload["schemaVersion"] = schema_version
    if schema_version != SPLIT_PROMPT_BUNDLE_SCHEMA_VERSION:
        payload["frameRevision"] = FRAME_REVISION
    return payload


def _reply_suggestions() -> dict:
    return {
        "promptVersion": "reply-suggester-prompt-v1",
        "responseSchemaVersion": "reply-suggestions-v1",
        "modelConfigRevision": (
            "reply-suggester-gemini-3-5-flash-lite-native-minimal-v1"
        ),
        "contract": "[REPLY_SUGGESTION_CONTRACT]\n- 세 개의 짧은 발화만 쓴다.",
    }


def _frame_payload(schema_version: str) -> dict:
    payload = json.loads(
        (FRAMES / f"{FRAME_REVISION}.json").read_text(encoding="utf-8")
    )
    payload["schemaVersion"] = schema_version
    return payload


def _reply_suggestion_frame_block() -> dict:
    return {
        "instruction": (
            "[REPLY_SUGGESTION_INSTRUCTION]\n"
            "사용자가 아래 캐릭터의 마지막 말에 답할 수 있도록 짧은 한국어 발화 세 개를 작성한다."
        ),
        "inputPolicyVersion": "reply-suggestion-input-policy-v1",
    }


def _free_chat_bundle_payload(schema_version: str, reply_suggestions: object) -> dict:
    return {
        "schemaVersion": schema_version,
        "splitPromptBundleRevision": FREE_CHAT_REVISION,
        "frameRevision": FRAME_REVISION,
        "dialogue": {
            "promptVersion": "test-free-chat-dialogue-writer-r1",
            "responseSchemaVersion": "character-dialogue-text-v1",
            "modelConfigRevision": "dialogue-gemini-3-6-flash-native-minimal-v1",
            "contract": "[DIALOGUE_SERVICE_CONTRACT]\n- 통화다.",
            "turnBlock": "[FREE_CHAT_TURN]\n{character_name}이 실제로 할 대사 한 턴만 쓴다.",
            "openingBlock": (
                "[FREE_CHAT_OPENING_TURN]\n{character_name}이 먼저 건네는 대사 한 턴만 쓴다."
            ),
        },
        "assessment": None,
        "finalDialogue": None,
        "compilerOptions": {"writerRegister": "v2", "assessorVocabulary": "v3"},
        **(
            {"replySuggestions": reply_suggestions}
            if schema_version == SPLIT_PROMPT_BUNDLE_SCHEMA_VERSION_V3
            else {}
        ),
    }


# --- old fixtures unchanged ---------------------------------------------------


def test_authored_v1_bundle_still_parses_without_reply_suggestions() -> None:
    payload = json.loads((BUNDLES / f"{BUNDLE_REVISION}.json").read_text(encoding="utf-8"))
    bundle = parse_split_prompt_bundle(BUNDLE_REVISION, payload, "digest")
    assert bundle.schema_version == SPLIT_PROMPT_BUNDLE_SCHEMA_VERSION
    assert bundle.reply_suggestions is None


def test_authored_v2_frame_still_parses_without_reply_suggestions() -> None:
    payload = json.loads((FRAMES / f"{FRAME_REVISION}.json").read_text(encoding="utf-8"))
    frame = parse_prompt_frame(FRAME_REVISION, payload, "digest")
    assert frame.schema_version == PROMPT_FRAME_SCHEMA_VERSION_V2
    assert frame.reply_suggestions is None


def test_v2_bundle_rejects_reply_suggestions_field() -> None:
    payload = _bundle_payload(SPLIT_PROMPT_BUNDLE_SCHEMA_VERSION_V2)
    payload["replySuggestions"] = _reply_suggestions()
    with pytest.raises(SplitPromptBundleError, match="split_prompt_bundle fields differ"):
        parse_split_prompt_bundle(BUNDLE_REVISION, payload, "digest")


def test_v2_frame_rejects_reply_suggestions_field() -> None:
    payload = _frame_payload(PROMPT_FRAME_SCHEMA_VERSION_V2)
    payload["replySuggestions"] = _reply_suggestion_frame_block()
    with pytest.raises(PromptFrameError, match="prompt_frame fields differ"):
        parse_prompt_frame(FRAME_REVISION, payload, "digest")


# --- bundle: new role valid ---------------------------------------------------


def test_v3_bundle_parses_reply_suggestions() -> None:
    payload = _bundle_payload(SPLIT_PROMPT_BUNDLE_SCHEMA_VERSION_V3)
    payload["replySuggestions"] = _reply_suggestions()

    bundle = parse_split_prompt_bundle(BUNDLE_REVISION, payload, "digest")

    assert bundle.schema_version == SPLIT_PROMPT_BUNDLE_SCHEMA_VERSION_V3
    assert bundle.reply_suggestions == PromptRoleDefinition(
        prompt_version="reply-suggester-prompt-v1",
        response_schema_version="reply-suggestions-v1",
        model_config_revision="reply-suggester-gemini-3-5-flash-lite-native-minimal-v1",
        contract="[REPLY_SUGGESTION_CONTRACT]\n- 세 개의 짧은 발화만 쓴다.",
    )


def test_v3_bundle_allows_null_reply_suggestions() -> None:
    payload = _bundle_payload(SPLIT_PROMPT_BUNDLE_SCHEMA_VERSION_V3)
    payload["replySuggestions"] = None
    bundle = parse_split_prompt_bundle(BUNDLE_REVISION, payload, "digest")
    assert bundle.reply_suggestions is None


def test_v3_bundle_without_reply_suggestions_key_parses() -> None:
    payload = _bundle_payload(SPLIT_PROMPT_BUNDLE_SCHEMA_VERSION_V3)
    bundle = parse_split_prompt_bundle(BUNDLE_REVISION, payload, "digest")
    assert bundle.reply_suggestions is None


def test_v3_bundle_requires_frame_revision() -> None:
    payload = _bundle_payload(SPLIT_PROMPT_BUNDLE_SCHEMA_VERSION_V3)
    del payload["frameRevision"]
    with pytest.raises(SplitPromptBundleError, match="frameRevision"):
        parse_split_prompt_bundle(BUNDLE_REVISION, payload, "digest")


def test_reply_suggestions_must_use_the_pinned_schema_version() -> None:
    payload = _bundle_payload(SPLIT_PROMPT_BUNDLE_SCHEMA_VERSION_V3)
    role = _reply_suggestions()
    role["responseSchemaVersion"] = "reply-suggestions-v2"
    payload["replySuggestions"] = role
    with pytest.raises(
        SplitPromptBundleError, match="replySuggestions.responseSchemaVersion"
    ):
        parse_split_prompt_bundle(BUNDLE_REVISION, payload, "digest")


def test_reply_suggestions_reject_unknown_fields() -> None:
    payload = _bundle_payload(SPLIT_PROMPT_BUNDLE_SCHEMA_VERSION_V3)
    role = _reply_suggestions()
    role["turnBlock"] = "[REPLY_SUGGESTION_TURN]\n{character_name}"
    payload["replySuggestions"] = role
    with pytest.raises(SplitPromptBundleError, match="replySuggestions fields differ"):
        parse_split_prompt_bundle(BUNDLE_REVISION, payload, "digest")


def test_reply_suggestions_reject_missing_fields() -> None:
    payload = _bundle_payload(SPLIT_PROMPT_BUNDLE_SCHEMA_VERSION_V3)
    role = _reply_suggestions()
    del role["contract"]
    payload["replySuggestions"] = role
    with pytest.raises(SplitPromptBundleError, match="replySuggestions fields differ"):
        parse_split_prompt_bundle(BUNDLE_REVISION, payload, "digest")


def test_v3_bundle_rejects_reply_suggestions_role_as_wrong_type() -> None:
    payload = _bundle_payload(SPLIT_PROMPT_BUNDLE_SCHEMA_VERSION_V3)
    payload["replySuggestions"] = "reply-suggester"
    with pytest.raises(SplitPromptBundleError, match="replySuggestions must be an object"):
        parse_split_prompt_bundle(BUNDLE_REVISION, payload, "digest")


# --- FREE_CHAT: null roles와 추천은 독립 --------------------------------------


def test_free_chat_bundle_with_reply_suggestions_parses() -> None:
    payload = _free_chat_bundle_payload(
        SPLIT_PROMPT_BUNDLE_SCHEMA_VERSION_V3, _reply_suggestions()
    )

    bundle = parse_split_prompt_bundle(FREE_CHAT_REVISION, payload, "digest")

    assert bundle.assessment is None
    assert bundle.final_dialogue is None
    assert bundle.reply_suggestions is not None
    assert bundle.reply_suggestions.response_schema_version == "reply-suggestions-v1"


def test_free_chat_bundle_without_reply_suggestions_parses() -> None:
    payload = _free_chat_bundle_payload(
        SPLIT_PROMPT_BUNDLE_SCHEMA_VERSION_V3, None
    )
    bundle = parse_split_prompt_bundle(FREE_CHAT_REVISION, payload, "digest")
    assert bundle.assessment is None
    assert bundle.final_dialogue is None
    assert bundle.reply_suggestions is None


# --- frame: optional replySuggestions block -----------------------------------


def test_v3_frame_parses_reply_suggestions_block() -> None:
    payload = _frame_payload(PROMPT_FRAME_SCHEMA_VERSION_V3)
    payload["replySuggestions"] = _reply_suggestion_frame_block()

    frame = parse_prompt_frame(FRAME_REVISION, payload, "digest")

    assert frame.schema_version == PROMPT_FRAME_SCHEMA_VERSION_V3
    assert frame.reply_suggestions == ReplySuggestionFrame(
        instruction=(
            "[REPLY_SUGGESTION_INSTRUCTION]\n"
            "사용자가 아래 캐릭터의 마지막 말에 답할 수 있도록 짧은 한국어 발화 세 개를 작성한다."
        ),
        input_policy_version="reply-suggestion-input-policy-v1",
    )


def test_v3_frame_without_reply_suggestions_block_parses() -> None:
    payload = _frame_payload(PROMPT_FRAME_SCHEMA_VERSION_V3)
    frame = parse_prompt_frame(FRAME_REVISION, payload, "digest")
    assert frame.reply_suggestions is None


def test_v3_frame_rejects_unknown_reply_suggestions_field() -> None:
    payload = _frame_payload(PROMPT_FRAME_SCHEMA_VERSION_V3)
    block = _reply_suggestion_frame_block()
    block["outputPolicyVersion"] = "reply-suggestion-output-policy-v1"
    payload["replySuggestions"] = block
    with pytest.raises(PromptFrameError, match="replySuggestions fields differ"):
        parse_prompt_frame(FRAME_REVISION, payload, "digest")


def test_v3_frame_rejects_missing_reply_suggestions_field() -> None:
    payload = _frame_payload(PROMPT_FRAME_SCHEMA_VERSION_V3)
    block = _reply_suggestion_frame_block()
    del block["inputPolicyVersion"]
    payload["replySuggestions"] = block
    with pytest.raises(PromptFrameError, match="replySuggestions fields differ"):
        parse_prompt_frame(FRAME_REVISION, payload, "digest")


def test_v3_frame_keeps_v2_writer_contract() -> None:
    payload = _frame_payload(PROMPT_FRAME_SCHEMA_VERSION_V3)
    del payload["writer"]["openingTurnBlock"]
    with pytest.raises(PromptFrameError, match="writer fields differ"):
        parse_prompt_frame(FRAME_REVISION, payload, "digest")


def test_reply_suggestions_instruction_rejects_unknown_placeholder() -> None:
    payload = _frame_payload(PROMPT_FRAME_SCHEMA_VERSION_V3)
    block = _reply_suggestion_frame_block()
    block["instruction"] = "[REPLY_SUGGESTION_INSTRUCTION]\n{character_name} {oops}"
    payload["replySuggestions"] = block
    with pytest.raises(PromptFrameError, match="replySuggestions.instruction.*oops"):
        parse_prompt_frame(FRAME_REVISION, payload, "digest")


# --- model config selection ---------------------------------------------------


def _selection(reply_suggester_revision: str | None = None) -> GenerationModelConfigSelection:
    return GenerationModelConfigSelection(
        dialogue_revision="dialogue-revision-v1",
        assessor_revision="assessor-revision-v1",
        final_revision="final-revision-v1",
        user_final_revision="user-final-revision-v1",
        reply_suggester_revision=reply_suggester_revision,
    )


def test_selection_without_reply_suggester_keeps_the_old_role_tuple() -> None:
    assert _selection().by_role() == (
        ("dialogue", "dialogue-revision-v1"),
        ("assessor", "assessor-revision-v1"),
        ("final", "final-revision-v1"),
        ("user_final", "user-final-revision-v1"),
    )


def test_selection_includes_reply_suggester_when_set() -> None:
    selection = _selection("reply-suggester-revision-v1")
    assert selection.by_role()[-1] == ("reply_suggester", "reply-suggester-revision-v1")
    assert len(selection.by_role()) == 5


def test_selection_rejects_blank_reply_suggester_revision() -> None:
    with pytest.raises(ValueError, match="non-empty"):
        _selection("   ")


def test_selection_keeps_four_positional_fields_for_old_callers() -> None:
    selection = GenerationModelConfigSelection(
        "dialogue-revision-v1",
        "assessor-revision-v1",
        "final-revision-v1",
        "user-final-revision-v1",
    )
    assert selection.reply_suggester_revision is None
