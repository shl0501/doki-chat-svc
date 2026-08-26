"""`adapters.http.app` must not read the provider API key/`.env` at import time.

`_store = RunStore(pipeline_factory=...)` is a module-level statement, so a
factory that eagerly builds
`PipelineFactory(EnvRoleClientFactory(content_source), content_source=content_source)`
there would construct the factory at import time. `_LazyPipelineFactory` defers
that construction to the store's first actual use; `EnvRoleClientFactory.clients_for`
still reads the API key only when a pipeline is assembled.
"""

from __future__ import annotations

import importlib
import sys

from fastapi.testclient import TestClient

from relationship_quest_chat.adapters.http import app as app_module


class _FakeDraftHub:
    def __init__(self) -> None:
        self.start_calls = 0
        self.stop_calls = 0

    async def start(self) -> None:
        self.start_calls += 1

    async def stop(self) -> None:
        self.stop_calls += 1

def test_importing_app_module_does_not_require_gemini_api_key(monkeypatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    sys.modules.pop("relationship_quest_chat.adapters.http.app", None)

    module = importlib.import_module("relationship_quest_chat.adapters.http.app")

    assert module.app is not None
    assert module._store is not None
    # The strongest honest assertion: not just "import didn't raise" (which could
    # pass by accident), but the wrapped real factory was never constructed —
    # `EnvRoleClientFactory.clients_for()` was never called, so the provider API
    # key was never read.
    assert module._store._pipeline_factory._factory is None


def test_app_lifespan_starts_and_stops_the_draft_hub_once(monkeypatch) -> None:
    hub = _FakeDraftHub()
    monkeypatch.setattr(app_module, "_draft_stream_hub", hub)

    with TestClient(app_module.app) as lifespan_client:
        assert lifespan_client.get("/live").status_code == 200
        assert hub.start_calls == 1

    assert hub.stop_calls == 1
