from __future__ import annotations

import json
import logging
import os
import sys
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import pytest

from relationship_quest_chat.operations import canary as canary_module
from relationship_quest_chat.operations.canary import (
    LOAD_BUDGET,
    PROVIDER_BUDGET,
    BudgetedRoleClientFactory,
    CallBudgetExceeded,
    CanaryBudget,
    CanaryError,
    CanaryResult,
    run_load_smoke,
    run_provider_canary,
)
from relationship_quest_chat.ports.author import (
    RoleClients,
    StructuredAuthorCompletion,
    TextAuthorCompletion,
)
from scripts import chat_load_smoke, chat_provider_canary
from tests.content_contracts import (
    ACTIVE_CH1_UID,
    ACTIVE_CHARACTER_UID,
    chapter_content,
    quest_spec,
)

CHARACTER = ACTIVE_CHARACTER_UID
CHAPTER = ACTIVE_CH1_UID
MESSAGE = "여기 자주 와?"
INTERNAL_TOKEN = "internal-test-token"


@dataclass(frozen=True, slots=True)
class _RequestRecord:
    method: str
    path: str
    headers: Mapping[str, str]
    body: Mapping[str, object]


@dataclass(slots=True)
class _StubState:
    failure: str | None = None
    operations_pending: str | None = None
    character: str = str(CHARACTER)
    chapter: str = str(CHAPTER)
    omit_debug: bool = False
    duplicate_resends: bool = False
    requests: list[_RequestRecord] = field(default_factory=list)
    message_posts: dict[str, int] = field(default_factory=dict)
    active: int = 0
    max_active: int = 0
    failed_once: bool = False
    operations_calls: int = 0
    terminal_clock_advance: Callable[[float], None] | None = None
    terminal_advance_seconds: float = 0.0
    terminal_clock_advanced: bool = False
    lock: threading.Lock = field(default_factory=threading.Lock)

    def enter(self) -> None:
        with self.lock:
            self.active += 1
            self.max_active = max(self.max_active, self.active)

    def leave(self) -> None:
        with self.lock:
            self.active -= 1

    def record(self, handler: BaseHTTPRequestHandler) -> _RequestRecord:
        length = int(handler.headers.get("Content-Length", "0"))
        raw = handler.rfile.read(length) if length else b""
        body = json.loads(raw) if raw else {}
        record = _RequestRecord(
            method=handler.command,
            path=handler.path,
            headers={key.lower(): value for key, value in handler.headers.items()},
            body=body,
        )
        with self.lock:
            self.requests.append(record)
        return record


class _StubServer(ThreadingHTTPServer):
    state: _StubState


class _StubHandler(BaseHTTPRequestHandler):
    server: _StubServer

    def do_GET(self) -> None:  # noqa: N802 - stdlib callback name
        self._handle()

    def do_POST(self) -> None:  # noqa: N802 - stdlib callback name
        self._handle()

    def log_message(self, _format: str, *args: object) -> None:
        del args

    def _handle(self) -> None:
        state = self.server.state
        state.enter()
        try:
            request = state.record(self)
            if request.path == "/internal/operations":
                self._json(200, self._operations())
                return
            if request.path == f"/v1/characters/{state.character}":
                self._json(
                    200,
                    {
                        "characterUid": state.character,
                        "chapters": [{"chapterUid": state.chapter, "number": 1}],
                    },
                )
                return
            if request.path == (
                f"/v1/me/characters/{state.character}/chapters/{state.chapter}/session"
            ):
                if state.failure == "session-5xx" and not state.failed_once:
                    state.failed_once = True
                    self._json(503, {"private": "must never be printed"})
                    return
                time.sleep(0.02)
                key = request.headers["idempotency-key"]
                self._json(200, {"runId": f"run-{key}"})
                return
            if request.path.endswith("/messages"):
                run_id = request.path.split("/")[3]
                with state.lock:
                    state.message_posts[run_id] = state.message_posts.get(run_id, 0) + 1
                self._json(
                    202,
                    {
                        "runId": run_id,
                        "generationJobId": f"job-{run_id}",
                        "status": "GENERATING",
                    },
                )
                return
            if request.path.endswith("/events"):
                with state.lock:
                    advance = (
                        state.terminal_clock_advance if not state.terminal_clock_advanced else None
                    )
                    state.terminal_clock_advanced = True
                if advance is not None:
                    advance(state.terminal_advance_seconds)
                if state.failure == "terminal-failed" and not state.failed_once:
                    state.failed_once = True
                    self._sse("failed")
                    return
                time.sleep(0.02)
                self._sse("output_ready")
                return
            if request.path.startswith("/v1/runs/"):
                run_id = request.path.split("/")[3]
                used = (
                    2 if state.duplicate_resends and state.message_posts.get(run_id, 0) > 1 else 1
                )
                payload: dict[str, object] = {
                    "runId": run_id,
                    "turn": {"used": used},
                    "messages": [
                        {"role": "user", "text": MESSAGE},
                        {"role": "character", "text": "private generated response"},
                    ],
                }
                if not state.omit_debug:
                    payload["debug"] = {"assessedThroughTurn": 1}
                self._json(200, payload)
                return
            self._json(404, {"private": "unknown route body"})
        finally:
            state.leave()

    def _operations(self) -> dict[str, object]:
        with self.server.state.lock:
            self.server.state.operations_calls += 1
            after_baseline = self.server.state.operations_calls > 1
        generation_pending = int(
            after_baseline and self.server.state.operations_pending == "generation"
        )
        assessment_pending = int(
            after_baseline and self.server.state.operations_pending == "assessment"
        )
        return {
            "schemaVersion": "rqc-operations-v1",
            "observedAt": "2026-08-24T00:00:00+00:00",
            "migrationHead": "0013_binary_chapter_outcome",
            "contentReleaseId": "release-test",
            "generation": {
                "pending": generation_pending,
                "failed": 0,
                "oldestPendingSeconds": 1.0 if generation_pending else None,
            },
            "assessment": {
                "pending": assessment_pending,
                "failed": 0,
                "oldestPendingSeconds": 1.0 if assessment_pending else None,
            },
        }

    def _json(self, status: int, payload: Mapping[str, object]) -> None:
        raw = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _sse(self, event: str) -> None:
        raw = (
            f"id: 1\nevent: {event}\n"
            'data: {"text":"private generated response","secret":"hidden"}\n\n'
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


@contextmanager
def _server(
    *,
    failure: str | None = None,
    operations_pending: str | None = None,
    character: UUID = CHARACTER,
    chapter: UUID = CHAPTER,
    omit_debug: bool = False,
    duplicate_resends: bool = False,
    terminal_clock_advance: Callable[[float], None] | None = None,
    terminal_advance_seconds: float = 0.0,
) -> Iterator[tuple[str, _StubState]]:
    state = _StubState(
        failure=failure,
        operations_pending=operations_pending,
        character=str(character),
        chapter=str(chapter),
        omit_debug=omit_debug,
        duplicate_resends=duplicate_resends,
        terminal_clock_advance=terminal_clock_advance,
        terminal_advance_seconds=terminal_advance_seconds,
    )
    server = _StubServer(("127.0.0.1", 0), _StubHandler)
    server.state = state
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        host, port = server.server_address
        yield f"http://{host}:{port}", state
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def _provider_env(base_url: str) -> dict[str, str]:
    return {
        "RQC_DEPLOY_ENV": "canary",
        "RQC_CANARY_BASE_URL": base_url,
        "RQC_INTERNAL_AUTH_TOKEN": INTERNAL_TOKEN,
        "RQC_DATABASE_URL": "postgresql+psycopg://not-opened-by-test/private",
        "RQC_ASSESSMENT_MODE": "enqueue",
        "RQC_TEXT_ONLY_BETA": "true",
    }


def _load_env(base_url: str) -> dict[str, str]:
    return {
        "RQC_DEPLOY_ENV": "canary",
        "RQC_CANARY_BASE_URL": base_url,
        "RQC_INTERNAL_AUTH_TOKEN": INTERNAL_TOKEN,
    }


def _drain_result(calls: int = 2, *, output_blocked: bool = False):
    result_type = getattr(canary_module, "_WorkerDrainResult", None)
    return calls if result_type is None else result_type(calls, output_blocked)


def test_provider_canary_refuses_without_both_opt_ins_before_http() -> None:
    with _server() as (base_url, state):
        assert chat_provider_canary.main([], environ=_provider_env(base_url)) == (
            chat_provider_canary.EXIT_REFUSED
        )
        assert (
            chat_provider_canary.main(
                ["--confirm-live-provider"],
                environ={**_provider_env(base_url), "RQC_DEPLOY_ENV": "production"},
            )
            == chat_provider_canary.EXIT_REFUSED
        )

    assert state.requests == []


class _CountingClient:
    def __init__(self) -> None:
        self.calls = 0
        self.text_stream_requests: list[tuple[object, object | None]] = []
        self._config = SimpleNamespace(timeout_seconds=60.0, max_retries=0)

    def complete_structured(self, _request: object) -> StructuredAuthorCompletion:
        self.calls += 1
        return StructuredAuthorCompletion(payload={}, provider="stub", model="stub")

    def complete_structured_stream(
        self, _request: object, _on_text_delta: object
    ) -> StructuredAuthorCompletion:
        self.calls += 1
        return StructuredAuthorCompletion(payload={}, provider="stub", model="stub")

    def complete_text_stream(
        self, request: object, on_text_delta: object | None = None
    ) -> TextAuthorCompletion:
        self.calls += 1
        self.text_stream_requests.append((request, on_text_delta))
        if on_text_delta is not None:
            on_text_delta("delta")  # type: ignore[operator]
        return TextAuthorCompletion(text="plain text", provider="stub", model="stub")


class _CountingFactory:
    def __init__(self, client: _CountingClient) -> None:
        self.client = client

    def clients_for(self, _bundle: object) -> RoleClients:
        return RoleClients(
            dialogue=self.client,
            assessor=self.client,
            final=self.client,
        )


def test_provider_call_budget_is_atomic_across_roles_and_factory_results() -> None:
    delegate_client = _CountingClient()
    factory = BudgetedRoleClientFactory(_CountingFactory(delegate_client), max_calls=4)
    first = factory.clients_for(None)
    second = factory.clients_for(None)

    first.dialogue.complete_structured(object())  # type: ignore[arg-type]
    first.assessor.complete_structured(object())  # type: ignore[arg-type]
    first.dialogue.complete_structured_stream(object(), lambda _delta: None)  # type: ignore[attr-defined,arg-type]
    second.final.complete_structured(object())  # type: ignore[arg-type]
    with pytest.raises(CallBudgetExceeded):
        second.assessor.complete_structured(object())  # type: ignore[arg-type]

    assert factory.call_count == 4
    assert delegate_client.calls == 4


def test_plain_text_stream_delegates_and_counts_shared_call() -> None:
    delegate_client = _CountingClient()
    factory = BudgetedRoleClientFactory(_CountingFactory(delegate_client), max_calls=1)
    request = object()
    deltas: list[str] = []
    callback = deltas.append

    completion = factory.clients_for(None).dialogue.complete_text_stream(  # type: ignore[attr-defined]
        request, callback
    )

    assert completion.text == "plain text"
    assert deltas == ["delta"]
    assert delegate_client.text_stream_requests == [(request, callback)]
    assert factory.call_count == 1
    assert delegate_client.calls == 1


def test_plain_text_stream_surfaces_missing_delegate_method() -> None:
    delegate_client = SimpleNamespace()
    factory = BudgetedRoleClientFactory(_CountingFactory(delegate_client), max_calls=1)

    with pytest.raises(AttributeError, match="delegate.*complete_text_stream"):
        factory.clients_for(None).dialogue.complete_text_stream(object())  # type: ignore[attr-defined]

    assert factory.call_count == 1


def test_provider_canary_runs_one_turn_without_tts_and_uses_bounded_snapshot() -> None:
    with _server() as (base_url, state):
        result = run_provider_canary(
            base_url=base_url,
            internal_token=INTERNAL_TOKEN,
            character_uid=CHARACTER,
            chapter_uid=CHAPTER,
            message=MESSAGE,
            environ=_provider_env(base_url),
            worker_drain=lambda _environ, max_calls, **_kwargs: _drain_result(min(2, max_calls)),
        )

    assert result.runs == 1
    assert result.turns == 1
    assert result.accepted_messages == 1
    assert result.output_ready == 1
    assert result.provider_calls == 2
    assert result.requests <= PROVIDER_BUDGET.max_requests
    message_requests = [item for item in state.requests if item.path.endswith("/messages")]
    assert len(message_requests) == 1
    assert message_requests[0].body == {
        "userMessage": MESSAGE,
        "clientMessageId": "provider-canary-message-1",
    }
    operations = [item for item in state.requests if item.path == "/internal/operations"]
    assert len(operations) >= 2
    assert all(item.headers["x-rqc-internal-token"] == INTERNAL_TOKEN for item in operations)


@pytest.mark.parametrize(
    "session_path",
    [
        "/v1/me/characters//chapters//session",
        f"/v1/me/characters/{CHAPTER}/chapters/{CHARACTER}/session",
        (
            "/v1/me/characters/31111111-1111-4111-8111-111111111111/chapters/"
            "41111111-1111-4111-8111-111111111111/session"
        ),
    ],
    ids=["omitted-uids", "swapped-uids", "wrong-uids"],
)
def test_provider_canary_fixture_rejects_inexact_selected_session_path(
    monkeypatch: pytest.MonkeyPatch,
    session_path: str,
) -> None:
    original_json = canary_module._BoundedHttpClient.json

    def mutate_session_path(self, method, path, **kwargs):
        if method == "POST" and path.endswith("/session"):
            path = session_path
        return original_json(self, method, path, **kwargs)

    monkeypatch.setattr(canary_module._BoundedHttpClient, "json", mutate_session_path)

    with (
        _server() as (base_url, _state),
        pytest.raises(CanaryError, match="HTTP_ERROR"),
    ):
        run_provider_canary(
            base_url=base_url,
            internal_token=INTERNAL_TOKEN,
            character_uid=CHARACTER,
            chapter_uid=CHAPTER,
            message=MESSAGE,
            environ=_provider_env(base_url),
            worker_drain=lambda _environ, max_calls, **_kwargs: _drain_result(
                min(2, max_calls)
            ),
        )


def test_provider_canary_offline_path_constructs_both_real_workers(monkeypatch) -> None:
    from relationship_quest_chat.adapters.content import pg_source as pg_source_module
    from relationship_quest_chat.adapters.content.file_source import FileContentSource
    from relationship_quest_chat.adapters.llm import role_clients as role_clients_module
    from relationship_quest_chat.adapters.llm.stub import StubStructuredAuthorClient
    from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
    from relationship_quest_chat.adapters.storage.postgres import engine as engine_module
    from relationship_quest_chat.adapters.storage.postgres import repository as repository_module
    from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
    from relationship_quest_chat.assessment_worker.loop import AssessmentWorker
    from relationship_quest_chat.chat_generation_worker.loop import GenerationWorker
    from relationship_quest_chat.domain.relationship.models import RelationshipState
    from tests.test_split_run_repository_contract import _new_run

    constructed: list[type[object]] = []
    generation_options: list[dict[str, object]] = []
    original_generation_init = GenerationWorker.__init__
    original_assessment_init = AssessmentWorker.__init__

    def generation_init(self, *args, **kwargs):
        constructed.append(GenerationWorker)
        generation_options.append(kwargs)
        original_generation_init(self, *args, **kwargs)

    def assessment_init(self, *args, **kwargs):
        constructed.append(AssessmentWorker)
        original_assessment_init(self, *args, **kwargs)

    monkeypatch.setattr(GenerationWorker, "__init__", generation_init)
    monkeypatch.setattr(AssessmentWorker, "__init__", assessment_init)

    source = FileContentSource(Path(__file__).resolve().parents[1] / "data")
    repository = InMemoryChapterRunRepository(content_source=source)
    quest = quest_spec(CHARACTER)
    chapter = chapter_content(CHARACTER, CHAPTER)
    snapshot = ChapterRuntime().start(
        "run_1",
        contract=chapter.contract,
        initial_state=RelationshipState(stage=chapter.contract.entry_stage),
        assets=chapter.assets,
    )
    repository.create_run(
        _new_run(
            "run_1",
            user_id="user_run_1",
            character_uid=CHARACTER,
            chapter_uid=CHAPTER,
            meeting_context="ARRANGED_INTRODUCTION",
            content_revisions={
                "quest": quest.quest_revision,
                "persona": quest.persona_revision,
                "relationship_profile": chapter.binding.profile_revision,
                **chapter.content_revisions,
            },
        ),
        initial_snapshot=snapshot,
    )
    repository.enqueue_generation("run_1", "message-run-1", "안녕", tts_client_id=None)
    disposed: list[bool] = []
    engine = SimpleNamespace(dispose=lambda: disposed.append(True))
    client = StubStructuredAuthorClient(
        [
            {"schemaVersion": "character-dialogue-v1", "dialogue": "반가워요."},
            {
                "schemaVersion": "turn-assessment-v1",
                "impacts": [],
                "flagCandidates": [],
                "blockerCandidates": [],
                "topicEventCandidates": [],
                "meaningful": False,
            },
        ],
        streamed=True,
    )
    client._config = SimpleNamespace(timeout_seconds=1.0, max_retries=0)
    factory = _CountingFactory(client)

    monkeypatch.setattr(engine_module, "build_postgres_engine", lambda *_args, **_kwargs: engine)
    monkeypatch.setattr(pg_source_module, "PostgresContentSource", lambda _engine: source)
    monkeypatch.setattr(
        repository_module,
        "PostgresChapterRunRepository",
        lambda _engine, *, content_source: repository,
    )
    monkeypatch.setattr(role_clients_module, "EnvRoleClientFactory", lambda _source: factory)

    result = canary_module._drain_provider_workers(
        {
            "RQC_ENV": "development",
            "RQC_DATABASE_URL": "postgresql+psycopg://offline/not-opened",
            "RQC_ASSESSMENT_MODE": "enqueue",
            "RQC_TEXT_ONLY_BETA": "true",
            "RQC_GENERATED_SESSION_OPENING_ENABLED": "true",
            "GEMINI_API_KEY": "offline-test-key",
        },
        4,
        deadline=10.0,
        clock=lambda: 0.0,
        user_id="user_run_1",
        character_uid=CHARACTER,
    )

    assert constructed == [GenerationWorker, AssessmentWorker]
    assert generation_options[0]["generated_session_opening_enabled"] is True
    assert result.provider_calls == 2
    assert result.output_blocked is False
    assert repository.load_run("run_1").snapshot.assessed_through_turn == 1
    assert disposed == [True]


def test_provider_canary_enforces_request_ceiling_before_next_request() -> None:
    budget = CanaryBudget(max_requests=1, max_provider_calls=4, max_seconds=180, concurrency=1)
    with (
        _server() as (base_url, state),
        pytest.raises(CanaryError, match="REQUEST_BUDGET_EXCEEDED"),
    ):
        run_provider_canary(
            base_url=base_url,
            internal_token=INTERNAL_TOKEN,
            character_uid=CHARACTER,
            chapter_uid=CHAPTER,
            message=MESSAGE,
            environ=_provider_env(base_url),
            budget=budget,
            worker_drain=lambda _environ, _max_calls, **_kwargs: _drain_result(),
        )

    assert len(state.requests) == 1


class _ManualClock:
    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def test_provider_call_does_not_start_when_client_timeout_exceeds_remaining_wall_time() -> None:
    clock = _ManualClock()
    clock.now = 121.0
    delegate_client = _CountingClient()
    factory = BudgetedRoleClientFactory(
        _CountingFactory(delegate_client),
        max_calls=4,
        deadline=180.0,
        clock=clock.monotonic,
    )

    with pytest.raises(CanaryError, match="WALL_TIME_BUDGET_EXCEEDED"):
        factory.clients_for(None).dialogue.complete_structured(object())  # type: ignore[arg-type]

    assert factory.call_count == 0
    assert delegate_client.calls == 0


def test_provider_call_uses_real_adapter_timeout_configuration() -> None:
    clock = _ManualClock()
    clock.now = 119.0
    delegate_client = _CountingClient()
    factory = BudgetedRoleClientFactory(
        _CountingFactory(delegate_client),
        max_calls=4,
        deadline=180.0,
        clock=clock.monotonic,
    )

    factory.clients_for(None).dialogue.complete_structured(object())  # type: ignore[arg-type]

    assert factory.call_count == 1
    assert delegate_client.calls == 1


def test_provider_call_refuses_client_with_hidden_retries() -> None:
    delegate_client = _CountingClient()
    delegate_client._config.max_retries = 1
    factory = BudgetedRoleClientFactory(
        _CountingFactory(delegate_client),
        max_calls=4,
        deadline=180.0,
        clock=_ManualClock().monotonic,
    )

    with pytest.raises(CanaryError, match="PROVIDER_RETRIES_MUST_BE_DISABLED"):
        factory.clients_for(None).dialogue.complete_structured(object())  # type: ignore[arg-type]

    assert factory.call_count == 0
    assert delegate_client.calls == 0


def test_provider_worker_drain_receives_and_cannot_outlive_absolute_deadline() -> None:
    clock = _ManualClock()
    seen: dict[str, object] = {}

    def drain(_environ, _max_calls, **kwargs):
        seen.update(kwargs)
        clock.now = 181.0
        return _drain_result()

    with (
        _server() as (base_url, _state),
        pytest.raises(CanaryError, match="WALL_TIME_BUDGET_EXCEEDED"),
    ):
        run_provider_canary(
            base_url=base_url,
            internal_token=INTERNAL_TOKEN,
            character_uid=CHARACTER,
            chapter_uid=CHAPTER,
            message=MESSAGE,
            environ=_provider_env(base_url),
            worker_drain=drain,
            clock=clock.monotonic,
            sleep=clock.sleep,
        )

    assert seen["deadline"] == 180.0
    assert seen["clock"] == clock.monotonic


def test_provider_canary_enforces_180_second_wall_deadline() -> None:
    clock = _ManualClock()
    budget = CanaryBudget(max_requests=512, max_provider_calls=4, max_seconds=180, concurrency=1)
    with (
        _server(operations_pending="assessment") as (base_url, _state),
        pytest.raises(CanaryError, match="WALL_TIME_BUDGET_EXCEEDED"),
    ):
        run_provider_canary(
            base_url=base_url,
            internal_token=INTERNAL_TOKEN,
            character_uid=CHARACTER,
            chapter_uid=CHAPTER,
            message=MESSAGE,
            environ=_provider_env(base_url),
            budget=budget,
            worker_drain=lambda _environ, _max_calls, **_kwargs: _drain_result(),
            clock=clock.monotonic,
            sleep=clock.sleep,
        )

    assert clock.now == 180


def test_provider_worker_logs_are_suppressed_and_logger_state_is_restored(
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    generation_logger = logging.getLogger("relationship_quest_chat.chat_generation_worker")
    assessment_logger = logging.getLogger("relationship_quest_chat.assessment_worker")
    prior = (
        generation_logger.level,
        generation_logger.disabled,
        assessment_logger.level,
        assessment_logger.disabled,
    )
    caplog.set_level(logging.ERROR)

    def leaking_drain(_environ, _max_calls, **_kwargs):
        generation_logger.error("run_private_123 raw-provider-exception")
        assessment_logger.error("job_private_456 raw-assessment-exception")
        return _drain_result()

    with _server() as (base_url, _state):
        run_provider_canary(
            base_url=base_url,
            internal_token=INTERNAL_TOKEN,
            character_uid=CHARACTER,
            chapter_uid=CHAPTER,
            message=MESSAGE,
            environ=_provider_env(base_url),
            worker_drain=leaking_drain,
        )

    generation_logger.error("restored-worker-logger")
    captured = capsys.readouterr()
    combined = caplog.text + captured.out + captured.err
    assert "run_private_123" not in combined
    assert "job_private_456" not in combined
    assert "raw-provider-exception" not in combined
    assert "raw-assessment-exception" not in combined
    assert "restored-worker-logger" in combined
    assert (
        generation_logger.level,
        generation_logger.disabled,
        assessment_logger.level,
        assessment_logger.disabled,
    ) == prior


def test_provider_threads_selected_character_into_worker_durability_checks() -> None:
    selected_character = UUID("31111111-1111-4111-8111-111111111111")
    selected_chapter = UUID("41111111-1111-4111-8111-111111111111")
    seen: dict[str, object] = {}

    def drain(_environ, _max_calls, **kwargs):
        seen.update(kwargs)
        return _drain_result()

    with _server(character=selected_character, chapter=selected_chapter) as (base_url, _state):
        run_provider_canary(
            base_url=base_url,
            internal_token=INTERNAL_TOKEN,
            character_uid=selected_character,
            chapter_uid=selected_chapter,
            message=MESSAGE,
            environ=_provider_env(base_url),
            worker_drain=drain,
        )

    assert seen["character_uid"] == selected_character
    assert seen["user_id"] == "provider-canary-user-1"


def test_provider_fails_when_original_generated_output_was_safety_blocked() -> None:
    with (
        _server() as (base_url, _state),
        pytest.raises(CanaryError, match="SAFETY_OUTCOME_INVALID"),
    ):
        run_provider_canary(
            base_url=base_url,
            internal_token=INTERNAL_TOKEN,
            character_uid=CHARACTER,
            chapter_uid=CHAPTER,
            message=MESSAGE,
            environ=_provider_env(base_url),
            worker_drain=lambda _environ, _max_calls, **_kwargs: _drain_result(output_blocked=True),
        )


def test_recording_safety_policy_retains_original_output_block() -> None:
    from relationship_quest_chat.application.safety import (
        POLICY_REVISION,
        SafetyAction,
        SafetyDecision,
    )

    class Decisions:
        def __init__(self) -> None:
            self.outputs = [SafetyAction.BLOCK, SafetyAction.ALLOW]

        def evaluate_input(self, _text: str) -> SafetyDecision:
            return SafetyDecision(SafetyAction.ALLOW, None, POLICY_REVISION)

        def evaluate_output(self, _text: str) -> SafetyDecision:
            action = self.outputs.pop(0)
            return SafetyDecision(
                action,
                "blocked" if action is SafetyAction.BLOCK else None,
                POLICY_REVISION,
            )

    policy = canary_module._RecordingSafetyPolicy(Decisions())

    assert policy.evaluate_output("first").action is SafetyAction.BLOCK
    assert policy.evaluate_output("fallback").action is SafetyAction.ALLOW
    assert policy.output_blocked is True


def _provider_result() -> CanaryResult:
    return CanaryResult(
        mode="provider",
        runs=1,
        turns=1,
        accepted_messages=1,
        output_ready=1,
        requests=7,
        provider_calls=2,
        max_concurrency=1,
        elapsed_seconds=1.25,
        generation_drain_seconds=0.5,
        assessment_drain_seconds=0.25,
    )


def test_provider_parent_passes_request_over_stdin_and_validates_success(
    monkeypatch, capsys
) -> None:
    seen: dict[str, object] = {}

    def supervise(**kwargs):
        seen.update(kwargs)
        return chat_provider_canary._ChildProcessResult(
            returncode=0,
            stdout=json.dumps(_provider_result().as_dict()).encode(),
            timed_out=False,
        )

    monkeypatch.setattr(chat_provider_canary, "_supervise_child", supervise)

    status = chat_provider_canary.main(
        [
            "--confirm-live-provider",
            "--character",
            str(CHARACTER),
            "--chapter",
            str(CHAPTER),
            "--message",
            MESSAGE,
        ],
        environ=_provider_env("http://127.0.0.1:1"),
    )
    output = capsys.readouterr()

    command = tuple(seen["command"])
    assert command == (sys.executable, str(Path(chat_provider_canary.__file__).resolve()))
    assert all(
        value not in " ".join(command)
        for value in (MESSAGE, INTERNAL_TOKEN, "postgresql", str(CHARACTER))
    )
    request = json.loads(seen["request"])
    assert request == {
        "confirmLiveProvider": True,
        "character": str(CHARACTER),
        "chapter": str(CHAPTER),
        "message": MESSAGE,
    }
    assert status == 0
    assert json.loads(output.out)["providerCalls"] == 2
    assert output.err == ""
    forbidden = (
        MESSAGE,
        "private generated response",
        "internal-test-token",
        "postgresql",
        "run-",
        "text",
    )
    assert all(value not in output.out + output.err for value in forbidden)


def test_provider_parent_validates_bounded_child_error(monkeypatch, capsys) -> None:
    child_error = {
        "schemaVersion": "rqc-canary-result-v1",
        "status": "failed",
        "errorCode": "DURABLE_RUN_INVALID",
    }
    monkeypatch.setattr(
        chat_provider_canary,
        "_supervise_child",
        lambda **_kwargs: chat_provider_canary._ChildProcessResult(
            returncode=1,
            stdout=json.dumps(child_error).encode(),
            timed_out=False,
        ),
    )

    status = chat_provider_canary.main(
        ["--confirm-live-provider"],
        environ=_provider_env("http://127.0.0.1:1"),
    )
    output = capsys.readouterr()

    assert status == chat_provider_canary.EXIT_FAILED
    assert output.out == ""
    assert json.loads(output.err) == child_error


def test_provider_parent_discards_unvalidated_child_output(monkeypatch, capsys) -> None:
    monkeypatch.setattr(
        chat_provider_canary,
        "_supervise_child",
        lambda **_kwargs: chat_provider_canary._ChildProcessResult(
            returncode=1,
            stdout=b'raw-run-id raw-provider-body {"status":"failed"}',
            timed_out=False,
        ),
    )

    status = chat_provider_canary.main(
        ["--confirm-live-provider"],
        environ=_provider_env("http://127.0.0.1:1"),
    )
    output = capsys.readouterr()

    assert status == chat_provider_canary.EXIT_FAILED
    assert output.out == ""
    assert json.loads(output.err)["errorCode"] == "CANARY_CHILD_RESULT_INVALID"
    assert "raw-run-id" not in output.err
    assert "raw-provider-body" not in output.err


def test_provider_parent_rejects_unrecognized_bounded_error_code(monkeypatch, capsys) -> None:
    monkeypatch.setattr(
        chat_provider_canary,
        "_supervise_child",
        lambda **_kwargs: chat_provider_canary._ChildProcessResult(
            returncode=1,
            stdout=json.dumps(
                {
                    "schemaVersion": "rqc-canary-result-v1",
                    "status": "failed",
                    "errorCode": "PRIVATE_TOKEN_SECRET",
                }
            ).encode(),
            timed_out=False,
        ),
    )

    status = chat_provider_canary.main(
        ["--confirm-live-provider"],
        environ=_provider_env("http://127.0.0.1:1"),
    )
    output = capsys.readouterr()

    assert status == chat_provider_canary.EXIT_FAILED
    assert json.loads(output.err)["errorCode"] == "CANARY_CHILD_RESULT_INVALID"
    assert "PRIVATE_TOKEN_SECRET" not in output.err


@pytest.mark.parametrize("error_code", [[], {}], ids=("list", "dict"))
def test_provider_parent_rejects_non_string_child_error_code(
    monkeypatch,
    capsys,
    error_code: object,
) -> None:
    monkeypatch.setattr(
        chat_provider_canary,
        "_supervise_child",
        lambda **_kwargs: chat_provider_canary._ChildProcessResult(
            returncode=1,
            stdout=json.dumps(
                {
                    "schemaVersion": "rqc-canary-result-v1",
                    "status": "failed",
                    "errorCode": error_code,
                }
            ).encode(),
            timed_out=False,
        ),
    )

    status = chat_provider_canary.main(
        ["--confirm-live-provider"],
        environ=_provider_env("http://127.0.0.1:1"),
    )
    output = capsys.readouterr()

    assert status == chat_provider_canary.EXIT_FAILED
    assert output.out == ""
    assert json.loads(output.err) == {
        "schemaVersion": "rqc-canary-result-v1",
        "status": "failed",
        "errorCode": "CANARY_CHILD_RESULT_INVALID",
    }
    assert "Traceback" not in output.err


def test_provider_supervisor_counts_process_startup_inside_absolute_wall(
    monkeypatch,
) -> None:
    seen: dict[str, float] = {}

    class Process:
        returncode = 0

        def communicate(self, *, input=None, timeout=None):
            del input
            seen["timeout"] = timeout
            return b"", b""

    def popen(*_args, **_kwargs):
        time.sleep(0.02)
        return Process()

    monkeypatch.setattr(chat_provider_canary.subprocess, "Popen", popen)

    chat_provider_canary._supervise_child(
        command=(sys.executable, "child.py"),
        request="{}",
        environ={},
        timeout_seconds=180.0,
        terminate_grace_seconds=1.0,
    )

    assert 179.0 < seen["timeout"] < 180.0


def test_provider_parent_terminates_kills_and_reaps_hung_child_without_leaks(
    monkeypatch,
    capsys,
    tmp_path: Path,
) -> None:
    pid_path = tmp_path / "pid"
    term_path = tmp_path / "term"
    child = "\n".join(
        (
            "import signal, sys, time",
            "from pathlib import Path",
            "pid_path, term_path = map(Path, sys.argv[1:])",
            "def on_term(_signum, _frame): term_path.write_text('terminated')",
            "signal.signal(signal.SIGTERM, on_term)",
            "pid_path.write_text(str(__import__('os').getpid()))",
            "print('raw-run-id raw-provider-body', flush=True)",
            "print('raw-exception private-token', file=sys.stderr, flush=True)",
            "while True: time.sleep(0.01)",
        )
    )
    monkeypatch.setattr(
        chat_provider_canary,
        "_child_command",
        lambda: (sys.executable, "-c", child, str(pid_path), str(term_path)),
    )
    monkeypatch.setattr(chat_provider_canary, "HARD_WALL_SECONDS", 0.3)
    monkeypatch.setattr(chat_provider_canary, "TERMINATE_GRACE_SECONDS", 0.3)

    status = chat_provider_canary.main(
        ["--confirm-live-provider"],
        environ=_provider_env("http://127.0.0.1:1"),
    )
    output = capsys.readouterr()

    assert status == chat_provider_canary.EXIT_FAILED
    assert output.out == ""
    assert json.loads(output.err)["errorCode"] == "WALL_TIME_BUDGET_EXCEEDED"
    assert all(
        value not in output.err
        for value in ("raw-run-id", "raw-provider-body", "raw-exception", "private-token")
    )
    assert term_path.read_text() == "terminated"
    pid = int(pid_path.read_text())
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)
    with pytest.raises(ChildProcessError):
        os.waitpid(pid, os.WNOHANG)


def test_provider_child_marker_executes_once_without_recursive_spawn(monkeypatch, capsys) -> None:
    request = {
        "confirmLiveProvider": True,
        "character": str(CHARACTER),
        "chapter": str(CHAPTER),
        "message": MESSAGE,
    }
    monkeypatch.setattr(sys, "stdin", StringIO(json.dumps(request)))
    monkeypatch.setattr(
        chat_provider_canary,
        "_supervise_child",
        lambda **_kwargs: pytest.fail("child recursively spawned another process"),
    )
    monkeypatch.setattr(
        chat_provider_canary,
        "run_provider_canary",
        lambda **_kwargs: _provider_result(),
    )

    status = chat_provider_canary.main(
        [],
        environ={
            **_provider_env("http://127.0.0.1:1"),
            chat_provider_canary._CHILD_MARKER: "1",
        },
    )
    output = capsys.readouterr()

    assert status == 0
    assert json.loads(output.out)["providerCalls"] == 2
    assert output.err == ""


def test_load_smoke_is_fixed_at_twenty_turns_and_concurrency_four() -> None:
    with _server() as (base_url, state):
        result = run_load_smoke(base_url=base_url, internal_token=INTERNAL_TOKEN)

    assert LOAD_BUDGET.concurrency == 4
    assert result.runs == 20
    assert result.turns == 20
    assert result.accepted_messages == 20
    assert result.output_ready == 20
    assert result.provider_calls == 0
    assert result.max_concurrency <= 4
    assert state.max_active <= 4

    sessions = [item for item in state.requests if "/session" in item.path]
    messages = [item for item in state.requests if item.path.endswith("/messages")]
    session_keys = [item.headers["idempotency-key"] for item in sessions]
    message_ids = [str(item.body["clientMessageId"]) for item in messages]
    assert len(session_keys) == len(set(session_keys)) == 20
    assert len(messages) == 25
    assert len(set(message_ids)) == 20
    assert all("ttsClientId" not in item.body for item in messages)
    last_snapshot = max(
        index for index, item in enumerate(state.requests) if item.path == "/internal/operations"
    )
    durable_run_reads = [
        index
        for index, item in enumerate(state.requests)
        if item.method == "GET"
        and item.path.startswith("/v1/runs/")
        and not item.path.endswith("/events")
    ]
    assert len(durable_run_reads) == 20
    assert min(durable_run_reads) > last_snapshot


def test_load_smoke_fails_closed_when_post_drain_assessment_proof_is_missing() -> None:
    with (
        _server(omit_debug=True) as (base_url, _state),
        pytest.raises(CanaryError, match="ASSESSMENT_PROJECTION_INVALID"),
    ):
        run_load_smoke(base_url=base_url, internal_token=INTERNAL_TOKEN)


def test_load_smoke_rechecks_one_durable_turn_after_idempotent_resends() -> None:
    with (
        _server(duplicate_resends=True) as (base_url, _state),
        pytest.raises(CanaryError, match="DURABLE_TURN_INVALID"),
    ):
        run_load_smoke(base_url=base_url, internal_token=INTERNAL_TOKEN)


def test_repeated_load_smokes_use_fresh_unreported_identities_with_twenty_five_posts() -> None:
    with _server() as (base_url, state):
        first = run_load_smoke(base_url=base_url, internal_token=INTERNAL_TOKEN)
        midpoint = len(state.requests)
        second = run_load_smoke(base_url=base_url, internal_token=INTERNAL_TOKEN)

    request_groups = (state.requests[:midpoint], state.requests[midpoint:])
    identities: list[tuple[set[str], set[str], set[str]]] = []
    for result, requests in zip((first, second), request_groups, strict=True):
        sessions = [item for item in requests if "/session" in item.path]
        messages = [item for item in requests if item.path.endswith("/messages")]
        session_keys = {item.headers["idempotency-key"] for item in sessions}
        message_ids = {str(item.body["clientMessageId"]) for item in messages}
        user_ids = {item.headers["x-user-id"] for item in sessions}
        assert (result.runs, result.turns, result.accepted_messages) == (20, 20, 20)
        assert len(sessions) == len(session_keys) == len(user_ids) == 20
        assert len(messages) == 25
        assert len(message_ids) == 20
        serialized = json.dumps(result.as_dict(), sort_keys=True)
        assert all(value not in serialized for value in session_keys | message_ids | user_ids)
        identities.append((session_keys, message_ids, user_ids))

    for first_values, second_values in zip(identities[0], identities[1], strict=True):
        assert first_values.isdisjoint(second_values)


@pytest.mark.parametrize("failure", ["session-5xx", "terminal-failed"])
def test_load_smoke_stops_after_the_first_failed_batch(failure: str) -> None:
    with _server(failure=failure) as (base_url, state), pytest.raises(CanaryError):
        run_load_smoke(base_url=base_url, internal_token=INTERNAL_TOKEN)

    sessions = [item for item in state.requests if "/session" in item.path]
    assert len(sessions) <= 4


def test_load_smoke_enforces_120_second_generation_drain_budget() -> None:
    clock = _ManualClock()
    with (
        _server(operations_pending="generation") as (base_url, _state),
        pytest.raises(CanaryError, match="GENERATION_DRAIN_TIMEOUT"),
    ):
        run_load_smoke(
            base_url=base_url,
            internal_token=INTERNAL_TOKEN,
            clock=clock.monotonic,
            sleep=clock.sleep,
        )

    assert clock.now == 120


def test_load_smoke_generation_deadline_includes_terminal_sse_consumption() -> None:
    clock = _ManualClock()
    with (
        _server(
            terminal_clock_advance=clock.sleep,
            terminal_advance_seconds=121,
        ) as (base_url, _state),
        pytest.raises(CanaryError, match="GENERATION_DRAIN_TIMEOUT"),
    ):
        run_load_smoke(
            base_url=base_url,
            internal_token=INTERNAL_TOKEN,
            clock=clock.monotonic,
            sleep=clock.sleep,
        )

    assert clock.now == 121


def test_load_smoke_generation_drain_seconds_uses_the_generation_boundary() -> None:
    clock = _ManualClock()
    with _server(
        terminal_clock_advance=clock.sleep,
        terminal_advance_seconds=37,
    ) as (base_url, _state):
        result = run_load_smoke(
            base_url=base_url,
            internal_token=INTERNAL_TOKEN,
            clock=clock.monotonic,
            sleep=clock.sleep,
        )

    assert result.generation_drain_seconds == 37


def test_load_stop_check_and_request_admission_share_one_lock() -> None:
    stop = threading.Event()
    client = canary_module._BoundedHttpClient(
        "http://127.0.0.1:1",
        INTERNAL_TOKEN,
        LOAD_BUDGET,
        clock=lambda: 0.0,
        stop=stop,
    )

    class _StopOnLockEntry:
        def __enter__(self):
            stop.set()
            return self

        def __exit__(self, *_args: object) -> None:
            return None

    client._lock = _StopOnLockEntry()  # type: ignore[assignment]

    with pytest.raises(CanaryError, match="STOPPED_AFTER_FAILURE"):
        client._enter()

    assert client._requests == 0


def test_load_failure_stop_is_set_under_the_admission_lock() -> None:
    stop = threading.Event()
    client = canary_module._BoundedHttpClient(
        "http://127.0.0.1:1",
        INTERNAL_TOKEN,
        LOAD_BUDGET,
        clock=lambda: 0.0,
        stop=stop,
    )
    attempted = threading.Event()

    def fail() -> None:
        attempted.set()
        with pytest.raises(CanaryError, match="HTTP_5XX"):
            client._fail("HTTP_5XX")

    client._lock.acquire()
    thread = threading.Thread(target=fail)
    thread.start()
    try:
        assert attempted.wait(timeout=1.0)
        assert not stop.is_set()
    finally:
        client._lock.release()
        thread.join(timeout=1.0)

    assert not thread.is_alive()
    assert stop.is_set()


def test_transport_failure_decrement_and_stop_are_atomic_against_admission(
    monkeypatch,
) -> None:
    """Catch a second request entering after failed transport cleanup but before stop."""
    stop = threading.Event()
    client = canary_module._BoundedHttpClient(
        "http://127.0.0.1:1",
        INTERNAL_TOKEN,
        LOAD_BUDGET,
        clock=lambda: 0.0,
        stop=stop,
    )
    failure_cleanup_released = threading.Event()
    continue_failure = threading.Event()

    class _InterleavingLock:
        def __init__(self) -> None:
            self._inner = threading.RLock()
            self._state = threading.Lock()
            self._exits = 0

        def __enter__(self):
            self._inner.acquire()
            return self

        def __exit__(self, *_args: object) -> None:
            with self._state:
                self._exits += 1
                exit_number = self._exits
            self._inner.release()
            if exit_number == 2:
                failure_cleanup_released.set()
                assert continue_failure.wait(timeout=1.0)

    client._lock = _InterleavingLock()  # type: ignore[assignment]
    monkeypatch.setattr(
        canary_module,
        "urlopen",
        lambda *args, **kwargs: (_ for _ in ()).throw(OSError("transport-secret")),
    )
    first_error: list[str] = []

    def first_request() -> None:
        try:
            client._open(client._request("GET", "/live"))
        except CanaryError as exc:
            first_error.append(str(exc))

    thread = threading.Thread(target=first_request)
    thread.start()
    assert failure_cleanup_released.wait(timeout=1.0)
    second_error: str | None = None
    try:
        client._enter()
    except CanaryError as exc:
        second_error = str(exc)
    else:
        client._leave()
    finally:
        continue_failure.set()
        thread.join(timeout=1.0)

    assert not thread.is_alive()
    assert first_error == ["HTTP_UNREACHABLE"]
    assert second_error == "HTTP_UNREACHABLE"
    assert client._active == 0
    assert stop.is_set()


def test_http_error_failure_state_precedes_best_effort_close(
    monkeypatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Catch a fallible HTTPError.close bypassing fail-stop cleanup and classification."""
    stop = threading.Event()
    client = canary_module._BoundedHttpClient(
        "http://127.0.0.1:1",
        INTERNAL_TOKEN,
        LOAD_BUDGET,
        clock=lambda: 0.0,
        stop=stop,
    )
    close_secret = "PRIVATE-HTTP-ERROR-CLOSE-SECRET"
    observed_at_close: list[tuple[int, bool, str | None]] = []

    class _CloseRaisingHTTPError(canary_module.HTTPError):
        def close(self) -> None:
            observed_at_close.append((client._active, stop.is_set(), client._stop_code))
            raise RuntimeError(close_secret)

    failure = _CloseRaisingHTTPError(
        "http://127.0.0.1:1/live",
        503,
        "private-provider-body",
        None,
        None,
    )
    monkeypatch.setattr(
        canary_module,
        "urlopen",
        lambda *args, **kwargs: (_ for _ in ()).throw(failure),
    )

    with pytest.raises(CanaryError, match="^HTTP_5XX$"):
        client._open(client._request("GET", "/live"))

    assert observed_at_close == [(0, True, "HTTP_5XX")]
    assert client._active == 0
    assert client.request_count == 1
    assert stop.is_set()
    assert client._stop_code == "HTTP_5XX"
    with pytest.raises(CanaryError, match="^HTTP_5XX$"):
        client._enter()
    assert client.request_count == 1
    assert close_secret not in caplog.text


def test_load_smoke_enforces_300_second_assessment_drain_budget() -> None:
    clock = _ManualClock()
    with (
        _server(operations_pending="assessment") as (base_url, _state),
        pytest.raises(CanaryError, match="ASSESSMENT_DRAIN_TIMEOUT"),
    ):
        run_load_smoke(
            base_url=base_url,
            internal_token=INTERNAL_TOKEN,
            clock=clock.monotonic,
            sleep=clock.sleep,
        )

    assert clock.now == 300


def test_load_main_refuses_non_canary_without_http() -> None:
    with _server() as (base_url, state):
        status = chat_load_smoke.main(
            [],
            environ={**_load_env(base_url), "RQC_DEPLOY_ENV": "production"},
        )

    assert status == chat_load_smoke.EXIT_REFUSED
    assert state.requests == []
