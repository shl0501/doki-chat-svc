from __future__ import annotations

import json
import threading
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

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
)
from scripts import chat_load_smoke, chat_provider_canary

CHARACTER = "wang-dagyeong"
CHAPTER = "WANG_FIRST_MEETING_NIGHT_STORE"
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
    requests: list[_RequestRecord] = field(default_factory=list)
    active: int = 0
    max_active: int = 0
    failed_once: bool = False
    operations_calls: int = 0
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
            if request.path == f"/v1/characters/{CHARACTER}":
                self._json(
                    200,
                    {
                        "characterId": CHARACTER,
                        "chapters": [{"chapterId": CHAPTER, "number": 1}],
                    },
                )
                return
            if request.path.startswith(f"/v1/me/characters/{CHARACTER}/chapters/"):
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
                if state.failure == "terminal-failed" and not state.failed_once:
                    state.failed_once = True
                    self._sse("failed")
                    return
                time.sleep(0.02)
                self._sse("output_ready")
                return
            if request.path.startswith("/v1/runs/"):
                run_id = request.path.split("/")[3]
                self._json(
                    200,
                    {
                        "runId": run_id,
                        "turn": {"used": 1},
                        "debug": {"assessedThroughTurn": 1},
                        "messages": [
                            {"role": "user", "text": MESSAGE},
                            {"role": "character", "text": "private generated response"},
                        ],
                    },
                )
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
    *, failure: str | None = None, operations_pending: str | None = None
) -> Iterator[tuple[str, _StubState]]:
    state = _StubState(failure=failure, operations_pending=operations_pending)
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


def test_provider_canary_refuses_without_both_opt_ins_before_http() -> None:
    with _server() as (base_url, state):
        assert chat_provider_canary.main([], environ=_provider_env(base_url)) == (
            chat_provider_canary.EXIT_REFUSED
        )
        assert chat_provider_canary.main(
            ["--confirm-live-provider"],
            environ={**_provider_env(base_url), "RQC_DEPLOY_ENV": "production"},
        ) == chat_provider_canary.EXIT_REFUSED

    assert state.requests == []


class _CountingClient:
    def __init__(self) -> None:
        self.calls = 0

    def complete_structured(self, _request: object) -> StructuredAuthorCompletion:
        self.calls += 1
        return StructuredAuthorCompletion(payload={}, provider="stub", model="stub")

    def complete_structured_stream(
        self, _request: object, _on_text_delta: object
    ) -> StructuredAuthorCompletion:
        self.calls += 1
        return StructuredAuthorCompletion(payload={}, provider="stub", model="stub")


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


def test_provider_canary_runs_one_turn_without_tts_and_uses_bounded_snapshot() -> None:
    with _server() as (base_url, state):
        result = run_provider_canary(
            base_url=base_url,
            internal_token=INTERNAL_TOKEN,
            character_id=CHARACTER,
            chapter_id=CHAPTER,
            message=MESSAGE,
            environ=_provider_env(base_url),
            worker_drain=lambda _environ, max_calls: min(2, max_calls),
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
    assert all(
        item.headers["x-rqc-internal-token"] == INTERNAL_TOKEN for item in operations
    )


def test_provider_canary_enforces_request_ceiling_before_next_request() -> None:
    budget = CanaryBudget(max_requests=1, max_provider_calls=4, max_seconds=180, concurrency=1)
    with _server() as (base_url, state), pytest.raises(
        CanaryError, match="REQUEST_BUDGET_EXCEEDED"
    ):
        run_provider_canary(
            base_url=base_url,
            internal_token=INTERNAL_TOKEN,
            character_id=CHARACTER,
            chapter_id=CHAPTER,
            message=MESSAGE,
            environ=_provider_env(base_url),
            budget=budget,
            worker_drain=lambda _environ, _max_calls: 2,
        )

    assert len(state.requests) == 1


class _ManualClock:
    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def test_provider_canary_enforces_180_second_wall_deadline() -> None:
    clock = _ManualClock()
    budget = CanaryBudget(max_requests=512, max_provider_calls=4, max_seconds=180, concurrency=1)
    with _server(operations_pending="assessment") as (base_url, _state), pytest.raises(
        CanaryError, match="WALL_TIME_BUDGET_EXCEEDED"
    ):
        run_provider_canary(
            base_url=base_url,
            internal_token=INTERNAL_TOKEN,
            character_id=CHARACTER,
            chapter_id=CHAPTER,
            message=MESSAGE,
            environ=_provider_env(base_url),
            budget=budget,
            worker_drain=lambda _environ, _max_calls: 2,
            clock=clock.monotonic,
            sleep=clock.sleep,
        )

    assert clock.now == 180


def test_provider_main_prints_only_redacted_result(monkeypatch, capsys) -> None:
    result = CanaryResult(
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
    monkeypatch.setattr(chat_provider_canary, "run_provider_canary", lambda **_kwargs: result)

    status = chat_provider_canary.main(
        ["--confirm-live-provider"],
        environ=_provider_env("http://127.0.0.1:1"),
    )
    output = capsys.readouterr()

    assert status == 0
    assert json.loads(output.out)["providerCalls"] == 2
    forbidden = (
        MESSAGE,
        "private generated response",
        "internal-test-token",
        "postgresql",
        "run-",
        "text",
    )
    assert all(value not in output.out + output.err for value in forbidden)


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


@pytest.mark.parametrize("failure", ["session-5xx", "terminal-failed"])
def test_load_smoke_stops_after_the_first_failed_batch(failure: str) -> None:
    with _server(failure=failure) as (base_url, state), pytest.raises(CanaryError):
        run_load_smoke(base_url=base_url, internal_token=INTERNAL_TOKEN)

    sessions = [item for item in state.requests if "/session" in item.path]
    assert len(sessions) <= 4


def test_load_smoke_enforces_120_second_generation_drain_budget() -> None:
    clock = _ManualClock()
    with _server(operations_pending="generation") as (base_url, _state), pytest.raises(
        CanaryError, match="GENERATION_DRAIN_TIMEOUT"
    ):
        run_load_smoke(
            base_url=base_url,
            internal_token=INTERNAL_TOKEN,
            clock=clock.monotonic,
            sleep=clock.sleep,
        )

    assert clock.now == 120


def test_load_smoke_enforces_300_second_assessment_drain_budget() -> None:
    clock = _ManualClock()
    with _server(operations_pending="assessment") as (base_url, _state), pytest.raises(
        CanaryError, match="ASSESSMENT_DRAIN_TIMEOUT"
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
