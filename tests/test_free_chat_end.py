"""통화 끊기(`/end`)와 정산 가드 — 게이트 유무가 두 명령을 갈라놓는다."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from relationship_quest_chat.adapters.http import app as app_module
from relationship_quest_chat.application.chapter_close import _ACTIVE_GENERATION_STATUSES
from relationship_quest_chat.application.errors import BadRequest
from relationship_quest_chat.domain.chapter.models import ChapterStatus
from relationship_quest_chat.operations.events import MAX_EVENT_TURN_COUNT
from relationship_quest_chat.ports.chapter_run_repository import GenerationInProgress
from tests.support.free_chat_ids import (
    PARK_SERA_CH1_UID,
    PARK_SERA_CHARACTER_UID,
    PARK_SERA_VIDEO_CALL_UID,
)
from tests.support.free_chat_journey import (
    completed_park_sera_playthrough,
    free_chat_store,
)
from tests.support.scripted_pipeline import ScriptedPipeline, StubDialogue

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


def test_end_survives_a_call_longer_than_the_event_turn_count_limit() -> None:
    """1001턴짜리 통화도 끊긴다 — 운영 이벤트의 정수 상한이 `/end`를 500으로 만들지 않는다.

    `chapter.ended`의 `turnCount`는 1000이 상한이라, 자르지 않으면 긴 통화의 끊기가
    이벤트 검증에서 `ValueError`로 죽는다. 통화에는 턴 예산이 없으므로 그 상한을 넘는
    통화는 예외 상황이 아니라 정상이다.
    """

    turns = MAX_EVENT_TURN_COUNT + 1
    store = free_chat_store()
    completed_park_sera_playthrough(store, U)
    store._pipeline_factory.pipeline = ScriptedPipeline(
        dialogue_script=[StubDialogue(f"세라 {index}") for index in range(turns)]
    )
    run = store.resume_or_create_session(
        PARK_SERA_CHARACTER_UID,
        PARK_SERA_VIDEO_CALL_UID,
        user_id=U,
        idempotency_key="long-call",
    )
    for index in range(turns):
        store.send_message(run["runId"], f"안녕 {index}", user_id=U)
    rec = store._handle.require(run["runId"], user_id=U)
    assert len(rec.snapshot.dialogue_turns) == turns

    ended = store.end(run["runId"], user_id=U, client_action_id="long-end")

    assert ended["chapter"]["status"] == "COMPLETED"


def test_end_is_refused_while_a_generation_job_is_active() -> None:
    """생성 중인 턴이 있는 통화는 끊지 못한다 — 그 턴이 계보에서 사라지기 때문이다.

    `/end`는 커밋되지 않은 일반 턴을 기다리지 않고 run을 닫으므로, 활성 job이 있으면
    `GenerationInProgress`(HTTP 409 `GENERATION_IN_PROGRESS`)로 거절해야 한다.
    """

    store = free_chat_store()
    completed_park_sera_playthrough(store, U)
    run = store.resume_or_create_session(
        PARK_SERA_CHARACTER_UID,
        PARK_SERA_VIDEO_CALL_UID,
        user_id=U,
        idempotency_key="busy-call",
    )
    run_id = run["runId"]
    store._handle._repository.enqueue_generation_attempt(run_id, "m1", "여보세요")
    job = store._handle._repository.generation_job_for_run(run_id)
    assert job is not None and job.status in _ACTIVE_GENERATION_STATUSES

    with pytest.raises(GenerationInProgress, match=run_id):
        store.end(run_id, user_id=U, client_action_id="busy-end")

    assert store._handle.require(run_id, user_id=U).snapshot.status is not ChapterStatus.COMPLETED
