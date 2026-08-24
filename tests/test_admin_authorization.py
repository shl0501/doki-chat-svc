from __future__ import annotations

from dataclasses import fields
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

    metadata = {"expectedReleaseId": "release-a", "currentReleaseId": None}
    error = AdminConflict(
        code="CONTENT_RELEASE_HEAD_CONFLICT",
        detail="content release head changed",
        metadata=metadata,
    )
    metadata["expectedReleaseId"] = "mutated"

    assert error.code == "CONTENT_RELEASE_HEAD_CONFLICT"
    assert error.detail == "content release head changed"
    assert dict(error.metadata) == {
        "expectedReleaseId": "release-a",
        "currentReleaseId": None,
    }
    with pytest.raises(TypeError):
        error.metadata["extra"] = "not allowed"  # type: ignore[index]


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
