"""Typed process configuration for the chat service.

Parsing is intentionally side-effect free: importing this module never loads dotenv,
opens a database connection, or constructs a provider client.  Entrypoints choose the
validation method for their role immediately before assembling dependencies.
"""

from __future__ import annotations

import math
import os
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from sqlalchemy.engine import URL

from relationship_quest_chat.domain.turn_output import GenerationExecutionMode, TtsDispatchMode

Environment = Literal["development", "test", "production"]
DatabaseRole = Literal["runtime", "migration", "content"]

_SHARED_DATABASE_ENV = ("CHAT_DB_HOST", "CHAT_DB_PORT", "CHAT_DB_NAME")
_ROLE_DATABASE_ENV: dict[DatabaseRole, tuple[str, str, str]] = {
    "runtime": ("RQC_DATABASE_URL", "CHAT_DB_RUNTIME_USER", "CHAT_DB_RUNTIME_PASSWORD"),
    "migration": (
        "RQC_MIGRATION_DATABASE_URL",
        "CHAT_DB_MIGRATION_USER",
        "CHAT_DB_MIGRATION_PASSWORD",
    ),
    "content": (
        "RQC_CONTENT_DATABASE_URL",
        "CHAT_DB_CONTENT_USER",
        "CHAT_DB_CONTENT_PASSWORD",
    ),
}


class SettingsError(RuntimeError):
    """An environment value is invalid or insufficient for the selected process role."""


def env_var_hint(role: DatabaseRole) -> str:
    """Name both supported credential forms without rendering credential values."""

    override, user, password = _ROLE_DATABASE_ENV[role]
    shared = "/".join(_SHARED_DATABASE_ENV)
    return f"{override} (or {shared} + {user}/{password})"


def _resolve_database_url(env: Mapping[str, str], role: DatabaseRole) -> str | None:
    """Resolve one runtime/job DSN from a whole URL or infrastructure-owned pieces."""

    override, user_var, password_var = _ROLE_DATABASE_ENV[role]
    override_value = _optional(env, override)
    if override_value is not None:
        return override_value
    host_var, port_var, name_var = _SHARED_DATABASE_ENV
    names = (host_var, port_var, name_var, user_var, password_var)
    pieces = {name: _optional(env, name) for name in names}
    if any(value is None for value in pieces.values()):
        return None
    try:
        port = int(pieces[port_var] or "")
    except ValueError:
        raise SettingsError(f"{port_var} must be an integer") from None
    if not 1 <= port <= 65_535:
        raise SettingsError(f"{port_var} must be between 1 and 65535")
    return URL.create(
        drivername="postgresql+psycopg",
        username=pieces[user_var],
        password=pieces[password_var],
        host=pieces[host_var],
        port=port,
        database=pieces[name_var],
    ).render_as_string(hide_password=False)


def _optional(env: Mapping[str, str], name: str) -> str | None:
    value = env.get(name)
    if value is None:
        return None
    value = value.strip()
    return value or None


def _string(env: Mapping[str, str], name: str, default: str | None = None) -> str | None:
    return _optional(env, name) or default


def _positive_int(env: Mapping[str, str], name: str, default: int) -> int:
    raw = _optional(env, name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError as error:
        raise SettingsError(f"{name} must be an integer") from error
    if value <= 0:
        raise SettingsError(f"{name} must be greater than zero")
    return value


def _nonnegative_int(env: Mapping[str, str], name: str, default: int) -> int:
    raw = _optional(env, name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError as error:
        raise SettingsError(f"{name} must be an integer") from error
    if value < 0:
        raise SettingsError(f"{name} must be zero or greater")
    return value


def _boolean(env: Mapping[str, str], name: str, default: bool) -> bool:
    raw = env.get(name)
    if raw is None:
        return default
    normalized = raw.strip().lower()
    if normalized == "true":
        return True
    if normalized == "false":
        return False
    raise SettingsError(f"{name} must be true or false")


def _tts_dispatch_mode(env: Mapping[str, str]) -> TtsDispatchMode:
    raw = _optional(env, "RQC_TTS_DISPATCH_MODE")
    if raw is None:
        return TtsDispatchMode.SENTENCE
    try:
        return TtsDispatchMode(raw)
    except ValueError as error:
        allowed = ", ".join(mode.value for mode in TtsDispatchMode)
        raise SettingsError(f"RQC_TTS_DISPATCH_MODE must be one of: {allowed}") from error


def _generation_execution_mode(env: Mapping[str, str]) -> GenerationExecutionMode:
    raw = _optional(env, "GENERATION_EXECUTION_MODE") or GenerationExecutionMode.WORKER.value
    try:
        return GenerationExecutionMode(raw)
    except ValueError as error:
        raise SettingsError("GENERATION_EXECUTION_MODE must be worker or inline") from error


def _positive_float(env: Mapping[str, str], name: str, default: float) -> float:
    raw = _optional(env, name)
    if raw is None:
        return default
    try:
        value = float(raw)
    except ValueError as error:
        raise SettingsError(f"{name} must be a number") from error
    if value <= 0:
        raise SettingsError(f"{name} must be greater than zero")
    return value


@dataclass(frozen=True, slots=True)
class RuntimeSettings:
    environment: Environment
    database_url: str | None
    migration_database_url: str | None
    content_database_url: str | None
    auth_mode: str | None
    internal_auth_token: str | None
    provider_api_key: str | None
    api_host: str
    api_port: int
    provider_max_concurrency: int
    provider_timeout_seconds: float
    db_pool_size: int
    db_max_overflow: int
    db_pool_timeout_seconds: float
    db_pool_recycle_seconds: int
    db_connect_timeout_seconds: int
    db_statement_timeout_ms: int
    worker_poll_seconds: float
    assessment_batch_size: int
    assessment_max_in_flight: int
    worker_lease_seconds: float
    worker_max_attempts: int
    assessment_retry_budget_seconds: float
    assessment_backoff_max_seconds: float
    worker_backoff_base_seconds: float
    generation_max_in_flight: int
    generation_execution_mode: GenerationExecutionMode
    inline_generation_max_in_flight: int
    inline_generation_max_waiters: int
    inline_generation_wait_timeout_seconds: float
    inline_db_max_concurrency: int
    inline_db_max_waiters: int
    inline_db_wait_timeout_seconds: float
    canonical_read_max_concurrency: int
    canonical_read_max_waiters: int
    canonical_read_wait_timeout_seconds: float
    lifecycle_commands_enabled: bool
    lifecycle_max_concurrency: int
    lifecycle_max_waiters: int
    lifecycle_wait_timeout_seconds: float
    lifecycle_role_partition_enabled: bool
    lifecycle_reserved_receipt: int
    lifecycle_reserved_lifecycle: int
    inline_role_partition_enabled: bool
    inline_reserved_renewal: int
    voice_live_channel_ttl_seconds: float
    text_only_beta: bool
    tts_base_url: str | None
    tts_internal_token: str | None
    tts_timeout_seconds: float
    tts_dispatch_mode: TtsDispatchMode
    cors_origins: tuple[str, ...]
    provider_max_waiters: int = 16
    provider_wait_timeout_seconds: float = 0.25
    provider_rpm: int = 0
    provider_tpm: int = 0
    generation_fleet_budget_path: str | None = None
    run_events_enabled: bool = False
    session_heads_enabled: bool = False
    execution_state_enabled: bool = False
    process_owned_generation_enabled: bool = False
    generation_observer_write_timeout_seconds: float = 5.0

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> RuntimeSettings:
        env = os.environ if environ is None else environ
        from relationship_quest_chat.adapters.llm.provider_budget import ProviderBudgetSettings

        try:
            provider_budget = ProviderBudgetSettings.from_env(env)
        except (ValueError, TypeError, OverflowError) as error:
            raise SettingsError(f"invalid RQC_PROVIDER budget: {error}") from error
        raw_environment = _string(env, "RQC_ENV", "development")
        if raw_environment not in {"development", "test", "production"}:
            raise SettingsError("RQC_ENV must be development, test, or production")
        raw_cors = _optional(env, "RQC_CORS_ORIGINS")
        # Whole RQC_*_DATABASE_URL wins; otherwise CHAT_DB_HOST/PORT/NAME +
        # CHAT_DB_<ROLE>_USER/PASSWORD are assembled; incomplete pieces mean "unset".
        database_url = _resolve_database_url(env, "runtime")
        migration_database_url = _resolve_database_url(env, "migration")
        content_database_url = _resolve_database_url(env, "content")
        settings = cls(
            environment=raw_environment,
            database_url=database_url,
            migration_database_url=migration_database_url,
            content_database_url=content_database_url,
            auth_mode=_optional(env, "RQC_AUTH_MODE"),
            internal_auth_token=_optional(env, "RQC_INTERNAL_AUTH_TOKEN"),
            # Content currently selects Gemini by default but OpenAI remains a supported
            # explicit model config.  Either credential proves a live provider is wired.
            provider_api_key=_optional(env, "GEMINI_API_KEY") or _optional(env, "OPENAI_API_KEY"),
            api_host=_string(env, "RQC_API_HOST", "0.0.0.0") or "0.0.0.0",
            api_port=_positive_int(env, "RQC_API_PORT", 8010),
            provider_max_concurrency=provider_budget.max_concurrency,
            provider_max_waiters=provider_budget.max_waiters,
            provider_wait_timeout_seconds=provider_budget.wait_timeout_seconds,
            provider_rpm=provider_budget.requests_per_minute,
            provider_tpm=provider_budget.tokens_per_minute,
            generation_fleet_budget_path=_optional(env, "RQC_GENERATION_FLEET_BUDGET_PATH"),
            run_events_enabled=_boolean(env, "RQC_RUN_EVENTS_ENABLED", False),
            session_heads_enabled=_boolean(env, "RQC_SESSION_HEADS_ENABLED", False),
            execution_state_enabled=_boolean(env, "RQC_EXECUTION_STATE_ENABLED", False),
            process_owned_generation_enabled=_boolean(
                env, "RQC_PROCESS_OWNED_GENERATION_ENABLED", False
            ),
            generation_observer_write_timeout_seconds=_positive_float(
                env, "RQC_GENERATION_OBSERVER_WRITE_TIMEOUT_SECONDS", 5.0
            ),
            provider_timeout_seconds=_positive_float(env, "RQC_PROVIDER_TIMEOUT_SECONDS", 60.0),
            db_pool_size=_positive_int(env, "RQC_DB_POOL_SIZE", 5),
            db_max_overflow=_nonnegative_int(env, "RQC_DB_MAX_OVERFLOW", 5),
            db_pool_timeout_seconds=_positive_float(env, "RQC_DB_POOL_TIMEOUT_SECONDS", 30.0),
            db_pool_recycle_seconds=_positive_int(env, "RQC_DB_POOL_RECYCLE_SECONDS", 1800),
            db_connect_timeout_seconds=_positive_int(env, "RQC_DB_CONNECT_TIMEOUT_SECONDS", 10),
            db_statement_timeout_ms=_positive_int(env, "RQC_DB_STATEMENT_TIMEOUT_MS", 30000),
            worker_poll_seconds=_positive_float(env, "RQC_WORKER_POLL_SECONDS", 0.5),
            assessment_batch_size=_positive_int(env, "RQC_ASSESSMENT_BATCH_SIZE", 4),
            assessment_max_in_flight=_positive_int(env, "RQC_ASSESSMENT_MAX_IN_FLIGHT", 4),
            worker_lease_seconds=_positive_float(env, "RQC_WORKER_LEASE_SECONDS", 120.0),
            assessment_retry_budget_seconds=_positive_float(
                env, "RQC_ASSESSMENT_RETRY_BUDGET_SECONDS", 300.0
            ),
            assessment_backoff_max_seconds=_positive_float(
                env, "RQC_ASSESSMENT_BACKOFF_MAX_SECONDS", 60.0
            ),
            worker_max_attempts=_positive_int(env, "RQC_WORKER_MAX_ATTEMPTS", 3),
            worker_backoff_base_seconds=_positive_float(
                env, "RQC_WORKER_BACKOFF_BASE_SECONDS", 2.0
            ),
            generation_max_in_flight=_positive_int(env, "RQC_GENERATION_MAX_IN_FLIGHT", 8),
            generation_execution_mode=_generation_execution_mode(env),
            inline_generation_max_in_flight=_positive_int(
                env, "RQC_INLINE_GENERATION_MAX_IN_FLIGHT", 8
            ),
            inline_generation_max_waiters=_positive_int(
                env, "RQC_INLINE_GENERATION_MAX_WAITERS", 16
            ),
            inline_generation_wait_timeout_seconds=_positive_float(
                env, "RQC_INLINE_GENERATION_WAIT_TIMEOUT_SECONDS", 0.25
            ),
            inline_db_max_concurrency=_positive_int(env, "RQC_INLINE_DB_MAX_CONCURRENCY", 8),
            inline_db_max_waiters=_nonnegative_int(env, "RQC_INLINE_DB_MAX_WAITERS", 8),
            inline_db_wait_timeout_seconds=_positive_float(
                env, "RQC_INLINE_DB_WAIT_TIMEOUT_SECONDS", 0.25
            ),
            canonical_read_max_concurrency=_positive_int(
                env, "RQC_CANONICAL_READ_MAX_CONCURRENCY", 2
            ),
            canonical_read_max_waiters=_nonnegative_int(env, "RQC_CANONICAL_READ_MAX_WAITERS", 8),
            canonical_read_wait_timeout_seconds=_positive_float(
                env, "RQC_CANONICAL_READ_WAIT_TIMEOUT_SECONDS", 0.25
            ),
            lifecycle_commands_enabled=_boolean(env, "RQC_LIFECYCLE_COMMANDS_ENABLED", False),
            lifecycle_max_concurrency=_positive_int(env, "RQC_LIFECYCLE_MAX_CONCURRENCY", 2),
            lifecycle_max_waiters=_nonnegative_int(env, "RQC_LIFECYCLE_MAX_WAITERS", 8),
            lifecycle_wait_timeout_seconds=_positive_float(
                env, "RQC_LIFECYCLE_WAIT_TIMEOUT_SECONDS", 0.25
            ),
            lifecycle_role_partition_enabled=_boolean(
                env, "RQC_LIFECYCLE_ROLE_PARTITION_ENABLED", False
            ),
            lifecycle_reserved_receipt=_nonnegative_int(env, "RQC_LIFECYCLE_RESERVED_RECEIPT", 0),
            lifecycle_reserved_lifecycle=_nonnegative_int(
                env, "RQC_LIFECYCLE_RESERVED_LIFECYCLE", 0
            ),
            inline_role_partition_enabled=_boolean(env, "RQC_INLINE_ROLE_PARTITION_ENABLED", False),
            inline_reserved_renewal=_nonnegative_int(env, "RQC_INLINE_RESERVED_RENEWAL", 0),
            voice_live_channel_ttl_seconds=_positive_float(
                env, "RQC_VOICE_LIVE_CHANNEL_TTL_SECONDS", 30.0
            ),
            text_only_beta=_boolean(env, "RQC_TEXT_ONLY_BETA", False),
            tts_base_url=_optional(env, "RQC_TTS_BASE_URL"),
            tts_internal_token=_optional(env, "RQC_TTS_INTERNAL_TOKEN"),
            tts_timeout_seconds=_positive_float(env, "RQC_TTS_TIMEOUT_SECONDS", 10.0),
            tts_dispatch_mode=_tts_dispatch_mode(env),
            cors_origins=tuple(part.strip() for part in raw_cors.split(",") if part.strip())
            if raw_cors
            else (),
        )
        if not math.isfinite(settings.inline_db_wait_timeout_seconds):
            raise SettingsError("RQC_INLINE_DB_WAIT_TIMEOUT_SECONDS must be finite")
        if settings.inline_db_max_concurrency > settings.db_pool_size + settings.db_max_overflow:
            raise SettingsError(
                "RQC_INLINE_DB_MAX_CONCURRENCY must be <= RQC_DB_POOL_SIZE + RQC_DB_MAX_OVERFLOW"
            )
        if not math.isfinite(settings.lifecycle_wait_timeout_seconds):
            raise SettingsError("RQC_LIFECYCLE_WAIT_TIMEOUT_SECONDS must be finite")
        if settings.lifecycle_role_partition_enabled:
            reserved = settings.lifecycle_reserved_receipt + settings.lifecycle_reserved_lifecycle
            if reserved < 1:
                raise SettingsError("lifecycle role partition requires at least one reserved slot")
            if reserved > settings.lifecycle_max_concurrency:
                raise SettingsError("lifecycle reservations must fit RQC_LIFECYCLE_MAX_CONCURRENCY")
            if settings.lifecycle_max_concurrency < 2:
                raise SettingsError("lifecycle role partition requires at least 2 runner slots")
        if settings.inline_role_partition_enabled:
            if settings.inline_reserved_renewal < 1:
                raise SettingsError("inline role partition requires a reserved renewal slot")
            if settings.inline_reserved_renewal >= settings.inline_db_max_concurrency:
                raise SettingsError("renewal reservation must leave generation capacity")
            if settings.inline_db_max_concurrency < 2:
                raise SettingsError("inline role partition requires at least 2 db slots")
        return settings

    def _require(self, name: str, value: str | None, expected: str | None = None) -> None:
        if value is None:
            raise SettingsError(f"{name} is required when RQC_ENV=production")
        if expected is not None and value != expected:
            raise SettingsError(f"{name} must be {expected!r} when RQC_ENV=production")

    def _validate_production_runtime(self) -> None:
        if self.environment != "production":
            return
        self._require(env_var_hint("runtime"), self.database_url)
        self._require("RQC_AUTH_MODE", self.auth_mode, "trusted-header")
        self._require("RQC_INTERNAL_AUTH_TOKEN", self.internal_auth_token)
        self._require("GEMINI_API_KEY or OPENAI_API_KEY", self.provider_api_key)
        if not self.text_only_beta:
            raise SettingsError("RQC_TEXT_ONLY_BETA must be true when RQC_ENV=production")

    def validate_api(self) -> None:
        self._validate_production_runtime()
        if self.auth_mode not in {None, "local", "trusted-header"}:
            raise SettingsError("RQC_AUTH_MODE must be local or trusted-header")
        if self.environment == "production" and self.cors_origins:
            raise SettingsError("RQC_CORS_ORIGINS must be unset in production")
        if (
            self.generation_execution_mode is GenerationExecutionMode.INLINE
            and self.worker_lease_seconds <= self.provider_timeout_seconds
        ):
            raise SettingsError(
                "RQC_WORKER_LEASE_SECONDS must be greater than RQC_PROVIDER_TIMEOUT_SECONDS"
            )
        if (
            (self.lifecycle_role_partition_enabled or self.inline_role_partition_enabled)
            and self.lifecycle_max_concurrency + self.inline_db_max_concurrency
            > self.db_pool_size + self.db_max_overflow
        ):
            raise SettingsError(
                "RQC_LIFECYCLE_MAX_CONCURRENCY + RQC_INLINE_DB_MAX_CONCURRENCY "
                "must fit RQC_DB_POOL_SIZE + RQC_DB_MAX_OVERFLOW"
            )

    def _validate_worker_base(self, role: str) -> None:
        self._validate_production_runtime()
        if self.database_url is None:
            raise SettingsError(f"{env_var_hint('runtime')} is required for {role}")
        if self.worker_lease_seconds <= self.provider_timeout_seconds:
            raise SettingsError(
                "RQC_WORKER_LEASE_SECONDS must be greater than RQC_PROVIDER_TIMEOUT_SECONDS"
            )

    def validate_worker(self) -> None:
        self._validate_worker_base("assessment-worker")
        minimum = self.assessment_max_in_flight + 2
        if self.db_pool_size + self.db_max_overflow < minimum:
            raise SettingsError(
                "RQC_DB_POOL_SIZE + RQC_DB_MAX_OVERFLOW must be >= "
                "RQC_ASSESSMENT_MAX_IN_FLIGHT + 2 for assessment-worker"
            )

    def validate_generation(self) -> None:
        self._validate_worker_base("chat-generation-worker")
        minimum = self.generation_max_in_flight + 2
        if self.db_pool_size + self.db_max_overflow < minimum:
            raise SettingsError(
                "RQC_DB_POOL_SIZE + RQC_DB_MAX_OVERFLOW must be >= "
                "RQC_GENERATION_MAX_IN_FLIGHT + 2 for chat-generation-worker"
            )

    def validate_job(self, role: DatabaseRole) -> None:
        if role not in {"migration", "content"}:
            raise SettingsError("job role must be migration or content")
        url = self.database_url_for(role)
        if url is None:
            raise SettingsError(f"{env_var_hint(role)} is required for {role} job")

    def database_url_for(self, role: DatabaseRole) -> str | None:
        if role == "runtime":
            return self.database_url
        dedicated = (
            self.migration_database_url if role == "migration" else self.content_database_url
        )
        if dedicated is not None:
            return dedicated
        # Privileged credentials may only reuse the runtime DSN outside production.
        return None if self.environment == "production" else self.database_url
