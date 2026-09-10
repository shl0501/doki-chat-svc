from __future__ import annotations

import pytest

from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.domain.chapter_output_contracts import (
    SplitOutputValidationError,
    TurnAssessmentValidator,
)
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet


def _assessment_payload(reason_code: str) -> dict:
    return {
        "schemaVersion": "turn-assessment-v1",
        "impacts": [
            {
                "axis": "ATTRACTION",
                "direction": "UP",
                "magnitude": "MEDIUM",
                "reasonCode": reason_code,
                "evidence": "오늘 반짝이던 얘기",
            }
        ],
        "flagCandidates": [],
        "blockerCandidates": [],
        "topicEventCandidates": [],
        "meaningful": True,
    }


def test_v2_rules_validator_accepts_new_reason_code() -> None:
    validator = TurnAssessmentValidator(RelationshipRuleSet.v2())
    assessment = validator.validate(
        _assessment_payload("SINCERE_COMPLIMENT"),
        user_message="오늘 반짝이던 얘기 너무 좋았어요",
        character_dialogue="감사해요, 그렇게 말해주시니 기분 좋네요.",
    )
    assert assessment is not None


def test_default_validator_rejects_new_reason_code() -> None:
    validator = TurnAssessmentValidator()
    with pytest.raises(SplitOutputValidationError):
        validator.validate(
            _assessment_payload("SINCERE_COMPLIMENT"),
            user_message="오늘 반짝이던 얘기 너무 좋았어요",
            character_dialogue="감사해요.",
        )


def test_runtime_accepts_relationship_rules_injection() -> None:
    runtime = ChapterRuntime(relationship_rules=RelationshipRuleSet.v2())
    assert runtime is not None
