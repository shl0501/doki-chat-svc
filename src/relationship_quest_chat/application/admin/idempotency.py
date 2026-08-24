"""Canonical Admin request fingerprints and strict transactional replay handling."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime

from relationship_quest_chat.application.admin.errors import AdminConflict, AdminInputInvalid
from relationship_quest_chat.domain.admin_control_plane import (
    ActorContext,
    IdempotencyRecord,
    SafeJsonObject,
)
from relationship_quest_chat.ports.admin_control_plane import AdminTransaction

IdFactory = Callable[[str], str]


@dataclass(frozen=True, slots=True)
class IdempotencyAttempt:
    record: IdempotencyRecord
    replay: SafeJsonObject | None = None


def request_fingerprint(
    operation: str,
    actor_id: str,
    target: str,
    payload: Mapping[str, object],
) -> str:
    encoded = json.dumps(
        {
            "operation": operation,
            "actorId": actor_id,
            "target": target,
            "payload": payload,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def require_idempotency_key(actor: ActorContext) -> str:
    key = actor.idempotency_key
    if (
        key is None
        or not isinstance(key, str)
        or not 1 <= len(key) <= 200
        or key != key.strip()
        or "\x00" in key
    ):
        raise AdminInputInvalid(code="ADMIN_INPUT_INVALID")
    return key


def claim_idempotency(
    tx: AdminTransaction,
    *,
    actor: ActorContext,
    operation: str,
    target: str,
    payload: Mapping[str, object],
    now: datetime,
    id_factory: IdFactory,
) -> IdempotencyAttempt:
    key = require_idempotency_key(actor)
    candidate = IdempotencyRecord(
        id=id_factory("idem"),
        actor_id=actor.actor_id,
        operation=operation,
        idempotency_key=key,
        request_hash=request_fingerprint(operation, actor.actor_id, target, payload),
        state="IN_PROGRESS",
        created_at=now,
    )
    existing = tx.claim_idempotency(candidate)
    if existing is None:
        return IdempotencyAttempt(record=candidate)
    if existing.request_hash != candidate.request_hash:
        raise AdminConflict(code="IDEMPOTENCY_KEY_REUSED")
    if existing.state != "COMPLETED" or existing.response_body is None:
        raise AdminConflict(code="IDEMPOTENCY_IN_PROGRESS")
    return IdempotencyAttempt(record=existing, replay=existing.response_body)


def complete_idempotency(
    tx: AdminTransaction,
    *,
    attempt: IdempotencyAttempt,
    response_body: Mapping[str, object],
    status_code: int,
    resource_type: str,
    resource_id: str,
    completed_at: datetime,
) -> None:
    tx.complete_idempotency(
        replace(
            attempt.record,
            state="COMPLETED",
            status_code=status_code,
            response_body=response_body,
            resource_type=resource_type,
            resource_id=resource_id,
            completed_at=completed_at,
        )
    )


__all__ = [
    "IdFactory",
    "IdempotencyAttempt",
    "claim_idempotency",
    "complete_idempotency",
    "request_fingerprint",
    "require_idempotency_key",
]
