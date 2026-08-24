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
            "test",
            **{field: "secret"},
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
