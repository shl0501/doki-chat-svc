from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from threading import BoundedSemaphore, Event, Lock, Thread
from types import SimpleNamespace
from uuid import UUID

import pytest

import relationship_quest_chat.application.admin.artifacts as artifacts_module
from relationship_quest_chat.application.admin.artifacts import CharacterPackArtifactValidator
from relationship_quest_chat.application.admin.drafts import DraftService, ValidateDraft
from relationship_quest_chat.application.admin.errors import (
    AdminAuthenticationFailed,
    AdminConflict,
    AdminDependencyUnavailable,
    AdminForbidden,
    AdminInputInvalid,
    CharacterPackInvalid,
)
from relationship_quest_chat.application.admin.idempotency import request_fingerprint
from relationship_quest_chat.application.admin.promotions import (
    PromoteDraft,
    PromotionService,
)
from relationship_quest_chat.domain.admin_control_plane import (
    ActorContext,
    AdminRole,
    AuditEvent,
    DraftRecord,
    DraftState,
    IdempotencyRecord,
    Principal,
    PrincipalStatus,
    PromotionRecord,
    PromotionState,
    ReviewDecision,
    ReviewRecord,
    VerifyStatus,
)
from relationship_quest_chat.domain.content.character_pack import CharacterPackClosure
from relationship_quest_chat.ports.content_publication import (
    PublicationHeadConflict,
    PublicationResult,
    ReconciledRelease,
    VerificationFinding,
)
from tests.support.admin_fakes import FakeAdminRepository

NOW = datetime(2026, 8, 24, 12, tzinfo=UTC)
ARTIFACT_DIGEST = "a" * 64
CHANGED_ARTIFACT_DIGEST = "b" * 64
CLOSURE_DIGEST = "c" * 64
CHANGED_CLOSURE_DIGEST = "d" * 64
RELEASE_OLD = f"release-{'1' * 32}"
RELEASE_NEW = f"release-{'2' * 32}"
RELEASE_LATER = f"release-{'3' * 32}"
RELEASE_OTHER = f"release-{'4' * 32}"

PROMOTER = ActorContext(
    actor_id="promoter-a",
    roles=frozenset({AdminRole.PROMOTER}),
    request_id="request-a",
    idempotency_key="promotion-key-a",
)
PRODUCTION_PUBLISHER = ActorContext(
    actor_id="publisher-a",
    roles=frozenset({AdminRole.PRODUCTION_PUBLISHER}),
    request_id="request-production-a",
    idempotency_key="promotion-key-production-a",
)
REVIEWER_ID = "reviewer-a"

CANARY_COMMAND = PromoteDraft(
    draft_id="draft-a",
    draft_version=3,
    expected_release_id=RELEASE_OLD,
    source_environment=None,
    source_release_id=None,
)
PRODUCTION_COMMAND = replace(
    CANARY_COMMAND,
    source_environment="canary",
    source_release_id=RELEASE_OLD,
)


class SequentialIds:
    def __init__(self) -> None:
        self._next = 0

    def __call__(self, prefix: str) -> str:
        self._next += 1
        return f"{prefix}_{self._next}"


class FakeArtifactValidator:
    def __init__(
        self,
        *,
        artifact_sha256: str = ARTIFACT_DIGEST,
        closure_digest: str = CLOSURE_DIGEST,
        on_enter: Callable[[], None] | None = None,
    ) -> None:
        self.artifact_sha256 = artifact_sha256
        self.closure_digest = closure_digest
        self.on_enter = on_enter
        self.calls: list[dict[str, str]] = []
        self.active = False
        self.loaded_tree = SimpleNamespace(
            definitions=(),
            pointers=(),
            retired_pointers=(),
        )

    @contextmanager
    def validate(
        self,
        *,
        reference: str,
        expected_sha256: str,
        quest_revision: str,
    ) -> Iterator[SimpleNamespace]:
        self.calls.append(
            {
                "reference": reference,
                "expected_sha256": expected_sha256,
                "quest_revision": quest_revision,
            }
        )
        self.active = True
        if self.on_enter is not None:
            self.on_enter()
        try:
            yield SimpleNamespace(
                data_dir=Path("/tmp/task6/materialized/data"),
                artifact_sha256=self.artifact_sha256,
                loaded_tree=self.loaded_tree,
                closure=SimpleNamespace(closure_digest=self.closure_digest),
            )
        finally:
            self.active = False


class CountingBoundedSemaphore(BoundedSemaphore):
    def __init__(self) -> None:
        super().__init__(1)
        self.acquire_count = 0

    def acquire(self, blocking: bool = True, timeout: float | None = None) -> bool:
        self.acquire_count += 1
        return super().acquire(blocking, timeout)

    def __enter__(self) -> CountingBoundedSemaphore:
        self.acquire()
        return self


class TrackingMaterializationStore:
    def __init__(
        self,
        *,
        first_entered: Event | None = None,
        release_first: Event | None = None,
    ) -> None:
        self._lock = Lock()
        self._first_entered = first_entered
        self._release_first = release_first
        self.calls = 0
        self.active = 0
        self.max_active = 0

    @contextmanager
    def materialize(
        self,
        reference: str,
        *,
        expected_sha256: str,
    ) -> Iterator[SimpleNamespace]:
        del reference
        with self._lock:
            self.calls += 1
            is_first = self.calls == 1
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        try:
            if is_first and self._first_entered is not None:
                self._first_entered.set()
                assert self._release_first is not None
                assert self._release_first.wait(timeout=5)
            yield SimpleNamespace(
                data_dir=Path("/tmp/task6/materialized/data"),
                artifact_sha256=expected_sha256,
            )
        finally:
            with self._lock:
                self.active -= 1


class SimplePublicationGateway:
    def __init__(self) -> None:
        self.head = RELEASE_OLD
        self.publish_calls = 0

    def current_head(self) -> str:
        return self.head

    def publish(self, *, data_dir: Path, expected_release_id: str) -> PublicationResult:
        assert data_dir == Path("/tmp/task6/materialized/data")
        assert expected_release_id == RELEASE_OLD
        self.publish_calls += 1
        self.head = RELEASE_NEW
        return PublicationResult(release_id=RELEASE_NEW)

    def verify(self, *, data_dir: Path) -> tuple[VerificationFinding, ...]:
        assert data_dir == Path("/tmp/task6/materialized/data")
        return ()

    def reconcile_successor(
        self,
        *,
        loaded_tree: object,
        expected_release_id: str,
    ) -> ReconciledRelease | None:
        del loaded_tree, expected_release_id
        return None


@pytest.fixture
def lightweight_artifact_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    loaded_tree = SimpleNamespace(definitions=(), pointers=(), retired_pointers=())
    closure = CharacterPackClosure(
        schema_version="character-pack-closure-v1",
        character_uid=UUID("10000000-0000-4000-8000-000000000001"),
        quest_revision="fixture-approved-quest-r1",
        persona_revision="fixture-persona-r1",
        chapter_uids=(),
        relationship_profile_revisions=(),
        chapter_definition_revisions=(),
        chapter_asset_revisions=(),
        split_prompt_bundle_revisions=(),
        prompt_frame_revision="frame-r1",
        model_config_revisions=(),
        activity_revisions=(),
        definition_pins=(),
        closure_digest=CLOSURE_DIGEST,
    )
    monkeypatch.setattr(artifacts_module, "load_data_tree", lambda _path: loaded_tree)
    monkeypatch.setattr(artifacts_module, "validate_tree", lambda _tree: None)
    monkeypatch.setattr(
        artifacts_module,
        "active_shared_prompt_frame_revision",
        lambda _source: "frame-r1",
    )
    monkeypatch.setattr(
        artifacts_module,
        "resolve_character_pack",
        lambda _source, _quest, _frame: closure,
    )


class FakePublicationGateway:
    def __init__(
        self,
        validator: FakeArtifactValidator,
        *,
        current_head: str = RELEASE_OLD,
        release_id: str = RELEASE_NEW,
        findings: tuple[VerificationFinding, ...] = (),
        reconciled: ReconciledRelease | None = None,
        publish_error: Exception | None = None,
        repository: FakeAdminRepository | None = None,
        head_observations: tuple[str | None, ...] | None = None,
        on_verify: Callable[[], None] | None = None,
    ) -> None:
        self.validator = validator
        self.current_head_value = current_head
        self.release_id = release_id
        self.findings = findings
        self.reconciled = reconciled
        self.publish_error = publish_error
        self.repository = repository
        self.head_observations = list(head_observations or ())
        self.on_verify = on_verify
        self.publish_calls: list[tuple[Path, str]] = []
        self.verify_calls: list[Path] = []
        self.reconcile_calls: list[tuple[object, str]] = []
        self.current_head_calls = 0

    def _assert_no_admin_transaction(self) -> None:
        if self.repository is not None:
            assert self.repository.transaction_depth == 0

    def current_head(self) -> str | None:
        assert self.validator.active
        self._assert_no_admin_transaction()
        self.current_head_calls += 1
        if self.head_observations:
            return self.head_observations.pop(0)
        return self.current_head_value

    def publish(self, *, data_dir: Path, expected_release_id: str) -> PublicationResult:
        assert self.validator.active
        self._assert_no_admin_transaction()
        self.publish_calls.append((data_dir, expected_release_id))
        if self.publish_error is not None:
            raise self.publish_error
        self.current_head_value = self.release_id
        return PublicationResult(release_id=self.release_id)

    def verify(self, *, data_dir: Path) -> tuple[VerificationFinding, ...]:
        assert self.validator.active
        self._assert_no_admin_transaction()
        self.verify_calls.append(data_dir)
        if self.on_verify is not None:
            self.on_verify()
        return self.findings

    def reconcile_successor(
        self,
        *,
        loaded_tree: object,
        expected_release_id: str,
    ) -> ReconciledRelease | None:
        assert self.validator.active
        self._assert_no_admin_transaction()
        self.reconcile_calls.append((loaded_tree, expected_release_id))
        return self.reconciled


class CommitThenRaisePublicationGateway(FakePublicationGateway):
    def publish(self, *, data_dir: Path, expected_release_id: str) -> PublicationResult:
        assert self.validator.active
        self._assert_no_admin_transaction()
        self.publish_calls.append((data_dir, expected_release_id))
        self.current_head_value = self.release_id
        self.reconciled = ReconciledRelease(release_id=self.release_id, is_current=True)
        raise RuntimeError("publisher response lost after commit")


class BlockingSuccessGateway:
    def __init__(self, repository: FakeAdminRepository) -> None:
        self.repository = repository
        self.publish_entered = Event()
        self.second_publish_entered = Event()
        self.allow_publish = Event()
        self.head = RELEASE_OLD
        self.publish_calls = 0

    def _assert_external_scope(self) -> None:
        assert self.repository.transaction_depth == 0

    def current_head(self) -> str | None:
        self._assert_external_scope()
        return self.head

    def publish(self, *, data_dir: Path, expected_release_id: str) -> PublicationResult:
        self._assert_external_scope()
        assert data_dir == Path("/tmp/task6/materialized/data")
        assert expected_release_id == RELEASE_OLD
        self.publish_calls += 1
        if self.publish_calls == 1:
            self.publish_entered.set()
            assert self.allow_publish.wait(timeout=5)
        else:
            self.second_publish_entered.set()
        self.head = RELEASE_NEW
        return PublicationResult(release_id=RELEASE_NEW)

    def verify(self, *, data_dir: Path) -> tuple[VerificationFinding, ...]:
        self._assert_external_scope()
        assert data_dir == Path("/tmp/task6/materialized/data")
        return ()

    def reconcile_successor(
        self,
        *,
        loaded_tree: object,
        expected_release_id: str,
    ) -> ReconciledRelease | None:
        raise AssertionError("authorization-race worker must not reconcile")


def threaded_promotion(
    *,
    name: str,
    service: PromotionService,
    results: dict[str, PromotionRecord],
    errors: dict[str, BaseException],
    completed: dict[str, Event],
) -> Thread:
    def run() -> None:
        try:
            results[name] = service.promote(actor=PROMOTER, command=CANARY_COMMAND)
        except BaseException as error:
            errors[name] = error
        finally:
            completed[name].set()

    return Thread(target=run, name=name)


def principal(actor_id: str) -> Principal:
    return Principal(
        actor_id=actor_id,
        status=PrincipalStatus.ACTIVE,
        created_at=NOW,
        updated_at=NOW,
    )


def approved_draft(*, state: DraftState = DraftState.APPROVED) -> DraftRecord:
    return DraftRecord(
        id=CANARY_COMMAND.draft_id,
        state=state,
        draft_version=CANARY_COMMAND.draft_version,
        artifact_uri="artifact://approved-pack.tar",
        artifact_sha256=ARTIFACT_DIGEST,
        quest_revision="fixture-approved-quest-r1",
        created_by="author-a",
        created_at=NOW,
        updated_at=NOW,
        closure_digest=CLOSURE_DIGEST,
    )


def approved_review(draft: DraftRecord, *, actor_id: str = REVIEWER_ID) -> ReviewRecord:
    return ReviewRecord(
        id="review-a",
        draft_id=draft.id,
        draft_version=draft.draft_version,
        decision=ReviewDecision.APPROVED,
        actor_id=actor_id,
        artifact_sha256=draft.artifact_sha256,
        closure_digest=draft.closure_digest or CLOSURE_DIGEST,
        reason="approved",
        created_at=NOW,
    )


def repository_with_approval(
    *,
    actor: ActorContext = PROMOTER,
    actor_role: AdminRole = AdminRole.PROMOTER,
    state: DraftState = DraftState.APPROVED,
    reviewer_id: str = REVIEWER_ID,
) -> FakeAdminRepository:
    repository = FakeAdminRepository()
    repository.seed_principal(principal(actor.actor_id), roles=frozenset({actor_role}))
    if reviewer_id != actor.actor_id:
        repository.seed_principal(
            principal(reviewer_id),
            roles=frozenset({AdminRole.REVIEWER}),
        )
    elif AdminRole.REVIEWER is not actor_role:
        repository.seed_principal(
            principal(reviewer_id),
            roles=frozenset({AdminRole.REVIEWER}),
        )
    draft = approved_draft(state=state)
    repository.drafts[draft.id] = draft
    repository.reviews[(draft.id, draft.draft_version)] = approved_review(
        draft,
        actor_id=reviewer_id,
    )
    return repository


def service_for(
    repository: FakeAdminRepository,
    *,
    environment: str = "canary",
    validator: FakeArtifactValidator | None = None,
    gateway: FakePublicationGateway | None = None,
) -> tuple[PromotionService, FakeArtifactValidator, FakePublicationGateway]:
    validator = validator or FakeArtifactValidator()
    gateway = gateway or FakePublicationGateway(validator)
    return (
        PromotionService(
            repository,
            validator,
            gateway,
            environment=environment,
            clock=lambda: NOW,
            id_factory=SequentialIds(),
        ),
        validator,
        gateway,
    )


def revoke(repository: FakeAdminRepository, actor_id: str, role: AdminRole) -> None:
    repository.role_bindings = [
        replace(binding, revoked_by="owner-a", revoked_at=NOW)
        if binding.actor_id == actor_id and binding.role is role and binding.revoked_at is None
        else binding
        for binding in repository.role_bindings
    ]


def only_promotion(repository: FakeAdminRepository) -> PromotionRecord:
    assert len(repository.promotions) == 1
    return next(iter(repository.promotions.values()))


def promotion_payload(command: PromoteDraft) -> dict[str, object]:
    return {
        "draftVersion": command.draft_version,
        "expectedReleaseId": command.expected_release_id,
        "sourceEnvironment": command.source_environment,
        "sourceReleaseId": command.source_release_id,
    }


def seed_pending(
    repository: FakeAdminRepository,
    *,
    actor: ActorContext = PROMOTER,
    command: PromoteDraft = CANARY_COMMAND,
    environment: str = "canary",
) -> PromotionRecord:
    draft = repository.drafts[command.draft_id]
    review = repository.reviews[(draft.id, draft.draft_version)]
    pending = PromotionRecord(
        id="promotion-pending-a",
        draft_id=draft.id,
        draft_version=draft.draft_version,
        environment=environment,
        state=PromotionState.PENDING,
        actor_id=actor.actor_id,
        review_id=review.id,
        artifact_sha256=draft.artifact_sha256,
        closure_digest=draft.closure_digest or CLOSURE_DIGEST,
        expected_release_id=command.expected_release_id,
        source_environment=command.source_environment,
        source_release_id=command.source_release_id,
        created_at=NOW,
    )
    repository.promotions[pending.id] = pending
    repository.idempotency_records[(actor.actor_id, "PROMOTE_DRAFT", actor.idempotency_key)] = (
        IdempotencyRecord(
            id="idem-pending-a",
            actor_id=actor.actor_id,
            operation="PROMOTE_DRAFT",
            idempotency_key=actor.idempotency_key or "",
            request_hash=request_fingerprint(
                "PROMOTE_DRAFT",
                actor.actor_id,
                command.draft_id,
                promotion_payload(command),
            ),
            state="IN_PROGRESS",
            resource_type="PROMOTION",
            resource_id=pending.id,
            created_at=NOW,
        )
    )
    return pending


def seed_publication_started(
    repository: FakeAdminRepository,
    promotion: PromotionRecord,
) -> None:
    repository.audit_events.append(
        AuditEvent(
            id="audit-publication-started-a",
            actor_id=promotion.actor_id,
            action="PROMOTION_PUBLICATION_STARTED",
            target_type="PROMOTION",
            target_id=promotion.id,
            request_id=PROMOTER.request_id,
            idempotency_key=PROMOTER.idempotency_key,
            metadata={
                "promotionId": promotion.id,
                "expectedReleaseId": promotion.expected_release_id,
            },
            created_at=NOW,
        )
    )


def test_missing_environment_role_is_rejected_before_intent() -> None:
    repository = repository_with_approval()
    revoke(repository, PROMOTER.actor_id, AdminRole.PROMOTER)
    service, _, gateway = service_for(repository)

    with pytest.raises(AdminForbidden):
        service.promote(actor=PROMOTER, command=CANARY_COMMAND)

    assert repository.promotions == {}
    assert repository.idempotency_records == {}
    assert repository.audit_events == []
    assert gateway.publish_calls == []


def test_non_approved_draft_is_rejected_before_intent() -> None:
    repository = repository_with_approval(state=DraftState.SUBMITTED)
    service, _, gateway = service_for(repository)

    with pytest.raises(AdminConflict) as raised:
        service.promote(actor=PROMOTER, command=CANARY_COMMAND)

    assert raised.value.code == "DRAFT_STATE_CONFLICT"
    assert repository.promotions == {}
    assert gateway.publish_calls == []


def test_stale_draft_version_is_rejected_before_intent() -> None:
    repository = repository_with_approval()
    service, _, gateway = service_for(repository)

    with pytest.raises(AdminConflict) as raised:
        service.promote(actor=PROMOTER, command=replace(CANARY_COMMAND, draft_version=2))

    assert raised.value.code == "DRAFT_VERSION_CONFLICT"
    assert repository.promotions == {}
    assert gateway.publish_calls == []


def test_revoked_reviewer_role_is_rejected_before_intent() -> None:
    repository = repository_with_approval()
    revoke(repository, REVIEWER_ID, AdminRole.REVIEWER)
    service, _, gateway = service_for(repository)

    with pytest.raises(AdminForbidden):
        service.promote(actor=PROMOTER, command=CANARY_COMMAND)

    assert repository.promotions == {}
    assert repository.idempotency_records == {}
    assert gateway.publish_calls == []


def test_production_rechecks_reviewer_role_at_publication_boundary() -> None:
    repository = repository_with_approval(
        actor=PRODUCTION_PUBLISHER,
        actor_role=AdminRole.PRODUCTION_PUBLISHER,
    )
    validator = FakeArtifactValidator(
        on_enter=lambda: revoke(repository, REVIEWER_ID, AdminRole.REVIEWER)
    )
    gateway = FakePublicationGateway(validator)
    service, _, _ = service_for(
        repository,
        environment="production",
        validator=validator,
        gateway=gateway,
    )

    with pytest.raises(AdminForbidden):
        service.promote(actor=PRODUCTION_PUBLISHER, command=PRODUCTION_COMMAND)

    assert gateway.publish_calls == []
    assert only_promotion(repository).state is PromotionState.FAILED


def test_environment_role_is_rechecked_at_publication_boundary() -> None:
    repository = repository_with_approval()
    validator = FakeArtifactValidator(
        on_enter=lambda: revoke(repository, PROMOTER.actor_id, AdminRole.PROMOTER)
    )
    gateway = FakePublicationGateway(validator)
    service, _, _ = service_for(repository, validator=validator, gateway=gateway)

    with pytest.raises(AdminForbidden):
        service.promote(actor=PROMOTER, command=CANARY_COMMAND)

    assert gateway.publish_calls == []
    assert only_promotion(repository).state is PromotionState.FAILED


def test_changed_artifact_digest_conflicts_without_publish() -> None:
    repository = repository_with_approval()
    validator = FakeArtifactValidator(artifact_sha256=CHANGED_ARTIFACT_DIGEST)
    gateway = FakePublicationGateway(validator)
    service, _, _ = service_for(repository, validator=validator, gateway=gateway)

    with pytest.raises(AdminConflict) as raised:
        service.promote(actor=PROMOTER, command=CANARY_COMMAND)

    assert raised.value.code == "ARTIFACT_DIGEST_CONFLICT"
    assert gateway.publish_calls == []
    assert only_promotion(repository).state is PromotionState.CONFLICT


def test_changed_closure_digest_conflicts_without_publish() -> None:
    repository = repository_with_approval()
    validator = FakeArtifactValidator(closure_digest=CHANGED_CLOSURE_DIGEST)
    gateway = FakePublicationGateway(validator)
    service, _, _ = service_for(repository, validator=validator, gateway=gateway)

    with pytest.raises(AdminConflict) as raised:
        service.promote(actor=PROMOTER, command=CANARY_COMMAND)

    assert raised.value.code == "APPROVED_FINGERPRINT_CONFLICT"
    assert gateway.publish_calls == []
    assert only_promotion(repository).state is PromotionState.CONFLICT


@pytest.mark.parametrize(
    "intent_change",
    (
        {"expected_release_id": RELEASE_OTHER},
        {"source_environment": "staging"},
        {"source_release_id": RELEASE_OTHER},
    ),
)
def test_locked_pending_intent_is_rechecked_at_publication_boundary(
    intent_change: dict[str, str],
) -> None:
    repository = repository_with_approval(
        actor=PRODUCTION_PUBLISHER,
        actor_role=AdminRole.PRODUCTION_PUBLISHER,
    )

    def mutate_pending_intent() -> None:
        pending = only_promotion(repository)
        repository.promotions[pending.id] = replace(pending, **intent_change)

    validator = FakeArtifactValidator(on_enter=mutate_pending_intent)
    gateway = FakePublicationGateway(validator)
    service, _, _ = service_for(
        repository,
        environment="production",
        validator=validator,
        gateway=gateway,
    )

    with pytest.raises(AdminConflict) as raised:
        service.promote(actor=PRODUCTION_PUBLISHER, command=PRODUCTION_COMMAND)

    assert raised.value.code == "PROMOTION_INTENT_CONFLICT"
    assert gateway.publish_calls == []
    assert only_promotion(repository).state is PromotionState.CONFLICT


def test_production_rejects_the_approving_actor() -> None:
    repository = repository_with_approval(
        actor=PRODUCTION_PUBLISHER,
        actor_role=AdminRole.PRODUCTION_PUBLISHER,
        reviewer_id=PRODUCTION_PUBLISHER.actor_id,
    )
    service, _, gateway = service_for(repository, environment="production")

    with pytest.raises(AdminForbidden, match="must differ"):
        service.promote(actor=PRODUCTION_PUBLISHER, command=PRODUCTION_COMMAND)

    assert repository.promotions == {}
    assert gateway.publish_calls == []


@pytest.mark.parametrize(
    "command",
    (
        replace(PRODUCTION_COMMAND, source_environment=None),
        replace(PRODUCTION_COMMAND, source_release_id=None),
        replace(PRODUCTION_COMMAND, source_environment="production"),
    ),
)
def test_production_requires_non_production_source_lineage(command: PromoteDraft) -> None:
    repository = repository_with_approval(
        actor=PRODUCTION_PUBLISHER,
        actor_role=AdminRole.PRODUCTION_PUBLISHER,
    )
    service, _, gateway = service_for(repository, environment="production")

    with pytest.raises(AdminInputInvalid):
        service.promote(actor=PRODUCTION_PUBLISHER, command=command)

    assert repository.promotions == {}
    assert gateway.publish_calls == []


def test_non_production_promoter_persists_intent_before_external_validation() -> None:
    repository = repository_with_approval()

    def assert_intent() -> None:
        pending = only_promotion(repository)
        assert pending.state is PromotionState.PENDING
        assert repository.audit_count("PROMOTION_INTENT") == 1
        assert (
            repository.idempotency_records[
                (PROMOTER.actor_id, "PROMOTE_DRAFT", PROMOTER.idempotency_key)
            ].state
            == "IN_PROGRESS"
        )

    validator = FakeArtifactValidator(on_enter=assert_intent)
    gateway = FakePublicationGateway(validator)
    service, _, _ = service_for(repository, validator=validator, gateway=gateway)

    result = service.promote(actor=PROMOTER, command=CANARY_COMMAND)

    assert result.state is PromotionState.PUBLISHED
    assert result.target_release_id == RELEASE_NEW
    assert result.verify_status is VerifyStatus.PASSED
    assert gateway.publish_calls == [(Path("/tmp/task6/materialized/data"), RELEASE_OLD)]
    assert validator.calls == [
        {
            "reference": "artifact://approved-pack.tar",
            "expected_sha256": ARTIFACT_DIGEST,
            "quest_revision": "fixture-approved-quest-r1",
        }
    ]
    assert repository.audit_count("PROMOTION_PUBLISHED") == 1


def test_expected_head_conflict_is_bounded_and_terminal() -> None:
    repository = repository_with_approval()
    validator = FakeArtifactValidator()
    gateway = FakePublicationGateway(
        validator,
        publish_error=PublicationHeadConflict(
            expected_release_id=RELEASE_OLD,
            current_release_id=RELEASE_OTHER,
        ),
    )
    service, _, _ = service_for(repository, validator=validator, gateway=gateway)

    with pytest.raises(AdminConflict) as raised:
        service.promote(actor=PROMOTER, command=CANARY_COMMAND)

    assert raised.value.code == "CONTENT_RELEASE_HEAD_CONFLICT"
    assert dict(raised.value.metadata) == {
        "expectedReleaseId": RELEASE_OLD,
        "currentReleaseId": RELEASE_OTHER,
    }
    stored = only_promotion(repository)
    assert stored.state is PromotionState.CONFLICT
    assert stored.error_code == "CONTENT_RELEASE_HEAD_CONFLICT"
    assert stored.target_release_id is None
    assert repository.audit_count("PROMOTION_CONFLICTED") == 1


def test_verify_findings_store_the_published_target_as_failed() -> None:
    repository = repository_with_approval()
    validator = FakeArtifactValidator()
    gateway = FakePublicationGateway(
        validator,
        findings=(
            VerificationFinding(kind="quest", key="fixture-character", reason="hash_mismatch"),
        ),
    )
    service, _, _ = service_for(repository, validator=validator, gateway=gateway)

    result = service.promote(actor=PROMOTER, command=CANARY_COMMAND)

    assert result.state is PromotionState.FAILED
    assert result.target_release_id == RELEASE_NEW
    assert result.verify_status is VerifyStatus.FAILED
    assert result.error_code == "CONTENT_VERIFY_FAILED"
    assert repository.audit_count("PROMOTION_FAILED") == 1


@pytest.mark.parametrize(
    ("head", "reconciled", "expected_publish_calls"),
    (
        (RELEASE_OLD, None, 1),
        (
            RELEASE_NEW,
            ReconciledRelease(release_id=RELEASE_NEW, is_current=True),
            0,
        ),
    ),
)
def test_recovery_gateway_material_calls_have_no_admin_transaction(
    head: str,
    reconciled: ReconciledRelease | None,
    expected_publish_calls: int,
) -> None:
    repository = repository_with_approval()
    pending = seed_pending(repository)
    seed_publication_started(repository, pending)
    validator = FakeArtifactValidator()
    gateway = FakePublicationGateway(
        validator,
        current_head=head,
        reconciled=reconciled,
        repository=repository,
    )
    service, _, _ = service_for(repository, validator=validator, gateway=gateway)

    result = service.promote(actor=PROMOTER, command=CANARY_COMMAND)

    assert result.state is PromotionState.PUBLISHED
    assert len(gateway.publish_calls) == expected_publish_calls
    assert gateway.verify_calls == [Path("/tmp/task6/materialized/data")]
    assert repository.transaction_depth == 0


def test_terminal_recheck_rejects_intent_changed_during_external_work() -> None:
    repository = repository_with_approval()

    def mutate_pending_intent() -> None:
        pending = only_promotion(repository)
        repository.promotions[pending.id] = replace(
            pending,
            expected_release_id=RELEASE_OTHER,
        )

    validator = FakeArtifactValidator()
    gateway = FakePublicationGateway(
        validator,
        repository=repository,
        on_verify=mutate_pending_intent,
    )
    service, _, _ = service_for(repository, validator=validator, gateway=gateway)

    with pytest.raises(AdminConflict) as raised:
        service.promote(actor=PROMOTER, command=CANARY_COMMAND)

    assert raised.value.code == "PROMOTION_INTENT_CONFLICT"
    assert only_promotion(repository).state is PromotionState.CONFLICT


def test_fence_and_finalizer_lock_idempotency_before_promotion() -> None:
    repository = repository_with_approval()
    service, _, _ = service_for(repository)

    result = service.promote(actor=PROMOTER, command=CANARY_COMMAND)

    assert result.state is PromotionState.PUBLISHED
    orders_with_both_locks = [
        order
        for order in repository.transaction_lock_orders
        if "idempotency" in order and "promotion" in order
    ]
    assert orders_with_both_locks
    assert all(
        order.index("idempotency") < order.index("promotion") for order in orders_with_both_locks
    )


def test_promotion_transactions_follow_global_authorization_idempotency_promotion_order() -> None:
    repository = repository_with_approval()
    service, _, _ = service_for(repository)

    result = service.promote(actor=PROMOTER, command=CANARY_COMMAND)

    assert result.state is PromotionState.PUBLISHED
    orders_with_idempotency = [
        order for order in repository.transaction_lock_orders if "idempotency" in order
    ]
    assert orders_with_idempotency
    for order in orders_with_idempotency:
        idempotency_index = order.index("idempotency")
        assert all(
            index < idempotency_index
            for index, lock_class in enumerate(order)
            if lock_class == "authorization"
        )
        if "promotion" in order:
            assert idempotency_index < order.index("promotion")


def test_validation_error_terminalization_locks_idempotency_before_promotion() -> None:
    repository = repository_with_approval()

    def reject_artifact() -> None:
        raise AdminConflict(code="ARTIFACT_DIGEST_CONFLICT")

    validator = FakeArtifactValidator(on_enter=reject_artifact)
    gateway = FakePublicationGateway(validator)
    service, _, _ = service_for(repository, validator=validator, gateway=gateway)

    with pytest.raises(AdminConflict) as raised:
        service.promote(actor=PROMOTER, command=CANARY_COMMAND)

    assert raised.value.code == "ARTIFACT_DIGEST_CONFLICT"
    assert repository.transaction_lock_orders[-1] == ["idempotency", "promotion"]
    assert only_promotion(repository).state is PromotionState.CONFLICT


def test_crash_seeded_pending_without_started_terminalizes_validation_failure() -> None:
    repository = repository_with_approval()
    pending = seed_pending(repository)

    def reject_artifact() -> None:
        raise CharacterPackInvalid(code="CHARACTER_PACK_INVALID")

    validator = FakeArtifactValidator(on_enter=reject_artifact)
    gateway = FakePublicationGateway(validator)
    service, _, _ = service_for(repository, validator=validator, gateway=gateway)

    with pytest.raises(CharacterPackInvalid) as raised:
        service.promote(actor=PROMOTER, command=CANARY_COMMAND)

    assert raised.value.code == "CHARACTER_PACK_INVALID"
    terminal = only_promotion(repository)
    assert terminal.id == pending.id
    assert terminal.state is PromotionState.FAILED
    assert terminal.error_code == "CHARACTER_PACK_INVALID"
    key = (PROMOTER.actor_id, "PROMOTE_DRAFT", PROMOTER.idempotency_key)
    completed = repository.idempotency_records[key]
    assert completed.state == "COMPLETED"
    assert completed.status_code == 422
    assert completed.response_body is not None
    assert completed.response_body["statusCode"] == 422
    assert dict(completed.response_body["error"]) == {"code": "CHARACTER_PACK_INVALID"}
    assert repository.audit_count("PROMOTION_PUBLICATION_STARTED") == 0
    assert repository.audit_count("PROMOTION_FAILED") == 1
    assert gateway.publish_calls == []
    assert gateway.verify_calls == []


@pytest.mark.parametrize(
    ("head", "reconciled", "expected_state", "publish_calls", "expected_error"),
    (
        (RELEASE_OLD, None, PromotionState.PUBLISHED, 1, None),
        (
            RELEASE_NEW,
            ReconciledRelease(release_id=RELEASE_NEW, is_current=True),
            PromotionState.PUBLISHED,
            0,
            None,
        ),
        (
            RELEASE_LATER,
            ReconciledRelease(release_id=RELEASE_NEW, is_current=False),
            PromotionState.FAILED,
            0,
            "VERIFY_SUPERSEDED_BEFORE_RECOVERY",
        ),
        (
            RELEASE_OTHER,
            None,
            PromotionState.CONFLICT,
            0,
            "CONTENT_RELEASE_HEAD_CONFLICT",
        ),
    ),
)
def test_pending_reconciliation_never_blindly_republishes(
    head: str,
    reconciled: ReconciledRelease | None,
    expected_state: PromotionState,
    publish_calls: int,
    expected_error: str | None,
) -> None:
    repository = repository_with_approval()
    pending = seed_pending(repository)
    seed_publication_started(repository, pending)
    validator = FakeArtifactValidator()
    gateway = FakePublicationGateway(
        validator,
        current_head=head,
        reconciled=reconciled,
    )
    service, _, _ = service_for(repository, validator=validator, gateway=gateway)

    if expected_state is PromotionState.CONFLICT:
        with pytest.raises(AdminConflict) as raised:
            service.promote(actor=PROMOTER, command=CANARY_COMMAND)
        assert raised.value.code == "CONTENT_RELEASE_HEAD_CONFLICT"
        result = only_promotion(repository)
    else:
        result = service.promote(actor=PROMOTER, command=CANARY_COMMAND)

    assert result.id == pending.id
    assert result.state is expected_state
    assert result.error_code == expected_error
    assert len(gateway.publish_calls) == publish_calls
    if head == RELEASE_OLD:
        assert gateway.reconcile_calls == []
    else:
        assert gateway.reconcile_calls == [(validator.loaded_tree, RELEASE_OLD)]
    if reconciled is not None and reconciled.is_current:
        assert gateway.verify_calls == [Path("/tmp/task6/materialized/data")]
    if reconciled is not None and not reconciled.is_current:
        assert result.target_release_id == RELEASE_NEW
        assert result.verify_status is VerifyStatus.FAILED
        assert gateway.verify_calls == []


@pytest.mark.parametrize(
    "findings",
    (
        (),
        (
            VerificationFinding(
                kind="quest",
                key="fixture-character",
                reason="hash_mismatch",
            ),
        ),
    ),
)
def test_exact_current_recovery_that_advances_during_verify_is_superseded(
    findings: tuple[VerificationFinding, ...],
) -> None:
    repository = repository_with_approval()
    pending = seed_pending(repository)
    seed_publication_started(repository, pending)
    validator = FakeArtifactValidator()
    gateway = FakePublicationGateway(
        validator,
        findings=findings,
        reconciled=ReconciledRelease(release_id=RELEASE_NEW, is_current=True),
        head_observations=(RELEASE_NEW, RELEASE_LATER),
    )
    service, _, _ = service_for(repository, validator=validator, gateway=gateway)

    result = service.promote(actor=PROMOTER, command=CANARY_COMMAND)

    assert result.state is PromotionState.FAILED
    assert result.target_release_id == RELEASE_NEW
    assert result.verify_status is VerifyStatus.FAILED
    assert result.error_code == "VERIFY_SUPERSEDED_BEFORE_RECOVERY"
    assert gateway.current_head_calls == 2
    assert gateway.verify_calls == [Path("/tmp/task6/materialized/data")]


def test_matching_waiter_replays_error_terminalized_during_validation() -> None:
    repository = repository_with_approval()
    pending = seed_pending(repository)
    key = (PROMOTER.actor_id, "PROMOTE_DRAFT", PROMOTER.idempotency_key)
    metadata = {
        "expectedReleaseId": RELEASE_OLD,
        "currentReleaseId": RELEASE_OTHER,
    }

    def terminalize_matching_request() -> None:
        repository.promotions[pending.id] = replace(
            pending,
            state=PromotionState.CONFLICT,
            error_code="CONTENT_RELEASE_HEAD_CONFLICT",
            completed_at=NOW,
        )
        repository.idempotency_records[key] = replace(
            repository.idempotency_records[key],
            state="COMPLETED",
            status_code=409,
            response_body={
                "error": {
                    "code": "CONTENT_RELEASE_HEAD_CONFLICT",
                    "metadata": metadata,
                },
                "statusCode": 409,
            },
            completed_at=NOW,
        )

    validator = FakeArtifactValidator(on_enter=terminalize_matching_request)
    gateway = FakePublicationGateway(validator)
    service, _, _ = service_for(repository, validator=validator, gateway=gateway)

    for _ in range(2):
        with pytest.raises(AdminConflict) as raised:
            service.promote(actor=PROMOTER, command=CANARY_COMMAND)
        assert raised.value.code == "CONTENT_RELEASE_HEAD_CONFLICT"
        assert dict(raised.value.metadata) == metadata

    assert gateway.publish_calls == []


def test_terminal_success_during_validation_short_circuits_all_external_calls() -> None:
    repository = repository_with_approval()
    pending = seed_pending(repository)
    key = (PROMOTER.actor_id, "PROMOTE_DRAFT", PROMOTER.idempotency_key)
    terminal = replace(
        pending,
        state=PromotionState.PUBLISHED,
        target_release_id=RELEASE_NEW,
        verify_status=VerifyStatus.PASSED,
        completed_at=NOW,
    )

    def terminalize_matching_request() -> None:
        repository.promotions[pending.id] = terminal
        repository.idempotency_records[key] = replace(
            repository.idempotency_records[key],
            state="COMPLETED",
            status_code=200,
            response_body={"promotionId": pending.id, "state": "PUBLISHED"},
            completed_at=NOW,
        )

    validator = FakeArtifactValidator(on_enter=terminalize_matching_request)
    gateway = FakePublicationGateway(validator)
    service, _, _ = service_for(repository, validator=validator, gateway=gateway)

    result = service.promote(actor=PROMOTER, command=CANARY_COMMAND)

    assert result == terminal
    assert gateway.current_head_calls == 0
    assert gateway.reconcile_calls == []
    assert gateway.verify_calls == []
    assert gateway.publish_calls == []


def test_fresh_head_conflict_never_claims_an_unrelated_exact_successor() -> None:
    repository = repository_with_approval()
    validator = FakeArtifactValidator()
    gateway = FakePublicationGateway(
        validator,
        reconciled=ReconciledRelease(release_id=RELEASE_NEW, is_current=True),
        publish_error=PublicationHeadConflict(
            expected_release_id=RELEASE_OLD,
            current_release_id=RELEASE_NEW,
        ),
    )
    service, _, _ = service_for(repository, validator=validator, gateway=gateway)

    with pytest.raises(AdminConflict) as raised:
        service.promote(actor=PROMOTER, command=CANARY_COMMAND)

    assert raised.value.code == "CONTENT_RELEASE_HEAD_CONFLICT"
    assert only_promotion(repository).state is PromotionState.CONFLICT
    assert gateway.reconcile_calls == []
    assert gateway.verify_calls == []
    assert repository.audit_count("PROMOTION_PUBLISHED") == 0


def test_bare_pending_publishes_and_conflicts_instead_of_claiming_exact_successor() -> None:
    repository = repository_with_approval()
    seed_pending(repository)
    validator = FakeArtifactValidator()
    gateway = FakePublicationGateway(
        validator,
        current_head=RELEASE_NEW,
        reconciled=ReconciledRelease(release_id=RELEASE_NEW, is_current=True),
        publish_error=PublicationHeadConflict(
            expected_release_id=RELEASE_OLD,
            current_release_id=RELEASE_NEW,
        ),
    )
    service, _, _ = service_for(repository, validator=validator, gateway=gateway)

    with pytest.raises(AdminConflict) as raised:
        service.promote(actor=PROMOTER, command=CANARY_COMMAND)

    assert raised.value.code == "CONTENT_RELEASE_HEAD_CONFLICT"
    assert gateway.publish_calls == [(Path("/tmp/task6/materialized/data"), RELEASE_OLD)]
    assert gateway.reconcile_calls == []
    assert repository.audit_count("PROMOTION_PUBLICATION_STARTED") == 1
    assert repository.audit_count("PROMOTION_PUBLISHED") == 0


def test_waiting_creator_cannot_make_bare_pending_look_like_started_recovery() -> None:
    repository = repository_with_approval()
    creator_waiting = Event()
    allow_creator = Event()
    calls_lock = Lock()
    session_calls = 0
    publication_session = repository.publication_session

    @contextmanager
    def pause_first_session(promotion_id: str) -> Iterator[object]:
        nonlocal session_calls
        with calls_lock:
            session_calls += 1
            is_creator = session_calls == 1
        if is_creator:
            creator_waiting.set()
            assert allow_creator.wait(timeout=5)
        with publication_session(promotion_id) as session:
            yield session

    repository.publication_session = pause_first_session  # type: ignore[method-assign]
    validator = FakeArtifactValidator()
    gateway = FakePublicationGateway(
        validator,
        current_head=RELEASE_NEW,
        reconciled=ReconciledRelease(release_id=RELEASE_NEW, is_current=True),
        publish_error=PublicationHeadConflict(
            expected_release_id=RELEASE_OLD,
            current_release_id=RELEASE_NEW,
        ),
    )
    primary = PromotionService(
        repository,
        validator,
        gateway,
        environment="canary",
        clock=lambda: NOW,
        id_factory=SequentialIds(),
    )
    secondary = PromotionService(
        repository,
        validator,
        gateway,
        environment="canary",
        clock=lambda: NOW,
        id_factory=SequentialIds(),
    )
    results: dict[str, PromotionRecord] = {}
    errors: dict[str, BaseException] = {}
    completed = {"primary": Event(), "secondary": Event()}
    primary_thread = threaded_promotion(
        name="primary",
        service=primary,
        results=results,
        errors=errors,
        completed=completed,
    )
    secondary_thread = threaded_promotion(
        name="secondary",
        service=secondary,
        results=results,
        errors=errors,
        completed=completed,
    )

    try:
        primary_thread.start()
        assert creator_waiting.wait(timeout=5)
        secondary_thread.start()
        assert completed["secondary"].wait(timeout=5)
        allow_creator.set()
    finally:
        allow_creator.set()
        primary_thread.join(timeout=5)
        secondary_thread.join(timeout=5)

    assert results == {}
    assert set(errors) == {"primary", "secondary"}
    assert all(isinstance(error, AdminConflict) for error in errors.values())
    assert gateway.publish_calls == [(Path("/tmp/task6/materialized/data"), RELEASE_OLD)]
    assert gateway.reconcile_calls == []
    assert repository.audit_count("PROMOTION_PUBLICATION_STARTED") == 1
    assert only_promotion(repository).state is PromotionState.CONFLICT


def test_commit_then_raise_stays_pending_and_reconciles_without_republish() -> None:
    repository = repository_with_approval()
    validator = FakeArtifactValidator()
    gateway = CommitThenRaisePublicationGateway(validator)
    service, _, _ = service_for(repository, validator=validator, gateway=gateway)

    with pytest.raises(AdminDependencyUnavailable):
        service.promote(actor=PROMOTER, command=CANARY_COMMAND)

    assert only_promotion(repository).state is PromotionState.PENDING
    key = (PROMOTER.actor_id, "PROMOTE_DRAFT", PROMOTER.idempotency_key)
    assert repository.idempotency_records[key].state == "IN_PROGRESS"
    assert repository.audit_count("PROMOTION_PUBLICATION_STARTED") == 1
    assert repository.audit_count("PROMOTION_FAILED") == 0

    result = service.promote(actor=PROMOTER, command=CANARY_COMMAND)

    assert result.state is PromotionState.PUBLISHED
    assert result.target_release_id == RELEASE_NEW
    assert gateway.publish_calls == [(Path("/tmp/task6/materialized/data"), RELEASE_OLD)]
    assert gateway.reconcile_calls == [(validator.loaded_tree, RELEASE_OLD)]
    assert repository.audit_count("PROMOTION_PUBLICATION_STARTED") == 1


def test_matching_publish_workers_serialize_to_one_external_publish() -> None:
    repository = repository_with_approval()
    gateway = BlockingSuccessGateway(repository)
    secondary_ready = Event()

    primary_validator = FakeArtifactValidator()
    secondary_validator = FakeArtifactValidator(on_enter=secondary_ready.set)
    primary = PromotionService(
        repository,
        primary_validator,
        gateway,
        environment="canary",
        clock=lambda: NOW,
        id_factory=SequentialIds(),
    )
    secondary = PromotionService(
        repository,
        secondary_validator,
        gateway,
        environment="canary",
        clock=lambda: NOW,
        id_factory=SequentialIds(),
    )
    results: dict[str, PromotionRecord] = {}
    errors: dict[str, BaseException] = {}
    completed = {"primary": Event(), "secondary": Event()}
    primary_thread = threaded_promotion(
        name="primary",
        service=primary,
        results=results,
        errors=errors,
        completed=completed,
    )
    secondary_thread = threaded_promotion(
        name="secondary",
        service=secondary,
        results=results,
        errors=errors,
        completed=completed,
    )

    try:
        primary_thread.start()
        assert gateway.publish_entered.wait(timeout=5)
        secondary_thread.start()
        assert not secondary_ready.wait(timeout=0.1)
        assert not gateway.second_publish_entered.wait(timeout=0.1)
        assert not completed["secondary"].is_set()
        gateway.allow_publish.set()
    finally:
        gateway.allow_publish.set()
        primary_thread.join(timeout=5)
        secondary_thread.join(timeout=5)

    assert not primary_thread.is_alive()
    assert not secondary_thread.is_alive()
    assert errors == {}
    assert set(results) == {"primary", "secondary"}
    assert all(result.state is PromotionState.PUBLISHED for result in results.values())
    assert all(result.target_release_id == RELEASE_NEW for result in results.values())
    stored = only_promotion(repository)
    assert stored.state is PromotionState.PUBLISHED
    assert stored.target_release_id == RELEASE_NEW
    assert stored.error_code is None
    assert gateway.publish_calls == 1
    assert repository.transaction_depth == 0


def test_fake_publication_session_reuses_short_transactions_and_releases_after_exception() -> None:
    repository = FakeAdminRepository()

    with pytest.raises(RuntimeError, match="boom"):
        with repository.publication_session("promotion-a") as publication:
            with publication.begin():
                assert repository.transaction_depth == 1
            assert repository.transaction_depth == 0
            raise RuntimeError("boom")

    acquired = Event()

    def acquire_again() -> None:
        with repository.publication_session("promotion-a"):
            acquired.set()

    worker = Thread(target=acquire_again)
    worker.start()
    worker.join(timeout=5)

    assert not worker.is_alive()
    assert acquired.is_set()


def test_recovering_caller_waits_for_fenced_primary_before_terminal_replay() -> None:
    repository = repository_with_approval()
    gateway = BlockingSuccessGateway(repository)
    session_attempted = Event()
    secondary_ready = Event()

    publication_session = repository.publication_session

    @contextmanager
    def signaling_publication_session(promotion_id: str) -> Iterator[object]:
        session_attempted.set()
        with publication_session(promotion_id) as session:
            yield session

    repository.publication_session = signaling_publication_session  # type: ignore[method-assign]

    primary_validator = FakeArtifactValidator()
    secondary_validator = FakeArtifactValidator(on_enter=secondary_ready.set)
    primary = PromotionService(
        repository,
        primary_validator,
        gateway,
        environment="canary",
        clock=lambda: NOW,
        id_factory=SequentialIds(),
    )
    secondary = PromotionService(
        repository,
        secondary_validator,
        gateway,
        environment="canary",
        clock=lambda: NOW,
        id_factory=SequentialIds(),
    )
    results: dict[str, PromotionRecord] = {}
    errors: dict[str, BaseException] = {}
    completed = {"primary": Event(), "secondary": Event()}
    primary_thread = threaded_promotion(
        name="primary",
        service=primary,
        results=results,
        errors=errors,
        completed=completed,
    )
    secondary_thread = threaded_promotion(
        name="secondary",
        service=secondary,
        results=results,
        errors=errors,
        completed=completed,
    )

    try:
        primary_thread.start()
        assert gateway.publish_entered.wait(timeout=5)
        session_attempted.clear()
        secondary_thread.start()
        assert session_attempted.wait(timeout=5)
        assert not secondary_ready.wait(timeout=0.1)
        revoke(repository, PROMOTER.actor_id, AdminRole.PROMOTER)
        assert not completed["secondary"].wait(timeout=0.1)
        assert only_promotion(repository).state is PromotionState.PENDING
        gateway.allow_publish.set()
    finally:
        gateway.allow_publish.set()
        primary_thread.join(timeout=5)
        secondary_thread.join(timeout=5)

    assert not primary_thread.is_alive()
    assert not secondary_thread.is_alive()
    assert errors == {}
    assert results["primary"].state is PromotionState.PUBLISHED
    assert results["primary"].target_release_id == RELEASE_NEW
    assert results["secondary"] == results["primary"]
    assert secondary_validator.calls == []
    assert gateway.publish_calls == 1
    stored = only_promotion(repository)
    assert stored.state is PromotionState.PUBLISHED
    assert stored.target_release_id == RELEASE_NEW
    assert stored.error_code is None
    assert repository.transaction_depth == 0


def test_terminal_replay_returns_the_persisted_result_without_external_calls() -> None:
    repository = repository_with_approval()
    first_service, _, first_gateway = service_for(repository)
    first = first_service.promote(actor=PROMOTER, command=CANARY_COMMAND)
    validator = FakeArtifactValidator()
    replay_gateway = FakePublicationGateway(validator, release_id=RELEASE_OTHER)
    replay_service, _, _ = service_for(
        repository,
        validator=validator,
        gateway=replay_gateway,
    )

    replay = replay_service.promote(actor=PROMOTER, command=CANARY_COMMAND)

    assert replay == first
    key = (PROMOTER.actor_id, "PROMOTE_DRAFT", PROMOTER.idempotency_key)
    completed = repository.idempotency_records[key]
    assert completed.status_code == 200
    assert completed.response_body is not None
    assert completed.response_body["promotionId"] == first.id
    assert completed.response_body["state"] == PromotionState.PUBLISHED.value
    assert first_gateway.publish_calls != []
    assert replay_gateway.publish_calls == []
    assert validator.calls == []
    assert repository.audit_count("PROMOTION_INTENT") == 1
    assert repository.audit_count("PROMOTION_PUBLISHED") == 1


def test_draft_validation_and_promotion_share_one_process_materialization_slot(
    lightweight_artifact_validation: None,
) -> None:
    del lightweight_artifact_validation
    repository = repository_with_approval()
    publication_entered = Event()
    publication_session = repository.publication_session

    @contextmanager
    def signaling_publication_session(promotion_id: str) -> Iterator[object]:
        publication_entered.set()
        with publication_session(promotion_id) as session:
            yield session

    repository.publication_session = signaling_publication_session  # type: ignore[method-assign]
    validation_inside = Event()
    release_validation = Event()
    store = TrackingMaterializationStore(
        first_entered=validation_inside,
        release_first=release_validation,
    )
    validator = CharacterPackArtifactValidator(
        store,
        source_factory=lambda _path: object(),  # type: ignore[return-value]
    )
    promotion_service = PromotionService(
        repository,
        validator,
        SimplePublicationGateway(),
        environment="canary",
        clock=lambda: NOW,
        id_factory=SequentialIds(),
    )
    draft = DraftRecord(
        id="draft-validation",
        state=DraftState.DRAFT,
        draft_version=1,
        artifact_uri="artifact://draft-validation.tar",
        artifact_sha256=ARTIFACT_DIGEST,
        quest_revision="fixture-approved-quest-r1",
        created_by="author-a",
        created_at=NOW,
        updated_at=NOW,
    )
    repository.drafts[draft.id] = draft
    draft_service = DraftService(
        repository,
        artifact_validator=validator,
        clock=lambda: NOW,
        id_factory=SequentialIds(),
    )
    validation_errors: list[BaseException] = []
    validation_results: list[object] = []

    def validate_draft() -> None:
        try:
            validation_results.append(
                draft_service.validate(
                    actor=ActorContext(
                        actor_id="author-a",
                        roles=frozenset({AdminRole.AUTHOR}),
                        request_id="request-validation",
                        idempotency_key="validation-key",
                    ),
                    command=ValidateDraft(
                        draft_id=draft.id,
                        expected_draft_version=draft.draft_version,
                    ),
                )
            )
        except BaseException as error:
            validation_errors.append(error)

    draft_thread = Thread(target=validate_draft)
    results: dict[str, PromotionRecord] = {}
    promotion_errors: dict[str, BaseException] = {}
    completed = {"promotion": Event()}
    promotion_thread = threaded_promotion(
        name="promotion",
        service=promotion_service,
        results=results,
        errors=promotion_errors,
        completed=completed,
    )
    try:
        draft_thread.start()
        assert validation_inside.wait(timeout=5)
        promotion_thread.start()
        assert publication_entered.wait(timeout=5)
        assert not completed["promotion"].wait(timeout=0.1)
        assert store.active == 1
        assert store.max_active == 1
    finally:
        release_validation.set()
        draft_thread.join(timeout=5)
        promotion_thread.join(timeout=5)

    assert not draft_thread.is_alive()
    assert not promotion_thread.is_alive()
    assert validation_errors == []
    assert len(validation_results) == 1
    assert repository.drafts[draft.id].state is DraftState.VALIDATED
    assert promotion_errors == {}
    assert results["promotion"].state is PromotionState.PUBLISHED
    assert store.calls == 2
    assert store.active == 0
    assert store.max_active == 1


def test_completed_promotion_replay_does_not_acquire_materialization_gate(
    lightweight_artifact_validation: None,
) -> None:
    del lightweight_artifact_validation
    repository = repository_with_approval()
    gate = CountingBoundedSemaphore()
    store = TrackingMaterializationStore()
    validator = CharacterPackArtifactValidator(
        store,
        source_factory=lambda _path: object(),  # type: ignore[return-value]
        materialization_gate=gate,
    )
    gateway = SimplePublicationGateway()
    service = PromotionService(
        repository,
        validator,
        gateway,
        environment="canary",
        clock=lambda: NOW,
        id_factory=SequentialIds(),
    )

    first = service.promote(actor=PROMOTER, command=CANARY_COMMAND)
    replay = service.promote(actor=PROMOTER, command=CANARY_COMMAND)

    assert replay == first
    assert gate.acquire_count == 1
    assert store.calls == 1
    assert gateway.publish_calls == 1


@pytest.mark.parametrize(
    ("revoked_actor_id", "revoked_role"),
    (
        (PRODUCTION_PUBLISHER.actor_id, AdminRole.PRODUCTION_PUBLISHER),
        (REVIEWER_ID, AdminRole.REVIEWER),
    ),
)
def test_completed_success_replays_after_mutable_promotion_role_revocation(
    revoked_actor_id: str,
    revoked_role: AdminRole,
) -> None:
    repository = repository_with_approval(
        actor=PRODUCTION_PUBLISHER,
        actor_role=AdminRole.PRODUCTION_PUBLISHER,
    )
    first_service, _, _ = service_for(repository, environment="production")
    first = first_service.promote(actor=PRODUCTION_PUBLISHER, command=PRODUCTION_COMMAND)
    revoke(repository, revoked_actor_id, revoked_role)
    replay_validator = FakeArtifactValidator()
    replay_gateway = FakePublicationGateway(replay_validator, release_id=RELEASE_OTHER)
    replay_service, _, _ = service_for(
        repository,
        environment="production",
        validator=replay_validator,
        gateway=replay_gateway,
    )

    replay = replay_service.promote(actor=PRODUCTION_PUBLISHER, command=PRODUCTION_COMMAND)

    assert replay == first
    assert replay_validator.calls == []
    assert replay_gateway.current_head_calls == 0
    assert replay_gateway.reconcile_calls == []
    assert replay_gateway.publish_calls == []
    assert replay_gateway.verify_calls == []


def test_inactive_principal_cannot_probe_a_completed_promotion_replay() -> None:
    repository = repository_with_approval()
    first_service, _, _ = service_for(repository)
    first_service.promote(actor=PROMOTER, command=CANARY_COMMAND)
    repository.principals[PROMOTER.actor_id] = replace(
        repository.principals[PROMOTER.actor_id],
        status=PrincipalStatus.INACTIVE,
    )
    replay_validator = FakeArtifactValidator()
    replay_gateway = FakePublicationGateway(replay_validator, release_id=RELEASE_OTHER)
    replay_service, _, _ = service_for(
        repository,
        validator=replay_validator,
        gateway=replay_gateway,
    )

    with pytest.raises(AdminAuthenticationFailed) as raised:
        replay_service.promote(actor=PROMOTER, command=CANARY_COMMAND)

    assert raised.value.code == "ADMIN_AUTHENTICATION_FAILED"
    assert replay_validator.calls == []
    assert replay_gateway.publish_calls == []


@pytest.mark.parametrize(
    ("revoked_actor_id", "revoked_role"),
    (
        (PRODUCTION_PUBLISHER.actor_id, AdminRole.PRODUCTION_PUBLISHER),
        (REVIEWER_ID, AdminRole.REVIEWER),
    ),
)
def test_completed_error_replays_after_mutable_promotion_role_revocation(
    revoked_actor_id: str,
    revoked_role: AdminRole,
) -> None:
    repository = repository_with_approval(
        actor=PRODUCTION_PUBLISHER,
        actor_role=AdminRole.PRODUCTION_PUBLISHER,
    )
    first_validator = FakeArtifactValidator()
    first_gateway = FakePublicationGateway(
        first_validator,
        publish_error=PublicationHeadConflict(
            expected_release_id=RELEASE_OLD,
            current_release_id=RELEASE_OTHER,
        ),
    )
    first_service, _, _ = service_for(
        repository,
        environment="production",
        validator=first_validator,
        gateway=first_gateway,
    )
    with pytest.raises(AdminConflict) as first_error:
        first_service.promote(actor=PRODUCTION_PUBLISHER, command=PRODUCTION_COMMAND)
    revoke(repository, revoked_actor_id, revoked_role)
    replay_validator = FakeArtifactValidator()
    replay_gateway = FakePublicationGateway(replay_validator, release_id=RELEASE_NEW)
    replay_service, _, _ = service_for(
        repository,
        environment="production",
        validator=replay_validator,
        gateway=replay_gateway,
    )

    with pytest.raises(AdminConflict) as replay_error:
        replay_service.promote(actor=PRODUCTION_PUBLISHER, command=PRODUCTION_COMMAND)

    assert replay_error.value.code == first_error.value.code == "CONTENT_RELEASE_HEAD_CONFLICT"
    assert dict(replay_error.value.metadata) == dict(first_error.value.metadata)
    assert replay_validator.calls == []
    assert replay_gateway.current_head_calls == 0
    assert replay_gateway.reconcile_calls == []
    assert replay_gateway.publish_calls == []
    assert replay_gateway.verify_calls == []


def test_same_idempotency_key_with_a_different_payload_conflicts() -> None:
    repository = repository_with_approval()
    service, validator, gateway = service_for(repository)
    service.promote(actor=PROMOTER, command=CANARY_COMMAND)

    with pytest.raises(AdminConflict) as raised:
        service.promote(
            actor=PROMOTER,
            command=replace(CANARY_COMMAND, expected_release_id=RELEASE_OTHER),
        )

    assert raised.value.code == "IDEMPOTENCY_KEY_REUSED"
    assert len(gateway.publish_calls) == 1
    assert len(validator.calls) == 1
