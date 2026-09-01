from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from relationship_quest_chat.adapters.http.admin_app import create_admin_app
from relationship_quest_chat.application.admin.assembly import AdminApplication
from relationship_quest_chat.application.admin.drafts import (
    CreateDraft,
    DraftMutationResult,
    DraftService,
    SubmitDraft,
    UpdateDraft,
    ValidateDraft,
)
from relationship_quest_chat.application.admin.errors import (
    AdminConflict,
    AdminNotFound,
    CharacterPackInvalid,
)
from relationship_quest_chat.application.admin.queries import AdminPage, DraftSummary
from relationship_quest_chat.application.admin.reviews import ReviewDraft
from relationship_quest_chat.domain.admin_control_plane import (
    ActorContext,
    AdminRole,
    DraftState,
    Principal,
    PrincipalStatus,
    ReviewDecision,
    SafeJsonObject,
)
from relationship_quest_chat.domain.content.character_pack import (
    CharacterPackClosure,
    DefinitionPin,
)
from tests.support.admin_fakes import FakeAdminRepository

TOKEN = "private-admin-token"
NOW = datetime(2026, 8, 25, 10, 30, tzinfo=UTC)
ARTIFACT_SHA = "a" * 64
CLOSURE_SHA = "b" * 64
AUTH_HEADERS = {
    "X-RQC-Admin-Token": TOKEN,
    "X-Actor-Id": "author-a",
    "X-Request-Id": "request-a",
    "Idempotency-Key": "idem-a",
}


def _closure_report() -> SafeJsonObject:
    closure = CharacterPackClosure(
        schema_version="character-pack-closure-v1",
        character_uid=UUID("10000000-0000-4000-8000-000000000001"),
        quest_revision="character-a-quest-r1",
        persona_revision="character-a-persona-r1",
        chapter_uids=(UUID("20000000-0000-4000-8000-000000000001"),),
        relationship_profile_revisions=("character-a-profile-r1",),
        chapter_definition_revisions=("character-a-chapter-r1",),
        chapter_asset_revisions=("character-a-asset-r1",),
        split_prompt_bundle_revisions=("character-a-split-r1",),
        prompt_frame_revision="shared-frame-r1",
        model_config_revisions=("model-config-r1",),
        activity_revisions=("activity-r1",),
        definition_pins=(
            DefinitionPin(kind="quest", revision="character-a-quest-r1", digest="c" * 64),
        ),
        closure_digest=CLOSURE_SHA,
    )
    return SafeJsonObject(closure.as_dict())


def _result(
    *,
    state: DraftState = DraftState.DRAFT,
    version: int = 1,
    audit_id: str | None = None,
    review_id: str | None = None,
    decision: ReviewDecision | None = None,
    closure_report: SafeJsonObject | None = None,
) -> DraftMutationResult:
    return DraftMutationResult(
        draft_id="draft_a",
        draft_version=version,
        state=state,
        artifact_sha256=ARTIFACT_SHA,
        closure_digest=CLOSURE_SHA if state is not DraftState.DRAFT else None,
        audit_id=audit_id,
        review_id=review_id,
        decision=decision,
        closure_report=closure_report,
    )


@dataclass
class RecordingDrafts:
    calls: list[tuple[str, ActorContext, object]] = field(default_factory=list)
    failure: Exception | None = None

    def _call(self, name: str, actor: ActorContext, command: object) -> DraftMutationResult:
        self.calls.append((name, actor, command))
        if self.failure is not None:
            raise self.failure
        if name == "validate":
            return _result(
                state=DraftState.VALIDATED,
                closure_report=_closure_report(),
            )
        if name == "submit":
            return _result(state=DraftState.SUBMITTED, audit_id="audit_submit")
        if name == "update":
            return _result(version=2)
        return _result()

    def create(self, *, actor: ActorContext, command: CreateDraft) -> DraftMutationResult:
        return self._call("create", actor, command)

    def update(self, *, actor: ActorContext, command: UpdateDraft) -> DraftMutationResult:
        return self._call("update", actor, command)

    def validate(self, *, actor: ActorContext, command: ValidateDraft) -> DraftMutationResult:
        return self._call("validate", actor, command)

    def submit(self, *, actor: ActorContext, command: SubmitDraft) -> DraftMutationResult:
        return self._call("submit", actor, command)


@dataclass
class RecordingReviews:
    calls: list[tuple[str, ActorContext, ReviewDraft]] = field(default_factory=list)

    def approve(self, *, actor: ActorContext, command: ReviewDraft) -> DraftMutationResult:
        self.calls.append(("approve", actor, command))
        return _result(
            state=DraftState.APPROVED,
            audit_id="audit_review",
            review_id="review_a",
            decision=ReviewDecision.APPROVED,
        )

    def reject(self, *, actor: ActorContext, command: ReviewDraft) -> DraftMutationResult:
        self.calls.append(("reject", actor, command))
        return _result(
            state=DraftState.REJECTED,
            audit_id="audit_review",
            review_id="review_a",
            decision=ReviewDecision.REJECTED,
        )


@dataclass
class RecordingQueries:
    summary: DraftSummary
    list_call: tuple[int, str | None] | None = None

    def get_draft(self, *, actor: ActorContext, draft_id: str) -> DraftSummary:
        assert actor.actor_id == "author-a"
        assert draft_id == "draft_a"
        return self.summary

    def list_drafts(
        self,
        *,
        actor: ActorContext,
        limit: int = 20,
        before: str | None = None,
    ) -> AdminPage[DraftSummary]:
        assert actor.actor_id == "author-a"
        self.list_call = (limit, before)
        return AdminPage(items=(self.summary,), next_cursor="next-page")


class NeverCalled:
    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"service must not be called: {name}")


def _summary() -> DraftSummary:
    return DraftSummary(
        id="draft_a",
        state=DraftState.VALIDATED,
        draft_version=3,
        artifact_sha256=ARTIFACT_SHA,
        quest_revision="character-a-quest-r1",
        created_by="author-a",
        created_at=NOW,
        updated_at=NOW,
        closure_digest=CLOSURE_SHA,
        submitted_by=None,
        validated_at=NOW,
        submitted_at=None,
    )


def _repository() -> FakeAdminRepository:
    repository = FakeAdminRepository()
    repository.seed_principal(
        Principal(
            actor_id="author-a",
            status=PrincipalStatus.ACTIVE,
            created_at=NOW,
            updated_at=NOW,
        ),
        roles=frozenset({AdminRole.AUTHOR, AdminRole.REVIEWER}),
    )
    return repository


def _client(
    *,
    drafts: object | None = None,
    reviews: object | None = None,
    queries: object | None = None,
    repository: FakeAdminRepository | None = None,
) -> TestClient:
    unavailable = NeverCalled()
    application = AdminApplication(
        drafts=drafts or RecordingDrafts(),  # type: ignore[arg-type]
        reviews=reviews or RecordingReviews(),  # type: ignore[arg-type]
        rbac=unavailable,  # type: ignore[arg-type]
        queries=queries or RecordingQueries(_summary()),  # type: ignore[arg-type]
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


def _draft_body() -> dict[str, object]:
    return {
        "artifactUri": "artifact://pack-a.tar",
        "artifactSha256": ARTIFACT_SHA,
        "questRevision": "character-a-quest-r1",
        "releaseNotes": "canary candidate",
    }


def test_create_draft_maps_exact_camel_case_body_and_context() -> None:
    drafts = RecordingDrafts()

    response = _client(drafts=drafts).post(
        "/admin/v1/drafts",
        headers=AUTH_HEADERS,
        json=_draft_body(),
    )

    assert response.status_code == 201
    assert response.json() == {
        "draftId": "draft_a",
        "draftVersion": 1,
        "state": "DRAFT",
        "artifactSha256": ARTIFACT_SHA,
        "closureDigest": None,
    }
    assert drafts.calls == [
        (
            "create",
            ActorContext(
                actor_id="author-a",
                roles=frozenset({AdminRole.AUTHOR, AdminRole.REVIEWER}),
                request_id="request-a",
                idempotency_key="idem-a",
            ),
            CreateDraft(
                artifact_uri="artifact://pack-a.tar",
                artifact_sha256=ARTIFACT_SHA,
                quest_revision="character-a-quest-r1",
                release_notes="canary candidate",
            ),
        )
    ]


def test_idempotency_key_accepts_the_persistence_boundary_maximum() -> None:
    drafts = RecordingDrafts()

    response = _client(drafts=drafts).post(
        "/admin/v1/drafts",
        headers=AUTH_HEADERS | {"Idempotency-Key": "k" * 200},
        json=_draft_body(),
    )

    assert response.status_code == 201
    assert drafts.calls[0][1].idempotency_key == "k" * 200


def test_unknown_or_snake_case_request_fields_are_rejected_before_service() -> None:
    drafts = RecordingDrafts()
    body = _draft_body() | {"artifact_uri": "artifact://override.tar"}

    response = _client(drafts=drafts).post(
        "/admin/v1/drafts",
        headers=AUTH_HEADERS,
        json=body,
    )

    assert response.status_code == 422
    assert response.json() == {
        "error": {"code": "ADMIN_INPUT_INVALID", "message": "admin input invalid"}
    }
    assert drafts.calls == []


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("artifactUri", ""),
        ("artifactUri", "x" * 501),
        ("artifactSha256", "A" * 64),
        ("questRevision", "bad revision"),
        ("releaseNotes", "x" * 2001),
    ],
)
def test_create_draft_enforces_documented_field_bounds(field: str, value: object) -> None:
    body = _draft_body()
    body[field] = value

    response = _client().post(
        "/admin/v1/drafts",
        headers=AUTH_HEADERS,
        json=body,
    )

    assert response.status_code == 422


def test_patch_validate_and_submit_map_exact_commands() -> None:
    drafts = RecordingDrafts()
    client = _client(drafts=drafts)

    patch_response = client.patch(
        "/admin/v1/drafts/draft_a",
        headers=AUTH_HEADERS,
        json=_draft_body() | {"expectedDraftVersion": 1},
    )
    validate_response = client.post(
        "/admin/v1/drafts/draft_a/validate",
        headers=AUTH_HEADERS,
        json={"expectedDraftVersion": 2},
    )
    submit_response = client.post(
        "/admin/v1/drafts/draft_a/submit",
        headers=AUTH_HEADERS,
        json={"draftVersion": 2},
    )

    assert patch_response.status_code == 200
    assert validate_response.status_code == 200
    assert validate_response.json()["closureReport"] == {
        "schemaVersion": "character-pack-closure-v1",
        "characterUid": "10000000-0000-4000-8000-000000000001",
        "questRevision": "character-a-quest-r1",
        "personaRevision": "character-a-persona-r1",
        "chapterUids": ["20000000-0000-4000-8000-000000000001"],
        "relationshipProfileRevisions": ["character-a-profile-r1"],
        "chapterDefinitionRevisions": ["character-a-chapter-r1"],
        "chapterAssetRevisions": ["character-a-asset-r1"],
        "splitPromptBundleRevisions": ["character-a-split-r1"],
        "promptFrameRevision": "shared-frame-r1",
        "modelConfigRevisions": ["model-config-r1"],
        "activityRevisions": ["activity-r1"],
        "definitionDigests": [
            {
                "kind": "quest",
                "revision": "character-a-quest-r1",
                "digest": "c" * 64,
            }
        ],
        "closureDigest": CLOSURE_SHA,
    }
    assert submit_response.json()["auditId"] == "audit_submit"
    assert [call[2] for call in drafts.calls] == [
        UpdateDraft(
            draft_id="draft_a",
            expected_draft_version=1,
            artifact_uri="artifact://pack-a.tar",
            artifact_sha256=ARTIFACT_SHA,
            quest_revision="character-a-quest-r1",
            release_notes="canary candidate",
        ),
        ValidateDraft(draft_id="draft_a", expected_draft_version=2),
        SubmitDraft(draft_id="draft_a", draft_version=2),
    ]


@pytest.mark.parametrize(
    ("action", "decision", "expected_state"),
    [
        ("approve", ReviewDecision.APPROVED, "APPROVED"),
        ("reject", ReviewDecision.REJECTED, "REJECTED"),
    ],
)
def test_review_routes_pin_decision_and_trim_reason(
    action: str,
    decision: ReviewDecision,
    expected_state: str,
) -> None:
    reviews = RecordingReviews()

    response = _client(reviews=reviews).post(
        f"/admin/v1/drafts/draft_a/{action}",
        headers=AUTH_HEADERS,
        json={"draftVersion": 3, "reason": " reviewed exact closure "},
    )

    assert response.status_code == 200
    assert response.json() == {
        "draftId": "draft_a",
        "draftVersion": 1,
        "state": expected_state,
        "artifactSha256": ARTIFACT_SHA,
        "closureDigest": CLOSURE_SHA,
        "auditId": "audit_review",
        "reviewId": "review_a",
        "decision": decision.value,
    }
    assert reviews.calls[0][2] == ReviewDraft(
        draft_id="draft_a",
        draft_version=3,
        decision=decision,
        reason="reviewed exact closure",
    )


@pytest.mark.parametrize("reason", [" ", "x" * 501, "valid\x00secret"])
def test_review_reason_bounds_fail_before_service(reason: str) -> None:
    reviews = RecordingReviews()

    response = _client(reviews=reviews).post(
        "/admin/v1/drafts/draft_a/approve",
        headers=AUTH_HEADERS,
        json={"draftVersion": 3, "reason": reason},
    )

    assert response.status_code == 422
    assert reviews.calls == []


def test_draft_list_and_detail_preserve_stable_page_wire() -> None:
    queries = RecordingQueries(_summary())
    client = _client(queries=queries)
    read_headers = {key: value for key, value in AUTH_HEADERS.items() if key != "Idempotency-Key"}

    listed = client.get(
        "/admin/v1/drafts?limit=7&before=opaque-cursor",
        headers=read_headers,
    )
    detail = client.get("/admin/v1/drafts/draft_a", headers=read_headers)

    expected = {
        "draftId": "draft_a",
        "state": "VALIDATED",
        "draftVersion": 3,
        "artifactSha256": ARTIFACT_SHA,
        "questRevision": "character-a-quest-r1",
        "closureDigest": CLOSURE_SHA,
        "createdBy": "author-a",
        "submittedBy": None,
        "createdAt": NOW.isoformat(),
        "updatedAt": NOW.isoformat(),
        "validatedAt": NOW.isoformat(),
        "submittedAt": None,
    }
    assert listed.json() == {"items": [expected], "nextCursor": "next-page"}
    assert detail.json() == expected
    assert queries.list_call == (7, "opaque-cursor")


@pytest.mark.parametrize(
    "path",
    [
        "/admin/v1/drafts?limit=101",
        "/admin/v1/drafts?before=" + "x" * 513,
        "/admin/v1/drafts/bad%20id",
    ],
)
def test_draft_query_and_path_bounds_fail_before_service(path: str) -> None:
    queries = RecordingQueries(_summary())
    read_headers = {key: value for key, value in AUTH_HEADERS.items() if key != "Idempotency-Key"}

    response = _client(queries=queries).get(path, headers=read_headers)

    assert response.status_code == 422
    assert queries.list_call is None


def test_application_errors_map_to_bounded_shape_without_exception_detail() -> None:
    drafts = RecordingDrafts(
        failure=CharacterPackInvalid(
            code="CHARACTER_PACK_INVALID",
            metadata={"contract": "quest", "revision": "candidate-r1"},
        )
    )

    response = _client(drafts=drafts).post(
        "/admin/v1/drafts",
        headers=AUTH_HEADERS,
        json=_draft_body(),
    )

    assert response.status_code == 422
    assert response.json() == {
        "error": {
            "code": "CHARACTER_PACK_INVALID",
            "message": "character pack invalid",
            "metadata": {"contract": "quest", "revision": "candidate-r1"},
        }
    }
    assert "CharacterPackInvalid" not in response.text


def test_release_head_conflict_exposes_only_allowlisted_release_ids() -> None:
    drafts = RecordingDrafts(
        failure=AdminConflict(
            code="CONTENT_RELEASE_HEAD_CONFLICT",
            metadata={
                "expectedReleaseId": f"release-{'a' * 32}",
                "currentReleaseId": f"release-{'b' * 32}",
            },
        )
    )

    response = _client(drafts=drafts).post(
        "/admin/v1/drafts",
        headers=AUTH_HEADERS,
        json=_draft_body(),
    )

    assert response.status_code == 409
    assert set(response.json()["error"]["metadata"]) == {
        "expectedReleaseId",
        "currentReleaseId",
    }


def test_not_found_maps_to_bounded_404() -> None:
    class MissingDraftQueries(RecordingQueries):
        def get_draft(self, *, actor: ActorContext, draft_id: str) -> DraftSummary:
            raise AdminNotFound(code="DRAFT_NOT_FOUND")

    read_headers = {key: value for key, value in AUTH_HEADERS.items() if key != "Idempotency-Key"}

    response = _client(queries=MissingDraftQueries(_summary())).get(
        "/admin/v1/drafts/draft_a",
        headers=read_headers,
    )

    assert response.status_code == 404
    assert response.json() == {
        "error": {"code": "DRAFT_NOT_FOUND", "message": "admin resource not found"}
    }


def test_unexpected_dependency_failure_maps_to_credential_free_503() -> None:
    drafts = RecordingDrafts(
        failure=RuntimeError("postgresql://admin:leaked-secret@db/admin /srv/private.tar")
    )

    response = _client(drafts=drafts).post(
        "/admin/v1/drafts",
        headers=AUTH_HEADERS,
        json=_draft_body(),
    )

    assert response.status_code == 503
    assert response.json() == {
        "error": {
            "code": "ADMIN_DEPENDENCY_UNAVAILABLE",
            "message": "admin dependency unavailable",
        }
    }
    assert "secret" not in response.text
    assert "/srv" not in response.text


def test_completed_create_replay_returns_same_wire_and_one_audit() -> None:
    repository = _repository()
    application = AdminApplication(
        drafts=DraftService(repository),
        reviews=NeverCalled(),  # type: ignore[arg-type]
        rbac=NeverCalled(),  # type: ignore[arg-type]
        queries=RecordingQueries(_summary()),  # type: ignore[arg-type]
        promotions=NeverCalled(),  # type: ignore[arg-type]
    )
    client = TestClient(
        create_admin_app(application, TOKEN, actor_repository=repository),
        raise_server_exceptions=False,
    )

    first = client.post("/admin/v1/drafts", headers=AUTH_HEADERS, json=_draft_body())
    second = client.post("/admin/v1/drafts", headers=AUTH_HEADERS, json=_draft_body())

    assert first.status_code == second.status_code == 201
    assert second.json() == first.json()
    assert repository.audit_count("DRAFT_CREATED") == 1
