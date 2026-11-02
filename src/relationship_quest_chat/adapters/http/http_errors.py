"""HTTP exception table for the chat-svc adapter.

Application and port exceptions carry meaning. This module is the only place
that turns those types into the public `detail.error` envelope. Route handlers
must not catch use-case exceptions.

Java analogue: `@ControllerAdvice` + an error-code enum.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from relationship_quest_chat.adapters.http.bounded_calls import BoundedCallCapacityExceeded
from relationship_quest_chat.adapters.http.draft_stream import DraftStreamUnavailable
from relationship_quest_chat.adapters.storage.postgres.capacity_accounting import CapacityFull
from relationship_quest_chat.adapters.storage.postgres.lifecycle import (
    LifecycleBacklogFull,
    LifecycleCommandConflict,
)
from relationship_quest_chat.application.errors import (
    AssessmentBacklog,
    AssessmentBarrierTimeout,
    BadRequest,
    CatalogUnresolvable,
    ChapterNotActive,
    ChapterNotAvailable,
    ChapterNotFound,
    ChapterNotInCharacter,
    CharacterNotFound,
    ContentNotPublished,
    ContentReleaseInvalid,
    GenerationCapacityExceeded,
    GenerationFailure,
    IdempotencyKeyReused,
    InvalidPagination,
    LocaleNotAvailable,
    LocaleSwitchIncompatible,
    OpeningWindowClosed,
    ProviderUnconfigured,
    RunNotFound,
    RuntimeUseCaseError,
    SafetyEvaluationFailed,
    SafetyPolicyBlocked,
    SessionCreateFailed,
    TurnSuperseded,
)
from relationship_quest_chat.config import error_observability_enabled
from relationship_quest_chat.operations.events import emit_operational_event, is_error_code
from relationship_quest_chat.ports.chapter_run_repository import (
    AssessmentCapacityExceeded,
    CanonicalReadCapacityExceeded,
    CanonicalReadDeadlineExceeded,
    CanonicalResultsConflict,
    CanonicalResultsTooLarge,
    CanonicalResultsUnavailable,
    ConcurrentRunUpdate,
    GenerationInProgress,
    RunLocaleSwitchBusy,
    RunLocaleSwitchRejected,
    UnknownRun,
)
from relationship_quest_chat.ports.content_registry import ContentSourceError

LOGGER = logging.getLogger(__name__)
_MAX_LOGGED_MESSAGE = 300


class LastEventIdInvalid(ValueError):
    """`Last-Event-ID` is missing as an integer. HTTP-boundary only."""

    def __init__(self) -> None:
        super().__init__("Last-Event-ID must be a non-negative integer")


def error_detail(
    code: str,
    message: str | None = None,
    *,
    retryable: bool = False,
    **extra: Any,
) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "retryable": retryable}
    if message is not None:
        error["message"] = message
    error.update(extra)
    return {"error": error}


def error_response(
    status_code: int,
    code: str,
    message: str | None = None,
    *,
    retryable: bool = False,
    request_id: str | None = None,
    **extra: Any,
) -> JSONResponse:
    payload: dict[str, Any] = {"detail": error_detail(code, message, retryable=retryable, **extra)}
    if request_id is not None:
        payload["requestId"] = request_id
    response = JSONResponse(status_code=status_code, content=payload)
    if request_id is not None:
        response.headers["X-Request-Id"] = request_id
    return response


def http_exception(
    status_code: int,
    code: str,
    message: str,
    *,
    retryable: bool = False,
    **extra: Any,
) -> HTTPException:
    return HTTPException(
        status_code=status_code,
        detail=error_detail(code, message, retryable=retryable, **extra),
    )


def _run_id(request: Request) -> str | None:
    value = request.path_params.get("run_id")
    return value if isinstance(value, str) else None


def _mutating_run(request: Request) -> bool:
    path = request.url.path
    return path.endswith(("/messages", "/messages:stream", "/finalize"))


def _run_extras(request: Request) -> dict[str, Any]:
    extras: dict[str, Any] = {}
    run_id = _run_id(request)
    if run_id is not None:
        extras["runId"] = run_id
        if _mutating_run(request):
            extras["turnUnchanged"] = True
    return extras


def _character_message(request: Request, exc: BaseException) -> str:
    if request.url.path.startswith("/v1/me/characters/"):
        return "character not found"
    return str(exc)


def _key_error_message(_request: Request, exc: BaseException) -> str:
    return str(exc.args[0]) if exc.args else str(exc)


Envelope = Callable[[Request, BaseException], dict[str, Any]]


@dataclass(frozen=True, slots=True)
class HttpMapping:
    status_code: int
    envelope: Envelope


def _static(
    code: str,
    *,
    retryable: bool,
    message: str | None | Callable[[Request, BaseException], str] = None,
    extras: Callable[[Request, BaseException], Mapping[str, Any]] | None = None,
    include_message: bool = True,
) -> Envelope:
    def build(request: Request, exc: BaseException) -> dict[str, Any]:
        resolved: str | None
        if not include_message:
            resolved = None
        elif callable(message):
            resolved = message(request, exc)
        elif message is None:
            resolved = str(exc)
        else:
            resolved = message
        extra = dict(extras(request, exc)) if extras is not None else {}
        return error_detail(code, resolved, retryable=retryable, **extra)

    return build


HTTP_EXCEPTION_TABLE: tuple[tuple[type[BaseException], HttpMapping], ...] = (
    (
        CapacityFull,
        HttpMapping(
            503,
            _static(
                "RUN_EVENT_CAPACITY_EXCEEDED",
                retryable=True,
                message="durable result delivery capacity is full",
            ),
        ),
    ),
    (
        LifecycleCommandConflict,
        HttpMapping(
            409,
            _static(
                "LIFECYCLE_COMMAND_CONFLICT",
                retryable=False,
                message="lifecycle command conflicts with an accepted operation",
            ),
        ),
    ),
    (
        LifecycleBacklogFull,
        HttpMapping(
            503,
            _static(
                "LIFECYCLE_BACKLOG_FULL",
                retryable=True,
                message="lifecycle command backlog is full",
            ),
        ),
    ),
    (
        UnknownRun,
        HttpMapping(
            404,
            _static(
                "RUN_NOT_FOUND",
                retryable=False,
                message="session not found",
                extras=lambda request, _exc: _run_extras(request),
            ),
        ),
    ),
    (
        CanonicalResultsUnavailable,
        HttpMapping(
            404,
            _static(
                "CANONICAL_RESULTS_UNAVAILABLE",
                retryable=False,
                message="canonical generation results are unavailable",
            ),
        ),
    ),
    (
        CanonicalResultsConflict,
        HttpMapping(
            409,
            _static(
                "CANONICAL_RESULTS_CONFLICT",
                retryable=False,
                message="canonical generation references do not match",
            ),
        ),
    ),
    (
        CanonicalResultsTooLarge,
        HttpMapping(
            413,
            _static(
                "CANONICAL_RESULTS_TOO_LARGE",
                retryable=False,
                message="canonical generation batch is too large",
            ),
        ),
    ),
    (
        CanonicalReadCapacityExceeded,
        HttpMapping(
            503,
            _static(
                "CANONICAL_READ_CAPACITY_EXCEEDED",
                retryable=True,
                message="canonical generation read capacity is exhausted",
            ),
        ),
    ),
    (
        CanonicalReadDeadlineExceeded,
        HttpMapping(
            503,
            _static(
                "CANONICAL_READ_DEADLINE_EXCEEDED",
                retryable=True,
                message="canonical generation read deadline expired",
            ),
        ),
    ),
    (
        DraftStreamUnavailable,
        HttpMapping(
            503,
            _static(
                "DRAFT_STREAM_UNAVAILABLE",
                retryable=True,
                message="draft stream is unavailable",
                extras=lambda _request, _exc: {"turnUnchanged": True},
            ),
        ),
    ),
    (
        CharacterNotFound,
        HttpMapping(
            404,
            _static("CHARACTER_NOT_FOUND", retryable=False, message=_character_message),
        ),
    ),
    (
        ChapterNotFound,
        HttpMapping(
            404,
            _static("CHAPTER_NOT_FOUND", retryable=False, message=_key_error_message),
        ),
    ),
    (
        LocaleNotAvailable,
        HttpMapping(
            409,
            _static("LOCALE_NOT_AVAILABLE", retryable=False, message=_key_error_message),
        ),
    ),
    (
        LocaleSwitchIncompatible,
        HttpMapping(409, _static("LOCALE_SWITCH_INCOMPATIBLE", retryable=False)),
    ),
    (
        RunLocaleSwitchBusy,
        HttpMapping(409, _static("RUN_LOCALE_SWITCH_BUSY", retryable=True)),
    ),
    (
        RunLocaleSwitchRejected,
        HttpMapping(409, _static("RUN_LOCALE_SWITCH_REJECTED", retryable=False)),
    ),
    (
        RunNotFound,
        HttpMapping(
            404,
            _static(
                "RUN_NOT_FOUND",
                retryable=False,
                message="session not found",
                extras=lambda request, _exc: _run_extras(request),
            ),
        ),
    ),
    (
        ChapterNotActive,
        HttpMapping(
            409,
            _static(
                "CHAPTER_NOT_ACTIVE",
                retryable=False,
                extras=lambda request, _exc: _run_extras(request),
            ),
        ),
    ),
    (
        ChapterNotAvailable,
        HttpMapping(409, _static("CHAPTER_NOT_AVAILABLE", retryable=False)),
    ),
    (
        BoundedCallCapacityExceeded,
        HttpMapping(429, _static("GENERATION_CAPACITY_EXCEEDED", retryable=True)),
    ),
    (
        GenerationCapacityExceeded,
        HttpMapping(429, _static("GENERATION_CAPACITY_EXCEEDED", retryable=True)),
    ),
    (
        GenerationInProgress,
        HttpMapping(
            409,
            _static(
                "GENERATION_IN_PROGRESS",
                retryable=True,
                extras=lambda request, _exc: _run_extras(request),
            ),
        ),
    ),
    (
        AssessmentCapacityExceeded,
        HttpMapping(503, _static("ASSESSMENT_CAPACITY_EXCEEDED", retryable=True)),
    ),
    (
        AssessmentBacklog,
        HttpMapping(409, _static("ASSESSMENT_BACKLOG", retryable=True)),
    ),
    (
        IdempotencyKeyReused,
        HttpMapping(409, _static("IDEMPOTENCY_KEY_REUSED", retryable=False)),
    ),
    (
        TurnSuperseded,
        HttpMapping(409, _static("TURN_SUPERSEDED", retryable=False)),
    ),
    (
        OpeningWindowClosed,
        HttpMapping(
            409,
            _static(
                "OPENING_WINDOW_CLOSED",
                retryable=False,
                extras=lambda request, _exc: _run_extras(request),
            ),
        ),
    ),
    (
        ConcurrentRunUpdate,
        HttpMapping(
            409,
            _static(
                "RUN_CONCURRENTLY_MODIFIED",
                retryable=True,
                message="run changed concurrently; refresh and retry",
                extras=lambda request, _exc: _run_extras(request),
            ),
        ),
    ),
    (
        GenerationFailure,
        HttpMapping(
            502,
            lambda _request, exc: error_detail(
                "GENERATION_FAILED",
                retryable=True,
                stage=exc.stage,
                turnUnchanged=exc.turn_unchanged,
            ),
        ),
    ),
    (
        AssessmentBarrierTimeout,
        HttpMapping(
            503,
            lambda _request, exc: error_detail(
                "FINAL_BARRIER_TIMEOUT",
                retryable=True,
                turnUnchanged=exc.turn_unchanged,
            ),
        ),
    ),
    (
        SafetyPolicyBlocked,
        HttpMapping(
            422,
            lambda _request, exc: error_detail(
                "SAFETY_POLICY_BLOCKED",
                retryable=False,
                reasonCode=exc.reason_code,
            ),
        ),
    ),
    (
        SafetyEvaluationFailed,
        HttpMapping(
            503,
            _static(
                "SAFETY_EVALUATION_FAILED",
                retryable=True,
                include_message=False,
            ),
        ),
    ),
    (
        ProviderUnconfigured,
        HttpMapping(503, _static("PROVIDER_UNCONFIGURED", retryable=False)),
    ),
    (
        SessionCreateFailed,
        HttpMapping(503, _static("SESSION_CREATE_FAILED", retryable=True)),
    ),
    (
        CatalogUnresolvable,
        HttpMapping(500, _static("CATALOG_UNRESOLVABLE", retryable=False)),
    ),
    (
        ContentNotPublished,
        HttpMapping(503, _static("CONTENT_NOT_PUBLISHED", retryable=True)),
    ),
    (
        ContentReleaseInvalid,
        HttpMapping(500, _static("CONTENT_RELEASE_INVALID", retryable=False)),
    ),
    (
        ContentSourceError,
        HttpMapping(500, _static("CATALOG_UNRESOLVABLE", retryable=False)),
    ),
    (
        InvalidPagination,
        HttpMapping(400, _static("INVALID_PAGINATION", retryable=False)),
    ),
    (
        LastEventIdInvalid,
        HttpMapping(
            400,
            _static(
                "LAST_EVENT_ID_INVALID",
                retryable=False,
                extras=lambda request, _exc: (
                    {"runId": request.path_params["run_id"]}
                    if "run_id" in request.path_params
                    else {}
                ),
            ),
        ),
    ),
    (
        ChapterNotInCharacter,
        HttpMapping(400, _static("CHAPTER_NOT_IN_CHARACTER", retryable=False)),
    ),
    (
        BadRequest,
        HttpMapping(400, _static("BAD_REQUEST", retryable=False)),
    ),
    (
        RuntimeUseCaseError,
        HttpMapping(
            400,
            _static(
                "RUNTIME_ERROR",
                retryable=True,
                extras=lambda request, _exc: _run_extras(request),
            ),
        ),
    ),
)


def _handler_for(mapping: HttpMapping):
    async def handle(request: Request, exc: BaseException) -> JSONResponse:
        envelope = mapping.envelope(request, exc)
        if error_observability_enabled():
            _record_error_mapping(request, exc, mapping.status_code, envelope)
        response = JSONResponse(
            status_code=mapping.status_code,
            content={"detail": envelope},
        )
        retry_after = getattr(exc, "retry_after_seconds", None)
        if isinstance(retry_after, (int, float)) and retry_after > 0:
            response.headers["Retry-After"] = str(max(1, int(retry_after)))
        return response

    return handle


def _envelope_code(envelope: Mapping[str, Any]) -> str | None:
    error = envelope.get("error")
    code = error.get("code") if isinstance(error, Mapping) else None
    if code is None:
        code = envelope.get("code")
    return code if isinstance(code, str) else None


def _route_template(request: Request) -> str:
    route = request.scope.get("route")
    template = getattr(route, "path", None)
    return template if isinstance(template, str) else "<unmatched>"


def _safe_message(exc: BaseException, limit: int = _MAX_LOGGED_MESSAGE) -> str:
    """예외 메시지를 한 줄로 접고 길이를 자른다. 사용자 발화가 섞여도 300자를 넘지 않는다."""

    text = " ".join(str(exc).split())
    return text[:limit]


def _record_error_mapping(
    request: Request,
    exc: BaseException,
    status_code: int,
    envelope: Mapping[str, Any],
) -> None:
    """매핑된 오류 하나를 이벤트 한 줄로 남긴다. 5xx면 예외 메시지 줄을 하나 더 남긴다.

    기록 실패가 응답을 바꾸면 안 되므로, 검증을 통과하지 못한 맥락 필드는 빼고 다시
    시도하고 그래도 안 되면 포기한다.
    """

    code = _envelope_code(envelope)
    if is_error_code(code):
        # `http.request.completed`가 이 값을 그대로 싣는다. 검증을 통과한 값만 넘긴다.
        request.state.error_code = code
    fields: dict[str, object] = {
        "httpStatus": status_code,
        "exceptionType": type(exc).__name__,
        "route": _route_template(request),
    }
    if is_error_code(code):
        fields["errorCode"] = code
    request_id = getattr(request.state, "request_id", None)
    if request_id is not None:
        fields["requestId"] = request_id
    context = getattr(exc, "content_context", None)
    context_fields = dict(context) if isinstance(context, Mapping) else {}
    minimal = {"httpStatus": status_code, "route": fields["route"]}
    for attempt in ({**fields, **context_fields}, fields, minimal):
        try:
            emit_operational_event(LOGGER, "http.error_mapped", **attempt)
            break
        except ValueError:
            continue
    if status_code >= 500:
        LOGGER.warning(
            "http.error_mapped %s %s: %s",
            code,
            type(exc).__name__,
            _safe_message(exc),
            exc_info=exc,
        )


def register_exception_handlers(app: FastAPI) -> None:
    """Attach one FastAPI handler per mapped type. Most-specific type wins."""

    for exc_type, mapping in HTTP_EXCEPTION_TABLE:
        app.add_exception_handler(exc_type, _handler_for(mapping))

    @app.exception_handler(RequestValidationError)
    async def handle_request_validation(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        invalid_catalog_limit = request.url.path == "/v1/characters" and any(
            tuple(error.get("loc", ())) == ("query", "limit") for error in exc.errors()
        )
        if invalid_catalog_limit:
            return JSONResponse(
                status_code=400,
                content={
                    "detail": error_detail(
                        "INVALID_PAGINATION",
                        "catalog limit must be an integer",
                        retryable=False,
                    )
                },
            )
        return await request_validation_exception_handler(request, exc)
