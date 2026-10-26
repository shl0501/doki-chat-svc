from __future__ import annotations

import pytest

from relationship_quest_chat.config import RuntimeSettings, SettingsError, auth_mode_from_env
from tests.support.settings import settings_from

DEPLOYED = ["prod", "dev"]
ENVIRONMENTS = ["prod", "dev", "local"]


@pytest.mark.parametrize("value, expected", [(None, False), ("true", True), ("false", False)])
def test_chip_run_events_publish_setting(value, expected) -> None:
    env = {} if value is None else {"RQC_CHIP_RUN_EVENTS_PUBLISH": value}
    assert settings_from(env).chip_run_events_publish is expected


def test_chip_run_events_publish_rejects_invalid_boolean() -> None:
    with pytest.raises(SettingsError, match="RQC_CHIP_RUN_EVENTS_PUBLISH"):
        settings_from({"RQC_CHIP_RUN_EVENTS_PUBLISH": "yes"})


# ---------------------------------------------------------------- RQC_ENV itself


def test_rqc_env_is_required() -> None:
    with pytest.raises(SettingsError, match="RQC_ENV is required"):
        RuntimeSettings.from_env({})


@pytest.mark.parametrize("value", ["development", "test", "production", "staging", "PROD", ""])
def test_rqc_env_rejects_legacy_and_unknown_values(value: str) -> None:
    with pytest.raises(SettingsError, match="RQC_ENV"):
        RuntimeSettings.from_env({"RQC_ENV": value})


@pytest.mark.parametrize("environment", ENVIRONMENTS)
def test_rqc_env_flags(environment: str) -> None:
    settings = RuntimeSettings.from_env({"RQC_ENV": environment})

    assert settings.environment == environment
    assert settings.is_deployed is (environment in DEPLOYED)
    assert settings.is_local is (environment == "local")


# ------------------------------------------------------------ deployed strictness


@pytest.fixture(params=DEPLOYED)
def deployed_env(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> str:
    """Minimum environment a deployed API accepts. prod and dev are the same world."""

    monkeypatch.setenv("RQC_ENV", request.param)
    monkeypatch.setenv("RQC_DATABASE_URL", "postgresql+psycopg://runtime:secret@db/chat")
    monkeypatch.setenv("RQC_INTERNAL_AUTH_TOKEN", "internal-secret")
    monkeypatch.setenv("RQC_TTS_BASE_URL", "http://voice:8020")
    monkeypatch.setenv("GEMINI_API_KEY", "provider-secret")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("RQC_AUTH_MODE", raising=False)
    monkeypatch.delenv("RQC_TEXT_ONLY_BETA", raising=False)
    return request.param


@pytest.mark.parametrize(
    "name",
    ["RQC_DATABASE_URL", "RQC_INTERNAL_AUTH_TOKEN", "RQC_TTS_BASE_URL", "GEMINI_API_KEY"],
)
def test_deployed_api_requires_every_critical_input(
    monkeypatch: pytest.MonkeyPatch, deployed_env: str, name: str
) -> None:
    monkeypatch.delenv(name)

    with pytest.raises(SettingsError, match=name):
        RuntimeSettings.from_env().validate_api()


def test_deployed_never_falls_back_to_in_memory(deployed_env: str) -> None:
    settings = RuntimeSettings.from_env()

    assert settings.database_url == "postgresql+psycopg://runtime:secret@db/chat"
    settings.validate_api()


def test_deployed_api_does_not_require_the_text_only_switch(deployed_env: str) -> None:
    """The switch is a plain setting; RQC_ENV never dictates its value."""

    settings = RuntimeSettings.from_env()

    assert settings.text_only_beta is False
    settings.validate_api()


@pytest.mark.parametrize("name", ["RQC_INTERNAL_AUTH_TOKEN", "RQC_TTS_BASE_URL"])
def test_deployed_worker_does_not_require_api_only_inputs(
    monkeypatch: pytest.MonkeyPatch, deployed_env: str, name: str
) -> None:
    """The worker's env profile carries neither input by design (IAM boundary)."""

    monkeypatch.delenv(name)

    RuntimeSettings.from_env().validate_worker()


@pytest.mark.parametrize("name", ["RQC_DATABASE_URL", "GEMINI_API_KEY"])
def test_deployed_worker_requires_runtime_inputs(
    monkeypatch: pytest.MonkeyPatch, deployed_env: str, name: str
) -> None:
    monkeypatch.delenv(name)

    with pytest.raises(SettingsError, match=name):
        RuntimeSettings.from_env().validate_worker()


def test_local_validation_allows_no_internal_token() -> None:
    settings_from({"RQC_AUTH_MODE": "local"}).validate_api()


def test_local_allows_explicit_in_memory(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RQC_ENV", "local")
    monkeypatch.setenv("RQC_AUTH_MODE", "local")
    monkeypatch.delenv("RQC_DATABASE_URL", raising=False)

    settings = RuntimeSettings.from_env()

    settings.validate_api()
    assert settings.database_url is None


def test_local_does_not_require_tts_base_url() -> None:
    settings_from({}).validate_api()


# ------------------------------------------------------------------- auth mode


@pytest.mark.parametrize("environment", DEPLOYED)
@pytest.mark.parametrize("override", [None, "local", "trusted-header"])
def test_deployed_auth_mode_is_derived_from_the_environment(
    environment: str, override: str | None
) -> None:
    env = {"RQC_ENV": environment}
    if override is not None:
        env["RQC_AUTH_MODE"] = override

    settings = RuntimeSettings.from_env(env)

    assert settings.auth_mode == "trusted-header"
    assert settings.auth_mode_override == override
    assert auth_mode_from_env(env) == "trusted-header"


@pytest.mark.parametrize(
    "override, expected",
    [(None, "local"), ("local", "local"), ("trusted-header", "trusted-header")],
)
def test_local_auth_mode_defaults_to_local_and_honours_the_override(
    override: str | None, expected: str
) -> None:
    env = {"RQC_ENV": "local"}
    if override is not None:
        env["RQC_AUTH_MODE"] = override

    assert RuntimeSettings.from_env(env).auth_mode == expected
    assert auth_mode_from_env(env) == expected


@pytest.mark.parametrize("environment", ENVIRONMENTS)
def test_auth_mode_rejects_unknown_values(environment: str) -> None:
    with pytest.raises(SettingsError, match="RQC_AUTH_MODE"):
        RuntimeSettings.from_env({"RQC_ENV": environment, "RQC_AUTH_MODE": "header"})


# ------------------------------------------------------------------------ CORS


@pytest.mark.parametrize("environment", DEPLOYED)
def test_deployed_cors_origins_are_parsed_but_never_served(environment: str) -> None:
    settings = RuntimeSettings.from_env(
        {"RQC_ENV": environment, "RQC_CORS_ORIGINS": "https://app.example.com"}
    )

    assert settings.cors_origins == ("https://app.example.com",)
    assert settings.browser_cors_origins == ()


def test_local_cors_origins_default_to_the_dev_server_and_honour_the_list() -> None:
    assert settings_from({}).browser_cors_origins == (
        "http://127.0.0.1:5173",
        "http://localhost:5173",
    )
    configured = settings_from(
        {"RQC_CORS_ORIGINS": "https://app.example.com, https://admin.example.com"}
    )
    assert configured.browser_cors_origins == (
        "https://app.example.com",
        "https://admin.example.com",
    )


@pytest.mark.parametrize("environment", ENVIRONMENTS)
def test_cors_wildcard_is_refused_everywhere(environment: str) -> None:
    with pytest.raises(SettingsError, match="explicit origins"):
        RuntimeSettings.from_env({"RQC_ENV": environment, "RQC_CORS_ORIGINS": "*"})


# ------------------------------------------------------------- text-only switch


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


@pytest.mark.parametrize("environment", ENVIRONMENTS)
def test_text_only_beta_defaults_to_false_in_every_environment(environment: str) -> None:
    assert RuntimeSettings.from_env({"RQC_ENV": environment}).text_only_beta is False


def test_text_only_beta_rejects_invalid_values(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RQC_TEXT_ONLY_BETA", "yes")

    with pytest.raises(SettingsError, match="RQC_TEXT_ONLY_BETA"):
        RuntimeSettings.from_env()


# ------------------------------------------------------------- the rest as before


def test_generation_worker_requires_enqueue_database_runtime(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RQC_DATABASE_URL", "postgresql+psycopg://rqc:rqc@localhost/rqc")

    assert RuntimeSettings.from_env().database_url is not None


def test_worker_lease_must_exceed_provider_timeout(
    monkeypatch: pytest.MonkeyPatch, deployed_env: str
) -> None:
    monkeypatch.setenv("RQC_PROVIDER_TIMEOUT_SECONDS", "120")
    monkeypatch.setenv("RQC_WORKER_LEASE_SECONDS", "120")

    with pytest.raises(SettingsError, match="RQC_WORKER_LEASE_SECONDS"):
        RuntimeSettings.from_env().validate_worker()


@pytest.mark.parametrize("role", ["migration", "content"])
def test_deployed_jobs_require_dedicated_database_credentials(deployed_env: str, role: str) -> None:
    settings = RuntimeSettings.from_env()

    with pytest.raises(SettingsError, match=f"RQC_{role.upper()}_DATABASE_URL"):
        settings.validate_job(role)


def test_local_jobs_may_explicitly_reuse_runtime_database_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RQC_ENV", "local")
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


def test_assessment_batch_and_max_in_flight_have_separate_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("RQC_ASSESSMENT_BATCH_SIZE", raising=False)
    monkeypatch.delenv("RQC_ASSESSMENT_MAX_IN_FLIGHT", raising=False)

    settings = RuntimeSettings.from_env()

    assert settings.assessment_batch_size == 4
    assert settings.assessment_max_in_flight == 4


def test_validate_worker_rejects_a_pool_smaller_than_assessment_k_plus_two(
    monkeypatch: pytest.MonkeyPatch, deployed_env: str
) -> None:
    monkeypatch.setenv("RQC_ASSESSMENT_MAX_IN_FLIGHT", "9")
    monkeypatch.setenv("RQC_DB_POOL_SIZE", "5")
    monkeypatch.setenv("RQC_DB_MAX_OVERFLOW", "5")

    with pytest.raises(SettingsError, match="RQC_ASSESSMENT_MAX_IN_FLIGHT"):
        RuntimeSettings.from_env().validate_worker()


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
    settings = settings_from({**_CHAT_DB_SHARED, **_CHAT_DB_ROLES})

    for role, user, secret in (
        ("runtime", "chat_runtime", "runtime-secret"),
        ("migration", "chat_migrator", "migration-secret"),
        ("content", "chat_content", "content-secret"),
    ):
        url = settings.database_url_for(role)
        assert url == f"postgresql+psycopg://{user}:{secret}@db:5432/chat"


def test_runtime_settings_whole_url_override_is_independent_per_role() -> None:
    override = "postgresql+psycopg://legacy:legacy-secret@elsewhere:5432/chat"
    settings = settings_from(
        {**_CHAT_DB_SHARED, **_CHAT_DB_ROLES, "RQC_MIGRATION_DATABASE_URL": override}
    )

    assert settings.migration_database_url == override
    assert settings.database_url == "postgresql+psycopg://chat_runtime:runtime-secret@db:5432/chat"


def test_runtime_settings_reject_malformed_chat_db_port_without_leaking_values() -> None:
    with pytest.raises(SettingsError, match="CHAT_DB_PORT") as excinfo:
        settings_from({**_CHAT_DB_SHARED, **_CHAT_DB_ROLES, "CHAT_DB_PORT": "abc"})
    assert "secret" not in str(excinfo.value)


@pytest.mark.parametrize("role", ["migration", "content"])
def test_job_error_names_both_env_var_forms(deployed_env: str, role: str) -> None:
    with pytest.raises(SettingsError) as excinfo:
        RuntimeSettings.from_env().validate_job(role)

    message = str(excinfo.value)
    assert f"RQC_{role.upper()}_DATABASE_URL" in message
    assert f"CHAT_DB_{role.upper()}_USER" in message
    assert "CHAT_DB_HOST" in message


def test_concurrency_storage_flags_defaults_and_reach_http_repository(monkeypatch):
    from relationship_quest_chat.adapters.http import app as app_module

    defaults = RuntimeSettings.from_env()
    # run-events 는 api-svc 소비자(CHAT_RUN_EVENTS_ENABLED, 기본 false)와 짝이라 꺼진 채로 시작한다.
    assert defaults.run_events_enabled is False
    assert defaults.chip_run_events_publish is False
    assert defaults.session_heads_enabled is True
    assert defaults.execution_state_enabled is True
    monkeypatch.setenv("RQC_ENV", "local")
    monkeypatch.setenv("RQC_AUTH_MODE", "local")
    monkeypatch.setenv("RQC_DATABASE_URL", "postgresql+psycopg://unused:unused@localhost/unused")
    monkeypatch.setenv("RQC_RUN_EVENTS_ENABLED", "true")
    monkeypatch.setenv("RQC_SESSION_HEADS_ENABLED", "false")
    monkeypatch.setenv("RQC_EXECUTION_STATE_ENABLED", "false")
    store = app_module._build_default_store()
    repository = store._repository
    try:
        assert repository._run_events_enabled is True
        assert repository.session_heads_enabled is False
        assert repository.execution_state_enabled is False
    finally:
        repository._engine.dispose()
