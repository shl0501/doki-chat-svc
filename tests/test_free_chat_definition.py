"""FREE_CHAT 챕터 정의 — 값 부재로 표현되는 통화 계약."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from relationship_quest_chat.domain.chapter.definitions import (
    ChapterDefinitionError,
    ChapterMode,
    parse_chapter_definition,
)
from relationship_quest_chat.domain.relationship.models import Stage

DATA = Path(__file__).resolve().parents[1] / "data"


def _ch3_payload() -> dict:
    return json.loads(
        (DATA / "chapter_definitions" / "park-sera-date-hotel-lounge-v11.json").read_text(
            encoding="utf-8"
        )
    )


def free_chat_payload() -> dict:
    return {
        "schemaVersion": "chapter-definition-v2",
        "chapterRevision": "test-video-call-v1",
        "chapterId": "TEST_VIDEO_CALL",
        "display": {
            "title": "영상통화",
            "goalSummary": "연인이 된 뒤 자유롭게 통화한다",
            "inputHint": "메시지를 입력하세요",
            "kernelReady": True,
        },
        "scene": {
            "sceneKey": "TEST_VIDEO_CALL",
            "chapterAssetRevision": "test-video-call-lounge-context-r1",
            "activityRevision": None,
            "meetingContexts": {},
            "backgrounds": {
                "CLUB": "test-video-call-club-context-r1",
                "HOTEL_LOUNGE": "test-video-call-lounge-context-r1",
            },
        },
        "runtime": {
            "mode": "FREE_CHAT",
            "entryStage": "DATING",
            "targetStage": "DATING",
            "initialState": None,
            "dialoguePolicyId": "free-chat-v1",
            "terminalAction": None,
            "gate": None,
            "completionEvents": [],
            "settlementRuleSetVersion": None,
            "metricCatalogVersion": None,
        },
        "splitPromptBundleRevision": "test-video-call-r1",
    }


def test_existing_definition_defaults_to_chapter_mode() -> None:
    definition = parse_chapter_definition(
        "park-sera-date-hotel-lounge-v11", _ch3_payload(), "digest"
    )
    assert definition.mode is ChapterMode.CHAPTER
    assert definition.turn_limit == 10
    assert definition.terminal is not None and definition.gate is not None
    assert definition.scene.backgrounds == ()
    contract = definition.to_contract(starting_relationship_canon=())
    assert contract.mode is ChapterMode.CHAPTER
    assert contract.turn_limit == 10 and contract.gate_table is not None


def test_free_chat_definition_has_no_budget_terminal_or_gate() -> None:
    definition = parse_chapter_definition("test-video-call-v1", free_chat_payload(), "digest")
    assert definition.mode is ChapterMode.FREE_CHAT
    assert definition.turn_limit is None
    assert definition.terminal is None and definition.gate is None
    assert definition.settlement_rule_set_version is None
    assert definition.entry_stage is Stage.DATING
    assert definition.initial_state.stage is Stage.DATING
    assert definition.scene.background_asset_revision("CLUB") == "test-video-call-club-context-r1"
    contract = definition.to_contract(starting_relationship_canon=())
    assert contract.mode is ChapterMode.FREE_CHAT
    assert contract.turn_limit is None
    assert contract.terminal_action is None and contract.gate_table is None
    assert contract.completion_events == ()


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        (
            "terminalAction",
            {"type": "USER_CONFESS"},
            "FREE_CHAT requires runtime.terminalAction",
        ),
        ("gate", {}, "FREE_CHAT requires runtime.gate"),
        (
            "initialState",
            {"familiarity": 1, "trust": 1, "comfort": 1, "attraction": 1},
            "FREE_CHAT requires runtime.initialState",
        ),
        (
            "settlementRuleSetVersion",
            "x",
            "FREE_CHAT requires runtime.settlementRuleSetVersion",
        ),
        ("completionEvents", ["X"], "FREE_CHAT requires runtime.completionEvents"),
    ],
)
def test_free_chat_rejects_present_settlement_fields(field, value, message) -> None:
    payload = free_chat_payload()
    payload["runtime"][field] = value
    with pytest.raises(ChapterDefinitionError, match=message):
        parse_chapter_definition("test-video-call-v1", payload, "digest")


def test_free_chat_requires_backgrounds_containing_the_default_asset() -> None:
    payload = free_chat_payload()
    payload["scene"]["backgrounds"] = {"CLUB": "test-video-call-club-context-r1"}
    with pytest.raises(
        ChapterDefinitionError, match="chapterAssetRevision must be one of scene.backgrounds"
    ):
        parse_chapter_definition("test-video-call-v1", payload, "digest")
    payload["scene"]["backgrounds"] = {}
    with pytest.raises(ChapterDefinitionError, match="FREE_CHAT requires scene.backgrounds"):
        parse_chapter_definition("test-video-call-v1", payload, "digest")


def test_chapter_mode_rejects_backgrounds_and_null_gate() -> None:
    payload = _ch3_payload()
    payload["scene"]["backgrounds"] = {"X": "y"}
    with pytest.raises(ChapterDefinitionError, match="scene.backgrounds is FREE_CHAT only"):
        parse_chapter_definition("park-sera-date-hotel-lounge-v11", payload, "digest")
    payload = _ch3_payload()
    payload["runtime"]["gate"] = None
    with pytest.raises(ChapterDefinitionError, match="runtime.gate"):
        parse_chapter_definition("park-sera-date-hotel-lounge-v11", payload, "digest")


def test_chapter_mode_rejects_empty_backgrounds_dict() -> None:
    payload = _ch3_payload()
    payload["scene"]["backgrounds"] = {}
    with pytest.raises(ChapterDefinitionError, match="scene.backgrounds is FREE_CHAT only"):
        parse_chapter_definition("park-sera-date-hotel-lounge-v11", payload, "digest")


def test_unknown_background_key_is_an_error() -> None:
    definition = parse_chapter_definition("test-video-call-v1", free_chat_payload(), "digest")
    with pytest.raises(ChapterDefinitionError, match="unsupported background: BEACH"):
        definition.scene.background_asset_revision("BEACH")
