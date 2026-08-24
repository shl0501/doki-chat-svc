"""Private Admin process startup and one-time authorization bootstrap."""

from __future__ import annotations

import argparse
import re
import sys
import uuid
from collections.abc import Callable
from datetime import UTC, datetime

import sqlalchemy as sa
import uvicorn

from relationship_quest_chat.adapters.content.admin_publication import (
    PostgresContentPublicationGateway,
)
from relationship_quest_chat.adapters.content.artifact_store import FileContentArtifactStore
from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.http.admin_app import create_admin_app
from relationship_quest_chat.adapters.storage.postgres.admin_repository import (
    PostgresAdminRepository,
)
from relationship_quest_chat.adapters.storage.postgres.engine import (
    build_postgres_engine,
    check_database,
)
from relationship_quest_chat.application.admin.assembly import assemble_admin_application
from relationship_quest_chat.config import RuntimeSettings, SettingsError
from relationship_quest_chat.domain.admin_control_plane import (
    AdminRole,
    AuditEvent,
    Principal,
    PrincipalStatus,
    RoleBinding,
    SafeJsonObject,
)
from relationship_quest_chat.ports.admin_control_plane import AdminRepository

Clock = Callable[[], datetime]
IdFactory = Callable[[str], str]

_ACTOR_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
EXIT_MISCONFIGURED = 2


def _clock() -> datetime:
    return datetime.now(UTC)


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


def bootstrap_admin(
    repository: AdminRepository,
    *,
    owner_id: str | None,
    clock: Clock = _clock,
    id_factory: IdFactory = _id,
) -> None:
    """Create the first owner exactly once under a database serialization lock."""

    with repository.begin() as tx:
        if tx.count_principals(for_update=True) != 0:
            return
        if owner_id is None:
            raise SettingsError(
                "RQC_ADMIN_BOOTSTRAP_OWNER_ID is required when Admin has no principals"
            )
        if _ACTOR_ID.fullmatch(owner_id) is None:
            raise SettingsError("RQC_ADMIN_BOOTSTRAP_OWNER_ID is invalid")
        now = clock()
        principal = Principal(
            actor_id=owner_id,
            status=PrincipalStatus.ACTIVE,
            created_at=now,
            updated_at=now,
        )
        tx.insert_principal(principal)
        tx.insert_role_binding(
            RoleBinding(
                id=id_factory("role"),
                actor_id=owner_id,
                role=AdminRole.OWNER,
                granted_by=owner_id,
                granted_at=now,
            )
        )
        tx.append_audit(
            AuditEvent(
                id=id_factory("audit"),
                actor_id=owner_id,
                action="ROLE_GRANTED",
                target_type="principal",
                target_id=owner_id,
                metadata=SafeJsonObject({"actorId": owner_id, "role": AdminRole.OWNER.value}),
                created_at=now,
            )
        )


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="relationship-quest-admin-api",
        description="Run the private Admin control-plane process.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    _parse_args(argv)
    admin_engine: sa.Engine | None = None
    content_engine: sa.Engine | None = None
    repository: PostgresAdminRepository | None = None
    try:
        settings = RuntimeSettings.from_env()
        settings.validate_admin()
        admin_engine = build_postgres_engine(settings, role="admin")
        content_engine = build_postgres_engine(settings, role="content")
        check_database(admin_engine)
        check_database(content_engine)
        repository = PostgresAdminRepository(admin_engine)
        bootstrap_admin(
            repository,
            owner_id=settings.admin_bootstrap_owner_id,
        )
        artifact_root = settings.content_artifact_root
        environment = settings.deploy_environment
        auth_token = settings.admin_auth_token
        assert artifact_root is not None
        assert environment is not None
        assert auth_token is not None
        application = assemble_admin_application(
            repository=repository,
            artifact_store=FileContentArtifactStore(artifact_root),
            publication_gateway=PostgresContentPublicationGateway(content_engine),
            source_factory=FileContentSource,
            environment=environment,
        )
        uvicorn.run(
            create_admin_app(
                application,
                auth_token,
                actor_repository=repository,
            ),
            host=settings.admin_api_host,
            port=settings.admin_api_port,
            reload=False,
        )
    except SettingsError as error:
        print(str(error), file=sys.stderr)
        return EXIT_MISCONFIGURED
    except (OSError, RuntimeError, sa.exc.SQLAlchemyError):
        print("Admin dependency is unavailable", file=sys.stderr)
        return EXIT_MISCONFIGURED
    finally:
        if repository is not None:
            repository.dispose()
        if content_engine is not None:
            content_engine.dispose()
        if admin_engine is not None:
            admin_engine.dispose()
    return 0


__all__ = ["EXIT_MISCONFIGURED", "bootstrap_admin", "main"]


if __name__ == "__main__":  # pragma: no cover - console script path
    raise SystemExit(main())
