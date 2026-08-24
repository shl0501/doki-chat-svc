from __future__ import annotations

from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import replace
from datetime import datetime
from threading import Lock, RLock

from relationship_quest_chat.domain.admin_control_plane import (
    AdminRole,
    AuditEvent,
    AuditFilters,
    DraftRecord,
    IdempotencyRecord,
    Principal,
    PrincipalStatus,
    PromotionRecord,
    ReviewRecord,
    RoleBinding,
)


class FakeAdminRepository:
    """Transactionally observable in-memory implementation of the Task 2 port."""

    def __init__(self) -> None:
        self.principals: dict[str, Principal] = {}
        self.role_bindings: list[RoleBinding] = []
        self.drafts: dict[str, DraftRecord] = {}
        self.reviews: dict[tuple[str, int], ReviewRecord] = {}
        self.promotions: dict[str, PromotionRecord] = {}
        self.idempotency_records: dict[tuple[str, str, str], IdempotencyRecord] = {}
        self.audit_events: list[AuditEvent] = []
        self.begin_count = 0
        self.transaction_depth = 0
        self.transaction_lock_orders: list[list[str]] = []
        self.count_principals_for_update: list[bool] = []
        self.fail_on: str | None = None
        self._transaction_lock = RLock()
        self._publication_locks_guard = Lock()
        self._publication_locks: dict[str, Lock] = {}

    def begin(self) -> AbstractContextManager[FakeAdminTransaction]:
        return FakeAdminTransaction(self)

    @contextmanager
    def publication_session(self, promotion_id: str) -> Iterator[FakePublicationSession]:
        with self._publication_locks_guard:
            lock = self._publication_locks.setdefault(promotion_id, Lock())
        with lock:
            yield FakePublicationSession(self)

    def audit_count(self, action: str) -> int:
        return sum(event.action == action for event in self.audit_events)

    def seed_principal(
        self,
        principal: Principal,
        *,
        roles: frozenset[AdminRole] = frozenset(),
        granted_by: str = "bootstrap-owner",
    ) -> None:
        self.principals[principal.actor_id] = principal
        for index, role in enumerate(sorted(roles)):
            self.role_bindings.append(
                RoleBinding(
                    id=f"role_seed_{len(self.role_bindings) + index}",
                    actor_id=principal.actor_id,
                    role=role,
                    granted_by=granted_by,
                    granted_at=principal.created_at,
                )
            )


class FakeAdminTransaction:
    def __init__(self, repository: FakeAdminRepository) -> None:
        self._repository = repository

    def __enter__(self) -> FakeAdminTransaction:
        self._repository._transaction_lock.acquire()
        try:
            self._repository.begin_count += 1
            self._repository.transaction_depth += 1
            self._lock_order: list[str] = []
            self._repository.transaction_lock_orders.append(self._lock_order)
            self._principals = dict(self._repository.principals)
            self._role_bindings = list(self._repository.role_bindings)
            self._drafts = dict(self._repository.drafts)
            self._reviews = dict(self._repository.reviews)
            self._promotions = dict(self._repository.promotions)
            self._idempotency_records = dict(self._repository.idempotency_records)
            self._audit_events = list(self._repository.audit_events)
            return self
        except BaseException:
            self._repository.transaction_depth -= 1
            self._repository._transaction_lock.release()
            raise

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> bool:
        try:
            if exc_type is None:
                self._repository.principals = self._principals
                self._repository.role_bindings = self._role_bindings
                self._repository.drafts = self._drafts
                self._repository.reviews = self._reviews
                self._repository.promotions = self._promotions
                self._repository.idempotency_records = self._idempotency_records
                self._repository.audit_events = self._audit_events
        finally:
            self._repository.transaction_depth -= 1
            self._repository._transaction_lock.release()
        return False

    def _maybe_fail(self, method: str) -> None:
        if self._repository.fail_on == method:
            raise RuntimeError(f"injected {method} failure")

    def principal(self, actor_id: str, *, for_update: bool = False) -> Principal | None:
        if for_update:
            self._lock_order.append("authorization")
        return self._principals.get(actor_id)

    def active_roles(self, actor_id: str) -> frozenset[AdminRole]:
        principal = self._principals.get(actor_id)
        if principal is None or principal.status is not PrincipalStatus.ACTIVE:
            return frozenset()
        return frozenset(
            binding.role
            for binding in self._role_bindings
            if binding.actor_id == actor_id and binding.revoked_at is None
        )

    def insert_principal(self, principal: Principal) -> None:
        self._maybe_fail("insert_principal")
        if principal.actor_id in self._principals:
            raise RuntimeError("principal already exists")
        self._principals[principal.actor_id] = principal

    def update_principal(self, principal: Principal) -> None:
        self._maybe_fail("update_principal")
        if principal.actor_id not in self._principals:
            raise RuntimeError("principal does not exist")
        self._principals[principal.actor_id] = principal

    def active_role_binding(
        self,
        actor_id: str,
        role: AdminRole,
        *,
        for_update: bool = False,
    ) -> RoleBinding | None:
        if for_update:
            self._lock_order.append("authorization")
        return next(
            (
                binding
                for binding in self._role_bindings
                if binding.actor_id == actor_id
                and binding.role is role
                and binding.revoked_at is None
            ),
            None,
        )

    def insert_role_binding(self, binding: RoleBinding) -> None:
        self._maybe_fail("insert_role_binding")
        if self.active_role_binding(binding.actor_id, binding.role) is not None:
            raise RuntimeError("active role binding already exists")
        self._role_bindings.append(binding)

    def revoke_role_binding(self, binding: RoleBinding) -> None:
        self._maybe_fail("revoke_role_binding")
        for index, current in enumerate(self._role_bindings):
            if current.id == binding.id and current.revoked_at is None:
                self._role_bindings[index] = binding
                return
        raise RuntimeError("active role binding does not exist")

    def count_principals(self, *, for_update: bool = False) -> int:
        self._repository.count_principals_for_update.append(for_update)
        return len(self._principals)

    def count_active_owners(self, *, for_update: bool = False) -> int:
        return sum(
            principal.status is PrincipalStatus.ACTIVE
            and self.active_role_binding(principal.actor_id, AdminRole.OWNER) is not None
            for principal in self._principals.values()
        )

    def draft(self, draft_id: str, *, for_update: bool = False) -> DraftRecord | None:
        if for_update:
            self._lock_order.append("authorization")
        return self._drafts.get(draft_id)

    def insert_draft(self, draft: DraftRecord) -> None:
        self._maybe_fail("insert_draft")
        if draft.id in self._drafts:
            raise RuntimeError("draft already exists")
        self._drafts[draft.id] = draft

    def update_draft(self, draft: DraftRecord, *, expected_version: int) -> None:
        self._maybe_fail("update_draft")
        current = self._drafts.get(draft.id)
        if current is None or current.draft_version != expected_version:
            raise RuntimeError("draft compare-and-swap failed")
        self._drafts[draft.id] = draft

    def review(self, draft_id: str, draft_version: int) -> ReviewRecord | None:
        return self._reviews.get((draft_id, draft_version))

    def insert_review(self, review: ReviewRecord) -> None:
        self._maybe_fail("insert_review")
        key = (review.draft_id, review.draft_version)
        if key in self._reviews:
            raise RuntimeError("review already exists")
        self._reviews[key] = review

    def promotion(
        self,
        promotion_id: str,
        *,
        for_update: bool = False,
    ) -> PromotionRecord | None:
        if for_update:
            self._lock_order.append("promotion")
        return self._promotions.get(promotion_id)

    def insert_promotion(self, promotion: PromotionRecord) -> None:
        self._maybe_fail("insert_promotion")
        if promotion.id in self._promotions:
            raise RuntimeError("promotion already exists")
        self._promotions[promotion.id] = promotion

    def complete_promotion(self, promotion: PromotionRecord) -> None:
        self._maybe_fail("complete_promotion")
        if promotion.id not in self._promotions:
            raise RuntimeError("promotion does not exist")
        self._promotions[promotion.id] = promotion

    def list_drafts(self, *, limit: int, before: str | None) -> tuple[DraftRecord, ...]:
        return self._page(self._drafts.values(), limit=limit, before=before)

    def list_promotions(
        self,
        *,
        limit: int,
        before: str | None,
    ) -> tuple[PromotionRecord, ...]:
        return self._page(self._promotions.values(), limit=limit, before=before)

    def list_principals(self, *, limit: int, before: str | None) -> tuple[Principal, ...]:
        return self._page(self._principals.values(), limit=limit, before=before)

    def list_audit(
        self,
        filters: AuditFilters,
        *,
        limit: int,
        before: str | None,
    ) -> tuple[AuditEvent, ...]:
        events = (
            event
            for event in self._audit_events
            if (filters.actor_id is None or event.actor_id == filters.actor_id)
            and (filters.action is None or event.action == filters.action)
            and (filters.target_type is None or event.target_type == filters.target_type)
            and (filters.target_id is None or event.target_id == filters.target_id)
        )
        return self._page(events, limit=limit, before=before)

    @staticmethod
    def _page(records: object, *, limit: int, before: str | None) -> tuple:
        ordered = sorted(
            records,
            key=lambda record: (
                FakeAdminTransaction._record_time(record),
                FakeAdminTransaction._record_id(record),
            ),
            reverse=True,
        )
        if before is not None:
            positions = [
                index
                for index, record in enumerate(ordered)
                if FakeAdminTransaction._record_id(record) == before
            ]
            ordered = ordered[positions[0] + 1 :] if positions else []
        return tuple(ordered[:limit])

    @staticmethod
    def _record_time(record: object) -> datetime:
        return record.created_at  # type: ignore[attr-defined]

    @staticmethod
    def _record_id(record: object) -> str:
        if isinstance(record, Principal):
            return record.actor_id
        return record.id  # type: ignore[attr-defined]

    def claim_idempotency(self, record: IdempotencyRecord) -> IdempotencyRecord | None:
        self._lock_order.append("idempotency")
        self._maybe_fail("claim_idempotency")
        key = (record.actor_id, record.operation, record.idempotency_key)
        existing = self._idempotency_records.get(key)
        if existing is not None:
            return existing
        self._idempotency_records[key] = record
        return None

    def complete_idempotency(self, record: IdempotencyRecord) -> None:
        self._maybe_fail("complete_idempotency")
        key = (record.actor_id, record.operation, record.idempotency_key)
        current = self._idempotency_records.get(key)
        if current is None or current.state != "IN_PROGRESS":
            raise RuntimeError("idempotency record is not in progress")
        self._idempotency_records[key] = record

    def append_audit(self, event: AuditEvent) -> None:
        self._maybe_fail("append_audit")
        self._audit_events.append(event)

    def promotion_publication_started(self, promotion_id: str) -> bool:
        return any(
            event.action == "PROMOTION_PUBLICATION_STARTED"
            and event.target_type == "PROMOTION"
            and event.target_id == promotion_id
            for event in self._audit_events
        )


class FakePublicationSession:
    def __init__(self, repository: FakeAdminRepository) -> None:
        self._repository = repository

    def begin(self) -> AbstractContextManager[FakeAdminTransaction]:
        return FakeAdminTransaction(self._repository)


def completed_role_binding(
    binding: RoleBinding,
    *,
    revoked_by: str,
    revoked_at: datetime,
) -> RoleBinding:
    return replace(binding, revoked_by=revoked_by, revoked_at=revoked_at)
