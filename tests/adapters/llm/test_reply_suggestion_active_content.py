"""실제 발행 콘텐츠의 추천 입력 크기와 FREE_CHAT 분리를 검증한다."""

import json

import pytest

from relationship_quest_chat.domain.reply_suggestions import REPLY_SUGGESTIONS_SCHEMA
from tests.support.served_wire import recommendation_wire, served_chapters


@pytest.mark.parametrize("character_uid,chapter_uid", served_chapters())
def test_active_ko_recommendation_wire_fits_budget(character_uid, chapter_uid):
    prepared = recommendation_wire(character_uid, chapter_uid)
    assert prepared is not None
    assert prepared.failure_code is None
    assert prepared.request.response_schema == REPLY_SUGGESTIONS_SCHEMA
    assert prepared.pins.model_config_revision == (
        "reply-suggester-gemini-3-5-flash-lite-native-minimal-v1"
    )
    assert sum(len(message.content) for message in prepared.request.messages) <= 12000
    body = json.loads(prepared.request.messages[1].content)
    assert body["current"]["character"] == "저도 반가워요."
    if body.get("scoring", {}).get("rulesVersion") == "affinity-rules-v2":
        assert not prepared.forbidden_codes
    else:
        assert bool(prepared.forbidden_codes) == ("scoring" in body)
