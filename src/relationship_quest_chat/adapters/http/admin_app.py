"""Standalone private FastAPI adapter for the Admin content control plane."""

from __future__ import annotations

from dataclasses import asdict, is_dataclass
from datetime import datetime
from enum import Enum
from typing import Annotated, Any

from fastapi import APIRouter, Depends, FastAPI, Path, Query, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from relationship_quest_chat.adapters.http.admin_auth import AdminRequestAuthenticator
from relationship_quest_chat.application.admin.assembly import AdminApplication
from relationship_quest_chat.application.admin.drafts import (
    CreateDraft,
    DraftMutationResult,
    SubmitDraft,
    UpdateDraft,
    ValidateDraft,
)
from relationship_quest_chat.application.admin.errors import (
    AdminAuthenticationFailed,
    AdminConflict,
    AdminDependencyUnavailable,
    AdminError,
    AdminForbidden,
    AdminInputInvalid,
    AdminNotFound,
    CharacterPackInvalid,
)
from relationship_quest_chat.application.admin.promotions import PromoteDraft
from relationship_quest_chat.application.admin.rbac import ChangePrincipalStatus, ChangeRole
from relationship_quest_chat.application.admin.reviews import ReviewDraft
from relationship_quest_chat.domain.admin_control_plane import (
    ActorContext,
    AdminRole,
    AuditFilters,
    PrincipalStatus,
    ReviewDecision,
    SafeJsonObject,
)
from relationship_quest_chat.ports.admin_control_plane import AdminRepository

_MAX_VERSION = 2_147_483_647
_IDENTIFIER_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$"
_SHA256_PATTERN = r"^[0-9a-f]{64}$"
_RELEASE_ID_PATTERN = r"^release-[0-9a-f]{32}$"
IdentifierPath = Annotated[
    str,
    Path(min_length=1, max_length=128, pattern=_IDENTIFIER_PATTERN),
]


class _RequestModel(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=False)


class CreateDraftBody(_RequestModel):
    artifact_uri: str = Field(alias="artifactUri", min_length=1, max_length=500)
    artifact_sha256: str = Field(alias="artifactSha256", pattern=_SHA256_PATTERN)
    quest_revision: str = Field(alias="questRevision", pattern=_IDENTIFIER_PATTERN)
    release_notes: str | None = Field(default=None, alias="releaseNotes", max_length=2_000)

    @field_validator("artifact_uri", "release_notes")
    @classmethod
    def reject_nul(cls, value: str | None) -> str | None:
        if value is not None and "\x00" in value:
            raise ValueError("control character")
        return value


class UpdateDraftBody(CreateDraftBody):
    expected_draft_version: int = Field(
        alias="expectedDraftVersion",
        strict=True,
        ge=1,
        le=_MAX_VERSION,
    )


class ValidateDraftBody(_RequestModel):
    expected_draft_version: int = Field(
        alias="expectedDraftVersion",
        strict=True,
        ge=1,
        le=_MAX_VERSION,
    )


class DraftVersionBody(_RequestModel):
    draft_version: int = Field(
        alias="draftVersion",
        strict=True,
        ge=1,
        le=_MAX_VERSION,
    )


class ReviewDraftBody(DraftVersionBody):
    reason: str = Field(min_length=1, max_length=500)

    @field_validator("reason")
    @classmethod
    def trim_reason(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed or "\x00" in trimmed:
            raise ValueError("invalid reason")
        return trimmed


class PromoteDraftBody(DraftVersionBody):
    expected_release_id: str = Field(alias="expectedReleaseId", pattern=_RELEASE_ID_PATTERN)
    source_environment: str | None = Field(
        default=None,
        alias="sourceEnvironment",
        pattern=_IDENTIFIER_PATTERN,
    )
    source_release_id: str | None = Field(
        default=None,
        alias="sourceReleaseId",
        pattern=_RELEASE_ID_PATTERN,
    )

    @model_validator(mode="after")
    def require_paired_lineage(self) -> PromoteDraftBody:
        if (self.source_environment is None) != (self.source_release_id is None):
            raise ValueError("source lineage must be paired")
        return self


class ReasonBody(_RequestModel):
    reason: str = Field(min_length=1, max_length=500)

    @field_validator("reason")
    @classmethod
    def trim_reason(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed or "\x00" in trimmed:
            raise ValueError("invalid reason")
        return trimmed


class GrantRoleBody(ReasonBody):
    role: AdminRole


def _error_status(error: AdminError) -> int:
    if isinstance(error, AdminAuthenticationFailed):
        return status.HTTP_401_UNAUTHORIZED
    if isinstance(error, AdminForbidden):
        return status.HTTP_403_FORBIDDEN
    if isinstance(error, AdminNotFound):
        return status.HTTP_404_NOT_FOUND
    if isinstance(error, AdminConflict):
        return status.HTTP_409_CONFLICT
    if isinstance(error, AdminInputInvalid | CharacterPackInvalid):
        return status.HTTP_422_UNPROCESSABLE_CONTENT
    return status.HTTP_503_SERVICE_UNAVAILABLE


def _error_body(error: AdminError) -> dict[str, object]:
    payload: dict[str, object] = {
        "code": error.code,
        "message": error.safe_summary,
    }
    if error.metadata:
        payload["metadata"] = dict(error.metadata)
    return {"error": payload}


def _wire_value(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, SafeJsonObject):
        return {key: _wire_value(item) for key, item in value.items()}
    if isinstance(value, tuple | list):
        return [_wire_value(item) for item in value]
    if isinstance(value, dict):
        return {key: _wire_value(item) for key, item in value.items()}
    if is_dataclass(value) and not isinstance(value, type):
        return _wire_value(asdict(value))
    return value


def _draft_summary(summary: Any) -> dict[str, object]:
    return {
        "draftId": summary.id,
        "state": summary.state.value,
        "draftVersion": summary.draft_version,
        "artifactSha256": summary.artifact_sha256,
        "questRevision": summary.quest_revision,
        "closureDigest": summary.closure_digest,
        "createdBy": summary.created_by,
        "submittedBy": summary.submitted_by,
        "createdAt": summary.created_at.isoformat(),
        "updatedAt": summary.updated_at.isoformat(),
        "validatedAt": (
            summary.validated_at.isoformat() if summary.validated_at is not None else None
        ),
        "submittedAt": (
            summary.submitted_at.isoformat() if summary.submitted_at is not None else None
        ),
    }


def _page(items: tuple[Any, ...], next_cursor: str | None, serializer: Any) -> dict[str, object]:
    return {
        "items": [serializer(item) for item in items],
        "nextCursor": next_cursor,
    }


def _draft_mutation(result: DraftMutationResult, *, operation: str) -> dict[str, object]:
    body: dict[str, object] = {
        "draftId": result.draft_id,
        "draftVersion": result.draft_version,
        "state": result.state.value,
        "artifactSha256": result.artifact_sha256,
        "closureDigest": result.closure_digest,
    }
    if operation in {"submit", "review"}:
        body["auditId"] = result.audit_id
    if operation == "review":
        body["reviewId"] = result.review_id
        body["decision"] = result.decision.value if result.decision is not None else None
    if operation == "validate":
        body["closureReport"] = _wire_value(result.closure_report)
    return body


def _promotion_result(promotion: Any) -> dict[str, object]:
    return {
        "promotionId": promotion.id,
        "state": promotion.state.value,
        "environment": promotion.environment,
        "sourceEnvironment": promotion.source_environment,
        "sourceReleaseId": promotion.source_release_id,
        "targetReleaseId": promotion.target_release_id,
        "artifactSha256": promotion.artifact_sha256,
        "closureDigest": promotion.closure_digest,
        "verifyStatus": (
            promotion.verify_status.value if promotion.verify_status is not None else None
        ),
        "errorCode": promotion.error_code,
    }


def _promotion_summary(promotion: Any) -> dict[str, object]:
    return {
        "promotionId": promotion.id,
        "draftId": promotion.draft_id,
        "draftVersion": promotion.draft_version,
        "environment": promotion.environment,
        "state": promotion.state.value,
        "actorId": promotion.actor_id,
        "reviewId": promotion.review_id,
        "artifactSha256": promotion.artifact_sha256,
        "closureDigest": promotion.closure_digest,
        "expectedReleaseId": promotion.expected_release_id,
        "sourceEnvironment": promotion.source_environment,
        "sourceReleaseId": promotion.source_release_id,
        "targetReleaseId": promotion.target_release_id,
        "verifyStatus": (
            promotion.verify_status.value if promotion.verify_status is not None else None
        ),
        "errorCode": promotion.error_code,
        "createdAt": promotion.created_at.isoformat(),
        "completedAt": (
            promotion.completed_at.isoformat() if promotion.completed_at is not None else None
        ),
    }


def _principal_summary(principal: Any) -> dict[str, object]:
    return {
        "actorId": principal.actor_id,
        "status": principal.status.value,
        "createdAt": principal.created_at.isoformat(),
        "updatedAt": principal.updated_at.isoformat(),
    }


def _audit_summary(event: Any) -> dict[str, object]:
    return {
        "auditId": event.id,
        "actorId": event.actor_id,
        "action": event.action,
        "targetType": event.target_type,
        "targetId": event.target_id,
        "requestId": event.request_id,
        "idempotencyKey": event.idempotency_key,
        "metadata": _wire_value(event.metadata),
        "createdAt": event.created_at.isoformat(),
    }


def create_admin_app(
    application: AdminApplication,
    auth_token: str,
    *,
    actor_repository: AdminRepository,
) -> FastAPI:
    """Create the Admin-only ASGI application without environment or network I/O."""

    app = FastAPI(title="Relationship Quest Private Admin API")
    app.state.admin_application = application
    authenticator = AdminRequestAuthenticator(actor_repository, auth_token)
    actor_dependency = Depends(authenticator)
    router = APIRouter(prefix="/admin/v1", dependencies=[])

    @app.exception_handler(AdminError)
    async def handle_admin_error(_request: Request, error: AdminError) -> JSONResponse:
        return JSONResponse(status_code=_error_status(error), content=_error_body(error))

    @app.exception_handler(RequestValidationError)
    async def handle_request_validation(
        _request: Request,
        _error: RequestValidationError,
    ) -> JSONResponse:
        error = AdminInputInvalid(code="ADMIN_INPUT_INVALID")
        return JSONResponse(status_code=422, content=_error_body(error))

    @app.exception_handler(Exception)
    async def handle_unexpected_error(_request: Request, _error: Exception) -> JSONResponse:
        error = AdminDependencyUnavailable(code="ADMIN_DEPENDENCY_UNAVAILABLE")
        return JSONResponse(status_code=503, content=_error_body(error))

    @router.get("/drafts")
    def list_drafts(
        limit: int = Query(default=20, ge=1, le=100),
        before: str | None = Query(default=None, max_length=512),
        actor: ActorContext = actor_dependency,
    ) -> dict[str, object]:
        page = application.queries.list_drafts(actor=actor, limit=limit, before=before)
        return _page(page.items, page.next_cursor, _draft_summary)

    @router.post("/drafts", status_code=201)
    def create_draft(
        body: CreateDraftBody,
        actor: ActorContext = actor_dependency,
    ) -> dict[str, object]:
        result = application.drafts.create(
            actor=actor,
            command=CreateDraft(
                artifact_uri=body.artifact_uri,
                artifact_sha256=body.artifact_sha256,
                quest_revision=body.quest_revision,
                release_notes=body.release_notes,
            ),
        )
        return _draft_mutation(result, operation="create")

    @router.get("/drafts/{draft_id}")
    def get_draft(
        draft_id: IdentifierPath,
        actor: ActorContext = actor_dependency,
    ) -> dict[str, object]:
        return _draft_summary(application.queries.get_draft(actor=actor, draft_id=draft_id))

    @router.patch("/drafts/{draft_id}")
    def update_draft(
        draft_id: IdentifierPath,
        body: UpdateDraftBody,
        actor: ActorContext = actor_dependency,
    ) -> dict[str, object]:
        result = application.drafts.update(
            actor=actor,
            command=UpdateDraft(
                draft_id=draft_id,
                expected_draft_version=body.expected_draft_version,
                artifact_uri=body.artifact_uri,
                artifact_sha256=body.artifact_sha256,
                quest_revision=body.quest_revision,
                release_notes=body.release_notes,
            ),
        )
        return _draft_mutation(result, operation="update")

    @router.post("/drafts/{draft_id}/validate")
    def validate_draft(
        draft_id: IdentifierPath,
        body: ValidateDraftBody,
        actor: ActorContext = actor_dependency,
    ) -> dict[str, object]:
        result = application.drafts.validate(
            actor=actor,
            command=ValidateDraft(
                draft_id=draft_id,
                expected_draft_version=body.expected_draft_version,
            ),
        )
        return _draft_mutation(result, operation="validate")

    @router.post("/drafts/{draft_id}/submit")
    def submit_draft(
        draft_id: IdentifierPath,
        body: DraftVersionBody,
        actor: ActorContext = actor_dependency,
    ) -> dict[str, object]:
        result = application.drafts.submit(
            actor=actor,
            command=SubmitDraft(draft_id=draft_id, draft_version=body.draft_version),
        )
        return _draft_mutation(result, operation="submit")

    def review_draft(
        *,
        draft_id: str,
        body: ReviewDraftBody,
        actor: ActorContext,
        decision: ReviewDecision,
    ) -> dict[str, object]:
        command = ReviewDraft(
            draft_id=draft_id,
            draft_version=body.draft_version,
            decision=decision,
            reason=body.reason,
        )
        if decision is ReviewDecision.APPROVED:
            result = application.reviews.approve(actor=actor, command=command)
        else:
            result = application.reviews.reject(actor=actor, command=command)
        return _draft_mutation(result, operation="review")

    @router.post("/drafts/{draft_id}/approve")
    def approve_draft(
        draft_id: IdentifierPath,
        body: ReviewDraftBody,
        actor: ActorContext = actor_dependency,
    ) -> dict[str, object]:
        return review_draft(
            draft_id=draft_id,
            body=body,
            actor=actor,
            decision=ReviewDecision.APPROVED,
        )

    @router.post("/drafts/{draft_id}/reject")
    def reject_draft(
        draft_id: IdentifierPath,
        body: ReviewDraftBody,
        actor: ActorContext = actor_dependency,
    ) -> dict[str, object]:
        return review_draft(
            draft_id=draft_id,
            body=body,
            actor=actor,
            decision=ReviewDecision.REJECTED,
        )

    @router.post("/drafts/{draft_id}/promotions")
    def promote_draft(
        draft_id: IdentifierPath,
        body: PromoteDraftBody,
        actor: ActorContext = actor_dependency,
    ) -> dict[str, object]:
        promotion = application.promotions.promote(
            actor=actor,
            command=PromoteDraft(
                draft_id=draft_id,
                draft_version=body.draft_version,
                expected_release_id=body.expected_release_id,
                source_environment=body.source_environment,
                source_release_id=body.source_release_id,
            ),
        )
        return _promotion_result(promotion)

    @router.get("/promotions/{promotion_id}")
    def get_promotion(
        promotion_id: IdentifierPath,
        actor: ActorContext = actor_dependency,
    ) -> dict[str, object]:
        promotion = application.queries.get_promotion(
            actor=actor,
            promotion_id=promotion_id,
        )
        return _promotion_summary(promotion)

    @router.get("/promotions")
    def list_promotions(
        limit: int = Query(default=20, ge=1, le=100),
        before: str | None = Query(default=None, max_length=512),
        actor: ActorContext = actor_dependency,
    ) -> dict[str, object]:
        page = application.queries.list_promotions(actor=actor, limit=limit, before=before)
        return _page(page.items, page.next_cursor, _promotion_summary)

    @router.get("/rbac/principals")
    def list_principals(
        limit: int = Query(default=20, ge=1, le=100),
        before: str | None = Query(default=None, max_length=512),
        actor: ActorContext = actor_dependency,
    ) -> dict[str, object]:
        page = application.queries.list_principals(actor=actor, limit=limit, before=before)
        return _page(page.items, page.next_cursor, _principal_summary)

    @router.post("/rbac/principals/{actor_id}/roles")
    def grant_role(
        actor_id: IdentifierPath,
        body: GrantRoleBody,
        actor: ActorContext = actor_dependency,
    ) -> dict[str, object]:
        result = application.rbac.grant(
            actor=actor,
            command=ChangeRole(actor_id=actor_id, role=body.role, reason=body.reason),
        )
        return {"actorId": result.actor_id, "role": result.role.value}

    @router.delete("/rbac/principals/{actor_id}/roles/{role}")
    def revoke_role(
        actor_id: IdentifierPath,
        role: AdminRole,
        body: ReasonBody,
        actor: ActorContext = actor_dependency,
    ) -> dict[str, object]:
        result = application.rbac.revoke(
            actor=actor,
            command=ChangeRole(actor_id=actor_id, role=role, reason=body.reason),
        )
        return {"actorId": result.actor_id, "role": result.role.value}

    def change_principal_status(
        *,
        actor_id: str,
        body: ReasonBody,
        actor: ActorContext,
        principal_status: PrincipalStatus,
    ) -> dict[str, object]:
        command = ChangePrincipalStatus(
            actor_id=actor_id,
            status=principal_status,
            reason=body.reason,
        )
        if principal_status is PrincipalStatus.ACTIVE:
            result = application.rbac.activate(actor=actor, command=command)
        else:
            result = application.rbac.deactivate(actor=actor, command=command)
        return {"actorId": result.actor_id, "status": result.status.value}

    @router.post("/rbac/principals/{actor_id}/activate")
    def activate_principal(
        actor_id: IdentifierPath,
        body: ReasonBody,
        actor: ActorContext = actor_dependency,
    ) -> dict[str, object]:
        return change_principal_status(
            actor_id=actor_id,
            body=body,
            actor=actor,
            principal_status=PrincipalStatus.ACTIVE,
        )

    @router.post("/rbac/principals/{actor_id}/deactivate")
    def deactivate_principal(
        actor_id: IdentifierPath,
        body: ReasonBody,
        actor: ActorContext = actor_dependency,
    ) -> dict[str, object]:
        return change_principal_status(
            actor_id=actor_id,
            body=body,
            actor=actor,
            principal_status=PrincipalStatus.INACTIVE,
        )

    @router.get("/audit")
    def list_audit(
        actor_id: str | None = Query(
            default=None,
            alias="actorId",
            min_length=1,
            max_length=128,
            pattern=_IDENTIFIER_PATTERN,
        ),
        action: str | None = Query(
            default=None,
            min_length=1,
            max_length=128,
            pattern=_IDENTIFIER_PATTERN,
        ),
        target_type: str | None = Query(
            default=None,
            alias="targetType",
            min_length=1,
            max_length=128,
            pattern=_IDENTIFIER_PATTERN,
        ),
        target_id: str | None = Query(
            default=None,
            alias="targetId",
            min_length=1,
            max_length=128,
            pattern=_IDENTIFIER_PATTERN,
        ),
        limit: int = Query(default=20, ge=1, le=100),
        before: str | None = Query(default=None, max_length=512),
        actor: ActorContext = actor_dependency,
    ) -> dict[str, object]:
        page = application.queries.list_audit(
            actor=actor,
            filters=AuditFilters(
                actor_id=actor_id,
                action=action,
                target_type=target_type,
                target_id=target_id,
            ),
            limit=limit,
            before=before,
        )
        return _page(page.items, page.next_cursor, _audit_summary)

    app.include_router(router)
    return app


__all__ = ["create_admin_app"]
