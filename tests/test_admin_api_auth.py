from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

from relationship_quest_chat.adapters.http import admin_auth
from relationship_quest_chat.adapters.http.admin_app import create_admin_app
from relationship_quest_chat.application.admin.assembly import AdminApplication
from relationship_quest_chat.application.admin.queries import AdminPage
from relationship_quest_chat.domain.admin_control_plane import (
    ActorContext,
    AdminRole,
    Principal,
    PrincipalStatus,
)
from tests.support.admin_fakes import FakeAdminRepository

TOKEN = "private-admin-token"
NOW = datetime(2026, 8, 25, 9, 0, tzinfo=UTC)
AUTH_FAILURE = {
    "error": {
        "code": "ADMIN_AUTHENTICATION_FAILED",
        "message": "admin authentication failed",
    }
}


@dataclass
class RecordingQueries:
    actor: ActorContext | None = None

    def list_drafts(
        self,
        *,
        actor: ActorContext,
        limit: int = 20,
        before: str | None = None,
    ) -> AdminPage[Any]:
        self.actor = actor
        return AdminPage(items=(), next_cursor=None)


class NeverCalled:
    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"service must not be called: {name}")


def _application(queries: RecordingQueries | None = None) -> AdminApplication:
    unavailable = NeverCalled()
    return AdminApplication(
        drafts=unavailable,  # type: ignore[arg-type]
        reviews=unavailable,  # type: ignore[arg-type]
        rbac=unavailable,  # type: ignore[arg-type]
        queries=queries or RecordingQueries(),  # type: ignore[arg-type]
        promotions=unavailable,  # type: ignore[arg-type]
    )


def _repository(
    *,
    status: PrincipalStatus = PrincipalStatus.ACTIVE,
    actor_id: str = "author-a",
) -> FakeAdminRepository:
    repository = FakeAdminRepository()
    repository.seed_principal(
        Principal(
            actor_id=actor_id,
            status=status,
            created_at=NOW,
            updated_at=NOW,
        ),
        roles=frozenset({AdminRole.AUTHOR}),
    )
    return repository


def _client(
    repository: FakeAdminRepository | None = None,
    *,
    queries: RecordingQueries | None = None,
) -> TestClient:
    return TestClient(
        create_admin_app(
            _application(queries),
            TOKEN,
            actor_repository=repository or _repository(),
        )
    )


@pytest.mark.parametrize(
    "headers",
    [
        {"X-Actor-Id": "author-a"},
        {"X-RQC-Admin-Token": "wrong", "X-Actor-Id": "author-a"},
        {"X-RQC-Admin-Token": TOKEN},
        {"X-RQC-Admin-Token": TOKEN, "X-Actor-Id": "   "},
        {"X-RQC-Admin-Token": TOKEN, "X-Actor-Id": "unknown"},
        {"X-RQC-Admin-Token": TOKEN, "X-Actor-Id": "a" * 129},
    ],
)
def test_authentication_failures_are_indistinguishable(headers: dict[str, str]) -> None:
    response = _client().get("/admin/v1/drafts", headers=headers)

    assert response.status_code == 401
    assert response.json() == AUTH_FAILURE


def test_inactive_principal_uses_the_same_authentication_failure() -> None:
    response = _client(_repository(status=PrincipalStatus.INACTIVE)).get(
        "/admin/v1/drafts",
        headers={"X-RQC-Admin-Token": TOKEN, "X-Actor-Id": "author-a"},
    )

    assert response.status_code == 401
    assert response.json() == AUTH_FAILURE


def test_active_principal_roles_and_trimmed_request_id_come_from_backend() -> None:
    queries = RecordingQueries()

    response = _client(queries=queries).get(
        "/admin/v1/drafts",
        headers={
            "X-RQC-Admin-Token": TOKEN,
            "X-Actor-Id": " author-a ",
            "X-Request-Id": " request-42 ",
            "X-Actor-Roles": "OWNER,PRODUCTION_PUBLISHER",
        },
    )

    assert response.status_code == 200
    assert queries.actor == ActorContext(
        actor_id="author-a",
        roles=frozenset({AdminRole.AUTHOR}),
        request_id="request-42",
        idempotency_key=None,
    )


def test_request_id_is_generated_when_absent() -> None:
    queries = RecordingQueries()

    response = _client(queries=queries).get(
        "/admin/v1/drafts",
        headers={"X-RQC-Admin-Token": TOKEN, "X-Actor-Id": "author-a"},
    )

    assert response.status_code == 200
    assert queries.actor is not None
    assert re.fullmatch(r"request_[0-9a-f]{32}", queries.actor.request_id)


@pytest.mark.parametrize(
    ("header", "value"),
    [
        ("X-Request-Id", "request\x7fsecret"),
        ("X-Request-Id", "r" * 201),
        ("Idempotency-Key", "key\x7fsecret"),
        ("Idempotency-Key", "k" * 201),
    ],
)
def test_control_or_oversize_context_headers_are_rejected(
    header: str,
    value: str,
) -> None:
    response = _client().post(
        "/admin/v1/drafts",
        headers={
            "X-RQC-Admin-Token": TOKEN,
            "X-Actor-Id": "author-a",
            header: value,
        },
        json={},
    )

    assert response.status_code == 422
    assert response.json() == {
        "error": {"code": "ADMIN_INPUT_INVALID", "message": "admin input invalid"}
    }


def test_mutation_requires_idempotency_key_before_service_invocation() -> None:
    response = _client().post(
        "/admin/v1/drafts",
        headers={"X-RQC-Admin-Token": TOKEN, "X-Actor-Id": "author-a"},
        json={},
    )

    assert response.status_code == 422
    assert response.json() == {
        "error": {"code": "ADMIN_INPUT_INVALID", "message": "admin input invalid"}
    }


def test_request_id_accepts_the_persistence_boundary_maximum() -> None:
    queries = RecordingQueries()
    request_id = "r" * 200

    response = _client(queries=queries).get(
        "/admin/v1/drafts",
        headers={
            "X-RQC-Admin-Token": TOKEN,
            "X-Actor-Id": "author-a",
            "X-Request-Id": request_id,
        },
    )

    assert response.status_code == 200
    assert queries.actor is not None
    assert queries.actor.request_id == request_id


def test_configured_and_supplied_tokens_are_compared_in_constant_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    comparisons: list[tuple[bytes, bytes]] = []
    real_compare = admin_auth.hmac.compare_digest

    def compare(left: bytes, right: bytes) -> bool:
        comparisons.append((left, right))
        return real_compare(left, right)

    monkeypatch.setattr(admin_auth.hmac, "compare_digest", compare)

    response = _client().get(
        "/admin/v1/drafts",
        headers={"X-RQC-Admin-Token": TOKEN, "X-Actor-Id": "author-a"},
    )

    assert response.status_code == 200
    assert comparisons == [(TOKEN.encode(), TOKEN.encode())]
