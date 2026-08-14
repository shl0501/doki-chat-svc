"""FastAPI entry for Frontend Pipeline POC.

Run:
  uv run uvicorn relationship_quest_chat.poc_api.app:app --port 8010

Persistence is chosen by `RQC_DATABASE_URL`:

* **set** (e.g. `postgresql+psycopg://rqc:rqc-local-only@localhost:54329/rqc`) — runs, transcripts,
  ledgers and settlements live in PostgreSQL, so restarting the process (including
  `--reload`) resumes every run exactly where it was. The only thing a restart drops is
  the in-flight retry for a turn whose assessment call failed; that turn's assessment is
  then lost (the durable assessment outbox is what removes this).
* **unset** — the store falls back to an in-memory repository. Then do NOT pass
  `--reload`: a reload restarts the process and silently wipes every in-flight
  run/session and carryover lineage.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import os
import uuid
from collections.abc import Mapping
from typing import Any

import sqlalchemy as sa
from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field, field_validator

from relationship_quest_chat.adapters.content.pg_source import PostgresContentSource
from relationship_quest_chat.adapters.storage.postgres.engine import build_postgres_engine
from relationship_quest_chat.adapters.storage.postgres.repository import (
    PostgresSplitRunRepository,
)
from relationship_quest_chat.application.split_generation import SplitModelPipeline
from relationship_quest_chat.config import RuntimeSettings
from relationship_quest_chat.domain.content.resolvers import (
    list_quests,
    resolve_model_config,
    resolve_quest_chapter,
)
from relationship_quest_chat.domain.turn_output import (
    TERMINAL_GENERATION_EVENTS,
    GenerationStatus,
    public_generation_status,
)
from relationship_quest_chat.poc_api.generation import PocPipelineFactory
from relationship_quest_chat.poc_api.service import (
    ASSESSMENT_MODE_ENQUEUE,
    ASSESSMENT_MODE_INLINE,
    DEFAULT_POC_USER_ID,
    PocFinalBarrierTimeout,
    PocGenerationFailure,
    PocRunStore,
    default_content_source,
)
from relationship_quest_chat.ports.content_registry import (
    ContentDefinitionSource,
    ContentSourceError,
)
from relationship_quest_chat.ports.split_run_repository import (
    ConcurrentRunUpdate,
    GenerationInProgress,
)


def _cors_origins() -> list[str]:
    raw = os.getenv("RQC_CORS_ORIGINS")
    if raw is None:
        if os.getenv("RQC_ENV") == "production":
            # Browser CORS is owned by Platform API. chat-svc has only internal
            # endpoints, so production intentionally exposes no browser origins.
            return []
        return ["http://127.0.0.1:5173", "http://localhost:5173"]
    origins = [origin.strip() for origin in raw.split(",") if origin.strip()]
    if not origins or "*" in origins:
        raise RuntimeError(
            "RQC_CORS_ORIGINS must contain explicit origins when credentials are enabled"
        )
    return origins


app = FastAPI(
    title="Relationship Quest POC API",
    version="0.1.0",
    openapi_tags=[
        {"name": "Health", "description": "서비스 및 의존성 준비 상태 확인"},
        {"name": "Catalog", "description": "발행된 캐릭터·챕터 콘텐츠 조회"},
        {"name": "Journey", "description": "사용자별 진행 기록과 이어하기 후보 조회"},
        {"name": "Session", "description": "챕터 실행의 생성·재개·조회"},
        {"name": "Dialogue", "description": "대화 발화, 스트리밍, 챕터 종료 처리"},
    ],
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class _LazyPipelineFactory:
    """`PocPipelineFactory`-shaped proxy that defers the real factory's
    construction — and therefore its provider-key `.env` access via
    `build_role_clients(source)` (§9.6) — until the store's first actual use.

    `import relationship_quest_chat.poc_api.app` must not touch the environment
    (global POC constraint); a plain `PocRunStore(pipeline_factory=
    PocPipelineFactory(build_role_clients(content_source)))` at module scope would
    build the real factory eagerly at import time, which is what this class avoids.
    This module (`app.py`) is the app assembly; `_LazyPipelineFactory` is its
    permanent lazy-construction seam, not a placeholder for a later task.
    """

    def __init__(self, content_source: ContentDefinitionSource) -> None:
        self._content_source = content_source
        self._factory: PocPipelineFactory | None = None

    def _ensure(self) -> PocPipelineFactory:
        if self._factory is None:
            self._factory = PocPipelineFactory(
                None,
                content_source=self._content_source,
            )
        return self._factory

    @property
    def user_display_name(self):
        return self._ensure().user_display_name

    def persona_for(self, persona_revision: str):
        return self._ensure().persona_for(persona_revision)

    def make(self, **kwargs) -> SplitModelPipeline:
        return self._ensure().make(**kwargs)


def _build_default_store() -> PocRunStore:
    """The module-global store's factory. Deliberately a function (not an inline
    module-level statement) so the *construction* of the default store — and the
    lazy factory it's wired with — is a named, re-callable unit. `_LazyPipelineFactory`
    still defers the provider-key `.env` access to the store's first actual `create`
    call, not to import time.

    `RQC_DATABASE_URL` selects the repository. `sa.create_engine()` only builds a
    SQLAlchemy engine (connections are opened lazily, per call), so importing this
    module still touches no network."""

    settings = RuntimeSettings.from_env()
    settings.validate_api()
    database_url = settings.database_url
    assessment_mode = settings.assessment_mode or ASSESSMENT_MODE_INLINE
    if assessment_mode == ASSESSMENT_MODE_ENQUEUE and not database_url:
        # Refuse to start rather than silently downgrade to inline. The outbox worker
        # is a separate process reading `assessment_jobs` from PostgreSQL; with the
        # in-memory repository nothing would ever drain the jobs this API enqueues, and
        # every run would stall at its settlement barrier with no visible cause.
        raise RuntimeError(
            "RQC_ASSESSMENT_MODE=enqueue requires RQC_DATABASE_URL — the assessment "
            "outbox is a database table drained by the chat-worker process. Set "
            "RQC_DATABASE_URL, or run the API in inline mode."
        )
    if database_url:
        # 엔진 생성은 커넥션을 열지 않는다 — import는 여전히 네트워크를 건드리지 않는다.
        engine = build_postgres_engine(settings, role="runtime")
        content_source: ContentDefinitionSource = PostgresContentSource(engine)
        repository = PostgresSplitRunRepository(engine, content_source=content_source)
    else:
        content_source = default_content_source()
        repository = None  # PocRunStore가 같은 source로 in-memory 저장소를 만든다
    return PocRunStore(
        pipeline_factory=_LazyPipelineFactory(content_source),
        content_source=content_source,
        repository=repository,
        assessment_mode=assessment_mode,
        include_debug=settings.environment != "production",
    )


_store = _build_default_store()


def _database_engine() -> sa.Engine | None:
    """Return the repository engine without creating a connection or provider client."""
    repository = getattr(_store, "_repository", None)
    engine = getattr(repository, "_engine", None)
    return engine if isinstance(engine, sa.Engine) else None


class CreateRunBody(BaseModel):
    characterId: str = Field(min_length=1, max_length=128)
    chapterId: str = Field(min_length=1, max_length=128)
    meetingContext: str | None = Field(default=None, max_length=128)
    carryoverFromRunId: str | None = Field(default=None, max_length=128)


class SendMessageBody(BaseModel):
    userMessage: str = Field(min_length=1, max_length=4000)
    clientMessageId: str = Field(min_length=1, max_length=128)

    @field_validator("clientMessageId", "userMessage", mode="before")
    @classmethod
    def strip_text(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value


class FinalizeRunBody(BaseModel):
    clientActionId: str = Field(min_length=1, max_length=128)


class OpenChapterSessionBody(BaseModel):
    meetingContext: str | None = Field(default=None, max_length=128)
    carryoverFromRunId: str | None = Field(default=None, max_length=128)


def _error(
    status_code: int, code: str, message: str, *, request_id: str | None = None
) -> JSONResponse:
    payload: dict[str, Any] = {
        "detail": {"error": {"code": code, "message": message, "retryable": False}}
    }
    if request_id is not None:
        payload["requestId"] = request_id
    response = JSONResponse(status_code=status_code, content=payload)
    if request_id is not None:
        response.headers["X-Request-Id"] = request_id
    return response


@app.middleware("http")
async def _platform_identity_and_request_id(request: Request, call_next):
    """Enforce the Platform-to-chat trust boundary once per request.

    Probes intentionally stay unauthenticated: they are bound to loopback/internal
    networking by deployment, and must not require a secret in their command line.
    """
    request_id = request.headers.get("X-Request-Id", "").strip() or str(uuid.uuid4())
    if len(request_id) > 128:
        return _error(400, "REQUEST_ID_INVALID", "X-Request-Id must be at most 128 characters")
    request.state.request_id = request_id
    if request.url.path not in {
        "/live",
        "/ready",
        "/health",
        "/docs",
        "/docs/oauth2-redirect",
        "/redoc",
        "/openapi.json",
    }:
        default_mode = "trusted-header" if os.getenv("RQC_ENV") == "production" else "local"
        mode = os.getenv("RQC_AUTH_MODE", default_mode)
        if mode == "trusted-header":
            user_id = request.headers.get("X-User-Id", "").strip()
            if not 1 <= len(user_id) <= 128:
                return _error(
                    401,
                    "AUTHENTICATION_REQUIRED",
                    "authenticated user identity is required",
                    request_id=request_id,
                )
            expected = os.getenv("RQC_INTERNAL_AUTH_TOKEN")
            supplied = request.headers.get("X-RQC-Internal-Token")
            if not expected or not supplied or not hmac.compare_digest(supplied, expected):
                return _error(
                    401,
                    "INTERNAL_AUTHENTICATION_REQUIRED",
                    "valid internal authentication is required",
                    request_id=request_id,
                )
            request.state.user_id = user_id
        elif mode == "local":
            request.state.user_id = (
                request.headers.get("X-User-Id")
                or os.getenv("RQC_LOCAL_USER_ID")
                or DEFAULT_POC_USER_ID
            ).strip()
        else:
            return _error(
                500, "AUTH_MODE_INVALID", "unsupported RQC_AUTH_MODE", request_id=request_id
            )
    response = await call_next(request)
    response.headers["X-Request-Id"] = request_id
    return response


def _resolve_user(x_user_id: str | None) -> str:
    """Resolve identity at the API boundary without storing auth sessions here.

    `trusted-header` is for a gateway that authenticates the browser, strips any
    client-supplied identity header, and injects `X-User-Id`. Local POC mode remains
    explicit and isolated from production deployments.
    """

    default_mode = "trusted-header" if os.getenv("RQC_ENV") == "production" else "local"
    mode = os.getenv("RQC_AUTH_MODE", default_mode)
    if mode == "trusted-header":
        user_id = (x_user_id or "").strip()
        if not 1 <= len(user_id) <= 128:
            raise HTTPException(
                status_code=401,
                detail={
                    "error": {
                        "code": "AUTHENTICATION_REQUIRED",
                        "message": "authenticated user identity is required",
                        "retryable": False,
                    }
                },
            )
        return user_id
    if mode == "local":
        return (x_user_id or os.getenv("RQC_LOCAL_USER_ID") or DEFAULT_POC_USER_ID).strip()
    raise HTTPException(
        status_code=500,
        detail={
            "error": {
                "code": "AUTH_MODE_INVALID",
                "message": f"unsupported RQC_AUTH_MODE: {mode}",
                "retryable": False,
            }
        },
    )


@app.get(
    "/live",
    tags=["Health"],
    summary="서비스 생존 확인",
    description="프로세스의 생존 상태를 확인한다.",
)
def live() -> dict[str, str]:
    """Process liveness only; never touches DB/content/provider state."""
    return {"status": "ok"}


@app.get(
    "/health",
    tags=["Health"],
    summary="호환용 생존 확인",
    description="기존 클라이언트 호환을 위해 프로세스의 생존 상태를 확인한다.",
)
def health() -> dict[str, str]:
    """Compatibility alias for /live; scheduled for removal after one release."""
    return {"status": "ok", "deprecated": "use /live"}


def _assert_ready() -> None:
    engine = _database_engine()
    if engine is None:
        raise RuntimeError("database repository is not configured")
    with engine.connect() as connection:
        connection.execute(sa.text("SELECT 1"))
        database_revision = connection.execute(
            sa.text("SELECT version_num FROM alembic_version")
        ).scalar_one()
    script = ScriptDirectory.from_config(Config("alembic.ini"))
    if database_revision != script.get_current_head():
        raise RuntimeError("database migration revision is not at the application head")
    content_source = _store._content_source
    pointer_with_release = getattr(content_source, "pointer_with_release", None)
    if callable(pointer_with_release):
        # A release head must exist before catalog resolution can be trusted.
        pointer_with_release("quest", "han-seoyun")
    quests = list_quests(content_source)
    if not quests:
        raise RuntimeError("published quest catalog is empty")
    model_revisions: set[str] = set()
    for quest in quests:
        for binding in quest.chapters:
            resolved = resolve_quest_chapter(content_source, quest, binding.chapter_id)
            model_revisions.update(
                (
                    resolved.prompt_bundle.dialogue.model_config_revision,
                    resolved.prompt_bundle.assessment.model_config_revision,
                    resolved.prompt_bundle.final_dialogue.model_config_revision,
                )
            )
    # Resolve the currently published configuration and check keys only. No provider call.
    for revision in model_revisions:
        config = resolve_model_config(content_source, revision)
        if not os.getenv(config.api_key_env):
            raise RuntimeError("a provider credential is not configured")


@app.get(
    "/ready",
    tags=["Health"],
    summary="서비스 준비 상태 확인",
    description="데이터베이스, 콘텐츠, 제공자 설정을 포함한 서비스 준비 상태를 확인한다.",
)
def ready() -> dict[str, str]:
    """Readiness validates local dependencies; it must never call an LLM provider."""
    try:
        _assert_ready()
    except Exception as exc:
        # Deliberately do not leak DSNs, provider config, or content internals.
        raise HTTPException(
            status_code=503,
            detail={
                "error": {
                    "code": "NOT_READY",
                    "message": "service dependencies are not ready",
                    "retryable": True,
                }
            },
        ) from exc
    return {"status": "ok"}


@app.get(
    "/v1/characters",
    tags=["Catalog"],
    summary="캐릭터·챕터 카탈로그 조회",
    description="발행된 캐릭터와 챕터 카탈로그를 조회한다.",
)
def list_characters() -> list[dict[str, Any]]:
    """콘텐츠(quest) × 코드(챕터 모듈)로 조립한 캐릭터·챕터 카탈로그.

    `X-User-Id`를 읽지 않는다 — 카탈로그는 소유자별 상태가 아니라 발행된 콘텐츠다.
    `_store.list_characters()`는 요청 시점에 pointer를 조회하므로 publish 직후
    서버 재시작 없이 새 캐릭터가 나타난다(§7.3).
    """

    try:
        return _store.list_characters()
    except (ContentSourceError, ValueError) as exc:
        # 해석 실패한 캐릭터만 빼고 부분 목록을 주지 않는다(§10.1). publish 검증을
        # 통과한 상태에서는 불가능한 조건이라, 조용한 부분 성공은 운영에서 원인
        # 없는 "캐릭터가 사라짐"으로만 관측된다. `ValueError`는 `UnknownChapterModule`·
        # `QuestSpecError`를 함께 잡는다.
        raise HTTPException(
            status_code=500,
            detail={
                "error": {
                    "code": "CATALOG_UNRESOLVABLE",
                    "message": str(exc),
                    "retryable": False,
                }
            },
        ) from exc


@app.post(
    "/v1/runs",
    tags=["Session"],
    summary="직접 챕터 실행 생성",
    description="지정한 캐릭터와 챕터로 새 실행을 생성한다.",
)
def create_run(body: CreateRunBody, x_user_id: str | None = Header(default=None)) -> dict[str, Any]:
    try:
        return _store.create(
            character_id=body.characterId,
            chapter_id=body.chapterId,
            meeting_context=body.meetingContext,
            carryover_from_run_id=body.carryoverFromRunId,
            user_id=_resolve_user(x_user_id),
        )
    except KeyError as exc:
        raise HTTPException(
            status_code=404,
            detail={
                "error": {
                    "code": "CHARACTER_NOT_FOUND",
                    "message": str(exc),
                    "retryable": False,
                }
            },
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail={
                "error": {
                    "code": "BAD_REQUEST",
                    "message": str(exc),
                    "retryable": False,
                }
            },
        ) from exc
    except RuntimeError as exc:
        # `_LazyPipelineFactory._ensure()` -> `build_role_clients()` raises this
        # helpful `RuntimeError` naming the missing `apiKeyEnv` variable — without
        # this catch it falls through to FastAPI's unhandled-exception 500, which
        # hides the actionable message from the client.
        raise HTTPException(
            status_code=503,
            detail={
                "error": {
                    "code": "PROVIDER_UNCONFIGURED",
                    "message": str(exc),
                    "retryable": False,
                }
            },
        ) from exc


@app.get(
    "/v1/carryover-options",
    tags=["Journey"],
    summary="이어하기 후보 조회",
    description="사용자가 이어서 진행할 수 있는 챕터 실행 후보를 조회한다.",
)
def carryover_options(
    chapterId: str,
    characterId: str = "han-seoyun",
    x_user_id: str | None = Header(default=None),
) -> dict[str, Any]:
    try:
        return _store.carryover_options(characterId, chapterId, user_id=_resolve_user(x_user_id))
    except KeyError as exc:
        raise HTTPException(
            status_code=404,
            detail={
                "error": {
                    "code": "CHARACTER_NOT_FOUND",
                    "message": str(exc),
                    "retryable": False,
                }
            },
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail={
                "error": {
                    "code": "BAD_REQUEST",
                    "message": str(exc),
                    "retryable": False,
                }
            },
        ) from exc


@app.get(
    "/v1/me/playthroughs",
    tags=["Journey"],
    summary="플레이스루 기록 조회",
    description="현재 사용자의 플레이스루 기록을 조회한다.",
)
def list_my_playthroughs(
    limit: int = 20,
    cursor: str | None = None,
    x_user_id: str | None = Header(default=None),
) -> dict[str, Any]:
    try:
        return _store.playthrough_history(
            user_id=_resolve_user(x_user_id),
            limit=limit,
            cursor=cursor,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail={
                "error": {
                    "code": "BAD_CURSOR",
                    "message": str(exc),
                    "retryable": False,
                }
            },
        ) from exc


@app.get(
    "/v1/me/characters/{character_id}/journey",
    tags=["Journey"],
    summary="캐릭터 진행 상태 조회",
    description="현재 사용자의 캐릭터별 챕터 진행 상태를 조회한다.",
)
def get_character_journey(
    character_id: str,
    x_user_id: str | None = Header(default=None),
) -> dict[str, Any]:
    try:
        return _store.character_journey(character_id, user_id=_resolve_user(x_user_id))
    except KeyError as exc:
        raise HTTPException(
            status_code=404,
            detail={
                "error": {
                    "code": "CHARACTER_NOT_FOUND",
                    "message": "character not found",
                    "retryable": False,
                }
            },
        ) from exc


@app.post(
    "/v1/me/characters/{character_id}/chapters/{chapter_id}/session",
    tags=["Session"],
    summary="챕터 세션 생성 또는 재개",
    description=(
        "챕터 세션을 생성하거나 기존 세션을 재개한다. Idempotency-Key는 필수이며, "
        "타임아웃 재시도에도 같은 키를 사용한다."
    ),
)
def open_chapter_session(
    character_id: str,
    chapter_id: str,
    body: OpenChapterSessionBody,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    x_user_id: str | None = Header(default=None),
) -> dict[str, Any]:
    if not idempotency_key or not idempotency_key.strip():
        raise HTTPException(
            status_code=400,
            detail={
                "error": {
                    "code": "IDEMPOTENCY_KEY_REQUIRED",
                    "message": "Idempotency-Key header is required",
                    "retryable": False,
                }
            },
        )
    try:
        return _store.resume_or_create_session(
            character_id,
            chapter_id,
            user_id=_resolve_user(x_user_id),
            meeting_context=body.meetingContext,
            carryover_from_run_id=body.carryoverFromRunId,
            idempotency_key=idempotency_key,
        )
    except KeyError as exc:
        raise HTTPException(
            status_code=404,
            detail={
                "error": {
                    "code": "CHARACTER_NOT_FOUND",
                    "message": "character not found",
                    "retryable": False,
                }
            },
        ) from exc
    except PermissionError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "error": {
                    "code": "CHAPTER_NOT_AVAILABLE",
                    "message": str(exc),
                    "retryable": False,
                }
            },
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail={
                "error": {
                    "code": "BAD_REQUEST",
                    "message": str(exc),
                    "retryable": False,
                }
            },
        ) from exc
    except RuntimeError as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "error": {
                    "code": "SESSION_CREATE_FAILED",
                    "message": str(exc),
                    "retryable": True,
                }
            },
        ) from exc


@app.get(
    "/v1/me/playthroughs/{playthrough_id}/runs",
    tags=["Journey"],
    summary="플레이스루 실행 기록 조회",
    description="현재 사용자의 플레이스루에 속한 실행 기록을 조회한다.",
)
def list_my_playthrough_runs(
    playthrough_id: str,
    x_user_id: str | None = Header(default=None),
) -> dict[str, Any]:
    try:
        return _store.playthrough_runs(
            playthrough_id,
            user_id=_resolve_user(x_user_id),
        )
    except KeyError as exc:
        raise HTTPException(
            status_code=404,
            detail={
                "error": {
                    "code": "PLAYTHROUGH_NOT_FOUND",
                    "message": "playthrough not found",
                    "retryable": False,
                }
            },
        ) from exc


@app.get(
    "/v1/runs/{run_id}",
    tags=["Session"],
    summary="챕터 실행 상태 조회",
    description="현재 사용자의 챕터 실행 상태를 조회한다.",
)
def get_run(run_id: str, x_user_id: str | None = Header(default=None)) -> dict[str, Any]:
    try:
        # A run owned by someone else raises the same `KeyError` a missing run does —
        # 404, not 403 (existence hiding).
        return _store.get(run_id, user_id=_resolve_user(x_user_id))
    except KeyError as exc:
        raise HTTPException(
            status_code=404,
            detail={
                "error": {
                    "code": "RUN_NOT_FOUND",
                    "message": "session not found",
                    "retryable": False,
                    "runId": run_id,
                }
            },
        ) from exc


@app.post(
    "/v1/runs/{run_id}/messages",
    tags=["Dialogue"],
    summary="일반 대화 발화 전송",
    description=(
        "챕터 실행에 일반 대화 발화를 비동기로 접수한다. clientMessageId를 재시도에도 같은 "
        "값으로 사용하고, 응답의 generationJobId를 GET /events에서 구독한다."
    ),
    status_code=202,
)
def send_message(
    run_id: str,
    body: SendMessageBody,
    x_user_id: str | None = Header(default=None),
):
    user_id = _resolve_user(x_user_id)
    try:
        return _store.accept_message(
            run_id,
            body.userMessage,
            user_id=user_id,
            client_message_id=body.clientMessageId,
        )
    except KeyError as exc:
        raise HTTPException(
            status_code=404,
            detail={
                "error": {
                    "code": "RUN_NOT_FOUND",
                    "message": "session not found",
                    "retryable": False,
                    "runId": run_id,
                    "turnUnchanged": True,
                }
            },
        ) from exc
    except PermissionError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "error": {
                    "code": "CHAPTER_NOT_ACTIVE",
                    "message": str(exc),
                    "retryable": False,
                    "runId": run_id,
                    "turnUnchanged": True,
                }
            },
        ) from exc
    except GenerationInProgress as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "error": {
                    "code": "GENERATION_IN_PROGRESS",
                    "message": str(exc),
                    "retryable": False,
                    "runId": run_id,
                    "turnUnchanged": True,
                }
            },
        ) from exc
    except PocFinalBarrierTimeout as exc:
        # Enqueue mode only: an assessment barrier gave up waiting for the worker.
        # Always retryable, but `turnUnchanged` depends on which barrier — the
        # proposal barrier has already committed the proposal (False, resume at the
        # barrier), the beat barrier has committed nothing (True, resend the same
        # message). The error carries that; do not hardcode it here. Must precede the
        # `RuntimeError` catch below, which would otherwise report it as a 400.
        raise HTTPException(
            status_code=503,
            detail={
                "error": {
                    "code": "FINAL_BARRIER_TIMEOUT",
                    "retryable": True,
                    "turnUnchanged": exc.turn_unchanged,
                }
            },
        ) from exc
    except PocGenerationFailure as exc:
        raise HTTPException(
            status_code=502,
            detail={
                "error": {
                    "code": "GENERATION_FAILED",
                    "stage": exc.stage,
                    "retryable": True,
                    "turnUnchanged": exc.turn_unchanged,
                }
            },
        ) from exc
    except ConcurrentRunUpdate as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "error": {
                    "code": "RUN_CONCURRENTLY_MODIFIED",
                    "message": "run changed concurrently; refresh and retry",
                    "retryable": True,
                    "runId": run_id,
                    "turnUnchanged": True,
                }
            },
        ) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(
            status_code=400,
            detail={
                "error": {
                    "code": "RUNTIME_ERROR",
                    "message": str(exc),
                    "retryable": True,
                    "runId": run_id,
                    "turnUnchanged": True,
                }
            },
        ) from exc


@app.get(
    "/v1/runs/{run_id}/events",
    tags=["Dialogue"],
    summary="비동기 대화 출력 이벤트 재생",
    description="현재 사용자의 durable generation event를 Last-Event-ID 다음부터 SSE로 재생한다.",
)
async def generation_events(
    run_id: str,
    request: Request,
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    x_user_id: str | None = Header(default=None),
) -> StreamingResponse:
    try:
        cursor = _last_event_id(last_event_id)
        user_id = _resolve_user(x_user_id)
        events = _store.generation_events(
            run_id,
            user_id=user_id,
            after_event_id=cursor,
        )
    except KeyError as exc:
        raise HTTPException(
            status_code=404,
            detail={
                "error": {
                    "code": "RUN_NOT_FOUND",
                    "message": "session not found",
                    "retryable": False,
                    "runId": run_id,
                }
            },
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail={
                "error": {
                    "code": "LAST_EVENT_ID_INVALID",
                    "message": str(exc),
                    "retryable": False,
                    "runId": run_id,
                }
            },
        ) from exc
    async def stream():
        nonlocal cursor
        pending = events
        last_keepalive = asyncio.get_running_loop().time()
        while True:
            for event in pending:
                cursor = event.event_id
                payload = {
                    "generationJobId": event.job_id,
                    "runId": event.run_id,
                    "turnNo": event.turn_no,
                    **dict(event.payload),
                }
                if event.event_type == "accepted":
                    raw = payload.get("status")
                    if isinstance(raw, str):
                        payload["status"] = public_generation_status(raw)
                yield _encode_sse(
                    event.event_type,
                    payload,
                    event_id=str(event.event_id),
                )
                if _closes_generation_stream(run_id, event, user_id=user_id):
                    return
            if await request.is_disconnected():
                return
            now = asyncio.get_running_loop().time()
            if now - last_keepalive >= 10:
                yield ": keepalive\n\n"
                last_keepalive = now
            await asyncio.sleep(0.25)
            pending = await asyncio.to_thread(
                _store.generation_events,
                run_id,
                user_id=user_id,
                after_event_id=cursor,
            )

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )


@app.post(
    "/v1/runs/{run_id}/finalize",
    tags=["Dialogue"],
    summary="챕터 종료 및 결과 정산",
    description=(
        "챕터 실행을 종료하고 결과를 정산한다. clientActionId는 필수이며, "
        "재시도에도 같은 값을 사용한다."
    ),
)
def finalize_run(
    run_id: str,
    body: FinalizeRunBody,
    x_user_id: str | None = Header(default=None),
) -> dict[str, Any]:
    try:
        return _store.finalize(
            run_id,
            user_id=_resolve_user(x_user_id),
            client_action_id=body.clientActionId,
        )
    except KeyError as exc:
        raise HTTPException(
            status_code=404,
            detail={
                "error": {
                    "code": "RUN_NOT_FOUND",
                    "message": "session not found",
                    "retryable": False,
                    "runId": run_id,
                    "turnUnchanged": True,
                }
            },
        ) from exc
    except PermissionError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "error": {
                    "code": "CHAPTER_NOT_ACTIVE",
                    "message": str(exc),
                    "retryable": False,
                    "runId": run_id,
                    "turnUnchanged": True,
                }
            },
        ) from exc
    except GenerationInProgress as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "error": {
                    "code": "GENERATION_IN_PROGRESS",
                    "message": str(exc),
                    "retryable": False,
                    "runId": run_id,
                    "turnUnchanged": True,
                }
            },
        ) from exc
    except PocFinalBarrierTimeout as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "error": {
                    "code": "FINAL_BARRIER_TIMEOUT",
                    "retryable": True,
                    "turnUnchanged": exc.turn_unchanged,
                }
            },
        ) from exc
    except PocGenerationFailure as exc:
        raise HTTPException(
            status_code=502,
            detail={
                "error": {
                    "code": "GENERATION_FAILED",
                    "stage": exc.stage,
                    "retryable": True,
                    "turnUnchanged": exc.turn_unchanged,
                }
            },
        ) from exc
    except ConcurrentRunUpdate as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "error": {
                    "code": "RUN_CONCURRENTLY_MODIFIED",
                    "message": "run changed concurrently; refresh and retry",
                    "retryable": True,
                    "runId": run_id,
                    "turnUnchanged": True,
                }
            },
        ) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(
            status_code=400,
            detail={
                "error": {
                    "code": "RUNTIME_ERROR",
                    "message": str(exc),
                    "retryable": True,
                    "runId": run_id,
                    "turnUnchanged": True,
                }
            },
        ) from exc


def _closes_generation_stream(run_id: str, event, *, user_id: str) -> bool:
    """Close after the latest job's terminal event, not a previous turn's ready/failed."""

    if event.event_type not in {item.value for item in TERMINAL_GENERATION_EVENTS}:
        return False
    latest = _store.latest_generation_job(run_id, user_id=user_id)
    if latest is None:
        return True
    return event.job_id == latest.job_id and latest.status in {
        GenerationStatus.READY,
        GenerationStatus.FAILED,
    }


def _last_event_id(value: str | None) -> int:
    if value is None or not value.strip():
        return 0
    try:
        cursor = int(value)
    except ValueError as exc:
        raise ValueError("Last-Event-ID must be a non-negative integer") from exc
    if cursor < 0:
        raise ValueError("Last-Event-ID must be a non-negative integer")
    return cursor


def _encode_sse(event: str, payload: object, *, event_id: str | None = None) -> str:
    parts = []
    if event_id is not None:
        parts.append(f"id: {event_id}")
    parts.append(f"event: {event}")
    parts.append(
        "data: "
        + json.dumps(_json_value(payload), ensure_ascii=False, separators=(",", ":"))
    )
    return "\n".join(parts) + "\n\n"


def _json_value(value: object) -> object:
    """Thaw immutable durable-event payloads before handing them to ``json``."""

    if isinstance(value, Mapping):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_json_value(item) for item in value]
    if isinstance(value, list):
        return [_json_value(item) for item in value]
    return value
