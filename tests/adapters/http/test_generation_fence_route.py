"""`POST /internal/generations:fence`: service authentication, strict body, read-shaped answer."""

from __future__ import annotations

import pytest

from relationship_quest_chat.adapters.http.service import RunStore
from relationship_quest_chat.domain.turn_output import generation_user_text_fingerprint
from tests.support.content import OTHER_ACTIVE_CH1_UID, OTHER_ACTIVE_CHARACTER_UID
from tests.support.http_app import deployed_env, install_app
from tests.support.scripted_pipeline import ScriptedPipeline, ScriptedPipelineFactory

PATH = "/internal/generations:fence"
TOKEN = {"X-RQC-Internal-Token": "platform-secret"}
FINGERPRINT = generation_user_text_fingerprint("안녕")
BODY = {
    "ownerId": "user_1",
    "runId": "run_1",
    "clientMessageId": "m-1",
    "targetAttempt": 1,
    "userMessageFingerprint": FINGERPRINT,
}
NO_MESSAGE = {k: v for k, v in BODY.items() if k != "userMessageFingerprint"}


@pytest.fixture
def fence_client(monkeypatch):
    store = RunStore(pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()))
    store.create(
        character_uid=OTHER_ACTIVE_CHARACTER_UID,
        chapter_uid=OTHER_ACTIVE_CH1_UID,
        run_id="run_1",
        user_id="user_1",
    )
    return install_app(monkeypatch, store=store, env=deployed_env("platform-secret"))


def test_fence_requires_the_internal_token_but_no_member_header(fence_client):
    denied = fence_client.post(PATH, json=BODY)
    assert denied.status_code == 401
    assert denied.json()["detail"]["error"]["code"] == "INTERNAL_AUTHENTICATION_REQUIRED"
    wrong = fence_client.post(PATH, json=BODY, headers={"X-RQC-Internal-Token": "wrong"})
    assert wrong.status_code == 401
    assert fence_client.post(PATH, json=BODY, headers=TOKEN).status_code == 200


@pytest.mark.parametrize(
    "body",
    [
        NO_MESSAGE,
        NO_MESSAGE | {"userMessage": "안녕"},
        BODY | {"userMessage": "안녕"},
        BODY | {"userMessageFingerprint": "A" * 64},
        BODY | {"userMessageFingerprint": "a" * 63},
        BODY | {"operationKind": "opening"},
        BODY | {"operationKind": "aside"},
        BODY | {"targetAttempt": 0},
        BODY | {"targetAttempt": True},
        BODY | {"targetAttempt": "1"},
        BODY | {"unknown": 1},
        {k: v for k, v in BODY.items() if k != "ownerId"},
    ],
)
def test_message_fence_names_its_message_only_by_fingerprint(fence_client, body):
    assert fence_client.post(PATH, json=body, headers=TOKEN).status_code == 422


def test_fence_answers_with_the_generation_read_body(fence_client):
    response = fence_client.post(PATH, json=BODY, headers=TOKEN)
    assert response.status_code == 200
    body = response.json()
    read = fence_client.get(
        "/v1/runs/run_1/generation",
        params={"clientMessageId": "m-1"},
        headers=TOKEN | {"X-User-Id": "user_1"},
    )
    assert read.status_code == 200
    assert read.json() == body
    assert body["attempt"] == 1
    assert body["executionMode"] == "inline"
    assert body["status"] == "failed"
    # The fence never sees the text; the reader matches by the fingerprint.
    assert body["userMessage"] == ""
    assert body["userMessageFingerprint"] == FINGERPRINT
    assert body["terminal"]["eventType"] == "failed"
    assert body["terminal"]["data"] == {
        "errorCode": "GENERATION_NOT_ADMITTED",
        "retryable": True,
        "attempt": 1,
    }


def test_opening_fence_names_no_message(fence_client):
    opening = NO_MESSAGE | {"clientMessageId": "open-1", "operationKind": "opening"}
    response = fence_client.post(PATH, json=opening, headers=TOKEN).json()
    assert response["turnNo"] == 0
    assert response["userMessage"] is None
    assert response["userMessageFingerprint"] is None


def test_fence_errors_match_the_read_and_the_target_check(fence_client):
    missing = fence_client.post(PATH, json=BODY | {"runId": "run_missing"}, headers=TOKEN)
    assert missing.status_code == 404
    foreign = fence_client.post(PATH, json=BODY | {"ownerId": "user_2"}, headers=TOKEN)
    assert foreign.status_code == 404
    early = fence_client.post(PATH, json=BODY | {"targetAttempt": 2}, headers=TOKEN)
    assert early.status_code == 409
    assert early.json()["detail"]["error"]["code"] == "GENERATION_IN_PROGRESS"
    assert fence_client.post(PATH, json=BODY, headers=TOKEN).status_code == 200
    other = generation_user_text_fingerprint("다른 말")
    reused = fence_client.post(PATH, json=BODY | {"userMessageFingerprint": other}, headers=TOKEN)
    assert reused.status_code == 409
    assert reused.json()["detail"]["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"
