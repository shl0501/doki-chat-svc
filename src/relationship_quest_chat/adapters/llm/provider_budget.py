"""One bounded provider admission budget shared by every role/client in a process.

Rate quotas are deployment allocations, never inferred from model configuration.
Zero means unconfigured (observe only). Token reservations estimate serialized UTF-8
input bytes + envelope allowance + pinned maximum output; they never truncate input.
Actual usage reconciles reservations; unknown usage keeps the full reservation.
"""

from __future__ import annotations

import asyncio
import functools
import json
import logging
import math
import os
import threading
import time
from collections import deque
from dataclasses import dataclass

from relationship_quest_chat.operations.events import emit_operational_event
from relationship_quest_chat.operations.generation_context import current_generation_context
from relationship_quest_chat.ports.author import AuthorClientError, TextAuthorCompleted

_LOGGER = logging.getLogger(__name__)

# 추천(reply-suggestion)은 일반 대화 슬롯을 밀어내지 않는다. 일반 요청을 위해 항상
# 정확히 한 슬롯을 남겨 두고, 대기열에는 절대 합류하지 않는다. reserve는 admission
# 규칙이므로 환경변수로 넓히지 않는다.
_REPLY_SUGGESTION_OPERATION = "generate-reply-suggestions"
_REPLY_SUGGESTION_RESERVED_SLOTS = 1


def is_reply_suggestion_request(request):
    """추천 여부는 wire 계약(operation_name)으로만 판정한다."""

    return getattr(request, "operation_name", None) == _REPLY_SUGGESTION_OPERATION


def _optional_int(environ, name):
    """Missing or blank means unset; a real monotonic deadline stays opt-in."""
    value = environ.get(name)
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{name} must be an integer") from error


def _optional_float(environ, name):
    value = environ.get(name)
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{name} must be a number") from error


@dataclass(frozen=True, slots=True)
class ProviderBudgetSettings:
    max_concurrency: int = 4
    max_waiters: int | None = None
    wait_timeout_seconds: float | None = None
    requests_per_minute: int = 0
    tokens_per_minute: int = 0

    def __post_init__(self):
        for name in ("max_concurrency", "requests_per_minute", "tokens_per_minute"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"provider {name} must be a nonnegative integer")
        if self.max_concurrency == 0:
            raise ValueError("provider max_concurrency must be positive")
        if self.max_waiters is not None and (
            isinstance(self.max_waiters, bool)
            or not isinstance(self.max_waiters, int)
            or self.max_waiters < 1
        ):
            raise ValueError("provider max_waiters must be a positive integer when set")
        if self.wait_timeout_seconds is not None and (
            not math.isfinite(self.wait_timeout_seconds) or self.wait_timeout_seconds <= 0
        ):
            raise ValueError("provider wait_timeout_seconds must be finite and positive when set")

    @classmethod
    def from_env(cls, environ=None):
        env = os.environ if environ is None else environ
        return cls(
            max_concurrency=int(env.get("RQC_PROVIDER_MAX_CONCURRENCY", "4")),
            max_waiters=_optional_int(env, "RQC_PROVIDER_MAX_WAITERS"),
            wait_timeout_seconds=_optional_float(env, "RQC_PROVIDER_WAIT_TIMEOUT_SECONDS"),
            requests_per_minute=int(env.get("RQC_PROVIDER_RPM", "0")),
            tokens_per_minute=int(env.get("RQC_PROVIDER_TPM", "0")),
        )


class ProviderBudgetRejected(AuthorClientError):
    def __init__(self, *, oversize=False):
        super().__init__(
            "provider budget unavailable",
            retryable=not oversize,
            retry_after_seconds=None,
            failure_kind="capacity",
        )


@dataclass(eq=False)
class _TokenReservation:
    tokens: int
    finished_at: float | None = None


class ProviderPermit:
    def __init__(self, budget, reservation, started):
        self._budget = budget
        self._reservation = reservation
        self._started = started
        self._released = False
        self._call_started = False
        self._known_tokens = None
        self._labels = {}

    def start(self, *, provider, endpoint):
        with self._budget._condition:
            if self._released:
                raise RuntimeError("released provider permit cannot start an SDK call")
            if self._call_started:
                raise RuntimeError("provider permit cannot start multiple SDK calls")
            self._call_started = True
            self._provider_started_ms = time.monotonic_ns() // 1_000_000
            self._labels = {
                "provider": provider,
                "endpoint": endpoint,
                **current_generation_context(),
            }
            self._started = self._budget._monotonic()
            if self._budget.settings.requests_per_minute:
                self._budget._pending_starts -= 1
                self._budget._starts.append(self._started)
            self._budget._calls_in_flight += 1
            self._budget._emit(
                "provider.call_started",
                inFlight=self._budget._calls_in_flight,
                providerStartedAtMonotonicMs=self._provider_started_ms,
                **self._labels,
            )

    def record_usage(self, usage):
        """Retain known usage even when validation or stream cleanup later fails."""
        actual = _total_tokens(usage)
        with self._budget._condition:
            if actual is not None and not self._released:
                self._known_tokens = actual
                # Debt blocks new calls immediately; refunds wait for actual close.
                self._reservation.tokens = max(self._reservation.tokens, actual)

    def release(self, usage=None):
        with self._budget._condition:
            if self._released:
                return
            self._released = True
            actual = _total_tokens(usage)
            if actual is None:
                actual = self._known_tokens
            if actual is not None:
                self._reservation.tokens = actual
            self._reservation.finished_at = self._budget._monotonic()
            if self._budget.settings.tokens_per_minute:
                self._budget._reservations.remove(self._reservation)
                if self._call_started:
                    # One-second completion buckets bound memory even with zero-token calls.
                    expiry = math.ceil(self._reservation.finished_at) + 60
                    if (
                        self._budget._completed_tokens
                        and self._budget._completed_tokens[-1][0] == expiry
                    ):
                        self._budget._completed_tokens[-1][1] += self._reservation.tokens
                    else:
                        self._budget._completed_tokens.append([expiry, self._reservation.tokens])
            self._budget._in_flight -= 1
            if not self._call_started and self._budget.settings.requests_per_minute:
                self._budget._pending_starts -= 1
            self._budget._condition.notify_all()
            if not self._call_started:
                return
            self._budget._calls_in_flight -= 1
            fields = {
                "inFlight": self._budget._calls_in_flight,
                "latencyMs": min(
                    86_400_000, int(1000 * max(0, self._budget._monotonic() - self._started))
                ),
                "usageKnown": actual is not None,
            }
            if actual is not None:
                fields["totalTokens"] = min(actual, 1_000_000_000)
            self._budget._emit(
                "provider.call_finished",
                providerStartedAtMonotonicMs=self._provider_started_ms,
                providerCompletedAtMonotonicMs=time.monotonic_ns() // 1_000_000,
                **fields,
                **self._labels,
            )


class ProviderBudget:
    def __init__(self, settings, *, monotonic=time.monotonic):
        self.settings = settings
        self._monotonic = monotonic
        self._condition = threading.Condition()
        self._waiters = deque()
        self._starts = deque()
        self._pending_starts = 0
        self._reservations = []
        self._completed_tokens = deque()
        self._in_flight = 0
        self._calls_in_flight = 0

    def _emit(self, event, **fields):
        emit_operational_event(_LOGGER, event, **fields)

    def snapshot(self):
        with self._condition:
            return {"inFlight": self._in_flight, "waiters": len(self._waiters)}

    def _available(self, tokens):
        now = self._monotonic()
        while self._starts and self._starts[0] <= now - 60:
            self._starts.popleft()
        while self._completed_tokens and self._completed_tokens[0][0] <= now:
            self._completed_tokens.popleft()
        return (
            self._in_flight < self.settings.max_concurrency
            and (
                not self.settings.requests_per_minute
                or len(self._starts) + self._pending_starts < self.settings.requests_per_minute
            )
            and (
                not self.settings.tokens_per_minute
                or sum(r.tokens for r in self._reservations)
                + sum(item[1] for item in self._completed_tokens)
                + tokens
                <= self.settings.tokens_per_minute
            )
        )

    def _enter(self, tokens, waited):
        now = self._monotonic()
        reservation = _TokenReservation(tokens)
        if self.settings.requests_per_minute:
            # Pending calls consume a start slot without a timestamp/expiry.
            # Only the actual SDK boundary starts its rolling minute.
            self._pending_starts += 1
        if self.settings.tokens_per_minute:
            self._reservations.append(reservation)
        self._in_flight += 1
        self._emit(
            "provider.admitted",
            inFlight=self._in_flight,
            queueWaitMs=min(86_400_000, int(waited * 1000)),
            reservedTokens=min(tokens, 1_000_000_000),
            rpmEnforced=bool(self.settings.requests_per_minute),
            tpmEnforced=bool(self.settings.tokens_per_minute),
        )
        return ProviderPermit(self, reservation, now)

    def _begin(self, tokens):
        if tokens < 0:
            raise ValueError("token reservation must be nonnegative")
        if self.settings.tokens_per_minute and tokens > self.settings.tokens_per_minute:
            self._reject(oversize=True)
        if not self._waiters and self._available(tokens):
            return self._enter(tokens, 0), None
        if (
            self.settings.max_waiters is not None
            and len(self._waiters) >= self.settings.max_waiters
        ):
            self._reject()
        ticket = object()
        self._waiters.append(ticket)
        return None, ticket

    def _reply_suggestion_limit(self):
        """일반 대화용 reserve를 남기고 추천이 동시에 가질 수 있는 상한."""

        return max(0, self.settings.max_concurrency - _REPLY_SUGGESTION_RESERVED_SLOTS)

    def _begin_reply_suggestion(self, tokens):
        """판정과 admission을 같은 lock 안에서 한 번에 끝낸다. 큐에는 합류하지 않는다.

        추천은 지연에 민감하므로 기다리지 않는다: 슬롯이 없으면 즉시 거부한다. 판정을
        snapshot으로 나눈 뒤 다시 acquire하는 방식은 그 사이에 슬롯이 사라질 수 있어 쓰지
        않는다.
        """

        if tokens < 0:
            raise ValueError("token reservation must be nonnegative")
        if self.settings.tokens_per_minute and tokens > self.settings.tokens_per_minute:
            self._reject(oversize=True)
        if self._waiters:
            # 대기 중인 일반 요청이 다음 슬롯을 이미 소유한다.
            self._reject()
        if self._in_flight >= self._reply_suggestion_limit():
            # reserve 슬롯은 추천이 쓰지 않는다. max_concurrency=1이면 상한이 0이라 항상
            # 거부된다.
            self._reject()
        if not self._available(tokens):
            # RPM/TPM은 일반 경로와 같은 판정을 공유한다.
            self._reject()
        return self._enter(tokens, 0)

    def acquire_reply_suggestion(self, tokens):
        """추천 전용 nonblocking admission. 일반 waiters보다 뒤에 서지 않는다."""

        with self._condition:
            return self._begin_reply_suggestion(tokens)

    def _reject(self, *, oversize=False):
        self._emit(
            "provider.budget_rejected",
            waiters=len(self._waiters),
            inFlight=self._in_flight,
            retryable=not oversize,
        )
        raise ProviderBudgetRejected(oversize=oversize)

    def acquire(self, tokens):
        # A real monotonic deadline keeps test clocks and rate clocks from suspending bounds.
        started = time.monotonic()
        with self._condition:
            permit, ticket = self._begin(tokens)
            if permit is not None:
                return permit
            try:
                while True:
                    elapsed = time.monotonic() - started
                    if self._timed_out(elapsed):
                        self._reject()
                    if self._waiters[0] is ticket and self._available(tokens):
                        return self._enter(tokens, elapsed)
                    self._condition.wait(min(0.01, self._remaining(elapsed)))
            finally:
                self._waiters.remove(ticket)
                self._condition.notify_all()

    async def acquire_async(self, tokens):
        started = time.monotonic()
        with self._condition:
            permit, ticket = self._begin(tokens)
        if permit is not None:
            return permit
        try:
            while True:
                with self._condition:
                    elapsed = time.monotonic() - started
                    if self._timed_out(elapsed):
                        self._reject()
                    if self._waiters[0] is ticket and self._available(tokens):
                        return self._enter(tokens, elapsed)
                await asyncio.sleep(min(0.01, self._remaining(elapsed)))
        finally:
            with self._condition:
                self._waiters.remove(ticket)
                self._condition.notify_all()

    def _timed_out(self, elapsed):
        return self.settings.wait_timeout_seconds is not None and (
            elapsed >= self.settings.wait_timeout_seconds
        )

    def _remaining(self, elapsed):
        if self.settings.wait_timeout_seconds is None:
            return 0.01
        return max(0.001, self.settings.wait_timeout_seconds - elapsed)


_PROCESS_BUDGET = None
_PROCESS_LOCK = threading.Lock()


def process_provider_budget():
    global _PROCESS_BUDGET
    with _PROCESS_LOCK:
        if _PROCESS_BUDGET is None:
            _PROCESS_BUDGET = ProviderBudget(ProviderBudgetSettings.from_env())
        return _PROCESS_BUDGET


def _estimate(config, request):
    wire = {
        "messages": [m.as_dict() for m in request.messages],
        "schema": getattr(request, "response_schema", None),
    }
    return (
        len(json.dumps(wire, ensure_ascii=False).encode("utf-8")) + 512 + config.max_output_tokens
    )


def _total_tokens(usage):
    if usage is None:
        return None
    dump = getattr(usage, "model_dump", None)
    if callable(dump):
        usage = dump()
    if not isinstance(usage, dict):
        return None
    total = usage.get("total_tokens")
    if isinstance(total, int) and not isinstance(total, bool) and total >= 0:
        return total
    left = usage.get("input_tokens", usage.get("prompt_tokens"))
    right = usage.get("output_tokens", usage.get("completion_tokens"))
    if all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in (left, right)):
        return left + right
    return None


def _acquire_sync(request, config):
    """추천은 기다리지 않고, 그 밖의 operation은 기존 대기 경로를 그대로 쓴다."""

    tokens = _estimate(config, request)
    budget = process_provider_budget()
    if is_reply_suggestion_request(request):
        return budget.acquire_reply_suggestion(tokens)
    return budget.acquire(tokens)


async def _acquire_async(request, config):
    tokens = _estimate(config, request)
    budget = process_provider_budget()
    if is_reply_suggestion_request(request):
        return budget.acquire_reply_suggestion(tokens)
    return await budget.acquire_async(tokens)


def budgeted_call(function):
    @functools.wraps(function)
    def wrapped(self, request, *args, **kwargs):
        if request.model_config_version != self._config.config_version:
            raise ValueError("request and adapter model config versions differ")
        permit = _acquire_sync(request, self._config)
        result = None
        try:
            result = function(self, request, *args, _provider_permit=permit, **kwargs)
            return result
        finally:
            permit.release(getattr(result, "usage", None))

    return wrapped


class ProviderCleanupIncomplete(RuntimeError):
    provider_cleanup_incomplete = True


class ProviderCleanupCancelled(asyncio.CancelledError):
    provider_cleanup_incomplete = True


def budgeted_stream(function):
    @functools.wraps(function)
    async def wrapped(self, request, *args, **kwargs):
        if request.model_config_version != self._config.config_version:
            raise ValueError("request and adapter model config versions differ")
        permit = await _acquire_async(request, self._config)
        stream = function(self, request, *args, _provider_permit=permit, **kwargs)
        usage = None
        cancelled = False
        incomplete = False
        try:
            async for event in stream:
                if isinstance(event, TextAuthorCompleted):
                    usage = event.completion.usage
                yield event
        except BaseException as error:
            cancelled = isinstance(error, asyncio.CancelledError)
            incomplete = getattr(error, "provider_cleanup_incomplete", False)
            raise
        finally:
            try:
                await close_async_stream(stream, cancelled=cancelled)
            except BaseException as error:
                incomplete |= getattr(error, "provider_cleanup_incomplete", False)
                cancelled |= isinstance(error, asyncio.CancelledError)
                raise
            finally:
                if incomplete:
                    error_type = (
                        ProviderCleanupCancelled if cancelled else ProviderCleanupIncomplete
                    )
                    raise error_type("SDK stream closure is unconfirmed")
                permit.release(usage)

    return wrapped


async def close_async_stream(stream, *, cancelled=False):
    """Keep cleanup alive through repeated caller cancellation before releasing capacity."""
    closing = asyncio.create_task(stream.aclose())
    while not closing.done():
        try:
            await asyncio.shield(closing)
        except asyncio.CancelledError:
            cancelled = True
        except Exception:
            break  # Retrieve cleanup failure without replacing caller cancellation.
    try:
        closing.result()
    except BaseException as error:
        error_type = ProviderCleanupCancelled if cancelled else ProviderCleanupIncomplete
        raise error_type("SDK stream close failed") from error
    if cancelled:
        raise asyncio.CancelledError
