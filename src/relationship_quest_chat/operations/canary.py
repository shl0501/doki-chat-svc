"""Bounded stdlib HTTP canaries for limited-beta operations."""

from __future__ import annotations

import json
import logging
import secrets
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen
from uuid import UUID

from relationship_quest_chat.application.safety import (
    SafetyAction,
    SafetyDecision,
    SafetyPolicy,
)
from relationship_quest_chat.domain.content.aggregates import GenerationProfile
from relationship_quest_chat.domain.prompting.bundles import SplitPromptBundle
from relationship_quest_chat.ports.author import (
    RoleClientFactory,
    RoleClients,
    StructuredAuthorClient,
    StructuredAuthorCompletion,
    StructuredAuthorRequest,
    TextAuthorCompletion,
    TextAuthorRequest,
)

GENERATION_DRAIN_SECONDS = 120.0
ASSESSMENT_DRAIN_SECONDS = 300.0
POLL_SECONDS = 1.0
LOAD_CANARY_CHARACTER_UID = UUID("c6fca6ba-406f-4ec2-a3dd-9677f7215dfe")
LOAD_CANARY_CHAPTER_UID = UUID("74d2ca6b-83b0-4cc4-94c2-5d61e0962166")
MAX_JSON_BYTES = 256 * 1024
MAX_SSE_LINE_BYTES = 64 * 1024


class CanaryError(RuntimeError):
    """A bounded, non-secret canary failure code."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class CallBudgetExceeded(CanaryError):
    """The shared provider-call ceiling was reached before another call."""

    def __init__(self) -> None:
        super().__init__("PROVIDER_CALL_BUDGET_EXCEEDED")


@dataclass(frozen=True, slots=True)
class CanaryBudget:
    max_requests: int
    max_provider_calls: int
    max_seconds: float
    concurrency: int

    def __post_init__(self) -> None:
        if self.max_requests < 1:
            raise ValueError("max_requests must be positive")
        if self.max_provider_calls < 0:
            raise ValueError("max_provider_calls must not be negative")
        if self.max_seconds <= 0:
            raise ValueError("max_seconds must be positive")
        if self.concurrency < 1:
            raise ValueError("concurrency must be positive")


PROVIDER_BUDGET = CanaryBudget(
    max_requests=32,
    max_provider_calls=4,
    max_seconds=180.0,
    concurrency=1,
)
LOAD_BUDGET = CanaryBudget(
    max_requests=512,
    max_provider_calls=0,
    max_seconds=300.0,
    concurrency=4,
)


@dataclass(frozen=True, slots=True)
class CanaryResult:
    mode: str
    runs: int
    turns: int
    accepted_messages: int
    output_ready: int
    requests: int
    provider_calls: int
    max_concurrency: int
    elapsed_seconds: float
    generation_drain_seconds: float
    assessment_drain_seconds: float

    def as_dict(self) -> dict[str, object]:
        """Return bounded evidence with no IDs, text, responses, or configuration."""

        return {
            "schemaVersion": "rqc-canary-result-v1",
            "status": "passed",
            "mode": self.mode,
            "runs": self.runs,
            "turns": self.turns,
            "acceptedMessages": self.accepted_messages,
            "outputReady": self.output_ready,
            "requests": self.requests,
            "providerCalls": self.provider_calls,
            "maxConcurrency": self.max_concurrency,
            "elapsedSeconds": round(self.elapsed_seconds, 3),
            "generationDrainSeconds": round(self.generation_drain_seconds, 3),
            "assessmentDrainSeconds": round(self.assessment_drain_seconds, 3),
        }


class _CallCounter:
    def __init__(self, max_calls: int) -> None:
        if max_calls < 0:
            raise ValueError("max_calls must not be negative")
        self._max_calls = max_calls
        self._calls = 0
        self._deadline_exceeded = False
        self._lock = threading.Lock()

    @property
    def calls(self) -> int:
        with self._lock:
            return self._calls

    @property
    def deadline_exceeded(self) -> bool:
        with self._lock:
            return self._deadline_exceeded

    def reject_deadline(self) -> None:
        with self._lock:
            self._deadline_exceeded = True

    def claim(self) -> None:
        with self._lock:
            if self._calls >= self._max_calls:
                raise CallBudgetExceeded()
            self._calls += 1


class _BudgetedRoleClient:
    def __init__(
        self,
        delegate: StructuredAuthorClient,
        counter: _CallCounter,
        *,
        deadline: float | None,
        clock: Callable[[], float],
    ) -> None:
        self._delegate = delegate
        self._counter = counter
        self._deadline = deadline
        self._clock = clock

    def _claim(self) -> None:
        if self._deadline is not None:
            config = getattr(
                self._delegate,
                "config",
                getattr(self._delegate, "_config", None),
            )
            timeout = getattr(config, "timeout_seconds", None)
            if getattr(config, "max_retries", None) != 0:
                raise CanaryError("PROVIDER_RETRIES_MUST_BE_DISABLED")
            remaining = self._deadline - self._clock()
            if (
                not isinstance(timeout, (int, float))
                or isinstance(timeout, bool)
                or timeout <= 0
                or remaining <= timeout
            ):
                self._counter.reject_deadline()
                raise CanaryError("WALL_TIME_BUDGET_EXCEEDED")
        self._counter.claim()

    def complete_structured(self, request: StructuredAuthorRequest) -> StructuredAuthorCompletion:
        self._claim()
        return self._delegate.complete_structured(request)

    def complete_structured_stream(
        self,
        request: StructuredAuthorRequest,
        on_text_delta: Callable[[str], None],
    ) -> StructuredAuthorCompletion:
        self._claim()
        stream = getattr(self._delegate, "complete_structured_stream", None)
        if callable(stream):
            return stream(request, on_text_delta)
        return self._delegate.complete_structured(request)

    def complete_text_stream(
        self,
        request: TextAuthorRequest,
        on_text_delta: Callable[[str], None] | None = None,
    ) -> TextAuthorCompletion:
        self._claim()
        stream = getattr(self._delegate, "complete_text_stream", None)
        if not callable(stream):
            raise AttributeError("delegate does not provide complete_text_stream")
        return stream(request, on_text_delta)


class BudgetedRoleClientFactory:
    """Wrap every role with one atomic call counter shared for this canary."""

    def __init__(
        self,
        delegate: RoleClientFactory,
        *,
        max_calls: int,
        deadline: float | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._delegate = delegate
        self._counter = _CallCounter(max_calls)
        self._deadline = deadline
        self._clock = clock

    @property
    def call_count(self) -> int:
        return self._counter.calls

    @property
    def deadline_exceeded(self) -> bool:
        return self._counter.deadline_exceeded

    def clients_for(
        self,
        *,
        prompt_bundle: SplitPromptBundle,
        generation_profile: GenerationProfile,
    ) -> RoleClients:
        clients = self._delegate.clients_for(
            prompt_bundle=prompt_bundle,
            generation_profile=generation_profile,
        )
        user_final = (
            None
            if clients.user_final is None
            else _BudgetedRoleClient(
                clients.user_final,
                self._counter,
                deadline=self._deadline,
                clock=self._clock,
            )
        )
        return RoleClients(
            dialogue=_BudgetedRoleClient(
                clients.dialogue,
                self._counter,
                deadline=self._deadline,
                clock=self._clock,
            ),
            assessor=_BudgetedRoleClient(
                clients.assessor,
                self._counter,
                deadline=self._deadline,
                clock=self._clock,
            ),
            final=_BudgetedRoleClient(
                clients.final,
                self._counter,
                deadline=self._deadline,
                clock=self._clock,
            ),
            user_final=user_final,
            user_final_model_config_version=clients.user_final_model_config_version,
        )


@dataclass(frozen=True, slots=True)
class _QueueState:
    pending: int
    failed: int


@dataclass(frozen=True, slots=True)
class _OperationsState:
    generation: _QueueState
    assessment: _QueueState


@dataclass(frozen=True, slots=True)
class _WorkerDrainResult:
    provider_calls: int
    output_blocked: bool


class _RecordingSafetyPolicy:
    def __init__(self, delegate: SafetyPolicy) -> None:
        self._delegate = delegate
        self.output_blocked = False

    def evaluate_input(self, text: str) -> SafetyDecision:
        return self._delegate.evaluate_input(text)

    def evaluate_output(self, text: str) -> SafetyDecision:
        decision = self._delegate.evaluate_output(text)
        if decision.action is SafetyAction.BLOCK:
            self.output_blocked = True
        return decision


@contextmanager
def _suppress_worker_failure_logs() -> Iterator[None]:
    loggers = [
        logging.getLogger("relationship_quest_chat.assessment_worker"),
    ]
    states = [(logger, logger.disabled) for logger in loggers]
    try:
        for logger, _ in states:
            logger.disabled = True
        yield
    finally:
        for logger, disabled in states:
            logger.disabled = disabled


def _ensure_before_deadline(*, deadline: float, clock: Callable[[], float]) -> None:
    if clock() >= deadline:
        raise CanaryError("WALL_TIME_BUDGET_EXCEEDED")


class _BoundedHttpClient:
    def __init__(
        self,
        base_url: str,
        internal_token: str,
        budget: CanaryBudget,
        *,
        clock: Callable[[], float],
        stop: threading.Event | None = None,
    ) -> None:
        if not base_url.startswith(("http://", "https://")):
            raise CanaryError("BASE_URL_INVALID")
        if not internal_token:
            raise CanaryError("INTERNAL_TOKEN_REQUIRED")
        self._base_url = base_url.rstrip("/")
        self._internal_token = internal_token
        self._budget = budget
        self._clock = clock
        self._deadline = clock() + budget.max_seconds
        self._stop = stop
        self._stop_code: str | None = None
        self._requests = 0
        self._active = 0
        self._max_active = 0
        self._lock = threading.RLock()

    @property
    def deadline(self) -> float:
        return self._deadline

    @property
    def request_count(self) -> int:
        with self._lock:
            return self._requests

    @property
    def max_concurrency(self) -> int:
        with self._lock:
            return self._max_active

    def json(
        self,
        method: str,
        path: str,
        *,
        body: Mapping[str, object] | None = None,
        user_id: str | None = None,
        headers: Mapping[str, str] | None = None,
        expected: frozenset[int] = frozenset({200}),
    ) -> Mapping[str, Any]:
        data = None if body is None else json.dumps(body, ensure_ascii=False).encode()
        request = self._request(method, path, data=data, user_id=user_id, headers=headers)
        response = self._open(request)
        try:
            if response.status not in expected:
                self._fail("HTTP_STATUS_UNEXPECTED")
            raw = response.read(MAX_JSON_BYTES + 1)
        finally:
            response.close()
            self._leave()
        if len(raw) > MAX_JSON_BYTES:
            self._fail("RESPONSE_TOO_LARGE")
        try:
            payload = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._fail("RESPONSE_JSON_INVALID")
        if not isinstance(payload, dict):
            self._fail("RESPONSE_SHAPE_INVALID")
        return payload

    def stream_terminal(
        self,
        path: str,
        *,
        body: Mapping[str, object],
        user_id: str,
        deadline: float | None = None,
        timeout_code: str = "WALL_TIME_BUDGET_EXCEEDED",
    ) -> str:
        data = json.dumps(body, ensure_ascii=False).encode()
        request = self._request("POST", path, data=data, user_id=user_id)
        request.add_header("Accept", "text/event-stream")
        response = self._open(request, deadline=deadline, timeout_code=timeout_code)
        event: str | None = None
        try:
            if response.status != 200:
                self._fail("HTTP_STATUS_UNEXPECTED")
            while True:
                self._check_deadline(deadline, timeout_code)
                raw = response.readline(MAX_SSE_LINE_BYTES + 1)
                self._check_deadline(deadline, timeout_code)
                if len(raw) > MAX_SSE_LINE_BYTES:
                    self._fail("SSE_LINE_TOO_LARGE")
                if not raw:
                    self._fail("SSE_TERMINAL_EVENT_MISSING")
                try:
                    line = raw.decode("utf-8").strip()
                except UnicodeDecodeError:
                    self._fail("SSE_INVALID")
                if line.startswith("event:"):
                    event = line.partition(":")[2].strip()
                elif not line and event in {"output_ready", "failed"}:
                    if event == "failed":
                        self._fail("TERMINAL_GENERATION_FAILED")
                    return event
        except (TimeoutError, OSError):
            self._fail(timeout_code)
        finally:
            response.close()
            self._leave()

    def terminal_event(
        self,
        path: str,
        *,
        user_id: str,
        deadline: float | None = None,
        timeout_code: str = "WALL_TIME_BUDGET_EXCEEDED",
    ) -> str:
        response = self._open(
            self._request("GET", path, user_id=user_id),
            deadline=deadline,
            timeout_code=timeout_code,
        )
        event: str | None = None
        try:
            if response.status != 200:
                self._fail("HTTP_STATUS_UNEXPECTED")
            while True:
                self._check_deadline(deadline, timeout_code)
                raw = response.readline(MAX_SSE_LINE_BYTES + 1)
                self._check_deadline(deadline, timeout_code)
                if len(raw) > MAX_SSE_LINE_BYTES:
                    self._fail("SSE_LINE_TOO_LARGE")
                if not raw:
                    self._fail("SSE_TERMINAL_EVENT_MISSING")
                try:
                    line = raw.decode("utf-8").strip()
                except UnicodeDecodeError:
                    self._fail("SSE_INVALID")
                if line.startswith("event:"):
                    event = line.partition(":")[2].strip()
                elif not line and event in {"output_ready", "failed"}:
                    if event == "failed":
                        self._fail("TERMINAL_GENERATION_FAILED")
                    return event
        except (TimeoutError, OSError):
            self._fail(timeout_code)
        finally:
            response.close()
            self._leave()

    def _request(
        self,
        method: str,
        path: str,
        *,
        data: bytes | None = None,
        user_id: str | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> Request:
        request = Request(f"{self._base_url}{path}", data=data, method=method)
        request.add_header("Accept", "application/json")
        request.add_header("X-RQC-Internal-Token", self._internal_token)
        if data is not None:
            request.add_header("Content-Type", "application/json")
        if user_id is not None:
            request.add_header("X-User-Id", user_id)
        for name, value in (headers or {}).items():
            request.add_header(name, value)
        return request

    def _open(
        self,
        request: Request,
        *,
        deadline: float | None = None,
        timeout_code: str = "WALL_TIME_BUDGET_EXCEEDED",
    ):
        timeout = self._enter(deadline=deadline, timeout_code=timeout_code)
        try:
            return urlopen(request, timeout=timeout)  # noqa: S310 - operator-supplied URL
        except HTTPError as exc:
            code = "HTTP_5XX" if exc.code >= 500 else "HTTP_ERROR"
            self._record_transport_failure(code)
            try:
                exc.close()
            except Exception:
                pass
            raise CanaryError(code) from None
        except (URLError, TimeoutError, OSError):
            self._fail_transport("HTTP_UNREACHABLE")

    def _enter(
        self,
        *,
        deadline: float | None = None,
        timeout_code: str = "WALL_TIME_BUDGET_EXCEEDED",
    ) -> float:
        now = self._clock()
        with self._lock:
            if self._stop is not None and self._stop.is_set():
                raise CanaryError(self._stop_code or "STOPPED_AFTER_FAILURE")
            self._check_deadline(deadline, timeout_code, now=now)
            if self._requests >= self._budget.max_requests:
                raise CanaryError("REQUEST_BUDGET_EXCEEDED")
            if self._active >= self._budget.concurrency:
                raise CanaryError("CONCURRENCY_BUDGET_EXCEEDED")
            self._requests += 1
            self._active += 1
            self._max_active = max(self._max_active, self._active)
        effective_deadline = self._deadline if deadline is None else min(self._deadline, deadline)
        return max(0.001, effective_deadline - now)

    def _check_deadline(
        self,
        deadline: float | None,
        timeout_code: str,
        *,
        now: float | None = None,
    ) -> None:
        observed = self._clock() if now is None else now
        if deadline is not None and observed >= deadline:
            self._fail(timeout_code)
        if observed >= self._deadline:
            self._fail("WALL_TIME_BUDGET_EXCEEDED")

    def _leave(self) -> None:
        with self._lock:
            self._active -= 1

    def _fail(self, code: str) -> None:
        with self._lock:
            self._record_failure_locked(code)
        raise CanaryError(code)

    def _fail_transport(self, code: str) -> None:
        self._record_transport_failure(code)
        raise CanaryError(code)

    def _record_transport_failure(self, code: str) -> None:
        with self._lock:
            self._active -= 1
            self._record_failure_locked(code)

    def _record_failure_locked(self, code: str) -> None:
        if self._stop is not None and not self._stop.is_set():
            self._stop_code = code
            self._stop.set()


def _operations(client: _BoundedHttpClient) -> _OperationsState:
    body = client.json("GET", "/internal/operations")
    if body.get("schemaVersion") != "rqc-operations-v1":
        raise CanaryError("OPERATIONS_SNAPSHOT_INVALID")
    return _OperationsState(
        generation=_queue(body.get("generation")),
        assessment=_queue(body.get("assessment")),
    )


def _queue(value: object) -> _QueueState:
    if not isinstance(value, dict):
        raise CanaryError("OPERATIONS_SNAPSHOT_INVALID")
    pending = value.get("pending")
    failed = value.get("failed")
    if (
        not isinstance(pending, int)
        or isinstance(pending, bool)
        or pending < 0
        or not isinstance(failed, int)
        or isinstance(failed, bool)
        or failed < 0
    ):
        raise CanaryError("OPERATIONS_SNAPSHOT_INVALID")
    return _QueueState(pending=pending, failed=failed)


def _check_failures(current: _OperationsState, baseline: _OperationsState) -> None:
    if current.generation.failed > baseline.generation.failed:
        raise CanaryError("GENERATION_FAILURE_BUDGET_EXCEEDED")
    if current.assessment.failed > baseline.assessment.failed:
        raise CanaryError("ASSESSMENT_FAILURE_BUDGET_EXCEEDED")


def _wait_for_queue(
    client: _BoundedHttpClient,
    *,
    queue_name: str,
    baseline: _OperationsState,
    deadline: float,
    timeout_code: str,
    clock: Callable[[], float],
    sleep: Callable[[float], None],
    elapsed_from: float | None = None,
) -> tuple[_OperationsState, float]:
    started = clock() if elapsed_from is None else elapsed_from
    baseline_queue = getattr(baseline, queue_name)
    while True:
        if clock() >= deadline:
            raise CanaryError(timeout_code)
        current = _operations(client)
        _check_failures(current, baseline)
        if getattr(current, queue_name).pending <= baseline_queue.pending:
            return current, max(0.0, clock() - started)
        sleep(min(POLL_SECONDS, max(0.0, deadline - clock())))


def _chapter_exists(catalog: Mapping[str, Any], chapter_uid: UUID) -> bool:
    chapters = catalog.get("chapters")
    return isinstance(chapters, list) and any(
        isinstance(item, dict) and item.get("chapterUid") == str(chapter_uid) for item in chapters
    )


def _validate_run(body: Mapping[str, Any]) -> None:
    turn = body.get("turn")
    if not isinstance(turn, dict) or turn.get("used") != 1:
        raise CanaryError("DURABLE_TURN_INVALID")
    debug = body.get("debug")
    if not isinstance(debug, dict) or debug.get("assessedThroughTurn") != 1:
        raise CanaryError("ASSESSMENT_PROJECTION_INVALID")


def run_provider_canary(
    *,
    base_url: str,
    internal_token: str,
    character_uid: UUID,
    chapter_uid: UUID,
    message: str,
    environ: Mapping[str, str],
    budget: CanaryBudget = PROVIDER_BUDGET,
    worker_drain: Callable[..., _WorkerDrainResult] | None = None,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> CanaryResult:
    """Run exactly one live-provider turn and one local assessment drain."""

    if budget.concurrency != 1 or budget.max_provider_calls > 4 or budget.max_seconds > 180:
        raise CanaryError("PROVIDER_BUDGET_INVALID")
    started = clock()
    client = _BoundedHttpClient(base_url, internal_token, budget, clock=clock)
    baseline = _operations(client)
    if any(queue.pending or queue.failed for queue in (baseline.generation, baseline.assessment)):
        raise CanaryError("CANARY_NOT_QUIESCENT")
    user_id = "provider-canary-user-1"
    catalog = client.json(
        "GET",
        f"/v1/characters/{quote(str(character_uid), safe='')}",
        user_id=user_id,
    )
    if not _chapter_exists(catalog, chapter_uid):
        raise CanaryError("CHAPTER_NOT_AVAILABLE")
    opened = client.json(
        "POST",
        (
            f"/v1/me/characters/{quote(str(character_uid), safe='')}/chapters/"
            f"{quote(str(chapter_uid), safe='')}/session"
        ),
        body={},
        user_id=user_id,
        headers={"Idempotency-Key": "provider-canary-session-1"},
    )
    run_id = opened.get("runId")
    if not isinstance(run_id, str) or not run_id:
        raise CanaryError("SESSION_RESPONSE_INVALID")
    terminal = client.stream_terminal(
        f"/v1/runs/{quote(run_id, safe='')}/messages:stream",
        body={
            "userMessage": message,
            "clientMessageId": "provider-canary-message-1",
        },
        user_id=user_id,
    )
    drain = worker_drain or _drain_provider_workers
    _ensure_before_deadline(deadline=client.deadline, clock=clock)
    with _suppress_worker_failure_logs():
        drain_result = drain(
            environ,
            budget.max_provider_calls,
            deadline=client.deadline,
            clock=clock,
            user_id=user_id,
            character_uid=character_uid,
        )
    _ensure_before_deadline(deadline=client.deadline, clock=clock)
    if drain_result.output_blocked:
        raise CanaryError("SAFETY_OUTCOME_INVALID")
    provider_calls = drain_result.provider_calls
    if not 0 <= provider_calls <= budget.max_provider_calls:
        raise CanaryError("PROVIDER_CALL_COUNT_INVALID")
    _, generation_drain = _wait_for_queue(
        client,
        queue_name="generation",
        baseline=baseline,
        deadline=client.deadline,
        timeout_code="GENERATION_DRAIN_TIMEOUT",
        clock=clock,
        sleep=sleep,
    )
    _, assessment_drain = _wait_for_queue(
        client,
        queue_name="assessment",
        baseline=baseline,
        deadline=client.deadline,
        timeout_code="WALL_TIME_BUDGET_EXCEEDED",
        clock=clock,
        sleep=sleep,
    )
    run = client.json(
        "GET",
        f"/v1/runs/{quote(run_id, safe='')}",
        user_id=user_id,
    )
    _validate_run(run)
    return CanaryResult(
        mode="provider",
        runs=1,
        turns=1,
        accepted_messages=1,
        output_ready=int(terminal == "output_ready"),
        requests=client.request_count,
        provider_calls=provider_calls,
        max_concurrency=client.max_concurrency,
        elapsed_seconds=max(0.0, clock() - started),
        generation_drain_seconds=generation_drain,
        assessment_drain_seconds=assessment_drain,
    )


@dataclass(frozen=True, slots=True)
class _ScenarioResult:
    run_id: str
    user_id: str
    client_message_id: str
    generation_job_id: str


def _load_scenario(
    client: _BoundedHttpClient,
    index: int,
    nonce: str,
    generation_deadline: float,
) -> _ScenarioResult:
    user_id = f"load-canary-{nonce}-user-{index:02d}"
    session_key = f"load-canary-{nonce}-session-{index:02d}"
    message_id = f"load-canary-{nonce}-message-{index:02d}"
    opened = client.json(
        "POST",
        (
            f"/v1/me/characters/{LOAD_CANARY_CHARACTER_UID}/chapters/"
            f"{LOAD_CANARY_CHAPTER_UID}/session"
        ),
        body={},
        user_id=user_id,
        headers={"Idempotency-Key": session_key},
    )
    run_id = opened.get("runId")
    if not isinstance(run_id, str) or not run_id:
        raise CanaryError("SESSION_RESPONSE_INVALID")
    terminal = client.stream_terminal(
        f"/v1/runs/{quote(run_id, safe='')}/messages:stream",
        body={"userMessage": "여기 자주 와?", "clientMessageId": message_id},
        user_id=user_id,
        deadline=generation_deadline,
        timeout_code="GENERATION_DRAIN_TIMEOUT",
    )
    if terminal != "output_ready":
        raise CanaryError("TERMINAL_GENERATION_FAILED")
    run = client.json(
        "GET",
        (
            f"/v1/runs/{quote(run_id, safe='')}/generation"
            f"?clientMessageId={quote(message_id, safe='')}"
        ),
        user_id=user_id,
    )
    job_id = run.get("generationJobId") if isinstance(run, dict) else None
    if not isinstance(job_id, str) or not job_id:
        raise CanaryError("MESSAGE_RESPONSE_INVALID")
    return _ScenarioResult(run_id, user_id, message_id, job_id)


def _resend(client: _BoundedHttpClient, scenario: _ScenarioResult) -> None:
    client.stream_terminal(
        f"/v1/runs/{quote(scenario.run_id, safe='')}/messages:stream",
        body={
            "userMessage": "여기 자주 와?",
            "clientMessageId": scenario.client_message_id,
        },
        user_id=scenario.user_id,
    )
    replay = client.json(
        "GET",
        (
            f"/v1/runs/{quote(scenario.run_id, safe='')}/generation"
            f"?clientMessageId={quote(scenario.client_message_id, safe='')}"
        ),
        user_id=scenario.user_id,
    )
    if replay.get("generationJobId") != scenario.generation_job_id:
        raise CanaryError("IDEMPOTENT_RESEND_INVALID")


def run_load_smoke(
    *,
    base_url: str,
    internal_token: str,
    budget: CanaryBudget = LOAD_BUDGET,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> CanaryResult:
    """Run the fixed deterministic 20-run, concurrency-four HTTP smoke."""

    if budget.concurrency != 4 or budget.max_provider_calls != 0 or budget.max_seconds > 300:
        raise CanaryError("LOAD_BUDGET_INVALID")
    started = clock()
    nonce = secrets.token_hex(8)
    stop = threading.Event()
    client = _BoundedHttpClient(
        base_url,
        internal_token,
        budget,
        clock=clock,
        stop=stop,
    )
    baseline = _operations(client)
    generation_started = clock()
    generation_deadline = min(
        client.deadline,
        generation_started + GENERATION_DRAIN_SECONDS,
    )
    results: list[_ScenarioResult] = []
    with ThreadPoolExecutor(max_workers=4, thread_name_prefix="chat-load-smoke") as pool:
        for batch_start in range(1, 21, 4):
            futures = [
                pool.submit(
                    _load_scenario,
                    client,
                    index,
                    nonce,
                    generation_deadline,
                )
                for index in range(batch_start, batch_start + 4)
            ]
            done, pending = wait(futures, return_when=FIRST_EXCEPTION)
            failure = next((future.exception() for future in done if future.exception()), None)
            if failure is not None:
                stop.set()
                for future in pending:
                    future.cancel()
                if isinstance(failure, CanaryError):
                    raise failure
                raise CanaryError("LOAD_SCENARIO_FAILED") from None
            batch = [future.result() for future in futures]
            results.extend(batch)
            _resend(client, batch[0])
    _, generation_drain = _wait_for_queue(
        client,
        queue_name="generation",
        baseline=baseline,
        deadline=generation_deadline,
        timeout_code="GENERATION_DRAIN_TIMEOUT",
        clock=clock,
        sleep=sleep,
        elapsed_from=generation_started,
    )
    _, assessment_drain = _wait_for_queue(
        client,
        queue_name="assessment",
        baseline=baseline,
        deadline=min(client.deadline, started + ASSESSMENT_DRAIN_SECONDS),
        timeout_code="ASSESSMENT_DRAIN_TIMEOUT",
        clock=clock,
        sleep=sleep,
    )
    for scenario in results:
        run = client.json(
            "GET",
            f"/v1/runs/{quote(scenario.run_id, safe='')}",
            user_id=scenario.user_id,
        )
        _validate_run(run)
    return CanaryResult(
        mode="load",
        runs=len(results),
        turns=len(results),
        accepted_messages=len(results),
        output_ready=len(results),
        requests=client.request_count,
        provider_calls=0,
        max_concurrency=client.max_concurrency,
        elapsed_seconds=max(0.0, clock() - started),
        generation_drain_seconds=generation_drain,
        assessment_drain_seconds=assessment_drain,
    )


def _drain_provider_workers(
    environ: Mapping[str, str],
    max_calls: int,
    *,
    deadline: float,
    clock: Callable[[], float],
    user_id: str,
    character_uid: UUID,
) -> _WorkerDrainResult:
    """Drain the assessment job left by inline generation, with retries disabled."""

    from relationship_quest_chat.adapters.llm.role_clients import EnvRoleClientFactory
    from relationship_quest_chat.adapters.storage.postgres.engine import build_postgres_engine
    from relationship_quest_chat.adapters.storage.postgres.repository import (
        PostgresChapterRunRepository,
    )
    from relationship_quest_chat.application.pipeline import PipelineFactory
    from relationship_quest_chat.assessment_worker.loop import AssessmentWorker, WorkerConfig
    from relationship_quest_chat.config import RuntimeSettings

    settings = RuntimeSettings.from_env(environ)
    settings.validate_worker()
    if not settings.text_only_beta:
        raise CanaryError("CANARY_WORKER_CONFIGURATION_INVALID")
    if settings.tts_base_url:
        raise CanaryError("CANARY_MEDIA_MUST_BE_DISABLED")
    engine = build_postgres_engine(settings, role="runtime")
    try:
        repository = PostgresChapterRunRepository(engine)
        role_clients = BudgetedRoleClientFactory(
            EnvRoleClientFactory(),
            max_calls=max_calls,
            deadline=deadline,
            clock=clock,
        )
        pipeline = PipelineFactory(role_clients)
        before_runs = repository.list_runs(user_id=user_id, character_uid=character_uid)
        if len(before_runs) != 1:
            raise CanaryError("DURABLE_RUN_INVALID")
        initial_ref = before_runs[0].content.ref
        assessment = AssessmentWorker(
            repository=repository,
            pipeline_factory=pipeline,
            config=WorkerConfig(
                poll_interval_seconds=settings.worker_poll_seconds,
                batch_size=1,
                lease_seconds=settings.worker_lease_seconds,
                max_attempts=1,
                backoff_base_seconds=0.0,
            ),
        )
        _ensure_before_deadline(deadline=deadline, clock=clock)
        if assessment.run_once() != 1:
            raise CanaryError("ASSESSMENT_BATCH_INVALID")
        if role_clients.deadline_exceeded:
            raise CanaryError("WALL_TIME_BUDGET_EXCEEDED")
        _ensure_before_deadline(deadline=deadline, clock=clock)
        runs = repository.list_runs(user_id=user_id, character_uid=character_uid)
        if len(runs) != 1:
            raise CanaryError("DURABLE_RUN_INVALID")
        persisted = runs[0]
        if (
            len(persisted.snapshot.dialogue_turns) != 1
            or persisted.snapshot.assessed_through_turn != 1
            or persisted.content.ref != initial_ref
        ):
            raise CanaryError("DURABLE_RUN_INVALID")
        return _WorkerDrainResult(
            provider_calls=role_clients.call_count,
            output_blocked=False,
        )
    finally:
        engine.dispose()


__all__ = [
    "ASSESSMENT_DRAIN_SECONDS",
    "GENERATION_DRAIN_SECONDS",
    "LOAD_BUDGET",
    "PROVIDER_BUDGET",
    "BudgetedRoleClientFactory",
    "CallBudgetExceeded",
    "CanaryBudget",
    "CanaryError",
    "CanaryResult",
    "run_load_smoke",
    "run_provider_canary",
]
