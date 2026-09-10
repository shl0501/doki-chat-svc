import asyncio
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

import relationship_quest_chat.adapters.storage.postgres.generation_recovery as generation_recovery
from relationship_quest_chat.adapters.http.bounded_calls import BoundedCallRunner
from relationship_quest_chat.adapters.http.run_events import create_run_events_router

REFERENCE = dict(
    ownerId="owner",
    runId="run",
    jobId="job",
    attempt=1,
    clientMessageId="message",
    executionMode="inline",
)


def test_recover_auth_bounds_and_ordered_per_item_contract(monkeypatch):
    calls = []

    def recover(engine, refs):
        generation_recovery.validate_references(refs)
        calls.append(refs)
        return [
            dict(reference=ref, runEvent=None, errorCode="GENERATION_NOT_FOUND") for ref in refs
        ]

    monkeypatch.setattr(generation_recovery, "recover_generations", recover)
    runner = BoundedCallRunner(1, max_waiters=1, wait_timeout=0.1)
    app = FastAPI()
    app.include_router(
        create_run_events_router(
            SimpleNamespace(_engine=object()),
            internal_token=lambda: "secret",
            runner=lambda: runner,
        )
    )
    headers = {"X-RQC-Internal-Token": "secret"}
    with TestClient(app) as client:
        try:
            path = "/internal/generations:recover"
            assert client.post(path, json={"references": [REFERENCE]}).status_code == 401
            assert client.post(path, content=b" " * 16385, headers=headers).status_code == 413
            for refs in (
                [],
                [REFERENCE] * 21,
                [REFERENCE, REFERENCE],
                [REFERENCE | {"attempt": True}],
                [REFERENCE | {"executionMode": "unknown"}],
            ):
                assert (
                    client.post(path, json={"references": refs}, headers=headers).status_code == 422
                )
            refs = [REFERENCE, REFERENCE | {"jobId": "other-job"}]
            result = client.post(path, json={"references": refs}, headers=headers)
            assert result.status_code == 200
            assert [item["reference"] for item in result.json()["results"]] == refs
            assert calls == [refs]
        finally:
            asyncio.run(runner.close())


def test_recover_maps_database_deadline_to_bounded_retry(monkeypatch):
    def unavailable(*args):
        raise generation_recovery.RecoveryCapacityUnavailable()

    monkeypatch.setattr(generation_recovery, "recover_generations", unavailable)
    runner = BoundedCallRunner(1, max_waiters=1, wait_timeout=0.1)
    app = FastAPI()
    app.include_router(
        create_run_events_router(
            SimpleNamespace(_engine=object()), internal_token=lambda: "secret", runner=runner
        )
    )
    try:
        response = TestClient(app).post(
            "/internal/generations:recover",
            json={"references": [REFERENCE]},
            headers={"X-RQC-Internal-Token": "secret"},
        )
        assert response.status_code == 503
    finally:
        asyncio.run(runner.close())
