from __future__ import annotations

import json
import logging

import pytest

from relationship_quest_chat.operations.events import (
    RateLimitedEmitter,
    emit_operational_event,
    provider_failure_kind,
)
from relationship_quest_chat.ports.author import AuthorClientError


class _StatusFailure(RuntimeError):
    def __init__(self, status_code: int, secret: str = "provider-secret") -> None:
        super().__init__(secret)
        self.status_code = status_code


def test_operational_event_emits_only_the_bounded_json_contract(
    caplog: pytest.LogCaptureFixture,
) -> None:
    logger = logging.getLogger("tests.operational-events")

    with caplog.at_level(logging.INFO, logger=logger.name):
        emit_operational_event(
            logger,
            "generation.completed",
            role="generation",
            latencyMs=12,
            runId="run-1",
            jobId="job-1",
        )

    assert json.loads(caplog.records[-1].message) == {
        "schemaVersion": "rqc-ops-event-v1",
        "event": "generation.completed",
        "role": "generation",
        "latencyMs": 12,
        "runId": "run-1",
        "jobId": "job-1",
    }


def test_provider_completed_accepts_bounded_native_stream_telemetry(
    caplog: pytest.LogCaptureFixture,
) -> None:
    logger = logging.getLogger("tests.provider-telemetry")

    with caplog.at_level(logging.INFO, logger=logger.name):
        emit_operational_event(
            logger,
            "provider.completed",
            role="generation",
            provider="google-gemini",
            endpoint="generate-content",
            latencyMs=1164,
            ttftMs=975,
            chunkCount=3,
        )

    payload = json.loads(caplog.records[-1].message)
    assert payload["provider"] == "google-gemini"
    assert payload["endpoint"] == "generate-content"
    assert payload["ttftMs"] == 975
    assert payload["chunkCount"] == 3
    assert "text" not in payload


def test_chapter_finalized_carries_only_the_stored_settlement_decision(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """정산 전용 finalize의 유일한 운영 이벤트 — 결정 자체만 담는다.

    outcome/reasonCodes/cutoffTurn은 저장된 settlement에서 그대로 읽는 값이라
    대사·evidence·프롬프트가 섞일 자리가 없다. 이 경로는 provider를 부르지 않으므로
    생성 계열 필드도 붙지 않는다.
    """

    logger = logging.getLogger("tests.operational-events")

    with caplog.at_level(logging.INFO, logger=logger.name):
        emit_operational_event(
            logger,
            "chapter.finalized",
            runId="run-1",
            outcome="PASS",
            reasonCodes=["READY_TO_ADVANCE", "PREREQUISITE_DISCLOSED"],
            cutoffTurn=10,
        )

    assert json.loads(caplog.records[-1].message) == {
        "schemaVersion": "rqc-ops-event-v1",
        "event": "chapter.finalized",
        "runId": "run-1",
        "outcome": "PASS",
        "reasonCodes": ["READY_TO_ADVANCE", "PREREQUISITE_DISCLOSED"],
        "cutoffTurn": 10,
    }


def test_chapter_finalized_accepts_an_empty_reason_code_list(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """사유 코드가 하나도 없는 정산 계약도 있다 — 빈 배열은 유효한 값이다."""

    logger = logging.getLogger("tests.operational-events")

    with caplog.at_level(logging.INFO, logger=logger.name):
        emit_operational_event(logger, "chapter.finalized", reasonCodes=[])

    assert json.loads(caplog.records[-1].message)["reasonCodes"] == []


@pytest.mark.parametrize(
    "value",
    [
        "READY_TO_ADVANCE",
        ["lowercase reason"],
        ["OK", "private user text"],
        [b"READY"],
        ["R" * 65],
        ["CODE"] * 17,
    ],
)
def test_chapter_finalized_rejects_unbounded_or_non_code_reason_lists(
    value: object,
) -> None:
    """사유 코드 배열은 갯수도 모양도 묶여 있다 — 자유 텍스트가 샐 유일한 통로다."""

    with pytest.raises(ValueError, match="operational event"):
        emit_operational_event(
            logging.getLogger("tests.operational-events"),
            "chapter.finalized",
            reasonCodes=value,
        )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("provider", "google gemini"),
        ("provider", "p" * 129),
        ("endpoint", "generate content"),
        ("endpoint", "e" * 129),
        ("ttftMs", -1),
        ("chunkCount", 1_000_001),
    ],
)
def test_operational_event_rejects_unbounded_native_stream_telemetry(
    field: str,
    value: object,
) -> None:
    with pytest.raises(ValueError, match="operational event"):
        emit_operational_event(
            logging.getLogger("tests.provider-telemetry"),
            "provider.completed",
            role="generation",
            **{field: value},
        )


@pytest.mark.parametrize("method", ["CONNECT", "OTHER"])
def test_operational_event_accepts_bounded_http_method_categories(
    method: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    logger = logging.getLogger("tests.operational-events")

    with caplog.at_level(logging.INFO, logger=logger.name):
        emit_operational_event(
            logger,
            "http.request.completed",
            role="api",
            route="<unmatched>",
            method=method,
            statusClass="4xx",
            latencyMs=0,
        )

    assert json.loads(caplog.records[-1].message)["method"] == method


@pytest.mark.parametrize(
    ("event", "fields"),
    [
        (
            "generation.draft.first_published",
            {"role": "generation", "jobId": "gen_1", "latencyMs": 12},
        ),
        (
            "generation.draft.first_yielded",
            {
                "role": "api",
                "jobId": "gen_1",
                "latencyMs": 44,
                "transportLatencyMs": 3,
            },
        ),
        (
            "generation.draft.publish_failed",
            {"role": "generation", "jobId": "gen_1", "reasonCode": "PUBLISH_FAILED"},
        ),
        (
            "generation.draft.stream_gap",
            {"role": "api", "jobId": "gen_1", "reasonCode": "QUEUE_OVERFLOW"},
        ),
        (
            "generation.draft.listener_connected",
            {"role": "api", "recovered": 1},
        ),
    ],
)
def test_draft_operational_events_accept_only_bounded_fields(
    event: str,
    fields: dict[str, object],
    caplog: pytest.LogCaptureFixture,
) -> None:
    logger = logging.getLogger("tests.operational-events")

    with caplog.at_level(logging.INFO, logger=logger.name):
        emit_operational_event(logger, event, **fields)

    payload = json.loads(caplog.records[-1].message)
    assert payload["event"] == event
    assert payload["schemaVersion"] == "rqc-ops-event-v1"


def test_draft_operational_event_rejects_generated_text() -> None:
    with pytest.raises(ValueError, match="field"):
        emit_operational_event(
            logging.getLogger("tests.operational-events"),
            "generation.draft.first_yielded",
            role="api",
            generatedText="private delta",
        )


@pytest.mark.parametrize(
    ("event", "fields"),
    [
        ("generation.admission", {"active": 2, "waiters": 1, "rejections": 3}),
        ("generation.accepted", {"executionMode": "inline", "attempt": 2}),
        ("generation.replayed", {"executionMode": "inline", "resolution": "ready"}),
        ("generation.lease_renewal_failed", {"executionMode": "inline", "attempt": 1}),
        ("generation.lease_renewal_failed", {"executionMode": "process_owned", "attempt": 1}),
        ("generation.disconnect_cancelled", {"executionMode": "inline", "attempt": 1}),
        ("generation.execution_cancelled", {"executionMode": "process_owned", "attempt": 1}),
        ("generation.provider_closed", {"executionMode": "inline", "latencyMs": 4}),
        ("generation.commit", {"executionMode": "inline", "latencyMs": 8}),
        ("generation.commit_race", {"executionMode": "inline", "resolution": "output_ready"}),
        ("assessment.backlog_rejected", {"depth": 2}),
        ("turn_result_delivery.lease_recovered", {"recovered": 1}),
        (
            "turn_result_delivery.queue",
            {
                "pending": 4,
                "readyLanes": 2,
                "activeLanes": 1,
                "oldestPendingSeconds": 12.5,
                "oldestBlockedLaneSeconds": 7.25,
            },
        ),
        (
            "turn_result_delivery.retry",
            {"attempt": 2, "latencyMs": 7, "statusClass": "5xx", "resolution": "retry"},
        ),
        (
            "turn_result_delivery.delivered",
            {"attempt": 1, "latencyMs": 5, "statusClass": "2xx", "resolution": "applied"},
        ),
        (
            "turn_result_delivery.dead_letter",
            {
                "attempt": 3,
                "latencyMs": 9,
                "statusClass": "4xx",
                "resolution": "dead_letter",
            },
        ),
    ],
)
def test_chat_svc_observability_events_accept_only_bounded_dimensions(
    event: str,
    fields: dict[str, object],
    caplog: pytest.LogCaptureFixture,
) -> None:
    logger = logging.getLogger("tests.chat-svc-observability")
    with caplog.at_level(logging.INFO, logger=logger.name):
        emit_operational_event(logger, event, **fields)
    assert json.loads(caplog.records[-1].message) == {
        "schemaVersion": "rqc-ops-event-v1",
        "event": event,
        **fields,
    }


@pytest.mark.parametrize(
    "field",
    ["message", "draft", "dialogue", "providerBody", "token", "secret"],
)
def test_chat_svc_observability_rejects_text_and_secret_fields(field: str) -> None:
    with pytest.raises(ValueError, match="field"):
        emit_operational_event(
            logging.getLogger("tests.chat-svc-observability"),
            "generation.accepted",
            executionMode="inline",
            **{field: "private payload"},
        )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("readyLanes", -1),
        ("readyLanes", 10_001),
        ("activeLanes", -1),
        ("activeLanes", 10_001),
        ("oldestBlockedLaneSeconds", -0.1),
        ("oldestBlockedLaneSeconds", float("inf")),
    ],
)
def test_turn_result_queue_rejects_unbounded_dimensions(field: str, value: object) -> None:
    with pytest.raises(ValueError, match="operational event"):
        emit_operational_event(
            logging.getLogger("tests.chat-svc-observability"),
            "turn_result_delivery.queue",
            **{field: value},
        )


@pytest.mark.parametrize(
    "field",
    [
        "userText",
        "generatedText",
        "prompt",
        "apiKey",
        "matchedText",
        "exception",
        "arbitrary",
    ],
)
def test_operational_event_rejects_every_non_allow_listed_field(field: str) -> None:
    with pytest.raises(ValueError, match="operational event field"):
        emit_operational_event(
            logging.getLogger("tests.operational-events"),
            "generation.completed",
            **{field: "secret"},
        )


@pytest.mark.parametrize(
    ("event", "fields"),
    [
        ("arbitrary.event", {"role": "generation"}),
        ("generation.completed\nsecret", {"role": "generation"}),
        ("generation.completed", {"role": "arbitrary"}),
        ("generation.completed", {"role": ["generation"]}),
        ("generation.completed", {"runId": "private user text"}),
        ("generation.completed", {"runId": "r" * 129}),
        ("generation.completed", {"latencyMs": -1}),
        ("generation.completed", {"latencyMs": True}),
        ("generation.draft.first_yielded", {"transportLatencyMs": 86_400_001}),
        ("generation.claimed", {"inFlight": 10_001}),
        ("worker.backlog", {"oldestPendingSeconds": -0.1}),
        ("safety.decision", {"reasonCode": "lowercase reason"}),
        ("safety.decision", {"policyRevision": "revision with spaces"}),
        ("http.request.completed", {"method": "CUSTOM"}),
        ("http.request.completed", {"statusClass": "200"}),
        ("http.request.completed", {"route": "/" + "r" * 160}),
    ],
)
def test_operational_event_rejects_unknown_unbounded_or_non_scalar_values(
    event: str,
    fields: dict[str, object],
) -> None:
    with pytest.raises(ValueError, match="operational event"):
        emit_operational_event(
            logging.getLogger("tests.operational-events"),
            event,
            **fields,
        )


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        (TimeoutError("timeout-secret"), "timeout"),
        (_StatusFailure(429), "rate_limited"),
        (_StatusFailure(503), "provider_5xx"),
        (_StatusFailure(401), "client_4xx"),
        (RuntimeError("unknown-secret"), "unknown"),
    ],
)
def test_provider_failure_kind_returns_only_bounded_categories(
    failure: BaseException,
    expected: str,
) -> None:
    assert provider_failure_kind(failure) == expected


def test_provider_failure_kind_walks_causes_without_returning_exception_text() -> None:
    outer = RuntimeError("outer-secret")
    outer.__cause__ = _StatusFailure(429, "inner-secret")

    result = provider_failure_kind(outer)

    assert result == "rate_limited"
    assert "secret" not in result


def test_provider_failure_kind_preserves_only_bounded_adapter_classification() -> None:
    classified = AuthorClientError("private transport detail", failure_kind="transport")
    unbounded = AuthorClientError("private transport detail", failure_kind="private-detail")

    assert provider_failure_kind(classified) == "transport"
    assert provider_failure_kind(unbounded) == "unknown"


@pytest.mark.parametrize(
    "cause, expected",
    [(_StatusFailure(429), "rate_limited"), (TimeoutError(), "timeout")],
)
def test_adapter_classification_does_not_hide_specific_caused_failure(cause, expected):
    wrapped = AuthorClientError("private transport detail", failure_kind="transport")
    wrapped.__cause__ = cause
    assert provider_failure_kind(wrapped) == expected


@pytest.mark.parametrize("invalid", [[], {}, None])
def test_provider_failure_kind_ignores_non_string_adapter_metadata(invalid):
    error = RuntimeError("private detail")
    error.failure_kind = invalid
    assert provider_failure_kind(error) == "unknown"


def test_projection_gap_stuck_event_accepts_only_bounded_gap_fields(
    caplog: pytest.LogCaptureFixture,
) -> None:
    logger = logging.getLogger("tests.operational-events")
    with caplog.at_level(logging.INFO, logger=logger.name):
        emit_operational_event(
            logger,
            "assessment.projection_gap_stuck",
            role="assessment",
            runId="run-1",
            turnNo=5,
            gapStreak=120,
            gapSeconds=1800.5,
        )
    assert json.loads(caplog.records[-1].message)["gapSeconds"] == 1800.5
    for field, value in (
        ("gapStreak", -1),
        ("gapStreak", 1_000_001),
        ("gapStreak", True),
        ("gapSeconds", 31_536_001),
        ("gapSeconds", float("nan")),
        ("gapSeconds", "1800"),
    ):
        with pytest.raises(ValueError):
            emit_operational_event(
                logger, "assessment.projection_gap_stuck", role="assessment", **{field: value}
            )


_UID = "c6fca6ba-406f-4ec2-a3dd-9677f7215dfe"


def test_error_mapped_accepts_only_bounded_cause_fields(
    caplog: pytest.LogCaptureFixture,
) -> None:
    logger = logging.getLogger("tests.error-mapped")
    fields = {
        "httpStatus": 500,
        "errorCode": "CONTENT_RELEASE_INVALID",
        "exceptionType": "ContentReleaseInvalid",
        "route": "/v1/me/characters/{characterUid}/chapters/{chapterUid}/session",
        "requestId": "req-1",
        "characterUid": _UID,
        "chapterUid": _UID,
        "locale": "ko",
        "releaseId": "release-" + "0" * 32,
    }

    with caplog.at_level(logging.INFO, logger=logger.name):
        emit_operational_event(logger, "http.error_mapped", **fields)

    assert json.loads(caplog.records[-1].message) == {
        "schemaVersion": "rqc-ops-event-v1",
        "event": "http.error_mapped",
        **fields,
    }


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("httpStatus", 200),
        ("httpStatus", 600),
        ("httpStatus", True),
        ("httpStatus", "500"),
        ("errorCode", "content_release_invalid"),
        ("errorCode", "X"),
        ("errorCode", "A" * 65),
        ("errorCode", "BAD CODE"),
        ("exceptionType", "Not An Identifier"),
        ("exceptionType", "E" * 65),
        ("exceptionType", "recommendation role differs from chapter pin"),
        ("characterUid", "not-a-uuid"),
        ("characterUid", _UID.upper()),
        ("chapterUid", "c6fca6ba406f4ec2a3dd9677f7215dfe"),
        ("locale", "fr"),
        ("locale", "KO"),
        ("releaseId", "release-plan"),
        ("releaseId", "release-" + "g" * 32),
    ],
)
def test_error_mapped_rejects_free_text_in_cause_fields(field: str, value: object) -> None:
    with pytest.raises(ValueError, match="operational event"):
        emit_operational_event(
            logging.getLogger("tests.error-mapped"),
            "http.error_mapped",
            **{field: value},
        )


class _Clock:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


def _payloads(caplog: pytest.LogCaptureFixture) -> list[dict[str, object]]:
    return [json.loads(record.message) for record in caplog.records]


def test_rate_limited_emitter_writes_once_per_interval_and_reports_skips(
    caplog: pytest.LogCaptureFixture,
) -> None:
    logger = logging.getLogger("tests.rate-limited")
    clock = _Clock()
    emitter = RateLimitedEmitter(60, clock=clock)

    with caplog.at_level(logging.INFO, logger=logger.name):
        assert emitter.emit(logger, "assessment.projected", "run-1", runId="run-1", turnNo=1)
        clock.now += 10
        assert not emitter.emit(logger, "assessment.projected", "run-1", runId="run-1", turnNo=2)
        clock.now += 10
        assert not emitter.emit(logger, "assessment.projected", "run-1", runId="run-1", turnNo=3)
        # 다른 키는 따로 센다.
        assert emitter.emit(logger, "assessment.projected", "run-2", runId="run-2", turnNo=1)
        clock.now += 40
        assert emitter.emit(logger, "assessment.projected", "run-1", runId="run-1", turnNo=4)
        clock.now += 60
        assert emitter.emit(logger, "assessment.projected", "run-1", runId="run-1", turnNo=5)

    assert [(p["runId"], p["turnNo"], p.get("suppressed")) for p in _payloads(caplog)] == [
        ("run-1", 1, None),
        ("run-2", 1, None),
        ("run-1", 4, 2),
        ("run-1", 5, None),
    ]


def test_rate_limited_emitter_keys_by_event_and_key() -> None:
    logger = logging.getLogger("tests.rate-limited")
    emitter = RateLimitedEmitter(60, clock=_Clock())

    assert emitter.emit(logger, "assessment.projected", "run-1", runId="run-1")
    assert emitter.emit(logger, "assessment.projection_retry", "run-1", runId="run-1")
    assert not emitter.emit(logger, "assessment.projected", "run-1", runId="run-1")


def test_rate_limited_emitter_forgets_the_least_recent_key_beyond_its_bound(
    caplog: pytest.LogCaptureFixture,
) -> None:
    logger = logging.getLogger("tests.rate-limited")
    clock = _Clock()
    emitter = RateLimitedEmitter(60, max_keys=2, clock=clock)

    with caplog.at_level(logging.INFO, logger=logger.name):
        emitter.emit(logger, "assessment.projected", "run-1", runId="run-1")
        assert not emitter.emit(logger, "assessment.projected", "run-1", runId="run-1")
        emitter.emit(logger, "assessment.projected", "run-2", runId="run-2")
        emitter.emit(logger, "assessment.projected", "run-3", runId="run-3")
        # run-1은 밀려나 잊혔으므로 간격 안이어도 바로 기록되고, 잊힌 건너뜀은 싣지 않는다.
        assert emitter.emit(logger, "assessment.projected", "run-1", runId="run-1")

    assert [(p["runId"], p.get("suppressed")) for p in _payloads(caplog)] == [
        ("run-1", None),
        ("run-2", None),
        ("run-3", None),
        ("run-1", None),
    ]


def test_rate_limited_emitter_validates_even_when_it_would_skip() -> None:
    logger = logging.getLogger("tests.rate-limited")
    emitter = RateLimitedEmitter(60, clock=_Clock())
    emitter.emit(logger, "assessment.projected", "run-1", runId="run-1")

    with pytest.raises(ValueError, match="operational event"):
        emitter.emit(logger, "assessment.projected", "run-1", userText="secret")
    with pytest.raises(ValueError, match="operational event"):
        emitter.emit(logger, "arbitrary.event", "run-1")
    with pytest.raises(ValueError, match="suppressed"):
        emitter.emit(logger, "assessment.projected", "run-2", suppressed=3)


@pytest.mark.parametrize(
    ("interval", "max_keys"),
    [(0, 10), (-1, 10), (float("inf"), 10), (True, 10), (60, 0), (60, True)],
)
def test_rate_limited_emitter_rejects_unbounded_configuration(
    interval: float, max_keys: int
) -> None:
    with pytest.raises(ValueError):
        RateLimitedEmitter(interval, max_keys)

