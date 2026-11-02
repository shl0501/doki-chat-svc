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

from relationship_quest_chat.domain.turn_output import TtsDispatchMode

Environment = Literal["prod", "dev", "local"]
AuthMode = Literal["local", "trusted-header"]

# `prod` and `dev` are deployed environments and behave identically; only `local`
# relaxes anything.  RQC_ENV selects behaviour in code -- it never dictates what
# another environment variable must be set to.
_ENVIRONMENTS: frozenset[str] = frozenset({"prod", "dev", "local"})
_DEPLOYED: frozenset[str] = frozenset({"prod", "dev"})
_LOCAL_BROWSER_ORIGINS: tuple[str, ...] = ("http://127.0.0.1:5173", "http://localhost:5173")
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

# Capacity switches that no longer have a reader.  Leaving them accepted keeps a
# deployment convinced it configured a lane that does not exist.
_RETIRED_ENV = frozenset(
    {
        "RQC_LIFECYCLE_ROLE_PARTITION_ENABLED",
        "RQC_LIFECYCLE_RESERVED_RECEIPT",
        "RQC_LIFECYCLE_RESERVED_LIFECYCLE",
        "RQC_INLINE_ROLE_PARTITION_ENABLED",
        "RQC_INLINE_RESERVED_RENEWAL",
    }
)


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


def _optional_int(env: Mapping[str, str], name: str) -> int | None:
    """Absent or blank means unset, so an unbounded queue stays opt-in."""

    raw = _optional(env, name)
    if raw is None:
        return None
    try:
        value = int(raw)
    except ValueError as error:
        raise SettingsError(f"{name} must be an integer") from error
    if value < 0:
        raise SettingsError(f"{name} must be zero or greater")
    return value


def _optional_float(env: Mapping[str, str], name: str) -> float | None:
    """Absent or blank means unset, so an unbounded wait stays opt-in."""

    raw = _optional(env, name)
    if raw is None:
        return None
    try:
        value = float(raw)
    except ValueError as error:
        raise SettingsError(f"{name} must be a number") from error
    if not math.isfinite(value) or value <= 0:
        raise SettingsError(f"{name} must be finite and greater than zero")
    return value


def parse_environment(env: Mapping[str, str]) -> Environment:
    """Read RQC_ENV.  There is no default: every process says which world it is in."""

    raw = _optional(env, "RQC_ENV")
    if raw is None:
        raise SettingsError("RQC_ENV is required: prod, dev, or local")
    if raw not in _ENVIRONMENTS:
        raise SettingsError("RQC_ENV must be prod, dev, or local")
    return raw  # type: ignore[return-value]


def resolve_auth_mode(env: Mapping[str, str], environment: Environment) -> AuthMode:
    """Derive the effective auth mode from the environment.

    Deployed environments always authenticate the caller through the trusted header
    (``local`` mode believes any ``X-User-Id`` it is handed, so it must never run
    behind a public edge).  ``RQC_AUTH_MODE`` is therefore only an override for
    ``local`` -- it picks between running alone (``local``) and rehearsing the
    api-svc pairing (``trusted-header``).
    """

    raw = _optional(env, "RQC_AUTH_MODE")
    if raw not in {None, "local", "trusted-header"}:
        raise SettingsError("RQC_AUTH_MODE must be local or trusted-header")
    if environment in _DEPLOYED:
        return "trusted-header"
    return raw or "local"  # type: ignore[return-value]


def auth_mode_from_env(environ: Mapping[str, str] | None = None) -> AuthMode:
    """The effective auth mode for this process, read fresh from the environment."""

    env = os.environ if environ is None else environ
    return resolve_auth_mode(env, parse_environment(env))


ERROR_OBSERVABILITY_FLAG = "RQC_ERROR_OBSERVABILITY_ENABLED"


def error_observability_enabled(environ: Mapping[str, str] | None = None) -> bool:
    """오류 원인 기록(`http.error_mapped`, 5xx 경고 줄, `provider.rejected`)을 켤지.

    오류 경로에서 매번 읽으므로 기록하다가 실패하지 않는다. 잘못된 값은 시작 시
    `RuntimeSettings.from_env`가 거절하고, 여기서는 꺼진 것으로 본다.
    """

    env = os.environ if environ is None else environ
    try:
        return _boolean(env, ERROR_OBSERVABILITY_FLAG, False)
    except SettingsError:
        return False


def _parse_cors_origins(env: Mapping[str, str]) -> tuple[str, ...]:
    raw = _optional(env, "RQC_CORS_ORIGINS")
    if raw is None:
        return ()
    origins = tuple(part.strip() for part in raw.split(",") if part.strip())
    if not origins or "*" in origins:
        raise SettingsError(
            "RQC_CORS_ORIGINS must contain explicit origins when credentials are enabled"
        )
    return origins


def _reject_retired(env: Mapping[str, str]) -> None:
    """Fail loudly on capacity switches that only pretend to configure a lane."""

    present = sorted(name for name in _RETIRED_ENV if _optional(env, name) is not None)
    if present:
        raise SettingsError(f"retired settings must be removed: {', '.join(present)}")


@dataclass(frozen=True, slots=True)
class RuntimeSettings:
    environment: Environment
    database_url: str | None
    migration_database_url: str | None
    content_database_url: str | None
    auth_mode: AuthMode
    internal_auth_token: str | None
    provider_api_key: str | None
    api_host: str
    api_port: int
    # 종료 신호 뒤 열린 연결(SSE 관찰자)을 기다리는 상한. 넘기면 uvicorn 이 연결을 닫고 lifespan
    # 종료로 넘어가며, 진행 중 생성은 프로세스 소유라 lifespan 이 끝까지 기다린다(관찰자는 커서로
    # 재개). 사다리: 이 값 + 생성 잔여 < 배포 계약 stop_timeout(120).
    api_graceful_shutdown_seconds: int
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
    inline_generation_max_in_flight: int
    inline_generation_max_waiters: int | None
    inline_generation_wait_timeout_seconds: float | None
    inline_db_max_concurrency: int
    inline_db_max_waiters: int | None
    inline_db_wait_timeout_seconds: float | None
    canonical_read_max_concurrency: int
    canonical_read_max_waiters: int
    canonical_read_wait_timeout_seconds: float
    lifecycle_commands_enabled: bool
    lifecycle_inline_execution_enabled: bool
    lifecycle_max_concurrency: int
    lifecycle_max_waiters: int | None
    lifecycle_wait_timeout_seconds: float | None
    voice_live_channel_ttl_seconds: float
    text_only_beta: bool
    tts_base_url: str | None
    tts_internal_token: str | None
    tts_timeout_seconds: float
    tts_dispatch_mode: TtsDispatchMode
    cors_origins: tuple[str, ...]
    provider_max_waiters: int | None = None
    provider_wait_timeout_seconds: float | None = None
    provider_rpm: int = 0
    provider_tpm: int = 0
    generation_fleet_budget_path: str | None = None
    # run-events outbox 생산자. 소비자 api-svc `CHAT_RUN_EVENTS_ENABLED`(기본 false)와
    # 같은 값이어야 한다 — 생산만 켜면 ACK 가 없어 `generation_delivery` 예약(한도
    # 10,000)이 쌓이고 다 차면 새 생성을 전부 거절한다(2026-10-25 dev).
    run_events_enabled: bool = False
    chip_run_events_publish: bool = False
    session_heads_enabled: bool = True
    execution_state_enabled: bool = True
    process_owned_generation_enabled: bool = True
    generation_observer_write_timeout_seconds: float = 5.0
    reply_suggestions_enabled: bool = False
    # 평가 공급자 400(invalid_request)을 60초 뒤 한 번 더 시도한다. 같은 오류가 이어질 때만
    # FAILED로 확정한다(LLD-B 1.2). 끄면 지금처럼 첫 400에서 확정한다.
    assessment_invalid_request_retry_enabled: bool = False
    # 반영 순서가 빈 run의 재시도 간격을 1·2·4…60초로 늘리고, `assessment.projected`를
    # 진척·첫 gap·60회마다만 남기며, 30분 넘은 gap에 정체 경고를 낸다(LLD-B 3장).
    # 끄면 gap 재시도는 poll 간격 그대로이고 이벤트도 매번 남는다. gap 기록 컬럼은 늘 갱신된다.
    assessment_projection_gap_backoff_enabled: bool = False
    # GET /v1/runs/{id} 응답에 `assessment.blocked`·`blockedSince`를 싣는다(LLD-B 4장).
    run_assessment_blocked_enabled: bool = False
    # Raw RQC_AUTH_MODE as written; deployed environments ignore it (see resolve_auth_mode).
    auth_mode_override: str | None = None
    # 일반 턴의 문장을 LLM이 쓰는 대로(닫히는 즉시) 음성 채널로 보낸다. 끄면 확정 뒤 한 번에 보낸다.
    tts_stream_sentences: bool = False
    # 오류 원인 기록. 오류 응답 하나마다 이벤트 한 줄(5xx는 예외 메시지 줄 하나 더)과 공급자 4xx
    # 응답 본문 요약 줄을 남긴다. 기본은 꺼짐이고 배포 뒤 켠다(LLD-D 1장).
    error_observability_enabled: bool = False

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> RuntimeSettings:
        env = os.environ if environ is None else environ
        _reject_retired(env)
        from relationship_quest_chat.adapters.llm.provider_budget import ProviderBudgetSettings

        try:
            provider_budget = ProviderBudgetSettings.from_env(env)
        except (ValueError, TypeError, OverflowError) as error:
            raise SettingsError(f"invalid RQC_PROVIDER budget: {error}") from error
        environment = parse_environment(env)
        # Whole RQC_*_DATABASE_URL wins; otherwise CHAT_DB_HOST/PORT/NAME +
        # CHAT_DB_<ROLE>_USER/PASSWORD are assembled; incomplete pieces mean "unset".
        database_url = _resolve_database_url(env, "runtime")
        migration_database_url = _resolve_database_url(env, "migration")
        content_database_url = _resolve_database_url(env, "content")
        settings = cls(
            environment=environment,
            database_url=database_url,
            migration_database_url=migration_database_url,
            content_database_url=content_database_url,
            auth_mode=resolve_auth_mode(env, environment),
            auth_mode_override=_optional(env, "RQC_AUTH_MODE"),
            internal_auth_token=_optional(env, "RQC_INTERNAL_AUTH_TOKEN"),
            # Content currently selects Gemini by default but OpenAI remains a supported
            # explicit model config.  Either credential proves a live provider is wired.
            provider_api_key=_optional(env, "GEMINI_API_KEY") or _optional(env, "OPENAI_API_KEY"),
            api_host=_string(env, "RQC_API_HOST", "0.0.0.0") or "0.0.0.0",
            api_port=_positive_int(env, "RQC_API_PORT", 8010),
            api_graceful_shutdown_seconds=_positive_int(
                env, "RQC_API_GRACEFUL_SHUTDOWN_SECONDS", 30
            ),
            provider_max_concurrency=provider_budget.max_concurrency,
            provider_max_waiters=provider_budget.max_waiters,
            provider_wait_timeout_seconds=provider_budget.wait_timeout_seconds,
            provider_rpm=provider_budget.requests_per_minute,
            provider_tpm=provider_budget.tokens_per_minute,
            generation_fleet_budget_path=_optional(env, "RQC_GENERATION_FLEET_BUDGET_PATH"),
            run_events_enabled=_boolean(env, "RQC_RUN_EVENTS_ENABLED", False),
            chip_run_events_publish=_boolean(env, "RQC_CHIP_RUN_EVENTS_PUBLISH", False),
            session_heads_enabled=_boolean(env, "RQC_SESSION_HEADS_ENABLED", True),
            execution_state_enabled=_boolean(env, "RQC_EXECUTION_STATE_ENABLED", True),
            process_owned_generation_enabled=_boolean(
                env, "RQC_PROCESS_OWNED_GENERATION_ENABLED", True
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
            inline_generation_max_in_flight=_positive_int(
                env, "RQC_INLINE_GENERATION_MAX_IN_FLIGHT", 8
            ),
            inline_generation_max_waiters=_optional_int(
                env, "RQC_INLINE_GENERATION_MAX_WAITERS"
            ),
            inline_generation_wait_timeout_seconds=_optional_float(
                env, "RQC_INLINE_GENERATION_WAIT_TIMEOUT_SECONDS"
            ),
            inline_db_max_concurrency=_positive_int(env, "RQC_INLINE_DB_MAX_CONCURRENCY", 8),
            inline_db_max_waiters=_optional_int(env, "RQC_INLINE_DB_MAX_WAITERS"),
            inline_db_wait_timeout_seconds=_optional_float(
                env, "RQC_INLINE_DB_WAIT_TIMEOUT_SECONDS"
            ),
            canonical_read_max_concurrency=_positive_int(
                env, "RQC_CANONICAL_READ_MAX_CONCURRENCY", 2
            ),
            canonical_read_max_waiters=_nonnegative_int(env, "RQC_CANONICAL_READ_MAX_WAITERS", 8),
            canonical_read_wait_timeout_seconds=_positive_float(
                env, "RQC_CANONICAL_READ_WAIT_TIMEOUT_SECONDS", 0.25
            ),
            lifecycle_commands_enabled=_boolean(env, "RQC_LIFECYCLE_COMMANDS_ENABLED", False),
            lifecycle_inline_execution_enabled=_boolean(
                env, "RQC_LIFECYCLE_INLINE_EXECUTION_ENABLED", True
            ),
            # Four threads: one control floor and three for execution. With two,
            # execution had a floor of one, and admission that now settles the
            # command serialised every end behind that single slot.
            lifecycle_max_concurrency=_positive_int(env, "RQC_LIFECYCLE_MAX_CONCURRENCY", 4),
            lifecycle_max_waiters=_optional_int(env, "RQC_LIFECYCLE_MAX_WAITERS"),
            lifecycle_wait_timeout_seconds=_optional_float(
                env, "RQC_LIFECYCLE_WAIT_TIMEOUT_SECONDS"
            ),
            voice_live_channel_ttl_seconds=_positive_float(
                env, "RQC_VOICE_LIVE_CHANNEL_TTL_SECONDS", 30.0
            ),
            reply_suggestions_enabled=_boolean(env, "RQC_REPLY_SUGGESTIONS_ENABLED", False),
            assessment_invalid_request_retry_enabled=_boolean(
                env, "RQC_ASSESSMENT_INVALID_REQUEST_RETRY_ENABLED", False
            ),
            assessment_projection_gap_backoff_enabled=_boolean(
                env, "RQC_ASSESSMENT_PROJECTION_GAP_BACKOFF_ENABLED", False
            ),
            run_assessment_blocked_enabled=_boolean(
                env, "RQC_RUN_ASSESSMENT_BLOCKED_ENABLED", False
            ),
            text_only_beta=_boolean(env, "RQC_TEXT_ONLY_BETA", False),
            tts_base_url=_optional(env, "RQC_TTS_BASE_URL"),
            tts_internal_token=_optional(env, "RQC_TTS_INTERNAL_TOKEN"),
            tts_timeout_seconds=_positive_float(env, "RQC_TTS_TIMEOUT_SECONDS", 10.0),
            tts_dispatch_mode=_tts_dispatch_mode(env),
            tts_stream_sentences=_boolean(env, "RQC_TTS_STREAM_SENTENCES", False),
            error_observability_enabled=_boolean(env, ERROR_OBSERVABILITY_FLAG, False),
            cors_origins=_parse_cors_origins(env),
        )
        if settings.inline_db_wait_timeout_seconds is not None and not math.isfinite(
            settings.inline_db_wait_timeout_seconds
        ):
            raise SettingsError("RQC_INLINE_DB_WAIT_TIMEOUT_SECONDS must be finite")
        if settings.inline_db_max_concurrency > settings.db_pool_size + settings.db_max_overflow:
            raise SettingsError(
                "RQC_INLINE_DB_MAX_CONCURRENCY must be <= RQC_DB_POOL_SIZE + RQC_DB_MAX_OVERFLOW"
            )
        if settings.lifecycle_wait_timeout_seconds is not None and not math.isfinite(
            settings.lifecycle_wait_timeout_seconds
        ):
            raise SettingsError("RQC_LIFECYCLE_WAIT_TIMEOUT_SECONDS must be finite")
        return settings

    @property
    def is_deployed(self) -> bool:
        """``prod`` or ``dev``: a real deployment with the same rules in both."""

        return self.environment in _DEPLOYED

    @property
    def is_local(self) -> bool:
        return self.environment == "local"

    @property
    def browser_cors_origins(self) -> tuple[str, ...]:
        """Origins the HTTP app serves CORS for.

        Browser CORS is owned by Platform API; chat-svc only has internal endpoints, so
        a deployed process exposes no browser origins regardless of what is configured.
        Locally the configured list applies, defaulting to the Vite dev server.
        """

        if self.is_deployed:
            return ()
        return self.cors_origins or _LOCAL_BROWSER_ORIGINS

    def _require(self, name: str, value: str | None) -> None:
        """A deployed process needs this input; the rule never says what its value must be."""

        if value is None:
            raise SettingsError(f"{name} is required when RQC_ENV={self.environment}")

    def _validate_deployed_runtime(self) -> None:
        if not self.is_deployed:
            return
        self._require(env_var_hint("runtime"), self.database_url)
        self._require("GEMINI_API_KEY or OPENAI_API_KEY", self.provider_api_key)

    def validate_api(self) -> None:
        self._validate_deployed_runtime()
        if self.is_deployed:
            # Only the API authenticates callers and dispatches voice; the workers'
            # env profiles carry neither input by design (their SSM namespace is the
            # IAM boundary), so these are API requirements, not runtime ones.
            self._require("RQC_INTERNAL_AUTH_TOKEN", self.internal_auth_token)
            self._require("RQC_TTS_BASE_URL", self.tts_base_url)
        if self.worker_lease_seconds <= self.provider_timeout_seconds:
            raise SettingsError(
                "RQC_WORKER_LEASE_SECONDS must be greater than RQC_PROVIDER_TIMEOUT_SECONDS"
            )

    def _validate_worker_base(self, role: str) -> None:
        self._validate_deployed_runtime()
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
        # Privileged credentials may only reuse the runtime DSN locally.
        return None if self.is_deployed else self.database_url
