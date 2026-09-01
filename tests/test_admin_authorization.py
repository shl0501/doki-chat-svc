from __future__ import annotations

from dataclasses import fields
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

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
    SafeJsonObject,
    VerifyStatus,
    freeze_safe_json_object,
)
from relationship_quest_chat.domain.content.character_pack import (
    CharacterPackClosure,
    DefinitionPin,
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

    release_a = f"release-{'a' * 32}"
    release_b = f"release-{'b' * 32}"
    assert PublicationResult(release_id=release_a).release_id == release_a
    assert VerificationFinding(kind="quest", key="character-a", reason="missing_in_db") == (
        VerificationFinding(kind="quest", key="character-a", reason="missing_in_db")
    )
    assert ReconciledRelease(release_id=release_b, is_current=True).is_current is True


@pytest.mark.parametrize(
    ("data_dir", "artifact_sha256", "source_commit"),
    (
        (Path("relative/data"), "a" * 64, None),
        (Path("/tmp/materialized/data"), "A" * 64, None),
        (Path("/tmp/materialized/data"), "a" * 63, None),
        (Path("/tmp/materialized/data"), "a" * 64, "abc123"),
        (Path("/tmp/materialized/data"), "a" * 64, "g" * 40),
        (Path("/tmp/materialized/data"), "a" * 64, "a" * 41),
    ),
)
def test_materialized_artifact_rejects_unbounded_boundary_values(
    data_dir: Path,
    artifact_sha256: str,
    source_commit: str | None,
) -> None:
    with pytest.raises(ValueError):
        MaterializedArtifact(
            data_dir=data_dir,
            artifact_sha256=artifact_sha256,
            source_commit=source_commit,
        )


@pytest.mark.parametrize("source_commit", (None, "a" * 7, "b" * 40))
def test_materialized_artifact_accepts_bounded_git_commit_ids(
    source_commit: str | None,
) -> None:
    artifact = MaterializedArtifact(
        data_dir=Path("/tmp/materialized/data"),
        artifact_sha256="a" * 64,
        source_commit=source_commit,
    )

    assert artifact.source_commit == source_commit


@pytest.mark.parametrize(
    "release_id",
    ("release-a", f"release-{'A' * 32}", f"release-{'a' * 31}", "other-" + "a" * 32),
)
def test_publication_records_reject_non_p0_release_ids(release_id: str) -> None:
    with pytest.raises(ValueError):
        PublicationResult(release_id=release_id)
    with pytest.raises(ValueError):
        ReconciledRelease(release_id=release_id, is_current=False)


@pytest.mark.parametrize(
    ("kind", "key", "reason"),
    (
        ("unknown_kind", "character-a", "missing_in_db"),
        ("quest", "authorization:Bearer_secret", "missing_in_db"),
        ("quest", "a" * 129, "missing_in_db"),
        ("quest", "character-a", "missing"),
    ),
)
def test_verification_finding_rejects_values_outside_p0_vocabulary(
    kind: str,
    key: str,
    reason: str,
) -> None:
    with pytest.raises(ValueError):
        VerificationFinding(kind=kind, key=key, reason=reason)


@pytest.mark.parametrize(
    "reason",
    (
        "hash_mismatch",
        "missing_in_db",
        "pointer_mismatch",
        "undeclared_active_pointer",
    ),
)
def test_verification_finding_accepts_p0_reason_vocabulary(reason: str) -> None:
    finding = VerificationFinding(kind="chapter_asset", key="CHAPTER_A", reason=reason)

    assert finding.reason == reason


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


def _p0_character_pack_closure() -> CharacterPackClosure:
    return CharacterPackClosure(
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
            DefinitionPin(kind="quest", revision="character-a-quest-r1", digest="a" * 64),
        ),
        closure_digest="b" * 64,
    )


def test_draft_closure_report_is_deeply_immutable_and_detached_from_caller() -> None:
    now = datetime(2026, 8, 24, tzinfo=UTC)
    closure = _p0_character_pack_closure()
    source = closure.as_dict()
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
        closure_digest=closure.closure_digest,
        closure_report=source,  # type: ignore[arg-type]
    )

    source["closureDigest"] = "d" * 64
    source["definitionDigests"][0]["revision"] = "mutated"  # type: ignore[index]
    source["definitionDigests"].append(  # type: ignore[union-attr]
        {"kind": "quest", "revision": "extra", "digest": "e" * 64}
    )

    assert draft.closure_report is not None
    assert draft.closure_report["closureDigest"] == "b" * 64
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
        "errorCode": "CONTENT_RELEASE_HEAD_CONFLICT",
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
    source["errorCode"] = "ADMIN_FORBIDDEN"

    assert event.metadata["promotionId"] == "promotion_a"
    assert event.metadata["errorCode"] == "CONTENT_RELEASE_HEAD_CONFLICT"
    with pytest.raises(TypeError):
        event.metadata["promotionId"] = "promotion_mutated"  # type: ignore[index]


def test_publication_started_audit_accepts_only_bounded_ownership_metadata() -> None:
    now = datetime(2026, 8, 24, tzinfo=UTC)
    event = AuditEvent(
        id="audit_started_a",
        actor_id="actor-a",
        action="PROMOTION_PUBLICATION_STARTED",
        target_type="PROMOTION",
        target_id="promotion_a",
        metadata={
            "promotionId": "promotion_a",
            "expectedReleaseId": f"release-{'a' * 32}",
        },
        created_at=now,
    )

    assert dict(event.metadata) == {
        "promotionId": "promotion_a",
        "expectedReleaseId": f"release-{'a' * 32}",
    }
    with pytest.raises(ValueError, match="fields are invalid"):
        AuditEvent(
            id="audit_started_b",
            actor_id="actor-a",
            action="PROMOTION_PUBLICATION_STARTED",
            target_type="PROMOTION",
            target_id="promotion_a",
            metadata={
                "promotionId": "promotion_a",
                "expectedReleaseId": f"release-{'a' * 32}",
                "artifactUri": "secret://must-not-leak",
            },
            created_at=now,
        )


def test_idempotency_response_is_deeply_immutable_and_detached_from_caller() -> None:
    now = datetime(2026, 8, 24, tzinfo=UTC)
    source = {
        "error": {"code": "DRAFT_VERSION_CONFLICT"},
        "statusCode": 409,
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

    source["statusCode"] = 422
    source["error"]["code"] = "ADMIN_FORBIDDEN"  # type: ignore[index]

    assert record.response_body is not None
    assert record.response_body["statusCode"] == 409
    assert record.response_body["error"]["code"] == "DRAFT_VERSION_CONFLICT"
    with pytest.raises(TypeError):
        record.response_body["statusCode"] = 422  # type: ignore[index]
    with pytest.raises(TypeError):
        record.response_body["error"]["code"] = "ADMIN_FORBIDDEN"  # type: ignore[index]


def test_nested_prebuilt_safe_objects_count_toward_enclosing_value_budget() -> None:
    prebuilt = SafeJsonObject({"id": "nested-id"})

    with pytest.raises(ValueError, match="total value"):
        freeze_safe_json_object(
            {
                "left": [prebuilt] * 128,
                "right": [prebuilt] * 128,
            }
        )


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


def test_draft_closure_report_accepts_actual_p0_storage_shape() -> None:
    closure = _p0_character_pack_closure()

    draft = DraftRecord(
        id="draft_a",
        state=DraftState.VALIDATED,
        draft_version=1,
        artifact_uri="artifact://pack-a.tar",
        artifact_sha256="c" * 64,
        quest_revision=closure.quest_revision,
        created_by="actor-a",
        created_at=datetime(2026, 8, 24, tzinfo=UTC),
        updated_at=datetime(2026, 8, 24, tzinfo=UTC),
        closure_digest=closure.closure_digest,
        closure_report=closure.as_dict(),  # type: ignore[arg-type]
    )

    assert draft.closure_report is not None
    assert draft.closure_report["splitPromptBundleRevisions"] == ("character-a-split-r1",)
    assert draft.closure_report["definitionDigests"][0]["digest"] == "a" * 64


def test_audit_metadata_rejects_authorization_payload_outside_action_schema() -> None:
    with pytest.raises(ValueError, match="DRAFT_CREATED"):
        AuditEvent(
            id="audit_a",
            actor_id="actor-a",
            action="DRAFT_CREATED",
            target_type="DRAFT",
            target_id="draft_a",
            metadata={"authorization": "Bearer_admin-secret"},  # type: ignore[arg-type]
            created_at=datetime(2026, 8, 24, tzinfo=UTC),
        )


def test_audit_metadata_accepts_approved_draft_action_shape() -> None:
    event = AuditEvent(
        id="audit_a",
        actor_id="actor-a",
        action="DRAFT_VALIDATED",
        target_type="DRAFT",
        target_id="draft_a",
        metadata={  # type: ignore[arg-type]
            "draftId": "draft_a",
            "draftVersion": 2,
            "artifactSha256": "a" * 64,
            "closureDigest": "b" * 64,
        },
        created_at=datetime(2026, 8, 24, tzinfo=UTC),
    )

    assert event.metadata["draftVersion"] == 2


def test_idempotency_response_rejects_authorization_outside_operation_schema() -> None:
    with pytest.raises(ValueError, match="UPDATE_DRAFT"):
        IdempotencyRecord(
            id="idem_a",
            actor_id="actor-a",
            operation="UPDATE_DRAFT",
            idempotency_key="idem-a",
            request_hash="a" * 64,
            state="COMPLETED",
            created_at=datetime(2026, 8, 24, tzinfo=UTC),
            status_code=200,
            response_body={  # type: ignore[arg-type]
                "draftId": "draft_a",
                "authorization": "Bearer_admin-secret",
            },
        )


def _completed_idempotency(
    operation: str,
    response_body: dict[str, object],
    *,
    status_code: int = 200,
) -> IdempotencyRecord:
    return IdempotencyRecord(
        id="idem_a",
        actor_id="actor-a",
        operation=operation,
        idempotency_key="idem-a",
        request_hash="a" * 64,
        state="COMPLETED",
        created_at=datetime(2026, 8, 24, tzinfo=UTC),
        status_code=status_code,
        response_body=response_body,  # type: ignore[arg-type]
    )


def test_idempotency_response_accepts_approved_promotion_result_shape() -> None:
    record = _completed_idempotency(
        "PROMOTE_DRAFT",
        {
            "promotionId": "promotion_a",
            "state": "PUBLISHED",
            "environment": "production",
            "sourceEnvironment": "staging",
            "sourceReleaseId": f"release-{'a' * 32}",
            "artifactSha256": "b" * 64,
            "closureDigest": "c" * 64,
            "targetReleaseId": f"release-{'d' * 32}",
            "verifyStatus": "PASSED",
        },
    )

    assert record.response_body is not None
    assert record.response_body["state"] == "PUBLISHED"


@pytest.mark.parametrize(
    ("operation", "response_body"),
    (
        (
            "SUBMIT_DRAFT",
            {
                "draftId": "draft_a",
                "draftVersion": 2,
                "state": "SUBMITTED",
                "artifactSha256": "a" * 64,
                "closureDigest": "b" * 64,
                "auditId": "audit_submit_a",
            },
        ),
        (
            "REVIEW_DRAFT",
            {
                "draftId": "draft_a",
                "draftVersion": 2,
                "state": "APPROVED",
                "artifactSha256": "a" * 64,
                "closureDigest": "b" * 64,
                "reviewId": "review_a",
                "decision": "APPROVED",
                "auditId": "audit_review_a",
            },
        ),
    ),
)
def test_idempotency_submit_and_review_results_accept_bounded_audit_id(
    operation: str,
    response_body: dict[str, object],
) -> None:
    record = _completed_idempotency(operation, response_body)

    assert record.response_body is not None
    assert record.response_body["auditId"] == response_body["auditId"]


def test_idempotency_validate_result_accepts_actual_p0_closure_report() -> None:
    closure = _p0_character_pack_closure()
    record = _completed_idempotency(
        "VALIDATE_DRAFT",
        {
            "draftId": "draft_a",
            "draftVersion": 2,
            "state": "VALIDATED",
            "artifactSha256": "c" * 64,
            "closureDigest": closure.closure_digest,
            "closureReport": closure.as_dict(),
        },
    )

    assert record.response_body is not None
    assert record.response_body["closureReport"]["splitPromptBundleRevisions"] == (
        "character-a-split-r1",
    )


def test_idempotency_validate_result_delegates_closure_shape_validation() -> None:
    closure_report = _p0_character_pack_closure().as_dict()
    closure_report["authorization"] = "Bearer_admin-secret"

    with pytest.raises(ValueError, match="closure_report"):
        _completed_idempotency(
            "VALIDATE_DRAFT",
            {
                "draftId": "draft_a",
                "draftVersion": 2,
                "state": "VALIDATED",
                "artifactSha256": "c" * 64,
                "closureDigest": "b" * 64,
                "closureReport": closure_report,
            },
        )


def test_idempotency_create_result_does_not_accept_audit_id() -> None:
    with pytest.raises(ValueError, match="CREATE_DRAFT"):
        _completed_idempotency(
            "CREATE_DRAFT",
            {"draftId": "draft_a", "auditId": "audit_a"},
            status_code=201,
        )


def test_idempotency_submit_result_rejects_unbounded_audit_id() -> None:
    with pytest.raises(ValueError, match="bounded identifier"):
        _completed_idempotency(
            "SUBMIT_DRAFT",
            {"draftId": "draft_a", "auditId": "a" * 129},
        )


def test_idempotency_error_accepts_code_specific_version_snapshot() -> None:
    record = IdempotencyRecord(
        id="idem_a",
        actor_id="actor-a",
        operation="UPDATE_DRAFT",
        idempotency_key="idem-a",
        request_hash="a" * 64,
        state="COMPLETED",
        created_at=datetime(2026, 8, 24, tzinfo=UTC),
        status_code=409,
        response_body={  # type: ignore[arg-type]
            "error": {
                "code": "DRAFT_VERSION_CONFLICT",
                "metadata": {"expectedDraftVersion": 2, "currentDraftVersion": 3},
            },
            "statusCode": 409,
        },
    )

    assert record.response_body is not None
    assert record.response_body["error"]["metadata"]["currentDraftVersion"] == 3


def test_idempotency_error_rejects_metadata_from_a_different_error_code() -> None:
    with pytest.raises(ValueError, match="metadata"):
        IdempotencyRecord(
            id="idem_a",
            actor_id="actor-a",
            operation="UPDATE_DRAFT",
            idempotency_key="idem-a",
            request_hash="a" * 64,
            state="COMPLETED",
            created_at=datetime(2026, 8, 24, tzinfo=UTC),
            status_code=409,
            response_body={  # type: ignore[arg-type]
                "error": {
                    "code": "DRAFT_VERSION_CONFLICT",
                    "metadata": {"expectedReleaseId": f"release-{'a' * 32}"},
                },
                "statusCode": 409,
            },
        )


def test_idempotency_error_rejects_an_unapproved_operation() -> None:
    with pytest.raises(ValueError, match="operation"):
        IdempotencyRecord(
            id="idem_a",
            actor_id="actor-a",
            operation="ARBITRARY_OPERATION",
            idempotency_key="idem-a",
            request_hash="a" * 64,
            state="COMPLETED",
            created_at=datetime(2026, 8, 24, tzinfo=UTC),
            status_code=400,
            response_body={  # type: ignore[arg-type]
                "error": {"code": "ADMIN_INPUT_INVALID"},
                "statusCode": 400,
            },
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
