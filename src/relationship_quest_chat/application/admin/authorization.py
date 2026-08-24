"""Explicit Admin role and production separation-of-duties policy."""

from __future__ import annotations

from relationship_quest_chat.application.admin.errors import AdminForbidden
from relationship_quest_chat.domain.admin_control_plane import AdminRole


def require_role(roles: frozenset[AdminRole], required: AdminRole) -> None:
    if required not in roles:
        raise AdminForbidden(code="ADMIN_FORBIDDEN")


def authorize_promotion(
    *,
    roles: frozenset[AdminRole],
    environment: str,
    actor_id: str,
    review_actor_id: str,
) -> None:
    required = (
        AdminRole.PRODUCTION_PUBLISHER
        if environment == "production"
        else AdminRole.PROMOTER
    )
    require_role(roles, required)
    if environment == "production" and actor_id == review_actor_id:
        raise AdminForbidden(
            code="ADMIN_FORBIDDEN",
            detail="production reviewer and publisher must differ",
        )


__all__ = ["authorize_promotion", "require_role"]
