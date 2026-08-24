"""Bounded, opaque-cursor reads for Admin control-plane summaries."""

from __future__ import annotations

import base64
import binascii
import json
import re
from dataclasses import dataclass
from datetime import datetime

from relationship_quest_chat.application.admin.authorization import require_role
from relationship_quest_chat.application.admin.errors import (
    AdminInputInvalid,
    AdminNotFound,
)
from relationship_quest_chat.domain.admin_control_plane import (
    ActorContext,
    AdminRole,
    AuditEvent,
    AuditFilters,
    DraftRecord,
    DraftState,
    Principal,
    PromotionRecord,
)
from relationship_quest_chat.ports.admin_control_plane import AdminRepository

_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")


@dataclass(frozen=True, slots=True)
class AdminPage[T]:
    items: tuple[T, ...]
    next_cursor: str | None


@dataclass(frozen=True, slots=True)
class DraftSummary:
    id: str
    state: DraftState
    draft_version: int
    artifact_sha256: str
    quest_revision: str
    created_by: str
    created_at: datetime
    updated_at: datetime
    closure_digest: str | None = None
    submitted_by: str | None = None
    validated_at: datetime | None = None
    submitted_at: datetime | None = None

    @classmethod
    def from_record(cls, draft: DraftRecord) -> DraftSummary:
        return cls(
            id=draft.id,
            state=draft.state,
            draft_version=draft.draft_version,
            artifact_sha256=draft.artifact_sha256,
            quest_revision=draft.quest_revision,
            created_by=draft.created_by,
            created_at=draft.created_at,
            updated_at=draft.updated_at,
            closure_digest=draft.closure_digest,
            submitted_by=draft.submitted_by,
            validated_at=draft.validated_at,
            submitted_at=draft.submitted_at,
        )


def _limit(value: object) -> int:
    if type(value) is not int or not 1 <= value <= 100:
        raise AdminInputInvalid(code="ADMIN_INPUT_INVALID")
    return value


def _encode_cursor(kind: str, before: str) -> str:
    payload = json.dumps(
        {"kind": kind, "before": before},
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def _decode_cursor(cursor: str | None, *, kind: str) -> str | None:
    if cursor is None:
        return None
    try:
        if not isinstance(cursor, str) or not 1 <= len(cursor) <= 512:
            raise ValueError
        padded = cursor + "=" * (-len(cursor) % 4)
        decoded = base64.b64decode(padded, altchars=b"-_", validate=True)
        value = json.loads(decoded.decode("utf-8"))
        if (
            type(value) is not dict
            or set(value) != {"kind", "before"}
            or value["kind"] != kind
            or not isinstance(value["before"], str)
            or _IDENTIFIER.fullmatch(value["before"]) is None
        ):
            raise ValueError
        return value["before"]
    except (binascii.Error, UnicodeDecodeError, ValueError, json.JSONDecodeError) as error:
        raise AdminInputInvalid(code="ADMIN_INPUT_INVALID") from error


def _page[T](records: tuple[T, ...], *, limit: int, kind: str) -> AdminPage[T]:
    has_more = len(records) > limit
    items = records[:limit]
    next_cursor = _encode_cursor(kind, _record_id(items[-1])) if has_more and items else None
    return AdminPage(items=items, next_cursor=next_cursor)


def _record_id(record: object) -> str:
    if isinstance(record, Principal):
        return record.actor_id
    return record.id  # type: ignore[attr-defined]


class AdminQueryService:
    def __init__(self, repository: AdminRepository) -> None:
        self._repository = repository

    def get_draft(self, *, actor: ActorContext, draft_id: str) -> DraftSummary:
        with self._repository.begin() as tx:
            draft = tx.draft(draft_id)
        if draft is None:
            raise AdminNotFound(code="DRAFT_NOT_FOUND")
        return DraftSummary.from_record(draft)

    def get_promotion(
        self,
        *,
        actor: ActorContext,
        promotion_id: str,
    ) -> PromotionRecord:
        with self._repository.begin() as tx:
            promotion = tx.promotion(promotion_id)
        if promotion is None:
            raise AdminNotFound(code="PROMOTION_NOT_FOUND")
        return promotion

    def list_drafts(
        self,
        *,
        actor: ActorContext,
        limit: int = 20,
        before: str | None = None,
    ) -> AdminPage[DraftSummary]:
        bounded_limit = _limit(limit)
        decoded = _decode_cursor(before, kind="drafts")
        with self._repository.begin() as tx:
            records = tx.list_drafts(limit=bounded_limit + 1, before=decoded)
        page = _page(records, limit=bounded_limit, kind="drafts")
        return AdminPage(
            items=tuple(DraftSummary.from_record(record) for record in page.items),
            next_cursor=page.next_cursor,
        )

    def list_promotions(
        self,
        *,
        actor: ActorContext,
        limit: int = 20,
        before: str | None = None,
    ) -> AdminPage[PromotionRecord]:
        bounded_limit = _limit(limit)
        decoded = _decode_cursor(before, kind="promotions")
        with self._repository.begin() as tx:
            records = tx.list_promotions(limit=bounded_limit + 1, before=decoded)
        return _page(records, limit=bounded_limit, kind="promotions")

    def list_principals(
        self,
        *,
        actor: ActorContext,
        limit: int = 20,
        before: str | None = None,
    ) -> AdminPage[Principal]:
        require_role(actor.roles, AdminRole.OWNER)
        bounded_limit = _limit(limit)
        decoded = _decode_cursor(before, kind="principals")
        with self._repository.begin() as tx:
            records = tx.list_principals(limit=bounded_limit + 1, before=decoded)
        return _page(records, limit=bounded_limit, kind="principals")

    def list_audit(
        self,
        *,
        actor: ActorContext,
        filters: AuditFilters,
        limit: int = 20,
        before: str | None = None,
    ) -> AdminPage[AuditEvent]:
        require_role(actor.roles, AdminRole.OWNER)
        bounded_limit = _limit(limit)
        decoded = _decode_cursor(before, kind="audit")
        with self._repository.begin() as tx:
            records = tx.list_audit(filters, limit=bounded_limit + 1, before=decoded)
        return _page(records, limit=bounded_limit, kind="audit")


__all__ = ["AdminPage", "AdminQueryService", "DraftSummary"]
