import asyncio

from fastapi import FastAPI
from fastapi.testclient import TestClient


def test_every_internal_run_event_route_requires_the_app_token_gate():
    """A new internal route must be added to the app's auth set, not only the router."""
    from relationship_quest_chat.adapters.http import app as http_app
    from relationship_quest_chat.adapters.http.bounded_calls import BoundedCallRunner
    from relationship_quest_chat.adapters.http.run_events import create_run_events_router

    class Store:
        def claim(self, *, limit):
            return ()

    router = create_run_events_router(
        Store(),
        internal_token=lambda: "secret",
        runner=BoundedCallRunner(1, max_waiters=1, wait_timeout=0.1),
    )
    declared = {
        route.path
        for route in router.routes
        if getattr(route, "path", "").startswith("/internal/run-events")
    }
    assert declared, "internal run-event routes must be registered"
    for path in declared:
        assert http_app._requires_lifecycle_internal_auth(path), path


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


def test_resolve_validates_batch_without_database_access():
    from types import SimpleNamespace

    from relationship_quest_chat.adapters.http.bounded_calls import BoundedCallRunner
    from relationship_quest_chat.adapters.http.run_events import create_run_events_router

    class ForbiddenEngine:
        def connect(self):
            raise AssertionError("invalid reference reached DB")

    runner = BoundedCallRunner(1, max_waiters=1, wait_timeout=0.1)
    app = FastAPI()
    app.include_router(
        create_run_events_router(
            SimpleNamespace(_engine=ForbiddenEngine()),
            internal_token=lambda: "secret",
            runner=lambda: runner,
        )
    )
    client = TestClient(app)
    headers = {"X-RQC-Internal-Token": "secret"}
    ref = dict(ownerId="owner", runId="run", jobId="job", attempt=1, terminalEventId="1")
    try:
        for body in (
            {"references": []},
            {"references": [ref] * 21},
            {"references": [ref, ref]},
            {"references": [ref | {"terminalEventId": str(2**63)}]},
            {"references": [ref | {"attempt": True}]},
        ):
            assert (
                client.post("/internal/run-events:resolve", json=body, headers=headers).status_code
                == 422
            )
    finally:
        asyncio.run(runner.close())
