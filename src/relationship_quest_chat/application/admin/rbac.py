"""Explicit non-hierarchical principal and role administration."""

from __future__ import annotations

from dataclasses import dataclass, replace

from relationship_quest_chat.application.admin.authorization import require_role
from relationship_quest_chat.application.admin.drafts import (
    Clock,
    _clock,
    _id,
    _validate_identifier,
)
from relationship_quest_chat.application.admin.errors import (
    AdminConflict,
    AdminInputInvalid,
    AdminNotFound,
)
from relationship_quest_chat.application.admin.idempotency import (
    IdFactory,
    claim_idempotency,
    complete_idempotency,
    require_idempotency_key,
)
from relationship_quest_chat.domain.admin_control_plane import (
    ActorContext,
    AdminRole,
    AuditEvent,
    Principal,
    PrincipalStatus,
    RoleBinding,
)
from relationship_quest_chat.ports.admin_control_plane import AdminRepository


@dataclass(frozen=True, slots=True)
class ChangeRole:
    actor_id: str
    role: AdminRole
    reason: str


@dataclass(frozen=True, slots=True)
class ChangePrincipalStatus:
    actor_id: str
    status: PrincipalStatus
    reason: str


@dataclass(frozen=True, slots=True)
class RoleChangeResult:
    actor_id: str
    role: AdminRole

    @classmethod
    def from_response(cls, response: object) -> RoleChangeResult:
        return cls(
            actor_id=str(response["actorId"]),
            role=AdminRole(str(response["role"])),
        )

    def response_body(self) -> dict[str, object]:
        return {"actorId": self.actor_id, "role": self.role.value}


@dataclass(frozen=True, slots=True)
class PrincipalStatusResult:
    actor_id: str
    status: PrincipalStatus

    @classmethod
    def from_response(cls, response: object) -> PrincipalStatusResult:
        return cls(
            actor_id=str(response["actorId"]),
            status=PrincipalStatus(str(response["status"])),
        )

    def response_body(self) -> dict[str, object]:
        return {"actorId": self.actor_id, "status": self.status.value}


def _reason(value: object) -> str:
    if not isinstance(value, str):
        raise AdminInputInvalid(code="ADMIN_INPUT_INVALID")
    trimmed = value.strip()
    if not 1 <= len(trimmed) <= 500 or "\x00" in trimmed:
        raise AdminInputInvalid(code="ADMIN_INPUT_INVALID")
    return trimmed


class RbacService:
    def __init__(
        self,
        repository: AdminRepository,
        *,
        clock: Clock = _clock,
        id_factory: IdFactory = _id,
    ) -> None:
        self._repository = repository
        self._clock = clock
        self._id_factory = id_factory

    def grant(self, *, actor: ActorContext, command: ChangeRole) -> RoleChangeResult:
        return self._change_role(actor=actor, command=command, grant=True)

    def revoke(self, *, actor: ActorContext, command: ChangeRole) -> RoleChangeResult:
        return self._change_role(actor=actor, command=command, grant=False)

    def _change_role(
        self,
        *,
        actor: ActorContext,
        command: ChangeRole,
        grant: bool,
    ) -> RoleChangeResult:
        require_role(actor.roles, AdminRole.OWNER)
        require_idempotency_key(actor)
        _validate_identifier(command.actor_id)
        if not isinstance(command.role, AdminRole):
            raise AdminInputInvalid(code="ADMIN_INPUT_INVALID")
        reason = _reason(command.reason)
        now = self._clock()
        action = "GRANT" if grant else "REVOKE"
        payload = {"action": action, "role": command.role.value, "reason": reason}
        target = f"{command.actor_id}:{command.role.value}:{action}"
        with self._repository.begin() as tx:
            attempt = claim_idempotency(
                tx,
                actor=actor,
                operation="CHANGE_ROLE",
                target=target,
                payload=payload,
                now=now,
                id_factory=self._id_factory,
            )
            if attempt.replay is not None:
                return RoleChangeResult.from_response(attempt.replay)
            principal = tx.principal(command.actor_id, for_update=True)
            binding = tx.active_role_binding(
                command.actor_id,
                command.role,
                for_update=True,
            )
            if grant:
                if binding is not None:
                    raise AdminConflict(code="ROLE_BINDING_CONFLICT")
                if principal is None:
                    principal = Principal(
                        actor_id=command.actor_id,
                        status=PrincipalStatus.ACTIVE,
                        created_at=now,
                        updated_at=now,
                    )
                    tx.insert_principal(principal)
                tx.insert_role_binding(
                    RoleBinding(
                        id=self._id_factory("role"),
                        actor_id=command.actor_id,
                        role=command.role,
                        granted_by=actor.actor_id,
                        granted_at=now,
                    )
                )
                audit_action = "ROLE_GRANTED"
            else:
                if principal is None:
                    raise AdminNotFound(code="PRINCIPAL_NOT_FOUND")
                if binding is None:
                    raise AdminConflict(code="ROLE_BINDING_NOT_FOUND")
                if (
                    command.role is AdminRole.OWNER
                    and principal.status is PrincipalStatus.ACTIVE
                    and tx.count_active_owners(for_update=True) <= 1
                ):
                    raise AdminConflict(code="LAST_ACTIVE_OWNER_CONFLICT")
                tx.revoke_role_binding(replace(binding, revoked_by=actor.actor_id, revoked_at=now))
                audit_action = "ROLE_REVOKED"
            result = RoleChangeResult(actor_id=command.actor_id, role=command.role)
            tx.append_audit(
                AuditEvent(
                    id=self._id_factory("audit"),
                    actor_id=actor.actor_id,
                    action=audit_action,
                    target_type="PRINCIPAL",
                    target_id=command.actor_id,
                    request_id=actor.request_id,
                    idempotency_key=actor.idempotency_key,
                    metadata=result.response_body(),
                    created_at=now,
                )
            )
            complete_idempotency(
                tx,
                attempt=attempt,
                response_body=result.response_body(),
                status_code=200,
                resource_type="PRINCIPAL",
                resource_id=command.actor_id,
                completed_at=now,
            )
            return result

    def change_status(
        self,
        *,
        actor: ActorContext,
        command: ChangePrincipalStatus,
    ) -> PrincipalStatusResult:
        require_role(actor.roles, AdminRole.OWNER)
        require_idempotency_key(actor)
        _validate_identifier(command.actor_id)
        if not isinstance(command.status, PrincipalStatus):
            raise AdminInputInvalid(code="ADMIN_INPUT_INVALID")
        reason = _reason(command.reason)
        now = self._clock()
        payload = {"status": command.status.value, "reason": reason}
        with self._repository.begin() as tx:
            attempt = claim_idempotency(
                tx,
                actor=actor,
                operation="CHANGE_PRINCIPAL_STATUS",
                target=command.actor_id,
                payload=payload,
                now=now,
                id_factory=self._id_factory,
            )
            if attempt.replay is not None:
                return PrincipalStatusResult.from_response(attempt.replay)
            principal = tx.principal(command.actor_id, for_update=True)
            if principal is None:
                raise AdminNotFound(code="PRINCIPAL_NOT_FOUND")
            if principal.status is command.status:
                raise AdminConflict(code="PRINCIPAL_STATUS_CONFLICT")
            if (
                command.status is PrincipalStatus.INACTIVE
                and tx.active_role_binding(
                    command.actor_id,
                    AdminRole.OWNER,
                    for_update=True,
                )
                is not None
                and tx.count_active_owners(for_update=True) <= 1
            ):
                raise AdminConflict(code="LAST_ACTIVE_OWNER_CONFLICT")
            updated = replace(principal, status=command.status, updated_at=now)
            result = PrincipalStatusResult(
                actor_id=updated.actor_id,
                status=updated.status,
            )
            tx.update_principal(updated)
            audit_action = (
                "PRINCIPAL_ACTIVATED"
                if updated.status is PrincipalStatus.ACTIVE
                else "PRINCIPAL_DEACTIVATED"
            )
            tx.append_audit(
                AuditEvent(
                    id=self._id_factory("audit"),
                    actor_id=actor.actor_id,
                    action=audit_action,
                    target_type="PRINCIPAL",
                    target_id=updated.actor_id,
                    request_id=actor.request_id,
                    idempotency_key=actor.idempotency_key,
                    metadata=result.response_body(),
                    created_at=now,
                )
            )
            complete_idempotency(
                tx,
                attempt=attempt,
                response_body=result.response_body(),
                status_code=200,
                resource_type="PRINCIPAL",
                resource_id=updated.actor_id,
                completed_at=now,
            )
            return result

    def activate(
        self,
        *,
        actor: ActorContext,
        command: ChangePrincipalStatus,
    ) -> PrincipalStatusResult:
        if command.status is not PrincipalStatus.ACTIVE:
            raise AdminInputInvalid(code="ADMIN_INPUT_INVALID")
        return self.change_status(actor=actor, command=command)

    def deactivate(
        self,
        *,
        actor: ActorContext,
        command: ChangePrincipalStatus,
    ) -> PrincipalStatusResult:
        if command.status is not PrincipalStatus.INACTIVE:
            raise AdminInputInvalid(code="ADMIN_INPUT_INVALID")
        return self.change_status(actor=actor, command=command)


__all__ = [
    "ChangePrincipalStatus",
    "ChangeRole",
    "PrincipalStatusResult",
    "RbacService",
    "RoleChangeResult",
]
