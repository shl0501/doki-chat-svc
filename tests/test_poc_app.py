"""`poc_api.app` must not read the provider API key/`.env` at import time.

`_store = PocRunStore(pipeline_factory=...)` is a module-level statement, so a
factory that eagerly builds `PocPipelineFactory(build_role_clients(content_source))`
there would execute `build_role_clients()` — and therefore require the API key — on
every `import relationship_quest_chat.poc_api.app`, including under `uvicorn`
boot and this test suite's own collection. `_LazyPipelineFactory` defers that
construction to the store's first actual use.
"""

from __future__ import annotations

import importlib
import sys


def test_importing_app_module_does_not_require_gemini_api_key(monkeypatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    sys.modules.pop("relationship_quest_chat.poc_api.app", None)

    module = importlib.import_module("relationship_quest_chat.poc_api.app")

    assert module.app is not None
    assert module._store is not None
    # The strongest honest assertion: not just "import didn't raise" (which could
    # pass by accident), but the wrapped real factory was never constructed —
    # `build_role_clients()` was never called, so the provider API key was never read.
    assert module._store._pipeline_factory._factory is None
