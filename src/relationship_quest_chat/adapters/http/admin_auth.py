"""Authentication and bounded request context for the private Admin API."""

from __future__ import annotations

import hmac
import unicodedata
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

_MAX_ACTOR_ID_LENGTH = 128
_MAX_CONTEXT_HEADER_LENGTH = 200
_READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_FORBIDDEN_UNICODE_CATEGORIES = frozenset({"Cc", "Cf"})


def _authentication_failed() -> AdminAuthenticationFailed:
    return AdminAuthenticationFailed(code="ADMIN_AUTHENTICATION_FAILED")


def _single_header(
    request: Request,
    name: str,
    *,
    required: bool,
    authentication: bool,
) -> str | None:
    name_bytes = name.lower().encode("ascii")
    values = [value for key, value in request.scope["headers"] if key.lower() == name_bytes]
    if len(values) != 1:
        if not values and not required:
            return None
        if authentication:
            raise _authentication_failed()
        raise AdminInputInvalid(code="ADMIN_INPUT_INVALID")
    try:
        value = values[0].decode("utf-8")
    except UnicodeDecodeError:
        if authentication:
            raise _authentication_failed() from None
        raise AdminInputInvalid(code="ADMIN_INPUT_INVALID") from None
    if any(unicodedata.category(character) in _FORBIDDEN_UNICODE_CATEGORIES for character in value):
        if authentication:
            raise _authentication_failed()
        raise AdminInputInvalid(code="ADMIN_INPUT_INVALID")
    return value


def _bounded_actor_id(value: str | None) -> str:
    actor_id = value.strip() if value is not None else ""
    if not 1 <= len(actor_id) <= _MAX_ACTOR_ID_LENGTH:
        raise _authentication_failed()
    return actor_id


def _bounded_context_header(value: str | None, *, required: bool) -> str | None:
    if value is None:
        if required:
            raise AdminInputInvalid(code="ADMIN_INPUT_INVALID")
        return None
    trimmed = value.strip()
    if not 1 <= len(trimmed) <= _MAX_CONTEXT_HEADER_LENGTH:
        raise AdminInputInvalid(code="ADMIN_INPUT_INVALID")
    return trimmed


@dataclass(frozen=True, slots=True)
class AdminRequestAuthenticator:
    """Resolve trusted caller and backend-owned principal roles for one request."""

    repository: AdminRepository
    auth_token: str

    def __call__(self, request: Request) -> ActorContext:
        supplied_token = _single_header(
            request,
            "X-RQC-Admin-Token",
            required=True,
            authentication=True,
        )
        supplied_bytes = supplied_token.encode("utf-8") if supplied_token is not None else b""
        if not hmac.compare_digest(supplied_bytes, self.auth_token.encode("utf-8")):
            raise _authentication_failed()

        raw_actor_id = _single_header(
            request,
            "X-Actor-Id",
            required=True,
            authentication=True,
        )
        actor_id = _bounded_actor_id(raw_actor_id)

        request_id = _bounded_context_header(
            _single_header(
                request,
                "X-Request-Id",
                required=False,
                authentication=False,
            ),
            required=False,
        )
        if request_id is None:
            request_id = f"request_{uuid.uuid4().hex}"
        idempotency_key = _bounded_context_header(
            _single_header(
                request,
                "Idempotency-Key",
                required=request.method not in _READ_METHODS,
                authentication=False,
            ),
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
