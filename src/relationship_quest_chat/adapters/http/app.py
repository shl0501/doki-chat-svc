"""FastAPI entry for the chat-svc HTTP adapter.

Run:
  uv run uvicorn relationship_quest_chat.adapters.http.app:app --port 8010

Persistence is chosen by `RQC_DATABASE_URL`:

* **set** (e.g. `postgresql+psycopg://dokilabs:dokilabs-local@localhost:54329/chat_svc`) — runs, transcripts,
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
import logging
import os
import time
import uuid
from contextlib import aclosing, asynccontextmanager
from typing import Annotated, Any
from uuid import UUID

import sqlalchemy as sa
from fastapi import FastAPI, Header, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from relationship_quest_chat.adapters.content.aggregate_repository import (
    PostgresContentRepository,
)
from relationship_quest_chat.adapters.draft_stream.postgres import PostgresDraftEventListener
from relationship_quest_chat.adapters.http.bounded_calls import (
    BoundedCallCapacityExceeded,
    BoundedCallRunner,
)
from relationship_quest_chat.adapters.http.canonical_generation_read import (
    canonical_generation_batch_response,
)
from relationship_quest_chat.adapters.http.draft_stream import (
    DraftStreamUnavailable,
    DraftSubscriberHub,
)
from relationship_quest_chat.adapters.http.generation_sse import (
    InlineStreamingResponse,
    durable_generation_stream,
    inline_generation_stream,
    live_generation_stream,
)
from relationship_quest_chat.adapters.http.http_errors import (
    LastEventIdInvalid,
    error_response,
    http_exception,
    register_exception_handlers,
)
from relationship_quest_chat.adapters.http.identity import CanonicalUUID
from relationship_quest_chat.adapters.http.inline_capacity import InlineGenerationCapacity
from relationship_quest_chat.adapters.http.run_events import create_run_events_router
from relationship_quest_chat.adapters.http.service import (
    DEFAULT_LOCAL_USER_ID,
    RunStore,
    default_content_repository,
)
from relationship_quest_chat.adapters.llm.role_clients import EnvRoleClientFactory
from relationship_quest_chat.adapters.outbound.tts import tts_client_for
from relationship_quest_chat.adapters.storage.postgres.engine import build_postgres_engine
from relationship_quest_chat.adapters.storage.postgres.lifecycle import (
    LifecycleAck,
    LifecycleAdmissionDisabled,
    LifecycleCommand,
    LifecycleCommandKind,
    PostgresLifecycleCommandStore,
)
from relationship_quest_chat.adapters.storage.postgres.repository import (
    PostgresChapterRunRepository,
)
from relationship_quest_chat.adapters.storage.postgres.run_events import PostgresRunEventStore
from relationship_quest_chat.application.chapter_generation import ChapterModelPipeline
from relationship_quest_chat.application.errors import (
    InvalidPagination,
    SafetyEvaluationFailed,
    SafetyPolicyBlocked,
)
from relationship_quest_chat.application.inline_generation import InlineGenerationService
from relationship_quest_chat.application.pipeline import PipelineFactory
from relationship_quest_chat.application.safety import POLICY_REVISION, SafetyAction
from relationship_quest_chat.chat_generation_worker.dialogue import PipelineTextGenerator
from relationship_quest_chat.config import RuntimeSettings
from relationship_quest_chat.domain.turn_output import (
    TERMINAL_GENERATION_EVENTS,
    GenerationExecutionMode,
)
from relationship_quest_chat.operations import admission_phases
from relationship_quest_chat.operations import command_stages
from relationship_quest_chat.operations.events import emit_operational_event, is_operational_token
from relationship_quest_chat.operations.snapshot import (
    OperationsSnapshotUnavailable,
    QueueSnapshot,
    read_operational_snapshot,
)
from relationship_quest_chat.ports.chapter_run_repository import GenerationInProgress
from relationship_quest_chat.ports.content_repository import ContentRepository

LOGGER = logging.getLogger("relationship_quest_chat.adapters.http.app")

_BOUNDED_HTTP_METHODS = frozenset(
    {"CONNECT", "DELETE", "GET", "HEAD", "OPTIONS", "PATCH", "POST", "PUT", "TRACE"}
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


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    global _lifecycle_calls
    runtime_settings = RuntimeSettings.from_env()
    if runtime_settings.generation_fleet_budget_path:
        from relationship_quest_chat.operations.generation_replica_budget import validate_runtime_manifest
        owner = _inline_generation._execution_owner
        if owner is None:
            raise RuntimeError("fleet manifest requires process-owned generation")
        report = validate_runtime_manifest(
            runtime_settings.generation_fleet_budget_path, runtime_settings,
            execution_slots=owner.max_executions, queue_bytes=owner._budget.max_bytes,
        )
        LOGGER.info("generation fleet allocation validated: %s", report)
    if isinstance(_lifecycle_calls, BoundedCallRunner) and _lifecycle_calls.closed:
        _lifecycle_calls = _new_lifecycle_runner()
    lifecycle_tasks = _start_lifecycle_drain()
    # 목적지가 지정돼 있으면 계측 링을 주기적으로 비운다. 종료 때 한 번만 쓰면
    # 링보다 오래 사는 실행은 앞부분을 잃고도 파일은 멀쩡해 보인다.
    command_stages.start_collection()
    try:
        if RuntimeSettings.from_env().generation_execution_mode is GenerationExecutionMode.WORKER:
            await _draft_stream_hub.start()
        yield
    finally:
        # The consumers stop accepting new claims here. Whatever they already
        # handed to the executor keeps running; the runner's own close is what
        # waits for those futures, and a permit is returned only when its future
        # is actually done.
        await _stop_lifecycle_drain(lifecycle_tasks)
        await _inline_capacity.close()
        await _inline_generation.aclose()
        await _inline_calls.close()
        await _canonical_read_calls.close()
        await _lifecycle_calls.close()
        await _draft_stream_hub.stop()
        # 계측 링 버퍼의 마지막 배출이다. 목적지를 정하지 않았으면 아무것도 쓰지
        # 않는다. 계측 실패가 종료를 막으면 안 되므로 예외는 기록만 하고 삼킨다.
        try:
            admission_phases.drain_on_shutdown()
        except Exception:
            LOGGER.exception("diagnostic sink drain failed")
        # 수집기를 먼저 멈춰 마지막 배출의 기록자가 하나만 남게 한다. 멈춤이
        # 취소로 끝나도 stop_and_drain 이 최종 표지를 남긴다.
        try:
            await command_stages.stop_and_drain()
        except Exception:
            LOGGER.exception("diagnostic sink drain failed")


app = FastAPI(
    title="Relationship Quest Chat API",
    version="0.1.0",
    lifespan=_lifespan,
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
register_exception_handlers(app)


class _LazyPipelineFactory:
    """`PipelineFactory`-shaped proxy that defers the real factory's
    construction — and therefore its provider-key `.env` access via
    `EnvRoleClientFactory.clients_for` (§9.6) — until the store's first actual use.

    `import relationship_quest_chat.adapters.http.app` must not touch the environment
    (global import-purity constraint); a plain `RunStore(pipeline_factory=
    PipelineFactory(EnvRoleClientFactory()))`
    at module scope would build the real factory eagerly at import time, which is
    what this class avoids. This module (`app.py`) is the app assembly;
    `_LazyPipelineFactory` is its permanent lazy-construction seam, not a
    placeholder for a later task.
    """

    def __init__(self) -> None:
        self._factory: PipelineFactory | None = None

    def _ensure(self) -> PipelineFactory:
        if self._factory is None:
            self._factory = PipelineFactory(
                EnvRoleClientFactory(
                    require_async_dialogue=(
                        RuntimeSettings.from_env().generation_execution_mode
                        is GenerationExecutionMode.INLINE
                    ),
                )
            )
        return self._factory

    @property
    def user_display_name(self):
        return self._ensure().user_display_name

    def make(self, **kwargs) -> ChapterModelPipeline:
        return self._ensure().make(**kwargs)


def _build_default_store() -> RunStore:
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
    if not database_url:
        # In-memory repository: only for local experiments and tests. The assessment
        # outbox is drained by the assessment-worker process reading PostgreSQL, so
        # without a database nothing settles a run's final turn. Production refuses
        # this in `validate_api()`; elsewhere we warn loudly instead of hiding it.
        LOGGER.warning(
            "RQC_DATABASE_URL is unset: using the in-memory repository. Assessment "
            "jobs are never drained without the assessment-worker and a database."
        )
    if settings.tts_base_url is None and settings.environment == "production":
        # A legacy terminal line — one written when an explicit user proposal routes
        # terminal on `POST /messages` — is spoken from this process, not the worker,
        # so an unset URL is not only a worker concern: such an ending would silently
        # ship with no voice. (`/finalize` is settlement only and speaks nothing, so it
        # is not what this warning is about.) A warning, not a refusal, because audio is
        # a courtesy — the text still commits.
        LOGGER.warning(
            "RQC_TTS_BASE_URL is unset; in-process voice dispatch for a legacy terminal "
            "line uses the stub and sends nothing"
        )
    if database_url:
        # 엔진 생성은 커넥션을 열지 않는다 — import는 여전히 네트워크를 건드리지 않는다.
        engine = build_postgres_engine(settings, role="runtime")
        content_repository: ContentRepository = PostgresContentRepository(engine)
        repository = PostgresChapterRunRepository(
            engine,
            run_events_enabled=settings.run_events_enabled,
            session_heads_enabled=settings.session_heads_enabled,
            execution_state_enabled=settings.execution_state_enabled,
        )
    else:
        content_repository = default_content_repository()
        repository = None
    return RunStore(
        pipeline_factory=_LazyPipelineFactory(),
        content_repository=content_repository,
        repository=repository,
        include_debug=settings.environment != "production",
        tts=tts_client_for(
            base_url=settings.tts_base_url,
            api_token=settings.tts_internal_token or settings.internal_auth_token,
            timeout_seconds=settings.tts_timeout_seconds,
        ),
        tts_dispatch_mode=settings.tts_dispatch_mode,
    )


_store = _build_default_store()


def _database_engine() -> sa.Engine | None:
    """Return the repository engine without creating a connection or provider client."""
    repository = getattr(_store, "_repository", None)
    engine = getattr(repository, "_engine", None)
    return engine if isinstance(engine, sa.Engine) else None


def _build_draft_stream_hub() -> DraftSubscriberHub:
    engine = _database_engine()
    settings = RuntimeSettings.from_env()
    if engine is None or settings.database_url is None:
        return DraftSubscriberHub(None)
    listener = PostgresDraftEventListener(
        settings.database_url,
        connect_timeout_seconds=settings.db_connect_timeout_seconds,
    )
    return DraftSubscriberHub(listener)


_draft_stream_hub = _build_draft_stream_hub()
_inline_settings = RuntimeSettings.from_env()
_inline_capacity = InlineGenerationCapacity(
    max_in_flight=_inline_settings.inline_generation_max_in_flight,
    max_waiters=_inline_settings.inline_generation_max_waiters,
    wait_timeout=_inline_settings.inline_generation_wait_timeout_seconds,
)
_inline_calls = BoundedCallRunner(
    _inline_settings.inline_db_max_concurrency,
    max_waiters=_inline_settings.inline_db_max_waiters,
    wait_timeout=_inline_settings.inline_db_wait_timeout_seconds,
)
_canonical_read_calls = BoundedCallRunner(
    _inline_settings.canonical_read_max_concurrency,
    max_waiters=_inline_settings.canonical_read_max_waiters,
    wait_timeout=_inline_settings.canonical_read_wait_timeout_seconds,
    thread_name_prefix="rqc-canonical-read",
)


# The shared lifecycle runner serves two kinds of work. Control is the HTTP
# command surface: accept, status, completion claim, release and ACK, plus the
# run-event receipts. Execution is the drain that claims a ready command and
# performs it. Both keep sharing the existing `lifecycle_max_concurrency` thread
# budget; only the way that budget is shared changed.
LIFECYCLE_CONTROL_ROLE = "lifecycle_control"
LIFECYCLE_EXECUTION_ROLE = "lifecycle_execution"
LIFECYCLE_RUNNER_ROLES = (LIFECYCLE_CONTROL_ROLE, LIFECYCLE_EXECUTION_ROLE)


def _lifecycle_role_reservations(limit: int) -> dict[str, int]:
    """Per-role floors inside the unchanged total. Idle floors are borrowed.

    One slot is the control floor, so a waiting control call takes the next
    returned slot instead of queueing behind execution. The remainder is the
    execution floor, so a continuous stream of control calls cannot keep
    execution out for an unbounded number of returned slots. Neither floor idles:
    a role with nothing waiting lends its floor to the other.

    A one-thread runner has no room for two floors. There both floors are zero
    and the two roles simply share the single slot, which executes commands
    serially. That configuration is safe, and it is not an improvement.
    """
    if limit < 2:
        return {LIFECYCLE_CONTROL_ROLE: 0, LIFECYCLE_EXECUTION_ROLE: 0}
    return {LIFECYCLE_CONTROL_ROLE: 1, LIFECYCLE_EXECUTION_ROLE: limit - 1}


def _lifecycle_execution_consumers(limit: int) -> int:
    """Fixed consumer count, read from runtime settings and never above the runner.

    The backlog does not change this number: consumers claim one command each and
    come back, so a large backlog makes more passes rather than more tasks.
    """
    return max(1, limit)


def _new_lifecycle_runner() -> BoundedCallRunner:
    settings = _inline_settings
    return BoundedCallRunner(
        settings.lifecycle_max_concurrency,
        max_waiters=settings.lifecycle_max_waiters,
        wait_timeout=settings.lifecycle_wait_timeout_seconds,
        thread_name_prefix="rqc-lifecycle",
        on_acquired=command_stages.runner_acquired,
        roles=LIFECYCLE_RUNNER_ROLES,
        reservations=_lifecycle_role_reservations(settings.lifecycle_max_concurrency),
        default_role=LIFECYCLE_CONTROL_ROLE,
    )


_lifecycle_calls = _new_lifecycle_runner()


def _build_lifecycle_store() -> PostgresLifecycleCommandStore | None:
    engine = _database_engine()
    repository = getattr(_store, "_repository", None)
    if engine is None or not isinstance(repository, PostgresChapterRunRepository):
        return None
    return PostgresLifecycleCommandStore(engine, repository=repository, runtime=_store._runtime)


_lifecycle_store = _build_lifecycle_store()
_run_events_engine = _database_engine()
_run_events_store = (
    PostgresRunEventStore(_run_events_engine) if _run_events_engine is not None else None
)
app.include_router(
    create_run_events_router(
        _run_events_store,
        internal_token=lambda: os.getenv("RQC_INTERNAL_AUTH_TOKEN"),
        runner=lambda: _lifecycle_calls,
        # Run-event receipts are control-side calls on the same shared runner, so
        # they take the control floor rather than competing as a third role that
        # the fixed thread budget has no reservation left for.
        role=LIFECYCLE_CONTROL_ROLE,
    )
)


class _LifecycleWake:
    """Revision-counted wake shared by every execution consumer.

    A shared `asyncio.Event` cannot carry this: whichever consumer clears it
    consumes the signal for all of them, so a commit that arrives while the other
    consumers are mid-scan can be dropped and its command then waits for the
    fallback poll. Here a consumer reads the revision before it scans and waits
    only for the revision to move past what it read. A signal published during a
    scan is therefore already visible when that consumer starts waiting, and no
    consumer can clear another's signal.
    """

    def __init__(self) -> None:
        self._revision = 0
        self._waiters: set[asyncio.Event] = set()

    @property
    def revision(self) -> int:
        return self._revision

    @property
    def waiting(self) -> int:
        return len(self._waiters)

    def signal(self) -> None:
        # HTTP acceptance and stream cleanup run on the owning event loop.
        self._revision += 1
        for waiter in self._waiters:
            waiter.set()

    async def wait(self, seen: int, *, timeout: float | None) -> int:
        if self._revision != seen:
            return self._revision
        waiter = asyncio.Event()
        self._waiters.add(waiter)
        try:
            async with asyncio.timeout(timeout):
                await waiter.wait()
        except TimeoutError:
            # Assessment workers and detached generation can commit in another
            # process or without a live stream. The durable due scan is
            # authoritative, so the poll is a fallback and not the main path.
            pass
        finally:
            self._waiters.discard(waiter)
        return self._revision


class _LifecycleSweepSchedule:
    """Keeps the global expired-generation sweep on its own period and batch.

    `run_ready` ran the sweep once per batch call. Single-claim execution would
    otherwise run the whole global sweep once per claimed command, which is a
    different and much heavier schedule. One consumer takes the sweep at most
    once per poll interval; the per-run necessity check inside the claim is
    untouched and still runs for every command that executes.
    """

    def __init__(self, interval: float) -> None:
        self._interval = interval
        self._next_at = 0.0
        self._holder_present = False

    def take(self) -> bool:
        if self._holder_present or time.monotonic() < self._next_at:
            return False
        self._holder_present = True
        return True

    def done(self) -> None:
        self._holder_present = False
        self._next_at = time.monotonic() + self._interval


_lifecycle_wake: _LifecycleWake | None = None
_LIFECYCLE_DRAIN_MAX_PASSES = 8


def _wake_lifecycle_drain() -> None:
    # HTTP acceptance and stream cleanup run on the owning event loop.
    if _lifecycle_wake is not None:
        _lifecycle_wake.signal()


async def _execute_one_ready(store, runner, *, recover_expired: bool):
    """Take an execution slot first, then claim and run exactly one command.

    The claim is made inside the runner call, so a consumer never holds a durable
    lease it has no slot to execute with, and nothing is parked in an executor
    queue ahead of the threads that would run it.

    The pass id is allocated before the slot is requested, because the wait for
    that slot is the part with no identity of its own: the queue and runner-wait
    records open before any command is known. Carrying one id from here into the
    store is what lets the wait be joined to whatever this pass ends up claiming.
    """
    command_stages.bind()
    pass_id = uuid.uuid4().hex
    # execution_queue 는 permit 을 받는 순간 닫힌다. 아래 호출이 돌아올 때까지가
    # 아니라 배출 소비자가 실행권을 기다린 시간만 담으므로, 뒤이어 열리는
    # execution_claim 과 execution_run 을 감싸지 않는다.
    command_stages.begin_runner_wait(reason="lifecycle", pass_id=pass_id)
    try:
        return await runner.run(
            store.run_one_ready,
            role=LIFECYCLE_EXECUTION_ROLE,
            recover_expired=recover_expired,
            pass_id=pass_id,
        )
    except BaseException as error:
        command_stages.runner_acquired(outcome=command_stages._outcome(error))
        raise
    finally:
        command_stages.discard_runner_wait()


async def _lifecycle_execution_consumer(store, runner, wake, sweep) -> None:
    while True:
        # Read the wake revision before the scan. Anything published from here on
        # is newer than what this pass can see, so the wait below returns at once
        # instead of sleeping through work that arrived during the scan.
        seen = wake.revision
        try:
            for _ in range(_LIFECYCLE_DRAIN_MAX_PASSES):
                recovering = sweep.take()
                try:
                    progress = await _execute_one_ready(
                        store, runner, recover_expired=recovering
                    )
                finally:
                    if recovering:
                        sweep.done()
                if progress is None or progress.claimed == 0:
                    break
                # Waiting/failed work can have ready work behind it. The store
                # excludes future/unready rows; bound even repeated races.
                await asyncio.sleep(0)
            else:
                # The bounded drain used its whole budget while commands were
                # still there. Republish the wake so this consumer yields its
                # turn without the remaining backlog waiting for the poll.
                wake.signal()
        except asyncio.CancelledError:
            raise
        except BoundedCallCapacityExceeded:
            # The shared runner is saturated. Which role the next returned slot
            # goes to is the runner's decision, not this consumer's.
            pass
        except Exception:
            if runner.closed:
                # Shutdown began while this pass was in flight. Stop claiming.
                return
            LOGGER.exception("lifecycle drain iteration failed")
        await wake.wait(seen, timeout=_inline_settings.worker_poll_seconds)


async def _wake_lifecycle_after_stream(stream):
    try:
        async with aclosing(stream):
            async for frame in stream:
                yield frame
    finally:
        _wake_lifecycle_drain()


def _start_lifecycle_drain() -> tuple[asyncio.Task[None], ...]:
    """Start the fixed set of execution consumers for this process.

    The count comes from runtime settings and never exceeds the runner's thread
    count, so no thread, process or executor queue is added. With a one-thread
    runner this is a single consumer and execution stays serial.
    """
    global _lifecycle_wake
    if _lifecycle_store is None:
        return ()
    wake = _LifecycleWake()
    _lifecycle_wake = wake
    sweep = _LifecycleSweepSchedule(_inline_settings.worker_poll_seconds)
    count = _lifecycle_execution_consumers(_inline_settings.lifecycle_max_concurrency)
    return tuple(
        asyncio.create_task(
            _lifecycle_execution_consumer(_lifecycle_store, _lifecycle_calls, wake, sweep),
            name=f"lifecycle-execution-{index}",
        )
        for index in range(count)
    )


async def _stop_lifecycle_drain(tasks) -> None:
    """Stop claiming. Work already handed to the executor is not abandoned here.

    Cancelling a consumer cancels only its await. The executor future it started
    keeps running, keeps its permit until it finishes, and the runner's own close
    is what waits for it. No lease is reclaimed and no permit is returned early.
    """
    global _lifecycle_wake
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    _lifecycle_wake = None


_inline_text = PipelineTextGenerator(
    _store._repository,
    _store._pipeline_factory,
    call_runner=_inline_calls,
)
_inline_generation = InlineGenerationService(
    _store._repository,
    text=_inline_text,
    capacity=_inline_capacity,
    calls=_inline_calls,
    lease_seconds=_inline_settings.worker_lease_seconds,
    provider_timeout_seconds=_inline_settings.provider_timeout_seconds,
    tts=tts_client_for(
        base_url=_inline_settings.tts_base_url,
        api_token=_inline_settings.tts_internal_token or _inline_settings.internal_auth_token,
        timeout_seconds=_inline_settings.tts_timeout_seconds,
    ),
    tts_dispatch_mode=_inline_settings.tts_dispatch_mode,
    text_only_beta=_inline_settings.text_only_beta,
    voice_live_channel_ttl_seconds=_inline_settings.voice_live_channel_ttl_seconds,
    process_owned=_inline_settings.process_owned_generation_enabled,
    execution_owner_max_executions=_inline_settings.inline_generation_max_in_flight,
    observer_write_timeout_seconds=_inline_settings.generation_observer_write_timeout_seconds,
)


class CreateRunBody(BaseModel):
    character_uid: CanonicalUUID = Field(alias="characterUid")
    chapter_uid: CanonicalUUID = Field(alias="chapterUid")
    meeting_context: str | None = Field(default=None, alias="meetingContext", max_length=128)
    carryover_from_run_id: str | None = Field(
        default=None, alias="carryoverFromRunId", max_length=128
    )
    #: 이 run 의 음성 채널이 쓸 voice-svc 의 영구 Voice UUID.
    voice_id: str | None = Field(default=None, alias="voiceId", max_length=128)
    user_display_name: str | None = Field(default=None, alias="userDisplayName", max_length=64)
    #: 통화가 pin하는 배경 키. 게이트 없는 챕터에서만 받는다.
    background: str | None = Field(default=None, max_length=64)

    model_config = ConfigDict(populate_by_name=True)


_LEGACY_TTS_OPENAPI_DESCRIPTION = (
    "Legacy non-beta field. Production text-only beta rejects any supplied "
    "ttsClientId with TTS_DISABLED; omit it."
)

_FINALIZE_TTS_OPENAPI_DESCRIPTION = (
    "Deprecated and ignored. Settlement-only finalize generates no terminal "
    "dialogue and dispatches no voice, so this field has no effect. Production "
    "text-only beta still rejects any supplied ttsClientId with TTS_DISABLED; omit it."
)


class SendMessageBody(BaseModel):
    userMessage: str = Field(min_length=1, max_length=4000)
    clientMessageId: str = Field(min_length=1, max_length=128)
    targetAttempt: int | None = Field(default=None, strict=True, gt=0)
    ttsClientId: str | None = Field(
        default=None,
        min_length=1,
        max_length=128,
        description=_LEGACY_TTS_OPENAPI_DESCRIPTION,
    )

    @field_validator("clientMessageId", "userMessage", "ttsClientId", mode="before")
    @classmethod
    def strip_text(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value


class OpenOpeningBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    clientMessageId: str = Field(min_length=1, max_length=128)
    targetAttempt: int | None = Field(default=None, strict=True, gt=0)
    ttsClientId: str | None = Field(
        default=None,
        min_length=1,
        max_length=128,
        description=_LEGACY_TTS_OPENAPI_DESCRIPTION,
    )

    @field_validator("clientMessageId", "ttsClientId", mode="before")
    @classmethod
    def strip_text(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value


class EndRunBody(BaseModel):
    clientActionId: str = Field(min_length=1, max_length=128)

    @field_validator("clientActionId", mode="before")
    @classmethod
    def strip_text(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value


class FinalizeRunBody(BaseModel):
    clientActionId: str = Field(min_length=1, max_length=128)
    ttsClientId: str | None = Field(
        default=None,
        min_length=1,
        max_length=128,
        description=_FINALIZE_TTS_OPENAPI_DESCRIPTION,
    )

    @field_validator("clientActionId", "ttsClientId", mode="before")
    @classmethod
    def strip_text(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value


def _reject_tts_when_text_only(tts_client_id: str | None) -> None:
    if tts_client_id is None:
        return
    if RuntimeSettings.from_env().text_only_beta:
        raise http_exception(422, "TTS_DISABLED", "TTS is disabled during the text-only beta")


def _accept_message(
    run_id: str,
    body: SendMessageBody,
    *,
    user_id: str,
) -> dict[str, Any]:
    if body.targetAttempt is not None:
        raise GenerationInProgress("targetAttempt requires inline generation")
    _reject_tts_when_text_only(body.ttsClientId)
    try:
        return _store.accept_message(
            run_id,
            body.userMessage,
            user_id=user_id,
            client_message_id=body.clientMessageId,
            tts_client_id=body.ttsClientId,
        )
    except SafetyPolicyBlocked as exc:
        emit_operational_event(
            LOGGER,
            "safety.decision",
            direction="input",
            action="BLOCK",
            reasonCode=exc.reason_code,
            policyRevision=POLICY_REVISION,
            runId=run_id,
        )
        raise
    except SafetyEvaluationFailed:
        emit_operational_event(
            LOGGER,
            "safety.decision",
            direction="input",
            action="BLOCK",
            reasonCode="SAFETY_EVALUATION_FAILED",
            policyRevision=POLICY_REVISION,
            runId=run_id,
        )
        raise


def _accept_opening(
    run_id: str,
    body: OpenOpeningBody,
    *,
    user_id: str,
) -> dict[str, Any]:
    if body.targetAttempt is not None:
        raise GenerationInProgress("targetAttempt requires inline generation")
    _reject_tts_when_text_only(body.ttsClientId)
    return _store.accept_opening(
        run_id,
        user_id=user_id,
        client_message_id=body.clientMessageId,
        tts_client_id=body.ttsClientId,
    )


def _validate_inline_input(message: str) -> None:
    try:
        decision = _store._turns._safety_policy.evaluate_input(message)
    except Exception as exc:
        raise SafetyEvaluationFailed() from exc
    if decision.action is SafetyAction.BLOCK:
        assert decision.reason_code is not None
        raise SafetyPolicyBlocked(decision.reason_code)


class OpenChapterSessionBody(BaseModel):
    meetingContext: str | None = Field(default=None, max_length=128)
    carryoverFromRunId: str | None = Field(default=None, max_length=128)
    # 이 run 의 음성 채널이 쓸 voice-svc 의 영구 Voice UUID. 캐릭터→Voice 매핑의 정본은
    # 플랫폼 api 이고 여기서는 받은 값을 run 에 pin 만 한다. 없으면 음성 없는 run(자막 폴백).
    voiceId: str | None = Field(default=None, max_length=128)
    # 캐릭터가 이 run 에서 부를 사용자 이름. 정본은 플랫폼 회원 프로필이고
    # 여기서는 받은 값을 run 에 pin 만 한다. 없으면 기본 이름을 쓴다.
    userDisplayName: str | None = Field(default=None, max_length=64)
    #: 첫 마디는 받지 않는다 — 정본은 챕터 콘텐츠(`chapterDefinition.opening`)이고
    #: run 을 열 때 콘텐츠에서 pin 한다.
    #: 통화가 pin하는 배경 키. 게이트 없는 챕터에서만 받는다.
    background: str | None = Field(default=None, max_length=64)


class StrictLifecycleBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LifecycleCommandBody(StrictLifecycleBody):
    operationId: str = Field(min_length=1, max_length=128)
    clientActionId: str = Field(min_length=1, max_length=128)
    commandKind: LifecycleCommandKind
    characterUid: CanonicalUUID
    chapterUid: CanonicalUUID


class LifecycleClaimBody(StrictLifecycleBody):
    limit: Annotated[int, Field(strict=True, ge=1, le=20)]


class LifecycleAckBody(StrictLifecycleBody):
    operationId: str = Field(min_length=1, max_length=128)
    claimToken: UUID
    resultVersion: Annotated[int, Field(strict=True, ge=1, le=1)]
    resultDigest: str = Field(pattern=r"^[0-9a-f]{64}$")


class LifecycleAckBatchBody(StrictLifecycleBody):
    acks: list[LifecycleAckBody] = Field(max_length=20)


class LifecycleReleaseBatchBody(StrictLifecycleBody):
    releases: list[LifecycleAckBody] = Field(min_length=1, max_length=20)


LIFECYCLE_MAX_REQUEST_BYTES = 64 * 1024
LIFECYCLE_REQUEST_READ_TIMEOUT_SECONDS = 1.0
LIFECYCLE_EXECUTION_TIMEOUT_SECONDS = 2.5


async def _bounded_lifecycle_body(request: Request) -> bytes:
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            declared = int(content_length)
        except ValueError:
            raise http_exception(
                422, "LIFECYCLE_REQUEST_INVALID", "Content-Length must be a non-negative integer"
            ) from None
        if declared < 0:
            raise http_exception(
                422, "LIFECYCLE_REQUEST_INVALID", "Content-Length must be a non-negative integer"
            )
        if declared > LIFECYCLE_MAX_REQUEST_BYTES:
            raise http_exception(
                413, "LIFECYCLE_REQUEST_TOO_LARGE", "lifecycle request exceeds 64 KiB"
            )
    body = bytearray()
    try:
        async with asyncio.timeout(LIFECYCLE_REQUEST_READ_TIMEOUT_SECONDS):
            async for chunk in request.stream():
                if len(body) + len(chunk) > LIFECYCLE_MAX_REQUEST_BYTES:
                    raise http_exception(
                        413,
                        "LIFECYCLE_REQUEST_TOO_LARGE",
                        "lifecycle request exceeds 64 KiB",
                    )
                body.extend(chunk)
    except TimeoutError:
        raise http_exception(
            408, "LIFECYCLE_REQUEST_TIMEOUT", "lifecycle request body timed out", retryable=True
        ) from None
    return bytes(body)


async def _parse_lifecycle_body(request: Request, body_type: type[StrictLifecycleBody]):
    raw = await _bounded_lifecycle_body(request)
    try:
        value = json.loads(raw)
        return body_type.model_validate(value)
    except (UnicodeDecodeError, json.JSONDecodeError, ValidationError, TypeError, ValueError):
        raise http_exception(
            422, "LIFECYCLE_REQUEST_INVALID", "lifecycle request is invalid"
        ) from None


async def _run_lifecycle_call(operation, *args, role=LIFECYCLE_CONTROL_ROLE, **kwargs):
    try:
        async with asyncio.timeout(LIFECYCLE_EXECUTION_TIMEOUT_SECONDS):
            return await _lifecycle_calls.run(
                operation, *args, role=role, **kwargs
            )
    except BoundedCallCapacityExceeded:
        error = http_exception(
            503,
            "LIFECYCLE_CAPACITY_EXCEEDED",
            "lifecycle execution capacity is exhausted",
            retryable=True,
        )
        error.headers = {"Retry-After": "1"}
        raise error from None
    except TimeoutError:
        error = http_exception(
            503,
            "LIFECYCLE_EXECUTION_TIMEOUT",
            "lifecycle execution timed out",
            retryable=True,
        )
        error.headers = {"Retry-After": "1"}
        raise error from None


def _error(
    status_code: int, code: str, message: str, *, request_id: str | None = None
) -> JSONResponse:
    return error_response(status_code, code, message, request_id=request_id)


def _is_lifecycle_user_path(path: str) -> bool:
    return (
        path.startswith("/v1/runs/") and path.endswith(("/lifecycle", "/lifecycle-status"))
    ) or (path.startswith("/internal/v2/runs/") and path.endswith("/control"))


def _requires_lifecycle_internal_auth(path: str) -> bool:
    return path in {
        "/internal/generations:recover",
        "/internal/run-events:resolve",
        "/internal/run-events:claim",
        "/internal/run-events:ack",
        "/internal/run-events:ackBatch",
        "/internal/run-events:release",
        "/internal/lifecycle-completions:claim",
        "/internal/lifecycle-completions:ack",
        "/internal/lifecycle-completions:release",
    } or _is_lifecycle_user_path(path)


def _validate_internal_token(request: Request, request_id: str) -> JSONResponse | None:
    expected = os.getenv("RQC_INTERNAL_AUTH_TOKEN")
    supplied = request.headers.get("X-RQC-Internal-Token")
    if not expected or not supplied or not hmac.compare_digest(supplied, expected):
        return _error(
            401,
            "INTERNAL_AUTHENTICATION_REQUIRED",
            "valid internal authentication is required",
            request_id=request_id,
        )
    return None


@app.middleware("http")
async def _platform_identity_and_request_id(request: Request, call_next):
    """Enforce the Platform-to-chat trust boundary once per request.

    Probes intentionally stay unauthenticated: they are bound to loopback/internal
    networking by deployment, and must not require a secret in their command line.
    """
    started = time.monotonic()
    request_id = request.headers.get("X-Request-Id", "").strip() or str(uuid.uuid4())
    if not is_operational_token(request_id):
        response = _error(
            400,
            "REQUEST_ID_INVALID",
            "X-Request-Id must be a bounded token of at most 128 characters",
        )
        _emit_http_completion(request, response.status_code, None, started)
        return response
    request.state.request_id = request_id
    # 두 프로세스가 같은 id 로 구간을 잇는다. 시간축은 프로세스별로 따로 본다.
    admission_phases.bind(request_id)
    response = None
    if request.url.path == "/internal/operations" or _requires_lifecycle_internal_auth(
        request.url.path
    ):
        response = _validate_internal_token(request, request_id)
        if response is None and _is_lifecycle_user_path(request.url.path):
            user_id = request.headers.get("X-User-Id", "").strip()
            if not 1 <= len(user_id) <= 128:
                response = _error(
                    401,
                    "AUTHENTICATION_REQUIRED",
                    "authenticated user identity is required",
                    request_id=request_id,
                )
            else:
                request.state.user_id = user_id
    elif not request.url.path.startswith("/internal/content/") and request.url.path not in {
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
                response = _error(
                    401,
                    "AUTHENTICATION_REQUIRED",
                    "authenticated user identity is required",
                    request_id=request_id,
                )
            expected = os.getenv("RQC_INTERNAL_AUTH_TOKEN")
            supplied = request.headers.get("X-RQC-Internal-Token")
            if response is None and (
                not expected or not supplied or not hmac.compare_digest(supplied, expected)
            ):
                response = _error(
                    401,
                    "INTERNAL_AUTHENTICATION_REQUIRED",
                    "valid internal authentication is required",
                    request_id=request_id,
                )
            if response is None:
                request.state.user_id = user_id
        elif mode == "local":
            request.state.user_id = (
                request.headers.get("X-User-Id")
                or os.getenv("RQC_LOCAL_USER_ID")
                or DEFAULT_LOCAL_USER_ID
            ).strip()
        else:
            response = _error(
                500, "AUTH_MODE_INVALID", "unsupported RQC_AUTH_MODE", request_id=request_id
            )
    if response is None:
        try:
            response = await call_next(request)
        except Exception:
            _emit_http_completion(request, 500, request_id, started)
            raise
    response.headers["X-Request-Id"] = request_id
    _emit_http_completion(request, response.status_code, request_id, started)
    return response


def _emit_http_completion(
    request: Request,
    status_code: int,
    request_id: str | None,
    started: float,
) -> None:
    route = request.scope.get("route")
    template = getattr(route, "path", None)
    fields: dict[str, object] = {
        "role": "api",
        "route": template if isinstance(template, str) else "<unmatched>",
        "method": request.method if request.method in _BOUNDED_HTTP_METHODS else "OTHER",
        "statusClass": f"{status_code // 100}xx",
        "latencyMs": max(0, round((time.monotonic() - started) * 1000)),
    }
    if request_id is not None:
        fields["requestId"] = request_id
    emit_operational_event(
        LOGGER,
        "http.request.completed",
        **fields,
    )


def _resolve_user(x_user_id: str | None) -> str:
    """Resolve identity at the API boundary without storing auth sessions here.

    `trusted-header` is for a gateway that authenticates the browser, strips any
    client-supplied identity header, and injects `X-User-Id`. Local mode remains
    explicit and isolated from production deployments.
    """

    default_mode = "trusted-header" if os.getenv("RQC_ENV") == "production" else "local"
    mode = os.getenv("RQC_AUTH_MODE", default_mode)
    if mode == "trusted-header":
        user_id = (x_user_id or "").strip()
        if not 1 <= len(user_id) <= 128:
            raise http_exception(
                401,
                "AUTHENTICATION_REQUIRED",
                "authenticated user identity is required",
            )
        return user_id
    if mode == "local":
        return (x_user_id or os.getenv("RQC_LOCAL_USER_ID") or DEFAULT_LOCAL_USER_ID).strip()
    raise http_exception(500, "AUTH_MODE_INVALID", f"unsupported RQC_AUTH_MODE: {mode}")


def _catalog_limit(limit: int) -> int:
    if not 1 <= limit <= 100:
        raise InvalidPagination("catalog limit must be between 1 and 100")
    return limit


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
    from relationship_quest_chat.adapters.http.readiness import assert_ready

    assert_ready(engine)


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
        raise http_exception(
            503,
            "NOT_READY",
            "service dependencies are not ready",
            retryable=True,
        ) from exc
    return {"status": "ok"}


def _serialize_queue_snapshot(queue: QueueSnapshot) -> dict[str, int | float | None]:
    return {
        "pending": queue.pending,
        "failed": queue.failed,
        "oldestPendingSeconds": queue.oldest_pending_seconds,
    }


@app.get("/internal/operations", include_in_schema=False)
def internal_operations() -> dict[str, object]:
    engine = _database_engine()
    if engine is None:
        raise http_exception(
            503,
            "OPERATIONS_UNAVAILABLE",
            "operations snapshot is unavailable",
            retryable=True,
        )
    try:
        snapshot = read_operational_snapshot(engine)
    except OperationsSnapshotUnavailable:
        raise http_exception(
            503,
            "OPERATIONS_UNAVAILABLE",
            "operations snapshot is unavailable",
            retryable=True,
        ) from None
    return {
        "schemaVersion": "rqc-operations-v1",
        "observedAt": snapshot.observed_at.isoformat(),
        "migrationHead": snapshot.migration_head,
        "contentReleaseId": snapshot.content_release_id,
        "generation": _serialize_queue_snapshot(snapshot.generation),
        "assessment": _serialize_queue_snapshot(snapshot.assessment),
        "lifecycle": {
            "waiting": snapshot.lifecycle.waiting,
            "unacked": snapshot.lifecycle.unacked,
            "failed": snapshot.lifecycle.failed,
            "oldestWaitingSeconds": snapshot.lifecycle.oldest_waiting_seconds,
            "oldestUnackedSeconds": snapshot.lifecycle.oldest_unacked_seconds,
            "oldestFailedSeconds": snapshot.lifecycle.oldest_failed_seconds,
        },
        "assessmentBacklogDepth": snapshot.assessment_backlog_depth,
        "assessmentAdmission": {
            "mode": snapshot.assessment_admission_mode,
            "reserved": snapshot.assessment_reserved_credits,
            "unprojected": snapshot.assessment_unprojected_credits,
            "oldestSeconds": snapshot.assessment_oldest_credit_seconds,
            "shadowRejected": snapshot.assessment_shadow_rejections,
        },
        "generationModes": {
            "worker": snapshot.generation_worker,
            "inline": snapshot.generation_inline,
            "retryableFailed": snapshot.generation_retryable_failed,
        },
        "inlineAdmission": {
            "active": _inline_capacity.active,
            "waiting": _inline_capacity.waiting,
            "rejections": _inline_capacity.rejections,
        },
        "draftStreaming": {
            "transport": "postgres-notify",
            "listenerReady": _draft_stream_hub.ready,
            "notificationQueueUsage": snapshot.postgres_notification_queue_usage,
        },
    }


@app.get(
    "/v1/characters",
    tags=["Catalog"],
    summary="발행 캐릭터 요약 목록 조회",
    description="현재 release의 캐릭터 요약을 cursor 기반으로 페이지 조회한다.",
)
def list_characters(
    limit: int = 20,
    cursor: str | None = None,
) -> dict[str, Any]:
    """현재 release에 포함된 캐릭터 요약의 cursor 페이지.

    `X-User-Id`를 읽지 않는다 — 카탈로그는 소유자별 상태가 아니라 발행된 콘텐츠다.
    응답 항목은 챕터를 포함하지 않으며 다음 페이지는 cursor가 고정한 release를 유지한다.
    """

    return _store.list_characters(limit=_catalog_limit(limit), cursor=cursor)


@app.get("/v1/characters/{characterUid}", tags=["Catalog"], summary="한 캐릭터의 발행 팩")
def get_character(characterUid: CanonicalUUID) -> dict[str, Any]:
    return _store.character_catalog(characterUid)


@app.post(
    "/v1/runs",
    tags=["Session"],
    summary="직접 챕터 실행 생성",
    description="지정한 캐릭터와 챕터로 새 실행을 생성한다.",
)
def create_run(body: CreateRunBody, x_user_id: str | None = Header(default=None)) -> dict[str, Any]:
    return _store.create(
        character_uid=body.character_uid,
        chapter_uid=body.chapter_uid,
        meeting_context=body.meeting_context,
        carryover_from_run_id=body.carryover_from_run_id,
        user_id=_resolve_user(x_user_id),
        voice_id=body.voice_id,
        user_display_name=body.user_display_name,
        background=body.background,
    )


@app.get(
    "/v1/me/characters/{characterUid}/journey",
    tags=["Journey"],
    summary="캐릭터 진행 상태 조회",
    description="현재 사용자의 캐릭터별 챕터 진행 상태를 조회한다.",
)
def get_character_journey(
    characterUid: CanonicalUUID,
    x_user_id: str | None = Header(default=None),
) -> dict[str, Any]:
    return _store.character_journey(characterUid, user_id=_resolve_user(x_user_id))


@app.post(
    "/v1/me/characters/{characterUid}/chapters/{chapterUid}/session",
    tags=["Session"],
    summary="챕터 세션 생성 또는 재개",
    description=(
        "챕터 세션을 생성하거나 기존 세션을 재개한다. Idempotency-Key는 필수이며, "
        "타임아웃 재시도에도 같은 키를 사용한다."
    ),
)
def open_chapter_session(
    characterUid: CanonicalUUID,
    chapterUid: CanonicalUUID,
    body: OpenChapterSessionBody,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    x_user_id: str | None = Header(default=None),
) -> dict[str, Any]:
    if not idempotency_key or not idempotency_key.strip():
        raise http_exception(400, "IDEMPOTENCY_KEY_REQUIRED", "Idempotency-Key header is required")
    return _store.resume_or_create_session(
        characterUid,
        chapterUid,
        user_id=_resolve_user(x_user_id),
        meeting_context=body.meetingContext,
        carryover_from_run_id=body.carryoverFromRunId,
        idempotency_key=idempotency_key,
        voice_id=body.voiceId,
        user_display_name=body.userDisplayName,
        background=body.background,
    )


@app.get(
    "/v1/runs/{run_id}",
    tags=["Session"],
    summary="챕터 실행 상태 조회",
    description="현재 사용자의 챕터 실행 상태를 조회한다.",
)
def get_run(run_id: str, x_user_id: str | None = Header(default=None)) -> dict[str, Any]:
    # A run owned by someone else raises the same `RunNotFound` a missing run does —
    # 404, not 403 (existence hiding).
    return _store.get(run_id, user_id=_resolve_user(x_user_id))


@app.post(
    "/v1/runs/{run_id}/opening:stream",
    tags=["Dialogue"],
    summary="캐릭터 세션 오프닝 접수 및 실시간 출력 스트리밍",
    description=(
        "사용자 발화 없이 turn 0 캐릭터 오프닝을 한 번 생성하거나 기존 결과를 재생한다. "
        "accepted, draft_delta, draft_reset, sentence, output_ready 또는 failed SSE를 전달한다."
    ),
)
async def open_session_opening_stream(
    run_id: str,
    request: Request,
    body: OpenOpeningBody,
    x_user_id: str | None = Header(default=None),
) -> StreamingResponse:
    request_started = time.monotonic()
    user_id = _resolve_user(x_user_id)
    settings = RuntimeSettings.from_env()
    if settings.generation_execution_mode is GenerationExecutionMode.INLINE:
        await _inline_calls.run(_store.require_owned_run, run_id, user_id=user_id)
        _reject_tts_when_text_only(body.ttsClientId)
        session = await _inline_generation.open_opening(
            run_id,
            body.clientMessageId,
            tts_client_id=body.ttsClientId,
            **({"target_attempt": body.targetAttempt} if body.targetAttempt is not None else {}),
        )
        return InlineStreamingResponse(
            session,
            _wake_lifecycle_after_stream(
                inline_generation_stream(request=request, session=session)
            ),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
        )
    if body.targetAttempt is not None:
        await asyncio.to_thread(_store.require_owned_run, run_id, user_id=user_id)
        raise GenerationInProgress("targetAttempt requires inline generation")
    await asyncio.to_thread(_store.get, run_id, user_id=user_id)
    if not _draft_stream_hub.ready:
        raise DraftStreamUnavailable()
    subscription = _draft_stream_hub.subscribe(run_id)
    try:
        accepted = await asyncio.to_thread(
            _accept_opening,
            run_id,
            body,
            user_id=user_id,
        )
        job_id = str(accepted["generationJobId"])
        stored = await asyncio.to_thread(
            _store.generation_events,
            run_id,
            user_id=user_id,
            after_event_id=0,
        )
        accepted_event = next(
            (
                event
                for event in reversed(stored)
                if event.job_id == job_id and event.event_type == "accepted"
            ),
            None,
        )
        if accepted_event is None:
            # 저작된 첫 마디 — 생성 시도가 없어 `accepted` 가 없고 durable 로그에는
            # 준비된 `output_ready` 하나뿐이다. 그 프레임을 그대로 흘리고 닫는다.
            terminal = next(
                event
                for event in reversed(stored)
                if event.job_id == job_id
                and event.event_type in {item.value for item in TERMINAL_GENERATION_EVENTS}
            )
            subscription.close()
            return StreamingResponse(
                durable_generation_stream(
                    request=request,
                    store=_store,
                    run_id=run_id,
                    user_id=user_id,
                    cursor=0,
                    initial_events=(terminal,),
                ),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
            )
        return StreamingResponse(
            live_generation_stream(
                request=request,
                store=_store,
                subscription=subscription,
                run_id=run_id,
                user_id=user_id,
                accepted_event=accepted_event,
                request_started=request_started,
            ),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
        )
    except BaseException:
        subscription.close()
        raise


@app.post(
    "/v1/runs/{run_id}/messages",
    tags=["Dialogue"],
    summary="일반 대화 발화 전송",
    description=(
        "챕터 실행에 일반 대화 발화를 비동기로 접수한다. clientMessageId를 재시도에도 같은 "
        "값으로 사용하고, 응답의 generationJobId를 GET /events에서 구독한다. "
        + _LEGACY_TTS_OPENAPI_DESCRIPTION
    ),
    status_code=202,
)
def send_message(
    run_id: str,
    body: SendMessageBody,
    x_user_id: str | None = Header(default=None),
):
    return _accept_message(run_id, body, user_id=_resolve_user(x_user_id))


@app.post(
    "/v1/runs/{run_id}/messages:stream",
    tags=["Dialogue"],
    summary="일반 대화 발화 접수 및 실시간 출력 스트리밍",
    description=(
        "fetch-compatible POST로 대화 발화를 접수하고 accepted, draft_delta, "
        "draft_reset, sentence, output_ready 또는 failed SSE를 전달한다. "
        "연결이 끊기면 GET /events와 숫자형 Last-Event-ID로 durable 결과를 복구한다."
    ),
)
async def send_message_stream(
    run_id: str,
    request: Request,
    body: SendMessageBody,
    x_user_id: str | None = Header(default=None),
) -> StreamingResponse:
    request_started = time.monotonic()
    user_id = _resolve_user(x_user_id)
    settings = RuntimeSettings.from_env()
    if settings.generation_execution_mode is GenerationExecutionMode.INLINE:
        await _inline_calls.run(_store.require_owned_run, run_id, user_id=user_id)
        _reject_tts_when_text_only(body.ttsClientId)
        _validate_inline_input(body.userMessage)
        session = await _inline_generation.open(
            run_id,
            body.clientMessageId,
            body.userMessage,
            tts_client_id=body.ttsClientId,
            **({"target_attempt": body.targetAttempt} if body.targetAttempt is not None else {}),
        )
        return InlineStreamingResponse(
            session,
            _wake_lifecycle_after_stream(
                inline_generation_stream(request=request, session=session)
            ),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
        )
    if body.targetAttempt is not None:
        await asyncio.to_thread(_store.require_owned_run, run_id, user_id=user_id)
        raise GenerationInProgress("targetAttempt requires inline generation")
    await asyncio.to_thread(_store.get, run_id, user_id=user_id)
    if not _draft_stream_hub.ready:
        raise DraftStreamUnavailable()
    subscription = _draft_stream_hub.subscribe(run_id)
    try:
        accepted = await asyncio.to_thread(
            _accept_message,
            run_id,
            body,
            user_id=user_id,
        )
        job_id = str(accepted["generationJobId"])
        stored = await asyncio.to_thread(
            _store.generation_events,
            run_id,
            user_id=user_id,
            after_event_id=0,
        )
        accepted_event = next(
            event
            for event in reversed(stored)
            if event.job_id == job_id and event.event_type == "accepted"
        )
        return StreamingResponse(
            live_generation_stream(
                request=request,
                store=_store,
                subscription=subscription,
                run_id=run_id,
                user_id=user_id,
                accepted_event=accepted_event,
                request_started=request_started,
            ),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
        )
    except BaseException:
        subscription.close()
        raise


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
    cursor = _last_event_id(last_event_id)
    user_id = _resolve_user(x_user_id)
    events = _store.generation_events(
        run_id,
        user_id=user_id,
        after_event_id=cursor,
    )

    return StreamingResponse(
        durable_generation_stream(
            request=request,
            store=_store,
            run_id=run_id,
            user_id=user_id,
            cursor=cursor,
            initial_events=events,
        ),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )


@app.get(
    "/v1/runs/{run_id}/generation",
    tags=["Dialogue"],
    summary="한 사용자 메시지의 생성 결과 조회",
    description="대기하지 않고 현재 생성 상태와 저장된 종단 결과를 조회한다.",
)
def generation_result_query(
    run_id: str,
    client_message_id: str = Query(alias="clientMessageId"),
    x_user_id: str | None = Header(default=None),
) -> dict[str, Any]:
    return _store.generation_result(
        run_id,
        client_message_id,
        user_id=_resolve_user(x_user_id),
    )


@app.get(
    "/v1/runs/{run_id}/messages/{client_message_id}/generation",
    tags=["Dialogue"],
    summary="한 사용자 메시지의 생성 결과 조회",
    description="대기하지 않고 현재 생성 상태와 저장된 종단 결과를 조회한다.",
)
def generation_result(
    run_id: str,
    client_message_id: str,
    x_user_id: str | None = Header(default=None),
) -> dict[str, Any]:
    return _store.generation_result(
        run_id,
        client_message_id,
        user_id=_resolve_user(x_user_id),
    )


@app.post(
    "/v1/generation-results:batchGet",
    tags=["Dialogue"],
    summary="정확한 완료 생성 결과 일괄 조회",
    description="요청한 READY attempt와 output_ready terminal을 순서대로 일괄 조회한다.",
)
async def canonical_generation_batch_get(
    request: Request,
    x_user_id: str | None = Header(default=None),
) -> Response:
    return await canonical_generation_batch_response(
        request,
        store=_store,
        runner=_canonical_read_calls,
        user_id=_resolve_user(x_user_id),
    )


@app.post(
    "/v1/runs/{run_id}/lifecycle",
    status_code=202,
    tags=["Dialogue"],
    summary="내부 durable lifecycle 명령 접수",
)
async def lifecycle_command(
    run_id: str,
    request: Request,
) -> dict[str, Any]:
    body = await _parse_lifecycle_body(request, LifecycleCommandBody)
    settings = RuntimeSettings.from_env()
    if _lifecycle_store is None:
        raise http_exception(
            503,
            "LIFECYCLE_COMMANDS_UNAVAILABLE",
            "durable lifecycle commands require PostgreSQL",
            retryable=True,
        )
    user_id = getattr(request.state, "user_id", "")
    command = LifecycleCommand(
        operation_id=body.operationId,
        run_id=run_id,
        user_id=user_id,
        character_uid=body.characterUid,
        chapter_uid=body.chapterUid,
        command_kind=body.commandKind,
        client_action_id=body.clientActionId,
    )
    completion = None
    try:
        if settings.lifecycle_inline_execution_enabled:
            # Admission and the first execution attempt share one transaction
            # and one execution slot. A command that can finish now comes back
            # settled, with its result leased under a completion claim token,
            # so the caller need not wait for a consumer and a poll to meet.
            acceptance = await _run_lifecycle_call(
                _lifecycle_store.accept_and_execute,
                command,
                allow_new=settings.lifecycle_commands_enabled,
                role=LIFECYCLE_EXECUTION_ROLE,
            )
            status, completion = acceptance.status, acceptance.completion
        else:
            status = await _run_lifecycle_call(
                _lifecycle_store.accept,
                command,
                allow_new=settings.lifecycle_commands_enabled,
            )
    except LifecycleAdmissionDisabled:
        raise http_exception(
            503, "LIFECYCLE_COMMANDS_DISABLED", "lifecycle commands are disabled", retryable=True
        ) from None
    body = {
        "operationId": status.operation_id,
        "runId": status.run_id,
        "commandKind": status.command_kind.value,
        "state": status.state.value,
    }
    if completion is not None:
        # Nothing is left for the drain here; the consumer would only find a
        # leased SUCCEEDED row. 200 says the command is done, and the body is
        # the same completion the claim endpoint would have returned.
        return JSONResponse(
            status_code=200, content={**body, "completion": _completion_wire(completion)}
        )
    _wake_lifecycle_drain()
    return body


def _completion_wire(completion) -> dict[str, Any]:
    return {
        "operationId": completion.operation_id,
        "claimToken": completion.claim_token,
        "resultVersion": completion.result_version,
        "resultDigest": completion.result_digest,
        "userId": completion.user_id,
        "runId": completion.run_id,
        "characterUid": str(completion.character_uid),
        "chapterUid": str(completion.chapter_uid),
        "commandKind": completion.command_kind.value,
        "result": completion.result,
        **({"runState": completion.run_state} if completion.run_state is not None else {}),
    }


@app.get("/internal/v2/runs/{run_id}/control", tags=["Dialogue"])
async def run_control_v2(run_id: str, request: Request) -> dict[str, Any]:
    if _database_engine() is None:
        raise http_exception(
            503, "RUN_CONTROL_UNAVAILABLE", "PostgreSQL is required", retryable=True
        )
    state = await _canonical_read_calls.run(
        _store._query.read_run_control, run_id, getattr(request.state, "user_id", "")
    )
    ref = state.content_ref
    return {
        "runId": state.run_id,
        "ownerId": state.owner_id,
        "characterUid": str(state.character_uid),
        "chapterUid": str(state.chapter_uid),
        "stateVersion": state.state_version,
        "admissionClosed": state.admission_closed,
        "status": state.status.value,
        "turnLimit": state.turn_limit,
        "usedTurns": state.used_turns,
        "assessedThroughTurn": state.assessed_through_turn,
        "cutoffTurn": state.cutoff_turn,
        "contentRef": {
            "releaseId": ref.release_id,
            "characterVersionId": ref.character_version_id,
            "chapterVersionId": ref.chapter_version_id,
            "generationProfileVersionId": ref.generation_profile_version_id,
        },
    }


@app.get(
    "/v1/runs/{run_id}/lifecycle-status",
    tags=["Dialogue"],
    summary="내부 lifecycle run 상태 조회",
)
async def lifecycle_status(run_id: str, request: Request) -> dict[str, Any]:
    if _lifecycle_store is None:
        raise http_exception(
            503,
            "LIFECYCLE_COMMANDS_UNAVAILABLE",
            "durable lifecycle status requires PostgreSQL",
            retryable=True,
        )
    status = await _run_lifecycle_call(
        _lifecycle_store.status,
        run_id,
        user_id=getattr(request.state, "user_id", ""),
    )
    return {
        "runId": status.run_id,
        "characterUid": str(status.character_uid),
        "chapterUid": str(status.chapter_uid),
        "status": status.status.value,
        "turnLimit": status.turn_limit,
        "usedTurns": status.used_turns,
        "remainingTurns": status.remaining_turns,
    }


@app.post(
    "/internal/lifecycle-completions:claim",
    tags=["Dialogue"],
    summary="내부 durable lifecycle completion claim",
)
async def lifecycle_completion_claim(request: Request) -> dict[str, Any]:
    body = await _parse_lifecycle_body(request, LifecycleClaimBody)
    if _lifecycle_store is None:
        raise http_exception(
            503,
            "LIFECYCLE_COMMANDS_UNAVAILABLE",
            "durable lifecycle commands require PostgreSQL",
            retryable=True,
        )
    completions = await _run_lifecycle_call(_lifecycle_store.claim_completions, limit=body.limit)
    return {"completions": [_completion_wire(completion) for completion in completions]}


@app.post(
    "/internal/lifecycle-completions:release",
    tags=["Dialogue"],
    summary="내부 durable lifecycle completion release",
)
async def lifecycle_completion_release(request: Request) -> dict[str, Any]:
    body = await _parse_lifecycle_body(request, LifecycleReleaseBatchBody)
    if _lifecycle_store is None:
        raise http_exception(
            503,
            "LIFECYCLE_COMMANDS_UNAVAILABLE",
            "durable lifecycle commands require PostgreSQL",
            retryable=True,
        )
    released = await _run_lifecycle_call(
        _lifecycle_store.release_completions,
        [
            LifecycleAck(
                operation_id=release.operationId,
                claim_token=str(release.claimToken),
                result_version=release.resultVersion,
                result_digest=release.resultDigest,
            )
            for release in body.releases
        ],
    )
    return {"released": list(released)}


@app.post(
    "/internal/lifecycle-completions:ack",
    tags=["Dialogue"],
    summary="내부 durable lifecycle completion ack",
)
async def lifecycle_completion_ack(request: Request) -> dict[str, Any]:
    body = await _parse_lifecycle_body(request, LifecycleAckBatchBody)
    if _lifecycle_store is None:
        raise http_exception(
            503,
            "LIFECYCLE_COMMANDS_UNAVAILABLE",
            "durable lifecycle commands require PostgreSQL",
            retryable=True,
        )
    acked = await _run_lifecycle_call(
        _lifecycle_store.ack_completions,
        [
            LifecycleAck(
                operation_id=ack.operationId,
                claim_token=str(ack.claimToken),
                result_version=ack.resultVersion,
                result_digest=ack.resultDigest,
            )
            for ack in body.acks
        ],
    )
    return {"acked": list(acked)}


@app.post(
    "/v1/runs/{run_id}/abandon",
    tags=["Dialogue"],
    summary="챕터 도전 중도 이탈 — 정산 없이 닫는다",
    description=(
        "사용자가 게이트가 있는 챕터 도전을 중간에 떠났을 때 그 run 을 ABANDONED 로 "
        "닫는다. 정산하지 "
        "않으므로 결과도 종단 대사도 생기지 않는다. 닫지 않으면 다음 진입이 열린 run 을 "
        "그대로 이어받아, 앱이 안내한 '이번 도전은 여기서 끝난다'와 어긋난다. "
        "관계 완주 뒤 FREE_CHAT은 이 경로가 아니라 /end로 COMPLETED 처리한다. "
        "이미 끝난(COMPLETED/ABANDONED) run 은 그대로 두고 현재 상태를 돌려준다 — "
        "여러 번 불러도 안전하다."
    ),
)
def abandon_run(
    run_id: str,
    x_user_id: str | None = Header(default=None),
) -> dict[str, Any]:
    return _store.abandon(run_id, user_id=_resolve_user(x_user_id))


@app.post(
    "/v1/runs/{run_id}/finalize",
    tags=["Dialogue"],
    summary="챕터 종료 및 결과 정산",
    description=(
        "챕터 실행을 종료하고 결과를 정산한다. 정산만 수행하며 종단 대사를 생성하지 "
        "않으므로 응답에는 일반 턴 메시지만 담긴다(userFinalMessage/characterDialogue 없음). "
        "clientActionId는 필수다. 이미 정산이 끝난 run은 어떤 clientActionId로 다시 "
        "호출해도 저장된 결과를 그대로 반환한다. " + _FINALIZE_TTS_OPENAPI_DESCRIPTION
    ),
)
def finalize_run(
    run_id: str,
    body: FinalizeRunBody,
    x_user_id: str | None = Header(default=None),
) -> dict[str, Any]:
    _reject_tts_when_text_only(body.ttsClientId)
    return _store.finalize(
        run_id,
        user_id=_resolve_user(x_user_id),
        client_action_id=body.clientActionId,
        tts_client_id=body.ttsClientId,
    )


@app.post(
    "/v1/runs/{run_id}/end",
    tags=["Dialogue"],
    summary="자유 통화 종료",
    description=(
        "정산 없이 run을 COMPLETED로 닫는다. FREE_CHAT 챕터 전용이며 멱등이다. "
        "정산이 있는 챕터는 /finalize를 쓴다."
    ),
)
def end_run(
    run_id: str,
    body: EndRunBody,
    x_user_id: str | None = Header(default=None),
) -> dict[str, Any]:
    return _store.end(
        run_id,
        user_id=_resolve_user(x_user_id),
        client_action_id=body.clientActionId,
    )


def _last_event_id(value: str | None) -> int:
    if value is None or not value.strip():
        return 0
    try:
        cursor = int(value)
    except ValueError as exc:
        raise LastEventIdInvalid() from exc
    if cursor < 0:
        raise LastEventIdInvalid()
    return cursor
