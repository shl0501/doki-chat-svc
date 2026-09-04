from __future__ import annotations

import json
from pathlib import Path

import pytest

from relationship_quest_chat.domain.prompting.bundles import (
    SplitPromptBundleError,
    parse_split_prompt_bundle,
)

DATA = Path(__file__).resolve().parents[1] / "data"


def free_chat_bundle_payload() -> dict:
    return {
        "schemaVersion": "split-prompt-bundle-v2",
        "splitPromptBundleRevision": "test-video-call-r1",
        "frameRevision": "split-frame-r5-v12",
        "dialogue": {
            "promptVersion": "test-video-call-dialogue-writer-r1",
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
    }


def test_existing_bundle_has_no_turn_block_overrides() -> None:
    payload = json.loads(
        (DATA / "split_prompt_bundles" / "park-sera-date-hotel-lounge-r9.json").read_text("utf-8")
    )
    bundle = parse_split_prompt_bundle("park-sera-date-hotel-lounge-r9", payload, "d")
    assert bundle.dialogue.turn_block is None and bundle.dialogue.opening_block is None
    assert bundle.assessment is not None and bundle.final_dialogue is not None


def test_free_chat_bundle_parses_null_roles_and_turn_blocks() -> None:
    bundle = parse_split_prompt_bundle("test-video-call-r1", free_chat_bundle_payload(), "d")
    assert bundle.assessment is None and bundle.final_dialogue is None
    assert bundle.dialogue.turn_block.startswith("[FREE_CHAT_TURN]")
    assert bundle.dialogue.opening_block.startswith("[FREE_CHAT_OPENING_TURN]")


def test_null_roles_must_come_together() -> None:
    payload = free_chat_bundle_payload()
    payload["finalDialogue"] = json.loads(
        (DATA / "split_prompt_bundles" / "park-sera-date-hotel-lounge-r9.json").read_text("utf-8")
    )["finalDialogue"]
    with pytest.raises(
        SplitPromptBundleError,
        match="assessment and finalDialogue must both be null or both present",
    ):
        parse_split_prompt_bundle("test-video-call-r1", payload, "d")


def test_null_roles_are_v2_only() -> None:
    payload = free_chat_bundle_payload()
    payload["schemaVersion"] = "split-prompt-bundle-v1"
    del payload["frameRevision"]
    with pytest.raises(SplitPromptBundleError, match="null roles require split-prompt-bundle-v2"):
        parse_split_prompt_bundle("test-video-call-r1", payload, "d")


def test_turn_block_must_name_the_character() -> None:
    payload = free_chat_bundle_payload()
    payload["dialogue"]["turnBlock"] = "[FREE_CHAT_TURN]\n대사 한 턴만 쓴다."
    with pytest.raises(
        SplitPromptBundleError,
        match="dialogue.turnBlock must contain {character_name}",
    ):
        parse_split_prompt_bundle("test-video-call-r1", payload, "d")
