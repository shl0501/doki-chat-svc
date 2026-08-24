"""SQLAlchemy Core repository for durable Admin control-plane workflow state."""

from __future__ import annotations

import hashlib
from collections.abc import Iterator, Mapping
from contextlib import contextmanager

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Connection, RowMapping
from sqlalchemy.pool import QueuePool

from relationship_quest_chat.adapters.storage.postgres import admin_schema as schema
from relationship_quest_chat.domain.admin_control_plane import (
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

_PUBLICATION_POOL_TIMEOUT_SECONDS = 30.0


def _json_value(value: object) -> object:
    if isinstance(value, Mapping):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_json_value(item) for item in value]
    return value


def _principal(row: RowMapping) -> Principal:
    return Principal(
        actor_id=row["actor_id"],
        status=PrincipalStatus(row["status"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _role_binding(row: RowMapping) -> RoleBinding:
    return RoleBinding(
        id=row["id"],
        actor_id=row["actor_id"],
        role=AdminRole(row["role"]),
        granted_by=row["granted_by"],
        granted_at=row["granted_at"],
        revoked_by=row["revoked_by"],
        revoked_at=row["revoked_at"],
    )


def _draft(row: RowMapping) -> DraftRecord:
    return DraftRecord(
        id=row["id"],
        state=DraftState(row["state"]),
        draft_version=row["draft_version"],
        artifact_uri=row["artifact_uri"],
        artifact_sha256=row["artifact_sha256"],
        quest_revision=row["quest_revision"],
        closure_digest=row["closure_digest"],
        closure_report=row["closure_report"],
        release_notes=row["release_notes"],
        created_by=row["created_by"],
        submitted_by=row["submitted_by"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        validated_at=row["validated_at"],
        submitted_at=row["submitted_at"],
    )


def _review(row: RowMapping) -> ReviewRecord:
    return ReviewRecord(
        id=row["id"],
        draft_id=row["draft_id"],
        draft_version=row["draft_version"],
        decision=ReviewDecision(row["decision"]),
        actor_id=row["actor_id"],
        artifact_sha256=row["artifact_sha256"],
        closure_digest=row["closure_digest"],
        reason=row["reason"],
        created_at=row["created_at"],
    )


def _promotion(row: RowMapping) -> PromotionRecord:
    verify_status = row["verify_status"]
    return PromotionRecord(
        id=row["id"],
        draft_id=row["draft_id"],
        draft_version=row["draft_version"],
        environment=row["environment"],
        state=PromotionState(row["state"]),
        actor_id=row["actor_id"],
        review_id=row["review_id"],
        artifact_sha256=row["artifact_sha256"],
        closure_digest=row["closure_digest"],
        expected_release_id=row["expected_release_id"],
        source_environment=row["source_environment"],
        source_release_id=row["source_release_id"],
        target_release_id=row["target_release_id"],
        verify_status=VerifyStatus(verify_status) if verify_status is not None else None,
        error_code=row["error_code"],
        created_at=row["created_at"],
        completed_at=row["completed_at"],
    )


def _idempotency(row: RowMapping) -> IdempotencyRecord:
    return IdempotencyRecord(
        id=row["id"],
        actor_id=row["actor_id"],
        operation=row["operation"],
        idempotency_key=row["idempotency_key"],
        request_hash=row["request_hash"],
        state=row["state"],
        status_code=row["status_code"],
        response_body=row["response_body"],
        resource_type=row["resource_type"],
        resource_id=row["resource_id"],
        created_at=row["created_at"],
        completed_at=row["completed_at"],
    )


def _audit(row: RowMapping) -> AuditEvent:
    return AuditEvent(
        id=row["id"],
        actor_id=row["actor_id"],
        action=row["action"],
        target_type=row["target_type"],
        target_id=row["target_id"],
        request_id=row["request_id"],
        idempotency_key=row["idempotency_key"],
        metadata=row["metadata"],
        created_at=row["created_at"],
    )


def _publication_engine_from(source: sa.Engine) -> sa.Engine:
    """Build a single-connection engine without reconstructing connection policy.

    SQLAlchemy 2.x stores its URL plus fully merged ``connect_args``/dialect policy in
    the source pool creator. There is no public API that exports those inputs again.
    Retaining this tested callable is therefore safer than rebuilding from a URL and
    silently dropping TLS, timeout, or session options. The isolated QueuePool owns
    one reusable connection, permits no overflow, and remains independent when either
    engine is disposed. Its bounded checkout wait serializes one promotion session per
    Admin process without creating a connection for each waiter.
    """

    creator = getattr(source.pool, "_creator", None)
    if not callable(creator):
        raise RuntimeError("source engine connection policy is unavailable")
    pool = QueuePool(
        creator=creator,
        pool_size=1,
        max_overflow=0,
        timeout=_PUBLICATION_POOL_TIMEOUT_SECONDS,
        dialect=source.dialect,
    )
    return sa.Engine(
        pool,
        source.dialect,
        source.url,
        logging_name=source.logging_name,
        echo=source.echo,
        execution_options=source.get_execution_options(),
        hide_parameters=source.hide_parameters,
    )


class PostgresAdminRepository:
    def __init__(self, engine: sa.Engine) -> None:
        self._engine = engine
        self._publication_engine = _publication_engine_from(engine)

    def dispose(self) -> None:
        """Dispose the repository-owned publication-session engine."""

        self._publication_engine.dispose()

    @contextmanager
    def begin(self) -> Iterator[PostgresAdminTransaction]:
        with self._engine.begin() as connection:
            yield PostgresAdminTransaction(connection)

    @contextmanager
    def publication_session(self, promotion_id: str) -> Iterator[PostgresPublicationSession]:
        lock_key = int.from_bytes(
            hashlib.sha256(f"admin-promotion:{promotion_id}".encode()).digest()[:8],
            byteorder="big",
            signed=True,
        )
        connection = self._publication_engine.connect()
        acquired = False
        cleanup_failed = False
        try:
            connection.execute(
                sa.text("SELECT pg_advisory_lock(:lock_key)"),
                {"lock_key": lock_key},
            ).scalar_one()
            acquired = True
            try:
                connection.commit()
            except BaseException:
                cleanup_failed = True
                raise
            yield PostgresPublicationSession(connection)
        finally:
            try:
                try:
                    if connection.in_transaction():
                        connection.rollback()
                except BaseException:
                    cleanup_failed = True
                if acquired:
                    try:
                        unlocked = connection.execute(
                            sa.text("SELECT pg_advisory_unlock(:lock_key)"),
                            {"lock_key": lock_key},
                        ).scalar_one()
                        if unlocked is not True:
                            cleanup_failed = True
                        connection.commit()
                    except BaseException:
                        cleanup_failed = True
            finally:
                try:
                    if cleanup_failed:
                        connection.invalidate()
                finally:
                    connection.close()


class PostgresPublicationSession:
    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    @contextmanager
    def begin(self) -> Iterator[PostgresAdminTransaction]:
        with self._connection.begin():
            yield PostgresAdminTransaction(self._connection)


class PostgresAdminTransaction:
    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    def _lock_active_owner_set(self) -> int:
        rows = self._connection.execute(
            sa.select(schema.principals.c.actor_id, schema.role_bindings.c.id)
            .select_from(
                schema.principals.join(
                    schema.role_bindings,
                    schema.role_bindings.c.actor_id == schema.principals.c.actor_id,
                )
            )
            .where(
                schema.principals.c.status == PrincipalStatus.ACTIVE.value,
                schema.role_bindings.c.role == AdminRole.OWNER.value,
                schema.role_bindings.c.revoked_at.is_(None),
            )
            .order_by(schema.principals.c.actor_id, schema.role_bindings.c.id)
            .with_for_update(
                of=(schema.principals, schema.role_bindings),
                key_share=True,
            )
        ).all()
        return len(rows)

    def principal(self, actor_id: str, *, for_update: bool = False) -> Principal | None:
        if for_update:
            self._lock_active_owner_set()
        query = sa.select(schema.principals).where(schema.principals.c.actor_id == actor_id)
        if for_update:
            query = query.with_for_update(key_share=True)
        row = self._connection.execute(query).mappings().one_or_none()
        return _principal(row) if row is not None else None

    def active_roles(self, actor_id: str) -> frozenset[AdminRole]:
        rows = self._connection.execute(
            sa.select(schema.role_bindings.c.role)
            .select_from(
                schema.role_bindings.join(
                    schema.principals,
                    schema.principals.c.actor_id == schema.role_bindings.c.actor_id,
                )
            )
            .where(
                schema.role_bindings.c.actor_id == actor_id,
                schema.role_bindings.c.revoked_at.is_(None),
                schema.principals.c.status == PrincipalStatus.ACTIVE.value,
            )
        ).scalars()
        return frozenset(AdminRole(role) for role in rows)

    def insert_principal(self, principal: Principal) -> None:
        self._connection.execute(
            sa.insert(schema.principals).values(
                actor_id=principal.actor_id,
                status=principal.status.value,
                created_at=principal.created_at,
                updated_at=principal.updated_at,
            )
        )

    def update_principal(self, principal: Principal) -> None:
        result = self._connection.execute(
            sa.update(schema.principals)
            .where(schema.principals.c.actor_id == principal.actor_id)
            .values(status=principal.status.value, updated_at=principal.updated_at)
        )
        if result.rowcount != 1:
            raise RuntimeError("principal does not exist")

    def active_role_binding(
        self,
        actor_id: str,
        role: AdminRole,
        *,
        for_update: bool = False,
    ) -> RoleBinding | None:
        if for_update:
            self._lock_active_owner_set()
        query = sa.select(schema.role_bindings).where(
            schema.role_bindings.c.actor_id == actor_id,
            schema.role_bindings.c.role == role.value,
            schema.role_bindings.c.revoked_at.is_(None),
        )
        if for_update:
            query = query.with_for_update(key_share=True)
        row = self._connection.execute(query).mappings().one_or_none()
        return _role_binding(row) if row is not None else None

    def insert_role_binding(self, binding: RoleBinding) -> None:
        self._connection.execute(
            sa.insert(schema.role_bindings).values(
                id=binding.id,
                actor_id=binding.actor_id,
                role=binding.role.value,
                granted_by=binding.granted_by,
                granted_at=binding.granted_at,
                revoked_by=binding.revoked_by,
                revoked_at=binding.revoked_at,
            )
        )

    def revoke_role_binding(self, binding: RoleBinding) -> None:
        result = self._connection.execute(
            sa.update(schema.role_bindings)
            .where(
                schema.role_bindings.c.id == binding.id,
                schema.role_bindings.c.revoked_at.is_(None),
            )
            .values(revoked_by=binding.revoked_by, revoked_at=binding.revoked_at)
        )
        if result.rowcount != 1:
            raise RuntimeError("active role binding does not exist")

    def count_principals(self, *, for_update: bool = False) -> int:
        if for_update:
            self._connection.execute(
                sa.text("LOCK TABLE admin.principals IN SHARE ROW EXCLUSIVE MODE")
            )
        return int(
            self._connection.execute(
                sa.select(sa.func.count()).select_from(schema.principals)
            ).scalar_one()
        )

    def count_active_owners(self, *, for_update: bool = False) -> int:
        if for_update:
            return self._lock_active_owner_set()
        return int(
            self._connection.execute(
                sa.select(sa.func.count())
                .select_from(
                    schema.principals.join(
                        schema.role_bindings,
                        schema.role_bindings.c.actor_id == schema.principals.c.actor_id,
                    )
                )
                .where(
                    schema.principals.c.status == PrincipalStatus.ACTIVE.value,
                    schema.role_bindings.c.role == AdminRole.OWNER.value,
                    schema.role_bindings.c.revoked_at.is_(None),
                )
            ).scalar_one()
        )

    def draft(self, draft_id: str, *, for_update: bool = False) -> DraftRecord | None:
        query = sa.select(schema.content_drafts).where(schema.content_drafts.c.id == draft_id)
        if for_update:
            query = query.with_for_update()
        row = self._connection.execute(query).mappings().one_or_none()
        return _draft(row) if row is not None else None

    def insert_draft(self, draft: DraftRecord) -> None:
        self._connection.execute(sa.insert(schema.content_drafts).values(self._draft_values(draft)))

    @staticmethod
    def _draft_values(draft: DraftRecord) -> dict[str, object]:
        return {
            "id": draft.id,
            "state": draft.state.value,
            "draft_version": draft.draft_version,
            "artifact_uri": draft.artifact_uri,
            "artifact_sha256": draft.artifact_sha256,
            "quest_revision": draft.quest_revision,
            "closure_digest": draft.closure_digest,
            "closure_report": _json_value(draft.closure_report),
            "release_notes": draft.release_notes,
            "created_by": draft.created_by,
            "submitted_by": draft.submitted_by,
            "created_at": draft.created_at,
            "updated_at": draft.updated_at,
            "validated_at": draft.validated_at,
            "submitted_at": draft.submitted_at,
        }

    def update_draft(self, draft: DraftRecord, *, expected_version: int) -> None:
        values = self._draft_values(draft)
        values.pop("id")
        result = self._connection.execute(
            sa.update(schema.content_drafts)
            .where(
                schema.content_drafts.c.id == draft.id,
                schema.content_drafts.c.draft_version == expected_version,
            )
            .values(values)
        )
        if result.rowcount != 1:
            raise RuntimeError("draft compare-and-swap failed")

    def review(self, draft_id: str, draft_version: int) -> ReviewRecord | None:
        row = (
            self._connection.execute(
                sa.select(schema.draft_reviews).where(
                    schema.draft_reviews.c.draft_id == draft_id,
                    schema.draft_reviews.c.draft_version == draft_version,
                )
            )
            .mappings()
            .one_or_none()
        )
        return _review(row) if row is not None else None

    def insert_review(self, review: ReviewRecord) -> None:
        self._connection.execute(
            sa.insert(schema.draft_reviews).values(
                id=review.id,
                draft_id=review.draft_id,
                draft_version=review.draft_version,
                decision=review.decision.value,
                actor_id=review.actor_id,
                artifact_sha256=review.artifact_sha256,
                closure_digest=review.closure_digest,
                reason=review.reason,
                created_at=review.created_at,
            )
        )

    def promotion(
        self,
        promotion_id: str,
        *,
        for_update: bool = False,
    ) -> PromotionRecord | None:
        query = sa.select(schema.environment_promotions).where(
            schema.environment_promotions.c.id == promotion_id
        )
        if for_update:
            query = query.with_for_update()
        row = self._connection.execute(query).mappings().one_or_none()
        return _promotion(row) if row is not None else None

    @staticmethod
    def _promotion_values(promotion: PromotionRecord) -> dict[str, object]:
        return {
            "id": promotion.id,
            "draft_id": promotion.draft_id,
            "draft_version": promotion.draft_version,
            "environment": promotion.environment,
            "state": promotion.state.value,
            "actor_id": promotion.actor_id,
            "review_id": promotion.review_id,
            "artifact_sha256": promotion.artifact_sha256,
            "closure_digest": promotion.closure_digest,
            "expected_release_id": promotion.expected_release_id,
            "source_environment": promotion.source_environment,
            "source_release_id": promotion.source_release_id,
            "target_release_id": promotion.target_release_id,
            "verify_status": (
                promotion.verify_status.value if promotion.verify_status is not None else None
            ),
            "error_code": promotion.error_code,
            "created_at": promotion.created_at,
            "completed_at": promotion.completed_at,
        }

    def insert_promotion(self, promotion: PromotionRecord) -> None:
        self._connection.execute(
            sa.insert(schema.environment_promotions).values(self._promotion_values(promotion))
        )

    def complete_promotion(self, promotion: PromotionRecord) -> None:
        if promotion.state is PromotionState.PENDING or promotion.completed_at is None:
            raise RuntimeError("promotion completion must be terminal")
        result = self._connection.execute(
            sa.update(schema.environment_promotions)
            .where(
                schema.environment_promotions.c.id == promotion.id,
                schema.environment_promotions.c.state == PromotionState.PENDING.value,
                schema.environment_promotions.c.draft_id == promotion.draft_id,
                schema.environment_promotions.c.draft_version == promotion.draft_version,
                schema.environment_promotions.c.environment == promotion.environment,
                schema.environment_promotions.c.actor_id == promotion.actor_id,
                schema.environment_promotions.c.review_id == promotion.review_id,
                schema.environment_promotions.c.artifact_sha256 == promotion.artifact_sha256,
                schema.environment_promotions.c.closure_digest == promotion.closure_digest,
                schema.environment_promotions.c.expected_release_id
                == promotion.expected_release_id,
                schema.environment_promotions.c.source_environment.is_not_distinct_from(
                    promotion.source_environment
                ),
                schema.environment_promotions.c.source_release_id.is_not_distinct_from(
                    promotion.source_release_id
                ),
            )
            .values(
                state=promotion.state.value,
                target_release_id=promotion.target_release_id,
                verify_status=(
                    promotion.verify_status.value if promotion.verify_status is not None else None
                ),
                error_code=promotion.error_code,
                completed_at=promotion.completed_at,
            )
        )
        if result.rowcount != 1:
            raise RuntimeError("promotion completion conflict")

    def list_drafts(self, *, limit: int, before: str | None) -> tuple[DraftRecord, ...]:
        rows = self._page(
            schema.content_drafts,
            id_column=schema.content_drafts.c.id,
            limit=limit,
            before=before,
        )
        return tuple(_draft(row) for row in rows)

    def list_promotions(
        self,
        *,
        limit: int,
        before: str | None,
    ) -> tuple[PromotionRecord, ...]:
        rows = self._page(
            schema.environment_promotions,
            id_column=schema.environment_promotions.c.id,
            limit=limit,
            before=before,
        )
        return tuple(_promotion(row) for row in rows)

    def list_principals(self, *, limit: int, before: str | None) -> tuple[Principal, ...]:
        rows = self._page(
            schema.principals,
            id_column=schema.principals.c.actor_id,
            limit=limit,
            before=before,
        )
        return tuple(_principal(row) for row in rows)

    def list_audit(
        self,
        filters: AuditFilters,
        *,
        limit: int,
        before: str | None,
    ) -> tuple[AuditEvent, ...]:
        conditions = []
        for column, value in (
            (schema.audit_events.c.actor_id, filters.actor_id),
            (schema.audit_events.c.action, filters.action),
            (schema.audit_events.c.target_type, filters.target_type),
            (schema.audit_events.c.target_id, filters.target_id),
        ):
            if value is not None:
                conditions.append(column == value)
        rows = self._page(
            schema.audit_events,
            id_column=schema.audit_events.c.id,
            limit=limit,
            before=before,
            conditions=conditions,
        )
        return tuple(_audit(row) for row in rows)

    def _page(
        self,
        table: sa.Table,
        *,
        id_column: sa.Column,
        limit: int,
        before: str | None,
        conditions: list[sa.ColumnElement[bool]] | None = None,
    ) -> tuple[RowMapping, ...]:
        if not 1 <= limit <= 101:
            raise ValueError("limit must be between 1 and 101")
        query = sa.select(table)
        if conditions:
            query = query.where(*conditions)
        if before is not None:
            cursor_time = sa.select(table.c.created_at).where(id_column == before).scalar_subquery()
            query = query.where(
                sa.tuple_(table.c.created_at, id_column)
                < sa.tuple_(cursor_time, sa.literal(before))
            )
        query = query.order_by(table.c.created_at.desc(), id_column.desc()).limit(limit)
        return tuple(self._connection.execute(query).mappings())

    def claim_idempotency(self, record: IdempotencyRecord) -> IdempotencyRecord | None:
        table = schema.idempotency_records
        inserted = self._connection.execute(
            pg_insert(table)
            .values(
                id=record.id,
                actor_id=record.actor_id,
                operation=record.operation,
                idempotency_key=record.idempotency_key,
                request_hash=record.request_hash,
                state=record.state,
                status_code=record.status_code,
                response_body=_json_value(record.response_body),
                resource_type=record.resource_type,
                resource_id=record.resource_id,
                created_at=record.created_at,
                completed_at=record.completed_at,
            )
            .on_conflict_do_nothing(
                index_elements=[
                    table.c.actor_id,
                    table.c.operation,
                    table.c.idempotency_key,
                ]
            )
            .returning(table.c.id)
        ).scalar_one_or_none()
        if inserted is not None:
            return None
        winner = (
            self._connection.execute(
                sa.select(table)
                .where(
                    table.c.actor_id == record.actor_id,
                    table.c.operation == record.operation,
                    table.c.idempotency_key == record.idempotency_key,
                )
                .with_for_update()
            )
            .mappings()
            .one()
        )
        return _idempotency(winner)

    def complete_idempotency(self, record: IdempotencyRecord) -> None:
        result = self._connection.execute(
            sa.update(schema.idempotency_records)
            .where(
                schema.idempotency_records.c.id == record.id,
                schema.idempotency_records.c.actor_id == record.actor_id,
                schema.idempotency_records.c.operation == record.operation,
                schema.idempotency_records.c.idempotency_key == record.idempotency_key,
                schema.idempotency_records.c.request_hash == record.request_hash,
                schema.idempotency_records.c.state == "IN_PROGRESS",
            )
            .values(
                state=record.state,
                status_code=record.status_code,
                response_body=_json_value(record.response_body),
                resource_type=record.resource_type,
                resource_id=record.resource_id,
                completed_at=record.completed_at,
            )
        )
        if result.rowcount != 1:
            raise RuntimeError("idempotency record is not in progress")

    def append_audit(self, event: AuditEvent) -> None:
        self._connection.execute(
            sa.insert(schema.audit_events).values(
                id=event.id,
                actor_id=event.actor_id,
                action=event.action,
                target_type=event.target_type,
                target_id=event.target_id,
                request_id=event.request_id,
                idempotency_key=event.idempotency_key,
                metadata=_json_value(event.metadata),
                created_at=event.created_at,
            )
        )

    def promotion_publication_started(self, promotion_id: str) -> bool:
        return (
            self._connection.execute(
                sa.select(sa.literal(True))
                .select_from(schema.audit_events)
                .where(
                    schema.audit_events.c.action == "PROMOTION_PUBLICATION_STARTED",
                    schema.audit_events.c.target_type == "PROMOTION",
                    schema.audit_events.c.target_id == promotion_id,
                )
                .limit(1)
            ).scalar_one_or_none()
            is True
        )


__all__ = ["PostgresAdminRepository"]
