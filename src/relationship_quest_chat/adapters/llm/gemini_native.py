from __future__ import annotations

import asyncio
import json
import sys
import time
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import aclosing, closing
from datetime import UTC, datetime
from typing import Any

import httpx
import requests
from google import genai
from google.auth import exceptions as google_auth_exceptions
from google.genai import errors, types

from relationship_quest_chat.adapters.llm.provider_budget import (
    budgeted_call,
    budgeted_stream,
    close_async_stream,
)
from relationship_quest_chat.adapters.llm.provider_errors import (
    error_metadata,
    log_provider_rejection,
)
from relationship_quest_chat.domain.model_config import WriterModelConfig
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.observation import is_observation_block
from relationship_quest_chat.ports.author import (
    AuthorClientError,
    StructuredAuthorCompletion,
    StructuredAuthorRequest,
    TextAuthorCompleted,
    TextAuthorCompletion,
    TextAuthorDelta,
    TextAuthorRequest,
    TextAuthorStreamEvent,
)

_PROVIDER = "google-gemini"
_ENDPOINT = "generate-content"
# Langfuse derives time to first token from completionStartTime, and its usage
# buckets must not overlap. Both are set at the tracing boundary only.
_LANGFUSE_USAGE_KEYS = {
    "input_tokens": "input",
    "output_tokens": "output",
    "total_tokens": "total",
    "thoughts_token_count": "output_reasoning_tokens",
    "cached_content_token_count": "input_cached_tokens",
}
_ALWAYS_RECORDED_USAGE = {
    "thoughts_token_count": ("thoughts_token_count", "thoughtsTokenCount"),
    "cached_content_token_count": ("cached_content_token_count", "cachedContentTokenCount"),
}
_USAGE_METADATA_KEYS = {
    "thoughts_token_count": "thoughtsTokenCount",
    "cached_content_token_count": "cachedContentTokenCount",
}
_THINKING_LEVELS = {
    "minimal": types.ThinkingLevel.MINIMAL,
    "low": types.ThinkingLevel.LOW,
    "medium": types.ThinkingLevel.MEDIUM,
    "high": types.ThinkingLevel.HIGH,
}

# google-genai's HttpOptions.timeout is a hard httpx deadline in milliseconds:
# any value below 10_000 arrives on the wire as-is and the provider can fail the
# request before first token (observed: timeout=2500 → X-Server-Timeout: 3).
# The model-config timeout_seconds is the application-level result wait, which
# callers (asyncio.wait_for / execution owner) enforce separately. The transport
# must stay open long enough for slow token streaming, so it is floored here and
# the two deadlines are deliberately different values.
_MIN_HTTP_TIMEOUT_MS = 10_000
_NATIVE_STREAM_ERRORS = (
    errors.APIError,
    errors.UnknownApiResponseError,
    google_auth_exceptions.TimeoutError,
    google_auth_exceptions.TransportError,
    httpx.HTTPError,
    requests.exceptions.RequestException,
    TimeoutError,
    OSError,
)


def _utc_now() -> datetime:
    return datetime.now(tz=UTC)


class GeminiNativeAuthorError(AuthorClientError):
    """Provider or transport failure from Gemini's native generate-content API."""

    def __init__(
        self,
        message: str,
        *,
        provider: str | None = None,
        endpoint: str | None = None,
        status_code: int | None = None,
        retryable: bool | None = None,
        retry_after_seconds: float | None = None,
        failure_kind: str | None = None,
    ) -> None:
        super().__init__(
            message,
            provider=provider,
            endpoint=endpoint,
            retryable=retryable,
            retry_after_seconds=retry_after_seconds,
            failure_kind=failure_kind,
        )
        self.status_code = status_code


class GeminiNativePermanentAuthorError(GeminiNativeAuthorError):
    """A refusal, truncation, invalid response, or non-retryable request failure."""


class GeminiNativeTextAuthorClient:
    """Text and structured author adapter for Gemini's native streaming API."""

    def __init__(
        self,
        *,
        config: WriterModelConfig,
        api_key: str | None = None,
        client: Any | None = None,
        langfuse_client: Any | None = None,
        monotonic_ns: Callable[[], int] = time.monotonic_ns,
        wall_clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        if config.provider != _PROVIDER or config.endpoint != _ENDPOINT:
            raise ValueError("GeminiNativeTextAuthorClient requires a native Gemini config")
        if client is None and not api_key:
            raise ValueError("Gemini native API key is required")
        self._config = config
        self._langfuse_client = langfuse_client
        self._monotonic_ns = monotonic_ns
        self._wall_clock = wall_clock
        self._closed = False
        if client is not None:
            self._client = client
        else:
            # config.timeout_seconds는 애플리케이션 결과 대기(2.5초)다. 물리
            # transport는 그보다 긴 최소 10초 deadline을 쓴다 — 두 값이 같지 않다.
            self._client = genai.Client(
                api_key=api_key,
                http_options=types.HttpOptions(
                    api_version="v1beta",
                    timeout=max(_MIN_HTTP_TIMEOUT_MS, int(config.timeout_seconds * 1000)),
                    retry_options=types.HttpRetryOptions(attempts=1),
                ),
            )

    @property
    def config(self) -> WriterModelConfig:
        return self._config

    async def aclose(self) -> None:
        """Close both SDK transports this adapter owns, once.

        google-genai keeps the streaming transport under ``aio`` (await
        ``aclose``) and a plain HTTP transport under the client itself (call
        ``close``). The smoke runner and other long-lived processes must
        release both, or sockets stay open past the last call.

        한쪽이 실패하거나 취소돼도 다른 쪽 정리를 건너뛰지 않는다: aio 정리를 기다린
        결과와 무관하게 sync 정리를 시도하고, 실패는 삼키지 않고 그대로 올린다. 닫기가
        실패하면 ``_closed``를 남기지 않으므로 호출자가 다시 시도할 수 있다. closer가
        없는 client shape은 예외 없이 통과한다.
        """

        if self._closed:
            return
        aio = getattr(self._client, "aio", None)
        aclose = getattr(aio, "aclose", None)
        failure: BaseException | None = None
        if callable(aclose):
            try:
                await aclose()
            except BaseException as error:  # 취소 포함: sync 정리 기회를 남긴다.
                failure = error
        close = getattr(self._client, "close", None)
        if callable(close):
            try:
                close()
            except BaseException as error:
                failure = failure or error
        # 정리가 확인된 경우에만 다시 닫지 않는다.
        self._closed = failure is None
        if failure is not None:
            raise failure

    def complete_text_stream(
        self,
        request: TextAuthorRequest,
        on_text_delta: Callable[[str], None] | None = None,
    ) -> TextAuthorCompletion:
        self._require_matching_config_version(request)
        if self._langfuse_client is None:
            return self._complete_text_stream(request, on_text_delta)
        with self._langfuse_client.start_as_current_observation(
            name="generate-character-dialogue",
            as_type="generation",
            input=[
                {"role": message.role.value, "content": message.content}
                for message in request.messages
            ],
            model=self._config.model,
            model_parameters={
                "max_output_tokens": self._config.max_output_tokens,
                "reasoning_effort": self._config.reasoning_effort,
            },
            metadata={
                "provider": _PROVIDER,
                "endpoint": _ENDPOINT,
                "modelConfigVersion": self._config.config_version,
            },
        ) as generation:
            completion = self._complete_text_stream(
                request, self._stamped_delta(generation, on_text_delta)
            )
            generation.update(
                output=completion.text,
                usage_details=_usage_details(completion.usage),
                metadata=_completion_metadata(completion),
            )
            return completion

    def complete_structured(self, request: StructuredAuthorRequest) -> StructuredAuthorCompletion:
        self._require_matching_config_version(request)
        if self._langfuse_client is None:
            return self._complete_structured(request)
        with self._langfuse_client.start_as_current_observation(
            **self._observation_kwargs(request, structured=True)
        ) as generation:
            completion = self._complete_structured(
                request, on_text_delta=self._stamped_delta(generation, None)
            )
            generation.update(
                output=completion.payload,
                usage_details=_usage_details(completion.usage),
                metadata=_completion_metadata(completion),
            )
            return completion

    async def complete_structured_async(
        self, request: StructuredAuthorRequest
    ) -> StructuredAuthorCompletion:
        self._require_matching_config_version(request)
        generation = None
        context = None
        if self._langfuse_client is not None:
            context = self._langfuse_client.start_as_current_observation(
                **self._observation_kwargs(request, structured=True, include_input=False)
            )
            generation = context.__enter__()
        completion: StructuredAuthorCompletion | None = None
        cancelled = False
        trace_exception = (None, None, None)
        try:
            text_completion = await self._complete_text_async(
                request,
                response_json_schema=request.response_schema,
                on_text_delta=(
                    self._stamped_delta(generation, None) if generation is not None else None
                ),
            )
            completion = _structured_completion(text_completion)
            return completion
        except asyncio.CancelledError:
            cancelled = True
            trace_exception = sys.exc_info()
            raise
        except BaseException:
            trace_exception = sys.exc_info()
            raise
        finally:
            if generation is not None:
                metadata: dict[str, object] = {"cancelled": cancelled}
                if completion is not None:
                    metadata.update(_completion_metadata(completion))
                generation.update(
                    output=completion.payload if completion is not None else None,
                    usage_details=(
                        _usage_details(completion.usage) if completion is not None else None
                    ),
                    metadata=metadata,
                )
            if context is not None:
                context.__exit__(*trace_exception)

    async def stream_text(self, request: TextAuthorRequest) -> AsyncIterator[TextAuthorStreamEvent]:
        """Yield native Gemini text chunks without a thread or intermediate queue."""

        self._require_matching_config_version(request)
        generation = None
        context = None
        if self._langfuse_client is not None:
            context = self._langfuse_client.start_as_current_observation(
                name="generate-character-dialogue",
                as_type="generation",
                input=None,
                model=self._config.model,
                model_parameters={
                    "max_output_tokens": self._config.max_output_tokens,
                    "reasoning_effort": self._config.reasoning_effort,
                },
                metadata={
                    "provider": _PROVIDER,
                    "endpoint": _ENDPOINT,
                    "modelConfigVersion": self._config.config_version,
                },
            )
            generation = context.__enter__()
        completed: TextAuthorCompletion | None = None
        cancelled = False
        stamp = self._stamped_delta(generation, None) if generation is not None else None
        try:
            async with aclosing(
                self._stream_text_native(request, response_json_schema=None)
            ) as stream:
                async for event in stream:
                    if isinstance(event, TextAuthorCompleted):
                        completed = event.completion
                    elif stamp is not None and isinstance(event, TextAuthorDelta):
                        stamp(event.text)
                    yield event
        except asyncio.CancelledError:
            cancelled = True
            raise
        finally:
            if generation is not None:
                metadata: dict[str, object] = {"cancelled": cancelled}
                if completed is not None:
                    metadata.update(_completion_metadata(completed))
                generation.update(
                    usage_details=(
                        _usage_details(completed.usage) if completed is not None else None
                    ),
                    metadata=metadata,
                )
            if context is not None:
                context.__exit__(None, None, None)

    @budgeted_stream
    async def _stream_text_native(
        self,
        request: StructuredAuthorRequest | TextAuthorRequest,
        *,
        response_json_schema: dict[str, Any] | None,
        _provider_permit=None,
    ) -> AsyncIterator[TextAuthorStreamEvent]:
        system_instruction, contents = _native_messages(request.messages)
        native_config = self._native_config(
            system_instruction,
            response_json_schema=response_json_schema,
        )
        started_ns = self._monotonic_ns()
        parts: list[str] = []
        first_token_ms: int | None = None
        chunk_count = 0
        usage: object | None = None
        finish_reason: object | None = None
        stream: object | None = None
        cancelled = False
        last_response: object | None = None
        last_candidate: object | None = None
        try:
            try:
                _provider_permit.start(
                    provider=self._config.provider, endpoint=self._config.endpoint
                )
                stream = await self._client.aio.models.generate_content_stream(
                    model=self._config.model,
                    contents=contents,
                    config=native_config,
                )
            except _NATIVE_STREAM_ERRORS as error:
                raise _mapped_native_error(error, model=self._config.model) from error
            try:
                async for chunk in stream:  # type: ignore[union-attr]
                    last_response = chunk
                    chunk_usage = getattr(chunk, "usage_metadata", None)
                    if chunk_usage is not None:
                        usage = chunk_usage
                        _provider_permit.record_usage(_native_usage(usage))
                    for candidate in getattr(chunk, "candidates", None) or ():
                        last_candidate = candidate
                        candidate_finish_reason = getattr(candidate, "finish_reason", None)
                        if candidate_finish_reason is not None:
                            finish_reason = candidate_finish_reason
                        content = getattr(candidate, "content", None)
                        for part in getattr(content, "parts", None) or ():
                            text = getattr(part, "text", None)
                            if (
                                getattr(part, "thought", False)
                                or not isinstance(text, str)
                                or not text
                            ):
                                continue
                            if first_token_ms is None:
                                first_token_ms = _elapsed_ms(started_ns, self._monotonic_ns())
                            parts.append(text)
                            chunk_count += 1
                            yield TextAuthorDelta(text)
            except asyncio.CancelledError:
                raise
            except _NATIVE_STREAM_ERRORS as error:
                raise _mapped_native_error(error, model=self._config.model) from error
            latency_ms = _elapsed_ms(started_ns, self._monotonic_ns())
            text = "".join(parts)
            _require_normal_finish(finish_reason, text)
            yield TextAuthorCompleted(
                TextAuthorCompletion(
                    text=text,
                    provider=_PROVIDER,
                    model=self._config.model,
                    usage=_native_usage(usage),
                    streamed=True,
                    time_to_first_token_ms=first_token_ms,
                    provider_latency_ms=latency_ms,
                    endpoint=_ENDPOINT,
                    chunk_count=chunk_count,
                    response_metadata=_response_metadata(last_response, last_candidate),
                )
            )
        except asyncio.CancelledError:
            cancelled = True
            raise
        finally:
            closer = getattr(stream, "aclose", None)
            if callable(closer):
                await close_async_stream(stream, cancelled=cancelled)

    def _native_config(
        self,
        system_instruction: str | None,
        *,
        response_json_schema: dict[str, Any] | None = None,
    ) -> types.GenerateContentConfig:
        kwargs: dict[str, Any] = {
            "system_instruction": system_instruction,
            "max_output_tokens": self._config.max_output_tokens,
            "automatic_function_calling": types.AutomaticFunctionCallingConfig(disable=True),
            "thinking_config": types.ThinkingConfig(
                thinking_level=_THINKING_LEVELS[self._config.reasoning_effort]
            ),
        }
        if response_json_schema is not None:
            kwargs.update(
                response_mime_type="application/json",
                response_json_schema=response_json_schema,
            )
        return types.GenerateContentConfig(
            http_options=types.HttpOptions(retry_options=types.HttpRetryOptions(attempts=1)),
            **kwargs,
        )

    def _complete_text_stream(
        self,
        request: TextAuthorRequest,
        on_text_delta: Callable[[str], None] | None,
    ) -> TextAuthorCompletion:
        return self._complete_stream_text(
            request,
            on_text_delta=on_text_delta,
            response_json_schema=None,
        )

    def _stamped_delta(
        self,
        generation: Any,
        on_text_delta: Callable[[str], None] | None,
    ) -> Callable[[str], None]:
        """Wrap a delta callback so the first streamed text stamps the observation.

        Langfuse computes time to first token from completionStartTime, so the
        stamp has to happen at the delta itself — the completion's measured
        timeToFirstTokenMs arrives too late to place the moment on the clock.
        """

        stamped = False

        def deliver(text: str) -> None:
            nonlocal stamped
            if not stamped:
                stamped = True
                generation.update(completion_start_time=self._wall_clock())
            if on_text_delta is not None:
                on_text_delta(text)

        return deliver

    def _complete_structured(
        self,
        request: StructuredAuthorRequest,
        *,
        on_text_delta: Callable[[str], None] | None = None,
    ) -> StructuredAuthorCompletion:
        text_completion = self._complete_stream_text(
            request,
            on_text_delta=on_text_delta,
            response_json_schema=request.response_schema,
        )
        return _structured_completion(text_completion)

    @budgeted_call
    def _complete_stream_text(
        self,
        request: StructuredAuthorRequest | TextAuthorRequest,
        *,
        on_text_delta: Callable[[str], None] | None,
        response_json_schema: dict[str, Any] | None,
        _provider_permit=None,
    ) -> TextAuthorCompletion:
        system_instruction, contents = _native_messages(request.messages)
        native_config = self._native_config(
            system_instruction,
            response_json_schema=response_json_schema,
        )
        started_ns = self._monotonic_ns()
        parts: list[str] = []
        first_token_ms: int | None = None
        chunk_count = 0
        usage: object | None = None
        finish_reason: object | None = None
        last_response: object | None = None
        last_candidate: object | None = None
        with closing(
            self._native_stream(
                contents=contents, config=native_config, _provider_permit=_provider_permit
            )
        ) as stream:
            for chunk in stream:
                last_response = chunk
                chunk_usage = getattr(chunk, "usage_metadata", None)
                if chunk_usage is not None:
                    usage = chunk_usage
                    _provider_permit.record_usage(_native_usage(usage))
                for candidate in getattr(chunk, "candidates", None) or ():
                    last_candidate = candidate
                    candidate_finish_reason = getattr(candidate, "finish_reason", None)
                    if candidate_finish_reason is not None:
                        finish_reason = candidate_finish_reason
                    content = getattr(candidate, "content", None)
                    for part in getattr(content, "parts", None) or ():
                        text = getattr(part, "text", None)
                        if getattr(part, "thought", False) or not isinstance(text, str) or not text:
                            continue
                        if first_token_ms is None:
                            first_token_ms = _elapsed_ms(started_ns, self._monotonic_ns())
                        parts.append(text)
                        chunk_count += 1
                        if on_text_delta is not None:
                            on_text_delta(text)
        latency_ms = _elapsed_ms(started_ns, self._monotonic_ns())
        text = "".join(parts)
        _require_normal_finish(finish_reason, text)
        return TextAuthorCompletion(
            text=text,
            provider=_PROVIDER,
            model=self._config.model,
            usage=_native_usage(usage),
            streamed=True,
            time_to_first_token_ms=first_token_ms,
            provider_latency_ms=latency_ms,
            endpoint=_ENDPOINT,
            chunk_count=chunk_count,
            response_metadata=_response_metadata(last_response, last_candidate),
        )

    async def _complete_text_async(
        self,
        request: StructuredAuthorRequest | TextAuthorRequest,
        *,
        response_json_schema: dict[str, Any] | None,
        on_text_delta: Callable[[str], None] | None = None,
    ) -> TextAuthorCompletion:
        completion: TextAuthorCompletion | None = None
        async for event in self._stream_text_native(
            request,
            response_json_schema=response_json_schema,
        ):
            if isinstance(event, TextAuthorCompleted):
                completion = event.completion
            elif on_text_delta is not None and isinstance(event, TextAuthorDelta):
                on_text_delta(event.text)
        if completion is None:
            raise GeminiNativePermanentAuthorError(
                "Gemini native stream ended without completion",
                provider=_PROVIDER,
                endpoint=_ENDPOINT,
            )
        return completion

    def _observation_kwargs(
        self,
        request: StructuredAuthorRequest | TextAuthorRequest,
        *,
        structured: bool,
        include_input: bool = True,
    ) -> dict[str, Any]:
        metadata = {
            "provider": _PROVIDER,
            "endpoint": _ENDPOINT,
            "modelConfigVersion": self._config.config_version,
            **dict(request.metadata),
        }
        if structured:
            metadata["responseSchemaVersion"] = request.response_schema_version  # type: ignore[union-attr]
        return {
            "name": request.operation_name,
            "as_type": "generation",
            "input": (
                [
                    {"role": message.role.value, "content": message.content}
                    for message in request.messages
                ]
                if include_input
                else None
            ),
            "model": self._config.model,
            "model_parameters": {
                "max_output_tokens": self._config.max_output_tokens,
                "reasoning_effort": self._config.reasoning_effort,
            },
            "metadata": metadata,
        }

    def _require_matching_config_version(
        self, request: StructuredAuthorRequest | TextAuthorRequest
    ) -> None:
        if request.model_config_version != self._config.config_version:
            raise ValueError("request and adapter model config versions differ")

    def _native_stream(
        self,
        *,
        contents: list[types.Content],
        config: types.GenerateContentConfig,
        _provider_permit=None,
    ) -> Any:
        try:
            _provider_permit.start(provider=self._config.provider, endpoint=self._config.endpoint)
            stream = self._client.models.generate_content_stream(
                model=self._config.model,
                contents=contents,
                config=config,
            )
        except _NATIVE_STREAM_ERRORS as error:
            raise _mapped_native_error(error, model=self._config.model) from error

        try:
            try:
                iterator = iter(stream)
            except _NATIVE_STREAM_ERRORS as error:
                raise _mapped_native_error(error, model=self._config.model) from error

            while True:
                try:
                    yield next(iterator)
                except StopIteration:
                    return
                except _NATIVE_STREAM_ERRORS as error:
                    raise _mapped_native_error(error, model=self._config.model) from error
        finally:
            closer = getattr(stream, "close", None)
            if callable(closer):
                closer()


def _structured_completion(
    completion: TextAuthorCompletion,
) -> StructuredAuthorCompletion:
    try:
        payload = json.loads(completion.text)
    except json.JSONDecodeError as error:
        raise GeminiNativePermanentAuthorError(
            "Gemini native structured output was not valid JSON",
            provider=_PROVIDER,
            endpoint=_ENDPOINT,
        ) from error
    if not isinstance(payload, dict):
        raise GeminiNativePermanentAuthorError(
            "Gemini native structured output root was not an object",
            provider=_PROVIDER,
            endpoint=_ENDPOINT,
        )
    return StructuredAuthorCompletion(
        payload=payload,
        provider=completion.provider,
        model=completion.model,
        usage=completion.usage,
        response_id=completion.response_id,
        streamed=completion.streamed,
        time_to_first_token_ms=completion.time_to_first_token_ms,
        provider_latency_ms=completion.provider_latency_ms,
        endpoint=completion.endpoint,
        chunk_count=completion.chunk_count,
        response_metadata=completion.response_metadata,
    )


def _completion_metadata(
    completion: StructuredAuthorCompletion | TextAuthorCompletion,
) -> dict[str, object]:
    return {
        "streamed": completion.streamed,
        "chunkCount": completion.chunk_count,
        "timeToFirstTokenMs": completion.time_to_first_token_ms,
        "providerLatencyMs": completion.provider_latency_ms,
        **_usage_metadata(completion.usage),
        **(completion.response_metadata or {}),
    }


_MOOD_TURN_BLOCK_HEADERS = (
    "[지금 마음]\n",
    "[HOW YOU FEEL RIGHT NOW]\n",
    "[今の気持ち]\n",
    "[अभी मन की स्थिति]\n",
)


def _is_turn_local_system_block(text: str) -> bool:
    return text.startswith(_MOOD_TURN_BLOCK_HEADERS) or is_observation_block(text)


def _native_messages(messages: tuple[ChatMessage, ...]) -> tuple[str | None, list[types.Content]]:
    system_parts: list[str] = []
    pending_turn_blocks: list[str] = []
    contents: list[types.Content] = []
    for message in messages:
        if message.role == ChatRole.SYSTEM:
            if _is_turn_local_system_block(message.content):
                pending_turn_blocks.append(message.content)
            else:
                system_parts.append(message.content)
            continue
        if message.role == ChatRole.USER and pending_turn_blocks:
            parts = [types.Part(text=block) for block in pending_turn_blocks]
            parts.append(types.Part(text=message.content))
            pending_turn_blocks.clear()
        else:
            parts = [types.Part(text=message.content)]
        contents.append(
            types.Content(
                role="model" if message.role == ChatRole.ASSISTANT else "user",
                parts=parts,
            )
        )
    if pending_turn_blocks:
        system_parts.extend(pending_turn_blocks)
    system_instruction = "\n\n".join(system_parts)
    return system_instruction or None, contents


def _require_normal_finish(finish_reason: object, text: str) -> None:
    if finish_reason not in {None, "STOP"}:
        raise GeminiNativePermanentAuthorError(
            "Gemini native response did not complete normally",
            provider=_PROVIDER,
            endpoint=_ENDPOINT,
        )
    if not isinstance(text, str) or not text.strip():
        raise GeminiNativePermanentAuthorError(
            "Gemini native completed without text output",
            provider=_PROVIDER,
            endpoint=_ENDPOINT,
        )


def _mapped_native_error(
    error: BaseException, *, model: str | None = None
) -> GeminiNativeAuthorError:
    status = _native_status_code(error)
    provider = _PROVIDER
    endpoint = _ENDPOINT
    log_provider_rejection(error, provider=provider, endpoint=endpoint, model=model)
    metadata = error_metadata(error)
    error_type = (
        GeminiNativePermanentAuthorError
        if metadata["retryable"] is False
        else GeminiNativeAuthorError
    )
    return error_type(
        "Gemini native request failed",
        provider=provider,
        endpoint=endpoint,
        status_code=status,
        **metadata,
    )


def _native_status_code(error: BaseException) -> int | None:
    for source in (error, getattr(error, "response", None)):
        status = getattr(source, "code", None)
        if not isinstance(status, int) or isinstance(status, bool):
            status = getattr(source, "status_code", None)
        if isinstance(status, int) and not isinstance(status, bool) and 100 <= status < 600:
            return status
    return None


def _native_usage(usage: object) -> dict[str, int | None] | None:
    if usage is None:
        return None
    result: dict[str, int | None] = {}
    fields = {
        "input_tokens": ("prompt_token_count", "promptTokenCount"),
        "output_tokens": (
            "candidates_token_count",
            "candidatesTokenCount",
            "candidate_token_count",
            "candidateTokenCount",
            "response_token_count",
            "responseTokenCount",
        ),
        "total_tokens": ("total_token_count", "totalTokenCount"),
    }
    for normalized_name, provider_names in fields.items():
        value = _usage_value(usage, provider_names)
        if isinstance(value, int) and not isinstance(value, bool):
            result[normalized_name] = value
    # Provider-native names, always recorded — including as None. A missing key
    # cannot distinguish "the provider reported no thinking tokens" from "we
    # never looked", and answering that question is what costs provider calls.
    for normalized_name, provider_names in _ALWAYS_RECORDED_USAGE.items():
        value = _usage_value(usage, provider_names)
        result[normalized_name] = (
            value if isinstance(value, int) and not isinstance(value, bool) else None
        )
    return result or None


def _usage_value(usage: object, names: tuple[str, ...]) -> object:
    sources: list[object] = [usage]
    model_dump = getattr(usage, "model_dump", None)
    if callable(model_dump):
        dumped = model_dump()
        if isinstance(dumped, Mapping):
            sources.append(dumped)
    for source in sources:
        for name in names:
            if isinstance(source, Mapping) and name in source:
                value = source[name]
            else:
                value = getattr(source, name, None)
            if value is not None:
                return value
    return None


def _elapsed_ms(started_ns: int, ended_ns: int) -> int:
    return max(0, round((ended_ns - started_ns) / 1_000_000))


def _usage_details(usage: Mapping[str, int | None] | None) -> dict[str, int] | None:
    """Translate the provider's counts into Langfuse's mutually exclusive buckets.

    Gemini counts cached prompt tokens inside promptTokenCount, so the cached
    part is subtracted from `input`; thinking tokens are already reported
    outside candidatesTokenCount and carry over as their own bucket.
    """

    if not usage:
        return None
    details = {
        _LANGFUSE_USAGE_KEYS.get(name, name): value
        for name, value in usage.items()
        if value is not None
    }
    cached = details.get("input_cached_tokens")
    if cached and "input" in details:
        details["input"] = max(0, details["input"] - cached)
    return details or None


def _usage_metadata(usage: Mapping[str, int | None] | None) -> dict[str, object]:
    """Surface the raw provider counts that usage buckets cannot carry as null."""

    usage = usage or {}
    metadata: dict[str, object] = {}
    for usage_name, metadata_name in _USAGE_METADATA_KEYS.items():
        value = usage.get(usage_name)
        # OpenTelemetry drops null attributes on ingestion, so "the provider
        # reported nothing" needs a value of its own. Without the boolean the
        # key just vanishes, which is indistinguishable from never reading it —
        # and that ambiguity is what previously cost live provider calls.
        metadata[f"{metadata_name}Reported"] = value is not None
        if value is not None:
            metadata[metadata_name] = value
    return metadata


def _response_metadata(response: object, candidate: object | None) -> dict[str, object]:
    """Record what the provider said, so the next investigation reads instead of pays.

    Every value is flattened to a string, number or boolean: nested objects and
    lists do not survive as OpenTelemetry attributes.
    """

    values: dict[str, object | None] = {
        "modelVersion": getattr(response, "model_version", None),
        "responseId": getattr(response, "response_id", None),
        "createTime": _as_text(getattr(response, "create_time", None)),
        "finishReason": _as_text(getattr(candidate, "finish_reason", None)),
        "finishMessage": getattr(candidate, "finish_message", None),
        "avgLogprobs": getattr(candidate, "avg_logprobs", None),
        "safetyRatings": _joined_safety_ratings(getattr(candidate, "safety_ratings", None)),
        "promptBlockReason": _as_text(
            getattr(getattr(response, "prompt_feedback", None), "block_reason", None)
        ),
        "citationCount": _citation_count(getattr(candidate, "citation_metadata", None)),
    }
    metadata: dict[str, object] = {}
    for name, value in values.items():
        # Same rule as _usage_metadata: OpenTelemetry drops null attributes, so
        # "the provider reported nothing" needs a value of its own.
        metadata[f"{name}Reported"] = value is not None
        if value is not None:
            metadata[name] = value
    return metadata


def _as_text(value: object | None) -> str | None:
    """Flatten the enums and timestamps the provider returns into attribute text."""

    if value is None:
        return None
    name = getattr(value, "name", None)
    if isinstance(name, str) and name:
        return name
    isoformat = getattr(value, "isoformat", None)
    if callable(isoformat):
        return str(isoformat())
    return str(value)


def _joined_safety_ratings(ratings: object | None) -> str | None:
    if not ratings:
        return None
    parts = [
        f"{_as_text(getattr(rating, 'category', None))}"
        f":{_as_text(getattr(rating, 'probability', None))}"
        for rating in ratings
    ]
    return ",".join(parts) or None


def _citation_count(citation_metadata: object | None) -> int | None:
    if citation_metadata is None:
        return None
    citations = getattr(citation_metadata, "citations", None)
    if citations is None:
        return None
    return len(citations)
