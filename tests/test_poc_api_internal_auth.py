from __future__ import annotations

from fastapi.testclient import TestClient

from relationship_quest_chat.adapters.http import app as app_module
from relationship_quest_chat.adapters.http.service import RunStore
from relationship_quest_chat.ports.chapter_run_repository import ConcurrentRunUpdate
from tests.content_contracts import ACTIVE_CH1_UID, ACTIVE_CHARACTER_UID
from tests.test_poc_live_generation import ScriptedPipeline, ScriptedPipelineFactory


class _Store:
    def get(self, run_id: str, *, user_id: str):
        return {"runId": run_id, "userId": user_id}

    def accept_message(self, *args, **kwargs):
        raise ConcurrentRunUpdate("CAS failed")


def _production_client(monkeypatch) -> TestClient:
    monkeypatch.setenv("RQC_ENV", "production")
    monkeypatch.setenv("RQC_AUTH_MODE", "trusted-header")
    monkeypatch.setenv("RQC_INTERNAL_AUTH_TOKEN", "platform-secret")
    monkeypatch.setattr(app_module, "_store", _Store())
    return TestClient(app_module.app)


def test_production_requires_user_and_internal_token_and_propagates_request_id(monkeypatch) -> None:
    client = _production_client(monkeypatch)

    missing = client.get("/v1/runs/run-1", headers={"X-Request-Id": "req-1"})
    bad_token = client.get(
        "/v1/runs/run-1",
        headers={"X-User-Id": "user-1", "X-RQC-Internal-Token": "wrong"},
    )
    accepted = client.get(
        "/v1/runs/run-1",
        headers={
            "X-User-Id": "user-1",
            "X-RQC-Internal-Token": "platform-secret",
            "X-Request-Id": "req-accepted",
        },
    )

    assert missing.status_code == 401
    assert missing.json()["detail"]["error"]["code"] == "AUTHENTICATION_REQUIRED"
    assert missing.headers["X-Request-Id"] == "req-1"
    assert bad_token.status_code == 401
    assert bad_token.json()["detail"]["error"]["code"] == "INTERNAL_AUTHENTICATION_REQUIRED"
    assert accepted.status_code == 200
    assert accepted.json()["userId"] == "user-1"
    assert accepted.headers["X-Request-Id"] == "req-accepted"


def test_production_serves_generated_documentation_without_identity_headers_but_protects_v1(
    monkeypatch,
) -> None:
    client = _production_client(monkeypatch)

    documentation_responses = {
        path: client.get(path)
        for path in ("/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect")
    }
    protected = client.get("/v1/runs/run-1")

    assert {path: response.status_code for path, response in documentation_responses.items()} == {
        "/docs": 200,
        "/redoc": 200,
        "/openapi.json": 200,
        "/docs/oauth2-redirect": 200,
    }
    assert documentation_responses["/openapi.json"].json()["openapi"]
    assert protected.status_code == 401


def test_openapi_describes_session_and_dialogue_operations_in_korean(monkeypatch) -> None:
    client = _production_client(monkeypatch)

    schema = client.get("/openapi.json").json()
    session = schema["paths"]["/v1/me/characters/{characterUid}/chapters/{chapterUid}/session"][
        "post"
    ]
    message = schema["paths"]["/v1/runs/{run_id}/messages"]["post"]
    message_stream = schema["paths"]["/v1/runs/{run_id}/messages:stream"]["post"]

    assert session["summary"] == "챕터 세션 생성 또는 재개"
    assert session["tags"] == ["Session"]
    assert "Idempotency-Key" in session["description"]
    assert message["summary"] == "일반 대화 발화 전송"
    assert message["tags"] == ["Dialogue"]
    assert "clientMessageId" in message["description"]
    assert message_stream["tags"] == ["Dialogue"]


def test_stream_route_requires_the_same_production_identity_boundary(monkeypatch) -> None:
    client = _production_client(monkeypatch)
    payload = {"userMessage": "hello", "clientMessageId": "cmid-stream-auth"}

    missing = client.post("/v1/runs/run-1/messages:stream", json=payload)
    bad_token = client.post(
        "/v1/runs/run-1/messages:stream",
        json=payload,
        headers={"X-User-Id": "user-1", "X-RQC-Internal-Token": "wrong"},
    )

    assert missing.status_code == 401
    assert missing.json()["detail"]["error"]["code"] == "AUTHENTICATION_REQUIRED"
    assert bad_token.status_code == 401
    assert bad_token.json()["detail"]["error"]["code"] == "INTERNAL_AUTHENTICATION_REQUIRED"


def test_production_rejects_blank_or_overlong_opaque_user_id(monkeypatch) -> None:
    client = _production_client(monkeypatch)
    headers = {"X-RQC-Internal-Token": "platform-secret"}

    blank = client.get("/v1/runs/run-1", headers={**headers, "X-User-Id": "  "})
    long = client.get("/v1/runs/run-1", headers={**headers, "X-User-Id": "u" * 129})

    assert blank.status_code == long.status_code == 401


def test_local_mode_needs_no_internal_token(monkeypatch) -> None:
    monkeypatch.setenv("RQC_ENV", "development")
    monkeypatch.setenv("RQC_AUTH_MODE", "local")
    monkeypatch.setattr(app_module, "_store", _Store())

    response = TestClient(app_module.app).get("/v1/runs/run-1")

    assert response.status_code == 200


def test_concurrent_run_update_has_stable_409_contract(monkeypatch) -> None:
    client = _production_client(monkeypatch)

    response = client.post(
        "/v1/runs/run-1/messages",
        json={"userMessage": "hello", "clientMessageId": "cmid-concurrent"},
        headers={"X-User-Id": "user-1", "X-RQC-Internal-Token": "platform-secret"},
    )

    assert response.status_code == 409
    assert response.json()["detail"]["error"]["code"] == "RUN_CONCURRENTLY_MODIFIED"


def test_message_length_is_bounded_before_store_access(monkeypatch) -> None:
    client = _production_client(monkeypatch)

    response = client.post(
        "/v1/runs/run-1/messages",
        json={"userMessage": "x" * 4001, "clientMessageId": "cmid-too-long"},
        headers={"X-User-Id": "user-1", "X-RQC-Internal-Token": "platform-secret"},
    )

    assert response.status_code == 422


def test_production_store_payload_omits_debug() -> None:
    store = RunStore(
        pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()),
        include_debug=False,
    )

    payload = store.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
    )

    assert "debug" not in payload


def test_generation_recovery_uses_internal_service_identity_without_user_header(monkeypatch):
    client = _production_client(monkeypatch)
    path = "/internal/generations:recover"
    denied = client.post(path, json={"references": []})
    assert denied.status_code == 401
    assert denied.json()["detail"]["error"]["code"] == "INTERNAL_AUTHENTICATION_REQUIRED"
    allowed = client.post(
        path,
        json={"references": []},
        headers={"X-RQC-Internal-Token": "platform-secret"},
    )
    assert allowed.status_code == 422
