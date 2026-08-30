from __future__ import annotations

from pathlib import Path
from uuid import UUID

import pytest

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.storage.chapter_assets import resolve_run_chapter_runtime

DATA = Path(__file__).resolve().parents[1] / "data"

_CONTENT_REVISIONS = {
    "quest": "lee-seoyeon-quest-v5",
    "persona": "lee-seoyeon-r6",
    "relationship_profile": "lee-seoyeon-first-meeting-cafe-r1",
    "chapter_definition": "lee-seoyeon-first-meeting-cafe-v3",
    "chapter_asset": "lee-seoyeon-first-meeting-cafe-context-r1",
    "split_prompt_bundle": "lee-seoyeon-first-meeting-cafe-r2",
    "prompt_frame": "split-frame-r5-v9",
    "dialogue_model_config": "dialogue-gemini-3-6-flash-native-minimal-v1",
    "assessor_model_config": "assessor-gemini-3-6-flash-low-v1",
    "final_model_config": "final-dialogue-gemini-3-6-flash-minimal-v1",
}
_GENERATION_PINS = {
    "dialogue": {
        "prompt_version": "dialogue-v1",
        "response_schema_version": "dialogue-schema-v1",
        "validator_rule_set_version": None,
        "model_config_slot": "dialogue_model_config",
    },
    "assessor": {
        "prompt_version": "assessor-v1",
        "response_schema_version": "assessor-schema-v1",
        "validator_rule_set_version": "relationship-rules-v2",
        "model_config_slot": "assessor_model_config",
    },
    "final": {
        "prompt_version": "final-v1",
        "response_schema_version": "final-schema-v1",
        "validator_rule_set_version": None,
        "model_config_slot": "final_model_config",
    },
}
_CHAPTER_UID = UUID("74d2ca6b-83b0-4cc4-94c2-5d61e0962166")


def test_v2_run_selects_binding_by_pinned_definition_then_asserts_chapter_key() -> None:
    runtime = resolve_run_chapter_runtime(
        FileContentSource(DATA),
        chapter_uid=_CHAPTER_UID,
        chapter_key="LEE_SEOYEON_FIRST_MEETING_CAFE",
        content_revisions=_CONTENT_REVISIONS,
        content_pin_version=2,
        content_release_id="release-fixture",
        generation_pins=_GENERATION_PINS,
    )

    assert runtime.contract.chapter_key == "LEE_SEOYEON_FIRST_MEETING_CAFE"
    assert runtime.assets.chapter_key == "LEE_SEOYEON_FIRST_MEETING_CAFE"


def test_v2_run_rejects_authored_key_mismatch_after_pinned_definition_resolution() -> None:
    with pytest.raises(ValueError, match="authored chapter key differs"):
        resolve_run_chapter_runtime(
            FileContentSource(DATA),
            chapter_uid=_CHAPTER_UID,
            chapter_key="SAME_LOOKUP_MUST_NOT_BE_USED",
            content_revisions=_CONTENT_REVISIONS,
            content_pin_version=2,
            content_release_id="release-fixture",
            generation_pins=_GENERATION_PINS,
        )
