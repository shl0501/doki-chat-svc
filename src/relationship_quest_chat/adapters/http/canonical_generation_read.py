"""Strict HTTP boundary for bounded canonical generation batch reads."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping

from fastapi import Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from relationship_quest_chat.adapters.http.bounded_calls import (
    BoundedCallCapacityExceeded,
    BoundedCallRunner,
)
from relationship_quest_chat.adapters.http.http_errors import http_exception
from relationship_quest_chat.application.canonical_generation_read import (
    MAX_CANONICAL_RESULT_BYTES,
)
from relationship_quest_chat.domain.turn_output import GenerationExecutionMode
from relationship_quest_chat.ports.chapter_run_repository import (
    CanonicalReadCapacityExceeded,
    CanonicalReadDeadlineExceeded,
    CanonicalResultsTooLarge,
    GenerationReference,
)

MAX_CANONICAL_REQUEST_BYTES = 64 * 1024
MAX_CANONICAL_RESPONSE_BYTES = 1024 * 1024
CANONICAL_REQUEST_READ_TIMEOUT_SECONDS = 1.0
CANONICAL_EXECUTION_TIMEOUT_SECONDS = 2.5


class GenerationReferenceBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: str = Field(alias="runId", min_length=1, max_length=128)
    client_message_id: str = Field(alias="clientMessageId", min_length=1, max_length=128)
    generation_job_id: str = Field(alias="generationJobId", min_length=1, max_length=128)
    attempt: int = Field(strict=True, gt=0, le=2_147_483_647)
    terminal_event_id: int = Field(
        alias="terminalEventId", strict=True, gt=0, le=9_223_372_036_854_775_807
    )
    execution_mode: GenerationExecutionMode = Field(alias="executionMode")

    def to_reference(self) -> GenerationReference:
        return GenerationReference(
            run_id=self.run_id,
            client_message_id=self.client_message_id,
            generation_job_id=self.generation_job_id,
            attempt=self.attempt,
            terminal_event_id=self.terminal_event_id,
            execution_mode=self.execution_mode,
        )


class CanonicalGenerationBatchBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    references: tuple[GenerationReferenceBody, ...] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def reject_duplicates(self):
        identities = tuple(item.to_reference() for item in self.references)
        if len(set(identities)) != len(identities):
            raise ValueError("duplicate references are not allowed")
        return self


async def canonical_generation_batch_response(
    request: Request,
    *,
    store,
    runner: BoundedCallRunner,
    user_id: str,
) -> Response:
    body = await _bounded_body(request)
    try:
        parsed_json = json.loads(body)
        parsed = CanonicalGenerationBatchBody.model_validate(parsed_json)
    except (UnicodeDecodeError, json.JSONDecodeError, ValidationError, TypeError, ValueError):
        raise http_exception(
            422,
            "CANONICAL_RESULTS_REQUEST_INVALID",
            "canonical generation batch request is invalid",
        ) from None

    references = tuple(item.to_reference() for item in parsed.references)
    deadline = asyncio.get_running_loop().time() + CANONICAL_EXECUTION_TIMEOUT_SECONDS
    try:
        async with asyncio.timeout_at(deadline):
            results = await runner.run(
                store.canonical_generation_results,
                references,
                user_id=user_id,
                deadline_monotonic=deadline,
            )
            encoded_items = tuple(_encode_result(result) for result in results)
            response_body = b'{"results":[' + b",".join(encoded_items) + b"]}"
    except BoundedCallCapacityExceeded as error:
        raise CanonicalReadCapacityExceeded("canonical read capacity is exhausted") from error
    except TimeoutError as error:
        raise CanonicalReadDeadlineExceeded("canonical read deadline expired") from error

    if len(response_body) > MAX_CANONICAL_RESPONSE_BYTES:
        raise CanonicalResultsTooLarge("canonical batch response exceeds 1 MiB")
    return Response(response_body, media_type="application/json")


async def _bounded_body(request: Request) -> bytes:
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            declared = int(content_length)
        except ValueError:
            raise http_exception(
                422,
                "CANONICAL_RESULTS_REQUEST_INVALID",
                "Content-Length must be a non-negative integer",
            ) from None
        if declared < 0:
            raise http_exception(
                422,
                "CANONICAL_RESULTS_REQUEST_INVALID",
                "Content-Length must be a non-negative integer",
            )
        if declared > MAX_CANONICAL_REQUEST_BYTES:
            raise CanonicalResultsTooLarge("canonical batch request exceeds 64 KiB")

    body = bytearray()
    try:
        async with asyncio.timeout(CANONICAL_REQUEST_READ_TIMEOUT_SECONDS):
            async for chunk in request.stream():
                if len(body) + len(chunk) > MAX_CANONICAL_REQUEST_BYTES:
                    raise CanonicalResultsTooLarge(
                        "canonical batch request exceeds 64 KiB"
                    )
                body.extend(chunk)
    except TimeoutError as error:
        raise CanonicalReadDeadlineExceeded("canonical request body timed out") from error
    return bytes(body)


def _encode_result(result: Mapping[str, object]) -> bytes:
    encoded = json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(encoded) > MAX_CANONICAL_RESULT_BYTES:
        raise CanonicalResultsTooLarge("canonical result exceeds 48 KiB")
    return encoded


__all__ = [
    "CanonicalGenerationBatchBody",
    "GenerationReferenceBody",
    "canonical_generation_batch_response",
]
