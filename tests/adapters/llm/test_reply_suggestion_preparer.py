import json
from dataclasses import replace
from types import SimpleNamespace as N

import pytest

from relationship_quest_chat.adapters.llm.reply_suggestions import (
    EnvReplySuggestionPreparer,
    render_reply_suggestion_request,
)
from relationship_quest_chat.domain.relationship.affinity import AffinityCategory, AffinityGate
from relationship_quest_chat.ports.reply_suggestion_repository import ReplySuggestionSource


def source(*, gated=True):
    role = N(
        prompt_version="prompt-v1", model_config_revision="model-v1", contract="장면을 지킨다."
    )
    frame = N(
        reply_suggestions=N(instruction="세 답변을 작성한다.", input_policy_version="input-v1"),
        assessment=N(reason_semantics="RESPECTFUL_CURIOSITY: 상대에게 관심을 보이는 질문"),
    )
    gate = AffinityGate(50, {cat: 10000 for cat in AffinityCategory}, "affinity-rules-v1")
    assets = N(
        scene_facts=("카페에 앉아 있다.",),
        relationship_canon=(),
        scene_boundaries=("모르는 취향을 꾸미지 않는다.",),
    )
    content = N(
        ref=N(generation_profile_version_id=9),
        generation=N(
            prompt_frame=frame,
            model_configs={
                "reply_suggester": N(config_version="model-v1", api_key_env="TEST_SUGGESTION_KEY")
            },
        ),
        chapter=N(
            prompt_bundle=role,
            definition=N(gate=N(affinity=gate) if gated else None, entry_stage=N(value="STRANGER")),
            assets_for=lambda background: assets,
        ),
        character=N(
            name="서연",
            persona=N(
                expression=N(voice=("차분하게 말한다.",)), canon=N(facts=("SECRET_PRIVATE",))
            ),
        ),
    )
    content.chapter.prompt_bundle = N(reply_suggestions=role)
    return ReplySuggestionSource(
        content,
        "ko",
        "어떤 이야기가 좋아요?",
        None,
        recent_pairs=(("지난 사용자", "지난 캐릭터"),),
        reason_codes_by_turn=(frozenset({"RESPECTFUL_CURIOSITY"}),),
        assessed_through_turn=1,
    )


def test_render_uses_pins_and_actual_affinity_rules_without_private_persona():
    result = render_reply_suggestion_request(source(), 2)
    assert result.pins.generation_profile_version_id == 9
    assert result.request.operation_name == "generate-reply-suggestions"
    body = json.loads(result.request.messages[1].content)
    assert body["scoring"]["codes"]["RESPECTFUL_CURIOSITY"]["nextNoveltyBasisPoints"] == 7000
    assert body["scoring"]["categoryRemaining"]["INTEREST"] == 30
    assert body["scoring"]["assessedThroughTurn"] == 1
    assert "SECRET_PRIVATE" not in str(result.request)
    assert result.forbidden_codes


def test_free_chat_has_no_scoring_and_preserves_current_response():
    result = render_reply_suggestion_request(source(gated=False), 0)
    body = json.loads(result.request.messages[1].content)
    assert "scoring" not in body
    assert body["current"]["character"] == "어떤 이야기가 좋아요?"


def test_oversize_current_response_fails_without_provider_or_truncation():
    result = render_reply_suggestion_request(replace(source(), character_reply="가" * 13000), 0)
    assert result.failure_code == "CONTEXT_TOO_LARGE"
    assert result.client is None


def test_missing_key_is_persistable_and_does_not_build_client(monkeypatch):
    monkeypatch.delenv("TEST_SUGGESTION_KEY", raising=False)
    preparer = EnvReplySuggestionPreparer(builder=lambda **_: pytest.fail("must be lazy"))
    assert preparer(source(), 0).failure_code == "PROVIDER_UNAVAILABLE"
