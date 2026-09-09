from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

import relationship_quest_chat.adapters.http.app as app_module
from relationship_quest_chat.domain.turn_output import GenerationExecutionMode
from relationship_quest_chat.ports.chapter_run_repository import (
    CanonicalReadCapacityExceeded,
    CanonicalReadDeadlineExceeded,
    CanonicalResultsConflict,
    CanonicalResultsTooLarge,
    CanonicalResultsUnavailable,
)


def _request_reference(**changes):
    reference = {
        "runId": "run-1",
        "clientMessageId": "message-1",
        "generationJobId": "job-1",
        "attempt": 1,
        "terminalEventId": 42,
        "executionMode": "worker",
    }
    reference.update(changes)
    return reference


def _result_body():
    return {
        "runId": "run-1",
        "clientMessageId": "message-1",
        "generationJobId": "job-1",
        "turnNo": 1,
        "attempt": 1,
        "executionMode": "worker",
        "status": "ready",
        "userMessage": "안녕😀",
        "terminal": {
            "eventId": 42,
            "eventType": "output_ready",
            "occurredAt": "2026-09-09T00:00:00+00:00",
            "data": {"attempt": 1, "segments": []},
        },
    }


class _Store:
    def __init__(self, outcome=None) -> None:
        self.calls = []
        self.outcome = (_result_body(),) if outcome is None else outcome

    def canonical_generation_results(self, references, *, user_id, deadline_monotonic):
        self.calls.append((references, user_id, deadline_monotonic))
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return self.outcome


@pytest.fixture()
def batch_client(monkeypatch):
    monkeypatch.setenv("RQC_ENV", "production")
    monkeypatch.setenv("RQC_AUTH_MODE", "trusted-header")
    monkeypatch.setenv("RQC_INTERNAL_AUTH_TOKEN", "internal-secret")
    store = _Store()
    monkeypatch.setattr(app_module, "_store", store)
    return TestClient(app_module.app), store


def _headers():
    return {"X-User-Id": "owner", "X-RQC-Internal-Token": "internal-secret"}


def test_batch_endpoint_returns_compact_utf8_canonical_results(batch_client) -> None:
    client, store = batch_client

    response = client.post(
        "/v1/generation-results:batchGet",
        json={"references": [_request_reference()]},
        headers=_headers(),
    )

    assert response.status_code == 200
    assert response.json() == {"results": [_result_body()]}
    assert b"\\ud83d" not in response.content
    assert store.calls[0][1] == "owner"
    assert store.calls[0][0][0].execution_mode is GenerationExecutionMode.WORKER


@pytest.mark.parametrize(
    "payload",
    [
        b"not-json",
        json.dumps({"references": []}).encode(),
        json.dumps({"references": [_request_reference(attempt=True)]}).encode(),
        json.dumps({"references": [_request_reference(terminalEventId=True)]}).encode(),
        json.dumps({"references": [_request_reference(extra="forbidden")]}).encode(),
        json.dumps({"references": [_request_reference()], "userId": "intruder"}).encode(),
        json.dumps({"references": [_request_reference(), _request_reference()]}).encode(),
    ],
)
def test_batch_endpoint_rejects_malformed_body_before_repository(batch_client, payload) -> None:
    client, store = batch_client

    response = client.post(
        "/v1/generation-results:batchGet",
        content=payload,
        headers={**_headers(), "Content-Type": "application/json"},
    )

    assert response.status_code == 422
    assert store.calls == []


def test_batch_endpoint_rejects_chunked_body_over_64k_before_repository(batch_client) -> None:
    client, store = batch_client

    response = client.post(
        "/v1/generation-results:batchGet",
        content=(chunk for chunk in (b'{"references":["', b"x" * (64 * 1024), b'"]}')),
        headers=_headers(),
    )

    assert response.status_code == 413
    assert store.calls == []


def test_batch_endpoint_accepts_valid_chunked_body_without_content_length(batch_client) -> None:
    client, store = batch_client
    encoded = json.dumps({"references": [_request_reference()]}).encode()

    response = client.post(
        "/v1/generation-results:batchGet",
        content=(chunk for chunk in (encoded[:10], encoded[10:])),
        headers=_headers(),
    )

    assert response.status_code == 200
    assert len(store.calls) == 1


def test_batch_endpoint_rejects_false_content_length_before_repository(batch_client) -> None:
    client, store = batch_client

    response = client.post(
        "/v1/generation-results:batchGet",
        content=json.dumps({"references": [_request_reference()]}),
        headers={**_headers(), "Content-Length": "false"},
    )

    assert response.status_code == 422
    assert store.calls == []


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"X-User-Id": "owner"},
        {"X-RQC-Internal-Token": "internal-secret"},
    ],
)
def test_batch_endpoint_authenticates_before_repository(batch_client, headers) -> None:
    client, store = batch_client

    response = client.post(
        "/v1/generation-results:batchGet",
        json={"references": [_request_reference()]},
        headers=headers,
    )

    assert response.status_code == 401
    assert store.calls == []


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (CanonicalResultsUnavailable("hidden"), 404),
        (CanonicalResultsConflict("private mismatch"), 409),
        (CanonicalResultsTooLarge("private payload"), 413),
        (CanonicalReadCapacityExceeded("private database"), 503),
        (CanonicalReadDeadlineExceeded("private deadline"), 503),
    ],
)
def test_batch_endpoint_maps_typed_failures_without_private_details(
    batch_client, monkeypatch, error, status
) -> None:
    client, _store = batch_client
    store = _Store(error)
    monkeypatch.setattr(app_module, "_store", store)

    response = client.post(
        "/v1/generation-results:batchGet",
        json={"references": [_request_reference()]},
        headers=_headers(),
    )

    assert response.status_code == status
    assert "private" not in response.text
    assert "hidden" not in response.text
