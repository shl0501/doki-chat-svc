from __future__ import annotations

import pytest

from relationship_quest_chat.config import RuntimeSettings, SettingsError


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
