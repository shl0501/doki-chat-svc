"""Private content-control router mounted by the chat-svc HTTP app."""

from __future__ import annotations

import hmac
import re
from inspect import isawaitable

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from starlette.responses import PlainTextResponse

from relationship_quest_chat.application.content_control.errors import (
    ContentControlAuthFailed,
    ContentControlConflict,
    ContentControlDependencyUnavailable,
    ContentControlError,
    ContentControlInputInvalid,
    ContentPackInvalid,
)
from relationship_quest_chat.application.content_control.service import (
    ContentControlService,
)

_RELEASE_ID = re.compile(r"release-[0-9a-f]{32}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")


def _status_for(error: ContentControlError) -> int:
    if isinstance(error, ContentControlAuthFailed):
        return 401
    if isinstance(error, ContentControlConflict):
        return 409
    if isinstance(error, ContentControlInputInvalid | ContentPackInvalid):
        return 422
    return 503


def error_response(error: ContentControlError) -> JSONResponse:
    body: dict[str, object] = {"code": error.code, "message": error.safe_summary}
    if error.metadata:
        body["metadata"] = dict(error.metadata)
    return JSONResponse(status_code=_status_for(error), content={"error": body})


class ArtifactBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    artifactUri: str = Field(min_length=1, max_length=512)
    artifactSha256: str
    questRevision: str

    @field_validator("artifactSha256")
    @classmethod
    def _sha(cls, value: str) -> str:
        if _SHA256.fullmatch(value) is None:
            raise ValueError("artifactSha256 must be a lowercase sha-256 hex digest")
        return value

    @field_validator("questRevision")
    @classmethod
    def _revision(cls, value: str) -> str:
        if _IDENTIFIER.fullmatch(value) is None:
            raise ValueError("questRevision must be a bounded identifier")
        return value


class PublishBody(ArtifactBody):
    expectedReleaseId: str

    @field_validator("expectedReleaseId")
    @classmethod
    def _release(cls, value: str) -> str:
        if _RELEASE_ID.fullmatch(value) is None:
            raise ValueError("expectedReleaseId must match release-<32 hex>")
        return value


def create_content_control_router(
    service: ContentControlService,
    auth_token: str,
) -> APIRouter:
    def _authenticate(request: Request) -> None:
        supplied = request.headers.get("X-RQC-Content-Control-Token")
        if supplied is None or not hmac.compare_digest(
            supplied.encode("utf-8"), auth_token.encode("utf-8")
        ):
            raise ContentControlAuthFailed(code="CONTENT_CONTROL_AUTHENTICATION_FAILED")

    router = APIRouter(
        prefix="/internal/content/v1",
        dependencies=[Depends(_authenticate)],
    )

    @router.get("/head")
    def head() -> dict[str, str | None]:
        return {"releaseId": service.head()}

    @router.post("/validate")
    def validate(body: ArtifactBody) -> dict[str, object]:
        result = service.validate(
            artifact_uri=body.artifactUri,
            artifact_sha256=body.artifactSha256,
            quest_revision=body.questRevision,
        )
        return {
            "closureDigest": result.closure_digest,
            "closureReport": result.closure_report,
        }

    @router.post("/publish")
    def publish(body: PublishBody) -> dict[str, object]:
        result = service.publish(
            artifact_uri=body.artifactUri,
            artifact_sha256=body.artifactSha256,
            quest_revision=body.questRevision,
            expected_release_id=body.expectedReleaseId,
        )
        return {
            "targetReleaseId": result.target_release_id,
            "verifyStatus": result.verify_status,
            "errorCode": result.error_code,
        }

    @router.post("/reconcile")
    def reconcile(body: PublishBody) -> dict[str, object]:
        result = service.reconcile(
            artifact_uri=body.artifactUri,
            artifact_sha256=body.artifactSha256,
            quest_revision=body.questRevision,
            expected_release_id=body.expectedReleaseId,
        )
        return {
            "outcome": result.outcome,
            "targetReleaseId": result.target_release_id,
            "verifyStatus": result.verify_status,
            "currentReleaseId": result.current_release_id,
        }

    return router


def register_content_control(
    app: object,
    service: ContentControlService,
    auth_token: str,
) -> None:
    """Mount the router and its error handlers on a FastAPI app."""
    from fastapi import FastAPI
    from fastapi.exceptions import RequestValidationError

    assert isinstance(app, FastAPI)
    app.include_router(create_content_control_router(service, auth_token))

    @app.exception_handler(ContentControlError)
    async def _handle(_request: Request, error: ContentControlError) -> JSONResponse:
        return error_response(error)

    previous = app.exception_handlers.get(RequestValidationError)

    @app.exception_handler(RequestValidationError)
    async def _handle_validation(request: Request, error: RequestValidationError):
        if request.url.path.startswith("/internal/content/v1"):
            return error_response(
                ContentControlInputInvalid(code="CONTENT_INPUT_INVALID")
            )
        if previous is not None:
            return await previous(request, error)
        from fastapi.exception_handlers import request_validation_exception_handler

        return await request_validation_exception_handler(request, error)

    previous_unexpected = app.exception_handlers.get(Exception) or app.exception_handlers.get(500)

    @app.exception_handler(Exception)
    async def _handle_unexpected(request: Request, error: Exception):
        if request.url.path.startswith("/internal/content/v1"):
            return error_response(
                ContentControlDependencyUnavailable(
                    code="CONTENT_DEPENDENCY_UNAVAILABLE"
                )
            )
        if previous_unexpected is not None:
            response = previous_unexpected(request, error)
            if isawaitable(response):
                return await response
            return response
        return PlainTextResponse("Internal Server Error", status_code=500)


__all__ = [
    "create_content_control_router",
    "error_response",
    "register_content_control",
]
