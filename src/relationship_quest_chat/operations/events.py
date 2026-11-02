"""Small, redacted JSON events emitted through the existing logging path."""

from __future__ import annotations

import json
import logging
import math
import re
import time
from collections import OrderedDict
from collections.abc import Callable, Hashable, Mapping
from threading import Lock
from uuid import UUID

from relationship_quest_chat.domain.chapter.reason_codes import (
    MAX_REASON_CODES,
    REASON_CODE_PATTERN,
    is_reason_code,
)
from relationship_quest_chat.domain.content.aggregates import SUPPORTED_CONTENT_LOCALES

SCHEMA_VERSION = "rqc-ops-event-v1"

_ALLOWED_FIELDS = frozenset(
    {
        "action",
        "operationName",
        "rejectionReason",
        "queueWaitMs",
        "reservedTokens",
        "totalTokens",
        "usageKnown",
        "rpmEnforced",
        "tpmEnforced",
        "active",
        "activeLanes",
        "attempt",
        "chunkCount",
        "characterUid",
        "chapterUid",
        "count",
        "cutoffTurn",
        "direction",
        "depth",
        "endpoint",
        "errorCode",
        "exceptionType",
        "executionMode",
        "failed",
        "failureKind",
        "fromModelConfig",
        "gapSeconds",
        "gapStreak",
        "httpStatus",
        "inFlight",
        "jobId",
        "jobAgeMs",
        "loadLatencyMs",
        "locale",
        "persistLatencyMs",
        "projectionLagTurns",
        "providerInFlight",
        "providerStartedAtMonotonicMs",
        "providerCompletedAtMonotonicMs",
        "turnNo",
        "latencyMs",
        "method",
        "oldestPendingSeconds",
        "oldestBlockedLaneSeconds",
        "outcome",
        "pending",
        "policyRevision",
        "provider",
        "reasonCode",
        "reasonCodes",
        "readyLanes",
        "recovered",
        "rejections",
        "releaseId",
        "requestId",
        "resolution",
        "retryable",
        "role",
        "route",
        "runId",
        "source",
        "statusClass",
        "suppressed",
        "toModelConfig",
        "ttftMs",
        "transportLatencyMs",
        "turnCount",
        "waiters",
    }
)

_ALLOWED_EVENTS = frozenset(
    {
        "reply_suggestions.prefetch_skipped",
        "reply_suggestions.generated",
        "reply_suggestions.failed",
        "reply_suggestions.stale_discarded",
        "assessment.admission_rejected",
        "db.call_rejected",
        "assessment.claimed",
        "assessment.started",
        "assessment.lease_lost",
        "assessment.completed",
        "assessment.failed",
        "assessment.lease_recovered",
        "assessment.retry",
        "assessment.projected",
        "assessment.projection_gap_stuck",
        "assessment.projection_retry",
        "chapter.ended",
        "chapter.finalized",
        "generation.claimed",
        "generation.accepted",
        "generation.admission",
        "generation.commit",
        "generation.cleanup_incomplete",
        "generation.commit_race",
        "generation.completed",
        "generation.disconnect_cancelled",
        "generation.execution_cancelled",
        "generation.failed",
        "generation.lease_recovered",
        "generation.lease_renewal_failed",
        "generation.provider_closed",
        "generation.replayed",
        "generation.retry",
        "generation.draft.first_published",
        "generation.draft.first_yielded",
        "generation.draft.publish_failed",
        "generation.draft.stream_gap",
        "generation.draft.listener_connected",
        "http.error_mapped",
        "http.request.completed",
        "assessment.backlog_rejected",
        "provider.admitted",
        "provider.call_started",
        "provider.call_finished",
        "provider.budget_rejected",
        "db.pool_checkout",
        "provider.completed",
        "provider.failed",
        "provider.fallback",
        "safety.decision",
        "session_opening.completed",
        "session_opening.failed",
        "session_opening.window_closed",
        "turn_result_delivery.dead_letter",
        "turn_result_delivery.delivered",
        "turn_result_delivery.lease_recovered",
        "turn_result_delivery.queue",
        "turn_result_delivery.retry",
        "worker.backlog",
        "worker.heartbeat",
        "worker.started",
        "worker.stopped",
    }
)
BOUNDED_CALL_OPERATIONS = frozenset({
    "other", "assessment_admission_replaces_legacy", "confirm_generation_admission",
    "fail_generation", "generation_events_after", "generation_job_for_message",
    "generation_terminal_event", "load_run", "load_execution", "opening_generation_job",
    "pending_assessment_count", "require_generation_eligible", "start_generation_attempt",
    "start_opening_attempt", "commit_generation_text", "renew_generation_lease",
    # run_one_ready is the single-claim execution entry point R02 introduced. It
    # was missing here, so every rejection raised against it was published as
    # operationName="other" and execution rejections could not be told apart
    # from anything else the runner refused.
    "require_owned_run", "run_ready", "run_one_ready", "read_run_control", "claim", "ack",
    "release",
    "resolve_manifests", "recover_generations", "canonical_generation_results",
})

_ENUM_FIELDS = {
    "operationName": BOUNDED_CALL_OPERATIONS,
    "rejectionReason": frozenset({"sql_lock_timeout", "capacity_limit", "backfill_required",
                                  "backlog_limit", "queue_full", "wait_timeout"}),
    "action": frozenset({"ALLOW", "BLOCK", "OBSERVE"}),
    "direction": frozenset({"input", "output"}),
    "executionMode": frozenset({"inline", "worker", "process_owned"}),
    "failureKind": frozenset(
        {"client_4xx", "permanent", "provider_5xx", "rate_limited", "timeout", "unknown",
         "authentication", "invalid_request", "content_pin", "response_validation",
         "persistence", "projection", "retry_budget", "transport", "server", "rate_limit"}
    ),
    "method": frozenset(
        {
            "CONNECT",
            "DELETE",
            "GET",
            "HEAD",
            "OPTIONS",
            "OTHER",
            "PATCH",
            "POST",
            "PUT",
            "TRACE",
        }
    ),
    "outcome": frozenset({"FAIL", "PASS"}),
    "resolution": frozenset(
        {
            "applied",
            "dead_letter",
            "failed",
            "obsolete",
            "output_ready",
            "ready",
            "retry",
            "retryable_failed",
        }
    ),
    "role": frozenset({"api", "assessment", "generation"}),
    "source": frozenset({"fallback", "generated", "pinned"}),
    "statusClass": frozenset({"1xx", "2xx", "3xx", "4xx", "5xx"}),
}
# 통화(FREE_CHAT)는 턴 예산이 없어 `chapter.ended`의 turnCount가 얼마든 커질 수 있다.
# 이벤트 필드는 상한을 유지하고(무한히 큰 정수를 로그에 싣지 않는다) 발신자가 이 값으로
# 자른다 — `application/chapter_end.py`가 이 상수를 import하는 이유다.
MAX_EVENT_TURN_COUNT = 1_000

_INTEGER_LIMITS = {
    "queueWaitMs": 86_400_000,
    "reservedTokens": 1_000_000_000,
    "totalTokens": 1_000_000_000,
    "active": 10_000,
    "activeLanes": 10_000,
    "attempt": 1_000_000,
    "chunkCount": 1_000_000,
    "count": 1_000_000,
    "cutoffTurn": 1_000,
    "depth": 1_000_000,
    "failed": 1_000_000,
    "gapStreak": 1_000_000,
    "inFlight": 10_000,
    "latencyMs": 86_400_000,
    "jobAgeMs": 31_536_000_000,
    "loadLatencyMs": 86_400_000,
    "persistLatencyMs": 86_400_000,
    "projectionLagTurns": 1_000_000,
    "providerInFlight": 10_000,
    "providerStartedAtMonotonicMs": 2**63 - 1,
    "providerCompletedAtMonotonicMs": 2**63 - 1,
    "turnNo": 1_000_000,
    "pending": 1_000_000,
    "recovered": 1_000_000,
    "rejections": 1_000_000,
    "readyLanes": 10_000,
    "suppressed": 1_000_000_000,
    "ttftMs": 86_400_000,
    "turnCount": MAX_EVENT_TURN_COUNT,
    "transportLatencyMs": 86_400_000,
    "waiters": 10_000,
}
_TOKEN_FIELDS = frozenset(
    {
        "endpoint",
        "fromModelConfig",
        "jobId",
        "policyRevision",
        "provider",
        "requestId",
        "runId",
        "toModelConfig",
    }
)
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z")
# Shared with the content parser so authored codes and emitted codes cannot diverge.
_REASON_CODE = REASON_CODE_PATTERN
_ROUTE = re.compile(r"/[A-Za-z0-9_{}./:-]{0,158}\Z")
# 오류 envelope의 code와 같은 문법이다. 자유 문자열이 아니라 매핑 표가 정한 상수만 실린다.
_ERROR_CODE = re.compile(r"[A-Z][A-Z0-9_]{1,63}\Z")
_RELEASE_ID = re.compile(r"release-[0-9a-f]{32}\Z")
_MAX_EXCEPTION_TYPE_LENGTH = 64
_UUID_FIELDS = frozenset({"characterUid", "chapterUid"})
# A settlement names a handful of gate outcomes, never a transcript. The cap is the
# one place a list-valued field could otherwise grow without bound, and the content
# parser enforces the same bound before such content can go active.
_MAX_REASON_CODES = MAX_REASON_CODES


def is_operational_token(value: object) -> bool:
    return isinstance(value, str) and _TOKEN.fullmatch(value) is not None


def is_error_code(value: object) -> bool:
    """`errorCode` 필드로 실을 수 있는 오류 코드인지."""

    return isinstance(value, str) and _ERROR_CODE.fullmatch(value) is not None


def _is_canonical_uuid(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        return str(UUID(value)) == value
    except ValueError:
        return False


def _validate_field(name: str, value: object) -> None:
    if name in _ENUM_FIELDS:
        if not isinstance(value, str) or value not in _ENUM_FIELDS[name]:
            raise ValueError(f"invalid operational event value for {name}")
        return
    if name in _INTEGER_LIMITS:
        if (
            not isinstance(value, int)
            or isinstance(value, bool)
            or not 0 <= value <= _INTEGER_LIMITS[name]
        ):
            raise ValueError(f"invalid operational event value for {name}")
        return
    if name in {"retryable", "usageKnown", "rpmEnforced", "tpmEnforced"}:
        if not isinstance(value, bool):
            raise ValueError("invalid operational event value for retryable")
        return
    if name in {"oldestPendingSeconds", "oldestBlockedLaneSeconds", "gapSeconds"}:
        if (
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or not math.isfinite(value)
            or not 0 <= value <= 31_536_000
        ):
            raise ValueError(f"invalid operational event value for {name}")
        return
    if name in _TOKEN_FIELDS:
        if not is_operational_token(value):
            raise ValueError(f"invalid operational event value for {name}")
        return
    if name == "reasonCode":
        if not isinstance(value, str) or _REASON_CODE.fullmatch(value) is None:
            raise ValueError(f"invalid operational event value for {name}")
        return
    if name == "reasonCodes":
        # A list, not a joined string: the consumer filters on codes, and joining
        # would make an injected separator indistinguishable from a real code.
        if not isinstance(value, (list, tuple)) or len(value) > _MAX_REASON_CODES:
            raise ValueError(f"invalid operational event value for {name}")
        for code in value:
            if not is_reason_code(code):
                raise ValueError(f"invalid operational event value for {name}")
        return
    if name == "route":
        if not isinstance(value, str) or (
            value != "<unmatched>" and _ROUTE.fullmatch(value) is None
        ):
            raise ValueError(f"invalid operational event value for {name}")
        return
    if name == "httpStatus":
        if not isinstance(value, int) or isinstance(value, bool) or not 400 <= value <= 599:
            raise ValueError(f"invalid operational event value for {name}")
        return
    if name == "errorCode":
        if not is_error_code(value):
            raise ValueError(f"invalid operational event value for {name}")
        return
    if name == "exceptionType":
        if (
            not isinstance(value, str)
            or not value.isidentifier()
            or not value.isascii()
            or len(value) > _MAX_EXCEPTION_TYPE_LENGTH
        ):
            raise ValueError(f"invalid operational event value for {name}")
        return
    if name in _UUID_FIELDS:
        if not _is_canonical_uuid(value):
            raise ValueError(f"invalid operational event value for {name}")
        return
    if name == "locale":
        if not isinstance(value, str) or value not in SUPPORTED_CONTENT_LOCALES:
            raise ValueError(f"invalid operational event value for {name}")
        return
    if name == "releaseId":
        if not isinstance(value, str) or _RELEASE_ID.fullmatch(value) is None:
            raise ValueError(f"invalid operational event value for {name}")
        return
    raise ValueError(f"unknown operational event field: {name}")


def _validate_event(event: str, fields: Mapping[str, object]) -> None:
    if event not in _ALLOWED_EVENTS:
        raise ValueError("unknown operational event name")
    unknown = fields.keys() - _ALLOWED_FIELDS
    if unknown:
        names = ", ".join(sorted(unknown))
        raise ValueError(f"unknown operational event field(s): {names}")
    for name, value in fields.items():
        _validate_field(name, value)


def emit_operational_event(logger: logging.Logger, event: str, **fields: object) -> None:
    """Emit one deterministic JSON event after rejecting unbounded field names."""

    _validate_event(event, fields)
    payload = {
        "schemaVersion": SCHEMA_VERSION,
        "event": event,
        **fields,
    }
    logger.info(
        json.dumps(
            payload,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        )
    )


class RateLimitedEmitter:
    """같은 `(event, key)`를 `interval_seconds`에 한 번만 기록한다.

    건너뛴 횟수는 다음 기록의 `suppressed` 필드에 싣는다. 건너뛴 호출도 필드 검증은
    거치므로 잘못된 이벤트가 제한 뒤에 숨지 않는다. `key`는 기록되지 않는다 — 실행 ID처럼
    묶음을 고르는 값일 뿐이고, 기록할 값이면 호출자가 필드로 따로 넘긴다.

    추적하는 키는 `max_keys`개까지다. 넘치면 가장 오래 기록하지 않은 키부터 잊는다. 잊힌
    키의 건너뛴 횟수는 사라지고, 그 키의 다음 호출은 바로 기록된다.
    """

    def __init__(
        self,
        interval_seconds: float,
        max_keys: int = 10_000,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if (
            isinstance(interval_seconds, bool)
            or not isinstance(interval_seconds, (int, float))
            or not math.isfinite(interval_seconds)
            or interval_seconds <= 0
        ):
            raise ValueError("interval_seconds must be a positive finite number")
        if isinstance(max_keys, bool) or not isinstance(max_keys, int) or max_keys < 1:
            raise ValueError("max_keys must be a positive integer")
        self._interval = float(interval_seconds)
        self._max_keys = max_keys
        self._clock = clock
        self._lock = Lock()
        # (event, key) -> [마지막 기록 시각, 그 뒤 건너뛴 횟수]
        self._entries: OrderedDict[tuple[str, Hashable], list[float | int]] = OrderedDict()

    def emit(
        self, logger: logging.Logger, event: str, key: Hashable, **fields: object
    ) -> bool:
        """기록했으면 True, 간격 안이라 건너뛰었으면 False."""

        if "suppressed" in fields:
            raise ValueError("suppressed is set by RateLimitedEmitter")
        _validate_event(event, fields)
        now = self._clock()
        slot = (event, key)
        with self._lock:
            entry = self._entries.get(slot)
            if entry is not None and now - entry[0] < self._interval:
                entry[1] = min(int(entry[1]) + 1, _INTEGER_LIMITS["suppressed"])
                return False
            suppressed = 0 if entry is None else int(entry[1])
            self._entries[slot] = [now, 0]
            self._entries.move_to_end(slot)
            while len(self._entries) > self._max_keys:
                self._entries.popitem(last=False)
        if suppressed:
            fields = {**fields, "suppressed": suppressed}
        emit_operational_event(logger, event, **fields)
        return True


def provider_failure_kind(exc: BaseException) -> str:
    """Classify a provider failure without returning exception messages."""

    current: BaseException | None = exc
    visited: set[int] = set()
    adapter_kind = "unknown"
    while current is not None and id(current) not in visited:
        visited.add(id(current))
        if isinstance(current, TimeoutError) or "timeout" in type(current).__name__.lower():
            return "timeout"
        status_code = getattr(current, "status_code", None)
        if status_code == 408:
            return "timeout"
        if status_code == 429:
            return "rate_limited"
        if isinstance(status_code, int) and 500 <= status_code < 600:
            return "provider_5xx"
        if isinstance(status_code, int) and 400 <= status_code < 500:
            return "client_4xx"
        failure_kind = getattr(current, "failure_kind", None)
        if (
            adapter_kind == "unknown"
            and isinstance(failure_kind, str)
            and failure_kind in _ENUM_FIELDS["failureKind"]
        ):
            adapter_kind = failure_kind
        current = current.__cause__
    return adapter_kind


__all__ = [
    "MAX_EVENT_TURN_COUNT",
    "RateLimitedEmitter",
    "emit_operational_event",
    "is_error_code",
    "is_operational_token",
    "provider_failure_kind",
]
