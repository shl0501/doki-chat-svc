import asyncio

from fastapi import FastAPI
from fastapi.testclient import TestClient


def test_internal_feed_rejects_auth_and_invalid_input_before_store():
    from relationship_quest_chat.adapters.http.bounded_calls import BoundedCallRunner
    from relationship_quest_chat.adapters.http.run_events import create_run_events_router

    class Store:
        def claim(self, *, limit):
            return ()

    runner = BoundedCallRunner(1, max_waiters=1, wait_timeout=0.1)
    app = FastAPI()
    app.include_router(
        create_run_events_router(Store(), internal_token=lambda: "secret", runner=runner)
    )
    client = TestClient(app)
    try:
        assert client.post("/internal/run-events:claim", json={}).status_code == 401
        headers = {"X-RQC-Internal-Token": "secret"}
        assert (
            client.post(
                "/internal/run-events:claim", json={"limit": 21}, headers=headers
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/internal/run-events:claim", json={"limit": True}, headers=headers
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/internal/run-events:claim", content=b" " * 5000, headers=headers
            ).status_code
            == 413
        )
        assert client.post("/internal/run-events:claim", json={}, headers=headers).json() == {
            "events": []
        }
    finally:
        asyncio.run(runner.close())
