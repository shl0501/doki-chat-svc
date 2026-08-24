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
INPUT_FAILURE = {"error": {"code": "ADMIN_INPUT_INVALID", "message": "admin input invalid"}}
VALID_CREATE_BODY = {
    "artifactUri": "artifact://packs/candidate.zip",
    "artifactSha256": "a" * 64,
    "questRevision": "quest-v1",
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
    auth_token: str = TOKEN,
) -> TestClient:
    return TestClient(
        create_admin_app(
            _application(queries),
            auth_token,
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


@pytest.mark.parametrize(
    ("header", "values", "method", "expected_status", "expected_body"),
    [
        (
            "X-RQC-Admin-Token",
            values,
            "GET",
            401,
            AUTH_FAILURE,
        )
        for values in ((TOKEN, "wrong"), ("wrong", TOKEN), (TOKEN, TOKEN))
    ]
    + [
        (
            "X-Actor-Id",
            values,
            "GET",
            401,
            AUTH_FAILURE,
        )
        for values in (
            ("author-a", "unknown"),
            ("unknown", "author-a"),
            ("author-a", "author-a"),
        )
    ]
    + [
        (
            "X-Request-Id",
            values,
            "GET",
            422,
            INPUT_FAILURE,
        )
        for values in (
            ("request-a", "request-b"),
            ("request-b", "request-a"),
            ("request-a", "request-a"),
        )
    ]
    + [
        (
            "Idempotency-Key",
            values,
            "POST",
            422,
            INPUT_FAILURE,
        )
        for values in (
            ("idem-a", "idem-b"),
            ("idem-b", "idem-a"),
            ("idem-a", "idem-a"),
        )
    ],
)
def test_security_context_headers_require_exactly_one_raw_asgi_value(
    header: str,
    values: tuple[str, str],
    method: str,
    expected_status: int,
    expected_body: dict[str, object],
) -> None:
    repository = _repository()
    headers = [
        ("X-RQC-Admin-Token", TOKEN),
        ("X-Actor-Id", "author-a"),
    ]
    headers = [(name, value) for name, value in headers if name != header]
    headers.extend((header, value) for value in values)

    client = _client(repository)
    if method == "GET":
        response = client.get("/admin/v1/drafts", headers=headers)
    else:
        response = client.post(
            "/admin/v1/drafts",
            headers=headers,
            json=VALID_CREATE_BODY,
        )

    assert response.status_code == expected_status
    assert response.json() == expected_body
    assert repository.begin_count == 0


@pytest.mark.parametrize(
    ("header", "category", "malformed", "method", "expected_status", "expected_body"),
    [
        (header, category, malformed, method, expected_status, expected_body)
        for header, method, expected_status, expected_body in (
            ("X-RQC-Admin-Token", "GET", 401, AUTH_FAILURE),
            ("X-Actor-Id", "GET", 401, AUTH_FAILURE),
            ("X-Request-Id", "GET", 422, INPUT_FAILURE),
            ("Idempotency-Key", "POST", 422, INPUT_FAILURE),
        )
        for category, malformed in (
            ("C0/Cc", "\x1f"),
            ("C1/Cc", "\u0085"),
            ("zero-width/Cf", "\u200b"),
            ("bidi/Cf", "\u202e"),
        )
    ],
)
def test_unicode_control_and_format_headers_are_rejected_before_context(
    header: str,
    category: str,
    malformed: str,
    method: str,
    expected_status: int,
    expected_body: dict[str, object],
) -> None:
    del category
    actor_id = malformed if header == "X-Actor-Id" else "author-a"
    repository = _repository(actor_id=actor_id)
    auth_token = malformed if header == "X-RQC-Admin-Token" else TOKEN
    headers: list[tuple[bytes, bytes]] = [
        (b"X-RQC-Admin-Token", auth_token.encode("utf-8")),
        (b"X-Actor-Id", actor_id.encode("utf-8")),
    ]
    if header not in {"X-RQC-Admin-Token", "X-Actor-Id"}:
        headers.append((header.encode("ascii"), malformed.encode("utf-8")))

    client = _client(repository, auth_token=auth_token)
    if method == "GET":
        response = client.get("/admin/v1/drafts", headers=headers)
    else:
        response = client.post(
            "/admin/v1/drafts",
            headers=headers,
            json=VALID_CREATE_BODY,
        )

    assert response.status_code == expected_status
    assert response.json() == expected_body
    assert malformed not in response.text
    assert repository.begin_count == 0


def test_normal_unicode_letters_are_preserved_in_authentication_context() -> None:
    token = "비밀-token"
    actor_id = "관리자-a"
    request_id = "요청-42"
    repository = _repository(actor_id=actor_id)
    queries = RecordingQueries()

    response = _client(repository, queries=queries, auth_token=token).get(
        "/admin/v1/drafts",
        headers=[
            (b"X-RQC-Admin-Token", token.encode("utf-8")),
            (b"X-Actor-Id", actor_id.encode("utf-8")),
            (b"X-Request-Id", request_id.encode("utf-8")),
        ],
    )

    assert response.status_code == 200
    assert queries.actor == ActorContext(
        actor_id=actor_id,
        roles=frozenset({AdminRole.AUTHOR}),
        request_id=request_id,
        idempotency_key=None,
    )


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
