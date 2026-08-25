from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

from relationship_quest_chat.adapters.http.admin_app import create_admin_app
from relationship_quest_chat.application.admin.assembly import AdminApplication
from relationship_quest_chat.application.admin.promotions import PromoteDraft
from relationship_quest_chat.application.admin.queries import AdminPage
from relationship_quest_chat.domain.admin_control_plane import (
    ActorContext,
    AdminRole,
    Principal,
    PrincipalStatus,
    PromotionRecord,
    PromotionState,
    VerifyStatus,
)
from tests.support.admin_fakes import FakeAdminRepository

TOKEN = "private-admin-token"
NOW = datetime(2026, 8, 25, 11, 0, tzinfo=UTC)
ARTIFACT_SHA = "a" * 64
CLOSURE_SHA = "b" * 64
EXPECTED_RELEASE = f"release-{'1' * 32}"
SOURCE_RELEASE = f"release-{'2' * 32}"
TARGET_RELEASE = f"release-{'3' * 32}"
HEADERS = {
    "X-RQC-Admin-Token": TOKEN,
    "X-Actor-Id": "promoter-a",
    "X-Request-Id": "request-promote",
    "Idempotency-Key": "idem-promote",
}


def _promotion() -> PromotionRecord:
    return PromotionRecord(
        id="promotion_a",
        draft_id="draft_a",
        draft_version=3,
        environment="production",
        state=PromotionState.PUBLISHED,
        actor_id="promoter-a",
        review_id="review_a",
        artifact_sha256=ARTIFACT_SHA,
        closure_digest=CLOSURE_SHA,
        expected_release_id=EXPECTED_RELEASE,
        source_environment="canary",
        source_release_id=SOURCE_RELEASE,
        target_release_id=TARGET_RELEASE,
        verify_status=VerifyStatus.PASSED,
        created_at=NOW,
        completed_at=NOW,
    )


@dataclass
class RecordingPromotions:
    calls: list[tuple[ActorContext, PromoteDraft]] = field(default_factory=list)

    def promote(self, *, actor: ActorContext, command: PromoteDraft) -> PromotionRecord:
        self.calls.append((actor, command))
        return _promotion()


@dataclass
class RecordingQueries:
    list_call: tuple[int, str | None] | None = None

    def get_promotion(
        self,
        *,
        actor: ActorContext,
        promotion_id: str,
    ) -> PromotionRecord:
        assert actor.actor_id == "promoter-a"
        assert promotion_id == "promotion_a"
        return _promotion()

    def list_promotions(
        self,
        *,
        actor: ActorContext,
        limit: int = 20,
        before: str | None = None,
    ) -> AdminPage[PromotionRecord]:
        assert actor.actor_id == "promoter-a"
        self.list_call = (limit, before)
        return AdminPage(items=(_promotion(),), next_cursor="promotion-next")


class NeverCalled:
    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"service must not be called: {name}")


def _repository() -> FakeAdminRepository:
    repository = FakeAdminRepository()
    repository.seed_principal(
        Principal(
            actor_id="promoter-a",
            status=PrincipalStatus.ACTIVE,
            created_at=NOW,
            updated_at=NOW,
        ),
        roles=frozenset({AdminRole.PRODUCTION_PUBLISHER}),
    )
    return repository


def _client(
    *,
    promotions: object | None = None,
    queries: object | None = None,
) -> TestClient:
    unavailable = NeverCalled()
    application = AdminApplication(
        drafts=unavailable,  # type: ignore[arg-type]
        reviews=unavailable,  # type: ignore[arg-type]
        rbac=unavailable,  # type: ignore[arg-type]
        queries=queries or RecordingQueries(),  # type: ignore[arg-type]
        promotions=promotions or RecordingPromotions(),  # type: ignore[arg-type]
    )
    return TestClient(
        create_admin_app(application, TOKEN, actor_repository=_repository()),
        raise_server_exceptions=False,
    )


def _body() -> dict[str, object]:
    return {
        "draftVersion": 3,
        "expectedReleaseId": EXPECTED_RELEASE,
        "sourceEnvironment": "canary",
        "sourceReleaseId": SOURCE_RELEASE,
    }


def test_promotion_maps_exact_request_without_target_environment() -> None:
    promotions = RecordingPromotions()

    response = _client(promotions=promotions).post(
        "/admin/v1/drafts/draft_a/promotions",
        headers=HEADERS,
        json=_body(),
    )

    assert response.status_code == 200
    assert response.json() == {
        "promotionId": "promotion_a",
        "state": "PUBLISHED",
        "environment": "production",
        "sourceEnvironment": "canary",
        "sourceReleaseId": SOURCE_RELEASE,
        "targetReleaseId": TARGET_RELEASE,
        "artifactSha256": ARTIFACT_SHA,
        "closureDigest": CLOSURE_SHA,
        "verifyStatus": "PASSED",
        "errorCode": None,
    }
    assert promotions.calls == [
        (
            ActorContext(
                actor_id="promoter-a",
                roles=frozenset({AdminRole.PRODUCTION_PUBLISHER}),
                request_id="request-promote",
                idempotency_key="idem-promote",
            ),
            PromoteDraft(
                draft_id="draft_a",
                draft_version=3,
                expected_release_id=EXPECTED_RELEASE,
                source_environment="canary",
                source_release_id=SOURCE_RELEASE,
            ),
        )
    ]


@pytest.mark.parametrize(
    "body",
    [
        {"draftVersion": 3},
        _body() | {"targetEnvironment": "production"},
        {
            "draftVersion": 3,
            "expectedReleaseId": EXPECTED_RELEASE,
            "sourceEnvironment": "canary",
        },
        {
            "draftVersion": 3,
            "expectedReleaseId": EXPECTED_RELEASE,
            "sourceReleaseId": SOURCE_RELEASE,
        },
        _body() | {"sourceEnvironment": "bad environment"},
        _body() | {"expectedReleaseId": "release-current"},
    ],
)
def test_promotion_rejects_missing_head_unpaired_lineage_and_unknown_fields(
    body: dict[str, object],
) -> None:
    promotions = RecordingPromotions()

    response = _client(promotions=promotions).post(
        "/admin/v1/drafts/draft_a/promotions",
        headers=HEADERS,
        json=body,
    )

    assert response.status_code == 422
    assert response.json() == {
        "error": {"code": "ADMIN_INPUT_INVALID", "message": "admin input invalid"}
    }
    assert promotions.calls == []


def test_nonproduction_lineage_may_be_omitted_together_for_service_policy() -> None:
    promotions = RecordingPromotions()

    response = _client(promotions=promotions).post(
        "/admin/v1/drafts/draft_a/promotions",
        headers=HEADERS,
        json={"draftVersion": 3, "expectedReleaseId": EXPECTED_RELEASE},
    )

    assert response.status_code == 200
    assert promotions.calls[0][1].source_environment is None
    assert promotions.calls[0][1].source_release_id is None


def test_promotion_list_and_detail_expose_only_bounded_control_plane_fields() -> None:
    queries = RecordingQueries()
    client = _client(queries=queries)
    read_headers = {key: value for key, value in HEADERS.items() if key != "Idempotency-Key"}

    listed = client.get(
        "/admin/v1/promotions?limit=9&before=opaque-promotion",
        headers=read_headers,
    )
    detail = client.get("/admin/v1/promotions/promotion_a", headers=read_headers)

    expected = {
        "promotionId": "promotion_a",
        "draftId": "draft_a",
        "draftVersion": 3,
        "environment": "production",
        "state": "PUBLISHED",
        "actorId": "promoter-a",
        "reviewId": "review_a",
        "artifactSha256": ARTIFACT_SHA,
        "closureDigest": CLOSURE_SHA,
        "expectedReleaseId": EXPECTED_RELEASE,
        "sourceEnvironment": "canary",
        "sourceReleaseId": SOURCE_RELEASE,
        "targetReleaseId": TARGET_RELEASE,
        "verifyStatus": "PASSED",
        "errorCode": None,
        "createdAt": NOW.isoformat(),
        "completedAt": NOW.isoformat(),
    }
    assert listed.json() == {"items": [expected], "nextCursor": "promotion-next"}
    assert detail.json() == expected
    assert queries.list_call == (9, "opaque-promotion")


def test_promotion_identifier_bound_fails_before_query_service() -> None:
    queries = RecordingQueries()
    read_headers = {key: value for key, value in HEADERS.items() if key != "Idempotency-Key"}

    response = _client(queries=queries).get(
        "/admin/v1/promotions/bad%20id",
        headers=read_headers,
    )

    assert response.status_code == 422
