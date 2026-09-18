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

import pytest

from relationship_quest_chat.adapters.http.service import RunStore
from tests.support.content import (
    OTHER_ACTIVE_CH1_UID,
    OTHER_ACTIVE_CHARACTER_UID,
)
from tests.support.http_app import LOCAL_ENV, install_app
from tests.support.scripted_pipeline import ScriptedPipeline, ScriptedPipelineFactory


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


def test_send_message_does_not_create_a_generation_job(monkeypatch: pytest.MonkeyPatch) -> None:
    """집을 프로세스가 없는 잡을 만들지 않는다.

    generation-worker가 사라진 뒤 `WORKER`/`PENDING` 잡은 아무도 집지 않는다. 그 행은
    쌓이기만 하는 데서 그치지 않고 run을 막는다 — `PENDING`이 활성 상태라 살아 있는
    inline `POST /messages:stream` 경로가 같은 run에서 `GenerationInProgress`로 막힌다.
    """

    store = RunStore(pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()))
    store.create(
        character_uid=OTHER_ACTIVE_CHARACTER_UID,
        chapter_uid=OTHER_ACTIVE_CH1_UID,
        run_id="run_1",
        user_id="user_1",
    )
    client = install_app(monkeypatch, store=store, env=LOCAL_ENV)

    response = client.post(
        "/v1/runs/run_1/messages",
        json={"clientMessageId": "cm-no-job", "userMessage": "안녕"},
        headers={"X-User-Id": "user_1"},
    )

    assert response.status_code == 202
    assert store._repository.generation_jobs_for("run_1") == ()
