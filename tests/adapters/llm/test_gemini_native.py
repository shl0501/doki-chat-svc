from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from google.auth import exceptions as google_auth_exceptions
from google.genai import errors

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
from tests.support.llm_fakes import (
    GeminiBlockingAsyncClient,
    GeminiFakeAsyncClient,
    GeminiFakeClient,
    gemini_answer_chunk,
    gemini_chunk,
    gemini_native_config,
    gemini_part,
    gemini_text_request,
    gemini_usage,
)
from tests.support.paths import REPO_ROOT

PROJECT_ROOT = REPO_ROOT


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
        model_config_version=gemini_native_config().config_version,
        operation_name="edit-character-dialogue",
        metadata=(("promptHash", "abc123"),),
    )


def test_author_ports_expose_runtime_checkable_async_structured_capability() -> None:
    protocol = getattr(author_ports, "AsyncStructuredAuthorClient", None)

    assert protocol is not None
    assert getattr(protocol, "_is_runtime_protocol", False) is True


def test_native_adapter_structured_sync_sets_schema_and_parses_answer_parts() -> None:
    fake = GeminiFakeClient(
        [
            gemini_chunk(gemini_part("내부 생각", thought=True)),
            gemini_chunk(gemini_part('{"sentences":[')),
            gemini_chunk(
                gemini_part('"안녕하세요."]}'),
                usage=gemini_usage(28, 8, 36),
                finish_reason="STOP",
            ),
        ]
    )
    client = GeminiNativeTextAuthorClient(config=gemini_native_config(), client=fake)

    completion = client.complete_structured(_structured_request())

    assert completion.payload == {"sentences": ["안녕하세요."]}
    assert completion.provider == "google-gemini"
    assert completion.model == "gemini-3.6-flash"
    assert completion.usage == {
        "input_tokens": 28,
        "output_tokens": 8,
        "total_tokens": 36,
        "thoughts_token_count": None,
        "cached_content_token_count": None,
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
        config=gemini_native_config(),
        client=GeminiFakeClient([gemini_answer_chunk(output, finish_reason="STOP")]),
    )

    with pytest.raises(AuthorClientError):
        client.complete_structured(_structured_request())


def test_native_adapter_structured_async_parses_payload_and_closes_stream() -> None:
    fake = GeminiFakeAsyncClient(
        [
            gemini_chunk(gemini_part("숨은 생각", thought=True)),
            gemini_chunk(gemini_part('{"sentences":["반가워요."]}'), finish_reason="STOP"),
        ]
    )
    client = GeminiNativeTextAuthorClient(config=gemini_native_config(), client=fake)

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
    fake = GeminiBlockingAsyncClient()
    client = GeminiNativeTextAuthorClient(config=gemini_native_config(), client=fake)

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
        config=gemini_native_config(),
        client=GeminiFakeAsyncClient([gemini_answer_chunk("{broken", finish_reason="STOP")]),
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
        config=gemini_native_config(),
        client=GeminiFakeAsyncClient(
            [gemini_answer_chunk('{"sentences":["괜찮아요."]}', finish_reason="STOP")]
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
    fake = GeminiFakeClient([gemini_answer_chunk("안녕하세요.", finish_reason="STOP")])
    client = GeminiNativeTextAuthorClient(config=gemini_native_config(), client=fake)
    request = TextAuthorRequest(
        messages=(
            ChatMessage(ChatRole.SYSTEM, "캐릭터로 답하세요."),
            ChatMessage(ChatRole.USER, "안녕"),
            ChatMessage(ChatRole.ASSISTANT, "반가워요."),
            ChatMessage(ChatRole.USER, "오늘 어때요?"),
        ),
        model_config_version=gemini_native_config().config_version,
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


def test_native_adapter_places_turn_local_system_blocks_before_user_turn() -> None:
    fake = GeminiFakeClient([gemini_answer_chunk("반가워요.", finish_reason="STOP")])
    client = GeminiNativeTextAuthorClient(config=gemini_native_config(), client=fake)
    request = TextAuthorRequest(
        messages=(
            ChatMessage(ChatRole.SYSTEM, "고정 시스템 지침"),
            ChatMessage(ChatRole.USER, "이전 질문"),
            ChatMessage(ChatRole.ASSISTANT, "이전 답변"),
            ChatMessage(ChatRole.SYSTEM, "[지금 마음]\n편안함\n\n[길이]\n1~2문장"),
            ChatMessage(ChatRole.USER, "오늘 어때요?"),
        ),
        model_config_version=gemini_native_config().config_version,
    )

    client.complete_text_stream(request)

    call = fake.models.calls[0]
    assert call["config"].system_instruction == "고정 시스템 지침"
    contents = call["contents"]
    assert len(contents) == 3
    assert contents[0].role == "user"
    assert contents[1].role == "model"
    assert contents[2].role == "user"
    assert len(contents[2].parts) == 2
    assert contents[2].parts[0].text == "[지금 마음]\n편안함\n\n[길이]\n1~2문장"
    assert contents[2].parts[1].text == "오늘 어때요?"


def test_native_adapter_forwards_only_answer_parts_in_provider_order() -> None:
    fake = GeminiFakeClient(
        [
            gemini_chunk(gemini_part("숨은 생각", thought=True)),
            gemini_chunk(gemini_part("")),
            gemini_chunk(gemini_part("반")),
            gemini_chunk(
                gemini_part("가워요."), usage=gemini_usage(20, 5, 25), finish_reason="STOP"
            ),
        ]
    )
    ticks = iter((0, 900_000_000, 1_050_000_000))
    deltas: list[str] = []
    client = GeminiNativeTextAuthorClient(
        config=gemini_native_config(), client=fake, monotonic_ns=lambda: next(ticks)
    )

    completion = client.complete_text_stream(gemini_text_request(), deltas.append)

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
        "thoughts_token_count": None,
        "cached_content_token_count": None,
    }


def test_native_adapter_records_manual_langfuse_generation() -> None:
    fake_provider = GeminiFakeClient(
        [
            gemini_chunk(
                gemini_part("반가워요."), usage=gemini_usage(20, 5, 25), finish_reason="STOP"
            )
        ]
    )
    fake_langfuse = FakeLangfuseClient()
    ticks = iter((0, 12_000_000, 34_000_000))
    clock = _stamps(4)
    client = GeminiNativeTextAuthorClient(
        config=gemini_native_config(),
        client=fake_provider,
        langfuse_client=fake_langfuse,
        monotonic_ns=lambda: next(ticks),
        wall_clock=lambda: next(clock),
    )

    completion = client.complete_text_stream(gemini_text_request())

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
        {"completion_start_time": datetime(2026, 9, 16, 12, 0, 0, tzinfo=UTC)},
        {
            "output": "반가워요.",
            "usage_details": {
                "input": 20,
                "output": 5,
                "total": 25,
            },
            "metadata": {
                "streamed": True,
                "chunkCount": 1,
                "timeToFirstTokenMs": 12,
                "providerLatencyMs": 34,
                "thoughtsTokenCountReported": False,
                "cachedContentTokenCountReported": False,
                # 이 가짜 응답은 응답 수준 필드를 담지 않는다. 불리언이 그 사실을
                # 기록으로 남긴다 — "읽지 않았다"와 구별되도록.
                "modelVersionReported": False,
                "responseIdReported": False,
                "createTimeReported": False,
                "finishReasonReported": True,
                "finishReason": "STOP",
                "finishMessageReported": False,
                "avgLogprobsReported": False,
                "safetyRatingsReported": False,
                "promptBlockReasonReported": False,
                "citationCountReported": False,
            },
        }
    ]


@pytest.mark.parametrize("finish_reason", ["MAX_TOKENS", "SAFETY", "BLOCKLIST"])
def test_native_adapter_rejects_non_stop_finish_reason(finish_reason: str) -> None:
    client = GeminiNativeTextAuthorClient(
        config=gemini_native_config(),
        client=GeminiFakeClient([gemini_answer_chunk("일부", finish_reason=finish_reason)]),
    )

    with pytest.raises(GeminiNativePermanentAuthorError) as raised:
        client.complete_text_stream(gemini_text_request())

    assert raised.value.provider == "google-gemini"
    assert raised.value.endpoint == "generate-content"


def test_native_adapter_rejects_empty_answer() -> None:
    client = GeminiNativeTextAuthorClient(
        config=gemini_native_config(),
        client=GeminiFakeClient(
            [gemini_chunk(gemini_part("생각", thought=True), finish_reason="STOP")]
        ),
    )

    with pytest.raises(GeminiNativePermanentAuthorError, match="without text output") as raised:
        client.complete_text_stream(gemini_text_request())

    assert raised.value.provider == "google-gemini"
    assert raised.value.endpoint == "generate-content"


def test_native_adapter_rejects_model_config_mismatch_before_sdk_invocation() -> None:
    fake = GeminiFakeClient([])
    client = GeminiNativeTextAuthorClient(config=gemini_native_config(), client=fake)

    with pytest.raises(ValueError, match="model config versions differ"):
        client.complete_text_stream(
            gemini_text_request(model_config_version="some-other-model-config-version")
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
        config=gemini_native_config(), client=GeminiFakeClient([], error=provider_error)
    )

    with pytest.raises(expected_type) as raised:
        client.complete_text_stream(gemini_text_request())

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
        config=gemini_native_config(),
        client=GeminiFakeClient([], error=transport_error),
    )

    with pytest.raises(GeminiNativeAuthorError) as raised:
        client.complete_text_stream(gemini_text_request())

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
        config=gemini_native_config(),
        client=GeminiFakeClient(_IterationFailure(error)),
    )

    with pytest.raises(expected_type) as raised:
        client.complete_text_stream(gemini_text_request())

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
        config=gemini_native_config(),
        client=GeminiFakeClient(_IterationFailure(transport_error)),
    )

    with pytest.raises(GeminiNativeAuthorError) as raised:
        client.complete_text_stream(gemini_text_request())

    assert type(raised.value) is GeminiNativeAuthorError
    assert raised.value.provider == "google-gemini"
    assert raised.value.endpoint == "generate-content"
    assert "private" not in str(raised.value)


def test_native_adapter_passes_callback_application_errors_through_unchanged() -> None:
    callback_error = RuntimeError("private callback details")
    client = GeminiNativeTextAuthorClient(
        config=gemini_native_config(),
        client=GeminiFakeClient([gemini_answer_chunk("반가워요.", finish_reason="STOP")]),
    )

    def fail_callback(_text: str) -> None:
        raise callback_error

    with pytest.raises(RuntimeError) as raised:
        client.complete_text_stream(gemini_text_request(), fail_callback)

    assert raised.value is callback_error
    assert str(raised.value) == "private callback details"


def _stamps(count: int):
    base = datetime(2026, 9, 16, 12, 0, 0, tzinfo=UTC)
    return iter([base + timedelta(milliseconds=i) for i in range(count)])


def test_native_adapter_stamps_completion_start_time_on_first_text_delta() -> None:
    fake_provider = GeminiFakeClient(
        [
            gemini_chunk(gemini_part("숨은 생각", thought=True)),
            gemini_chunk(gemini_part("반가워요.")),
            gemini_chunk(
                gemini_part(" 오늘은요?"), usage=gemini_usage(20, 5, 25), finish_reason="STOP"
            ),
        ]
    )
    fake_langfuse = FakeLangfuseClient()
    clock = _stamps(4)
    client = GeminiNativeTextAuthorClient(
        config=gemini_native_config(),
        client=fake_provider,
        langfuse_client=fake_langfuse,
        wall_clock=lambda: next(clock),
    )

    client.complete_text_stream(gemini_text_request())

    stamps = [
        update["completion_start_time"]
        for update in fake_langfuse.generation.updates
        if "completion_start_time" in update
    ]
    assert stamps == [datetime(2026, 9, 16, 12, 0, 0, tzinfo=UTC)]


def test_native_adapter_forwards_text_deltas_while_stamping_first_token() -> None:
    fake_provider = GeminiFakeClient(
        [
            gemini_chunk(gemini_part("반가워요.")),
            gemini_chunk(gemini_part(" 잘 지냈어요?"), finish_reason="STOP"),
        ]
    )
    fake_langfuse = FakeLangfuseClient()
    seen: list[str] = []
    client = GeminiNativeTextAuthorClient(
        config=gemini_native_config(),
        client=fake_provider,
        langfuse_client=fake_langfuse,
    )

    client.complete_text_stream(gemini_text_request(), seen.append)

    assert seen == ["반가워요.", " 잘 지냈어요?"]


def test_native_adapter_stream_text_stamps_completion_start_time() -> None:
    fake_langfuse = FakeLangfuseClient()
    clock = _stamps(4)
    client = GeminiNativeTextAuthorClient(
        config=gemini_native_config(),
        client=GeminiFakeAsyncClient(
            [
                gemini_chunk(gemini_part("숨은 생각", thought=True)),
                gemini_chunk(gemini_part("반가워요."), finish_reason="STOP"),
            ]
        ),
        langfuse_client=fake_langfuse,
        wall_clock=lambda: next(clock),
    )

    async def drain() -> None:
        async for _event in client.stream_text(gemini_text_request()):
            pass

    asyncio.run(drain())

    stamps = [
        update["completion_start_time"]
        for update in fake_langfuse.generation.updates
        if "completion_start_time" in update
    ]
    assert stamps == [datetime(2026, 9, 16, 12, 0, 0, tzinfo=UTC)]


def test_native_adapter_structured_async_stamps_completion_start_time() -> None:
    fake_langfuse = FakeLangfuseClient()
    clock = _stamps(4)
    client = GeminiNativeTextAuthorClient(
        config=gemini_native_config(),
        client=GeminiFakeAsyncClient(
            [gemini_answer_chunk('{"sentences":["괜찮아요."]}', finish_reason="STOP")]
        ),
        langfuse_client=fake_langfuse,
        wall_clock=lambda: next(clock),
    )

    asyncio.run(client.complete_structured_async(_structured_request()))

    stamps = [
        update["completion_start_time"]
        for update in fake_langfuse.generation.updates
        if "completion_start_time" in update
    ]
    assert stamps == [datetime(2026, 9, 16, 12, 0, 0, tzinfo=UTC)]


def test_native_adapter_structured_sync_stamps_completion_start_time() -> None:
    fake_langfuse = FakeLangfuseClient()
    clock = _stamps(4)
    client = GeminiNativeTextAuthorClient(
        config=gemini_native_config(),
        client=GeminiFakeClient(
            [gemini_answer_chunk('{"sentences":["괜찮아요."]}', finish_reason="STOP")]
        ),
        langfuse_client=fake_langfuse,
        wall_clock=lambda: next(clock),
    )

    client.complete_structured(_structured_request())

    stamps = [
        update["completion_start_time"]
        for update in fake_langfuse.generation.updates
        if "completion_start_time" in update
    ]
    assert stamps == [datetime(2026, 9, 16, 12, 0, 0, tzinfo=UTC)]


def test_native_adapter_keeps_thoughts_and_cached_tokens_in_usage() -> None:
    fake_provider = GeminiFakeClient(
        [
            gemini_chunk(
                gemini_part("반가워요."),
                usage=gemini_usage(20, 5, 32, thoughts_tokens=7, cached_tokens=12),
                finish_reason="STOP",
            )
        ]
    )
    client = GeminiNativeTextAuthorClient(config=gemini_native_config(), client=fake_provider)

    completion = client.complete_text_stream(gemini_text_request())

    assert completion.usage == {
        "input_tokens": 20,
        "output_tokens": 5,
        "total_tokens": 32,
        "thoughts_token_count": 7,
        "cached_content_token_count": 12,
    }


def test_native_adapter_records_absent_thinking_tokens_rather_than_dropping_them() -> None:
    fake_provider = GeminiFakeClient(
        [
            gemini_chunk(
                gemini_part("반가워요."),
                usage=gemini_usage(20, 5, 25),
                finish_reason="STOP",
            )
        ]
    )
    client = GeminiNativeTextAuthorClient(config=gemini_native_config(), client=fake_provider)

    completion = client.complete_text_stream(gemini_text_request())

    # 널을 지우면 "제공자가 안 줬다"와 "우리가 안 봤다"를 구분할 수 없다.
    assert completion.usage["thoughts_token_count"] is None
    assert completion.usage["cached_content_token_count"] is None


def test_native_adapter_reports_thinking_tokens_in_observation_metadata() -> None:
    fake_provider = GeminiFakeClient(
        [
            gemini_chunk(
                gemini_part("반가워요."),
                usage=gemini_usage(20, 5, 25),
                finish_reason="STOP",
            )
        ]
    )
    fake_langfuse = FakeLangfuseClient()
    client = GeminiNativeTextAuthorClient(
        config=gemini_native_config(),
        client=fake_provider,
        langfuse_client=fake_langfuse,
    )

    client.complete_text_stream(gemini_text_request())

    [metadata] = [
        update["metadata"] for update in fake_langfuse.generation.updates if "metadata" in update
    ]
    # 널은 OTel 수집에서 사라진다. 불리언이라야 트레이스가 "제공자가 안 줬다"를 말할 수 있다.
    assert metadata["thoughtsTokenCountReported"] is False
    assert metadata["cachedContentTokenCountReported"] is False
    assert "thoughtsTokenCount" not in metadata


def test_native_adapter_reports_thinking_token_count_when_provider_returns_one() -> None:
    fake_provider = GeminiFakeClient(
        [
            gemini_chunk(
                gemini_part("반가워요."),
                usage=gemini_usage(20, 5, 32, thoughts_tokens=7, cached_tokens=12),
                finish_reason="STOP",
            )
        ]
    )
    fake_langfuse = FakeLangfuseClient()
    client = GeminiNativeTextAuthorClient(
        config=gemini_native_config(),
        client=fake_provider,
        langfuse_client=fake_langfuse,
    )

    client.complete_text_stream(gemini_text_request())

    [metadata] = [
        update["metadata"] for update in fake_langfuse.generation.updates if "metadata" in update
    ]
    assert metadata["thoughtsTokenCountReported"] is True
    assert metadata["thoughtsTokenCount"] == 7
    assert metadata["cachedContentTokenCount"] == 12


def test_native_adapter_reports_exclusive_usage_buckets_to_langfuse() -> None:
    fake_provider = GeminiFakeClient(
        [
            gemini_chunk(
                gemini_part("반가워요."),
                usage=gemini_usage(20, 5, 32, thoughts_tokens=7, cached_tokens=12),
                finish_reason="STOP",
            )
        ]
    )
    fake_langfuse = FakeLangfuseClient()
    client = GeminiNativeTextAuthorClient(
        config=gemini_native_config(),
        client=fake_provider,
        langfuse_client=fake_langfuse,
    )

    client.complete_text_stream(gemini_text_request())

    [usage_details] = [
        update["usage_details"]
        for update in fake_langfuse.generation.updates
        if "usage_details" in update
    ]
    assert usage_details == {
        "input": 8,
        "input_cached_tokens": 12,
        "output": 5,
        "output_reasoning_tokens": 7,
        "total": 32,
    }


def test_native_adapter_requires_native_gemini_config() -> None:
    config = gemini_native_config()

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
            client=GeminiFakeClient([]),
        )


class _FakeRating:
    def __init__(self, category: str, probability: str) -> None:
        self.category = category
        self.probability = probability


class _FakeCitationMetadata:
    def __init__(self, citations: list[object]) -> None:
        self.citations = citations


class _FakeCandidate:
    finish_reason = "STOP"
    finish_message = None
    avg_logprobs = -0.37
    citation_metadata = None

    def __init__(self) -> None:
        self.safety_ratings = [
            _FakeRating("HARM_CATEGORY_HARASSMENT", "NEGLIGIBLE"),
            _FakeRating("HARM_CATEGORY_SEXUALLY_EXPLICIT", "LOW"),
        ]


class _FakeResponse:
    model_version = "gemini-3.6-flash-001"
    response_id = "resp-abc123"
    create_time = "2026-09-16T02:12:02Z"
    prompt_feedback = None


def test_response_metadata_flattens_safety_ratings() -> None:
    from relationship_quest_chat.adapters.llm.gemini_native import _response_metadata

    metadata = _response_metadata(_FakeResponse(), _FakeCandidate())

    assert metadata["modelVersion"] == "gemini-3.6-flash-001"
    assert metadata["responseId"] == "resp-abc123"
    assert metadata["createTime"] == "2026-09-16T02:12:02Z"
    assert metadata["finishReason"] == "STOP"
    assert metadata["avgLogprobs"] == -0.37
    assert metadata["safetyRatings"] == (
        "HARM_CATEGORY_HARASSMENT:NEGLIGIBLE,HARM_CATEGORY_SEXUALLY_EXPLICIT:LOW"
    )


def test_response_metadata_marks_absent_fields_as_not_reported() -> None:
    """널과 '읽지 않음'을 구별한다 — 이 구별이 없어 유료 호출을 샀다."""

    from relationship_quest_chat.adapters.llm.gemini_native import _response_metadata

    metadata = _response_metadata(_FakeResponse(), _FakeCandidate())

    assert metadata["promptBlockReasonReported"] is False
    assert "promptBlockReason" not in metadata
    assert metadata["finishMessageReported"] is False
    assert "finishMessage" not in metadata
    assert metadata["citationCountReported"] is False
    assert "citationCount" not in metadata
    assert metadata["safetyRatingsReported"] is True


def test_response_metadata_tolerates_a_missing_candidate() -> None:
    """스트림이 후보 없이 끝나도 기록 경로가 죽지 않는다."""

    from relationship_quest_chat.adapters.llm.gemini_native import _response_metadata

    metadata = _response_metadata(_FakeResponse(), None)

    assert metadata["modelVersion"] == "gemini-3.6-flash-001"
    assert metadata["finishReasonReported"] is False
    assert metadata["safetyRatingsReported"] is False
    assert metadata["avgLogprobsReported"] is False


def test_response_metadata_records_block_reason_and_citation_count() -> None:
    """차단·인용이 실제로 온 경우에는 값과 불리언이 함께 남는다."""

    from relationship_quest_chat.adapters.llm.gemini_native import _response_metadata

    candidate = _FakeCandidate()
    candidate.citation_metadata = _FakeCitationMetadata([object(), object(), object()])
    response = _FakeResponse()
    response.prompt_feedback = SimpleNamespace(block_reason="SAFETY")

    metadata = _response_metadata(response, candidate)

    assert metadata["promptBlockReason"] == "SAFETY"
    assert metadata["promptBlockReasonReported"] is True
    assert metadata["citationCount"] == 3
    assert metadata["citationCountReported"] is True


def test_response_metadata_reads_enum_and_datetime_shapes() -> None:
    """provider는 enum과 datetime을 준다. 속성은 문자열이어야 한다."""

    from relationship_quest_chat.adapters.llm.gemini_native import _response_metadata

    candidate = _FakeCandidate()
    candidate.finish_reason = SimpleNamespace(name="STOP", value="STOP")
    candidate.safety_ratings = [
        SimpleNamespace(
            category=SimpleNamespace(name="HARM_CATEGORY_HARASSMENT"),
            probability=SimpleNamespace(name="NEGLIGIBLE"),
        )
    ]
    response = _FakeResponse()
    response.create_time = datetime(2026, 9, 16, 2, 12, 2, tzinfo=UTC)

    metadata = _response_metadata(response, candidate)

    assert metadata["finishReason"] == "STOP"
    assert metadata["safetyRatings"] == "HARM_CATEGORY_HARASSMENT:NEGLIGIBLE"
    assert metadata["createTime"] == "2026-09-16T02:12:02+00:00"


def _chunk_with_response_metadata(text: str) -> object:
    candidate = SimpleNamespace(
        content=SimpleNamespace(parts=[gemini_part(text)]),
        finish_reason="STOP",
        finish_message=None,
        avg_logprobs=-0.42,
        safety_ratings=[_FakeRating("HARM_CATEGORY_HARASSMENT", "NEGLIGIBLE")],
        citation_metadata=None,
    )
    return SimpleNamespace(
        candidates=[candidate],
        usage_metadata=gemini_usage(20, 5, 25),
        model_version="gemini-3.6-flash-001",
        response_id="resp-abc123",
        create_time="2026-09-16T02:12:02Z",
        prompt_feedback=None,
    )


def test_native_adapter_records_response_metadata_in_observation_metadata() -> None:
    """스트림을 통과한 뒤에도 메타데이터가 트레이스에 남아 있다."""

    fake_langfuse = FakeLangfuseClient()
    client = GeminiNativeTextAuthorClient(
        config=gemini_native_config(),
        client=GeminiFakeClient([_chunk_with_response_metadata("반가워요.")]),
        langfuse_client=fake_langfuse,
    )

    completion = client.complete_text_stream(gemini_text_request())

    assert completion.response_metadata is not None
    [metadata] = [
        update["metadata"] for update in fake_langfuse.generation.updates if "metadata" in update
    ]
    assert metadata["finishReason"] == "STOP"
    assert metadata["modelVersionReported"] is True
    assert metadata["modelVersion"] == "gemini-3.6-flash-001"
    assert metadata["responseId"] == "resp-abc123"
    assert metadata["safetyRatings"] == "HARM_CATEGORY_HARASSMENT:NEGLIGIBLE"
    assert metadata["avgLogprobs"] == -0.42
    assert metadata["promptBlockReasonReported"] is False
    # 기존 키는 그대로여야 한다. 지난 트레이스와 비교가 끊기면 안 된다.
    assert metadata["chunkCount"] == 1
    assert metadata["thoughtsTokenCountReported"] is False


def test_structured_completion_keeps_response_metadata() -> None:
    """구조화 출력 경로에서 조용히 사라지지 않는다."""

    client = GeminiNativeTextAuthorClient(
        config=gemini_native_config(),
        client=GeminiFakeClient(
            [_chunk_with_response_metadata('{"sentences":["안녕하세요."]}')]
        ),
    )

    completion = client.complete_structured(_structured_request())

    assert completion.response_metadata is not None
    assert completion.response_metadata["responseId"] == "resp-abc123"
    assert completion.response_metadata["finishReason"] == "STOP"


def test_async_stream_records_response_metadata() -> None:
    """비동기 스트림 경로도 같은 값을 남긴다."""

    from relationship_quest_chat.adapters.llm.gemini_native import _completion_metadata

    fake = GeminiFakeAsyncClient([_chunk_with_response_metadata('{"sentences":["반가워요."]}')])
    client = GeminiNativeTextAuthorClient(config=gemini_native_config(), client=fake)

    completion = asyncio.run(client.complete_structured_async(_structured_request()))

    metadata = _completion_metadata(completion)
    assert metadata["finishReason"] == "STOP"
    assert metadata["createTime"] == "2026-09-16T02:12:02Z"
    assert metadata["citationCountReported"] is False
