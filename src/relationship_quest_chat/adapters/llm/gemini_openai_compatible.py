from __future__ import annotations

import copy
import json
import time
from collections.abc import Callable, Mapping
from typing import Any

import openai
from openai import OpenAI

from relationship_quest_chat.adapters.llm.chat_messages import chat_completions_messages
from relationship_quest_chat.adapters.llm.provider_budget import budgeted_call
from relationship_quest_chat.adapters.llm.provider_errors import (
    disable_openai_retries,
    error_metadata,
    log_provider_rejection,
)
from relationship_quest_chat.domain.chapter_output_contracts import (
    CHARACTER_DIALOGUE_TEXT_SCHEMA_VERSION,
)
from relationship_quest_chat.domain.model_config import WriterModelConfig
from relationship_quest_chat.ports.author import (
    AuthorClientError,
    StructuredAuthorCompletion,
    StructuredAuthorRequest,
    TextAuthorCompletion,
    TextAuthorRequest,
)


class GeminiAuthorError(AuthorClientError):
    """Provider or transport failure from the Gemini compatibility API."""


class GeminiPermanentAuthorError(GeminiAuthorError):
    """A refusal, truncation, invalid response, or non-retryable request failure."""


class GeminiOpenAICompatibleAuthorClient:
    """Gemini structured author adapter preserving the existing OpenAI message wire."""

    def __init__(
        self,
        *,
        config: WriterModelConfig,
        api_key: str | None = None,
        client: OpenAI | None = None,
        langfuse_instrumented: bool = False,
        langfuse_prompt: Any | None = None,
        monotonic_ns: Callable[[], int] | None = None,
    ) -> None:
        if (
            config.provider != "google-gemini"
            or config.endpoint != "openai-chat-completions"
            or config.base_url != "https://generativelanguage.googleapis.com/v1beta/openai/"
        ):
            raise ValueError(
                "GeminiOpenAICompatibleAuthorClient requires a Gemini compatibility config"
            )
        if config.temperature is not None:
            raise ValueError("Gemini 3.6 Flash does not accept deprecated temperature")
        if client is None and not api_key:
            raise ValueError("GEMINI_API_KEY is required for live evaluation")
        self._config = config
        self._langfuse_instrumented = langfuse_instrumented
        self._langfuse_prompt = langfuse_prompt
        self._monotonic_ns = monotonic_ns or time.monotonic_ns
        self._client = client or OpenAI(
            api_key=api_key,
            base_url=config.base_url,
            timeout=config.timeout_seconds,
            max_retries=0,
        )

        self._client = disable_openai_retries(self._client)

    @property
    def config(self) -> WriterModelConfig:
        return self._config

    def complete_structured(self, request: StructuredAuthorRequest) -> StructuredAuthorCompletion:
        return self._complete(request, on_text_delta=None)

    def complete_structured_stream(
        self,
        request: StructuredAuthorRequest,
        on_text_delta: Callable[[str], None],
    ) -> StructuredAuthorCompletion:
        """Complete a structured request while forwarding its raw JSON deltas."""

        return self._complete(request, on_text_delta=on_text_delta)

    def _complete(
        self,
        request: StructuredAuthorRequest,
        *,
        on_text_delta: Callable[[str], None] | None,
    ) -> StructuredAuthorCompletion:
        self._require_matching_config_version(request)
        response_format = {
            "type": "json_schema",
            "json_schema": {
                "name": _schema_name(request.response_schema_version),
                "schema": _gemini_compatible_schema(request.response_schema),
                "strict": True,
            },
        }
        streamed = self._complete_stream(
            request,
            response_format=response_format,
            response_schema_version=request.response_schema_version,
            on_text_delta=on_text_delta,
        )
        content = self._validated_content(
            streamed,
            request_kind="structured",
            output_description="structured output text",
        )
        try:
            payload = json.loads(content)
        except json.JSONDecodeError as error:
            raise GeminiPermanentAuthorError(
                "Gemini structured output was not valid JSON"
            ) from error
        if not isinstance(payload, dict):
            raise GeminiPermanentAuthorError("Gemini structured output root was not an object")
        return StructuredAuthorCompletion(
            payload=payload,
            provider="google-gemini",
            model=streamed.model or self._config.model,
            usage=_usage_dict(streamed.usage),
            response_id=streamed.response_id,
            streamed=True,
            time_to_first_token_ms=streamed.time_to_first_token_ms,
            provider_latency_ms=streamed.provider_latency_ms,
        )

    def complete_text_stream(
        self,
        request: TextAuthorRequest,
        on_text_delta: Callable[[str], None] | None = None,
    ) -> TextAuthorCompletion:
        """Complete a plain-text request while forwarding provider deltas."""

        self._require_matching_config_version(request)
        streamed = self._complete_stream(
            request,
            response_format=None,
            response_schema_version=CHARACTER_DIALOGUE_TEXT_SCHEMA_VERSION,
            on_text_delta=on_text_delta,
        )
        content = self._validated_content(
            streamed,
            request_kind="text",
            output_description="text output",
        )
        return TextAuthorCompletion(
            text=content,
            provider="google-gemini",
            model=streamed.model or self._config.model,
            usage=_usage_dict(streamed.usage),
            response_id=streamed.response_id,
            streamed=True,
            time_to_first_token_ms=streamed.time_to_first_token_ms,
            provider_latency_ms=streamed.provider_latency_ms,
        )

    def _require_matching_config_version(
        self, request: StructuredAuthorRequest | TextAuthorRequest
    ) -> None:
        if request.model_config_version != self._config.config_version:
            raise ValueError("request and adapter model config versions differ")

    @budgeted_call
    def _complete_stream(
        self,
        request: StructuredAuthorRequest | TextAuthorRequest,
        *,
        response_format: dict[str, Any] | None,
        response_schema_version: str | None = None,
        on_text_delta: Callable[[str], None] | None = None,
        _provider_permit=None,
    ) -> _StreamedChatCompletion:
        kwargs: dict[str, Any] = {
            "model": self._config.model,
            "messages": chat_completions_messages(request.messages),
            "reasoning_effort": self._config.reasoning_effort,
            "max_completion_tokens": self._config.max_output_tokens,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if response_format is not None:
            kwargs["response_format"] = response_format
        if self._langfuse_instrumented:
            prompt_metadata = {}
            if self._langfuse_prompt is not None:
                prompt_metadata = {
                    "langfusePromptName": getattr(self._langfuse_prompt, "name", None),
                    "langfusePromptVersion": getattr(self._langfuse_prompt, "version", None),
                }
            metadata: dict[str, Any] = {
                "modelConfigVersion": request.model_config_version,
            }
            if response_schema_version is not None:
                metadata["responseSchemaVersion"] = response_schema_version
            metadata.update(dict(request.metadata))
            metadata.update(prompt_metadata)
            kwargs.update({"name": request.operation_name, "metadata": metadata})
            if self._langfuse_prompt is not None:
                kwargs["langfuse_prompt"] = self._langfuse_prompt
        started_ns = self._monotonic_ns()
        try:
            _provider_permit.start(provider=self._config.provider, endpoint=self._config.endpoint)
            stream = self._client.chat.completions.create(**kwargs)
            try:
                return self._consume_stream(
                    stream,
                    started_ns=started_ns,
                    on_text_delta=on_text_delta,
                    _provider_permit=_provider_permit,
                )
            finally:
                closer = getattr(stream, "close", None)
                if callable(closer):
                    closer()
        except openai.OpenAIError as error:
            error_type = type(error).__name__
            log_provider_rejection(
                error,
                provider=self._config.provider,
                endpoint=self._config.endpoint,
                model=self._config.model,
            )
            if error_metadata(error)["retryable"] is False:
                raise GeminiPermanentAuthorError(
                    f"Gemini request was rejected: {error_type}", **error_metadata(error)
                ) from error
            raise GeminiAuthorError(
                f"Gemini request failed: {error_type}", **error_metadata(error)
            ) from error

    def _validated_content(
        self,
        streamed: _StreamedChatCompletion,
        *,
        request_kind: str,
        output_description: str,
    ) -> str:
        if streamed.refusal:
            raise GeminiPermanentAuthorError(f"Gemini refused the {request_kind} request")
        finish_reason = streamed.finish_reason
        if finish_reason not in {None, "stop"}:
            raise GeminiPermanentAuthorError(
                f"Gemini response did not complete normally: {finish_reason}"
            )
        content = streamed.content
        if not isinstance(content, str) or not content.strip():
            raise GeminiPermanentAuthorError(f"Gemini completed without {output_description}")
        return content

    def _consume_stream(
        self,
        stream: Any,
        *,
        started_ns: int,
        _provider_permit,
        on_text_delta: Callable[[str], None] | None = None,
    ) -> _StreamedChatCompletion:
        content_parts: list[str] = []
        refusal_parts: list[str] = []
        finish_reason: str | None = None
        response_id: str | None = None
        model: str | None = None
        usage: object | None = None
        first_token_ms: int | None = None

        for chunk in stream:
            chunk_id = getattr(chunk, "id", None)
            if response_id is None and isinstance(chunk_id, str) and chunk_id:
                response_id = chunk_id
            chunk_model = getattr(chunk, "model", None)
            if model is None and isinstance(chunk_model, str) and chunk_model:
                model = chunk_model
            chunk_usage = getattr(chunk, "usage", None)
            if chunk_usage is not None:
                usage = chunk_usage
                _provider_permit.record_usage(usage)

            choices = getattr(chunk, "choices", None)
            if not choices:
                continue
            choice = choices[0]
            chunk_finish_reason = getattr(choice, "finish_reason", None)
            if isinstance(chunk_finish_reason, str):
                finish_reason = chunk_finish_reason
            delta = getattr(choice, "delta", None)
            if delta is None:
                continue
            refusal = getattr(delta, "refusal", None)
            if isinstance(refusal, str) and refusal:
                refusal_parts.append(refusal)
            content = getattr(delta, "content", None)
            if isinstance(content, str) and content:
                if first_token_ms is None:
                    first_token_ms = _elapsed_ms(started_ns, self._monotonic_ns())
                content_parts.append(content)
                if on_text_delta is not None:
                    on_text_delta(content)

        return _StreamedChatCompletion(
            content="".join(content_parts),
            refusal="".join(refusal_parts) or None,
            finish_reason=finish_reason,
            response_id=response_id,
            model=model,
            usage=usage,
            time_to_first_token_ms=first_token_ms,
            provider_latency_ms=_elapsed_ms(started_ns, self._monotonic_ns()),
        )


class _StreamedChatCompletion:
    __slots__ = (
        "content",
        "finish_reason",
        "model",
        "provider_latency_ms",
        "refusal",
        "response_id",
        "time_to_first_token_ms",
        "usage",
    )

    def __init__(
        self,
        *,
        content: str,
        refusal: str | None,
        finish_reason: str | None,
        response_id: str | None,
        model: str | None,
        usage: object | None,
        time_to_first_token_ms: int | None,
        provider_latency_ms: int,
    ) -> None:
        self.content = content
        self.refusal = refusal
        self.finish_reason = finish_reason
        self.response_id = response_id
        self.model = model
        self.usage = usage
        self.time_to_first_token_ms = time_to_first_token_ms
        self.provider_latency_ms = provider_latency_ms


def _elapsed_ms(started_ns: int, ended_ns: int) -> int:
    return max(0, round((ended_ns - started_ns) / 1_000_000))


def _schema_name(version: str) -> str:
    sanitized = "".join(character if character.isalnum() else "_" for character in version)
    return sanitized[:64] or "structured_response"


def _gemini_compatible_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Normalize the product schema to Gemini's documented JSON Schema subset."""

    result = copy.deepcopy(schema)

    def visit(value: object) -> None:
        if isinstance(value, dict):
            value.pop("uniqueItems", None)
            value.pop("minLength", None)
            value.pop("maxLength", None)
            if "const" in value:
                constant = value.pop("const")
                value["enum"] = [constant]
            enum_values = value.get("enum")
            if "type" not in value and isinstance(enum_values, list) and enum_values:
                if all(isinstance(item, str) for item in enum_values):
                    value["type"] = "string"
            for nested in value.values():
                visit(nested)
        elif isinstance(value, list):
            for nested in value:
                visit(nested)

    visit(result)
    return result


def _usage_dict(usage: object) -> dict[str, Any] | None:
    if usage is None:
        return None
    model_dump = getattr(usage, "model_dump", None)
    if callable(model_dump):
        dumped = model_dump()
        result = dumped if isinstance(dumped, dict) else None
    elif isinstance(usage, Mapping):
        result = dict(usage)
    else:
        result = None
    if result is None:
        return None
    prompt_tokens = result.get("prompt_tokens")
    completion_tokens = result.get("completion_tokens")
    if isinstance(prompt_tokens, int) and not isinstance(prompt_tokens, bool):
        result.setdefault("input_tokens", prompt_tokens)
    if isinstance(completion_tokens, int) and not isinstance(completion_tokens, bool):
        result.setdefault("output_tokens", completion_tokens)
    return result


def _is_permanent(error: openai.OpenAIError) -> bool:
    status_code = getattr(error, "status_code", None)
    return (
        isinstance(status_code, int)
        and 400 <= status_code < 500
        and status_code not in {408, 409, 429}
    )
