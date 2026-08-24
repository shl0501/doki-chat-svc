from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager
from dataclasses import FrozenInstanceError
from datetime import UTC, datetime, timedelta
from threading import Event, Lock
from typing import Any

import pytest

from relationship_quest_chat.application.admin.drafts import (
    CreateDraft,
    DraftMutationResult,
    DraftService,
    SubmitDraft,
    UpdateDraft,
)
from relationship_quest_chat.application.admin.errors import (
    AdminConflict,
    AdminForbidden,
    AdminInputInvalid,
    AdminNotFound,
)
from relationship_quest_chat.application.admin.idempotency import request_fingerprint
from relationship_quest_chat.application.admin.queries import (
    AdminPage,
    AdminQueryService,
    DraftSummary,
)
from relationship_quest_chat.application.admin.rbac import (
    ChangePrincipalStatus,
    ChangeRole,
    PrincipalStatusResult,
    RbacService,
    RoleChangeResult,
)
from relationship_quest_chat.application.admin.reviews import ReviewDraft, ReviewService
from relationship_quest_chat.domain.admin_control_plane import (
    ActorContext,
    AdminRole,
    AuditEvent,
    AuditFilters,
    DraftRecord,
    DraftState,
    Principal,
    PrincipalStatus,
    PromotionRecord,
    PromotionState,
    ReviewDecision,
    VerifyStatus,
)
from relationship_quest_chat.ports.admin_control_plane import AdminTransaction
from tests.support.admin_fakes import FakeAdminRepository

NOW = datetime(2026, 8, 24, 9, 30, tzinfo=UTC)
LATER = NOW + timedelta(minutes=5)
ARTIFACT_A = "a" * 64
ARTIFACT_B = "b" * 64
CLOSURE_A = "c" * 64
RELEASE_A = f"release-{'a' * 32}"


class SequenceIds:
    def __init__(self) -> None:
        self.counts: dict[str, int] = {}

    def __call__(self, prefix: str) -> str:
        number = self.counts.get(prefix, 0) + 1
        self.counts[prefix] = number
        return f"{prefix}_{number}"


class TransactionEntryGate:
    """Requires both workers to reach repository.begin() before either may continue."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._both_arrived = Event()
        self._release = Event()
        self._arrivals = 0

    def arrive(self) -> None:
        with self._lock:
            self._arrivals += 1
            if self._arrivals == 2:
                self._both_arrived.set()
        if not self._release.wait(timeout=2):
            raise AssertionError("transaction entry gate was not released")

    def wait_for_arrivals(self) -> int:
        self._both_arrived.wait(timeout=2)
        with self._lock:
            return self._arrivals

    def release(self) -> None:
        self._release.set()


class GatedAdminRepository:
    def __init__(
        self,
        repository: FakeAdminRepository,
        gate: TransactionEntryGate,
    ) -> None:
        self._repository = repository
        self._gate = gate

    def begin(self) -> AbstractContextManager[AdminTransaction]:
        self._gate.arrive()
        return self._repository.begin()


def concurrent_results(
    gate: TransactionEntryGate,
    *calls: Any,
) -> tuple[object, ...]:
    def capture(call: Any) -> object:
        try:
            return call()
        except Exception as error:
            return error

    with ThreadPoolExecutor(max_workers=len(calls)) as pool:
        futures = [pool.submit(capture, call) for call in calls]
        try:
            assert gate.wait_for_arrivals() == len(calls)
        finally:
            gate.release()
        return tuple(future.result(timeout=2) for future in futures)


def actor(
    actor_id: str,
    *roles: AdminRole,
    key: str | None = "request-key",
) -> ActorContext:
    return ActorContext(
        actor_id=actor_id,
        roles=frozenset(roles),
        request_id=f"request-{actor_id}",
        idempotency_key=key,
    )


AUTHOR = actor("author-a", AdminRole.AUTHOR)
REVIEWER = actor("reviewer-a", AdminRole.REVIEWER)
OWNER = actor("owner-a", AdminRole.OWNER)
ACTIVE_READER = actor("reader-a")


def create_command(*, notes: str | None = "first release") -> CreateDraft:
    return CreateDraft(
        artifact_uri="artifact://pack-a.tar",
        artifact_sha256=ARTIFACT_A,
        quest_revision="character-a-quest-r1",
        release_notes=notes,
    )


def draft_service(repository: FakeAdminRepository, *, now: datetime = NOW) -> DraftService:
    return DraftService(repository, clock=lambda: now, id_factory=SequenceIds())


def review_service(repository: FakeAdminRepository, *, now: datetime = LATER) -> ReviewService:
    return ReviewService(repository, clock=lambda: now, id_factory=SequenceIds())


def rbac_service(repository: FakeAdminRepository, *, now: datetime = NOW) -> RbacService:
    return RbacService(repository, clock=lambda: now, id_factory=SequenceIds())


def seeded_draft(
    repository: FakeAdminRepository,
    *,
    draft_id: str = "draft_seed",
    state: DraftState = DraftState.VALIDATED,
    version: int = 2,
    created_at: datetime = NOW,
) -> DraftRecord:
    validated = state is not DraftState.DRAFT
    submitted = state in {DraftState.SUBMITTED, DraftState.APPROVED, DraftState.REJECTED}
    draft = DraftRecord(
        id=draft_id,
        state=state,
        draft_version=version,
        artifact_uri="artifact://pack-a.tar",
        artifact_sha256=ARTIFACT_A,
        quest_revision="character-a-quest-r1",
        created_by="author-a",
        created_at=created_at,
        updated_at=created_at,
        closure_digest=CLOSURE_A if validated else None,
        closure_report=None,
        release_notes="seeded",
        submitted_by="author-a" if submitted else None,
        validated_at=created_at if validated else None,
        submitted_at=created_at if submitted else None,
    )
    repository.drafts[draft.id] = draft
    return draft


def seed_principal(
    repository: FakeAdminRepository,
    actor_id: str,
    *roles: AdminRole,
    status: PrincipalStatus = PrincipalStatus.ACTIVE,
    created_at: datetime = NOW,
) -> Principal:
    principal = Principal(
        actor_id=actor_id,
        status=status,
        created_at=created_at,
        updated_at=created_at,
    )
    repository.seed_principal(principal, roles=frozenset(roles))
    return principal


def test_command_and_result_records_are_frozen_and_slotted() -> None:
    command = create_command()
    assert tuple(command.__slots__) == (
        "artifact_uri",
        "artifact_sha256",
        "quest_revision",
        "release_notes",
    )
    with pytest.raises(FrozenInstanceError):
        command.quest_revision = "mutated"  # type: ignore[misc]


def test_request_fingerprint_is_canonical_and_scoped() -> None:
    left = request_fingerprint(
        "CREATE_DRAFT",
        "author-a",
        "drafts",
        {"questRevision": "quest-r1", "draftVersion": 1},
    )
    reordered = request_fingerprint(
        "CREATE_DRAFT",
        "author-a",
        "drafts",
        {"draftVersion": 1, "questRevision": "quest-r1"},
    )
    changed_actor = request_fingerprint(
        "CREATE_DRAFT",
        "author-b",
        "drafts",
        {"draftVersion": 1, "questRevision": "quest-r1"},
    )

    assert left == "c94b38f7464e769cbde332efaa6ae937a9c4368b0a39090681c51485637c7ab6"
    assert reordered == left
    assert changed_actor != left


def test_create_draft_is_atomic_idempotent_and_audited() -> None:
    repository = FakeAdminRepository()
    service = draft_service(repository)

    result = service.create(actor=AUTHOR, command=create_command())

    assert result == DraftMutationResult(
        draft_id="draft_1",
        draft_version=1,
        state=DraftState.DRAFT,
        artifact_sha256=ARTIFACT_A,
        closure_digest=None,
    )
    assert repository.drafts["draft_1"].release_notes == "first release"
    assert repository.audit_count("DRAFT_CREATED") == 1
    assert dict(repository.audit_events[0].metadata) == {
        "draftId": "draft_1",
        "draftVersion": 1,
        "artifactSha256": ARTIFACT_A,
        "closureDigest": None,
    }
    assert repository.begin_count == 1
    stored = next(iter(repository.idempotency_records.values()))
    assert stored.state == "COMPLETED"
    assert stored.response_body is not None
    assert dict(stored.response_body) == {
        "draftId": "draft_1",
        "draftVersion": 1,
        "state": "DRAFT",
        "artifactSha256": ARTIFACT_A,
        "closureDigest": None,
    }


def test_idempotency_key_replay_returns_original_snapshot_without_new_writes() -> None:
    repository = FakeAdminRepository()
    service = draft_service(repository)

    first = service.create(actor=AUTHOR, command=create_command())
    second = service.create(actor=AUTHOR, command=create_command())

    assert second == first
    assert repository.audit_count("DRAFT_CREATED") == 1
    assert len(repository.drafts) == 1
    assert repository.begin_count == 2


def test_idempotency_key_reuse_with_different_request_is_rejected() -> None:
    repository = FakeAdminRepository()
    service = draft_service(repository)
    service.create(actor=AUTHOR, command=create_command())

    with pytest.raises(AdminConflict) as raised:
        service.create(actor=AUTHOR, command=create_command(notes="changed"))

    assert raised.value.code == "IDEMPOTENCY_KEY_REUSED"
    assert repository.audit_count("DRAFT_CREATED") == 1
    assert len(repository.drafts) == 1


def test_concurrent_same_scope_idempotency_claims_select_one_request_hash() -> None:
    repository = FakeAdminRepository()
    gate = TransactionEntryGate()
    service = DraftService(
        GatedAdminRepository(repository, gate),
        clock=lambda: NOW,
        id_factory=SequenceIds(),
    )

    results = concurrent_results(
        gate,
        lambda: service.create(actor=AUTHOR, command=create_command(notes="left")),
        lambda: service.create(actor=AUTHOR, command=create_command(notes="right")),
    )

    successes = [result for result in results if isinstance(result, DraftMutationResult)]
    conflicts = [result for result in results if isinstance(result, AdminConflict)]
    assert len(successes) == 1
    assert [conflict.code for conflict in conflicts] == ["IDEMPOTENCY_KEY_REUSED"]
    assert len(repository.drafts) == 1
    assert repository.audit_count("DRAFT_CREATED") == 1
    assert len(repository.idempotency_records) == 1


def test_concurrent_same_request_replays_one_committed_mutation() -> None:
    repository = FakeAdminRepository()
    gate = TransactionEntryGate()
    service = DraftService(
        GatedAdminRepository(repository, gate),
        clock=lambda: NOW,
        id_factory=SequenceIds(),
    )
    command = create_command(notes="same request")

    results = concurrent_results(
        gate,
        lambda: service.create(actor=AUTHOR, command=command),
        lambda: service.create(actor=AUTHOR, command=command),
    )

    assert all(isinstance(result, DraftMutationResult) for result in results)
    assert results[0] == results[1]
    assert len(repository.drafts) == 1
    assert repository.audit_count("DRAFT_CREATED") == 1
    assert len(repository.idempotency_records) == 1


def test_in_progress_idempotency_record_fails_closed() -> None:
    repository = FakeAdminRepository()
    service = draft_service(repository)
    repository.fail_on = "append_audit"
    with pytest.raises(RuntimeError):
        service.create(actor=AUTHOR, command=create_command())
    assert repository.idempotency_records == {}

    repository.fail_on = None
    service.create(actor=AUTHOR, command=create_command())
    record = next(iter(repository.idempotency_records.values()))
    repository.idempotency_records[next(iter(repository.idempotency_records))] = record.__class__(
        id=record.id,
        actor_id=record.actor_id,
        operation=record.operation,
        idempotency_key=record.idempotency_key,
        request_hash=record.request_hash,
        state="IN_PROGRESS",
        created_at=record.created_at,
    )

    with pytest.raises(AdminConflict) as raised:
        service.create(actor=AUTHOR, command=create_command())
    assert raised.value.code == "IDEMPOTENCY_IN_PROGRESS"


def test_missing_idempotency_key_and_missing_author_role_are_rejected_without_transaction() -> None:
    repository = FakeAdminRepository()
    service = draft_service(repository)

    with pytest.raises(AdminInputInvalid):
        service.create(
            actor=actor("author-a", AdminRole.AUTHOR, key=None),
            command=create_command(),
        )
    with pytest.raises(AdminForbidden):
        service.create(actor=actor("owner-a", AdminRole.OWNER), command=create_command())

    assert repository.begin_count == 0


def test_whitespace_only_idempotency_key_is_rejected_before_transaction() -> None:
    repository = FakeAdminRepository()

    with pytest.raises(AdminInputInvalid):
        draft_service(repository).create(
            actor=actor("author-a", AdminRole.AUTHOR, key="   "),
            command=create_command(),
        )

    assert repository.begin_count == 0


def test_artifact_edit_increments_version_and_invalidates_validation() -> None:
    repository = FakeAdminRepository()
    draft = seeded_draft(repository)
    service = draft_service(repository, now=LATER)

    result = service.update(
        actor=AUTHOR,
        command=UpdateDraft(
            draft_id=draft.id,
            expected_draft_version=2,
            artifact_uri="artifact://pack-b.tar",
            artifact_sha256=ARTIFACT_B,
            quest_revision="character-b-quest-r1",
            release_notes="replacement",
        ),
    )

    stored = repository.drafts[draft.id]
    assert result.draft_version == 3
    assert result.state is DraftState.DRAFT
    assert result.closure_digest is None
    assert stored.artifact_uri == "artifact://pack-b.tar"
    assert stored.closure_report is None
    assert stored.validated_at is None
    assert stored.submitted_at is None
    assert stored.submitted_by is None
    assert stored.updated_at == LATER
    assert repository.audit_count("DRAFT_UPDATED") == 1
    assert repository.begin_count == 1


def test_stale_update_conflicts_before_draft_audit_or_cas_write() -> None:
    repository = FakeAdminRepository()
    original = seeded_draft(repository)
    service = draft_service(repository)

    with pytest.raises(AdminConflict) as raised:
        service.update(
            actor=AUTHOR,
            command=UpdateDraft(
                draft_id=original.id,
                expected_draft_version=1,
                artifact_uri="artifact://pack-b.tar",
                artifact_sha256=ARTIFACT_B,
                quest_revision="character-b-quest-r1",
            ),
        )

    assert raised.value.code == "DRAFT_VERSION_CONFLICT"
    assert dict(raised.value.metadata) == {
        "expectedDraftVersion": 1,
        "currentDraftVersion": 2,
    }
    assert repository.drafts[original.id] == original
    assert repository.audit_events == []
    assert repository.idempotency_records == {}


def test_concurrent_updates_with_same_expected_version_allow_one_cas_winner() -> None:
    repository = FakeAdminRepository()
    original = seeded_draft(repository)
    gate = TransactionEntryGate()
    service = DraftService(
        GatedAdminRepository(repository, gate),
        clock=lambda: LATER,
        id_factory=SequenceIds(),
    )
    left = UpdateDraft(
        draft_id=original.id,
        expected_draft_version=2,
        artifact_uri="artifact://pack-left.tar",
        artifact_sha256=ARTIFACT_A,
        quest_revision="character-left-quest-r1",
    )
    right = UpdateDraft(
        draft_id=original.id,
        expected_draft_version=2,
        artifact_uri="artifact://pack-right.tar",
        artifact_sha256=ARTIFACT_B,
        quest_revision="character-right-quest-r1",
    )

    results = concurrent_results(
        gate,
        lambda: service.update(
            actor=actor("author-a", AdminRole.AUTHOR, key="update-left"),
            command=left,
        ),
        lambda: service.update(
            actor=actor("author-a", AdminRole.AUTHOR, key="update-right"),
            command=right,
        ),
    )

    successes = [result for result in results if isinstance(result, DraftMutationResult)]
    conflicts = [result for result in results if isinstance(result, AdminConflict)]
    assert len(successes) == 1
    assert [conflict.code for conflict in conflicts] == ["DRAFT_VERSION_CONFLICT"]
    assert repository.drafts[original.id].draft_version == 3
    assert repository.audit_count("DRAFT_UPDATED") == 1


def test_update_at_maximum_draft_version_returns_bounded_conflict() -> None:
    repository = FakeAdminRepository()
    original = seeded_draft(repository, version=2_147_483_647)

    with pytest.raises(AdminConflict) as raised:
        draft_service(repository).update(
            actor=AUTHOR,
            command=UpdateDraft(
                draft_id=original.id,
                expected_draft_version=2_147_483_647,
                artifact_uri="artifact://pack-b.tar",
                artifact_sha256=ARTIFACT_B,
                quest_revision="character-b-quest-r1",
            ),
        )

    assert raised.value.code == "DRAFT_VERSION_EXHAUSTED"
    assert dict(raised.value.metadata) == {}
    assert repository.drafts[original.id] == original
    assert repository.audit_events == []
    assert repository.idempotency_records == {}


def test_update_unknown_draft_is_not_found_and_leaves_no_idempotency_claim() -> None:
    repository = FakeAdminRepository()

    with pytest.raises(AdminNotFound) as raised:
        draft_service(repository).update(
            actor=AUTHOR,
            command=UpdateDraft(
                draft_id="draft_missing",
                expected_draft_version=1,
                artifact_uri="artifact://pack-b.tar",
                artifact_sha256=ARTIFACT_B,
                quest_revision="character-b-quest-r1",
            ),
        )

    assert raised.value.code == "DRAFT_NOT_FOUND"
    assert repository.idempotency_records == {}


def test_submit_requires_current_validated_version_and_pins_submitter() -> None:
    repository = FakeAdminRepository()
    draft = seeded_draft(repository)

    result = draft_service(repository, now=LATER).submit(
        actor=AUTHOR,
        command=SubmitDraft(draft_id=draft.id, draft_version=2),
    )

    stored = repository.drafts[draft.id]
    assert result.state is DraftState.SUBMITTED
    assert result.audit_id == "audit_1"
    assert stored.draft_version == 2
    assert stored.submitted_by == AUTHOR.actor_id
    assert stored.submitted_at == LATER
    assert repository.audit_count("DRAFT_SUBMITTED") == 1


@pytest.mark.parametrize("state", [DraftState.DRAFT, DraftState.SUBMITTED, DraftState.REJECTED])
def test_submit_rejects_illegal_states_without_writes(state: DraftState) -> None:
    repository = FakeAdminRepository()
    original = seeded_draft(repository, state=state)

    with pytest.raises(AdminConflict) as raised:
        draft_service(repository).submit(
            actor=AUTHOR,
            command=SubmitDraft(draft_id=original.id, draft_version=original.draft_version),
        )

    assert raised.value.code == "DRAFT_STATE_CONFLICT"
    assert repository.drafts[original.id] == original
    assert repository.idempotency_records == {}


def test_submit_replay_returns_original_audit_id() -> None:
    repository = FakeAdminRepository()
    draft = seeded_draft(repository)
    service = draft_service(repository)
    command = SubmitDraft(draft_id=draft.id, draft_version=draft.draft_version)

    first = service.submit(actor=AUTHOR, command=command)
    second = service.submit(actor=AUTHOR, command=command)

    assert second == first
    assert repository.audit_count("DRAFT_SUBMITTED") == 1


@pytest.mark.parametrize(
    ("decision", "expected_state", "expected_action"),
    (
        (ReviewDecision.APPROVED, DraftState.APPROVED, "DRAFT_APPROVED"),
        (ReviewDecision.REJECTED, DraftState.REJECTED, "DRAFT_REJECTED"),
    ),
)
def test_review_is_append_only_and_pins_exact_submitted_fingerprint(
    decision: ReviewDecision,
    expected_state: DraftState,
    expected_action: str,
) -> None:
    repository = FakeAdminRepository()
    draft = seeded_draft(repository, state=DraftState.SUBMITTED)

    result = review_service(repository).review(
        actor=REVIEWER,
        command=ReviewDraft(
            draft_id=draft.id,
            draft_version=draft.draft_version,
            decision=decision,
            reason="reviewed against the submitted closure",
        ),
    )

    review = repository.reviews[(draft.id, draft.draft_version)]
    assert result.state is expected_state
    assert result.review_id == "review_1"
    assert result.audit_id == "audit_1"
    assert review.decision is decision
    assert review.actor_id == REVIEWER.actor_id
    assert review.artifact_sha256 == draft.artifact_sha256
    assert review.closure_digest == draft.closure_digest
    assert review.reason == "reviewed against the submitted closure"
    assert repository.audit_count(expected_action) == 1
    assert repository.begin_count == 1


def test_second_terminal_review_for_version_is_rejected_without_writes() -> None:
    repository = FakeAdminRepository()
    draft = seeded_draft(repository, state=DraftState.SUBMITTED)
    service = review_service(repository)
    first = ReviewDraft(
        draft_id=draft.id,
        draft_version=draft.draft_version,
        decision=ReviewDecision.APPROVED,
        reason="approved",
    )
    service.review(actor=REVIEWER, command=first)

    edited = repository.drafts[draft.id]
    repository.drafts[draft.id] = DraftRecord(
        **{
            field: getattr(edited, field)
            for field in edited.__dataclass_fields__
            if field != "state"
        },
        state=DraftState.SUBMITTED,
    )
    before_reviews = dict(repository.reviews)
    before_audits = list(repository.audit_events)

    with pytest.raises(AdminConflict) as raised:
        service.review(
            actor=actor("reviewer-a", AdminRole.REVIEWER, key="second-key"),
            command=ReviewDraft(
                draft_id=draft.id,
                draft_version=draft.draft_version,
                decision=ReviewDecision.REJECTED,
                reason="attempted replacement",
            ),
        )

    assert raised.value.code == "DRAFT_REVIEW_CONFLICT"
    assert repository.reviews == before_reviews
    assert repository.audit_events == before_audits


def test_concurrent_terminal_reviews_allow_one_append_only_winner() -> None:
    repository = FakeAdminRepository()
    draft = seeded_draft(repository, state=DraftState.SUBMITTED)
    gate = TransactionEntryGate()
    service = ReviewService(
        GatedAdminRepository(repository, gate),
        clock=lambda: LATER,
        id_factory=SequenceIds(),
    )
    approved = ReviewDraft(
        draft_id=draft.id,
        draft_version=draft.draft_version,
        decision=ReviewDecision.APPROVED,
        reason="approved",
    )
    rejected = ReviewDraft(
        draft_id=draft.id,
        draft_version=draft.draft_version,
        decision=ReviewDecision.REJECTED,
        reason="rejected",
    )

    results = concurrent_results(
        gate,
        lambda: service.review(
            actor=actor("reviewer-a", AdminRole.REVIEWER, key="review-left"),
            command=approved,
        ),
        lambda: service.review(
            actor=actor("reviewer-b", AdminRole.REVIEWER, key="review-right"),
            command=rejected,
        ),
    )

    successes = [result for result in results if isinstance(result, DraftMutationResult)]
    conflicts = [result for result in results if isinstance(result, AdminConflict)]
    assert len(successes) == 1
    assert [conflict.code for conflict in conflicts] == ["DRAFT_STATE_CONFLICT"]
    assert len(repository.reviews) == 1
    assert (
        sum(repository.audit_count(action) for action in ("DRAFT_APPROVED", "DRAFT_REJECTED")) == 1
    )


def test_review_requires_submitted_state_current_version_role_and_bounded_reason() -> None:
    repository = FakeAdminRepository()
    draft = seeded_draft(repository)
    service = review_service(repository)
    valid = dict(
        draft_id=draft.id,
        draft_version=draft.draft_version,
        decision=ReviewDecision.APPROVED,
    )

    with pytest.raises(AdminForbidden):
        service.review(
            actor=actor("owner-a", AdminRole.OWNER),
            command=ReviewDraft(**valid, reason="approved"),
        )
    with pytest.raises(AdminConflict) as state_error:
        service.review(actor=REVIEWER, command=ReviewDraft(**valid, reason="approved"))
    with pytest.raises(AdminInputInvalid):
        service.review(
            actor=actor("reviewer-a", AdminRole.REVIEWER, key="reason-key"),
            command=ReviewDraft(**valid, reason=""),
        )

    assert state_error.value.code == "DRAFT_STATE_CONFLICT"
    assert repository.reviews == {}


def test_review_replay_uses_snapshot_after_draft_has_been_edited() -> None:
    repository = FakeAdminRepository()
    draft = seeded_draft(repository, state=DraftState.SUBMITTED)
    service = review_service(repository)
    command = ReviewDraft(
        draft_id=draft.id,
        draft_version=draft.draft_version,
        decision=ReviewDecision.APPROVED,
        reason="approved",
    )
    first = service.review(actor=REVIEWER, command=command)
    repository.drafts[draft.id] = DraftRecord(
        id=draft.id,
        state=DraftState.DRAFT,
        draft_version=3,
        artifact_uri="artifact://pack-b.tar",
        artifact_sha256=ARTIFACT_B,
        quest_revision="character-b-quest-r1",
        created_by=draft.created_by,
        created_at=draft.created_at,
        updated_at=LATER,
    )

    replay = service.review(actor=REVIEWER, command=command)

    assert replay == first
    assert replay.draft_version == 2
    assert replay.state is DraftState.APPROVED
    assert repository.audit_count("DRAFT_APPROVED") == 1


@pytest.mark.parametrize(
    ("wrapper", "decision", "expected_state"),
    (
        ("approve", ReviewDecision.APPROVED, DraftState.APPROVED),
        ("reject", ReviewDecision.REJECTED, DraftState.REJECTED),
    ),
)
def test_review_decision_wrappers_delegate_to_terminal_review(
    wrapper: str,
    decision: ReviewDecision,
    expected_state: DraftState,
) -> None:
    repository = FakeAdminRepository()
    draft = seeded_draft(repository, state=DraftState.SUBMITTED)
    service = review_service(repository)

    result = getattr(service, wrapper)(
        actor=REVIEWER,
        command=ReviewDraft(
            draft_id=draft.id,
            draft_version=draft.draft_version,
            decision=decision,
            reason="wrapper decision",
        ),
    )

    assert result.state is expected_state
    assert repository.reviews[(draft.id, draft.draft_version)].decision is decision


def test_mutation_audit_failure_rolls_back_state_idempotency_and_audit() -> None:
    repository = FakeAdminRepository()
    original = seeded_draft(repository)
    repository.fail_on = "append_audit"

    with pytest.raises(RuntimeError, match="append_audit"):
        draft_service(repository).update(
            actor=AUTHOR,
            command=UpdateDraft(
                draft_id=original.id,
                expected_draft_version=original.draft_version,
                artifact_uri="artifact://pack-b.tar",
                artifact_sha256=ARTIFACT_B,
                quest_revision="character-b-quest-r1",
            ),
        )

    assert repository.drafts[original.id] == original
    assert repository.idempotency_records == {}
    assert repository.audit_events == []


def test_grant_creates_active_principal_and_explicit_role_in_one_transaction() -> None:
    repository = FakeAdminRepository()

    result = rbac_service(repository).grant(
        actor=OWNER,
        command=ChangeRole(
            actor_id="new-author",
            role=AdminRole.AUTHOR,
            reason="on-call content author",
        ),
    )

    assert result == RoleChangeResult(actor_id="new-author", role=AdminRole.AUTHOR)
    assert repository.principals["new-author"].status is PrincipalStatus.ACTIVE
    assert repository.role_bindings[0].granted_by == OWNER.actor_id
    assert repository.audit_count("ROLE_GRANTED") == 1
    assert repository.begin_count == 1


def test_owner_role_has_no_implicit_authority_in_draft_service() -> None:
    repository = FakeAdminRepository()
    seed_principal(repository, OWNER.actor_id, AdminRole.OWNER)

    with pytest.raises(AdminForbidden):
        draft_service(repository).create(actor=OWNER, command=create_command())

    assert repository.drafts == {}


def test_duplicate_grant_and_absent_revoke_conflict() -> None:
    repository = FakeAdminRepository()
    seed_principal(repository, "author-a", AdminRole.AUTHOR)
    service = rbac_service(repository)
    command = ChangeRole(actor_id="author-a", role=AdminRole.AUTHOR, reason="duplicate")

    with pytest.raises(AdminConflict) as duplicate:
        service.grant(actor=OWNER, command=command)
    with pytest.raises(AdminConflict) as absent:
        service.revoke(
            actor=actor("owner-a", AdminRole.OWNER, key="revoke-key"),
            command=ChangeRole(actor_id="author-a", role=AdminRole.REVIEWER, reason="absent"),
        )

    assert duplicate.value.code == "ROLE_BINDING_CONFLICT"
    assert absent.value.code == "ROLE_BINDING_NOT_FOUND"
    assert repository.audit_events == []


def test_revoke_marks_binding_append_only_and_is_idempotently_replayed() -> None:
    repository = FakeAdminRepository()
    seed_principal(repository, "author-a", AdminRole.AUTHOR)
    service = rbac_service(repository)
    command = ChangeRole(actor_id="author-a", role=AdminRole.AUTHOR, reason="rotation")

    first = service.revoke(actor=OWNER, command=command)
    replay = service.revoke(actor=OWNER, command=command)

    assert replay == first
    assert repository.role_bindings[0].revoked_by == OWNER.actor_id
    assert repository.role_bindings[0].revoked_at == NOW
    assert repository.audit_count("ROLE_REVOKED") == 1


def test_last_active_owner_binding_cannot_be_revoked() -> None:
    repository = FakeAdminRepository()
    seed_principal(repository, OWNER.actor_id, AdminRole.OWNER)

    with pytest.raises(AdminConflict) as raised:
        rbac_service(repository).revoke(
            actor=OWNER,
            command=ChangeRole(actor_id=OWNER.actor_id, role=AdminRole.OWNER, reason="unsafe"),
        )

    assert raised.value.code == "LAST_ACTIVE_OWNER_CONFLICT"
    assert repository.role_bindings[0].revoked_at is None
    assert repository.idempotency_records == {}


def test_one_of_two_active_owner_bindings_can_be_revoked() -> None:
    repository = FakeAdminRepository()
    seed_principal(repository, OWNER.actor_id, AdminRole.OWNER)
    seed_principal(repository, "owner-b", AdminRole.OWNER)

    rbac_service(repository).revoke(
        actor=OWNER,
        command=ChangeRole(actor_id="owner-b", role=AdminRole.OWNER, reason="rotation"),
    )

    assert repository.role_bindings[1].revoked_at == NOW


@pytest.mark.parametrize(
    ("left_action", "right_action"),
    (
        ("revoke", "revoke"),
        ("deactivate", "deactivate"),
        ("revoke", "deactivate"),
        ("deactivate", "revoke"),
    ),
)
def test_concurrent_owner_removal_paths_leave_one_active_owner(
    left_action: str,
    right_action: str,
) -> None:
    repository = FakeAdminRepository()
    seed_principal(repository, "owner-left", AdminRole.OWNER)
    seed_principal(repository, "owner-right", AdminRole.OWNER)
    gate = TransactionEntryGate()
    service = RbacService(
        GatedAdminRepository(repository, gate),
        clock=lambda: LATER,
        id_factory=SequenceIds(),
    )

    def remove(action: str, target: str, key: str) -> object:
        owner = actor("owner-admin", AdminRole.OWNER, key=key)
        if action == "revoke":
            return service.revoke(
                actor=owner,
                command=ChangeRole(
                    actor_id=target,
                    role=AdminRole.OWNER,
                    reason="owner rotation",
                ),
            )
        return service.deactivate(
            actor=owner,
            command=ChangePrincipalStatus(
                actor_id=target,
                status=PrincipalStatus.INACTIVE,
                reason="owner rotation",
            ),
        )

    results = concurrent_results(
        gate,
        lambda: remove(left_action, "owner-left", "remove-left"),
        lambda: remove(right_action, "owner-right", "remove-right"),
    )

    successes = [
        result
        for result in results
        if isinstance(result, (RoleChangeResult, PrincipalStatusResult))
    ]
    conflicts = [result for result in results if isinstance(result, AdminConflict)]
    assert len(successes) == 1
    assert [conflict.code for conflict in conflicts] == ["LAST_ACTIVE_OWNER_CONFLICT"]
    with repository.begin() as tx:
        assert tx.count_active_owners() == 1


def test_last_active_owner_principal_cannot_be_deactivated() -> None:
    repository = FakeAdminRepository()
    seed_principal(repository, OWNER.actor_id, AdminRole.OWNER)

    with pytest.raises(AdminConflict) as raised:
        rbac_service(repository).change_status(
            actor=OWNER,
            command=ChangePrincipalStatus(
                actor_id=OWNER.actor_id,
                status=PrincipalStatus.INACTIVE,
                reason="unsafe",
            ),
        )

    assert raised.value.code == "LAST_ACTIVE_OWNER_CONFLICT"
    assert repository.principals[OWNER.actor_id].status is PrincipalStatus.ACTIVE


def test_principal_status_change_requires_existing_principal_and_owner() -> None:
    repository = FakeAdminRepository()
    seed_principal(repository, "author-a", AdminRole.AUTHOR)
    command = ChangePrincipalStatus(
        actor_id="author-a",
        status=PrincipalStatus.INACTIVE,
        reason="leave of absence",
    )

    with pytest.raises(AdminForbidden):
        rbac_service(repository).change_status(actor=AUTHOR, command=command)
    with pytest.raises(AdminNotFound):
        rbac_service(repository).change_status(
            actor=actor("owner-a", AdminRole.OWNER, key="missing-key"),
            command=ChangePrincipalStatus(
                actor_id="missing",
                status=PrincipalStatus.INACTIVE,
                reason="missing",
            ),
        )

    result = rbac_service(repository).change_status(actor=OWNER, command=command)
    assert result == PrincipalStatusResult(
        actor_id="author-a",
        status=PrincipalStatus.INACTIVE,
    )
    assert repository.audit_count("PRINCIPAL_DEACTIVATED") == 1


def test_duplicate_principal_status_change_conflicts_and_replay_is_stable() -> None:
    repository = FakeAdminRepository()
    seed_principal(repository, "author-a", AdminRole.AUTHOR)
    service = rbac_service(repository)
    command = ChangePrincipalStatus(
        actor_id="author-a",
        status=PrincipalStatus.INACTIVE,
        reason="leave",
    )
    first = service.change_status(actor=OWNER, command=command)
    assert service.change_status(actor=OWNER, command=command) == first

    with pytest.raises(AdminConflict) as raised:
        service.change_status(
            actor=actor("owner-a", AdminRole.OWNER, key="new-status-key"),
            command=command,
        )
    assert raised.value.code == "PRINCIPAL_STATUS_CONFLICT"


@pytest.mark.parametrize(
    ("wrapper", "initial_status", "target_status"),
    (
        ("activate", PrincipalStatus.INACTIVE, PrincipalStatus.ACTIVE),
        ("deactivate", PrincipalStatus.ACTIVE, PrincipalStatus.INACTIVE),
    ),
)
def test_principal_status_wrappers_delegate_to_status_change(
    wrapper: str,
    initial_status: PrincipalStatus,
    target_status: PrincipalStatus,
) -> None:
    repository = FakeAdminRepository()
    seed_principal(repository, "author-a", AdminRole.AUTHOR, status=initial_status)
    service = rbac_service(repository)

    result = getattr(service, wrapper)(
        actor=OWNER,
        command=ChangePrincipalStatus(
            actor_id="author-a",
            status=target_status,
            reason="status wrapper",
        ),
    )

    assert result.status is target_status
    assert repository.principals["author-a"].status is target_status


def test_rbac_reason_is_required_bounded_and_part_of_request_fingerprint() -> None:
    repository = FakeAdminRepository()
    service = rbac_service(repository)

    with pytest.raises(AdminInputInvalid):
        service.grant(
            actor=OWNER,
            command=ChangeRole(actor_id="author-a", role=AdminRole.AUTHOR, reason=""),
        )
    service.grant(
        actor=OWNER,
        command=ChangeRole(actor_id="author-a", role=AdminRole.AUTHOR, reason="first reason"),
    )
    with pytest.raises(AdminConflict) as raised:
        service.grant(
            actor=OWNER,
            command=ChangeRole(actor_id="author-a", role=AdminRole.AUTHOR, reason="other reason"),
        )
    assert raised.value.code == "IDEMPOTENCY_KEY_REUSED"


def test_list_drafts_is_ordered_paginated_and_cursor_is_opaque() -> None:
    repository = FakeAdminRepository()
    seeded_draft(repository, draft_id="draft_old", created_at=NOW)
    seeded_draft(repository, draft_id="draft_middle", created_at=NOW + timedelta(minutes=1))
    seeded_draft(repository, draft_id="draft_new", created_at=NOW + timedelta(minutes=2))
    service = AdminQueryService(repository)

    first = service.list_drafts(actor=ACTIVE_READER, limit=2)
    second = service.list_drafts(actor=ACTIVE_READER, limit=2, before=first.next_cursor)

    assert isinstance(first, AdminPage)
    assert [item.id for item in first.items] == ["draft_new", "draft_middle"]
    assert all(isinstance(item, DraftSummary) for item in first.items)
    assert not hasattr(first.items[0], "release_notes")
    assert first.next_cursor is not None
    assert "draft_middle" not in first.next_cursor
    assert [item.id for item in second.items] == ["draft_old"]
    assert second.next_cursor is None


@pytest.mark.parametrize("limit", [0, 101])
def test_query_limit_is_bounded(limit: int) -> None:
    with pytest.raises(AdminInputInvalid):
        AdminQueryService(FakeAdminRepository()).list_drafts(
            actor=ACTIVE_READER,
            limit=limit,
        )


@pytest.mark.parametrize("limit", [1, 100])
def test_query_limit_accepts_inclusive_boundaries(limit: int) -> None:
    page = AdminQueryService(FakeAdminRepository()).list_drafts(
        actor=ACTIVE_READER,
        limit=limit,
    )

    assert page.items == ()
    assert page.next_cursor is None


def test_query_rejects_malformed_and_cross_resource_cursors() -> None:
    repository = FakeAdminRepository()
    service = AdminQueryService(repository)
    seeded_draft(repository)
    seeded_draft(repository, draft_id="draft_second", created_at=LATER)
    draft_cursor = service.list_drafts(actor=ACTIVE_READER, limit=1).next_cursor

    with pytest.raises(AdminInputInvalid):
        service.list_drafts(actor=ACTIVE_READER, before="not-base64!")
    if draft_cursor is not None:
        with pytest.raises(AdminInputInvalid):
            service.list_promotions(actor=ACTIVE_READER, before=draft_cursor)


def test_principal_and_audit_queries_require_explicit_owner_role() -> None:
    repository = FakeAdminRepository()
    seed_principal(repository, OWNER.actor_id, AdminRole.OWNER)
    service = AdminQueryService(repository)

    with pytest.raises(AdminForbidden):
        service.list_principals(actor=ACTIVE_READER)
    with pytest.raises(AdminForbidden):
        service.list_audit(actor=ACTIVE_READER, filters=AuditFilters())

    assert service.list_principals(actor=OWNER).items[0].actor_id == OWNER.actor_id
    assert service.list_audit(actor=OWNER, filters=AuditFilters()).items == ()


def test_audit_filters_and_promotion_ordering_are_delegated() -> None:
    repository = FakeAdminRepository()
    repository.audit_events.extend(
        [
            AuditEvent(
                id="audit_old",
                actor_id="author-a",
                action="DRAFT_CREATED",
                target_type="DRAFT",
                target_id="draft_old",
                metadata={
                    "draftId": "draft_old",
                    "draftVersion": 1,
                    "artifactSha256": ARTIFACT_A,
                    "closureDigest": None,
                },
                created_at=NOW,
            ),
            AuditEvent(
                id="audit_new",
                actor_id="reviewer-a",
                action="DRAFT_APPROVED",
                target_type="DRAFT",
                target_id="draft_new",
                metadata={
                    "draftId": "draft_new",
                    "draftVersion": 1,
                    "artifactSha256": ARTIFACT_A,
                    "closureDigest": CLOSURE_A,
                    "reviewId": "review_new",
                    "decision": "APPROVED",
                },
                created_at=LATER,
            ),
        ]
    )
    repository.promotions["promotion_old"] = PromotionRecord(
        id="promotion_old",
        draft_id="draft_old",
        draft_version=1,
        environment="canary",
        state=PromotionState.PUBLISHED,
        actor_id="promoter-a",
        review_id="review-old",
        artifact_sha256=ARTIFACT_A,
        closure_digest=CLOSURE_A,
        expected_release_id=RELEASE_A,
        target_release_id=f"release-{'b' * 32}",
        verify_status=VerifyStatus.PASSED,
        created_at=NOW,
        completed_at=NOW,
    )
    service = AdminQueryService(repository)

    filtered = service.list_audit(
        actor=OWNER,
        filters=AuditFilters(actor_id="reviewer-a", action="DRAFT_APPROVED"),
    )
    promotions = service.list_promotions(actor=ACTIVE_READER)

    assert [event.id for event in filtered.items] == ["audit_new"]
    assert [promotion.id for promotion in promotions.items] == ["promotion_old"]


def test_get_queries_return_bounded_summaries_and_not_found_errors() -> None:
    repository = FakeAdminRepository()
    draft = seeded_draft(repository)
    service = AdminQueryService(repository)

    summary = service.get_draft(actor=ACTIVE_READER, draft_id=draft.id)
    assert summary.id == draft.id
    assert not hasattr(summary, "release_notes")
    assert not hasattr(summary, "artifact_uri")
    assert not hasattr(summary, "closure_report")

    with pytest.raises(AdminNotFound):
        service.get_draft(actor=ACTIVE_READER, draft_id="draft_missing")
    with pytest.raises(AdminNotFound):
        service.get_promotion(actor=ACTIVE_READER, promotion_id="promotion_missing")
