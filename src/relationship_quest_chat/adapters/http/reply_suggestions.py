"""Internal authenticated JSON endpoint; recommendation failures are isolated."""

from __future__ import annotations

import asyncio
import hmac
import json
import re
from typing import Literal

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from relationship_quest_chat.application.errors import BoundedCallCapacityExceeded
from relationship_quest_chat.application.reply_suggestion_execution import (
    SuggestionCapacityExceeded,
)
from relationship_quest_chat.application.reply_suggestions import ReplySuggestionNotReady
from relationship_quest_chat.ports.chapter_run_repository import UnknownRun
from relationship_quest_chat.ports.reply_suggestion_repository import ReplySuggestionNotFound

from .http_errors import error_response


class ReplySuggestionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    basedOnTurnNo: int = Field(strict=True, ge=0, le=2**31 - 1)


class ReplySuggestionItemBody(BaseModel):
    id: str
    text: str


class ReplySuggestionResponseBody(BaseModel):
    runId: str
    basedOnTurnNo: int = Field(ge=0, le=2**31 - 1)
    status: Literal["not_requested", "generating", "ready", "disabled", "stale", "unavailable"]
    suggestionSetId: str | None = None
    suggestions: list[ReplySuggestionItemBody] = Field(default_factory=list)
    reasonCode: str | None = None
    retryAfterMs: int | None = None


def create_reply_suggestions_router(service, *, internal_token):
    router = APIRouter()

    def error(status, code):
        response = error_response(status, code, retryable=status == 503)
        response.headers["Cache-Control"] = "no-store"
        return response

    async def handle(request: Request, run_id: str):
        expected = internal_token()
        supplied = request.headers.get("X-RQC-Internal-Token", "")
        user_id = request.headers.get("X-User-Id", "").strip()
        if (
            not expected
            or not supplied
            or not hmac.compare_digest(expected.encode(), supplied.encode())
        ):
            return error(401, "INTERNAL_AUTHENTICATION_REQUIRED")
        if not 1 <= len(user_id) <= 128:
            return error(401, "AUTHENTICATION_REQUIRED")
        try:
            if request.method == "POST":
                raw = bytearray()
                async with asyncio.timeout(1.0):
                    async for chunk in request.stream():
                        raw.extend(chunk)
                        if len(raw) > 1024:
                            return error(413, "REQUEST_TOO_LARGE")
                if request.query_params:
                    return error(422, "INVALID_REQUEST")
                body = ReplySuggestionBody.model_validate(json.loads(raw))
            else:
                pairs = list(request.query_params.multi_items())
                if (
                    len(pairs) != 1
                    or pairs[0][0] != "basedOnTurnNo"
                    or re.fullmatch(r"0|[1-9][0-9]{0,9}", pairs[0][1]) is None
                ):
                    return error(422, "INVALID_REQUEST")
                body = ReplySuggestionBody(basedOnTurnNo=int(pairs[0][1]))
        except (ValueError, ValidationError):
            return error(422, "INVALID_REQUEST")
        except TimeoutError:
            return error(408, "REQUEST_TIMEOUT")
        try:
            instance = service()
            method = instance.request if request.method == "POST" else instance.get
            async with asyncio.timeout(1.9):
                result = await method(
                    run_id=run_id, user_id=user_id, based_on_turn_no=body.basedOnTurnNo
                )
        except (ReplySuggestionNotFound, UnknownRun):
            return error(404, "RUN_NOT_FOUND")
        except ReplySuggestionNotReady:
            return error(409, "TURN_NOT_READY")
        except (SuggestionCapacityExceeded, BoundedCallCapacityExceeded):
            return error(503, "SUGGESTIONS_CAPACITY_EXCEEDED")
        except Exception:
            return error(503, "SUGGESTIONS_UNAVAILABLE")
        return JSONResponse(
            result.to_wire(),
            status_code=202 if request.method == "POST" and result.status == "generating" else 200,
            headers={"Cache-Control": "no-store"},
        )

    path = "/v1/runs/{run_id}/reply-suggestions"
    router.add_api_route(
        path,
        handle,
        methods=["POST"],
        operation_id="request_reply_suggestions",
        response_model=ReplySuggestionResponseBody,
        responses={202: {"model": ReplySuggestionResponseBody}},
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {
                    "application/json": {"schema": ReplySuggestionBody.model_json_schema()}
                },
            }
        },
    )
    router.add_api_route(
        path,
        handle,
        methods=["GET"],
        operation_id="get_reply_suggestions",
        response_model=ReplySuggestionResponseBody,
        openapi_extra={
            "parameters": [
                {
                    "name": "basedOnTurnNo",
                    "in": "query",
                    "required": True,
                    "schema": {"type": "integer", "minimum": 0, "maximum": 2**31 - 1},
                }
            ]
        },
    )
    return router
