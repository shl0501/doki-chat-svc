from __future__ import annotations

import asyncio
from types import SimpleNamespace

import httpx
import pytest
from google.auth import exceptions as google_auth_exceptions
from google.genai import errors

from relationship_quest_chat.adapters.content.local_registries import LocalModelConfigRegistry
from relationship_quest_chat.adapters.llm.gemini_native import (
    GeminiNativeAuthorError,
    GeminiNativePermanentAuthorError,
    GeminiNativeTextAuthorClient,
)
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.ports import author as author_ports
from relationship_quest_chat.ports.author import (
    AsyncStructuredAuthorClient,
    AuthorClientError,
    StructuredAuthorRequest,
    TextAuthorRequest,
)
from tests.support.paths import REPO_ROOT

PROJECT_ROOT = REPO_ROOT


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


class FakeAsyncStream:
    def __init__(self, chunks: list[object]) -> None:
        self._iterator = iter(chunks)
        self.closed = False

    def __aiter__(self):
        return self

    async def __anext__(self):
        try:
            return next(self._iterator)
        except StopIteration as error:
            raise StopAsyncIteration from error

    async def aclose(self) -> None:
        self.closed = True


class FakeAsyncModels:
    def __init__(self, stream: object) -> None:
        self.stream = stream
        self.calls: list[dict[str, object]] = []

    async def generate_content_stream(self, **kwargs):
        self.calls.append(kwargs)
        return self.stream


class FakeAsyncClient(FakeClient):
    def __init__(self, chunks: list[object]) -> None:
        super().__init__([])
        self.async_stream = FakeAsyncStream(chunks)
        self.aio = SimpleNamespace(models=FakeAsyncModels(self.async_stream))


class BlockingAsyncStream:
    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.closed = False

    def __aiter__(self):
        return self

    async def __anext__(self):
        self.started.set()
        await asyncio.Future()

    async def aclose(self) -> None:
        self.closed = True


class BlockingAsyncClient(FakeClient):
    def __init__(self) -> None:
        super().__init__([])
        self.async_stream = BlockingAsyncStream()
        self.aio = SimpleNamespace(models=FakeAsyncModels(self.async_stream))


class FakeGeneration:
    def __init__(self) -> None:
        self.updates: list[dict[str, object]] = []
        self.exits: list[tuple[object, object, object]] = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback) -> bool:
        self.exits.append((exc_type, exc, traceback))
        return False

    def update(self, **kwargs) -> None:
        self.updates.append(kwargs)


class FakeLangfuseClient:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []
        self.generation = FakeGeneration()

    def start_as_current_observation(self, **kwargs):
        self.calls.append(kwargs)
        return self.generation


class _IterationFailure:
    def __init__(self, error: Exception) -> None:
        self._error = error

    def __iter__(self):
        return self

    def __next__(self):
        raise self._error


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


def _structured_request() -> StructuredAuthorRequest:
    return StructuredAuthorRequest(
        messages=(
            ChatMessage(ChatRole.SYSTEM, "문장을 다듬으세요."),
            ChatMessage(ChatRole.USER, '{"초안":"안녕하세요."}'),
        ),
        response_schema_version="spoken-dialogue-edit-v1",
        response_schema={
            "type": "object",
            "properties": {
                "sentences": {"type": "array", "items": {"type": "string"}}
            },
            "required": ["sentences"],
            "additionalProperties": False,
        },
        model_config_version=_config().config_version,
        operation_name="edit-character-dialogue",
        metadata=(("promptHash", "abc123"),),
    )


def test_author_ports_expose_runtime_checkable_async_structured_capability() -> None:
    protocol = getattr(author_ports, "AsyncStructuredAuthorClient", None)

    assert protocol is not None
    assert getattr(protocol, "_is_runtime_protocol", False) is True


def test_native_adapter_structured_sync_sets_schema_and_parses_answer_parts() -> None:
    fake = FakeClient(
        [
            _chunk(_part("내부 생각", thought=True)),
            _chunk(_part('{"sentences":[')),
            _chunk(
                _part('"안녕하세요."]}'),
                usage=_usage(28, 8, 36),
                finish_reason="STOP",
            ),
        ]
    )
    client = GeminiNativeTextAuthorClient(config=_config(), client=fake)

    completion = client.complete_structured(_structured_request())

    assert completion.payload == {"sentences": ["안녕하세요."]}
    assert completion.provider == "google-gemini"
    assert completion.model == "gemini-3.6-flash"
    assert completion.usage == {
        "input_tokens": 28,
        "output_tokens": 8,
        "total_tokens": 36,
    }
    assert completion.streamed is True
    assert completion.endpoint == "generate-content"
    assert completion.chunk_count == 2
    call = fake.models.calls[0]
    assert call["model"] == "gemini-3.6-flash"
    assert call["config"].max_output_tokens == 600
    assert call["config"].thinking_config.thinking_level.value == "MINIMAL"
    assert call["config"].response_mime_type == "application/json"
    assert call["config"].response_json_schema == _structured_request().response_schema


@pytest.mark.parametrize("output", ("{broken", '["not", "an object"]'))
def test_native_adapter_structured_rejects_invalid_json_object(output: str) -> None:
    client = GeminiNativeTextAuthorClient(
        config=_config(),
        client=FakeClient([_answer_chunk(output, finish_reason="STOP")]),
    )

    with pytest.raises(AuthorClientError):
        client.complete_structured(_structured_request())


def test_native_adapter_structured_async_parses_payload_and_closes_stream() -> None:
    fake = FakeAsyncClient(
        [
            _chunk(_part("숨은 생각", thought=True)),
            _chunk(_part('{"sentences":["반가워요."]}'), finish_reason="STOP"),
        ]
    )
    client = GeminiNativeTextAuthorClient(config=_config(), client=fake)

    completion = asyncio.run(client.complete_structured_async(_structured_request()))

    assert isinstance(client, AsyncStructuredAuthorClient)
    assert completion.payload == {"sentences": ["반가워요."]}
    assert completion.endpoint == "generate-content"
    assert completion.chunk_count == 1
    assert fake.async_stream.closed is True
    call = fake.aio.models.calls[0]
    assert call["model"] == "gemini-3.6-flash"
    assert call["config"].response_mime_type == "application/json"
    assert call["config"].response_json_schema == _structured_request().response_schema


def test_native_adapter_structured_async_cancellation_closes_provider_stream() -> None:
    fake = BlockingAsyncClient()
    client = GeminiNativeTextAuthorClient(config=_config(), client=fake)

    async def cancel_in_flight_request() -> None:
        task = asyncio.create_task(client.complete_structured_async(_structured_request()))
        await fake.async_stream.started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(cancel_in_flight_request())

    assert fake.async_stream.closed is True


def test_native_adapter_structured_async_reports_malformed_json_to_trace_context() -> None:
    fake_langfuse = FakeLangfuseClient()
    client = GeminiNativeTextAuthorClient(
        config=_config(),
        client=FakeAsyncClient([_answer_chunk("{broken", finish_reason="STOP")]),
        langfuse_client=fake_langfuse,
    )

    with pytest.raises(GeminiNativePermanentAuthorError) as raised:
        asyncio.run(client.complete_structured_async(_structured_request()))

    [(exc_type, error, traceback)] = fake_langfuse.generation.exits
    assert exc_type is GeminiNativePermanentAuthorError
    assert error is raised.value
    assert traceback is not None


def test_native_adapter_structured_async_success_inside_except_closes_trace_normally() -> None:
    fake_langfuse = FakeLangfuseClient()
    client = GeminiNativeTextAuthorClient(
        config=_config(),
        client=FakeAsyncClient(
            [_answer_chunk('{"sentences":["괜찮아요."]}', finish_reason="STOP")]
        ),
        langfuse_client=fake_langfuse,
    )

    async def complete_inside_except() -> None:
        try:
            raise ValueError("outer handled failure")
        except ValueError:
            completion = await client.complete_structured_async(_structured_request())
            assert completion.payload == {"sentences": ["괜찮아요."]}

    asyncio.run(complete_inside_except())

    assert fake_langfuse.generation.exits == [(None, None, None)]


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
    assert call["config"].automatic_function_calling.disable is True
    assert call["config"].response_mime_type is None
    assert call["config"].response_json_schema is None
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


def test_native_adapter_records_manual_langfuse_generation() -> None:
    fake_provider = FakeClient(
        [_chunk(_part("반가워요."), usage=_usage(20, 5, 25), finish_reason="STOP")]
    )
    fake_langfuse = FakeLangfuseClient()
    ticks = iter((0, 12_000_000, 34_000_000))
    client = GeminiNativeTextAuthorClient(
        config=_config(),
        client=fake_provider,
        langfuse_client=fake_langfuse,
        monotonic_ns=lambda: next(ticks),
    )

    completion = client.complete_text_stream(_request())

    assert completion.text == "반가워요."
    assert fake_langfuse.calls == [
        {
            "name": "generate-character-dialogue",
            "as_type": "generation",
            "input": [{"role": "user", "content": "오늘은 어때요?"}],
            "model": "gemini-3.6-flash",
            "model_parameters": {
                "max_output_tokens": 600,
                "reasoning_effort": "minimal",
            },
            "metadata": {
                "provider": "google-gemini",
                "endpoint": "generate-content",
                "modelConfigVersion": "dialogue-gemini-3-6-flash-native-minimal-v1",
            },
        }
    ]
    assert fake_langfuse.generation.updates == [
        {
            "output": "반가워요.",
            "usage_details": {
                "input_tokens": 20,
                "output_tokens": 5,
                "total_tokens": 25,
            },
            "metadata": {
                "streamed": True,
                "chunkCount": 1,
                "timeToFirstTokenMs": 12,
                "providerLatencyMs": 34,
            },
        }
    ]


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
    assert raised.value.status_code == status
    assert provider_message not in str(raised.value)
    assert "PROVIDER_STATUS" not in str(raised.value)


@pytest.mark.parametrize(
    "transport_error",
    (
        httpx.ConnectError("private connection details"),
        httpx.TimeoutException("private timeout details"),
        google_auth_exceptions.TransportError("private auth transport details"),
    ),
)
def test_native_adapter_maps_creation_transport_failures_to_retryable_contextual_errors(
    transport_error: Exception,
) -> None:
    client = GeminiNativeTextAuthorClient(
        config=_config(),
        client=FakeClient([], error=transport_error),
    )

    with pytest.raises(GeminiNativeAuthorError) as raised:
        client.complete_text_stream(_request())

    assert type(raised.value) is GeminiNativeAuthorError
    assert raised.value.provider == "google-gemini"
    assert raised.value.endpoint == "generate-content"
    assert "private" not in str(raised.value)


@pytest.mark.parametrize(
    ("status", "expected_type"),
    (
        (429, GeminiNativeAuthorError),
        (500, GeminiNativeAuthorError),
        (400, GeminiNativePermanentAuthorError),
    ),
)
def test_native_adapter_maps_iteration_api_failures_by_status(
    status: int,
    expected_type: type[GeminiNativeAuthorError],
) -> None:
    error = errors.APIError(status, {"error": {"message": "private body"}})
    client = GeminiNativeTextAuthorClient(
        config=_config(),
        client=FakeClient(_IterationFailure(error)),
    )

    with pytest.raises(expected_type) as raised:
        client.complete_text_stream(_request())

    assert raised.value.provider == "google-gemini"
    assert raised.value.endpoint == "generate-content"
    assert raised.value.status_code == status
    assert "private body" not in str(raised.value)


@pytest.mark.parametrize(
    "transport_error",
    (
        httpx.ReadError("private read details"),
        google_auth_exceptions.TransportError("private iteration details"),
    ),
)
def test_native_adapter_maps_iteration_transport_failures_to_retryable_errors(
    transport_error: Exception,
) -> None:
    client = GeminiNativeTextAuthorClient(
        config=_config(),
        client=FakeClient(_IterationFailure(transport_error)),
    )

    with pytest.raises(GeminiNativeAuthorError) as raised:
        client.complete_text_stream(_request())

    assert type(raised.value) is GeminiNativeAuthorError
    assert raised.value.provider == "google-gemini"
    assert raised.value.endpoint == "generate-content"
    assert "private" not in str(raised.value)


def test_native_adapter_passes_callback_application_errors_through_unchanged() -> None:
    callback_error = RuntimeError("private callback details")
    client = GeminiNativeTextAuthorClient(
        config=_config(),
        client=FakeClient([_answer_chunk("반가워요.", finish_reason="STOP")]),
    )

    def fail_callback(_text: str) -> None:
        raise callback_error

    with pytest.raises(RuntimeError) as raised:
        client.complete_text_stream(_request(), fail_callback)

    assert raised.value is callback_error
    assert str(raised.value) == "private callback details"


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
