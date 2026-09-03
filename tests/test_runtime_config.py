from __future__ import annotations

from pathlib import Path
from unittest.mock import Mock

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.postgres.engine import build_postgres_engine
from relationship_quest_chat.config import RuntimeSettings, SettingsError


def test_content_control_token_must_differ_from_internal_token() -> None:
    with pytest.raises(SettingsError):
        RuntimeSettings.from_env(
            {
                "RQC_INTERNAL_AUTH_TOKEN": "same-token",
                "RQC_CONTENT_CONTROL_TOKEN": "same-token",
            }
        )


def test_content_control_token_is_optional_and_parsed() -> None:
    settings = RuntimeSettings.from_env({"RQC_CONTENT_CONTROL_TOKEN": "cc-token"})
    assert settings.content_control_token == "cc-token"
    assert RuntimeSettings.from_env({}).content_control_token is None


@pytest.fixture
def admin_env(tmp_path: Path) -> dict[str, str]:
    artifact_root = tmp_path / "artifacts"
    artifact_root.mkdir()
    return {
        "RQC_ADMIN_DATABASE_URL": "postgresql+psycopg://admin:secret@db/admin",
        "RQC_CONTENT_DATABASE_URL": "postgresql+psycopg://content:secret@db/content",
        "RQC_ADMIN_AUTH_TOKEN": "admin-secret",
        "RQC_INTERNAL_AUTH_TOKEN": "runtime-secret",
        "RQC_CONTENT_ARTIFACT_ROOT": str(artifact_root),
        "RQC_DEPLOY_ENV": "canary",
    }


@pytest.mark.parametrize(
    "name",
    [
        "RQC_ADMIN_DATABASE_URL",
        "RQC_CONTENT_DATABASE_URL",
        "RQC_ADMIN_AUTH_TOKEN",
        "RQC_INTERNAL_AUTH_TOKEN",
        "RQC_CONTENT_ARTIFACT_ROOT",
        "RQC_DEPLOY_ENV",
    ],
)
def test_admin_validation_requires_private_control_plane_settings(
    admin_env: dict[str, str], name: str
) -> None:
    admin_env[name] = "   "

    with pytest.raises(SettingsError, match=name):
        RuntimeSettings.from_env(admin_env).validate_admin()


def test_admin_validation_rejects_a_relative_artifact_root(
    admin_env: dict[str, str],
) -> None:
    admin_env["RQC_CONTENT_ARTIFACT_ROOT"] = "artifacts"

    with pytest.raises(SettingsError, match="RQC_CONTENT_ARTIFACT_ROOT.*absolute"):
        RuntimeSettings.from_env(admin_env).validate_admin()


def test_admin_and_internal_tokens_must_differ(admin_env: dict[str, str]) -> None:
    admin_env["RQC_INTERNAL_AUTH_TOKEN"] = admin_env["RQC_ADMIN_AUTH_TOKEN"]

    with pytest.raises(SettingsError, match="must differ"):
        RuntimeSettings.from_env(admin_env).validate_admin()


def test_admin_validation_rejects_decoded_admin_content_role_alias_without_leak(
    admin_env: dict[str, str],
) -> None:
    admin_env["RQC_ADMIN_DATABASE_URL"] = (
        "postgresql+psycopg://content%2Drole:admin-secret@db/admin"
    )
    admin_env["RQC_CONTENT_DATABASE_URL"] = (
        "postgresql+psycopg://content-role:content-secret@db/content"
    )

    with pytest.raises(SettingsError) as raised:
        RuntimeSettings.from_env(admin_env).validate_admin()

    message = str(raised.value)
    assert message == "Admin database role must differ from content database role"
    assert "content-role" not in message
    assert "secret" not in message


def test_admin_validation_rejects_admin_runtime_role_alias_when_runtime_dsn_is_available(
    admin_env: dict[str, str],
) -> None:
    admin_env["RQC_ADMIN_DATABASE_URL"] = "postgresql+psycopg://runtime-role:admin-secret@db/admin"
    admin_env["RQC_DATABASE_URL"] = "postgresql+psycopg://runtime-role:runtime-secret@db/runtime"

    with pytest.raises(SettingsError) as raised:
        RuntimeSettings.from_env(admin_env).validate_admin()

    message = str(raised.value)
    assert message == "Admin database role must differ from runtime database role"
    assert "runtime-role" not in message
    assert "secret" not in message


@pytest.mark.parametrize(
    "variable",
    ("RQC_ADMIN_DATABASE_URL", "RQC_CONTENT_DATABASE_URL", "RQC_DATABASE_URL"),
)
def test_admin_validation_rejects_a_database_dsn_without_a_role(
    admin_env: dict[str, str],
    variable: str,
) -> None:
    if variable == "RQC_DATABASE_URL":
        admin_env[variable] = "postgresql+psycopg://db/runtime"
    else:
        database = "admin" if variable == "RQC_ADMIN_DATABASE_URL" else "content"
        admin_env[variable] = f"postgresql+psycopg://db/{database}"

    with pytest.raises(
        SettingsError,
        match="Admin database credential configuration is invalid",
    ):
        RuntimeSettings.from_env(admin_env).validate_admin()


def test_non_admin_development_validation_still_allows_no_internal_token() -> None:
    settings = RuntimeSettings.from_env(
        {
            "RQC_ENV": "development",
            "RQC_AUTH_MODE": "local",
            "RQC_ASSESSMENT_MODE": "inline",
        }
    )

    settings.validate_api()


def test_admin_config_is_independent_of_runtime_provider_and_media_settings(
    admin_env: dict[str, str],
) -> None:
    settings = RuntimeSettings.from_env(admin_env)

    settings.validate_admin()
    assert settings.provider_api_key is None
    assert settings.assessment_mode is None
    assert settings.tts_base_url is None
    assert settings.vod_base_url is None


@pytest.mark.parametrize("deploy_environment", ["production", "canary", "staging"])
def test_admin_preserves_the_exact_nonblank_deployment_label(
    admin_env: dict[str, str], deploy_environment: str
) -> None:
    admin_env["RQC_DEPLOY_ENV"] = deploy_environment

    settings = RuntimeSettings.from_env(admin_env)

    settings.validate_admin()
    assert settings.deploy_environment == deploy_environment


def test_admin_parses_bootstrap_owner_host_and_port(admin_env: dict[str, str]) -> None:
    admin_env.update(
        {
            "RQC_ADMIN_BOOTSTRAP_OWNER_ID": "  owner-1  ",
            "RQC_ADMIN_API_HOST": "127.0.0.1",
            "RQC_ADMIN_API_PORT": "9091",
        }
    )

    settings = RuntimeSettings.from_env(admin_env)

    assert settings.admin_database_url == admin_env["RQC_ADMIN_DATABASE_URL"]
    assert settings.admin_auth_token == "admin-secret"
    assert settings.content_artifact_root == Path(admin_env["RQC_CONTENT_ARTIFACT_ROOT"])
    assert settings.admin_bootstrap_owner_id == "owner-1"
    assert settings.admin_api_host == "127.0.0.1"
    assert settings.admin_api_port == 9091


@pytest.mark.parametrize(
    ("raw_port", "message"),
    [
        ("0", "RQC_ADMIN_API_PORT must be between 1 and 65535"),
        ("65536", "RQC_ADMIN_API_PORT must be between 1 and 65535"),
        ("-1", "RQC_ADMIN_API_PORT must be between 1 and 65535"),
        ("not-a-port", "RQC_ADMIN_API_PORT must be an integer"),
    ],
)
def test_admin_api_port_rejects_invalid_socket_values(
    admin_env: dict[str, str], raw_port: str, message: str
) -> None:
    admin_env["RQC_ADMIN_API_PORT"] = raw_port

    with pytest.raises(SettingsError, match=f"^{message}$"):
        RuntimeSettings.from_env(admin_env)


@pytest.mark.parametrize("raw_port", ["1", "65535"])
def test_admin_api_port_accepts_inclusive_socket_bounds(
    admin_env: dict[str, str], raw_port: str
) -> None:
    admin_env["RQC_ADMIN_API_PORT"] = raw_port

    assert RuntimeSettings.from_env(admin_env).admin_api_port == int(raw_port)


def test_admin_engine_uses_its_dedicated_dsn_and_connection_policy(
    monkeypatch: pytest.MonkeyPatch, admin_env: dict[str, str]
) -> None:
    admin_env.update(
        {
            "RQC_DB_POOL_SIZE": "7",
            "RQC_DB_MAX_OVERFLOW": "3",
            "RQC_DB_POOL_TIMEOUT_SECONDS": "11",
            "RQC_DB_POOL_RECYCLE_SECONDS": "222",
            "RQC_DB_CONNECT_TIMEOUT_SECONDS": "9",
            "RQC_DB_STATEMENT_TIMEOUT_MS": "4567",
        }
    )
    create_engine = Mock(return_value=Mock(spec=sa.Engine))
    monkeypatch.setattr(sa, "create_engine", create_engine)

    build_postgres_engine(RuntimeSettings.from_env(admin_env), role="admin")

    assert create_engine.call_args.args == (admin_env["RQC_ADMIN_DATABASE_URL"],)
    assert create_engine.call_args.kwargs == {
        "future": True,
        "hide_parameters": True,
        "pool_pre_ping": True,
        "pool_size": 7,
        "max_overflow": 3,
        "pool_timeout": 11.0,
        "pool_recycle": 222,
        "connect_args": {
            "connect_timeout": 9,
            "application_name": "relationship-quest-chat-admin",
            "options": "-c statement_timeout=4567",
        },
    }


def test_generation_worker_requires_enqueue_database_runtime(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RQC_ASSESSMENT_MODE", "enqueue")
    monkeypatch.setenv("RQC_DATABASE_URL", "postgresql+psycopg://rqc:rqc@localhost/rqc")

    assert RuntimeSettings.from_env().database_url is not None


def test_enqueue_mode_rejects_a_missing_runtime_database(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Catch an enqueue configuration silently selecting the in-memory outbox."""
    monkeypatch.setenv("RQC_ASSESSMENT_MODE", "enqueue")
    monkeypatch.delenv("RQC_DATABASE_URL", raising=False)

    with pytest.raises(SettingsError, match="RQC_DATABASE_URL"):
        RuntimeSettings.from_env().validate_api()


@pytest.fixture
def production_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RQC_ENV", "production")
    monkeypatch.setenv("RQC_DATABASE_URL", "postgresql+psycopg://runtime:secret@db/chat")
    monkeypatch.setenv("RQC_AUTH_MODE", "trusted-header")
    monkeypatch.setenv("RQC_INTERNAL_AUTH_TOKEN", "internal-secret")
    monkeypatch.setenv("GEMINI_API_KEY", "provider-secret")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("RQC_ASSESSMENT_MODE", "enqueue")
    monkeypatch.setenv("RQC_TEXT_ONLY_BETA", "true")


@pytest.mark.parametrize(
    "name",
    [
        "RQC_DATABASE_URL",
        "RQC_AUTH_MODE",
        "RQC_INTERNAL_AUTH_TOKEN",
        "GEMINI_API_KEY",
        "RQC_ASSESSMENT_MODE",
        "RQC_TEXT_ONLY_BETA",
    ],
)
def test_production_requires_every_critical_setting(
    monkeypatch: pytest.MonkeyPatch, production_env: None, name: str
) -> None:
    monkeypatch.delenv(name)

    with pytest.raises(SettingsError, match=name):
        RuntimeSettings.from_env().validate_api()


def test_production_never_falls_back_to_in_memory(production_env: None) -> None:
    settings = RuntimeSettings.from_env()

    assert settings.database_url == "postgresql+psycopg://runtime:secret@db/chat"
    settings.validate_api()


def test_production_requires_text_only_beta(
    monkeypatch: pytest.MonkeyPatch, production_env: None
) -> None:
    monkeypatch.delenv("RQC_TEXT_ONLY_BETA", raising=False)

    with pytest.raises(SettingsError, match="RQC_TEXT_ONLY_BETA"):
        RuntimeSettings.from_env().validate_api()


@pytest.mark.parametrize("value", ["true", "TRUE", "TrUe"])
def test_text_only_beta_accepts_case_insensitive_true(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("RQC_TEXT_ONLY_BETA", value)

    assert RuntimeSettings.from_env().text_only_beta is True


@pytest.mark.parametrize("value", ["false", "FALSE", "FaLsE"])
def test_text_only_beta_accepts_case_insensitive_false(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("RQC_TEXT_ONLY_BETA", value)

    assert RuntimeSettings.from_env().text_only_beta is False


def test_text_only_beta_defaults_to_false_outside_production(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RQC_ENV", "development")
    monkeypatch.delenv("RQC_TEXT_ONLY_BETA", raising=False)

    assert RuntimeSettings.from_env().text_only_beta is False


def test_text_only_beta_rejects_invalid_values(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RQC_TEXT_ONLY_BETA", "yes")

    with pytest.raises(SettingsError, match="RQC_TEXT_ONLY_BETA"):
        RuntimeSettings.from_env()


@pytest.mark.parametrize(
    ("value", "expected"),
    [(None, False), ("false", False), ("TRUE", True)],
)
def test_generated_session_opening_flag_is_explicit_and_defaults_off(
    monkeypatch: pytest.MonkeyPatch,
    value: str | None,
    expected: bool,
) -> None:
    if value is None:
        monkeypatch.delenv("RQC_GENERATED_SESSION_OPENING_ENABLED", raising=False)
    else:
        monkeypatch.setenv("RQC_GENERATED_SESSION_OPENING_ENABLED", value)

    assert RuntimeSettings.from_env().generated_session_opening_enabled is expected


def test_generated_session_opening_flag_rejects_invalid_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RQC_GENERATED_SESSION_OPENING_ENABLED", "yes")

    with pytest.raises(SettingsError, match="RQC_GENERATED_SESSION_OPENING_ENABLED"):
        RuntimeSettings.from_env()


def test_development_allows_explicit_local_in_memory(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RQC_ENV", "development")
    monkeypatch.setenv("RQC_AUTH_MODE", "local")
    monkeypatch.setenv("RQC_ASSESSMENT_MODE", "inline")
    monkeypatch.delenv("RQC_DATABASE_URL", raising=False)

    settings = RuntimeSettings.from_env()

    settings.validate_api()
    assert settings.database_url is None


def test_worker_lease_must_exceed_provider_timeout(
    monkeypatch: pytest.MonkeyPatch, production_env: None
) -> None:
    monkeypatch.setenv("RQC_PROVIDER_TIMEOUT_SECONDS", "120")
    monkeypatch.setenv("RQC_WORKER_LEASE_SECONDS", "120")

    with pytest.raises(SettingsError, match="RQC_WORKER_LEASE_SECONDS"):
        RuntimeSettings.from_env().validate_worker()


@pytest.mark.parametrize("role", ["migration", "content"])
def test_production_jobs_require_dedicated_database_credentials(
    production_env: None, role: str
) -> None:
    settings = RuntimeSettings.from_env()

    with pytest.raises(SettingsError, match=f"RQC_{role.upper()}_DATABASE_URL"):
        settings.validate_job(role)


def test_local_jobs_may_explicitly_reuse_runtime_database_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RQC_ENV", "development")
    monkeypatch.setenv("RQC_DATABASE_URL", "postgresql+psycopg://rqc:rqc@localhost/rqc")

    settings = RuntimeSettings.from_env()

    settings.validate_job("migration")
    assert settings.database_url_for("migration") == settings.database_url


def test_parser_rejects_non_positive_pool_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RQC_DB_POOL_SIZE", "0")

    with pytest.raises(SettingsError, match="RQC_DB_POOL_SIZE"):
        RuntimeSettings.from_env()


def test_generation_max_in_flight_defaults_to_8(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("RQC_GENERATION_MAX_IN_FLIGHT", raising=False)
    assert RuntimeSettings.from_env().generation_max_in_flight == 8


def test_assessment_batch_and_max_in_flight_have_separate_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("RQC_ASSESSMENT_BATCH_SIZE", raising=False)
    monkeypatch.delenv("RQC_ASSESSMENT_MAX_IN_FLIGHT", raising=False)

    settings = RuntimeSettings.from_env()

    assert settings.assessment_batch_size == 4
    assert settings.assessment_max_in_flight == 4


def test_validate_worker_rejects_a_pool_smaller_than_assessment_k_plus_two(
    monkeypatch: pytest.MonkeyPatch, production_env: None
) -> None:
    monkeypatch.setenv("RQC_ASSESSMENT_MAX_IN_FLIGHT", "9")
    monkeypatch.setenv("RQC_DB_POOL_SIZE", "5")
    monkeypatch.setenv("RQC_DB_MAX_OVERFLOW", "5")

    with pytest.raises(SettingsError, match="RQC_ASSESSMENT_MAX_IN_FLIGHT"):
        RuntimeSettings.from_env().validate_worker()


def test_validate_generation_rejects_a_pool_smaller_than_k_plus_two(
    monkeypatch: pytest.MonkeyPatch, production_env: None
) -> None:
    monkeypatch.setenv("RQC_GENERATION_MAX_IN_FLIGHT", "32")
    monkeypatch.setenv("RQC_DB_POOL_SIZE", "5")
    monkeypatch.setenv("RQC_DB_MAX_OVERFLOW", "5")
    with pytest.raises(SettingsError, match="RQC_GENERATION_MAX_IN_FLIGHT"):
        RuntimeSettings.from_env().validate_generation()


def test_validate_worker_does_not_apply_the_generation_pool_rule(
    monkeypatch: pytest.MonkeyPatch, production_env: None
) -> None:
    monkeypatch.setenv("RQC_GENERATION_MAX_IN_FLIGHT", "32")
    monkeypatch.setenv("RQC_DB_POOL_SIZE", "5")
    monkeypatch.setenv("RQC_DB_MAX_OVERFLOW", "5")
    RuntimeSettings.from_env().validate_worker()


def test_validate_generation_does_not_apply_the_assessment_pool_rule(
    monkeypatch: pytest.MonkeyPatch, production_env: None
) -> None:
    monkeypatch.setenv("RQC_ASSESSMENT_MAX_IN_FLIGHT", "32")
    monkeypatch.setenv("RQC_GENERATION_MAX_IN_FLIGHT", "4")
    monkeypatch.setenv("RQC_DB_POOL_SIZE", "5")
    monkeypatch.setenv("RQC_DB_MAX_OVERFLOW", "1")
    monkeypatch.setenv("RQC_INLINE_DB_MAX_CONCURRENCY", "6")

    RuntimeSettings.from_env().validate_generation()


def test_validate_presentation_passes_without_provider_credentials(
    monkeypatch: pytest.MonkeyPatch, production_env: None
) -> None:
    """인프라는 provider 키를 assessment에만 주입한다 — presentation은 없이 부팅한다."""

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("RQC_AUTH_MODE", raising=False)
    monkeypatch.delenv("RQC_ASSESSMENT_MODE", raising=False)
    monkeypatch.setenv("RQC_GENERATION_MAX_IN_FLIGHT", "2")
    monkeypatch.setenv("RQC_DB_POOL_SIZE", "5")
    monkeypatch.setenv("RQC_DB_MAX_OVERFLOW", "3")

    RuntimeSettings.from_env().validate_presentation()


def test_validate_presentation_still_requires_db_and_internal_token(
    monkeypatch: pytest.MonkeyPatch, production_env: None
) -> None:
    monkeypatch.delenv("RQC_INTERNAL_AUTH_TOKEN", raising=False)

    with pytest.raises(SettingsError, match="RQC_INTERNAL_AUTH_TOKEN"):
        RuntimeSettings.from_env().validate_presentation()


def test_validate_presentation_rejects_a_pool_smaller_than_its_batch_plus_two(
    monkeypatch: pytest.MonkeyPatch, production_env: None
) -> None:
    monkeypatch.setenv("RQC_GENERATION_MAX_IN_FLIGHT", "32")
    monkeypatch.setenv("RQC_DB_POOL_SIZE", "5")
    monkeypatch.setenv("RQC_DB_MAX_OVERFLOW", "5")

    with pytest.raises(SettingsError, match="RQC_GENERATION_MAX_IN_FLIGHT"):
        RuntimeSettings.from_env().validate_presentation()


_CHAT_DB_SHARED = {"CHAT_DB_HOST": "db", "CHAT_DB_PORT": "5432", "CHAT_DB_NAME": "chat"}
_CHAT_DB_ROLES = {
    "CHAT_DB_RUNTIME_USER": "chat_runtime",
    "CHAT_DB_RUNTIME_PASSWORD": "runtime-secret",
    "CHAT_DB_MIGRATION_USER": "chat_migrator",
    "CHAT_DB_MIGRATION_PASSWORD": "migration-secret",
    "CHAT_DB_CONTENT_USER": "chat_content",
    "CHAT_DB_CONTENT_PASSWORD": "content-secret",
    "CHAT_DB_ADMIN_USER": "chat_admin",
    "CHAT_DB_ADMIN_PASSWORD": "admin-secret",
}


def test_runtime_settings_assemble_every_role_from_chat_db_pieces() -> None:
    settings = RuntimeSettings.from_env({**_CHAT_DB_SHARED, **_CHAT_DB_ROLES})

    for role, user, secret in (
        ("runtime", "chat_runtime", "runtime-secret"),
        ("migration", "chat_migrator", "migration-secret"),
        ("content", "chat_content", "content-secret"),
        ("admin", "chat_admin", "admin-secret"),
    ):
        url = settings.database_url_for(role)
        assert url == f"postgresql+psycopg://{user}:{secret}@db:5432/chat"


def test_runtime_settings_whole_url_override_is_independent_per_role() -> None:
    override = "postgresql+psycopg://legacy:legacy-secret@elsewhere:5432/chat"
    settings = RuntimeSettings.from_env(
        {**_CHAT_DB_SHARED, **_CHAT_DB_ROLES, "RQC_MIGRATION_DATABASE_URL": override}
    )

    assert settings.migration_database_url == override
    assert settings.database_url == "postgresql+psycopg://chat_runtime:runtime-secret@db:5432/chat"


def test_runtime_settings_reject_malformed_chat_db_port_without_leaking_values() -> None:
    with pytest.raises(SettingsError, match="CHAT_DB_PORT") as excinfo:
        RuntimeSettings.from_env({**_CHAT_DB_SHARED, **_CHAT_DB_ROLES, "CHAT_DB_PORT": "abc"})
    assert "secret" not in str(excinfo.value)


@pytest.mark.parametrize("role", ["migration", "content"])
def test_job_error_names_both_env_var_forms(production_env: None, role: str) -> None:
    with pytest.raises(SettingsError) as excinfo:
        RuntimeSettings.from_env().validate_job(role)

    message = str(excinfo.value)
    assert f"RQC_{role.upper()}_DATABASE_URL" in message
    assert f"CHAT_DB_{role.upper()}_USER" in message
    assert "CHAT_DB_HOST" in message
