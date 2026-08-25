from __future__ import annotations

import os
import tomllib
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import FrozenInstanceError, fields
from datetime import UTC, datetime
from importlib import reload
from pathlib import Path
from threading import Barrier

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.http import admin_main
from relationship_quest_chat.adapters.http.admin_main import bootstrap_admin
from relationship_quest_chat.adapters.storage.postgres.admin_repository import (
    PostgresAdminRepository,
    PostgresAdminTransaction,
)
from relationship_quest_chat.application.admin.assembly import (
    AdminApplication,
    assemble_admin_application,
)
from relationship_quest_chat.application.admin.drafts import DraftService
from relationship_quest_chat.application.admin.promotions import PromotionService
from relationship_quest_chat.application.admin.queries import AdminQueryService
from relationship_quest_chat.application.admin.rbac import RbacService
from relationship_quest_chat.application.admin.reviews import ReviewService
from relationship_quest_chat.config import SettingsError
from relationship_quest_chat.domain.admin_control_plane import (
    ActorContext,
    AdminRole,
    AuditFilters,
    Principal,
    PrincipalStatus,
)
from relationship_quest_chat.ports.admin_control_plane import AdminTransaction
from tests.support.admin_fakes import FakeAdminRepository

NOW = datetime(2026, 8, 24, 12, 0, tzinfo=UTC)


def _id_factory(prefix: str) -> str:
    return f"{prefix}_bootstrap"


def _bootstrap(repository: FakeAdminRepository, owner_id: str | None = "owner-1") -> None:
    bootstrap_admin(
        repository,
        owner_id=owner_id,
        clock=lambda: NOW,
        id_factory=_id_factory,
    )


def test_empty_admin_repository_bootstraps_one_owner_and_one_audit() -> None:
    repository = FakeAdminRepository()

    _bootstrap(repository)

    assert repository.principals == {
        "owner-1": Principal(
            actor_id="owner-1",
            status=PrincipalStatus.ACTIVE,
            created_at=NOW,
            updated_at=NOW,
        )
    }
    assert len(repository.role_bindings) == 1
    binding = repository.role_bindings[0]
    assert (binding.id, binding.actor_id, binding.role, binding.granted_by) == (
        "role_bootstrap",
        "owner-1",
        AdminRole.OWNER,
        "owner-1",
    )
    assert len(repository.audit_events) == 1
    event = repository.audit_events[0]
    assert (event.id, event.actor_id, event.action, event.target_type, event.target_id) == (
        "audit_bootstrap",
        "owner-1",
        "ROLE_GRANTED",
        "PRINCIPAL",
        "owner-1",
    )
    assert dict(event.metadata) == {"actorId": "owner-1", "role": "OWNER"}
    assert repository.count_principals_for_update == [True]


def test_bootstrap_audit_is_discoverable_by_principal_target_filter() -> None:
    repository = FakeAdminRepository()
    _bootstrap(repository)
    service = AdminQueryService(repository)
    owner = ActorContext(
        actor_id="owner-1",
        roles=frozenset({AdminRole.OWNER}),
        request_id="request-bootstrap-audit",
    )

    matching = service.list_audit(
        actor=owner,
        filters=AuditFilters(target_type="PRINCIPAL", target_id="owner-1"),
    )
    legacy_case = service.list_audit(
        actor=owner,
        filters=AuditFilters(target_type="principal", target_id="owner-1"),
    )

    assert [event.id for event in matching.items] == ["audit_bootstrap"]
    assert legacy_case.items == ()


def test_admin_bootstrap_restart_is_a_no_op() -> None:
    repository = FakeAdminRepository()
    _bootstrap(repository)

    _bootstrap(repository, owner_id="different-owner")

    assert tuple(repository.principals) == ("owner-1",)
    assert len(repository.role_bindings) == 1
    assert len(repository.audit_events) == 1


def test_empty_admin_repository_without_bootstrap_owner_fails_closed() -> None:
    repository = FakeAdminRepository()

    with pytest.raises(SettingsError, match="RQC_ADMIN_BOOTSTRAP_OWNER_ID"):
        _bootstrap(repository, owner_id=None)

    assert repository.principals == {}
    assert repository.role_bindings == []
    assert repository.audit_events == []


def test_historical_inactive_principal_prevents_rebootstrap() -> None:
    repository = FakeAdminRepository()
    repository.seed_principal(
        Principal(
            actor_id="former-owner",
            status=PrincipalStatus.INACTIVE,
            created_at=NOW,
            updated_at=NOW,
        )
    )

    _bootstrap(repository, owner_id="replacement-owner")

    assert tuple(repository.principals) == ("former-owner",)
    assert repository.role_bindings == []
    assert repository.audit_events == []


def test_concurrent_admin_starters_converge_on_one_bootstrap() -> None:
    repository = FakeAdminRepository()

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(_bootstrap, repository) for _ in range(2)]
        for future in futures:
            future.result()

    assert tuple(repository.principals) == ("owner-1",)
    assert len(repository.role_bindings) == 1
    assert len(repository.audit_events) == 1


class _BootstrapBoundaryTransaction(PostgresAdminTransaction):
    def __init__(self, connection: sa.Connection, gate: Barrier) -> None:
        super().__init__(connection)
        self._gate = gate

    def count_principals(self, *, for_update: bool = False) -> int:
        if for_update:
            self._gate.wait(timeout=5)
        return super().count_principals(for_update=for_update)


class _BootstrapBoundaryRepository(PostgresAdminRepository):
    def __init__(self, engine: sa.Engine, gate: Barrier) -> None:
        super().__init__(engine)
        self._gate = gate

    @contextmanager
    def begin(self) -> Iterator[AdminTransaction]:
        with self._engine.begin() as connection:
            yield _BootstrapBoundaryTransaction(connection, self._gate)


@pytest.mark.pg
def test_postgres_concurrent_admin_starters_serialize_empty_table_bootstrap(
    pg_admin_clean: sa.Engine,
) -> None:
    repository = _BootstrapBoundaryRepository(pg_admin_clean, Barrier(2))
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [
                pool.submit(
                    bootstrap_admin,
                    repository,
                    owner_id="owner-1",
                    clock=lambda: NOW,
                    id_factory=_id_factory,
                )
                for _ in range(2)
            ]
            for future in futures:
                future.result(timeout=10)

        with repository.begin() as tx:
            assert tx.count_principals() == 1
            assert tx.count_active_owners() == 1
    finally:
        repository.dispose()


@pytest.mark.parametrize("failure", ["insert_role_binding", "append_audit"])
def test_admin_bootstrap_is_atomic(failure: str) -> None:
    repository = FakeAdminRepository()
    repository.fail_on = failure

    with pytest.raises(RuntimeError, match="injected"):
        _bootstrap(repository)

    assert repository.principals == {}
    assert repository.role_bindings == []
    assert repository.audit_events == []


def test_admin_application_assembly_is_frozen_and_service_only() -> None:
    repository = FakeAdminRepository()

    application = assemble_admin_application(
        repository=repository,
        artifact_store=object(),  # type: ignore[arg-type]
        publication_gateway=object(),  # type: ignore[arg-type]
        source_factory=lambda _path: object(),  # type: ignore[arg-type,return-value]
        environment="canary",
    )

    assert isinstance(application, AdminApplication)
    assert [field.name for field in fields(application)] == [
        "drafts",
        "reviews",
        "rbac",
        "queries",
        "promotions",
    ]
    assert isinstance(application.drafts, DraftService)
    assert isinstance(application.reviews, ReviewService)
    assert isinstance(application.rbac, RbacService)
    assert isinstance(application.queries, AdminQueryService)
    assert isinstance(application.promotions, PromotionService)
    assert application.drafts._artifact_validator is application.promotions._artifact_validator
    with pytest.raises(FrozenInstanceError):
        application.queries = AdminQueryService(repository)  # type: ignore[misc]


def _admin_settings(
    deploy_environment: str = "canary",
    *,
    artifact_root: Path = Path("/srv/relationship-quest/artifacts"),
) -> object:
    return admin_main.RuntimeSettings.from_env(
        {
            "RQC_ENV": "production",
            "RQC_ADMIN_DATABASE_URL": "postgresql+psycopg://admin:secret@db/admin",
            "RQC_CONTENT_DATABASE_URL": "postgresql+psycopg://content:secret@db/content",
            "RQC_ADMIN_AUTH_TOKEN": "admin-secret",
            "RQC_INTERNAL_AUTH_TOKEN": "runtime-secret",
            "RQC_CONTENT_ARTIFACT_ROOT": str(artifact_root),
            "RQC_DEPLOY_ENV": deploy_environment,
            "RQC_ADMIN_BOOTSTRAP_OWNER_ID": "owner-1",
            "RQC_ADMIN_API_HOST": "127.0.0.1",
            "RQC_ADMIN_API_PORT": "9091",
        }
    )


class _Engine:
    def __init__(self, name: str) -> None:
        self.name = name
        self.dispose_count = 0

    def dispose(self) -> None:
        self.dispose_count += 1


class _DisposableFakeAdminRepository(FakeAdminRepository):
    def __init__(self) -> None:
        super().__init__()
        self.dispose_count = 0

    def dispose(self) -> None:
        self.dispose_count += 1


def test_admin_help_exits_before_settings_or_dependencies(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        admin_main.RuntimeSettings,
        "from_env",
        lambda: (_ for _ in ()).throw(AssertionError("settings must remain lazy")),
    )

    with pytest.raises(SystemExit) as raised:
        admin_main.main(["--help"])

    assert raised.value.code == 0
    assert "private Admin" in capsys.readouterr().out


def test_admin_module_import_performs_no_settings_or_database_work(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from relationship_quest_chat.adapters.storage.postgres import engine as engine_module

    with monkeypatch.context() as context:
        context.setattr(
            admin_main.RuntimeSettings,
            "from_env",
            lambda: (_ for _ in ()).throw(AssertionError("import read settings")),
        )
        context.setattr(
            engine_module,
            "build_postgres_engine",
            lambda *_args, **_kwargs: (_ for _ in ()).throw(
                AssertionError("import built an engine")
            ),
        )

        reload(admin_main)

    reload(admin_main)


def test_admin_startup_wires_private_dependencies_and_disposes_every_engine(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    artifact_root = tmp_path / "artifacts"
    artifact_root.mkdir()
    settings = _admin_settings(artifact_root=artifact_root)
    admin_engine = _Engine("admin")
    content_engine = _Engine("content")
    repository = _DisposableFakeAdminRepository()
    artifact_store = object()
    publication_gateway = object()
    application = object()
    private_app = object()
    events: list[object] = []

    monkeypatch.setattr(admin_main.RuntimeSettings, "from_env", lambda: settings)

    def build_engine(_settings: object, *, role: str) -> _Engine:
        events.append(("build", role))
        return {"admin": admin_engine, "content": content_engine}[role]

    monkeypatch.setattr(admin_main, "build_postgres_engine", build_engine)
    monkeypatch.setattr(
        admin_main,
        "check_database",
        lambda engine: events.append(("check", engine.name)),
    )
    monkeypatch.setattr(
        admin_main,
        "PostgresAdminRepository",
        lambda engine: repository if engine is admin_engine else pytest.fail("wrong Admin engine"),
    )
    monkeypatch.setattr(
        admin_main,
        "FileContentArtifactStore",
        lambda root: (
            artifact_store if root == artifact_root else pytest.fail("wrong artifact root")
        ),
    )
    monkeypatch.setattr(
        admin_main,
        "PostgresContentPublicationGateway",
        lambda engine: (
            publication_gateway if engine is content_engine else pytest.fail("wrong content engine")
        ),
    )

    def assemble(**kwargs: object) -> object:
        events.append(("assemble", kwargs))
        return application

    monkeypatch.setattr(admin_main, "assemble_admin_application", assemble)

    def create_app(
        assembled_application: object,
        auth_token: str,
        *,
        actor_repository: object,
    ) -> object:
        events.append(
            (
                "create-app",
                assembled_application,
                auth_token,
                actor_repository,
            )
        )
        return private_app

    monkeypatch.setattr(admin_main, "create_admin_app", create_app)

    def run_server(app: object, **kwargs: object) -> None:
        events.append(("serve", app, kwargs))

    monkeypatch.setattr(admin_main.uvicorn, "run", run_server)

    assert admin_main.main([]) == 0

    assert tuple(repository.principals) == ("owner-1",)
    assert events[:4] == [
        ("build", "admin"),
        ("build", "content"),
        ("check", "admin"),
        ("check", "content"),
    ]
    assembled = events[4]
    assert assembled[0] == "assemble"
    assert assembled[1] == {
        "repository": repository,
        "artifact_store": artifact_store,
        "publication_gateway": publication_gateway,
        "source_factory": admin_main.FileContentSource,
        "environment": "canary",
    }
    assert events[5] == ("create-app", application, "admin-secret", repository)
    served = events[6]
    assert served[0] == "serve"
    assert served[1] is private_app
    assert served[2] == {"host": "127.0.0.1", "port": 9091, "reload": False}
    assert repository.dispose_count == 1
    assert admin_engine.dispose_count == 1
    assert content_engine.dispose_count == 1


def test_admin_dependency_failure_is_bounded_and_disposes_built_engines(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    artifact_root = tmp_path / "artifacts"
    artifact_root.mkdir()
    settings = _admin_settings(artifact_root=artifact_root)
    admin_engine = _Engine("admin")
    content_engine = _Engine("content")
    engines = iter((admin_engine, content_engine))
    monkeypatch.setattr(admin_main.RuntimeSettings, "from_env", lambda: settings)
    monkeypatch.setattr(
        admin_main,
        "build_postgres_engine",
        lambda *_args, **_kwargs: next(engines),
    )
    monkeypatch.setattr(
        admin_main,
        "check_database",
        lambda _engine: (_ for _ in ()).throw(
            sa.exc.OperationalError(
                "postgresql://admin:leaked-secret@db/admin",
                {},
                RuntimeError("admin-secret"),
            )
        ),
    )

    assert admin_main.main([]) == admin_main.EXIT_MISCONFIGURED

    error = capsys.readouterr().err
    assert error == "Admin dependency is unavailable\n"
    assert "secret" not in error
    assert admin_engine.dispose_count == 1
    assert content_engine.dispose_count == 1


@pytest.mark.parametrize("root_state", ["missing", "file", "inaccessible"])
def test_invalid_admin_artifact_root_fails_before_engine_or_bootstrap_side_effects(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    root_state: str,
) -> None:
    artifact_root = tmp_path / "artifacts"
    access_modes: list[int] = []
    if root_state == "file":
        artifact_root.write_text("not a directory")
    elif root_state == "inaccessible":
        artifact_root.mkdir()

        def inaccessible(path: os.PathLike[str], mode: int) -> bool:
            assert Path(path) == artifact_root
            access_modes.append(mode)
            return False

        monkeypatch.setattr(os, "access", inaccessible)

    settings = _admin_settings(artifact_root=artifact_root)
    monkeypatch.setattr(admin_main.RuntimeSettings, "from_env", lambda: settings)
    side_effects: list[str] = []

    def unexpected(name: str) -> None:
        side_effects.append(name)
        raise AssertionError(f"invalid artifact root reached {name}")

    monkeypatch.setattr(
        admin_main,
        "build_postgres_engine",
        lambda *_args, **_kwargs: unexpected("engine creation"),
    )
    monkeypatch.setattr(
        admin_main,
        "bootstrap_admin",
        lambda *_args, **_kwargs: unexpected("bootstrap"),
    )

    assert admin_main.main([]) == admin_main.EXIT_MISCONFIGURED
    assert side_effects == []
    assert capsys.readouterr().err == (
        "RQC_CONTENT_ARTIFACT_ROOT must be an existing readable, searchable directory\n"
    )
    if root_state == "inaccessible":
        assert access_modes == [os.R_OK | os.X_OK]


@pytest.mark.parametrize("internal_token", [None, "   "])
def test_missing_internal_token_fails_before_admin_startup_side_effects(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    internal_token: str | None,
) -> None:
    artifact_root = tmp_path / "artifacts"
    artifact_root.mkdir()
    environment = {
        "RQC_ENV": "production",
        "RQC_ADMIN_DATABASE_URL": "postgresql+psycopg://admin:secret@db/admin",
        "RQC_CONTENT_DATABASE_URL": "postgresql+psycopg://content:secret@db/content",
        "RQC_ADMIN_AUTH_TOKEN": "admin-secret",
        "RQC_CONTENT_ARTIFACT_ROOT": str(artifact_root),
        "RQC_DEPLOY_ENV": "canary",
    }
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    if internal_token is None:
        monkeypatch.delenv("RQC_INTERNAL_AUTH_TOKEN", raising=False)
    else:
        monkeypatch.setenv("RQC_INTERNAL_AUTH_TOKEN", internal_token)

    mutations: list[str] = []

    def unexpected_mutation(name: str) -> None:
        mutations.append(name)
        raise AssertionError(f"missing token reached {name}")

    monkeypatch.setattr(
        admin_main,
        "build_postgres_engine",
        lambda *_args, **_kwargs: unexpected_mutation("engine creation"),
    )
    monkeypatch.setattr(
        admin_main,
        "bootstrap_admin",
        lambda *_args, **_kwargs: unexpected_mutation("bootstrap"),
    )
    monkeypatch.setattr(
        admin_main.uvicorn,
        "run",
        lambda *_args, **_kwargs: unexpected_mutation("uvicorn"),
    )

    assert admin_main.main([]) == admin_main.EXIT_MISCONFIGURED
    assert mutations == []
    assert capsys.readouterr().err == "RQC_INTERNAL_AUTH_TOKEN is required for Admin\n"


def test_admin_content_role_alias_fails_before_admin_startup_side_effects(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    artifact_root = tmp_path / "artifacts"
    artifact_root.mkdir()
    environment = {
        "RQC_ENV": "production",
        "RQC_ADMIN_DATABASE_URL": "postgresql+psycopg://shared:admin-secret@db/admin",
        "RQC_CONTENT_DATABASE_URL": "postgresql+psycopg://shared:content-secret@db/content",
        "RQC_ADMIN_AUTH_TOKEN": "admin-secret",
        "RQC_INTERNAL_AUTH_TOKEN": "runtime-secret",
        "RQC_CONTENT_ARTIFACT_ROOT": str(artifact_root),
        "RQC_DEPLOY_ENV": "canary",
    }
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("RQC_DATABASE_URL", raising=False)
    mutations: list[str] = []

    def unexpected_mutation(name: str) -> None:
        mutations.append(name)
        raise AssertionError(f"role alias reached {name}")

    monkeypatch.setattr(
        admin_main,
        "build_postgres_engine",
        lambda *_args, **_kwargs: unexpected_mutation("engine creation"),
    )
    monkeypatch.setattr(
        admin_main,
        "bootstrap_admin",
        lambda *_args, **_kwargs: unexpected_mutation("bootstrap"),
    )
    monkeypatch.setattr(
        admin_main.uvicorn,
        "run",
        lambda *_args, **_kwargs: unexpected_mutation("uvicorn"),
    )

    assert admin_main.main([]) == admin_main.EXIT_MISCONFIGURED
    assert mutations == []
    error = capsys.readouterr().err
    assert error == "Admin database role must differ from content database role\n"
    assert "shared" not in error
    assert "secret" not in error


@pytest.mark.parametrize(
    ("raw_port", "message"),
    [
        ("0", "RQC_ADMIN_API_PORT must be between 1 and 65535"),
        ("65536", "RQC_ADMIN_API_PORT must be between 1 and 65535"),
        ("-1", "RQC_ADMIN_API_PORT must be between 1 and 65535"),
        ("not-a-port", "RQC_ADMIN_API_PORT must be an integer"),
    ],
)
def test_invalid_admin_api_port_fails_before_startup_mutation(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    raw_port: str,
    message: str,
) -> None:
    environment = {
        "RQC_ADMIN_DATABASE_URL": "postgresql+psycopg://admin:secret@db/admin",
        "RQC_CONTENT_DATABASE_URL": "postgresql+psycopg://content:secret@db/content",
        "RQC_ADMIN_AUTH_TOKEN": "admin-secret",
        "RQC_INTERNAL_AUTH_TOKEN": "runtime-secret",
        "RQC_CONTENT_ARTIFACT_ROOT": "/srv/relationship-quest/artifacts",
        "RQC_DEPLOY_ENV": "canary",
        "RQC_ADMIN_BOOTSTRAP_OWNER_ID": "owner-1",
        "RQC_ADMIN_API_PORT": raw_port,
    }
    for name, value in environment.items():
        monkeypatch.setenv(name, value)

    mutations: list[str] = []

    def unexpected_mutation(name: str) -> None:
        mutations.append(name)
        raise AssertionError(f"invalid config reached {name}")

    monkeypatch.setattr(
        admin_main,
        "build_postgres_engine",
        lambda *_args, **_kwargs: unexpected_mutation("engine creation"),
    )
    monkeypatch.setattr(
        admin_main,
        "bootstrap_admin",
        lambda *_args, **_kwargs: unexpected_mutation("bootstrap"),
    )
    monkeypatch.setattr(
        admin_main.uvicorn,
        "run",
        lambda *_args, **_kwargs: unexpected_mutation("uvicorn"),
    )

    assert admin_main.main([]) == admin_main.EXIT_MISCONFIGURED
    assert mutations == []
    assert capsys.readouterr().err == f"{message}\n"


def test_console_script_targets_lazy_admin_main() -> None:
    project = tomllib.loads(Path("pyproject.toml").read_text())

    assert project["project"]["scripts"]["relationship-quest-admin-api"] == (
        "relationship_quest_chat.adapters.http.admin_main:main"
    )
