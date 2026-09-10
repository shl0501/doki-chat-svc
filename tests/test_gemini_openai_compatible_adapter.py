from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from relationship_quest_chat.adapters.content.local_registries import LocalModelConfigRegistry
from relationship_quest_chat.adapters.llm.gemini_openai_compatible import (
    GeminiOpenAICompatibleAuthorClient,
    GeminiPermanentAuthorError,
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
        id="gemini-response-1",
        model="gemini-3.6-flash-2026-07-21",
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


def _config():
    return LocalModelConfigRegistry(PROJECT_ROOT / "data" / "models").resolve(
        "writer-gemini-3-6-flash-low-v1"
    )


def _request() -> StructuredAuthorRequest:
    return StructuredAuthorRequest(
        messages=(ChatMessage(ChatRole.USER, "캐릭터의 다음 대사를 써."),),
        response_schema_version="core-turn-proposal-v1",
        response_schema=CORE_TURN_PROPOSAL_JSON_SCHEMA,
        model_config_version="writer-gemini-3-6-flash-low-v1",
    )


def _text_request() -> TextAuthorRequest:
    return TextAuthorRequest(
        messages=(ChatMessage(ChatRole.USER, "캐릭터의 다음 대사를 써."),),
        model_config_version="writer-gemini-3-6-flash-low-v1",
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


def test_gemini_adapter_preserves_message_wire_and_pins_low_effort() -> None:
    fake = FakeClient(_stream(_payload()))
    ticks = iter((1_000_000, 4_000_000, 11_000_000))
    client = GeminiOpenAICompatibleAuthorClient(
        config=_config(), client=fake, monotonic_ns=lambda: next(ticks)
    )

    completion = client.complete_structured(_request())

    call = fake.chat.completions.calls[0]
    assert call["model"] == "gemini-3.6-flash"
    assert call["reasoning_effort"] == "low"
    assert call["max_completion_tokens"] == 1200
    assert call["stream"] is True
    assert call["stream_options"] == {"include_usage": True}
    assert "temperature" not in call
    assert call["messages"] == [{"role": "user", "content": "캐릭터의 다음 대사를 써."}]
    response_format = call["response_format"]
    assert response_format["type"] == "json_schema"
    assert response_format["json_schema"]["strict"] is True
    wire_schema = response_format["json_schema"]["schema"]
    schema_version = wire_schema["properties"]["schemaVersion"]
    assert schema_version == {"enum": ["core-turn-proposal-v1"], "type": "string"}
    assert "uniqueItems" not in json.dumps(wire_schema)
    assert completion.provider == "google-gemini"
    assert completion.model == "gemini-3.6-flash-2026-07-21"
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


def test_gemini_adapter_forwards_raw_structured_text_deltas() -> None:
    fake = FakeClient(_stream(_payload()))
    client = GeminiOpenAICompatibleAuthorClient(config=_config(), client=fake)
    deltas: list[str] = []

    completion = client.complete_structured_stream(_request(), deltas.append)

    assert "".join(deltas) == json.dumps(_payload())
    assert completion.payload == _payload()


def test_langfuse_prompt_is_linked_only_for_instrumented_client() -> None:
    fake = FakeClient(_stream(_payload()))
    prompt = SimpleNamespace(name="relationship-quest/character-turn", version=1)
    client = GeminiOpenAICompatibleAuthorClient(
        config=_config(),
        client=fake,
        langfuse_instrumented=True,
        langfuse_prompt=prompt,
    )

    client.complete_structured(_request())

    call = fake.chat.completions.calls[0]
    assert call["langfuse_prompt"] is prompt
    assert call["name"] == "generate-character-turn"
    assert call["metadata"]["langfusePromptName"] == prompt.name
    assert call["metadata"]["langfusePromptVersion"] == prompt.version


def test_gemini_adapter_rejects_truncated_structured_output() -> None:
    client = GeminiOpenAICompatibleAuthorClient(
        config=_config(), client=FakeClient([_chunk("{"), _chunk(None, finish_reason="length")])
    )

    with pytest.raises(GeminiPermanentAuthorError, match="did not complete normally"):
        client.complete_structured(_request())


def test_gemini_adapter_rejects_stream_without_content_token() -> None:
    client = GeminiOpenAICompatibleAuthorClient(
        config=_config(),
        client=FakeClient([_chunk(""), _chunk(None, finish_reason="stop")]),
    )

    with pytest.raises(GeminiPermanentAuthorError, match="without structured output"):
        client.complete_structured(_request())


def test_structured_version_mismatch_is_rejected_before_schema_narrowing() -> None:
    client = GeminiOpenAICompatibleAuthorClient(config=_config(), client=FakeClient([]))

    class _ExplodesOnDeepcopy:
        def __deepcopy__(self, memo: dict) -> object:
            raise AssertionError("schema narrowing must not run before version validation")

    request = StructuredAuthorRequest(
        messages=(ChatMessage(ChatRole.USER, "캐릭터의 다음 대사를 써."),),
        response_schema_version="core-turn-proposal-v1",
        response_schema={"trap": _ExplodesOnDeepcopy()},
        model_config_version="some-other-model-config-version",
    )

    with pytest.raises(ValueError, match="model config versions differ"):
        client.complete_structured(request)


def test_complete_text_stream_omits_response_format_and_forwards_deltas() -> None:
    fake = FakeClient(
        [
            _chunk("안녕"),
            _chunk("하세요."),
            _chunk(None, finish_reason="stop"),
        ]
    )
    client = GeminiOpenAICompatibleAuthorClient(
        config=_config(),
        client=fake,
        langfuse_instrumented=True,
    )
    deltas: list[str] = []

    completion = client.complete_text_stream(_text_request(), on_text_delta=deltas.append)

    assert deltas == ["안녕", "하세요."]
    assert completion.text == "안녕하세요."
    assert completion.provider == "google-gemini"
    assert completion.streamed is True
    sent_kwargs = fake.chat.completions.calls[0]
    assert "response_format" not in sent_kwargs
    assert sent_kwargs["metadata"]["responseSchemaVersion"] == "character-dialogue-text-v1"


def test_complete_text_stream_rejects_empty_output() -> None:
    client = GeminiOpenAICompatibleAuthorClient(
        config=_config(),
        client=FakeClient([_chunk(""), _chunk(None, finish_reason="stop")]),
    )

    with pytest.raises(GeminiPermanentAuthorError):
        client.complete_text_stream(_text_request())
