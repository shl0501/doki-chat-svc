"""Authentication and bounded request context for the private Admin API."""

from __future__ import annotations

import hmac
import re
import uuid
from dataclasses import dataclass

from fastapi import Request

from relationship_quest_chat.application.admin.errors import (
    AdminAuthenticationFailed,
    AdminDependencyUnavailable,
    AdminInputInvalid,
)
from relationship_quest_chat.domain.admin_control_plane import ActorContext, PrincipalStatus
from relationship_quest_chat.ports.admin_control_plane import AdminRepository

_ACTOR_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_MAX_CONTEXT_HEADER_LENGTH = 200
_READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def _authentication_failed() -> AdminAuthenticationFailed:
    return AdminAuthenticationFailed(code="ADMIN_AUTHENTICATION_FAILED")


def _bounded_context_header(value: str | None, *, required: bool) -> str | None:
    if value is None:
        if required:
            raise AdminInputInvalid(code="ADMIN_INPUT_INVALID")
        return None
    trimmed = value.strip()
    if not 1 <= len(trimmed) <= _MAX_CONTEXT_HEADER_LENGTH or any(
        ord(character) < 32 or ord(character) == 127 for character in trimmed
    ):
        raise AdminInputInvalid(code="ADMIN_INPUT_INVALID")
    return trimmed


@dataclass(frozen=True, slots=True)
class AdminRequestAuthenticator:
    """Resolve trusted caller and backend-owned principal roles for one request."""

    repository: AdminRepository
    auth_token: str

    def __call__(self, request: Request) -> ActorContext:
        supplied_token = request.headers.get("X-RQC-Admin-Token")
        supplied_bytes = supplied_token.encode("utf-8") if supplied_token is not None else b""
        if not hmac.compare_digest(supplied_bytes, self.auth_token.encode("utf-8")):
            raise _authentication_failed()

        raw_actor_id = request.headers.get("X-Actor-Id")
        actor_id = raw_actor_id.strip() if raw_actor_id is not None else ""
        if _ACTOR_ID.fullmatch(actor_id) is None:
            raise _authentication_failed()

        request_id = _bounded_context_header(
            request.headers.get("X-Request-Id"),
            required=False,
        )
        if request_id is None:
            request_id = f"request_{uuid.uuid4().hex}"
        idempotency_key = _bounded_context_header(
            request.headers.get("Idempotency-Key"),
            required=request.method not in _READ_METHODS,
        )

        try:
            with self.repository.begin() as transaction:
                principal = transaction.principal(actor_id)
                if principal is None or principal.status is not PrincipalStatus.ACTIVE:
                    raise _authentication_failed()
                roles = transaction.active_roles(actor_id)
        except (AdminAuthenticationFailed, AdminInputInvalid):
            raise
        except Exception:
            raise AdminDependencyUnavailable(code="ADMIN_DEPENDENCY_UNAVAILABLE") from None

        return ActorContext(
            actor_id=actor_id,
            roles=roles,
            request_id=request_id,
            idempotency_key=idempotency_key,
        )


__all__ = ["AdminRequestAuthenticator"]
