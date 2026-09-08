from __future__ import annotations

import asyncio
import json
import sys
import time
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import aclosing, closing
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
from relationship_quest_chat.adapters.llm.provider_errors import error_metadata
from relationship_quest_chat.domain.model_config import WriterModelConfig
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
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
_THINKING_LEVELS = {
    "minimal": types.ThinkingLevel.MINIMAL,
    "low": types.ThinkingLevel.LOW,
    "medium": types.ThinkingLevel.MEDIUM,
    "high": types.ThinkingLevel.HIGH,
}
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
    ) -> None:
        if config.provider != _PROVIDER or config.endpoint != _ENDPOINT:
            raise ValueError("GeminiNativeTextAuthorClient requires a native Gemini config")
        if client is None and not api_key:
            raise ValueError("Gemini native API key is required")
        self._config = config
        self._langfuse_client = langfuse_client
        self._monotonic_ns = monotonic_ns
        if client is not None:
            self._client = client
        else:
            self._client = genai.Client(
                api_key=api_key,
                http_options=types.HttpOptions(
                    api_version="v1beta",
                    timeout=int(config.timeout_seconds * 1000),
                    retry_options=types.HttpRetryOptions(attempts=1),
                ),
            )

    @property
    def config(self) -> WriterModelConfig:
        return self._config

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
            completion = self._complete_text_stream(request, on_text_delta)
            generation.update(
                output=completion.text,
                usage_details=completion.usage,
                metadata={
                    "streamed": completion.streamed,
                    "chunkCount": completion.chunk_count,
                    "timeToFirstTokenMs": completion.time_to_first_token_ms,
                    "providerLatencyMs": completion.provider_latency_ms,
                },
            )
            return completion

    def complete_structured(self, request: StructuredAuthorRequest) -> StructuredAuthorCompletion:
        self._require_matching_config_version(request)
        if self._langfuse_client is None:
            return self._complete_structured(request)
        with self._langfuse_client.start_as_current_observation(
            **self._observation_kwargs(request, structured=True)
        ) as generation:
            completion = self._complete_structured(request)
            generation.update(
                output=completion.payload,
                usage_details=completion.usage,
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
                    usage_details=completion.usage if completion is not None else None,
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
        try:
            async with aclosing(
                self._stream_text_native(request, response_json_schema=None)
            ) as stream:
                async for event in stream:
                    if isinstance(event, TextAuthorCompleted):
                        completed = event.completion
                    yield event
        except asyncio.CancelledError:
            cancelled = True
            raise
        finally:
            if generation is not None:
                metadata: dict[str, object] = {"cancelled": cancelled}
                if completed is not None:
                    metadata.update(
                        {
                            "streamed": True,
                            "chunkCount": completed.chunk_count,
                            "timeToFirstTokenMs": completed.time_to_first_token_ms,
                            "providerLatencyMs": completed.provider_latency_ms,
                        }
                    )
                generation.update(
                    usage_details=completed.usage if completed is not None else None,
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
                raise _mapped_native_error(error) from error
            try:
                async for chunk in stream:  # type: ignore[union-attr]
                    chunk_usage = getattr(chunk, "usage_metadata", None)
                    if chunk_usage is not None:
                        usage = chunk_usage
                        _provider_permit.record_usage(_native_usage(usage))
                    for candidate in getattr(chunk, "candidates", None) or ():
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
                raise _mapped_native_error(error) from error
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

    def _complete_structured(self, request: StructuredAuthorRequest) -> StructuredAuthorCompletion:
        text_completion = self._complete_stream_text(
            request,
            on_text_delta=None,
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
        with closing(
            self._native_stream(
                contents=contents, config=native_config, _provider_permit=_provider_permit
            )
        ) as stream:
            for chunk in stream:
                chunk_usage = getattr(chunk, "usage_metadata", None)
                if chunk_usage is not None:
                    usage = chunk_usage
                    _provider_permit.record_usage(_native_usage(usage))
                for candidate in getattr(chunk, "candidates", None) or ():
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
        )

    async def _complete_text_async(
        self,
        request: StructuredAuthorRequest | TextAuthorRequest,
        *,
        response_json_schema: dict[str, Any] | None,
    ) -> TextAuthorCompletion:
        completion: TextAuthorCompletion | None = None
        async for event in self._stream_text_native(
            request,
            response_json_schema=response_json_schema,
        ):
            if isinstance(event, TextAuthorCompleted):
                completion = event.completion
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
            raise _mapped_native_error(error) from error

        try:
            try:
                iterator = iter(stream)
            except _NATIVE_STREAM_ERRORS as error:
                raise _mapped_native_error(error) from error

            while True:
                try:
                    yield next(iterator)
                except StopIteration:
                    return
                except _NATIVE_STREAM_ERRORS as error:
                    raise _mapped_native_error(error) from error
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
    )


def _completion_metadata(
    completion: StructuredAuthorCompletion | TextAuthorCompletion,
) -> dict[str, object]:
    return {
        "streamed": completion.streamed,
        "chunkCount": completion.chunk_count,
        "timeToFirstTokenMs": completion.time_to_first_token_ms,
        "providerLatencyMs": completion.provider_latency_ms,
    }


def _native_messages(messages: tuple[ChatMessage, ...]) -> tuple[str | None, list[types.Content]]:
    system_instruction = "\n\n".join(
        message.content for message in messages if message.role == ChatRole.SYSTEM
    )
    contents = [
        types.Content(
            role="model" if message.role == ChatRole.ASSISTANT else "user",
            parts=[types.Part(text=message.content)],
        )
        for message in messages
        if message.role != ChatRole.SYSTEM
    ]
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


def _mapped_native_error(error: BaseException) -> GeminiNativeAuthorError:
    status = _native_status_code(error)
    provider = _PROVIDER
    endpoint = _ENDPOINT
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


def _native_usage(usage: object) -> dict[str, int] | None:
    if usage is None:
        return None
    result: dict[str, int] = {}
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
