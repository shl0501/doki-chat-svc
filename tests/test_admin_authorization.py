from __future__ import annotations

from dataclasses import fields
from datetime import UTC, datetime
from pathlib import Path

import pytest

from relationship_quest_chat.application.admin.authorization import (
    authorize_promotion,
    require_role,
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
from relationship_quest_chat.domain.admin_control_plane import (
    ActorContext,
    AdminRole,
    AuditEvent,
    AuditFilters,
    DraftRecord,
    DraftState,
    IdempotencyRecord,
    Principal,
    PrincipalStatus,
    PromotionRecord,
    PromotionState,
    ReviewDecision,
    ReviewRecord,
    RoleBinding,
    VerifyStatus,
)
from relationship_quest_chat.ports.admin_control_plane import (
    AdminRepository,
    AdminTransaction,
)
from relationship_quest_chat.ports.content_artifact import (
    ContentArtifactStore,
    MaterializedArtifact,
)
from relationship_quest_chat.ports.content_publication import (
    ContentPublicationGateway,
    PublicationResult,
    ReconciledRelease,
    VerificationFinding,
)


def test_admin_enum_vocabulary_is_exact() -> None:
    assert tuple(AdminRole) == (
        AdminRole.AUTHOR,
        AdminRole.REVIEWER,
        AdminRole.PROMOTER,
        AdminRole.PRODUCTION_PUBLISHER,
        AdminRole.OWNER,
    )
    assert [role.value for role in AdminRole] == [
        "AUTHOR",
        "REVIEWER",
        "PROMOTER",
        "PRODUCTION_PUBLISHER",
        "OWNER",
    ]
    assert [status.value for status in PrincipalStatus] == ["ACTIVE", "INACTIVE"]
    assert [state.value for state in DraftState] == [
        "DRAFT",
        "VALIDATED",
        "SUBMITTED",
        "APPROVED",
        "REJECTED",
    ]
    assert [decision.value for decision in ReviewDecision] == ["APPROVED", "REJECTED"]
    assert [state.value for state in PromotionState] == [
        "PENDING",
        "PUBLISHED",
        "CONFLICT",
        "FAILED",
    ]
    assert [status.value for status in VerifyStatus] == ["PASSED", "FAILED"]


@pytest.mark.parametrize("role", AdminRole)
def test_each_admin_role_satisfies_only_its_explicit_requirement(role: AdminRole) -> None:
    require_role(frozenset({role}), role)

    for other_role in AdminRole:
        if other_role is role:
            continue
        with pytest.raises(AdminForbidden) as raised:
            require_role(frozenset({role}), other_role)
        assert raised.value.code == "ADMIN_FORBIDDEN"


@pytest.mark.parametrize(
    "required",
    (
        AdminRole.AUTHOR,
        AdminRole.REVIEWER,
        AdminRole.PROMOTER,
        AdminRole.PRODUCTION_PUBLISHER,
    ),
)
def test_owner_has_no_implicit_content_authority(required: AdminRole) -> None:
    with pytest.raises(AdminForbidden):
        require_role(frozenset({AdminRole.OWNER}), required)


def test_non_production_requires_promoter() -> None:
    authorize_promotion(
        roles=frozenset({AdminRole.PROMOTER}),
        environment="canary",
        actor_id="actor-a",
        review_actor_id="actor-a",
    )

    with pytest.raises(AdminForbidden):
        authorize_promotion(
            roles=frozenset({AdminRole.PRODUCTION_PUBLISHER}),
            environment="canary",
            actor_id="actor-a",
            review_actor_id="actor-b",
        )


def test_production_requires_production_publisher() -> None:
    authorize_promotion(
        roles=frozenset({AdminRole.PRODUCTION_PUBLISHER}),
        environment="production",
        actor_id="actor-a",
        review_actor_id="actor-b",
    )

    with pytest.raises(AdminForbidden):
        authorize_promotion(
            roles=frozenset({AdminRole.PROMOTER}),
            environment="production",
            actor_id="actor-a",
            review_actor_id="actor-b",
        )


def test_production_requires_distinct_reviewer_and_publisher() -> None:
    with pytest.raises(AdminForbidden, match="separation") as raised:
        authorize_promotion(
            roles=frozenset({AdminRole.PRODUCTION_PUBLISHER}),
            environment="production",
            actor_id="actor-a",
            review_actor_id="actor-a",
        )

    assert raised.value.code == "ADMIN_FORBIDDEN"
    assert raised.value.detail == "production reviewer and publisher must differ"


def test_admin_records_are_frozen_and_slotted() -> None:
    record_types = (
        ActorContext,
        Principal,
        RoleBinding,
        DraftRecord,
        ReviewRecord,
        PromotionRecord,
        AuditEvent,
        AuditFilters,
        IdempotencyRecord,
        MaterializedArtifact,
        PublicationResult,
        VerificationFinding,
        ReconciledRelease,
    )

    for record_type in record_types:
        assert record_type.__dataclass_params__.frozen is True
        assert tuple(record_type.__slots__) == tuple(field.name for field in fields(record_type))


def test_port_records_carry_only_bounded_results() -> None:
    artifact = MaterializedArtifact(
        data_dir=Path("/tmp/materialized/data"),
        artifact_sha256="a" * 64,
        source_commit=None,
    )
    assert artifact.data_dir == Path("/tmp/materialized/data")
    assert artifact.artifact_sha256 == "a" * 64
    assert artifact.source_commit is None

    assert PublicationResult(release_id="release-a").release_id == "release-a"
    assert VerificationFinding(kind="quest", key="character-a", reason="missing") == (
        VerificationFinding(kind="quest", key="character-a", reason="missing")
    )
    assert ReconciledRelease(release_id="release-b", is_current=True).is_current is True


def test_admin_error_hierarchy_exposes_immutable_safe_metadata() -> None:
    subclasses = (
        AdminAuthenticationFailed,
        AdminForbidden,
        AdminNotFound,
        AdminConflict,
        AdminInputInvalid,
        CharacterPackInvalid,
        AdminDependencyUnavailable,
    )
    assert all(issubclass(error_type, AdminError) for error_type in subclasses)

    expected_release_id = f"release-{'a' * 32}"
    metadata = {"expectedReleaseId": expected_release_id, "currentReleaseId": None}
    error = AdminConflict(
        code="CONTENT_RELEASE_HEAD_CONFLICT",
        metadata=metadata,
    )
    metadata["expectedReleaseId"] = f"release-{'b' * 32}"

    assert error.code == "CONTENT_RELEASE_HEAD_CONFLICT"
    assert error.detail is None
    assert dict(error.metadata) == {
        "expectedReleaseId": expected_release_id,
        "currentReleaseId": None,
    }
    with pytest.raises(TypeError):
        error.metadata["extra"] = "not allowed"  # type: ignore[index]


@pytest.mark.parametrize(
    "code",
    ("", "lowercase_code", "CODE WITH SPACE", "A" * 65),
)
def test_admin_error_rejects_invalid_machine_code(code: str) -> None:
    with pytest.raises(ValueError, match="machine code"):
        AdminConflict(code=code)


@pytest.mark.parametrize(
    ("code", "metadata"),
    (
        (
            "CONTENT_RELEASE_HEAD_CONFLICT",
            {
                "expectedReleaseId": f"release-{'a' * 32}",
                "currentReleaseId": f"release-{'b' * 32}",
            },
        ),
        (
            "DRAFT_VERSION_CONFLICT",
            {"expectedDraftVersion": 2, "currentDraftVersion": 3},
        ),
        (
            "ARTIFACT_DIGEST_CONFLICT",
            {"expectedArtifactSha256": "a" * 64, "currentArtifactSha256": "b" * 64},
        ),
        (
            "CHARACTER_PACK_INVALID",
            {"contract": "character-pack-closure-v1", "revision": "character-a-quest-r1"},
        ),
    ),
)
def test_admin_error_accepts_only_code_specific_bounded_metadata(
    code: str,
    metadata: dict[str, object],
) -> None:
    error = AdminConflict(code=code, metadata=metadata)  # type: ignore[arg-type]

    assert dict(error.metadata) == metadata


def test_admin_error_rejects_unknown_metadata_key() -> None:
    with pytest.raises(ValueError, match="metadata keys"):
        AdminConflict(
            code="CONTENT_RELEASE_HEAD_CONFLICT",
            metadata={"token": "admin-secret"},
        )


@pytest.mark.parametrize(
    "unsafe_value",
    (
        {"releaseId": f"release-{'a' * 32}"},
        [f"release-{'a' * 32}"],
        bytearray(b"mutable"),
    ),
)
def test_admin_error_rejects_nested_or_mutable_metadata(unsafe_value: object) -> None:
    with pytest.raises(TypeError, match="scalar"):
        AdminConflict(
            code="CONTENT_RELEASE_HEAD_CONFLICT",
            metadata={"expectedReleaseId": unsafe_value},  # type: ignore[dict-item]
        )


@pytest.mark.parametrize(
    "unsafe_release_id",
    (
        "release-short",
        f"release-{'a' * 33}",
        "postgresql://admin:secret@db/admin",
    ),
)
def test_admin_error_rejects_unsafe_or_oversized_metadata_string(
    unsafe_release_id: str,
) -> None:
    with pytest.raises(ValueError, match="expectedReleaseId"):
        AdminConflict(
            code="CONTENT_RELEASE_HEAD_CONFLICT",
            metadata={"expectedReleaseId": unsafe_release_id},
        )


def test_admin_error_rejects_dsn_in_validation_identifier_metadata() -> None:
    with pytest.raises(ValueError, match="revision"):
        CharacterPackInvalid(
            code="CHARACTER_PACK_INVALID",
            metadata={"revision": "postgresql://db.internal/admin"},
        )


def test_admin_error_rejects_unsafe_detail_and_uses_sanitized_message() -> None:
    with pytest.raises(ValueError, match="detail"):
        AdminConflict(
            code="CONTENT_RELEASE_HEAD_CONFLICT",
            detail="postgresql://admin:secret@db/admin",
        )

    error = AdminConflict(
        code="CONTENT_RELEASE_HEAD_CONFLICT",
        metadata={
            "expectedReleaseId": f"release-{'a' * 32}",
            "currentReleaseId": f"release-{'b' * 32}",
        },
    )
    assert str(error) == "CONTENT_RELEASE_HEAD_CONFLICT: admin conflict"


def test_draft_closure_report_is_deeply_immutable_and_detached_from_caller() -> None:
    now = datetime(2026, 8, 24, tzinfo=UTC)
    source = {
        "closureDigest": "a" * 64,
        "definitionDigests": [
            {"kind": "quest", "revision": "character-a-quest-r1", "digest": "b" * 64}
        ],
    }
    draft = DraftRecord(
        id="draft_a",
        state=DraftState.VALIDATED,
        draft_version=1,
        artifact_uri="artifact://pack-a.tar",
        artifact_sha256="c" * 64,
        quest_revision="character-a-quest-r1",
        created_by="actor-a",
        created_at=now,
        updated_at=now,
        closure_digest="a" * 64,
        closure_report=source,  # type: ignore[arg-type]
    )

    source["closureDigest"] = "d" * 64
    source["definitionDigests"][0]["revision"] = "mutated"  # type: ignore[index]
    source["definitionDigests"].append(  # type: ignore[union-attr]
        {"kind": "quest", "revision": "extra", "digest": "e" * 64}
    )

    assert draft.closure_report is not None
    assert draft.closure_report["closureDigest"] == "a" * 64
    frozen_pins = draft.closure_report["definitionDigests"]
    assert isinstance(frozen_pins, tuple)
    assert frozen_pins[0]["revision"] == "character-a-quest-r1"
    with pytest.raises(TypeError):
        draft.closure_report["closureDigest"] = "f" * 64  # type: ignore[index]
    with pytest.raises(TypeError):
        frozen_pins[0]["revision"] = "mutated"  # type: ignore[index]


def test_audit_metadata_is_deeply_immutable_and_detached_from_caller() -> None:
    now = datetime(2026, 8, 24, tzinfo=UTC)
    source = {
        "promotionId": "promotion_a",
        "result": {"code": "CONTENT_RELEASE_HEAD_CONFLICT"},
    }
    event = AuditEvent(
        id="audit_a",
        actor_id="actor-a",
        action="PROMOTION_CONFLICTED",
        target_type="PROMOTION",
        target_id="promotion_a",
        metadata=source,  # type: ignore[arg-type]
        created_at=now,
    )

    source["promotionId"] = "promotion_mutated"
    source["result"]["code"] = "ADMIN_FORBIDDEN"  # type: ignore[index]

    assert event.metadata["promotionId"] == "promotion_a"
    assert event.metadata["result"]["code"] == "CONTENT_RELEASE_HEAD_CONFLICT"
    with pytest.raises(TypeError):
        event.metadata["promotionId"] = "promotion_mutated"  # type: ignore[index]
    with pytest.raises(TypeError):
        event.metadata["result"]["code"] = "ADMIN_FORBIDDEN"  # type: ignore[index]


def test_idempotency_response_is_deeply_immutable_and_detached_from_caller() -> None:
    now = datetime(2026, 8, 24, tzinfo=UTC)
    source = {
        "draftId": "draft_a",
        "error": {"code": "DRAFT_VERSION_CONFLICT"},
    }
    record = IdempotencyRecord(
        id="idem_a",
        actor_id="actor-a",
        operation="UPDATE_DRAFT",
        idempotency_key="idem-a",
        request_hash="a" * 64,
        state="COMPLETED",
        created_at=now,
        status_code=409,
        response_body=source,  # type: ignore[arg-type]
        completed_at=now,
    )

    source["draftId"] = "draft_mutated"
    source["error"]["code"] = "ADMIN_FORBIDDEN"  # type: ignore[index]

    assert record.response_body is not None
    assert record.response_body["draftId"] == "draft_a"
    assert record.response_body["error"]["code"] == "DRAFT_VERSION_CONFLICT"
    with pytest.raises(TypeError):
        record.response_body["draftId"] = "draft_mutated"  # type: ignore[index]
    with pytest.raises(TypeError):
        record.response_body["error"]["code"] = "ADMIN_FORBIDDEN"  # type: ignore[index]


@pytest.mark.parametrize(
    "unsafe_metadata",
    (
        {"token": "admin-secret"},
        {"apiKey": "admin-secret"},
        {"message": "raw prompt content"},
        {"result": {"transcript": "raw-dialogue"}},
        {"actorId": "a" * 129},
        {"ids": {"actor-a", "actor-b"}},
    ),
)
def test_admin_records_reject_unsafe_repository_payloads(
    unsafe_metadata: dict[str, object],
) -> None:
    with pytest.raises((TypeError, ValueError)):
        AuditEvent(
            id="audit_a",
            actor_id="actor-a",
            action="DRAFT_UPDATED",
            target_type="DRAFT",
            target_id="draft_a",
            metadata=unsafe_metadata,  # type: ignore[arg-type]
            created_at=datetime(2026, 8, 24, tzinfo=UTC),
        )


def test_admin_ports_expose_the_required_operations() -> None:
    assert {
        "principal",
        "active_roles",
        "insert_principal",
        "update_principal",
        "active_role_binding",
        "insert_role_binding",
        "revoke_role_binding",
        "count_principals",
        "count_active_owners",
        "draft",
        "insert_draft",
        "update_draft",
        "review",
        "insert_review",
        "promotion",
        "insert_promotion",
        "complete_promotion",
        "list_drafts",
        "list_promotions",
        "list_principals",
        "list_audit",
        "claim_idempotency",
        "complete_idempotency",
        "append_audit",
    } <= set(AdminTransaction.__dict__)
    assert "begin" in AdminRepository.__dict__
    assert "materialize" in ContentArtifactStore.__dict__
    assert {
        "current_head",
        "publish",
        "verify",
        "reconcile_successor",
    } <= set(ContentPublicationGateway.__dict__)
