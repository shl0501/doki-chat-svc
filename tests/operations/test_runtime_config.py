from __future__ import annotations

import pytest

from relationship_quest_chat.config import RuntimeSettings, SettingsError


def test_development_validation_allows_no_internal_token() -> None:
    settings = RuntimeSettings.from_env(
        {
            "RQC_ENV": "development",
            "RQC_AUTH_MODE": "local",
        }
    )

    settings.validate_api()


def test_generation_worker_requires_enqueue_database_runtime(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RQC_DATABASE_URL", "postgresql+psycopg://rqc:rqc@localhost/rqc")

    assert RuntimeSettings.from_env().database_url is not None


@pytest.fixture
def production_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RQC_ENV", "production")
    monkeypatch.setenv("RQC_DATABASE_URL", "postgresql+psycopg://runtime:secret@db/chat")
    monkeypatch.setenv("RQC_AUTH_MODE", "trusted-header")
    monkeypatch.setenv("RQC_INTERNAL_AUTH_TOKEN", "internal-secret")
    monkeypatch.setenv("GEMINI_API_KEY", "provider-secret")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("RQC_TEXT_ONLY_BETA", "true")


@pytest.mark.parametrize(
    "name",
    [
        "RQC_DATABASE_URL",
        "RQC_AUTH_MODE",
        "RQC_INTERNAL_AUTH_TOKEN",
        "GEMINI_API_KEY",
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


def test_development_allows_explicit_local_in_memory(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RQC_ENV", "development")
    monkeypatch.setenv("RQC_AUTH_MODE", "local")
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


def test_voice_live_channel_ttl_reads_new_env_name(monkeypatch) -> None:
    monkeypatch.setenv("RQC_VOICE_LIVE_CHANNEL_TTL_SECONDS", "12.5")
    settings = RuntimeSettings.from_env()
    assert settings.voice_live_channel_ttl_seconds == 12.5
    assert not hasattr(settings, "presentation_live_channel_ttl_seconds")
    assert not hasattr(settings, "vod_base_url")


_CHAT_DB_SHARED = {"CHAT_DB_HOST": "db", "CHAT_DB_PORT": "5432", "CHAT_DB_NAME": "chat"}
_CHAT_DB_ROLES = {
    "CHAT_DB_RUNTIME_USER": "chat_runtime",
    "CHAT_DB_RUNTIME_PASSWORD": "runtime-secret",
    "CHAT_DB_MIGRATION_USER": "chat_migrator",
    "CHAT_DB_MIGRATION_PASSWORD": "migration-secret",
    "CHAT_DB_CONTENT_USER": "chat_content",
    "CHAT_DB_CONTENT_PASSWORD": "content-secret",
}


def test_runtime_settings_assemble_every_role_from_chat_db_pieces() -> None:
    settings = RuntimeSettings.from_env({**_CHAT_DB_SHARED, **_CHAT_DB_ROLES})

    for role, user, secret in (
        ("runtime", "chat_runtime", "runtime-secret"),
        ("migration", "chat_migrator", "migration-secret"),
        ("content", "chat_content", "content-secret"),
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


def test_concurrency_storage_flags_default_on_and_reach_http_repository(monkeypatch):
    from relationship_quest_chat.adapters.http import app as app_module

    defaults = RuntimeSettings.from_env({})
    assert defaults.run_events_enabled is True
    assert defaults.session_heads_enabled is True
    assert defaults.execution_state_enabled is True
    monkeypatch.setenv("RQC_ENV", "development")
    monkeypatch.setenv("RQC_AUTH_MODE", "local")
    monkeypatch.setenv("RQC_DATABASE_URL", "postgresql+psycopg://unused:unused@localhost/unused")
    monkeypatch.setenv("RQC_RUN_EVENTS_ENABLED", "false")
    monkeypatch.setenv("RQC_SESSION_HEADS_ENABLED", "false")
    monkeypatch.setenv("RQC_EXECUTION_STATE_ENABLED", "false")
    store = app_module._build_default_store()
    repository = store._repository
    try:
        assert repository._run_events_enabled is False
        assert repository.session_heads_enabled is False
        assert repository.execution_state_enabled is False
    finally:
        repository._engine.dispose()
