from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from threading import Barrier, Event, Lock, Thread, current_thread

import psycopg
import pytest
import sqlalchemy as sa
from sqlalchemy.pool import QueuePool

from relationship_quest_chat.adapters.storage.postgres import admin_repository
from relationship_quest_chat.adapters.storage.postgres.admin_repository import (
    PostgresAdminRepository,
    PostgresAdminTransaction,
    PostgresPublicationSession,
)
from relationship_quest_chat.application.admin.drafts import (
    CreateDraft,
    DraftMutationResult,
    DraftService,
    UpdateDraft,
)
from relationship_quest_chat.application.admin.errors import AdminConflict
from relationship_quest_chat.application.admin.promotions import PromoteDraft, PromotionService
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
from relationship_quest_chat.ports.admin_control_plane import AdminTransaction
from tests.test_admin_promotions import (
    FakeArtifactValidator as PromotionArtifactValidator,
)
from tests.test_admin_promotions import (
    FakePublicationGateway as PromotionGateway,
)
from tests.test_admin_promotions import SequentialIds as PromotionIds

pytestmark = pytest.mark.pg

NOW = datetime(2026, 8, 24, 11, 0, tzinfo=UTC)
LATER = NOW + timedelta(minutes=5)
ARTIFACT_A = "a" * 64
ARTIFACT_B = "b" * 64
CLOSURE_A = "c" * 64
REQUEST_HASH_A = "d" * 64
RELEASE_A = f"release-{'a' * 32}"
RELEASE_B = f"release-{'b' * 32}"


def actor(
    actor_id: str,
    *roles: AdminRole,
    key: str = "request-key",
) -> ActorContext:
    return ActorContext(
        actor_id=actor_id,
        roles=frozenset(roles),
        request_id=f"request-{actor_id}",
        idempotency_key=key,
    )


OWNER = actor("owner-admin", AdminRole.OWNER)
AUTHOR = actor("author-a", AdminRole.AUTHOR)
REVIEWER_A = actor("reviewer-a", AdminRole.REVIEWER)
REVIEWER_B = actor("reviewer-b", AdminRole.REVIEWER)


def principal(
    actor_id: str,
    *,
    status: PrincipalStatus = PrincipalStatus.ACTIVE,
    created_at: datetime = NOW,
) -> Principal:
    return Principal(
        actor_id=actor_id,
        status=status,
        created_at=created_at,
        updated_at=created_at,
    )


def binding(
    actor_id: str,
    role: AdminRole,
    *,
    suffix: str | None = None,
    granted_by: str = OWNER.actor_id,
) -> RoleBinding:
    return RoleBinding(
        id=f"role-{suffix or actor_id}-{role.value.lower()}",
        actor_id=actor_id,
        role=role,
        granted_by=granted_by,
        granted_at=NOW,
    )


def draft(
    draft_id: str = "draft-a",
    *,
    state: DraftState = DraftState.VALIDATED,
    version: int = 2,
    artifact_sha256: str = ARTIFACT_A,
    created_at: datetime = NOW,
) -> DraftRecord:
    validated = state is not DraftState.DRAFT
    submitted = state in {DraftState.SUBMITTED, DraftState.APPROVED, DraftState.REJECTED}
    return DraftRecord(
        id=draft_id,
        state=state,
        draft_version=version,
        artifact_uri="artifact://pack-a.tar",
        artifact_sha256=artifact_sha256,
        quest_revision="character-a-quest-r1",
        closure_digest=CLOSURE_A if validated else None,
        release_notes="repository fixture",
        created_by=AUTHOR.actor_id,
        submitted_by=AUTHOR.actor_id if submitted else None,
        created_at=created_at,
        updated_at=created_at,
        validated_at=created_at if validated else None,
        submitted_at=created_at if submitted else None,
    )


def review(
    source: DraftRecord,
    *,
    review_id: str = "review-a",
    actor_id: str = REVIEWER_A.actor_id,
    decision: ReviewDecision = ReviewDecision.APPROVED,
) -> ReviewRecord:
    assert source.closure_digest is not None
    return ReviewRecord(
        id=review_id,
        draft_id=source.id,
        draft_version=source.draft_version,
        decision=decision,
        actor_id=actor_id,
        artifact_sha256=source.artifact_sha256,
        closure_digest=source.closure_digest,
        reason="terminal repository review",
        created_at=LATER,
    )


def audit(
    *,
    audit_id: str = "audit-a",
    actor_id: str = AUTHOR.actor_id,
    target_id: str = "draft-a",
    created_at: datetime = NOW,
) -> AuditEvent:
    return AuditEvent(
        id=audit_id,
        actor_id=actor_id,
        action="DRAFT_CREATED",
        target_type="DRAFT",
        target_id=target_id,
        request_id="request-a",
        idempotency_key="request-key",
        metadata={
            "draftId": target_id,
            "draftVersion": 1,
            "artifactSha256": ARTIFACT_A,
            "closureDigest": None,
        },
        created_at=created_at,
    )


def idempotency(
    *,
    record_id: str = "idem-a",
    key: str = "request-key",
    request_hash: str = REQUEST_HASH_A,
) -> IdempotencyRecord:
    return IdempotencyRecord(
        id=record_id,
        actor_id=AUTHOR.actor_id,
        operation="CREATE_DRAFT",
        idempotency_key=key,
        request_hash=request_hash,
        state="IN_PROGRESS",
        created_at=NOW,
    )


def seed_principals(
    repository: PostgresAdminRepository,
    *entries: tuple[Principal, frozenset[AdminRole]],
) -> None:
    with repository.begin() as tx:
        for record, roles in entries:
            tx.insert_principal(record)
            for role in sorted(roles):
                tx.insert_role_binding(binding(record.actor_id, role, granted_by=record.actor_id))


def standard_repository(engine: sa.Engine) -> PostgresAdminRepository:
    repository = PostgresAdminRepository(engine)
    seed_principals(
        repository,
        (principal(OWNER.actor_id), frozenset({AdminRole.OWNER})),
        (principal(AUTHOR.actor_id), frozenset({AdminRole.AUTHOR})),
        (principal(REVIEWER_A.actor_id), frozenset({AdminRole.REVIEWER})),
        (principal(REVIEWER_B.actor_id), frozenset({AdminRole.REVIEWER})),
    )
    return repository


def test_publication_engine_preserves_source_creator_policy_and_lifecycle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = "publication-policy-secret"
    certificate = "/private/certs/admin-root.pem"
    policy = {
        "sslmode": "verify-full",
        "sslrootcert": certificate,
        "connect_timeout": 7,
        "application_name": "relationship-quest-chat-admin",
        "options": "-c statement_timeout=1200",
    }
    calls: list[dict[str, object]] = []
    dbapi_connection = object()

    def connect(**kwargs: object) -> object:
        calls.append(kwargs)
        return dbapi_connection

    monkeypatch.setattr(psycopg, "connect", connect)
    source = sa.create_engine(
        sa.URL.create(
            "postgresql+psycopg",
            username="admin-user",
            password=secret,
            host="db.invalid",
            port=5432,
            database="admin-db",
        ),
        connect_args=policy,
        execution_options={"postgresql_readonly": False},
        hide_parameters=True,
    )

    repository = PostgresAdminRepository(source)
    publication = repository._publication_engine

    assert isinstance(publication.pool, QueuePool)
    assert publication.pool.size() == 1
    assert publication.pool._max_overflow == 0
    assert publication.pool.overflow() == -1
    assert publication.pool.timeout() == 30.0
    assert publication.dialect is source.dialect
    assert publication.get_execution_options() == source.get_execution_options()
    assert publication.hide_parameters is True
    assert secret not in str(publication.url)
    assert secret not in repr(publication.url)

    source.dispose()
    assert publication.pool._creator() is dbapi_connection
    assert calls == [
        {
            "host": "db.invalid",
            "dbname": "admin-db",
            "user": "admin-user",
            "password": secret,
            "port": 5432,
            "context": calls[0]["context"],
            **policy,
        }
    ]

    publication.dispose()
    assert publication.pool._creator() is dbapi_connection
    assert len(calls) == 2


def test_publication_engine_burst_uses_one_physical_connection_and_converges() -> None:
    workers = 8
    creator_calls = 0
    active_checkouts = 0
    max_active_checkouts = 0
    state_lock = Lock()
    start = Barrier(workers)
    first_acquired = Event()
    release_first = Event()
    concurrent_checkout = Event()

    def creator() -> sqlite3.Connection:
        nonlocal creator_calls
        with state_lock:
            creator_calls += 1
        return sqlite3.connect(":memory:", check_same_thread=False)

    source = sa.create_engine("sqlite://", creator=creator, poolclass=QueuePool)
    publication = admin_repository._publication_engine_from(source)

    @sa.event.listens_for(publication, "checkout")
    def observe_checkout(*_args: object) -> None:
        nonlocal active_checkouts, max_active_checkouts
        with state_lock:
            active_checkouts += 1
            max_active_checkouts = max(max_active_checkouts, active_checkouts)
            if active_checkouts > 1:
                concurrent_checkout.set()

    @sa.event.listens_for(publication, "checkin")
    def observe_checkin(*_args: object) -> None:
        nonlocal active_checkouts
        with state_lock:
            active_checkouts -= 1

    first_guard = Lock()
    first_claimed = False

    def use_publication(index: int) -> int:
        nonlocal first_claimed
        start.wait(timeout=5)
        with publication.connect() as connection:
            with first_guard:
                is_first = not first_claimed
                first_claimed = True
            if is_first:
                first_acquired.set()
                assert release_first.wait(timeout=5)
            assert connection.execute(sa.text("SELECT 1")).scalar_one() == 1
        return index

    bounded = False
    try:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(use_publication, index) for index in range(workers)]
            assert first_acquired.wait(timeout=5)
            try:
                bounded = not concurrent_checkout.wait(timeout=0.25)
            finally:
                release_first.set()
            assert sorted(future.result(timeout=5) for future in futures) == list(range(workers))

        assert bounded
        assert creator_calls == 1
        assert max_active_checkouts == 1
        assert active_checkouts == 0
        assert publication.pool.checkedout() == 0
    finally:
        release_first.set()
        publication.dispose()
        source.dispose()


def test_publication_engine_creator_lookup_fails_closed() -> None:
    helper = getattr(admin_repository, "_publication_engine_from", None)
    assert callable(helper)
    source = sa.create_engine("sqlite://")
    source.pool._creator = None  # type: ignore[assignment]

    try:
        with pytest.raises(RuntimeError, match="connection policy"):
            helper(source)
    finally:
        source.dispose()


class TransactionStartGate:
    """Releases workers only after independent DB transactions are open."""

    def __init__(self, parties: int = 2) -> None:
        self._barrier = Barrier(parties)

    def wait(self) -> None:
        self._barrier.wait(timeout=5)


class GatedRepository:
    def __init__(
        self,
        repository: PostgresAdminRepository,
        gate: TransactionStartGate,
    ) -> None:
        self._repository = repository
        self._gate = gate

    @contextmanager
    def begin(self) -> Iterator[AdminTransaction]:
        with self._repository.begin() as tx:
            self._gate.wait()
            yield tx


class _OwnerLockBoundaryGate:
    """Releases workers only after both reach the first shared-owner lock."""

    def __init__(self) -> None:
        self._barrier = Barrier(2)
        self._counter_lock = Lock()
        self._arrivals = 0

    @property
    def arrivals(self) -> int:
        with self._counter_lock:
            return self._arrivals

    def wait(self) -> None:
        with self._counter_lock:
            self._arrivals += 1
        self._barrier.wait(timeout=5)


class _OwnerLockBoundaryTransaction(PostgresAdminTransaction):
    def __init__(self, connection: sa.Connection, gate: _OwnerLockBoundaryGate) -> None:
        super().__init__(connection)
        self._gate = gate
        self._crossed_boundary = False

    def _lock_active_owner_set(self) -> int:
        if not self._crossed_boundary:
            self._crossed_boundary = True
            self._gate.wait()
        return super()._lock_active_owner_set()


class _OwnerLockBoundaryRepository(PostgresAdminRepository):
    def __init__(self, engine: sa.Engine, gate: _OwnerLockBoundaryGate) -> None:
        super().__init__(engine)
        self._gate = gate

    @contextmanager
    def begin(self) -> Iterator[AdminTransaction]:
        with self._engine.begin() as connection:
            yield _OwnerLockBoundaryTransaction(connection, self._gate)


class _RetryDuringFenceGate:
    """Expose the same-key row-order cycle without timing sleeps."""

    def __init__(self) -> None:
        self.fence_holds_idempotency = Event()
        self.retry_attempted_authorization = Event()
        self._counter_lock = Lock()
        self._publication_claims = 0
        self.retry_steps: list[str] = []
        self.retry_steps_at_timeout: tuple[str, ...] = ()
        self.transaction_errors: list[tuple[str, str, str]] = []

    def record_retry_step(self, step: str) -> None:
        with self._counter_lock:
            self.retry_steps.append(step)

    def record_transaction_error(self, error: BaseException) -> None:
        with self._counter_lock:
            self.transaction_errors.append(
                (current_thread().name, type(error).__name__, str(error))
            )

    def publication_claim(self) -> None:
        with self._counter_lock:
            self._publication_claims += 1
            is_fence = self._publication_claims == 2
        if not is_fence:
            return
        self.fence_holds_idempotency.set()
        if not self.retry_attempted_authorization.wait(timeout=2):
            with self._counter_lock:
                self.retry_steps_at_timeout = tuple(self.retry_steps)
            raise RuntimeError("retry did not attempt authorization before idempotency")


class _RetryDuringFenceTransaction(PostgresAdminTransaction):
    def __init__(
        self,
        connection: sa.Connection,
        gate: _RetryDuringFenceGate,
        *,
        publication: bool,
    ) -> None:
        super().__init__(connection)
        self._gate = gate
        self._publication = publication

    def principal(self, actor_id: str, *, for_update: bool = False) -> Principal | None:
        if not self._publication and for_update and current_thread().name == "promotion-retry":
            self._gate.record_retry_step("principal-before")
            self._gate.retry_attempted_authorization.set()
        result = super().principal(actor_id, for_update=for_update)
        if not self._publication and for_update and current_thread().name == "promotion-retry":
            self._gate.record_retry_step("principal-after")
        return result

    def active_role_binding(
        self,
        actor_id: str,
        role: AdminRole,
        *,
        for_update: bool = False,
    ) -> RoleBinding | None:
        if not self._publication and for_update and current_thread().name == "promotion-retry":
            self._gate.record_retry_step("role-before")
        result = super().active_role_binding(actor_id, role, for_update=for_update)
        if not self._publication and for_update and current_thread().name == "promotion-retry":
            self._gate.record_retry_step("role-after")
        return result

    def draft(self, draft_id: str, *, for_update: bool = False) -> DraftRecord | None:
        if not self._publication and for_update and current_thread().name == "promotion-retry":
            self._gate.record_retry_step("draft-before")
        result = super().draft(draft_id, for_update=for_update)
        if not self._publication and for_update and current_thread().name == "promotion-retry":
            self._gate.record_retry_step("draft-after")
        return result

    def claim_idempotency(self, record: IdempotencyRecord) -> IdempotencyRecord | None:
        if not self._publication and current_thread().name == "promotion-retry":
            self._gate.record_retry_step("idempotency")
        result = super().claim_idempotency(record)
        if self._publication and current_thread().name == "promotion-primary":
            self._gate.publication_claim()
        return result


class _RetryDuringFencePublicationSession(PostgresPublicationSession):
    def __init__(
        self,
        connection: sa.Connection,
        gate: _RetryDuringFenceGate,
    ) -> None:
        super().__init__(connection)
        self._gate = gate

    @contextmanager
    def begin(self) -> Iterator[AdminTransaction]:
        with self._connection.begin():
            try:
                yield _RetryDuringFenceTransaction(
                    self._connection,
                    self._gate,
                    publication=True,
                )
            except BaseException as error:
                self._gate.record_transaction_error(error)
                raise


class _RetryDuringFenceRepository(PostgresAdminRepository):
    def __init__(self, engine: sa.Engine, gate: _RetryDuringFenceGate) -> None:
        super().__init__(engine)
        self._gate = gate

    @contextmanager
    def begin(self) -> Iterator[AdminTransaction]:
        with self._engine.begin() as connection:
            try:
                yield _RetryDuringFenceTransaction(
                    connection,
                    self._gate,
                    publication=False,
                )
            except BaseException as error:
                self._gate.record_transaction_error(error)
                raise

    @contextmanager
    def publication_session(self, promotion_id: str) -> Iterator[PostgresPublicationSession]:
        try:
            with super().publication_session(promotion_id) as publication:
                yield _RetryDuringFencePublicationSession(publication._connection, self._gate)
        except BaseException as error:
            self._gate.record_transaction_error(error)
            raise


def concurrent_results(*calls: Callable[[], object]) -> tuple[object, ...]:
    def capture(call: Callable[[], object]) -> object:
        try:
            return call()
        except Exception as error:
            return error

    with ThreadPoolExecutor(max_workers=len(calls)) as pool:
        futures = [pool.submit(capture, call) for call in calls]
        return tuple(future.result(timeout=10) for future in futures)


def test_same_key_retry_during_publication_fence_converges_without_deadlock(
    pg_admin_clean: sa.Engine,
) -> None:
    gate = _RetryDuringFenceGate()
    repository = _RetryDuringFenceRepository(pg_admin_clean, gate)
    promoter = actor("promotion-promoter", AdminRole.PROMOTER, key="same-promotion-key")
    approved = draft(state=DraftState.APPROVED, version=3)
    approval = review(approved)
    try:
        with repository.begin() as tx:
            for record in (
                principal(AUTHOR.actor_id),
                principal(REVIEWER_A.actor_id),
                principal(promoter.actor_id),
            ):
                tx.insert_principal(record)
            tx.insert_role_binding(
                binding(AUTHOR.actor_id, AdminRole.AUTHOR, granted_by=AUTHOR.actor_id)
            )
            tx.insert_role_binding(
                binding(
                    REVIEWER_A.actor_id,
                    AdminRole.REVIEWER,
                    granted_by=REVIEWER_A.actor_id,
                )
            )
            tx.insert_role_binding(
                binding(
                    promoter.actor_id,
                    AdminRole.PROMOTER,
                    granted_by=promoter.actor_id,
                )
            )
            tx.insert_draft(approved)
            tx.insert_review(approval)

        command = PromoteDraft(
            draft_id=approved.id,
            draft_version=approved.draft_version,
            expected_release_id=RELEASE_A,
            source_environment=None,
            source_release_id=None,
        )
        primary_validator = PromotionArtifactValidator()
        retry_validator = PromotionArtifactValidator()
        gateway = PromotionGateway(primary_validator)
        primary = PromotionService(
            repository,
            primary_validator,
            gateway,
            environment="canary",
            clock=lambda: NOW,
            id_factory=PromotionIds(),
        )
        retry = PromotionService(
            repository,
            retry_validator,
            gateway,
            environment="canary",
            clock=lambda: NOW,
            id_factory=PromotionIds(),
        )
        results: dict[str, PromotionRecord] = {}
        errors: dict[str, BaseException] = {}

        def run(name: str, service: PromotionService) -> None:
            try:
                results[name] = service.promote(actor=promoter, command=command)
            except BaseException as error:
                errors[name] = error

        primary_thread = Thread(
            target=run,
            args=("primary", primary),
            name="promotion-primary",
        )
        retry_thread = Thread(
            target=run,
            args=("retry", retry),
            name="promotion-retry",
        )
        primary_thread.start()
        assert gate.fence_holds_idempotency.wait(timeout=5)
        retry_thread.start()
        primary_thread.join(timeout=10)
        retry_thread.join(timeout=10)

        assert not primary_thread.is_alive()
        assert not retry_thread.is_alive()
        assert gate.retry_attempted_authorization.is_set(), gate.retry_steps
        assert errors == {}, (
            gate.retry_steps_at_timeout,
            gate.retry_steps,
            gate.transaction_errors,
        )
        assert results["primary"] == results["retry"]
        assert results["primary"].state is PromotionState.PUBLISHED
        assert len(gateway.publish_calls) == 1
        assert retry_validator.calls == []
    finally:
        repository.dispose()


def test_repository_round_trips_principal_roles_and_status(pg_admin_clean: sa.Engine) -> None:
    repository = PostgresAdminRepository(pg_admin_clean)
    owner = principal(OWNER.actor_id)
    owner_binding = binding(owner.actor_id, AdminRole.OWNER)

    with repository.begin() as tx:
        tx.insert_principal(owner)
        tx.insert_role_binding(owner_binding)

    with repository.begin() as tx:
        assert tx.principal(owner.actor_id) == owner
        assert tx.active_roles(owner.actor_id) == frozenset({AdminRole.OWNER})
        assert tx.active_role_binding(owner.actor_id, AdminRole.OWNER) == owner_binding
        assert tx.count_principals() == 1
        assert tx.count_active_owners() == 1

    with repository.begin() as tx:
        tx.update_principal(replace(owner, status=PrincipalStatus.INACTIVE, updated_at=LATER))
        tx.revoke_role_binding(replace(owner_binding, revoked_by=OWNER.actor_id, revoked_at=LATER))

    with repository.begin() as tx:
        assert tx.active_roles(owner.actor_id) == frozenset()
        assert tx.active_role_binding(owner.actor_id, AdminRole.OWNER) is None
        assert tx.count_active_owners() == 0


def test_publication_session_serializes_connections_and_releases_on_exit_and_exception(
    pg_admin_clean: sa.Engine,
) -> None:
    repository = PostgresAdminRepository(pg_admin_clean)
    first_acquired = Event()
    release_first = Event()
    second_acquired = Event()

    def hold_first() -> None:
        with repository.publication_session("promotion-lock-a") as publication:
            with publication.begin() as tx:
                assert tx.count_principals() == 0
            first_acquired.set()
            assert release_first.wait(timeout=5)

    def acquire_second() -> None:
        with repository.publication_session("promotion-lock-a"):
            second_acquired.set()

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(hold_first)
        assert first_acquired.wait(timeout=5)
        second = pool.submit(acquire_second)
        assert not second_acquired.wait(timeout=0.1)
        release_first.set()
        first.result(timeout=5)
        second.result(timeout=5)

    assert second_acquired.is_set()

    with pytest.raises(RuntimeError, match="boom"):
        with repository.publication_session("promotion-lock-a"):
            raise RuntimeError("boom")
    with repository.publication_session("promotion-lock-a"):
        pass


def test_publication_session_does_not_exhaust_a_single_connection_general_pool(
    pg_admin_clean: sa.Engine,
) -> None:
    engine = sa.create_engine(
        pg_admin_clean.url,
        pool_size=1,
        max_overflow=0,
        pool_timeout=0.2,
    )
    repository = PostgresAdminRepository(engine)
    owner_acquired = Event()
    release_owner = Event()
    contender_acquired = Event()

    def owner() -> None:
        with repository.publication_session("promotion-pool-a") as publication:
            with publication.begin() as tx:
                assert tx.count_principals() == 0
            owner_acquired.set()
            assert release_owner.wait(timeout=5)

    def contender() -> None:
        with repository.publication_session("promotion-pool-a"):
            contender_acquired.set()

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            owner_future = pool.submit(owner)
            assert owner_acquired.wait(timeout=5)
            contender_future = pool.submit(contender)
            assert not contender_acquired.wait(timeout=0.1)
            release_owner.set()
            owner_future.result(timeout=5)
            contender_future.result(timeout=5)
        assert contender_acquired.is_set()
    finally:
        release_owner.set()
        engine.dispose()


class _PublicationResultStub:
    def __init__(self, value: bool = True) -> None:
        self._value = value

    def scalar_one(self) -> bool:
        return self._value


class _PublicationConnectionStub:
    def __init__(
        self,
        *,
        fail_first_commit: bool = False,
        fail_unlock: bool = False,
        fail_invalidate: bool = False,
    ) -> None:
        self.fail_first_commit = fail_first_commit
        self.fail_unlock = fail_unlock
        self.fail_invalidate = fail_invalidate
        self.executed: list[str] = []
        self.commit_calls = 0
        self.rollback_calls = 0
        self.invalidated = False
        self.closed = False

    def execute(self, statement: object, _parameters: object) -> _PublicationResultStub:
        sql = str(statement)
        self.executed.append(sql)
        if "pg_advisory_unlock" in sql and self.fail_unlock:
            raise RuntimeError("unlock failed")
        return _PublicationResultStub()

    def commit(self) -> None:
        self.commit_calls += 1
        if self.fail_first_commit and self.commit_calls == 1:
            raise RuntimeError("commit failed")

    def in_transaction(self) -> bool:
        return True

    def rollback(self) -> None:
        self.rollback_calls += 1

    def invalidate(self) -> None:
        self.invalidated = True
        if self.fail_invalidate:
            raise RuntimeError("invalidate failed")

    def close(self) -> None:
        self.closed = True


class _PublicationEngineStub:
    def __init__(self, connection: _PublicationConnectionStub) -> None:
        self.connection = connection

    def connect(self) -> _PublicationConnectionStub:
        return self.connection


@pytest.mark.parametrize(
    ("connection", "expected_error"),
    (
        (_PublicationConnectionStub(fail_first_commit=True), "commit failed"),
        (_PublicationConnectionStub(fail_unlock=True), None),
    ),
)
def test_publication_session_invalidates_connection_when_cleanup_is_uncertain(
    pg_admin_clean: sa.Engine,
    connection: _PublicationConnectionStub,
    expected_error: str | None,
) -> None:
    repository = PostgresAdminRepository(pg_admin_clean)
    repository._publication_engine = _PublicationEngineStub(connection)  # type: ignore[assignment]

    if expected_error is None:
        with repository.publication_session("promotion-cleanup-a"):
            pass
    else:
        with pytest.raises(RuntimeError, match=expected_error):
            with repository.publication_session("promotion-cleanup-a"):
                pass

    assert any("pg_advisory_lock" in sql for sql in connection.executed)
    assert any("pg_advisory_unlock" in sql for sql in connection.executed)
    assert connection.invalidated
    assert connection.closed


def test_publication_session_closes_even_when_invalidation_fails(
    pg_admin_clean: sa.Engine,
) -> None:
    connection = _PublicationConnectionStub(fail_unlock=True, fail_invalidate=True)
    repository = PostgresAdminRepository(pg_admin_clean)
    repository._publication_engine = _PublicationEngineStub(connection)  # type: ignore[assignment]

    with pytest.raises(RuntimeError, match="invalidate failed"):
        with repository.publication_session("promotion-cleanup-b"):
            pass

    assert connection.invalidated
    assert connection.closed


def test_publication_session_disconnect_releases_ownership_for_next_session(
    pg_admin_clean: sa.Engine,
) -> None:
    repository = PostgresAdminRepository(pg_admin_clean)

    with repository.publication_session("promotion-disconnect-a") as publication:
        connection = publication._connection  # type: ignore[attr-defined]
        backend_pid = connection.execute(sa.text("SELECT pg_backend_pid()")).scalar_one()
        with pg_admin_clean.begin() as killer:
            assert killer.execute(
                sa.text("SELECT pg_terminate_backend(:backend_pid)"),
                {"backend_pid": backend_pid},
            ).scalar_one()
        with pytest.raises(sa.exc.DBAPIError):
            connection.execute(sa.text("SELECT 1"))

    with repository.publication_session("promotion-disconnect-a"):
        pass


def test_repository_round_trips_draft_review_promotion_idempotency_and_audit(
    pg_admin_clean: sa.Engine,
) -> None:
    repository = standard_repository(pg_admin_clean)
    submitted = draft(state=DraftState.SUBMITTED)
    terminal_review = review(submitted)
    pending = PromotionRecord(
        id="promotion-a",
        draft_id=submitted.id,
        draft_version=submitted.draft_version,
        environment="canary",
        state=PromotionState.PENDING,
        actor_id=OWNER.actor_id,
        review_id=terminal_review.id,
        artifact_sha256=submitted.artifact_sha256,
        closure_digest=terminal_review.closure_digest,
        expected_release_id=RELEASE_A,
        created_at=LATER,
    )
    claim = idempotency()
    event = audit()

    with repository.begin() as tx:
        tx.insert_draft(submitted)
        tx.insert_review(terminal_review)
        tx.insert_promotion(pending)
        assert tx.claim_idempotency(claim) is None
        tx.append_audit(event)

    with repository.begin() as tx:
        assert tx.draft(submitted.id) == submitted
        assert tx.review(submitted.id, submitted.draft_version) == terminal_review
        assert tx.promotion(pending.id) == pending
        assert tx.claim_idempotency(replace(claim, id="idem-loser")) == claim
        assert tx.list_audit(AuditFilters(), limit=10, before=None) == (event,)

    completed_promotion = replace(
        pending,
        state=PromotionState.PUBLISHED,
        target_release_id=RELEASE_B,
        verify_status=VerifyStatus.PASSED,
        completed_at=LATER,
    )
    completed_claim = replace(
        claim,
        state="COMPLETED",
        status_code=201,
        response_body={
            "draftId": submitted.id,
            "draftVersion": submitted.draft_version,
            "state": submitted.state.value,
            "artifactSha256": submitted.artifact_sha256,
            "closureDigest": submitted.closure_digest,
        },
        resource_type="DRAFT",
        resource_id=submitted.id,
        completed_at=LATER,
    )
    with repository.begin() as tx:
        tx.complete_promotion(completed_promotion)
        tx.complete_idempotency(completed_claim)

    with repository.begin() as tx:
        assert tx.promotion(pending.id) == completed_promotion
        assert tx.claim_idempotency(replace(claim, id="idem-third")) == completed_claim


@pytest.mark.parametrize(
    ("stored_overrides", "completion_overrides"),
    (
        ({}, {"draft_id": "draft-b"}),
        ({}, {"draft_version": 3}),
        ({}, {"environment": "production"}),
        ({}, {"actor_id": AUTHOR.actor_id}),
        ({}, {"review_id": "review-b"}),
        ({}, {"artifact_sha256": ARTIFACT_B}),
        ({}, {"closure_digest": "e" * 64}),
        ({}, {"expected_release_id": RELEASE_B}),
        (
            {},
            {"source_environment": "canary", "source_release_id": RELEASE_A},
        ),
        (
            {"source_environment": "canary", "source_release_id": RELEASE_A},
            {"source_environment": None, "source_release_id": None},
        ),
    ),
    ids=(
        "draft-id",
        "draft-version",
        "environment",
        "actor",
        "review",
        "artifact",
        "closure",
        "expected-head",
        "source-null-to-value",
        "source-value-to-null",
    ),
)
def test_complete_promotion_rejects_immutable_intent_mismatch_without_changes(
    pg_admin_clean: sa.Engine,
    stored_overrides: dict[str, object],
    completion_overrides: dict[str, object],
) -> None:
    repository = standard_repository(pg_admin_clean)
    submitted = draft(state=DraftState.SUBMITTED)
    alternate = draft("draft-b", state=DraftState.SUBMITTED)
    terminal_review = review(submitted)
    alternate_review = review(alternate, review_id="review-b")
    pending = PromotionRecord(
        id="promotion-a",
        draft_id=submitted.id,
        draft_version=submitted.draft_version,
        environment="canary",
        state=PromotionState.PENDING,
        actor_id=OWNER.actor_id,
        review_id=terminal_review.id,
        artifact_sha256=submitted.artifact_sha256,
        closure_digest=terminal_review.closure_digest,
        expected_release_id=RELEASE_A,
        created_at=LATER,
        **stored_overrides,
    )
    completed = replace(
        pending,
        state=PromotionState.FAILED,
        verify_status=VerifyStatus.FAILED,
        error_code="PUBLISH_FAILED",
        completed_at=LATER + timedelta(minutes=5),
        **completion_overrides,
    )

    with repository.begin() as tx:
        tx.insert_draft(submitted)
        tx.insert_draft(alternate)
        tx.insert_review(terminal_review)
        tx.insert_review(alternate_review)
        tx.insert_promotion(pending)

    with pytest.raises(RuntimeError, match="promotion completion conflict"):
        with repository.begin() as tx:
            tx.complete_promotion(completed)

    with repository.begin() as tx:
        assert tx.promotion(pending.id) == pending


def test_repository_transaction_rolls_back_draft_and_audit_together(
    pg_admin_clean: sa.Engine,
) -> None:
    repository = standard_repository(pg_admin_clean)
    new_draft = draft(state=DraftState.DRAFT, version=1)

    with pytest.raises(RuntimeError, match="rollback probe"):
        with repository.begin() as tx:
            tx.insert_draft(new_draft)
            tx.append_audit(audit())
            raise RuntimeError("rollback probe")

    with repository.begin() as tx:
        assert tx.draft(new_draft.id) is None
        assert tx.list_audit(AuditFilters(), limit=10, before=None) == ()


def test_repository_database_enforces_draft_compare_and_swap(
    pg_admin_clean: sa.Engine,
) -> None:
    repository = standard_repository(pg_admin_clean)
    original = draft()
    with repository.begin() as tx:
        tx.insert_draft(original)

    with pytest.raises(RuntimeError, match="compare-and-swap"):
        with repository.begin() as tx:
            tx.update_draft(
                replace(original, draft_version=3, updated_at=LATER),
                expected_version=1,
            )

    with repository.begin() as tx:
        assert tx.draft(original.id) == original


def test_repository_database_enforces_one_terminal_review_per_version(
    pg_admin_clean: sa.Engine,
) -> None:
    repository = standard_repository(pg_admin_clean)
    submitted = draft(state=DraftState.SUBMITTED)
    with repository.begin() as tx:
        tx.insert_draft(submitted)
        tx.insert_review(review(submitted))

    with pytest.raises(sa.exc.IntegrityError):
        with repository.begin() as tx:
            tx.insert_review(
                review(
                    submitted,
                    review_id="review-b",
                    actor_id=REVIEWER_B.actor_id,
                    decision=ReviewDecision.REJECTED,
                )
            )

    with repository.begin() as tx:
        stored = tx.review(submitted.id, submitted.draft_version)
    assert stored is not None
    assert stored.id == "review-a"


_SEED_PRINCIPAL = "INSERT INTO admin.principals (actor_id, status) VALUES ('actor-a', 'ACTIVE')"
_SEED_BINDING = (
    "INSERT INTO admin.role_bindings (id, actor_id, role, granted_by) "
    "VALUES ('binding-a', 'actor-a', 'AUTHOR', 'actor-a')"
)


@pytest.mark.parametrize(
    ("statement", "constraint"),
    (
        pytest.param(
            "INSERT INTO admin.principals (actor_id, status) VALUES ('actor-x', 'PAUSED')",
            "ck_admin_principals_status",
            id="fixed-vocabulary-principal-status",
        ),
        pytest.param(
            "INSERT INTO admin.role_bindings (id, actor_id, role, granted_by) "
            "VALUES ('binding-x', 'actor-a', 'ADMIN', 'actor-a')",
            "ck_admin_role_bindings_role",
            id="fixed-vocabulary-role",
        ),
        pytest.param(
            "INSERT INTO admin.principals (actor_id, status) "
            "VALUES (repeat('x', 129), 'ACTIVE')",
            "ck_admin_principals_actor_id_length",
            id="identifier-length-bound",
        ),
        pytest.param(
            "INSERT INTO admin.idempotency_records "
            "(id, actor_id, operation, idempotency_key, request_hash, state) "
            "VALUES ('idem-x', 'actor-a', 'op', 'key', upper(repeat('a', 64)), 'IN_PROGRESS')",
            "ck_admin_idempotency_records_request_hash",
            id="lowercase-sha256",
        ),
        pytest.param(
            "INSERT INTO admin.audit_events "
            "(id, actor_id, action, target_type, target_id, request_id, metadata) "
            "VALUES ('audit-x', 'actor-a', 'act', 'draft', 'd-1', repeat('r', 201), '{}'::jsonb)",
            "ck_admin_audit_events_correlation_length",
            id="correlation-id-length-bound",
        ),
    ),
)
def test_admin_check_constraints_reject_violating_rows(
    pg_admin_clean: sa.Engine, statement: str, constraint: str
) -> None:
    """admin CHECK 가족(고정 어휘·식별자 길이·소문자 sha256·상관 id 길이)마다 위반 행 하나.

    compare_metadata 는 CHECK 를 비교하지 않으므로 정의 문자열 대조 대신 실제로 거부되는지로
    본다. 같은 표에 CHECK 가 여럿이라 어느 것이 발화했는지는 이름으로 식별한다.
    """

    with pg_admin_clean.begin() as conn:
        conn.execute(sa.text(_SEED_PRINCIPAL))

    with pytest.raises(sa.exc.IntegrityError) as error:
        with pg_admin_clean.begin() as conn:
            conn.execute(sa.text(statement))
    assert isinstance(error.value.orig, psycopg.errors.CheckViolation)
    assert error.value.orig.diag.constraint_name == constraint


def test_admin_principal_with_bindings_cannot_be_deleted(pg_admin_clean: sa.Engine) -> None:
    """principals 로 가는 FK 는 RESTRICT 다 — 바인딩이 남은 주체를 지우면 거부한다(CASCADE 아님)."""

    with pg_admin_clean.begin() as conn:
        conn.execute(sa.text(_SEED_PRINCIPAL))
        conn.execute(sa.text(_SEED_BINDING))

    with pytest.raises(sa.exc.IntegrityError) as error:
        with pg_admin_clean.begin() as conn:
            conn.execute(sa.text("DELETE FROM admin.principals WHERE actor_id = 'actor-a'"))
    assert isinstance(error.value.orig, psycopg.errors.ForeignKeyViolation)


def test_admin_role_binding_uniqueness_applies_only_while_active(
    pg_admin_clean: sa.Engine,
) -> None:
    """`uq_admin_role_bindings_active` — 같은 (actor, role) 의 미철회 바인딩은 하나다.

    철회된 바인딩은 자리를 비운다(partial unique `WHERE revoked_at IS NULL`).
    """

    with pg_admin_clean.begin() as conn:
        conn.execute(sa.text(_SEED_PRINCIPAL))
        conn.execute(sa.text(_SEED_BINDING))

        with pytest.raises(sa.exc.IntegrityError) as error:
            with conn.begin_nested():
                conn.execute(sa.text(_SEED_BINDING.replace("'binding-a'", "'binding-b'")))
        assert isinstance(error.value.orig, psycopg.errors.UniqueViolation)

        conn.execute(
            sa.text(
                "UPDATE admin.role_bindings SET revoked_by = 'actor-a', revoked_at = now() "
                "WHERE id = 'binding-a'"
            )
        )
        conn.execute(sa.text(_SEED_BINDING.replace("'binding-a'", "'binding-b'")))


def test_repository_claim_mutation_audit_and_completion_share_outer_transaction(
    pg_admin_clean: sa.Engine,
) -> None:
    repository = standard_repository(pg_admin_clean)
    candidate = idempotency()
    created = draft(state=DraftState.DRAFT, version=1)
    completed = replace(
        candidate,
        state="COMPLETED",
        status_code=201,
        response_body={
            "draftId": created.id,
            "draftVersion": created.draft_version,
            "state": created.state.value,
            "artifactSha256": created.artifact_sha256,
            "closureDigest": created.closure_digest,
        },
        resource_type="DRAFT",
        resource_id=created.id,
        completed_at=LATER,
    )

    with repository.begin() as tx:
        assert tx.claim_idempotency(candidate) is None
        tx.insert_draft(created)
        tx.append_audit(audit())
        tx.complete_idempotency(completed)

    with repository.begin() as tx:
        assert tx.draft(created.id) == created
        assert tx.claim_idempotency(replace(candidate, id="idem-retry")) == completed
        assert len(tx.list_audit(AuditFilters(), limit=10, before=None)) == 1


def test_repository_idempotency_outer_transaction_rolls_back_as_one_unit(
    pg_admin_clean: sa.Engine,
) -> None:
    repository = standard_repository(pg_admin_clean)
    candidate = idempotency()
    created = draft(state=DraftState.DRAFT, version=1)

    with pytest.raises(RuntimeError, match="rollback claim"):
        with repository.begin() as tx:
            assert tx.claim_idempotency(candidate) is None
            tx.insert_draft(created)
            tx.append_audit(audit())
            raise RuntimeError("rollback claim")

    with pytest.raises(RuntimeError, match="force rollback"):
        with repository.begin() as tx:
            assert tx.claim_idempotency(replace(candidate, id="idem-after-rollback")) is None
            raise RuntimeError("force rollback of probe claim")


def test_repository_lists_use_descending_created_at_and_id_keysets(
    pg_admin_clean: sa.Engine,
) -> None:
    repository = standard_repository(pg_admin_clean)
    records = (draft("draft-a"), draft("draft-b"), draft("draft-c"))
    with repository.begin() as tx:
        for record in records:
            tx.insert_draft(record)

    with repository.begin() as tx:
        first = tx.list_drafts(limit=2, before=None)
    assert [record.id for record in first] == ["draft-c", "draft-b"]

    with repository.begin() as tx:
        tx.insert_draft(draft("draft-bb"))
        second = tx.list_drafts(limit=2, before="draft-b")
    assert [record.id for record in second] == ["draft-a"]


def test_repository_principal_cursor_uses_actor_id_and_audit_filters(
    pg_admin_clean: sa.Engine,
) -> None:
    repository = PostgresAdminRepository(pg_admin_clean)
    with repository.begin() as tx:
        for actor_id in ("principal-a", "principal-b", "principal-c"):
            tx.insert_principal(principal(actor_id))
    with repository.begin() as tx:
        assert [row.actor_id for row in tx.list_principals(limit=2, before=None)] == [
            "principal-c",
            "principal-b",
        ]
        assert [row.actor_id for row in tx.list_principals(limit=2, before="principal-b")] == [
            "principal-a"
        ]

    repository = standard_repository(pg_admin_clean)
    with repository.begin() as tx:
        tx.append_audit(audit(audit_id="audit-a", actor_id=AUTHOR.actor_id))
        tx.append_audit(
            audit(
                audit_id="audit-b",
                actor_id=OWNER.actor_id,
                target_id="draft-b",
                created_at=LATER,
            )
        )
    with repository.begin() as tx:
        filtered = tx.list_audit(
            AuditFilters(actor_id=OWNER.actor_id, target_id="draft-b"),
            limit=10,
            before=None,
        )
    assert [event.id for event in filtered] == ["audit-b"]


def test_concurrent_same_request_replays_one_committed_mutation(
    pg_admin_clean: sa.Engine,
) -> None:
    repository = standard_repository(pg_admin_clean)
    service = DraftService(GatedRepository(repository, TransactionStartGate()), clock=lambda: NOW)
    command = CreateDraft(
        artifact_uri="artifact://same.tar",
        artifact_sha256=ARTIFACT_A,
        quest_revision="character-a-quest-r1",
        release_notes="same request",
    )

    results = concurrent_results(
        lambda: service.create(actor=AUTHOR, command=command),
        lambda: service.create(actor=AUTHOR, command=command),
    )

    assert all(isinstance(result, DraftMutationResult) for result in results)
    assert results[0] == results[1]
    with repository.begin() as tx:
        assert len(tx.list_drafts(limit=10, before=None)) == 1
        assert len(tx.list_audit(AuditFilters(), limit=10, before=None)) == 1


def test_concurrent_different_request_hashes_select_one_idempotency_winner(
    pg_admin_clean: sa.Engine,
) -> None:
    repository = standard_repository(pg_admin_clean)
    service = DraftService(GatedRepository(repository, TransactionStartGate()), clock=lambda: NOW)

    def create(notes: str) -> object:
        return service.create(
            actor=AUTHOR,
            command=CreateDraft(
                artifact_uri="artifact://pack.tar",
                artifact_sha256=ARTIFACT_A,
                quest_revision="character-a-quest-r1",
                release_notes=notes,
            ),
        )

    results = concurrent_results(lambda: create("left"), lambda: create("right"))

    assert sum(isinstance(result, DraftMutationResult) for result in results) == 1
    conflicts = [result for result in results if isinstance(result, AdminConflict)]
    assert [conflict.code for conflict in conflicts] == ["IDEMPOTENCY_KEY_REUSED"]
    with repository.begin() as tx:
        assert len(tx.list_drafts(limit=10, before=None)) == 1
        assert len(tx.list_audit(AuditFilters(), limit=10, before=None)) == 1


def test_concurrent_draft_updates_allow_one_database_serialized_cas_winner(
    pg_admin_clean: sa.Engine,
) -> None:
    repository = standard_repository(pg_admin_clean)
    original = draft()
    with repository.begin() as tx:
        tx.insert_draft(original)
    service = DraftService(GatedRepository(repository, TransactionStartGate()), clock=lambda: LATER)

    def update(side: str, digest: str) -> object:
        return service.update(
            actor=actor(AUTHOR.actor_id, AdminRole.AUTHOR, key=f"update-{side}"),
            command=UpdateDraft(
                draft_id=original.id,
                expected_draft_version=original.draft_version,
                artifact_uri=f"artifact://{side}.tar",
                artifact_sha256=digest,
                quest_revision=f"character-{side}-quest-r1",
            ),
        )

    results = concurrent_results(
        lambda: update("left", ARTIFACT_A),
        lambda: update("right", ARTIFACT_B),
    )

    assert sum(isinstance(result, DraftMutationResult) for result in results) == 1
    conflicts = [result for result in results if isinstance(result, AdminConflict)]
    assert [conflict.code for conflict in conflicts] == ["DRAFT_VERSION_CONFLICT"]
    with repository.begin() as tx:
        assert tx.draft(original.id).draft_version == 3  # type: ignore[union-attr]
        assert len(tx.list_audit(AuditFilters(action="DRAFT_UPDATED"), limit=10, before=None)) == 1


def test_concurrent_terminal_reviews_allow_one_database_serialized_winner(
    pg_admin_clean: sa.Engine,
) -> None:
    repository = standard_repository(pg_admin_clean)
    submitted = draft(state=DraftState.SUBMITTED)
    with repository.begin() as tx:
        tx.insert_draft(submitted)
    service = ReviewService(
        GatedRepository(repository, TransactionStartGate()),
        clock=lambda: LATER,
    )

    def decide(
        reviewer: ActorContext,
        decision: ReviewDecision,
        key: str,
    ) -> object:
        return service.review(
            actor=replace(reviewer, idempotency_key=key),
            command=ReviewDraft(
                draft_id=submitted.id,
                draft_version=submitted.draft_version,
                decision=decision,
                reason="concurrent terminal review",
            ),
        )

    results = concurrent_results(
        lambda: decide(REVIEWER_A, ReviewDecision.APPROVED, "review-left"),
        lambda: decide(REVIEWER_B, ReviewDecision.REJECTED, "review-right"),
    )

    assert sum(isinstance(result, DraftMutationResult) for result in results) == 1
    conflicts = [result for result in results if isinstance(result, AdminConflict)]
    assert [conflict.code for conflict in conflicts] == ["DRAFT_STATE_CONFLICT"]
    with repository.begin() as tx:
        stored = tx.review(submitted.id, submitted.draft_version)
        assert stored is not None
        assert len(tx.list_audit(AuditFilters(), limit=10, before=None)) == 1


@pytest.mark.parametrize(
    ("left_action", "right_action"),
    (
        ("revoke", "revoke"),
        ("deactivate", "deactivate"),
        ("revoke", "deactivate"),
        ("deactivate", "revoke"),
    ),
)
def test_concurrent_owner_removals_lock_shared_owner_set_and_leave_one_active(
    pg_admin_clean: sa.Engine,
    left_action: str,
    right_action: str,
) -> None:
    repository = PostgresAdminRepository(pg_admin_clean)
    seed_principals(
        repository,
        (principal(OWNER.actor_id), frozenset({AdminRole.OWNER})),
        (principal("owner-left"), frozenset({AdminRole.OWNER})),
        (principal("owner-right"), frozenset({AdminRole.OWNER})),
    )
    service = RbacService(GatedRepository(repository, TransactionStartGate()), clock=lambda: LATER)

    def remove(action: str, target: str, key: str) -> object:
        admin_actor = replace(OWNER, idempotency_key=key)
        if action == "revoke":
            return service.revoke(
                actor=admin_actor,
                command=ChangeRole(
                    actor_id=target,
                    role=AdminRole.OWNER,
                    reason="owner rotation",
                ),
            )
        return service.deactivate(
            actor=admin_actor,
            command=ChangePrincipalStatus(
                actor_id=target,
                status=PrincipalStatus.INACTIVE,
                reason="owner rotation",
            ),
        )

    results = concurrent_results(
        lambda: remove(left_action, "owner-left", "remove-left"),
        lambda: remove(right_action, "owner-right", "remove-right"),
    )

    assert all(
        isinstance(result, (RoleChangeResult, PrincipalStatusResult)) for result in results
    ), results
    with repository.begin() as tx:
        assert tx.count_active_owners() == 1


@pytest.mark.parametrize(
    ("left_action", "right_action"),
    (
        ("revoke", "revoke"),
        ("deactivate", "deactivate"),
        ("revoke", "deactivate"),
        ("deactivate", "revoke"),
    ),
)
def test_concurrent_removal_of_the_only_two_owners_has_one_bounded_conflict(
    pg_admin_clean: sa.Engine,
    left_action: str,
    right_action: str,
) -> None:
    seed_repository = PostgresAdminRepository(pg_admin_clean)
    seed_principals(
        seed_repository,
        (principal("owner-left"), frozenset({AdminRole.OWNER})),
        (principal("owner-right"), frozenset({AdminRole.OWNER})),
    )
    lock_gate = _OwnerLockBoundaryGate()
    repository = _OwnerLockBoundaryRepository(pg_admin_clean, lock_gate)
    service = RbacService(repository, clock=lambda: LATER)

    def remove(action: str, target: str, key: str) -> object:
        admin_actor = actor("owner-left", AdminRole.OWNER, key=key)
        if action == "revoke":
            return service.revoke(
                actor=admin_actor,
                command=ChangeRole(
                    actor_id=target,
                    role=AdminRole.OWNER,
                    reason="owner rotation",
                ),
            )
        return service.deactivate(
            actor=admin_actor,
            command=ChangePrincipalStatus(
                actor_id=target,
                status=PrincipalStatus.INACTIVE,
                reason="owner rotation",
            ),
        )

    results = concurrent_results(
        lambda: remove(left_action, "owner-left", "remove-left"),
        lambda: remove(right_action, "owner-right", "remove-right"),
    )

    assert lock_gate.arrivals == 2, results
    assert (
        sum(isinstance(result, (RoleChangeResult, PrincipalStatusResult)) for result in results)
        == 1
    )
    conflicts = [result for result in results if isinstance(result, AdminConflict)]
    assert [conflict.code for conflict in conflicts] == ["LAST_ACTIVE_OWNER_CONFLICT"], results
    with repository.begin() as tx:
        assert tx.count_active_owners() == 1
