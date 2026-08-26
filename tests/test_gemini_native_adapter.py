from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from google.genai import errors

from relationship_quest_chat.adapters.content.local_registries import LocalModelConfigRegistry
from relationship_quest_chat.adapters.llm.gemini_native import (
    GeminiNativeAuthorError,
    GeminiNativePermanentAuthorError,
    GeminiNativeTextAuthorClient,
)
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.ports.author import TextAuthorRequest

PROJECT_ROOT = Path(__file__).parents[1]


class FakeModels:
    def __init__(self, chunks: list[object], error: Exception | None = None) -> None:
        self.chunks = chunks
        self.error = error
        self.calls: list[dict[str, object]] = []

    def generate_content_stream(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return iter(self.chunks)


class FakeClient:
    def __init__(self, chunks: list[object], error: Exception | None = None) -> None:
        self.models = FakeModels(chunks, error=error)


def _part(text: str | None = None, *, thought: bool = False) -> object:
    return SimpleNamespace(text=text, thought=thought)


def _chunk(
    *parts: object,
    usage: object | None = None,
    finish_reason: str | None = None,
) -> object:
    candidates = [
        SimpleNamespace(
            content=SimpleNamespace(parts=list(parts)),
            finish_reason=finish_reason,
        )
    ]
    return SimpleNamespace(candidates=candidates, usage_metadata=usage)


def _answer_chunk(text: str, *, finish_reason: str | None = None) -> object:
    return _chunk(_part(text), finish_reason=finish_reason)


def _usage(input_tokens: int, output_tokens: int, total_tokens: int) -> object:
    return SimpleNamespace(
        prompt_token_count=input_tokens,
        candidates_token_count=output_tokens,
        total_token_count=total_tokens,
    )


def _config():
    return LocalModelConfigRegistry(PROJECT_ROOT / "data" / "models").resolve(
        "dialogue-gemini-3-6-flash-native-minimal-v1"
    )


def _request(
    messages: tuple[ChatMessage, ...] | None = None,
    *,
    model_config_version: str | None = None,
) -> TextAuthorRequest:
    return TextAuthorRequest(
        messages=messages
        or (ChatMessage(ChatRole.USER, "오늘은 어때요?"),),
        model_config_version=model_config_version or _config().config_version,
    )


def test_native_adapter_maps_system_history_and_minimal_thinking() -> None:
    fake = FakeClient([_answer_chunk("안녕하세요.", finish_reason="STOP")])
    client = GeminiNativeTextAuthorClient(config=_config(), client=fake)
    request = TextAuthorRequest(
        messages=(
            ChatMessage(ChatRole.SYSTEM, "캐릭터로 답하세요."),
            ChatMessage(ChatRole.USER, "안녕"),
            ChatMessage(ChatRole.ASSISTANT, "반가워요."),
            ChatMessage(ChatRole.USER, "오늘 어때요?"),
        ),
        model_config_version=_config().config_version,
    )

    client.complete_text_stream(request)

    call = fake.models.calls[0]
    assert call["model"] == "gemini-3.6-flash"
    assert call["config"].max_output_tokens == 600
    assert call["config"].thinking_config.thinking_level.value == "MINIMAL"
    assert call["config"].system_instruction == "캐릭터로 답하세요."
    assert [content.role for content in call["contents"]] == ["user", "model", "user"]
    assert [content.parts[0].text for content in call["contents"]] == [
        "안녕",
        "반가워요.",
        "오늘 어때요?",
    ]


def test_native_adapter_forwards_only_answer_parts_in_provider_order() -> None:
    fake = FakeClient(
        [
            _chunk(_part("숨은 생각", thought=True)),
            _chunk(_part("")),
            _chunk(_part("반")),
            _chunk(_part("가워요."), usage=_usage(20, 5, 25), finish_reason="STOP"),
        ]
    )
    ticks = iter((0, 900_000_000, 1_050_000_000))
    deltas: list[str] = []
    client = GeminiNativeTextAuthorClient(
        config=_config(), client=fake, monotonic_ns=lambda: next(ticks)
    )

    completion = client.complete_text_stream(_request(), deltas.append)

    assert deltas == ["반", "가워요."]
    assert completion.text == "반가워요."
    assert completion.endpoint == "generate-content"
    assert completion.chunk_count == 2
    assert completion.time_to_first_token_ms == 900
    assert completion.provider_latency_ms == 1050
    assert completion.usage == {
        "input_tokens": 20,
        "output_tokens": 5,
        "total_tokens": 25,
    }


@pytest.mark.parametrize("finish_reason", ["MAX_TOKENS", "SAFETY", "BLOCKLIST"])
def test_native_adapter_rejects_non_stop_finish_reason(finish_reason: str) -> None:
    client = GeminiNativeTextAuthorClient(
        config=_config(),
        client=FakeClient([_answer_chunk("일부", finish_reason=finish_reason)]),
    )

    with pytest.raises(GeminiNativePermanentAuthorError) as raised:
        client.complete_text_stream(_request())

    assert raised.value.provider == "google-gemini"
    assert raised.value.endpoint == "generate-content"


def test_native_adapter_rejects_empty_answer() -> None:
    client = GeminiNativeTextAuthorClient(
        config=_config(),
        client=FakeClient([_chunk(_part("생각", thought=True), finish_reason="STOP")]),
    )

    with pytest.raises(GeminiNativePermanentAuthorError, match="without text output") as raised:
        client.complete_text_stream(_request())

    assert raised.value.provider == "google-gemini"
    assert raised.value.endpoint == "generate-content"


def test_native_adapter_rejects_model_config_mismatch_before_sdk_invocation() -> None:
    fake = FakeClient([])
    client = GeminiNativeTextAuthorClient(config=_config(), client=fake)

    with pytest.raises(ValueError, match="model config versions differ"):
        client.complete_text_stream(
            _request(model_config_version="some-other-model-config-version")
        )

    assert fake.models.calls == []


@pytest.mark.parametrize(
    ("status", "expected_type"),
    [
        (429, GeminiNativeAuthorError),
        (500, GeminiNativeAuthorError),
        (503, GeminiNativeAuthorError),
        (400, GeminiNativePermanentAuthorError),
        (401, GeminiNativePermanentAuthorError),
        (404, GeminiNativePermanentAuthorError),
    ],
)
def test_native_adapter_maps_api_errors_without_copying_provider_details(
    status: int, expected_type: type[GeminiNativeAuthorError]
) -> None:
    provider_message = "provider body contains prompt and secret"
    provider_error = errors.APIError(
        status,
        {"error": {"status": "PROVIDER_STATUS", "message": provider_message}},
    )
    client = GeminiNativeTextAuthorClient(
        config=_config(), client=FakeClient([], error=provider_error)
    )

    with pytest.raises(expected_type) as raised:
        client.complete_text_stream(_request())

    assert raised.value.provider == "google-gemini"
    assert raised.value.endpoint == "generate-content"
    assert provider_message not in str(raised.value)
    assert "PROVIDER_STATUS" not in str(raised.value)


def test_native_adapter_requires_native_gemini_config() -> None:
    config = _config()

    with pytest.raises(ValueError, match="native Gemini config"):
        GeminiNativeTextAuthorClient(
            config=config.__class__(
                config_version=config.config_version,
                provider="openai",
                endpoint=config.endpoint,
                base_url=config.base_url,
                api_key_env=config.api_key_env,
                model=config.model,
                reasoning_effort=config.reasoning_effort,
                temperature=config.temperature,
                max_output_tokens=config.max_output_tokens,
                timeout_seconds=config.timeout_seconds,
                max_retries=config.max_retries,
                store=config.store,
                source_digest=config.source_digest,
            ),
            client=FakeClient([]),
        )
