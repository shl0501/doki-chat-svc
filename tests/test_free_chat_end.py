"""통화 끊기(`/end`)와 정산 가드 — 게이트 유무가 두 명령을 갈라놓는다."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from relationship_quest_chat.adapters.http import app as app_module
from relationship_quest_chat.application.errors import BadRequest
from tests.free_chat_contracts import (
    PARK_SERA_CH1_UID,
    PARK_SERA_CHARACTER_UID,
    PARK_SERA_VIDEO_CALL_UID,
)
from tests.support.free_chat_journey import (
    completed_park_sera_playthrough,
    free_chat_store,
)
from tests.test_poc_live_generation import ScriptedPipeline, StubDialogue

U = "oauth-user"


def test_finalize_is_refused_on_a_free_chat_run() -> None:
    store = free_chat_store()
    completed_park_sera_playthrough(store, U)
    run = store.resume_or_create_session(
        PARK_SERA_CHARACTER_UID,
        PARK_SERA_VIDEO_CALL_UID,
        user_id=U,
        idempotency_key="c",
    )
    with pytest.raises(BadRequest, match="no settlement"):
        store.finalize(run["runId"], user_id=U, client_action_id="f")


def test_end_is_refused_on_a_gated_run() -> None:
    """ch3는 선행 PASS가 필요하므로 게이트 있는 run은 ch1로 연다."""

    store = free_chat_store()
    run = store.resume_or_create_session(
        PARK_SERA_CHARACTER_UID,
        PARK_SERA_CH1_UID,
        user_id=U,
        idempotency_key="c1",
    )
    with pytest.raises(BadRequest, match="requires /finalize"):
        store.end(run["runId"], user_id=U, client_action_id="h")


def test_http_end_route_returns_the_completed_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = free_chat_store()
    completed_park_sera_playthrough(store, U)
    store._pipeline_factory.pipeline = ScriptedPipeline(
        dialogue_script=[StubDialogue("세라")]
    )
    run = store.resume_or_create_session(
        PARK_SERA_CHARACTER_UID,
        PARK_SERA_VIDEO_CALL_UID,
        user_id=U,
        idempotency_key="http-call",
    )
    store.send_message(run["runId"], "여보세요", user_id=U)

    monkeypatch.setenv("RQC_ENV", "development")
    monkeypatch.setenv("RQC_AUTH_MODE", "local")
    monkeypatch.setattr(app_module, "_store", store)
    client = TestClient(app_module.app)
    headers = {"X-User-Id": U}

    response = client.post(
        f"/v1/runs/{run['runId']}/end",
        json={"clientActionId": "h1"},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["chapter"]["status"] == "COMPLETED"
    assert body["settlement"] is None

    replay = client.post(
        f"/v1/runs/{run['runId']}/end",
        json={"clientActionId": "h1"},
        headers=headers,
    )
    assert replay.status_code == 200
    assert replay.json()["chapter"]["status"] == "COMPLETED"

    missing_body = client.post(f"/v1/runs/{run['runId']}/end", headers=headers)
    assert missing_body.status_code == 422


def test_http_end_refuses_a_gated_run_with_400(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = free_chat_store()
    run = store.resume_or_create_session(
        PARK_SERA_CHARACTER_UID,
        PARK_SERA_CH1_UID,
        user_id=U,
        idempotency_key="http-ch1",
    )

    monkeypatch.setenv("RQC_ENV", "development")
    monkeypatch.setenv("RQC_AUTH_MODE", "local")
    monkeypatch.setattr(app_module, "_store", store)
    client = TestClient(app_module.app)

    response = client.post(
        f"/v1/runs/{run['runId']}/end",
        json={"clientActionId": "h1"},
        headers={"X-User-Id": U},
    )
    assert response.status_code == 400
    assert response.json()["detail"]["error"]["code"] == "BAD_REQUEST"
