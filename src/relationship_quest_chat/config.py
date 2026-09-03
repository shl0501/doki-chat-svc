"""Typed process configuration for the chat service.

Parsing is intentionally side-effect free: importing this module never loads dotenv,
opens a database connection, or constructs a provider client.  Entrypoints choose the
validation method for their role immediately before assembling dependencies.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from relationship_quest_chat.admin.database_env import (
    DatabaseEnvError,
    DatabaseRole,
    env_var_hint,
    resolve_database_url,
)
from relationship_quest_chat.admin.postgres_database import (
    PostgresAdminError,
    PostgresEndpoint,
)
from relationship_quest_chat.domain.prompting.models import (
    DEFAULT_ASSESSOR_MODEL_CONFIG_VERSION,
    DEFAULT_DIALOGUE_MODEL_CONFIG_VERSION,
    DEFAULT_FINAL_DIALOGUE_MODEL_CONFIG_VERSION,
    DEFAULT_USER_FINAL_MODEL_CONFIG_VERSION,
)
from relationship_quest_chat.domain.turn_output import GenerationExecutionMode, TtsDispatchMode

Environment = Literal["development", "test", "production"]
# DatabaseRole is re-exported from admin.database_env so the DSN resolver stays
# import-free of this module.


class SettingsError(RuntimeError):
    """An environment value is invalid or insufficient for the selected process role."""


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


def _socket_port(env: Mapping[str, str], name: str, default: int) -> int:
    raw = _optional(env, name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError as error:
        raise SettingsError(f"{name} must be an integer") from error
    if not 1 <= value <= 65_535:
        raise SettingsError(f"{name} must be between 1 and 65535")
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
    admin_database_url: str | None
    admin_auth_token: str | None
    content_artifact_root: Path | None
    deploy_environment: str | None
    admin_bootstrap_owner_id: str | None
    admin_api_host: str
    admin_api_port: int
    auth_mode: str | None
    internal_auth_token: str | None
    content_control_token: str | None
    provider_api_key: str | None
    assessment_mode: str | None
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
    worker_backoff_base_seconds: float
    dialogue_model_config_version: str
    assessor_model_config_version: str
    final_dialogue_model_config_version: str
    user_final_model_config_version: str
    generation_max_in_flight: int
    generation_execution_mode: GenerationExecutionMode
    generated_session_opening_enabled: bool
    inline_generation_max_in_flight: int
    inline_generation_max_waiters: int
    inline_generation_wait_timeout_seconds: float
    inline_db_max_concurrency: int
    presentation_live_channel_ttl_seconds: float
    text_only_beta: bool
    tts_base_url: str | None
    tts_internal_token: str | None
    tts_timeout_seconds: float
    tts_dispatch_mode: TtsDispatchMode
    vod_base_url: str | None
    vod_internal_token: str | None
    vod_timeout_seconds: float
    api_svc_base_url: str | None
    api_svc_internal_token: str | None
    api_svc_timeout_seconds: float
    cors_origins: tuple[str, ...]

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> RuntimeSettings:
        env = os.environ if environ is None else environ
        raw_environment = _string(env, "RQC_ENV", "development")
        if raw_environment not in {"development", "test", "production"}:
            raise SettingsError("RQC_ENV must be development, test, or production")
        raw_cors = _optional(env, "RQC_CORS_ORIGINS")
        try:
            # Whole RQC_*_DATABASE_URL wins; otherwise CHAT_DB_HOST/PORT/NAME +
            # CHAT_DB_<ROLE>_USER/PASSWORD are assembled; incomplete pieces mean "unset".
            database_url = resolve_database_url(env, "runtime")
            migration_database_url = resolve_database_url(env, "migration")
            content_database_url = resolve_database_url(env, "content")
            admin_database_url = resolve_database_url(env, "admin")
        except DatabaseEnvError as error:
            raise SettingsError(str(error)) from None
        settings = cls(
            environment=raw_environment,
            database_url=database_url,
            migration_database_url=migration_database_url,
            content_database_url=content_database_url,
            admin_database_url=admin_database_url,
            admin_auth_token=_optional(env, "RQC_ADMIN_AUTH_TOKEN"),
            content_artifact_root=Path(root)
            if (root := _optional(env, "RQC_CONTENT_ARTIFACT_ROOT")) is not None
            else None,
            deploy_environment=_optional(env, "RQC_DEPLOY_ENV"),
            admin_bootstrap_owner_id=_optional(env, "RQC_ADMIN_BOOTSTRAP_OWNER_ID"),
            admin_api_host=_string(env, "RQC_ADMIN_API_HOST", "0.0.0.0") or "0.0.0.0",
            admin_api_port=_socket_port(env, "RQC_ADMIN_API_PORT", 8081),
            auth_mode=_optional(env, "RQC_AUTH_MODE"),
            internal_auth_token=_optional(env, "RQC_INTERNAL_AUTH_TOKEN"),
            content_control_token=_optional(env, "RQC_CONTENT_CONTROL_TOKEN"),
            # Content currently selects Gemini by default but OpenAI remains a supported
            # explicit model config.  Either credential proves a live provider is wired.
            provider_api_key=_optional(env, "GEMINI_API_KEY") or _optional(env, "OPENAI_API_KEY"),
            assessment_mode=_optional(env, "RQC_ASSESSMENT_MODE"),
            api_host=_string(env, "RQC_API_HOST", "0.0.0.0") or "0.0.0.0",
            api_port=_positive_int(env, "RQC_API_PORT", 8010),
            provider_max_concurrency=_positive_int(env, "RQC_PROVIDER_MAX_CONCURRENCY", 4),
            provider_timeout_seconds=_positive_float(env, "RQC_PROVIDER_TIMEOUT_SECONDS", 60.0),
            db_pool_size=_positive_int(env, "RQC_DB_POOL_SIZE", 5),
            db_max_overflow=_positive_int(env, "RQC_DB_MAX_OVERFLOW", 5),
            db_pool_timeout_seconds=_positive_float(env, "RQC_DB_POOL_TIMEOUT_SECONDS", 30.0),
            db_pool_recycle_seconds=_positive_int(env, "RQC_DB_POOL_RECYCLE_SECONDS", 1800),
            db_connect_timeout_seconds=_positive_int(env, "RQC_DB_CONNECT_TIMEOUT_SECONDS", 10),
            db_statement_timeout_ms=_positive_int(env, "RQC_DB_STATEMENT_TIMEOUT_MS", 30000),
            worker_poll_seconds=_positive_float(env, "RQC_WORKER_POLL_SECONDS", 0.5),
            assessment_batch_size=_positive_int(env, "RQC_ASSESSMENT_BATCH_SIZE", 4),
            assessment_max_in_flight=_positive_int(env, "RQC_ASSESSMENT_MAX_IN_FLIGHT", 4),
            worker_lease_seconds=_positive_float(env, "RQC_WORKER_LEASE_SECONDS", 120.0),
            worker_max_attempts=_positive_int(env, "RQC_WORKER_MAX_ATTEMPTS", 3),
            worker_backoff_base_seconds=_positive_float(
                env, "RQC_WORKER_BACKOFF_BASE_SECONDS", 2.0
            ),
            # 모델 pin override (§9.6). 기본값은 코드가 갖고, 운영에서 vendor·reasoning
            # 단계를 갈아끼울 때만 환경변수로 덮는다. 콘텐츠 재발급 없이 되돌릴 수 있어야
            # 하는 종류의 변경이라 배포 설정에 둔다.
            dialogue_model_config_version=_optional(env, "RQC_DIALOGUE_MODEL_CONFIG_VERSION")
            or DEFAULT_DIALOGUE_MODEL_CONFIG_VERSION,
            assessor_model_config_version=_optional(env, "RQC_ASSESSOR_MODEL_CONFIG_VERSION")
            or DEFAULT_ASSESSOR_MODEL_CONFIG_VERSION,
            final_dialogue_model_config_version=_optional(
                env, "RQC_FINAL_DIALOGUE_MODEL_CONFIG_VERSION"
            )
            or DEFAULT_FINAL_DIALOGUE_MODEL_CONFIG_VERSION,
            user_final_model_config_version=_optional(env, "RQC_USER_FINAL_MODEL_CONFIG_VERSION")
            or DEFAULT_USER_FINAL_MODEL_CONFIG_VERSION,
            generation_max_in_flight=_positive_int(env, "RQC_GENERATION_MAX_IN_FLIGHT", 8),
            generation_execution_mode=_generation_execution_mode(env),
            generated_session_opening_enabled=_boolean(
                env, "RQC_GENERATED_SESSION_OPENING_ENABLED", False
            ),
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
            presentation_live_channel_ttl_seconds=_positive_float(
                env, "RQC_PRESENTATION_LIVE_CHANNEL_TTL_SECONDS", 30.0
            ),
            text_only_beta=_boolean(env, "RQC_TEXT_ONLY_BETA", False),
            tts_base_url=_optional(env, "RQC_TTS_BASE_URL"),
            tts_internal_token=_optional(env, "RQC_TTS_INTERNAL_TOKEN"),
            tts_timeout_seconds=_positive_float(env, "RQC_TTS_TIMEOUT_SECONDS", 10.0),
            tts_dispatch_mode=_tts_dispatch_mode(env),
            vod_base_url=_optional(env, "RQC_VOD_BASE_URL"),
            vod_internal_token=_optional(env, "RQC_VOD_INTERNAL_TOKEN"),
            vod_timeout_seconds=_positive_float(env, "RQC_VOD_TIMEOUT_SECONDS", 30.0),
            api_svc_base_url=_optional(env, "RQC_API_SVC_BASE_URL"),
            api_svc_internal_token=_optional(env, "RQC_API_SVC_INTERNAL_TOKEN"),
            api_svc_timeout_seconds=_positive_float(env, "RQC_API_SVC_TIMEOUT_SECONDS", 10.0),
            cors_origins=tuple(part.strip() for part in raw_cors.split(",") if part.strip())
            if raw_cors
            else (),
        )
        if (
            settings.content_control_token is not None
            and settings.content_control_token == settings.internal_auth_token
        ):
            raise SettingsError("RQC_CONTENT_CONTROL_TOKEN and RQC_INTERNAL_AUTH_TOKEN must differ")
        if settings.inline_db_max_concurrency > settings.db_pool_size + settings.db_max_overflow:
            raise SettingsError(
                "RQC_INLINE_DB_MAX_CONCURRENCY must be <= RQC_DB_POOL_SIZE + RQC_DB_MAX_OVERFLOW"
            )
        return settings

    def _require(self, name: str, value: str | None, expected: str | None = None) -> None:
        if value is None:
            raise SettingsError(f"{name} is required when RQC_ENV=production")
        if expected is not None and value != expected:
            raise SettingsError(f"{name} must be {expected!r} when RQC_ENV=production")

    def _validate_production_runtime(self) -> None:
        if self.environment != "production":
            return
        self._require("RQC_DATABASE_URL", self.database_url)
        self._require("RQC_AUTH_MODE", self.auth_mode, "trusted-header")
        self._require("RQC_INTERNAL_AUTH_TOKEN", self.internal_auth_token)
        self._require("GEMINI_API_KEY or OPENAI_API_KEY", self.provider_api_key)
        self._require("RQC_ASSESSMENT_MODE", self.assessment_mode, "enqueue")
        if not self.text_only_beta:
            raise SettingsError("RQC_TEXT_ONLY_BETA must be true when RQC_ENV=production")

    def validate_api(self) -> None:
        self._validate_production_runtime()
        if self.assessment_mode not in {None, "inline", "enqueue"}:
            raise SettingsError("RQC_ASSESSMENT_MODE must be inline or enqueue")
        if self.auth_mode not in {None, "local", "trusted-header"}:
            raise SettingsError("RQC_AUTH_MODE must be local or trusted-header")
        if self.environment == "production" and self.cors_origins:
            raise SettingsError("RQC_CORS_ORIGINS must be unset in production")
        if self.assessment_mode == "enqueue" and self.database_url is None:
            raise SettingsError(
                f"{env_var_hint('runtime')} is required when RQC_ASSESSMENT_MODE=enqueue"
            )
        if (
            self.generation_execution_mode is GenerationExecutionMode.INLINE
            and self.worker_lease_seconds <= self.provider_timeout_seconds
        ):
            raise SettingsError(
                "RQC_WORKER_LEASE_SECONDS must be greater than RQC_PROVIDER_TIMEOUT_SECONDS"
            )

    def _validate_worker_base(self, role: str) -> None:
        self._validate_production_runtime()
        if self.database_url is None:
            raise SettingsError(f"{env_var_hint('runtime')} is required for {role}")
        if self.assessment_mode not in {None, "enqueue"}:
            raise SettingsError(f"RQC_ASSESSMENT_MODE must be enqueue for {role}")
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

    def validate_presentation(self) -> None:
        """presentation 워커의 부팅 검증 — provider 자격 없이 통과해야 한다.

        이 워커는 LLM을 호출하지 않고 HTTP 인증도 받지 않으므로, production에서도
        provider 키·RQC_AUTH_MODE·RQC_ASSESSMENT_MODE를 요구하지 않는다. 인프라가
        provider 키를 assessment에만 주입하는 역할 분리를 코드 계약이 지지해야
        credential이 필요 없는 프로세스에 키를 뿌리는 일이 없다.
        """

        if self.environment == "production":
            self._require(env_var_hint("runtime"), self.database_url)
            self._require("RQC_INTERNAL_AUTH_TOKEN", self.internal_auth_token)
            if not self.text_only_beta:
                raise SettingsError("RQC_TEXT_ONLY_BETA must be true when RQC_ENV=production")
        if self.database_url is None:
            raise SettingsError(f"{env_var_hint('runtime')} is required for presentation-worker")
        minimum = self.generation_max_in_flight + 2
        if self.db_pool_size + self.db_max_overflow < minimum:
            raise SettingsError(
                "RQC_DB_POOL_SIZE + RQC_DB_MAX_OVERFLOW must be >= "
                "RQC_GENERATION_MAX_IN_FLIGHT + 2 for presentation-worker"
            )

    def validate_terminal_delivery(self) -> None:
        """terminal-delivery 워커의 부팅 검증.

        이 워커는 DB outbox를 읽어 api-svc 내부 endpoint로 밀어 넣기만 한다. LLM·TTS·
        VOD 자격이 필요 없으므로 production에서도 DB와 api-svc 주소/토큰만 요구한다.
        """

        if self.database_url is None:
            raise SettingsError(
                f"{env_var_hint('runtime')} is required for terminal-delivery-worker"
            )
        if self.environment == "production":
            self._require("RQC_API_SVC_BASE_URL", self.api_svc_base_url)
            if not (self.api_svc_internal_token or self.internal_auth_token):
                raise SettingsError(
                    "RQC_API_SVC_INTERNAL_TOKEN or RQC_INTERNAL_AUTH_TOKEN is required "
                    "when RQC_ENV=production"
                )
        minimum = self.generation_max_in_flight + 2
        if self.db_pool_size + self.db_max_overflow < minimum:
            raise SettingsError(
                "RQC_DB_POOL_SIZE + RQC_DB_MAX_OVERFLOW must be >= "
                "RQC_GENERATION_MAX_IN_FLIGHT + 2 for terminal-delivery-worker"
            )

    def validate_admin(self) -> None:
        required = (
            (env_var_hint("admin"), self.admin_database_url),
            (env_var_hint("content"), self.content_database_url),
            ("RQC_ADMIN_AUTH_TOKEN", self.admin_auth_token),
            ("RQC_INTERNAL_AUTH_TOKEN", self.internal_auth_token),
            ("RQC_CONTENT_ARTIFACT_ROOT", self.content_artifact_root),
            ("RQC_DEPLOY_ENV", self.deploy_environment),
        )
        for name, value in required:
            if value is None:
                raise SettingsError(f"{name} is required for Admin")
        assert self.admin_database_url is not None
        assert self.content_database_url is not None
        try:
            admin_endpoint = PostgresEndpoint.parse(self.admin_database_url)
            content_endpoint = PostgresEndpoint.parse(self.content_database_url)
            runtime_endpoint = (
                PostgresEndpoint.parse(self.database_url) if self.database_url is not None else None
            )
        except PostgresAdminError:
            raise SettingsError("Admin database credential configuration is invalid") from None
        endpoints = (admin_endpoint, content_endpoint)
        if runtime_endpoint is not None:
            endpoints += (runtime_endpoint,)
        if any(not endpoint.url.username for endpoint in endpoints):
            raise SettingsError("Admin database credential configuration is invalid")
        if admin_endpoint.url.username == content_endpoint.url.username:
            raise SettingsError("Admin database role must differ from content database role")
        if (
            runtime_endpoint is not None
            and admin_endpoint.url.username == runtime_endpoint.url.username
        ):
            raise SettingsError("Admin database role must differ from runtime database role")
        assert self.content_artifact_root is not None
        if not self.content_artifact_root.is_absolute():
            raise SettingsError("RQC_CONTENT_ARTIFACT_ROOT must be absolute")
        try:
            usable_artifact_root = self.content_artifact_root.is_dir() and os.access(
                self.content_artifact_root,
                os.R_OK | os.X_OK,
            )
        except OSError:
            usable_artifact_root = False
        if not usable_artifact_root:
            raise SettingsError(
                "RQC_CONTENT_ARTIFACT_ROOT must be an existing readable, searchable directory"
            )
        if self.admin_auth_token == self.internal_auth_token:
            raise SettingsError("RQC_ADMIN_AUTH_TOKEN and RQC_INTERNAL_AUTH_TOKEN must differ")

    def validate_job(self, role: DatabaseRole) -> None:
        if role not in {"migration", "content"}:
            raise SettingsError("job role must be migration or content")
        url = self.database_url_for(role)
        if url is None:
            raise SettingsError(f"{env_var_hint(role)} is required for {role} job")

    def database_url_for(self, role: DatabaseRole) -> str | None:
        if role == "runtime":
            return self.database_url
        if role == "admin":
            return self.admin_database_url
        dedicated = (
            self.migration_database_url if role == "migration" else self.content_database_url
        )
        if dedicated is not None:
            return dedicated
        # Privileged credentials may only reuse the runtime DSN outside production.
        return None if self.environment == "production" else self.database_url
