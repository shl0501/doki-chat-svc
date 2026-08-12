"""FastAPI entry for Frontend Pipeline POC.

Run:
  uv run uvicorn relationship_quest_chat.poc_api.app:app --port 8010

Persistence is chosen by `RQC_DATABASE_URL`:

* **set** (e.g. `postgresql+psycopg://rqc:rqc@localhost:54329/rqc`) — runs, transcripts,
  ledgers and settlements live in PostgreSQL, so restarting the process (including
  `--reload`) resumes every run exactly where it was. The only thing a restart drops is
  the in-flight retry for a turn whose assessment call failed; that turn's assessment is
  then lost (the durable assessment outbox is what removes this).
* **unset** — the store falls back to an in-memory repository. Then do NOT pass
  `--reload`: a reload restarts the process and silently wipes every in-flight
  run/session and carryover lineage.
"""

from __future__ import annotations

import os
from typing import Any

import sqlalchemy as sa
from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from relationship_quest_chat.adapters.content.pg_source import PostgresContentSource
from relationship_quest_chat.adapters.storage.postgres.repository import (
    PostgresSplitRunRepository,
)
from relationship_quest_chat.application.split_generation import SplitModelPipeline
from relationship_quest_chat.poc_api.generation import PocPipelineFactory, build_role_clients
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

app = FastAPI(title="Relationship Quest POC API", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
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
                build_role_clients(self._content_source),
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

    database_url = os.environ.get("RQC_DATABASE_URL")
    assessment_mode = os.environ.get("RQC_ASSESSMENT_MODE", ASSESSMENT_MODE_INLINE)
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
        engine = sa.create_engine(database_url, future=True)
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
    )


_store = _build_default_store()


class CreateRunBody(BaseModel):
    characterId: str
    chapterId: str
    meetingContext: str | None = None
    carryoverFromRunId: str | None = None


class SendMessageBody(BaseModel):
    userMessage: str = Field(min_length=1)
    clientMessageId: str | None = None


def _resolve_user(x_user_id: str | None) -> str:
    """The caller's owner id for this request.

    Spec §2 assumes a gateway fills `X-User-Id`; the POC has none, so an absent (or
    empty) header resolves to the single local user every pre-identity run was stored
    under. That keeps `apps/poc-web` and every existing client working unchanged while
    the ownership checks below are real for anyone who does send the header.
    """

    return x_user_id or DEFAULT_POC_USER_ID


@app.get("/health")
def health() -> dict[str, str]:
    # No `X-User-Id`: a liveness probe touches no run and has no owner.
    return {"status": "ok"}


@app.get("/v1/characters")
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
        raise HTTPException(status_code=500, detail={
            "error": {
                "code": "CATALOG_UNRESOLVABLE",
                "message": str(exc),
                "retryable": False,
            }
        }) from exc


@app.post("/v1/runs")
def create_run(
    body: CreateRunBody, x_user_id: str | None = Header(default=None)
) -> dict[str, Any]:
    try:
        return _store.create(
            character_id=body.characterId,
            chapter_id=body.chapterId,
            meeting_context=body.meetingContext,
            carryover_from_run_id=body.carryoverFromRunId,
            user_id=_resolve_user(x_user_id),
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail={
            "error": {
                "code": "CHARACTER_NOT_FOUND",
                "message": str(exc),
                "retryable": False,
            }
        }) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={
            "error": {
                "code": "BAD_REQUEST",
                "message": str(exc),
                "retryable": False,
            }
        }) from exc
    except RuntimeError as exc:
        # `_LazyPipelineFactory._ensure()` -> `build_role_clients()` raises this
        # helpful `RuntimeError` naming the missing `apiKeyEnv` variable — without
        # this catch it falls through to FastAPI's unhandled-exception 500, which
        # hides the actionable message from the client.
        raise HTTPException(status_code=503, detail={
            "error": {
                "code": "PROVIDER_UNCONFIGURED",
                "message": str(exc),
                "retryable": False,
            }
        }) from exc


@app.get("/v1/carryover-options")
def carryover_options(
    chapterId: str,
    characterId: str = "han-seoyun",
    x_user_id: str | None = Header(default=None),
) -> dict[str, Any]:
    try:
        return _store.carryover_options(
            characterId, chapterId, user_id=_resolve_user(x_user_id)
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail={
            "error": {
                "code": "CHARACTER_NOT_FOUND",
                "message": str(exc),
                "retryable": False,
            }
        }) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={
            "error": {
                "code": "BAD_REQUEST",
                "message": str(exc),
                "retryable": False,
            }
        }) from exc


@app.get("/v1/runs/{run_id}")
def get_run(
    run_id: str, x_user_id: str | None = Header(default=None)
) -> dict[str, Any]:
    try:
        # A run owned by someone else raises the same `KeyError` a missing run does —
        # 404, not 403 (existence hiding).
        return _store.get(run_id, user_id=_resolve_user(x_user_id))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail={
            "error": {
                "code": "RUN_NOT_FOUND",
                "message": "session not found",
                "retryable": False,
                "runId": run_id,
            }
        }) from exc


@app.post("/v1/runs/{run_id}/messages")
def send_message(
    run_id: str, body: SendMessageBody, x_user_id: str | None = Header(default=None)
) -> dict[str, Any]:
    try:
        return _store.send_message(
            run_id,
            body.userMessage,
            user_id=_resolve_user(x_user_id),
            client_message_id=body.clientMessageId,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail={
            "error": {
                "code": "RUN_NOT_FOUND",
                "message": "session not found",
                "retryable": False,
                "runId": run_id,
                "turnUnchanged": True,
            }
        }) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=409, detail={
            "error": {
                "code": "CHAPTER_NOT_ACTIVE",
                "message": str(exc),
                "retryable": False,
                "runId": run_id,
                "turnUnchanged": True,
            }
        }) from exc
    except PocFinalBarrierTimeout as exc:
        # Enqueue mode only: an assessment barrier gave up waiting for the worker.
        # Always retryable, but `turnUnchanged` depends on which barrier — the
        # proposal barrier has already committed the proposal (False, resume at the
        # barrier), the beat barrier has committed nothing (True, resend the same
        # message). The error carries that; do not hardcode it here. Must precede the
        # `RuntimeError` catch below, which would otherwise report it as a 400.
        raise HTTPException(status_code=503, detail={
            "error": {
                "code": "FINAL_BARRIER_TIMEOUT",
                "retryable": True,
                "turnUnchanged": exc.turn_unchanged,
            }
        }) from exc
    except PocGenerationFailure as exc:
        raise HTTPException(status_code=502, detail={
            "error": {
                "code": "GENERATION_FAILED",
                "stage": exc.stage,
                "retryable": True,
                "turnUnchanged": exc.turn_unchanged,
            }
        }) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail={
            "error": {
                "code": "RUNTIME_ERROR",
                "message": str(exc),
                "retryable": True,
                "runId": run_id,
                "turnUnchanged": True,
            }
        }) from exc
