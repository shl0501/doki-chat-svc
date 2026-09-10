from __future__ import annotations

import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from relationship_quest_chat.adapters.content.local_registries import LocalModelConfigRegistry
from relationship_quest_chat.adapters.llm.openai_compatible_chat import (
    OpenAICompatibleChatAuthorClient,
    OpenAICompatibleChatPermanentAuthorError,
)
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.turn_proposal_validation import (
    CORE_TURN_PROPOSAL_JSON_SCHEMA,
)
from relationship_quest_chat.ports.author import StructuredAuthorRequest, TextAuthorRequest
from tests.support.paths import REPO_ROOT

PROJECT_ROOT = REPO_ROOT


class FakeCompletions:
    def __init__(self, response: object) -> None:
        self._response = response
        self.calls: list[dict[str, object]] = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return self._response


class FakeClient:
    def __init__(self, response: object) -> None:
        self.chat = SimpleNamespace(completions=FakeCompletions(response))


def _chunk(
    content: str | None = None,
    *,
    finish_reason: str | None = None,
    usage: object | None = None,
    refusal: str | None = None,
) -> object:
    choices = []
    if content is not None or finish_reason is not None or refusal is not None:
        choices = [
            SimpleNamespace(
                finish_reason=finish_reason,
                delta=SimpleNamespace(content=content, refusal=refusal),
            )
        ]
    return SimpleNamespace(
        id="openai-response-1",
        model="gpt-5.6-luna-2026-08-01",
        choices=choices,
        usage=usage,
    )


def _stream(payload: dict[str, object], *, finish_reason: str = "stop") -> list[object]:
    content = json.dumps(payload)
    split = len(content) // 2
    return [
        _chunk(""),
        _chunk(content[:split]),
        _chunk(content[split:]),
        _chunk(None, finish_reason=finish_reason),
        _chunk(
            usage=SimpleNamespace(
                model_dump=lambda: {
                    "prompt_tokens": 20,
                    "completion_tokens": 10,
                    "total_tokens": 30,
                }
            )
        ),
    ]


def _openai_config():
    return LocalModelConfigRegistry(PROJECT_ROOT / "data" / "models").resolve(
        "assessor-openai-gpt-5-6-luna-low-v1"
    )


def _xai_config():
    return LocalModelConfigRegistry(PROJECT_ROOT / "data" / "models").resolve(
        "assessor-xai-grok-4-5-v1"
    )


def _request(model_config_version: str) -> StructuredAuthorRequest:
    return StructuredAuthorRequest(
        messages=(ChatMessage(ChatRole.USER, "이 턴을 평가해."),),
        response_schema_version="core-turn-proposal-v1",
        response_schema=CORE_TURN_PROPOSAL_JSON_SCHEMA,
        model_config_version=model_config_version,
    )


def _text_request(model_config_version: str) -> TextAuthorRequest:
    return TextAuthorRequest(
        messages=(ChatMessage(ChatRole.USER, "캐릭터의 다음 대사를 써줘."),),
        model_config_version=model_config_version,
    )


def _payload() -> dict[str, object]:
    return {
        "schemaVersion": "core-turn-proposal-v1",
        "dialogue": "어떤 작품을 봤는데?",
        "assessment": {
            "impacts": [],
            "flagCandidates": [],
            "blockerCandidates": [],
            "meaningful": False,
        },
    }


def test_openai_adapter_preserves_wire_and_omits_temperature() -> None:
    config = _openai_config()
    fake = FakeClient(_stream(_payload()))
    ticks = iter((1_000_000, 4_000_000, 11_000_000))
    client = OpenAICompatibleChatAuthorClient(
        config=config, client=fake, monotonic_ns=lambda: next(ticks)
    )

    completion = client.complete_structured(_request(config.config_version))

    call = fake.chat.completions.calls[0]
    assert call["model"] == "gpt-5.6-luna"
    assert call["reasoning_effort"] == "low"
    assert call["max_completion_tokens"] == 1200
    assert call["stream"] is True
    assert call["stream_options"] == {"include_usage": True}
    assert "temperature" not in call
    assert call["messages"] == [{"role": "user", "content": "이 턴을 평가해."}]
    response_format = call["response_format"]
    assert response_format["type"] == "json_schema"
    assert response_format["json_schema"]["strict"] is True
    assert response_format["json_schema"]["schema"] == CORE_TURN_PROPOSAL_JSON_SCHEMA
    assert completion.provider == "openai"
    assert completion.model == "gpt-5.6-luna-2026-08-01"
    assert completion.payload == _payload()
    assert completion.usage == {
        "prompt_tokens": 20,
        "completion_tokens": 10,
        "total_tokens": 30,
        "input_tokens": 20,
        "output_tokens": 10,
    }
    assert completion.streamed is True
    assert completion.time_to_first_token_ms == 3
    assert completion.provider_latency_ms == 10


def test_xai_adapter_omits_reasoning_effort_when_none() -> None:
    config = _xai_config()
    fake = FakeClient(_stream(_payload()))
    client = OpenAICompatibleChatAuthorClient(config=config, client=fake)

    completion = client.complete_structured(_request(config.config_version))

    call = fake.chat.completions.calls[0]
    assert call["model"] == "grok-4.5"
    assert "reasoning_effort" not in call
    assert "temperature" not in call
    assert call["response_format"]["json_schema"]["strict"] is False
    assert completion.provider == "xai"


def test_adapter_sends_temperature_when_configured() -> None:
    config = replace(_openai_config(), temperature=0.7)
    fake = FakeClient(_stream(_payload()))
    client = OpenAICompatibleChatAuthorClient(config=config, client=fake)

    client.complete_structured(_request(config.config_version))

    call = fake.chat.completions.calls[0]
    assert call["temperature"] == 0.7


def test_openai_adapter_rejects_model_config_version_mismatch() -> None:
    config = _openai_config()
    fake = FakeClient(_stream(_payload()))
    client = OpenAICompatibleChatAuthorClient(config=config, client=fake)

    with pytest.raises(ValueError, match="model config versions differ"):
        client.complete_structured(_request("some-other-model-config-version"))


def test_openai_adapter_rejects_truncated_structured_output() -> None:
    client = OpenAICompatibleChatAuthorClient(
        config=_openai_config(),
        client=FakeClient([_chunk("{"), _chunk(None, finish_reason="length")]),
    )

    with pytest.raises(OpenAICompatibleChatPermanentAuthorError, match="did not complete normally"):
        client.complete_structured(_request("assessor-openai-gpt-5-6-luna-low-v1"))


def test_openai_adapter_rejects_stream_without_content_token() -> None:
    client = OpenAICompatibleChatAuthorClient(
        config=_openai_config(),
        client=FakeClient([_chunk(""), _chunk(None, finish_reason="stop")]),
    )

    with pytest.raises(OpenAICompatibleChatPermanentAuthorError, match="without structured output"):
        client.complete_structured(_request("assessor-openai-gpt-5-6-luna-low-v1"))


def test_complete_text_stream_omits_response_format_and_forwards_deltas() -> None:
    config = _openai_config()
    fake = FakeClient(
        [
            _chunk("안녕"),
            _chunk("하세요."),
            _chunk(None, finish_reason="stop"),
        ]
    )
    client = OpenAICompatibleChatAuthorClient(
        config=config,
        client=fake,
        langfuse_instrumented=True,
    )
    deltas: list[str] = []

    completion = client.complete_text_stream(
        _text_request(config.config_version), on_text_delta=deltas.append
    )

    assert deltas == ["안녕", "하세요."]
    assert completion.text == "안녕하세요."
    assert completion.provider == "openai"
    assert completion.streamed is True
    sent_kwargs = fake.chat.completions.calls[0]
    assert "response_format" not in sent_kwargs
    assert sent_kwargs["metadata"]["responseSchemaVersion"] == "character-dialogue-text-v1"


def test_complete_text_stream_rejects_empty_output() -> None:
    config = _openai_config()
    client = OpenAICompatibleChatAuthorClient(
        config=config,
        client=FakeClient([_chunk(""), _chunk(None, finish_reason="stop")]),
    )

    with pytest.raises(OpenAICompatibleChatPermanentAuthorError):
        client.complete_text_stream(_text_request(config.config_version))
