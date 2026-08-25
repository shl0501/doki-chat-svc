from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

from relationship_quest_chat.adapters.http.admin_app import create_admin_app
from relationship_quest_chat.application.admin.assembly import AdminApplication
from relationship_quest_chat.application.admin.queries import AdminPage, AdminQueryService
from relationship_quest_chat.application.admin.rbac import (
    ChangePrincipalStatus,
    ChangeRole,
    PrincipalStatusResult,
    RbacService,
    RoleChangeResult,
)
from relationship_quest_chat.domain.admin_control_plane import (
    ActorContext,
    AdminRole,
    AuditEvent,
    AuditFilters,
    Principal,
    PrincipalStatus,
    SafeJsonObject,
)
from tests.support.admin_fakes import FakeAdminRepository

TOKEN = "private-admin-token"
NOW = datetime(2026, 8, 25, 12, 0, tzinfo=UTC)
HEADERS = {
    "X-RQC-Admin-Token": TOKEN,
    "X-Actor-Id": "owner-a",
    "X-Request-Id": "request-owner",
    "Idempotency-Key": "idem-owner",
}


@dataclass
class RecordingRbac:
    calls: list[tuple[str, ActorContext, object]] = field(default_factory=list)

    def grant(self, *, actor: ActorContext, command: ChangeRole) -> RoleChangeResult:
        self.calls.append(("grant", actor, command))
        return RoleChangeResult(actor_id=command.actor_id, role=command.role)

    def revoke(self, *, actor: ActorContext, command: ChangeRole) -> RoleChangeResult:
        self.calls.append(("revoke", actor, command))
        return RoleChangeResult(actor_id=command.actor_id, role=command.role)

    def activate(
        self,
        *,
        actor: ActorContext,
        command: ChangePrincipalStatus,
    ) -> PrincipalStatusResult:
        self.calls.append(("activate", actor, command))
        return PrincipalStatusResult(actor_id=command.actor_id, status=command.status)

    def deactivate(
        self,
        *,
        actor: ActorContext,
        command: ChangePrincipalStatus,
    ) -> PrincipalStatusResult:
        self.calls.append(("deactivate", actor, command))
        return PrincipalStatusResult(actor_id=command.actor_id, status=command.status)


@dataclass
class RecordingQueries:
    principal_call: tuple[int, str | None] | None = None
    audit_call: tuple[AuditFilters, int, str | None] | None = None

    def list_principals(
        self,
        *,
        actor: ActorContext,
        limit: int = 20,
        before: str | None = None,
    ) -> AdminPage[Principal]:
        assert actor.roles == frozenset({AdminRole.OWNER})
        self.principal_call = (limit, before)
        return AdminPage(
            items=(
                Principal(
                    actor_id="owner-a",
                    status=PrincipalStatus.ACTIVE,
                    created_at=NOW,
                    updated_at=NOW,
                ),
            ),
            next_cursor="principal-next",
        )

    def list_audit(
        self,
        *,
        actor: ActorContext,
        filters: AuditFilters,
        limit: int = 20,
        before: str | None = None,
    ) -> AdminPage[AuditEvent]:
        assert actor.roles == frozenset({AdminRole.OWNER})
        self.audit_call = (filters, limit, before)
        return AdminPage(
            items=(
                AuditEvent(
                    id="audit_a",
                    actor_id="owner-a",
                    action="ROLE_GRANTED",
                    target_type="PRINCIPAL",
                    target_id="author-a",
                    request_id="request-owner",
                    idempotency_key="idem-owner",
                    metadata=SafeJsonObject({"actorId": "author-a", "role": "AUTHOR"}),
                    created_at=NOW,
                ),
            ),
            next_cursor="audit-next",
        )


class NeverCalled:
    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"service must not be called: {name}")


def _repository(
    *,
    roles: frozenset[AdminRole] = frozenset({AdminRole.OWNER}),
) -> FakeAdminRepository:
    repository = FakeAdminRepository()
    repository.seed_principal(
        Principal(
            actor_id="owner-a",
            status=PrincipalStatus.ACTIVE,
            created_at=NOW,
            updated_at=NOW,
        ),
        roles=roles,
    )
    return repository


def _client(
    *,
    rbac: object | None = None,
    queries: object | None = None,
    repository: FakeAdminRepository | None = None,
) -> TestClient:
    unavailable = NeverCalled()
    application = AdminApplication(
        drafts=unavailable,  # type: ignore[arg-type]
        reviews=unavailable,  # type: ignore[arg-type]
        rbac=rbac or RecordingRbac(),  # type: ignore[arg-type]
        queries=queries or RecordingQueries(),  # type: ignore[arg-type]
        promotions=unavailable,  # type: ignore[arg-type]
    )
    return TestClient(
        create_admin_app(
            application,
            TOKEN,
            actor_repository=repository or _repository(),
        ),
        raise_server_exceptions=False,
    )


def test_role_grant_and_revoke_map_explicit_role_and_trimmed_reason() -> None:
    rbac = RecordingRbac()
    client = _client(rbac=rbac)

    granted = client.post(
        "/admin/v1/rbac/principals/author-a/roles",
        headers=HEADERS,
        json={"role": "AUTHOR", "reason": " initial author "},
    )
    revoked = client.request(
        "DELETE",
        "/admin/v1/rbac/principals/author-a/roles/AUTHOR",
        headers=HEADERS,
        json={"reason": " access removed "},
    )

    assert granted.json() == {"actorId": "author-a", "role": "AUTHOR"}
    assert revoked.json() == {"actorId": "author-a", "role": "AUTHOR"}
    assert [call[2] for call in rbac.calls] == [
        ChangeRole(actor_id="author-a", role=AdminRole.AUTHOR, reason="initial author"),
        ChangeRole(actor_id="author-a", role=AdminRole.AUTHOR, reason="access removed"),
    ]


@pytest.mark.parametrize(
    ("action", "status"),
    [
        ("activate", PrincipalStatus.ACTIVE),
        ("deactivate", PrincipalStatus.INACTIVE),
    ],
)
def test_principal_status_routes_map_exact_status(
    action: str,
    status: PrincipalStatus,
) -> None:
    rbac = RecordingRbac()

    response = _client(rbac=rbac).post(
        f"/admin/v1/rbac/principals/author-a/{action}",
        headers=HEADERS,
        json={"reason": " employment change "},
    )

    assert response.json() == {"actorId": "author-a", "status": status.value}
    assert rbac.calls[0][2] == ChangePrincipalStatus(
        actor_id="author-a",
        status=status,
        reason="employment change",
    )


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        (
            "POST",
            "/admin/v1/rbac/principals/author-a/roles",
            {"role": "ADMIN", "reason": "invalid role"},
        ),
        (
            "DELETE",
            "/admin/v1/rbac/principals/author-a/roles/AUTHOR",
            {"reason": " "},
        ),
        (
            "POST",
            "/admin/v1/rbac/principals/author-a/activate",
            {"reason": "x" * 501},
        ),
    ],
)
def test_rbac_wire_rejects_unknown_role_and_invalid_reason(
    method: str,
    path: str,
    body: dict[str, object],
) -> None:
    rbac = RecordingRbac()

    response = _client(rbac=rbac).request(method, path, headers=HEADERS, json=body)

    assert response.status_code == 422
    assert rbac.calls == []


def test_rbac_target_actor_bound_fails_before_service() -> None:
    rbac = RecordingRbac()

    response = _client(rbac=rbac).post(
        "/admin/v1/rbac/principals/bad%20actor/roles",
        headers=HEADERS,
        json={"role": "AUTHOR", "reason": "invalid target"},
    )

    assert response.status_code == 422
    assert rbac.calls == []


def test_principal_and_audit_lists_preserve_filters_and_allowlisted_metadata() -> None:
    queries = RecordingQueries()
    client = _client(queries=queries)
    read_headers = {key: value for key, value in HEADERS.items() if key != "Idempotency-Key"}

    principals = client.get(
        "/admin/v1/rbac/principals?limit=4&before=principal-cursor",
        headers=read_headers,
    )
    audit = client.get(
        "/admin/v1/audit?actorId=owner-a&action=ROLE_GRANTED&targetType=PRINCIPAL"
        "&targetId=author-a&limit=5&before=audit-cursor",
        headers=read_headers,
    )

    assert principals.json() == {
        "items": [
            {
                "actorId": "owner-a",
                "status": "ACTIVE",
                "createdAt": NOW.isoformat(),
                "updatedAt": NOW.isoformat(),
            }
        ],
        "nextCursor": "principal-next",
    }
    assert audit.json() == {
        "items": [
            {
                "auditId": "audit_a",
                "actorId": "owner-a",
                "action": "ROLE_GRANTED",
                "targetType": "PRINCIPAL",
                "targetId": "author-a",
                "requestId": "request-owner",
                "idempotencyKey": "idem-owner",
                "metadata": {"actorId": "author-a", "role": "AUTHOR"},
                "createdAt": NOW.isoformat(),
            }
        ],
        "nextCursor": "audit-next",
    }
    assert queries.principal_call == (4, "principal-cursor")
    assert queries.audit_call == (
        AuditFilters(
            actor_id="owner-a",
            action="ROLE_GRANTED",
            target_type="PRINCIPAL",
            target_id="author-a",
        ),
        5,
        "audit-cursor",
    )


def test_non_owner_cannot_read_owner_routes_even_with_spoofed_role_header() -> None:
    repository = _repository(roles=frozenset({AdminRole.AUTHOR}))
    response = _client(
        repository=repository,
        queries=AdminQueryService(repository),
    ).get(
        "/admin/v1/rbac/principals",
        headers={
            "X-RQC-Admin-Token": TOKEN,
            "X-Actor-Id": "owner-a",
            "X-Actor-Roles": "OWNER",
        },
    )

    assert response.status_code == 403
    assert response.json() == {
        "error": {"code": "ADMIN_FORBIDDEN", "message": "role or separation policy denied"}
    }


def test_last_owner_conflict_maps_to_bounded_409() -> None:
    repository = _repository()

    response = _client(repository=repository, rbac=RbacService(repository)).post(
        "/admin/v1/rbac/principals/owner-a/deactivate",
        headers=HEADERS,
        json={"reason": "attempted lockout"},
    )

    assert response.status_code == 409
    assert response.json() == {
        "error": {
            "code": "LAST_ACTIVE_OWNER_CONFLICT",
            "message": "admin conflict",
        }
    }


def test_admin_openapi_contains_exact_private_routes_only() -> None:
    schema = _client().get("/openapi.json").json()

    assert set(schema["paths"]) == {
        "/admin/v1/drafts",
        "/admin/v1/drafts/{draft_id}",
        "/admin/v1/drafts/{draft_id}/validate",
        "/admin/v1/drafts/{draft_id}/submit",
        "/admin/v1/drafts/{draft_id}/approve",
        "/admin/v1/drafts/{draft_id}/reject",
        "/admin/v1/drafts/{draft_id}/promotions",
        "/admin/v1/promotions/{promotion_id}",
        "/admin/v1/promotions",
        "/admin/v1/rbac/principals",
        "/admin/v1/rbac/principals/{actor_id}/roles",
        "/admin/v1/rbac/principals/{actor_id}/roles/{role}",
        "/admin/v1/rbac/principals/{actor_id}/activate",
        "/admin/v1/rbac/principals/{actor_id}/deactivate",
        "/admin/v1/audit",
    }
    assert all(path.startswith("/admin/v1/") for path in schema["paths"])
    assert "targetEnvironment" not in str(schema)
