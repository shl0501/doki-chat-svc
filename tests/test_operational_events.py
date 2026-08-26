from __future__ import annotations

import json
import logging

import pytest

from relationship_quest_chat.operations.events import (
    emit_operational_event,
    provider_failure_kind,
)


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
