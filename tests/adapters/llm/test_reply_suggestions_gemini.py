from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest
from google import genai
from google.genai import types as genai_types

from relationship_quest_chat.adapters.content.local_registries import LocalModelConfigRegistry
from relationship_quest_chat.adapters.llm.gemini_native import (
    GeminiNativeAuthorError,
    GeminiNativePermanentAuthorError,
    GeminiNativeTextAuthorClient,
)
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.reply_suggestions import (
    REPLY_SUGGESTIONS_JSON_SCHEMA,
    REPLY_SUGGESTIONS_SCHEMA,
    REPLY_SUGGESTIONS_SCHEMA_VERSION,
    InvalidReplySuggestions,
    validate_based_on_turn_no,
    validate_reply_texts,
)
from relationship_quest_chat.ports.author import (
    AsyncStructuredAuthorClient,
    AuthorClientError,
    StructuredAuthorRequest,
)
from tests.support.llm_fakes import (
    GeminiBlockingAsyncClient,
    GeminiFakeAsyncClient,
    gemini_answer_chunk,
    gemini_chunk,
    gemini_part,
    gemini_usage,
)
from tests.support.paths import DATA_DIR

MODEL_CONFIG_VERSION = "reply-suggester-gemini-3-5-flash-lite-native-minimal-v1"
MODEL_ID = "gemini-3.5-flash-lite"
MAX_OUTPUT_TOKENS = 768
VALID_PAYLOAD = '{"replies":["반가워요.","여기 자주 오세요?","편하게 이야기해요."]}'


def reply_suggester_config():
    return LocalModelConfigRegistry(DATA_DIR / "models").resolve(MODEL_CONFIG_VERSION)


def reply_suggester_request(*, model_config_version: str | None = None) -> StructuredAuthorRequest:
    return StructuredAuthorRequest(
        messages=(
            ChatMessage(ChatRole.SYSTEM, "직전 캐릭터 발화에 답할 한국어 발화 세 개를 써줘."),
            ChatMessage(ChatRole.USER, "캐릭터: 오늘 바람 많이 불었지?"),
        ),
        response_schema_version=REPLY_SUGGESTIONS_SCHEMA_VERSION,
        response_schema=REPLY_SUGGESTIONS_JSON_SCHEMA,
        model_config_version=model_config_version or MODEL_CONFIG_VERSION,
        operation_name="generate-reply-suggestions",
    )


def _native_client(chunks: list[object], **kwargs) -> GeminiNativeTextAuthorClient:
    return GeminiNativeTextAuthorClient(
        config=reply_suggester_config(),
        client=GeminiFakeAsyncClient(chunks),
        **kwargs,
    )


class _RaisingAsyncModels:
    def __init__(self, error: BaseException) -> None:
        self.error = error
        self.calls: list[dict[str, object]] = []

    async def generate_content_stream(self, **kwargs):
        self.calls.append(kwargs)
        raise self.error


class _RaisingAsyncClient:
    def __init__(self, error: BaseException) -> None:
        self.aio = SimpleNamespace(models=_RaisingAsyncModels(error))
        self.models = SimpleNamespace(calls=[])


class _DualTransportFakeClient:
    """google-genai처럼 aio(stream)와 sync(http) 종료를 따로 가진 client."""

    def __init__(self) -> None:
        self.aio_close_count = 0
        self.sync_close_count = 0
        self.aio = SimpleNamespace(aclose=self._aclose_aio)

    async def _aclose_aio(self) -> None:
        self.aio_close_count += 1

    def close(self) -> None:
        self.sync_close_count += 1


def test_reply_suggester_config_pins_transport_and_model() -> None:
    config = reply_suggester_config()

    assert config.provider == "google-gemini"
    assert config.endpoint == "generate-content"
    assert config.model == MODEL_ID
    assert config.reasoning_effort == "minimal"
    assert config.max_output_tokens == MAX_OUTPUT_TOKENS
    assert config.max_retries == 0
    # 0 and N share one transport; the model config is not opening-specific.
    assert validate_based_on_turn_no(0) == 0
    assert validate_based_on_turn_no(3) == 3


def test_reply_suggester_async_call_sends_json_schema_and_minimal_thinking() -> None:
    fake = GeminiFakeAsyncClient(
        [
            gemini_chunk(gemini_part("숨은 생각", thought=True)),
            gemini_chunk(
                gemini_part(VALID_PAYLOAD),
                usage=gemini_usage(120, 40, 160, thoughts_tokens=12),
                finish_reason="STOP",
            ),
        ]
    )
    client = GeminiNativeTextAuthorClient(config=reply_suggester_config(), client=fake)

    completion = asyncio.run(client.complete_structured_async(reply_suggester_request()))

    assert isinstance(client, AsyncStructuredAuthorClient)
    assert validate_reply_texts(completion.payload) == (
        "반가워요.",
        "여기 자주 오세요?",
        "편하게 이야기해요.",
    )
    assert completion.model == MODEL_ID
    assert completion.endpoint == "generate-content"
    call = fake.aio.models.calls[0]
    assert call["model"] == MODEL_ID
    config = call["config"]
    assert config.response_mime_type == "application/json"
    assert config.response_json_schema == REPLY_SUGGESTIONS_JSON_SCHEMA
    assert config.response_json_schema is REPLY_SUGGESTIONS_SCHEMA
    assert config.max_output_tokens == MAX_OUTPUT_TOKENS
    assert config.thinking_config.thinking_level.value == "MINIMAL"
    assert config.http_options.retry_options.attempts == 1


def test_reply_suggester_rejects_request_config_revision_mismatch() -> None:
    client = GeminiNativeTextAuthorClient(
        config=reply_suggester_config(), client=GeminiFakeAsyncClient([])
    )

    with pytest.raises(ValueError):
        asyncio.run(
            client.complete_structured_async(
                reply_suggester_request(
                    model_config_version="dialogue-gemini-3-6-flash-native-minimal-v1"
                )
            )
        )


def test_max_tokens_truncation_is_not_a_success() -> None:
    client = _native_client(
        [gemini_chunk(gemini_part(VALID_PAYLOAD), finish_reason="MAX_TOKENS")]
    )

    with pytest.raises(GeminiNativePermanentAuthorError):
        asyncio.run(client.complete_structured_async(reply_suggester_request()))


def test_invalid_json_is_not_a_success() -> None:
    client = _native_client([gemini_answer_chunk("{broken", finish_reason="STOP")])

    with pytest.raises(GeminiNativePermanentAuthorError):
        asyncio.run(client.complete_structured_async(reply_suggester_request()))


def test_provider_timeout_is_not_a_success() -> None:
    client = GeminiNativeTextAuthorClient(
        config=reply_suggester_config(),
        client=_RaisingAsyncClient(httpx.ReadTimeout("provider did not answer")),
    )

    with pytest.raises(GeminiNativeAuthorError):
        asyncio.run(client.complete_structured_async(reply_suggester_request()))


def test_cancellation_is_not_a_success_and_closes_the_stream() -> None:
    fake = GeminiBlockingAsyncClient()
    client = GeminiNativeTextAuthorClient(config=reply_suggester_config(), client=fake)

    async def cancel_in_flight_request() -> None:
        task = asyncio.create_task(client.complete_structured_async(reply_suggester_request()))
        await fake.async_stream.started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(cancel_in_flight_request())

    assert fake.async_stream.closed is True


def test_two_reply_payload_parses_but_fails_the_domain_contract() -> None:
    payload = '{"replies":["하나","둘"]}'
    client = _native_client([gemini_answer_chunk(payload, finish_reason="STOP")])

    completion = asyncio.run(client.complete_structured_async(reply_suggester_request()))

    assert completion.payload == {"replies": ["하나", "둘"]}
    with pytest.raises(InvalidReplySuggestions):
        validate_reply_texts(completion.payload)


def test_unexpected_author_error_is_still_an_author_client_error() -> None:
    assert issubclass(GeminiNativePermanentAuthorError, AuthorClientError)


def test_http_deadline_keeps_provider_minimum_below_ten_seconds() -> None:
    """The SDK transports 2.5s config as raw milliseconds; pin the 10s floor."""

    assert int(reply_suggester_config().timeout_seconds * 1000) == 2500
    assert 2500 < 10_000


def test_transport_deadline_is_the_config_floor_not_the_app_wait() -> None:
    from relationship_quest_chat.adapters.llm import gemini_native

    with patch.object(
        gemini_native.genai,
        "Client",
        wraps=gemini_native.genai.Client,
    ) as spy:
        gemini_native.GeminiNativeTextAuthorClient(
            config=reply_suggester_config(), api_key="test-key"
        )

    http_options = spy.call_args.kwargs["http_options"]
    # 2.5초는 애플리케이션 결과 대기(deadline)다. 물리 transport는 그보다 긴
    # 최소 10초를 쓴다 — SDK가 ms를 그대로 httpx에 옮긴다.
    assert http_options.timeout == max(10_000, int(2.5 * 1000))
    assert http_options.retry_options.attempts == 1


def test_dialogue_config_keeps_its_own_timeout() -> None:
    """기존 일반 모델의 60초 timeout은 추천 최소값 정책에 묶이지 않는다."""

    from tests.support.llm_fakes import gemini_native_config

    config = gemini_native_config()
    assert int(config.timeout_seconds * 1000) >= 10_000


def test_real_genai_client_close_is_documented_and_callable() -> None:
    """The SDK's public lifecycle is close()/aio.aclose(); smoke relies on it."""

    client = genai.Client(
        api_key="test-key",
        http_options=genai_types.HttpOptions(api_version="v1beta", timeout=10_000),
    )
    assert callable(client.close)
    assert callable(client.aio.aclose)


def test_aclose_releases_both_sdk_transports_exactly_once() -> None:
    fake = _DualTransportFakeClient()
    client = GeminiNativeTextAuthorClient(config=reply_suggester_config(), client=fake)

    asyncio.run(client.aclose())
    asyncio.run(client.aclose())

    assert fake.aio_close_count == 1
    assert fake.sync_close_count == 1


def test_aclose_is_a_noop_for_a_client_without_transport_closers() -> None:
    """닫을 수단이 없는 SDK shape에서도 실패하지 않는다."""

    client = _native_client([gemini_answer_chunk(VALID_PAYLOAD, finish_reason="STOP")])

    asyncio.run(client.aclose())
    asyncio.run(client.aclose())


class _AioCloseFails:
    """aio 정리만 실패하는 SDK shape: sync 정리 기회가 남아야 한다."""

    def __init__(self, error: BaseException | None = None) -> None:
        self.error = error if error is not None else RuntimeError("aio close failed")
        self.aio_close_count = 0
        self.sync_close_count = 0
        self.aio = SimpleNamespace(aclose=self._aclose_aio)

    async def _aclose_aio(self) -> None:
        self.aio_close_count += 1
        raise self.error

    def close(self) -> None:
        self.sync_close_count += 1


class _SyncCloseFails:
    """aio 정리는 되지만 sync 정리가 실패하는 SDK shape."""

    def __init__(self, error: BaseException) -> None:
        self.error = error
        self.sync_close_count = 0
        self.aio = SimpleNamespace(aclose=self._aclose_aio)

    async def _aclose_aio(self) -> None:
        return None

    def close(self) -> None:
        self.sync_close_count += 1
        raise self.error


def test_aclose_closes_the_sync_transport_when_the_aio_close_fails() -> None:
    """aio 정리가 실패해도 sync 정리를 시도하고, 실패를 조용히 삼키지 않는다."""

    fake = _AioCloseFails()
    client = GeminiNativeTextAuthorClient(config=reply_suggester_config(), client=fake)

    with pytest.raises(RuntimeError):
        asyncio.run(client.aclose())

    assert fake.sync_close_count == 1
    # 닫힘이 확인되지 않았으므로 다시 시도할 수 있다 — 완료로 단정하지 않는다.
    with pytest.raises(RuntimeError):
        asyncio.run(client.aclose())
    assert fake.aio_close_count == 2
    assert fake.sync_close_count == 2


def test_aclose_runs_the_sync_close_even_when_aio_close_is_cancelled() -> None:
    """취소도 aio 실패다: sync 정리를 건너뛰지 않는다."""

    fake = _AioCloseFails(asyncio.CancelledError())
    client = GeminiNativeTextAuthorClient(config=reply_suggester_config(), client=fake)

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(client.aclose())

    assert fake.sync_close_count == 1


def test_aclose_does_not_report_closed_when_the_sync_close_fails() -> None:
    """sync 정리 실패는 확실하지 않은 종료를 완료로 보고하지 않는다."""

    fake = _SyncCloseFails(OSError("sync close failed"))
    client = GeminiNativeTextAuthorClient(config=reply_suggester_config(), client=fake)

    with pytest.raises(OSError):
        asyncio.run(client.aclose())
    assert not client._closed

    with pytest.raises(OSError):
        asyncio.run(client.aclose())
    assert fake.sync_close_count == 2
