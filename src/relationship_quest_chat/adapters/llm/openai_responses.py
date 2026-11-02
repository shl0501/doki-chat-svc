from __future__ import annotations

import copy
import json
from collections.abc import Mapping
from typing import Any

import openai
from openai import OpenAI

from relationship_quest_chat.adapters.llm.provider_budget import budgeted_call
from relationship_quest_chat.adapters.llm.provider_errors import (
    disable_openai_retries,
    error_metadata,
    log_provider_rejection,
)
from relationship_quest_chat.domain.model_config import WriterModelConfig
from relationship_quest_chat.ports.author import (
    AuthorClientError,
    StructuredAuthorCompletion,
    StructuredAuthorRequest,
)


class OpenAIResponsesAuthorError(AuthorClientError):
    """Provider or transport failure from the OpenAI Responses API."""


class OpenAIResponsesPermanentAuthorError(OpenAIResponsesAuthorError):
    """A refusal, incomplete response, or non-retryable request failure."""


class OpenAIResponsesAuthorClient:
    """Structured author adapter for the OpenAI Responses API."""

    def __init__(
        self,
        *,
        config: WriterModelConfig,
        api_key: str | None = None,
        client: OpenAI | None = None,
    ) -> None:
        if config.provider != "openai" or config.endpoint != "responses":
            raise ValueError("OpenAIResponsesAuthorClient requires an OpenAI Responses config")
        if client is None and not api_key:
            raise ValueError("OPENAI_API_KEY is required for live evaluation")
        self._config = config
        self._client = client or OpenAI(
            api_key=api_key,
            timeout=config.timeout_seconds,
            max_retries=0,
        )

        self._client = disable_openai_retries(self._client)

    @property
    def config(self) -> WriterModelConfig:
        return self._config

    @budgeted_call
    def complete_structured(
        self, request: StructuredAuthorRequest, *, _provider_permit=None
    ) -> StructuredAuthorCompletion:
        if request.model_config_version != self._config.config_version:
            raise ValueError("request and adapter model config versions differ")
        kwargs: dict[str, Any] = {
            "model": self._config.model,
            "input": [message.as_dict() for message in request.messages],
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": _schema_name(request.response_schema_version),
                    "schema": _responses_compatible_schema(request.response_schema),
                    "strict": True,
                }
            },
            "reasoning": {"effort": self._config.reasoning_effort},
            "max_output_tokens": self._config.max_output_tokens,
            "store": self._config.store,
        }
        if self._config.temperature is not None:
            kwargs["temperature"] = self._config.temperature
        try:
            _provider_permit.start(provider=self._config.provider, endpoint=self._config.endpoint)
            response = self._client.responses.create(**kwargs)
        except openai.OpenAIError as error:
            error_type = type(error).__name__
            log_provider_rejection(
                error,
                provider=self._config.provider,
                endpoint=self._config.endpoint,
                model=self._config.model,
            )
            if error_metadata(error)["retryable"] is False:
                raise OpenAIResponsesPermanentAuthorError(
                    f"OpenAI Responses request was rejected: {error_type}", **error_metadata(error)
                ) from error
            raise OpenAIResponsesAuthorError(
                f"OpenAI Responses request failed: {error_type}", **error_metadata(error)
            ) from error

        _provider_permit.record_usage(getattr(response, "usage", None))
        refusal = _refusal_text(response)
        if refusal is not None:
            raise OpenAIResponsesPermanentAuthorError("OpenAI Responses refused the request")
        status = getattr(response, "status", None)
        if status != "completed":
            reason = _incomplete_reason(response)
            raise OpenAIResponsesPermanentAuthorError(
                f"OpenAI Responses did not complete: {reason}"
            )
        output_text = getattr(response, "output_text", None)
        if not isinstance(output_text, str) or not output_text.strip():
            raise OpenAIResponsesPermanentAuthorError(
                "OpenAI Responses completed without structured output text"
            )
        try:
            payload = json.loads(output_text)
        except json.JSONDecodeError as error:
            raise OpenAIResponsesPermanentAuthorError(
                "OpenAI Responses output was not valid JSON"
            ) from error
        if not isinstance(payload, dict):
            raise OpenAIResponsesPermanentAuthorError(
                "OpenAI Responses structured output root was not an object"
            )
        model = getattr(response, "model", None)
        response_id = getattr(response, "id", None)
        return StructuredAuthorCompletion(
            payload=payload,
            provider="openai",
            model=model if isinstance(model, str) and model else self._config.model,
            usage=_usage_dict(getattr(response, "usage", None)),
            response_id=(response_id if isinstance(response_id, str) and response_id else None),
        )


def _schema_name(version: str) -> str:
    sanitized = "".join(character if character.isalnum() else "_" for character in version)
    return sanitized[:64] or "structured_response"


def _responses_compatible_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Remove validator-only keywords outside the Responses schema subset."""

    result = copy.deepcopy(schema)

    def visit(value: object) -> None:
        if isinstance(value, dict):
            value.pop("uniqueItems", None)
            value.pop("minLength", None)
            value.pop("maxLength", None)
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
        return dumped if isinstance(dumped, dict) else None
    if isinstance(usage, Mapping):
        return dict(usage)
    return None


def _refusal_text(response: object) -> str | None:
    for item in getattr(response, "output", ()) or ():
        for part in getattr(item, "content", ()) or ():
            if getattr(part, "type", None) == "refusal":
                refusal = getattr(part, "refusal", "")
                return refusal if isinstance(refusal, str) else ""
    return None


def _incomplete_reason(response: object) -> str:
    details = getattr(response, "incomplete_details", None)
    reason = getattr(details, "reason", None)
    return reason if isinstance(reason, str) and reason else str(getattr(response, "status", None))


def _is_permanent(error: openai.OpenAIError) -> bool:
    status_code = getattr(error, "status_code", None)
    return (
        isinstance(status_code, int)
        and 400 <= status_code < 500
        and status_code not in {408, 409, 429}
    )
