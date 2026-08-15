"""`adapters.http.app` must not read the provider API key/`.env` at import time.

`_store = PocRunStore(pipeline_factory=...)` is a module-level statement, so a
factory that eagerly builds
`PipelineFactory(EnvRoleClientFactory(content_source), content_source=content_source)`
there would construct the factory at import time. `_LazyPipelineFactory` defers
that construction to the store's first actual use; `EnvRoleClientFactory.clients_for`
still reads the API key only when a pipeline is assembled.
"""

from __future__ import annotations

import importlib
import sys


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
