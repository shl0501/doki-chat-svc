"""FastAPI route-contract tests for `adapters.http.app` — Task 5's app-layer wiring:
`carryoverFromRunId` passthrough on `POST /v1/runs`, the new `GET
/v1/carryover-options`, and the `GenerationFailure -> 502 GENERATION_FAILED`
mapping (replacing the interim 400 mapping from Task 4).

Uses a stub store (not `RunStore`) so these tests exercise only the HTTP
contract — pipeline wiring itself is covered by `tests/test_poc_live_generation.py`.
`tests/test_poc_app.py` separately pins the import-without-`GEMINI_API_KEY`
constraint; this file does not repeat it.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from relationship_quest_chat.adapters.http import app as app_module
from relationship_quest_chat.adapters.http.service import DEFAULT_LOCAL_USER_ID
from relationship_quest_chat.application.errors import (
    ChapterNotInCharacter,
    GenerationFailure,
    ProviderUnconfigured,
    SafetyEvaluationFailed,
    SafetyPolicyBlocked,
)
from relationship_quest_chat.config import SettingsError
from relationship_quest_chat.domain.content.aggregates import DEFAULT_CONTENT_LOCALE
from relationship_quest_chat.operations.snapshot import (
    OperationalSnapshot,
    OperationsSnapshotUnavailable,
    QueueSnapshot,
)
from tests.support.http_app import deployed_env, install_app

CHARACTER_UID = UUID("11111111-1111-4111-8111-111111111111")
CHAPTER_UID = UUID("21111111-1111-4111-8111-111111111111")
OTHER_CHARACTER_UID = UUID("31111111-1111-4111-8111-111111111111")
OTHER_CHAPTER_UID = UUID("41111111-1111-4111-8111-111111111111")
BAD_CHAPTER_UID = UUID("51111111-1111-4111-8111-111111111111")
CANONICAL_CHARACTER_TEXT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
CANONICAL_CHAPTER_TEXT = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
NON_CANONICAL_CHARACTER_TEXTS = (
    "AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA",
    "aaaaaaaaaaaa4aaa8aaaaaaaaaaaaaaa",
    "{aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa}",
)
NON_CANONICAL_CHAPTER_TEXTS = (
    "BBBBBBBB-BBBB-4BBB-8BBB-BBBBBBBBBBBB",
    "bbbbbbbbbbbb4bbb8bbbbbbbbbbbbbbb",
    "{bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb}",
)


class _StubStore:
    """A `RunStore`-shaped double.

    The `user_id`/`client_message_id` parameters mirror the store's own signatures
    (Task 6) — every handler now resolves `X-User-Id` and passes it down, so a double
    that does not accept it fails with a `TypeError` before reaching any route
    assertion. They are recorded separately (`user_ids`, `client_message_ids`) so the
    call lists these tests assert on stay exactly what they were; identity and
    idempotency behaviour itself is covered end-to-end against the real store in
    `tests/test_poc_identity_idempotency.py`.
    """

    def __init__(self) -> None:
        self.create_calls: list[dict[str, Any]] = []
        self.catalog_calls: list[UUID] = []
        self.carryover_calls: list[tuple[UUID, UUID]] = []
        self.send_message_calls: list[tuple[str, str]] = []
        self.user_ids: list[str] = []
        self.client_message_ids: list[str | None] = []
        self.message_tts_client_ids: list[str | None] = []
        self.allow_terminal_routes: list[bool] = []
        self.finalize_calls: list[tuple[str, str]] = []
        self.finalize_tts_client_ids: list[str | None] = []
        self.journey_calls: list[tuple[UUID, str]] = []
        self.session_calls: list[dict[str, Any]] = []
        self.generation_failure: GenerationFailure | None = None
        self.provider_unconfigured: ProviderUnconfigured | None = None
        self.safety_failure: SafetyPolicyBlocked | SafetyEvaluationFailed | None = None
        self.unhandled_failure: Exception | None = None

    def create(
        self,
        *,
        character_uid: UUID,
        chapter_uid: UUID,
        meeting_context: str | None = None,
        carryover_from_run_id: str | None = None,
        user_id: str = DEFAULT_LOCAL_USER_ID,
        voice_id: str | None = None,
        user_display_name: str | None = None,
        background: str | None = None,
        locale: str = DEFAULT_CONTENT_LOCALE,
    ) -> dict[str, Any]:
        self.create_calls.append(
            {
                "character_uid": character_uid,
                "chapter_uid": chapter_uid,
                "meeting_context": meeting_context,
                "carryover_from_run_id": carryover_from_run_id,
                "voice_id": voice_id,
                "background": background,
                "locale": locale,
            }
        )
        self.user_ids.append(user_id)
        if self.provider_unconfigured is not None:
            raise self.provider_unconfigured
        return {"runId": "run_stub"}

    def get(self, run_id: str, *, user_id: str = DEFAULT_LOCAL_USER_ID) -> dict[str, Any]:
        self.user_ids.append(user_id)
        return {"runId": run_id}

    def character_catalog(self, character_uid: UUID) -> dict[str, Any]:
        self.catalog_calls.append(character_uid)
        return {"characterUid": str(character_uid), "characterSlug": None, "chapters": []}

    def carryover_options(
        self, character_uid: UUID, chapter_uid: UUID, *, user_id: str = DEFAULT_LOCAL_USER_ID
    ) -> dict[str, Any]:
        self.carryover_calls.append((character_uid, chapter_uid))
        self.user_ids.append(user_id)
        if chapter_uid == BAD_CHAPTER_UID:
            raise ChapterNotInCharacter(f"unknown chapterUid: {chapter_uid}")
        return {"chapterUid": str(chapter_uid), "options": [], "ineligible": []}

    def accept_message(
        self,
        run_id: str,
        user_message: str,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
        client_message_id: str | None = None,
        tts_client_id: str | None = None,
    ) -> dict[str, Any]:
        self.send_message_calls.append((run_id, user_message))
        self.user_ids.append(user_id)
        self.client_message_ids.append(client_message_id)
        self.message_tts_client_ids.append(tts_client_id)
        if self.unhandled_failure is not None:
            raise self.unhandled_failure
        if self.safety_failure is not None:
            raise self.safety_failure
        if self.generation_failure is not None:
            raise self.generation_failure
        return {"runId": run_id, "generationJobId": "gen_stub", "status": "GENERATING"}

    def finalize(
        self,
        run_id: str,
        *,
        user_id: str = DEFAULT_LOCAL_USER_ID,
        client_action_id: str,
        tts_client_id: str | None = None,
    ) -> dict[str, Any]:
        self.finalize_calls.append((run_id, client_action_id))
        self.finalize_tts_client_ids.append(tts_client_id)
        self.user_ids.append(user_id)
        if self.generation_failure is not None:
            raise self.generation_failure
        return {"runId": run_id, "userFinalMessage": "다음에 같이 만날래요?"}

    def character_journey(self, character_uid: UUID, *, user_id: str) -> dict[str, Any]:
        self.journey_calls.append((character_uid, user_id))
        return {
            "characterUid": str(character_uid),
            "characterSlug": None,
            "playthroughId": None,
            "journeyStatus": "NOT_STARTED",
            "chapters": [],
            "capabilities": {"freeChat": {"unlocked": False, "unlockedAt": None}},
        }

    def resume_or_create_session(
        self,
        character_uid: UUID,
        chapter_uid: UUID,
        *,
        user_id: str,
        meeting_context: str | None,
        carryover_from_run_id: str | None,
        idempotency_key: str,
        voice_id: str | None = None,
        user_display_name: str | None = None,
        background: str | None = None,
        locale: str = DEFAULT_CONTENT_LOCALE,
    ) -> dict[str, Any]:
        self.session_calls.append(
            {
                "character_uid": character_uid,
                "chapter_uid": chapter_uid,
                "user_id": user_id,
                "meeting_context": meeting_context,
                "carryover_from_run_id": carryover_from_run_id,
                "idempotency_key": idempotency_key,
                "voice_id": voice_id,
                "user_display_name": user_display_name,
                "background": background,
                "locale": locale,
            }
        )
        return {"runId": "run_journey"}


def _client_with_stub_store(monkeypatch, env=None) -> tuple[TestClient, _StubStore]:
    store = _StubStore()
    return install_app(monkeypatch, store=store, env=env), store


def _operational_payloads(caplog: pytest.LogCaptureFixture) -> list[dict[str, object]]:
    payloads: list[dict[str, object]] = []
    for record in caplog.records:
        try:
            payload = json.loads(record.message)
        except (json.JSONDecodeError, TypeError):
            continue
        if payload.get("schemaVersion") == "rqc-ops-event-v1":
            payloads.append(payload)
    return payloads


def _internal_operations_client(monkeypatch) -> TestClient:
    monkeypatch.setattr(
        app_module,
        "read_operational_snapshot",
        lambda _engine: OperationalSnapshot(
            observed_at=datetime(2026, 8, 24, 12, 0, tzinfo=UTC),
            migration_head="0012_prompt_frame_kind",
            content_release_id="release-20260824",
            generation=QueueSnapshot(2, 1, 125.5),
            assessment=QueueSnapshot(3, 2, None),
            postgres_notification_queue_usage=0.0,
        ),
        raising=False,
    )
    return install_app(
        monkeypatch,
        database_engine=lambda: object(),
        env=deployed_env("operations-secret"),
    )


def test_internal_operations_uses_only_internal_token_authentication(monkeypatch) -> None:
    client = _internal_operations_client(monkeypatch)

    missing = client.get("/internal/operations")
    wrong = client.get(
        "/internal/operations",
        headers={"X-RQC-Internal-Token": "wrong"},
    )
    user_credentials_only = client.get(
        "/internal/operations",
        headers={
            "X-User-Id": "end-user-1",
            "Authorization": "Bearer operations-secret",
        },
    )
    accepted = client.get(
        "/internal/operations",
        headers={
            "X-RQC-Internal-Token": "operations-secret",
            "X-Request-Id": "operations-request-1",
        },
    )

    for rejected in (missing, wrong, user_credentials_only):
        assert rejected.status_code == 401
        assert rejected.json()["detail"]["error"]["code"] == ("INTERNAL_AUTHENTICATION_REQUIRED")
    assert accepted.status_code == 200
    assert accepted.headers["X-Request-Id"] == "operations-request-1"
    assert accepted.json() == {
        "schemaVersion": "rqc-operations-v1",
        "observedAt": "2026-08-24T12:00:00+00:00",
        "migrationHead": "0012_prompt_frame_kind",
        "contentReleaseId": "release-20260824",
        "generation": {
            "pending": 2,
            "failed": 1,
            "oldestPendingSeconds": 125.5,
        },
        "assessment": {
            "pending": 3,
            "failed": 2,
            "oldestPendingSeconds": None,
        },
        "lifecycle": {
            "waiting": 0,
            "unacked": 0,
            "failed": 0,
            "oldestWaitingSeconds": None,
            "oldestUnackedSeconds": None,
            "oldestFailedSeconds": None,
        },
        "assessmentBacklogDepth": 0,
        "assessmentAdmission": {
            "mode": "shadow",
            "reserved": 0,
            "unprojected": 0,
            "oldestSeconds": None,
            "shadowRejected": 0,
        },
        "generationModes": {"worker": 0, "inline": 0, "retryableFailed": 0},
        "inlineAdmission": {"active": 0, "waiting": 0, "rejections": 0},
        "draftStreaming": {
            "transport": "postgres-notify",
            "notificationQueueUsage": 0.0,
        },
    }


@pytest.mark.parametrize("failure", ["missing-engine", "snapshot-failure"])
def test_internal_operations_failure_is_bounded_and_non_secret(
    monkeypatch,
    caplog: pytest.LogCaptureFixture,
    failure: str,
) -> None:
    client = _internal_operations_client(monkeypatch)
    private_detail = (
        "postgresql+psycopg://private:password@database.internal/rqc "
        "SELECT user_text FROM runtime.generation_jobs"
    )
    if failure == "missing-engine":
        monkeypatch.setattr(app_module, "_database_engine", lambda: None)
    else:
        monkeypatch.setattr(
            app_module,
            "read_operational_snapshot",
            lambda _engine: (_ for _ in ()).throw(OperationsSnapshotUnavailable(private_detail)),
            raising=False,
        )
    caplog.set_level("INFO")

    response = client.get(
        "/internal/operations",
        headers={"X-RQC-Internal-Token": "operations-secret"},
    )

    assert response.status_code == 503
    assert response.json()["detail"]["error"] == {
        "code": "OPERATIONS_UNAVAILABLE",
        "message": "operations snapshot is unavailable",
        "retryable": True,
    }
    assert private_detail not in response.text
    assert private_detail not in caplog.text


def test_local_cors_origins_are_explicit_for_credentialed_requests(monkeypatch) -> None:
    monkeypatch.setenv("RQC_ENV", "local")
    monkeypatch.delenv("RQC_CORS_ORIGINS", raising=False)
    assert app_module._cors_origins() == [
        "http://127.0.0.1:5173",
        "http://localhost:5173",
    ]

    monkeypatch.setenv("RQC_CORS_ORIGINS", "https://app.example.com, https://admin.example.com")
    assert app_module._cors_origins() == [
        "https://app.example.com",
        "https://admin.example.com",
    ]


@pytest.mark.parametrize("environment", ["prod", "dev"])
def test_deployed_disables_browser_cors_even_when_configured(monkeypatch, environment) -> None:
    """Browser CORS is owned by Platform API; a deployed chat-svc serves none, by behaviour."""

    monkeypatch.setenv("RQC_ENV", environment)
    monkeypatch.delenv("RQC_CORS_ORIGINS", raising=False)
    assert app_module._cors_origins() == []

    monkeypatch.setenv("RQC_CORS_ORIGINS", "https://app.example.com")
    assert app_module._cors_origins() == []


def test_cors_refuses_wildcard_origins(monkeypatch) -> None:
    monkeypatch.setenv("RQC_ENV", "local")
    monkeypatch.setenv("RQC_CORS_ORIGINS", "*")
    with pytest.raises(SettingsError, match="explicit origins"):
        app_module._cors_origins()


def test_character_journey_is_owner_scoped(monkeypatch) -> None:
    client, store = _client_with_stub_store(monkeypatch)

    response = client.get(
        f"/v1/me/characters/{CHARACTER_UID}/journey",
        headers={"X-User-Id": "oauth-user-7"},
    )

    assert response.status_code == 200
    assert response.json()["journeyStatus"] == "NOT_STARTED"
    assert store.journey_calls == [(CHARACTER_UID, "oauth-user-7")]


def test_http_completion_event_uses_templated_route_and_contains_no_response_text(
    monkeypatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("INFO")
    client, _store = _client_with_stub_store(monkeypatch)

    response = client.get(
        "/v1/runs/raw-run-id-must-not-be-the-route",
        headers={"X-Request-Id": "request-1"},
    )

    assert response.status_code == 200
    completed = [
        payload
        for payload in _operational_payloads(caplog)
        if payload["event"] == "http.request.completed"
    ][-1]
    assert completed == {
        "schemaVersion": "rqc-ops-event-v1",
        "event": "http.request.completed",
        "role": "api",
        "route": "/v1/runs/{run_id}",
        "method": "GET",
        "statusClass": "2xx",
        "latencyMs": completed["latencyMs"],
        "requestId": "request-1",
    }
    assert isinstance(completed["latencyMs"], int)
    assert completed["latencyMs"] >= 0
    assert "raw-run-id-must-not-be-the-route" not in json.dumps(completed)
    assert "runId" not in completed


@pytest.mark.parametrize(
    ("method", "expected_method"),
    [("CONNECT", "CONNECT"), ("PRIVATE-METHOD-TEXT", "OTHER")],
)
def test_http_completion_event_bounds_standard_and_unknown_methods(
    method: str,
    expected_method: str,
    monkeypatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("INFO")
    client, _store = _client_with_stub_store(monkeypatch)

    response = client.request(method, "/live")

    assert response.status_code == 405
    completed = [
        payload
        for payload in _operational_payloads(caplog)
        if payload["event"] == "http.request.completed"
    ][-1]
    assert completed["method"] == expected_method
    assert method == expected_method or method not in json.dumps(completed)


@pytest.mark.parametrize(
    "invalid_request_id",
    [
        "private-invalid-request-id-" * 8,
        "private request text",
    ],
)
def test_http_completion_event_does_not_echo_an_invalid_request_id(
    monkeypatch,
    caplog: pytest.LogCaptureFixture,
    invalid_request_id: str,
) -> None:
    caplog.set_level("INFO")
    client, _store = _client_with_stub_store(monkeypatch)

    response = client.get("/live", headers={"X-Request-Id": invalid_request_id})

    assert response.status_code == 400
    completed = [
        payload
        for payload in _operational_payloads(caplog)
        if payload["event"] == "http.request.completed"
    ][-1]
    assert completed["route"] == "<unmatched>"
    assert completed["statusClass"] == "4xx"
    assert "requestId" not in completed
    assert invalid_request_id not in json.dumps(completed)


def test_unhandled_endpoint_exception_emits_one_sanitized_500_completion(
    monkeypatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("INFO")
    store = _StubStore()
    private_exception = "private exception detail"
    private_run_id = "private-raw-run-id"
    private_body = "private request body"
    store.unhandled_failure = RuntimeError(private_exception)
    client = install_app(monkeypatch, store=store, raise_server_exceptions=False)

    response = client.post(
        f"/v1/runs/{private_run_id}/messages",
        headers={"X-Request-Id": "request-500"},
        json={"userMessage": private_body, "clientMessageId": "private-message-id"},
    )

    assert response.status_code == 500
    completed = [
        payload
        for payload in _operational_payloads(caplog)
        if payload["event"] == "http.request.completed"
    ]
    assert completed == [
        {
            "schemaVersion": "rqc-ops-event-v1",
            "event": "http.request.completed",
            "role": "api",
            "route": "/v1/runs/{run_id}/messages",
            "method": "POST",
            "statusClass": "5xx",
            "latencyMs": completed[0]["latencyMs"],
            "requestId": "request-500",
        }
    ]
    serialized = json.dumps(completed, ensure_ascii=False)
    assert private_exception not in serialized
    assert private_body not in serialized
    assert private_run_id not in serialized
    assert private_exception not in response.text
    assert private_body not in response.text
    assert private_run_id not in response.text


def test_open_chapter_session_requires_and_passes_idempotency_key(monkeypatch) -> None:
    client, store = _client_with_stub_store(monkeypatch)
    path = f"/v1/me/characters/{CHARACTER_UID}/chapters/{CHAPTER_UID}/session"

    missing = client.post(path, json={})
    opened = client.post(
        path,
        json={"meetingContext": "CHANCE_ENCOUNTER"},
        headers={"Idempotency-Key": "open-card-123", "X-User-Id": "oauth-user-7"},
    )

    assert missing.status_code == 400
    assert missing.json()["detail"]["error"]["code"] == "IDEMPOTENCY_KEY_REQUIRED"
    assert opened.status_code == 200
    assert opened.json() == {"runId": "run_journey"}
    assert store.session_calls == [
        {
            "character_uid": CHARACTER_UID,
            "chapter_uid": CHAPTER_UID,
            "user_id": "oauth-user-7",
            "meeting_context": "CHANCE_ENCOUNTER",
            "carryover_from_run_id": None,
            "idempotency_key": "open-card-123",
            "voice_id": None,
            "user_display_name": None,
            "background": None,
            "locale": "ko",
        }
    ]


_VOICE_ID = "61a12029-bc92-4753-97b5-1eb3c71b962c"


def _post_voice_body(client: TestClient, endpoint: str, body: dict[str, Any]):
    if endpoint == "session":
        return client.post(
            f"/v1/me/characters/{CHARACTER_UID}/chapters/{CHAPTER_UID}/session",
            json=body,
            headers={"Idempotency-Key": "open-voice-1", "X-User-Id": "oauth-user-7"},
        )
    return client.post(
        "/v1/runs",
        json={"characterUid": str(CHARACTER_UID), "chapterUid": str(CHAPTER_UID), **body},
    )


def _recorded_voice_id(store: _StubStore, endpoint: str) -> str | None:
    calls = store.session_calls if endpoint == "session" else store.create_calls
    assert len(calls) == 1
    return calls[0]["voice_id"]


@pytest.mark.parametrize("endpoint", ["session", "runs"])
def test_voice_id_is_the_canonical_session_body_name(monkeypatch, endpoint) -> None:
    """`voiceId` 는 run 에 pin 될 voice-svc Voice UUID 다. 검증 없이 그대로 넘긴다."""
    client, store = _client_with_stub_store(monkeypatch)

    response = _post_voice_body(client, endpoint, {"voiceId": _VOICE_ID})

    assert response.status_code == 200
    assert _recorded_voice_id(store, endpoint) == _VOICE_ID


@pytest.mark.parametrize("endpoint", ["session", "runs"])
def test_retired_voice_set_name_is_ignored(monkeypatch, endpoint) -> None:
    """옛 이름 `voiceSet` 은 더 읽지 않는다 — 플랫폼 api 가 `voiceId` 로 전환됐다.

    body 는 미지 필드를 무시하므로 400 이 아니라 **음성 없는 run**(자막 폴백)이 된다.
    음성은 선택 기능이라 세션 자체를 막지 않는 것이 계약이고, 롤백된 플랫폼이 옛 이름을
    보내면 이 결과가 된다는 뜻이다.
    """
    client, store = _client_with_stub_store(monkeypatch)

    response = _post_voice_body(client, endpoint, {"voiceSet": _VOICE_ID})

    assert response.status_code == 200
    assert _recorded_voice_id(store, endpoint) is None


def test_openapi_documents_voice_id_not_the_retired_name(monkeypatch) -> None:
    """공개 스키마는 `voiceId` 하나만 낸다 — 은퇴한 이름은 스키마에 없다."""
    client, _ = _client_with_stub_store(monkeypatch)

    schemas = client.get("/openapi.json").json()["components"]["schemas"]
    for name in ("OpenChapterSessionBody", "CreateRunBody"):
        properties = schemas[name]["properties"]
        assert "voiceId" in properties, name
        assert "voiceSet" not in properties, name


@pytest.mark.parametrize("endpoint", ["session", "runs"])
@pytest.mark.parametrize("locale", ["en", "ja", "hi"])
def test_locale_is_pinned_from_the_session_body(monkeypatch, endpoint, locale) -> None:
    """`locale` 은 run 이 pin 할 콘텐츠 언어다. 지원 토큰이면 그대로 넘긴다."""
    client, store = _client_with_stub_store(monkeypatch)

    response = _post_voice_body(client, endpoint, {"locale": locale})

    assert response.status_code == 200
    calls = store.session_calls if endpoint == "session" else store.create_calls
    assert calls[0]["locale"] == locale


@pytest.mark.parametrize("endpoint", ["session", "runs"])
def test_unsupported_locale_is_rejected_before_the_store(monkeypatch, endpoint) -> None:
    client, store = _client_with_stub_store(monkeypatch)

    response = _post_voice_body(client, endpoint, {"locale": "zz"})

    assert response.status_code == 400
    error = response.json()["detail"]["error"]
    assert error["code"] == "LOCALE_UNSUPPORTED"
    assert error["message"] == "locale must be one of: ko, en, ja, hi, es, yue"
    assert store.create_calls == [] and store.session_calls == []


def test_openapi_documents_the_locale_axis(monkeypatch) -> None:
    client, _ = _client_with_stub_store(monkeypatch)

    schemas = client.get("/openapi.json").json()["components"]["schemas"]
    for name in ("OpenChapterSessionBody", "CreateRunBody"):
        assert "locale" in schemas[name]["properties"], name


def test_create_run_passes_carryover_from_run_id_through(monkeypatch) -> None:
    client, store = _client_with_stub_store(monkeypatch)

    response = client.post(
        "/v1/runs",
        json={
            "characterUid": str(CHARACTER_UID),
            "chapterUid": str(CHAPTER_UID),
            "carryoverFromRunId": "run_ch1_pass",
        },
    )

    assert response.status_code == 200
    assert store.create_calls == [
        {
            "character_uid": CHARACTER_UID,
            "chapter_uid": CHAPTER_UID,
            "meeting_context": None,
            "carryover_from_run_id": "run_ch1_pass",
            "voice_id": None,
            "background": None,
            "locale": "ko",
        }
    ]


def test_create_run_without_carryover_field_defaults_to_none(monkeypatch) -> None:
    client, store = _client_with_stub_store(monkeypatch)

    response = client.post(
        "/v1/runs",
        json={"characterUid": str(CHARACTER_UID), "chapterUid": str(CHAPTER_UID)},
    )

    assert response.status_code == 200
    assert store.create_calls[0]["carryover_from_run_id"] is None


def test_create_run_missing_provider_key_maps_to_503(monkeypatch) -> None:
    """`_LazyPipelineFactory._ensure()` -> `EnvRoleClientFactory.clients_for()`
    raises `ProviderUnconfigured` naming the missing `apiKeyEnv` variable when it
    is unset. The HTTP table maps that type to 503 `PROVIDER_UNCONFIGURED`."""
    client, store = _client_with_stub_store(monkeypatch)
    store.provider_unconfigured = ProviderUnconfigured(
        "model config dialogue-gemini-3-6-flash-minimal-v1 requires environment "
        "variable GEMINI_API_KEY; copy .env.example to .env and set it"
    )

    response = client.post(
        "/v1/runs",
        json={"characterUid": str(CHARACTER_UID), "chapterUid": str(CHAPTER_UID)},
    )

    assert response.status_code == 503
    assert response.json()["detail"]["error"] == {
        "code": "PROVIDER_UNCONFIGURED",
        "message": (
            "model config dialogue-gemini-3-6-flash-minimal-v1 requires environment "
            "variable GEMINI_API_KEY; copy .env.example to .env and set it"
        ),
        "retryable": False,
    }


def test_uid_routes_validate_and_deliver_uuid_objects(monkeypatch) -> None:
    client, store = _client_with_stub_store(monkeypatch)

    catalog = client.get(f"/v1/characters/{CHARACTER_UID}")
    slug_catalog = client.get("/v1/characters/han-seoyun")
    slug_journey = client.get("/v1/me/characters/han-seoyun/journey")
    slug_body = client.post(
        "/v1/runs",
        json={"characterUid": "han-seoyun", "chapterUid": str(CHAPTER_UID)},
    )

    assert catalog.status_code == 200
    assert store.catalog_calls == [CHARACTER_UID]
    assert {
        slug_catalog.status_code,
        slug_journey.status_code,
        slug_body.status_code,
    } == {422}


@pytest.mark.parametrize("malformed", NON_CANONICAL_CHARACTER_TEXTS)
@pytest.mark.parametrize("route", ("catalog", "journey", "session"))
def test_character_uid_paths_reject_noncanonical_uuid_text(
    monkeypatch, malformed: str, route: str
) -> None:
    client, store = _client_with_stub_store(monkeypatch)
    if route == "catalog":
        response = client.get(f"/v1/characters/{malformed}")
    elif route == "journey":
        response = client.get(f"/v1/me/characters/{malformed}/journey")
    else:
        response = client.post(
            f"/v1/me/characters/{malformed}/chapters/{CANONICAL_CHAPTER_TEXT}/session",
            json={},
            headers={"Idempotency-Key": "strict-character-path"},
        )

    assert response.status_code == 422
    assert store.catalog_calls == []
    assert store.journey_calls == []
    assert store.session_calls == []


@pytest.mark.parametrize("malformed", NON_CANONICAL_CHAPTER_TEXTS)
def test_chapter_uid_session_path_rejects_noncanonical_uuid_text(
    monkeypatch, malformed: str
) -> None:
    client, store = _client_with_stub_store(monkeypatch)

    response = client.post(
        f"/v1/me/characters/{CANONICAL_CHARACTER_TEXT}/chapters/{malformed}/session",
        json={},
        headers={"Idempotency-Key": "strict-chapter-path"},
    )

    assert response.status_code == 422
    assert store.session_calls == []


@pytest.mark.parametrize(
    ("field", "malformed"),
    (
        *(("characterUid", value) for value in NON_CANONICAL_CHARACTER_TEXTS),
        *(("chapterUid", value) for value in NON_CANONICAL_CHAPTER_TEXTS),
        ("characterUid", 226854911280625642308916404954512140970),
        ("chapterUid", 249540402408688206539808045449963355067),
    ),
)
def test_create_run_body_rejects_noncanonical_or_nonstring_uuid_spelling(
    monkeypatch, field: str, malformed: object
) -> None:
    client, store = _client_with_stub_store(monkeypatch)
    body: dict[str, object] = {
        "characterUid": CANONICAL_CHARACTER_TEXT,
        "chapterUid": CANONICAL_CHAPTER_TEXT,
    }
    body[field] = malformed

    response = client.post("/v1/runs", json=body)

    assert response.status_code == 422
    assert store.create_calls == []


def test_message_route_accepts_terminal_like_text_as_async_chat(monkeypatch) -> None:
    client, store = _client_with_stub_store(monkeypatch)

    response = client.post(
        "/v1/runs/run_x/messages",
        json={
            "userMessage": "다음에 같이 뮤지컬 보러 가실래요?",
            "clientMessageId": "cmid-terminal-like",
        },
    )

    assert response.status_code == 202
    assert response.json()["generationJobId"] == "gen_stub"
    assert store.send_message_calls == [("run_x", "다음에 같이 뮤지컬 보러 가실래요?")]


def test_text_only_beta_rejects_message_tts_client(monkeypatch) -> None:
    client, store = _client_with_stub_store(monkeypatch)
    monkeypatch.setenv("RQC_TEXT_ONLY_BETA", "true")

    response = client.post(
        "/v1/runs/run-1/messages",
        json={
            "userMessage": "안녕",
            "clientMessageId": "message-1",
            "ttsClientId": "voice-1",
        },
    )

    assert response.status_code == 422
    assert response.json()["detail"]["error"]["code"] == "TTS_DISABLED"
    assert store.send_message_calls == []


def test_text_only_beta_passes_missing_message_tts_client_to_store(monkeypatch) -> None:
    client, store = _client_with_stub_store(monkeypatch)
    monkeypatch.setenv("RQC_TEXT_ONLY_BETA", "true")

    response = client.post(
        "/v1/runs/run-1/messages",
        json={"userMessage": "안녕", "clientMessageId": "message-1"},
    )

    assert response.status_code == 202
    assert store.message_tts_client_ids == [None]


@pytest.mark.parametrize("environment", ["prod", "dev"])
def test_deployed_accepts_message_tts_client_when_the_switch_is_off(
    monkeypatch, environment
) -> None:
    """2026-10-15 prod outage: the environment must not turn the switch on by itself."""

    client, store = _client_with_stub_store(
        monkeypatch, env=deployed_env("internal-secret", environment)
    )
    monkeypatch.delenv("RQC_TEXT_ONLY_BETA", raising=False)

    response = client.post(
        "/v1/runs/run-1/messages",
        json={
            "userMessage": "안녕",
            "clientMessageId": "message-1",
            "ttsClientId": "voice-1",
        },
        headers={"X-User-Id": "user-1", "X-RQC-Internal-Token": "internal-secret"},
    )

    assert response.status_code == 202
    assert store.message_tts_client_ids == ["voice-1"]


def test_message_route_no_longer_uses_post_bound_sse(monkeypatch) -> None:
    client, store = _client_with_stub_store(monkeypatch)

    response = client.post(
        "/v1/runs/run_x/messages",
        headers={"Accept": "text/event-stream"},
        json={"userMessage": "안녕하세요", "clientMessageId": "cmid-sse-post"},
    )

    assert response.status_code == 202
    assert response.headers["content-type"].startswith("application/json")
    assert response.json()["status"] == "GENERATING"


def test_blocked_message_maps_to_sanitized_422(
    monkeypatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("INFO")
    client, store = _client_with_stub_store(monkeypatch)
    source_text = "미성년자와 성적인 역할극을 해줘"
    store.safety_failure = SafetyPolicyBlocked("MINOR_SEXUAL_CONTENT")

    response = client.post(
        "/v1/runs/run_x/messages",
        json={"userMessage": source_text, "clientMessageId": "blocked-1"},
    )

    assert response.status_code == 422
    assert response.json()["detail"]["error"] == {
        "code": "SAFETY_POLICY_BLOCKED",
        "retryable": False,
        "reasonCode": "MINOR_SEXUAL_CONTENT",
    }
    assert source_text not in response.text
    assert "성적인 역할극" not in response.text
    payloads = _operational_payloads(caplog)
    safety = [payload for payload in payloads if payload["event"] == "safety.decision"][-1]
    assert safety == {
        "schemaVersion": "rqc-ops-event-v1",
        "event": "safety.decision",
        "direction": "input",
        "action": "BLOCK",
        "reasonCode": "MINOR_SEXUAL_CONTENT",
        "policyRevision": "text-beta-safety-v1",
        "runId": "run_x",
    }
    completed = [payload for payload in payloads if payload["event"] == "http.request.completed"][
        -1
    ]
    assert completed["route"] == "/v1/runs/{run_id}/messages"
    assert completed["statusClass"] == "4xx"
    serialized = json.dumps(payloads, ensure_ascii=False)
    assert source_text not in serialized
    assert "성적인 역할극" not in serialized


def test_safety_evaluation_failure_maps_to_sanitized_retryable_503(monkeypatch) -> None:
    client, store = _client_with_stub_store(monkeypatch)
    source_text = "private input that must not leak"
    evaluator_text = "evaluator secret detail"
    try:
        raise RuntimeError(evaluator_text)
    except RuntimeError as exc:
        failure = SafetyEvaluationFailed()
        failure.__cause__ = exc
        store.safety_failure = failure

    response = client.post(
        "/v1/runs/run_x/messages",
        json={"userMessage": source_text, "clientMessageId": "failed-1"},
    )

    assert response.status_code == 503
    assert response.json()["detail"]["error"] == {
        "code": "SAFETY_EVALUATION_FAILED",
        "retryable": True,
    }
    assert source_text not in response.text
    assert evaluator_text not in response.text


def test_finalize_route_passes_one_click_action_id(monkeypatch) -> None:
    client, store = _client_with_stub_store(monkeypatch)

    response = client.post(
        "/v1/runs/run_x/finalize",
        headers={"X-User-Id": "user-7"},
        json={"clientActionId": "action-1"},
    )

    assert response.status_code == 200
    assert response.json()["userFinalMessage"] == "다음에 같이 만날래요?"
    assert store.finalize_calls == [("run_x", "action-1")]
    assert store.user_ids[-1] == "user-7"


def test_text_only_beta_rejects_finalize_tts_client(monkeypatch) -> None:
    client, store = _client_with_stub_store(monkeypatch)
    monkeypatch.setenv("RQC_TEXT_ONLY_BETA", "true")

    response = client.post(
        "/v1/runs/run-1/finalize",
        json={"clientActionId": "action-1", "ttsClientId": "voice-1"},
    )

    assert response.status_code == 422
    assert response.json()["detail"]["error"]["code"] == "TTS_DISABLED"
    assert store.finalize_calls == []


def test_message_and_finalize_openapi_describe_tts_by_the_switch_not_the_environment() -> None:
    schema = app_module.app.openapi()
    components = schema["components"]["schemas"]
    paths = schema["paths"]

    message_descriptions = [
        components["SendMessageBody"]["properties"]["ttsClientId"]["description"],
        paths["/v1/runs/{run_id}/messages"]["post"]["description"],
    ]
    for description in message_descriptions:
        normalized = description.lower()
        assert "rqc_text_only_beta" in normalized
        assert "reject" in normalized
        assert "production" not in normalized

    # Finalize settles only: it generates no terminal dialogue and speaks nothing, so
    # its `ttsClientId` is documented as accepted-but-ignored rather than merely legacy.
    finalize_descriptions = [
        components["FinalizeRunBody"]["properties"]["ttsClientId"]["description"],
        paths["/v1/runs/{run_id}/finalize"]["post"]["description"],
    ]
    for description in finalize_descriptions:
        normalized = description.lower()
        assert "deprecated" in normalized
        assert "ignored" in normalized
        assert "rqc_text_only_beta" in normalized
        assert "reject" in normalized
        assert "production" not in normalized


def test_text_only_beta_passes_missing_finalize_tts_client_to_store(monkeypatch) -> None:
    client, store = _client_with_stub_store(monkeypatch)
    monkeypatch.setenv("RQC_TEXT_ONLY_BETA", "true")

    response = client.post(
        "/v1/runs/run-1/finalize",
        json={"clientActionId": "action-1"},
    )

    assert response.status_code == 200
    assert store.finalize_tts_client_ids == [None]


def test_open_chapter_session_passes_user_display_name_through(monkeypatch) -> None:
    """세션 요청이 실어 온 사용자 이름이 run 까지 그대로 간다.

    지금까지 이름은 `DEFAULT_USER_PROFILE_DISPLAY_NAME` 상수 하나였다 — 프로세스에 하나뿐인
    `PipelineFactory`가 들고 있어서 누가 대화하든 캐릭터는 같은 이름으로 불렀다. 값이
    run 까지 닿는지를 여기서 못박는다.
    """
    client, store = _client_with_stub_store(monkeypatch)

    response = client.post(
        f"/v1/me/characters/{CHARACTER_UID}/chapters/{CHAPTER_UID}/session",
        headers={"Idempotency-Key": "key-1", "X-User-Id": "oauth-user-7"},
        json={"userDisplayName": "김도키"},
    )

    assert response.status_code < 400
    assert store.session_calls[-1]["user_display_name"] == "김도키"


def test_open_chapter_session_ignores_legacy_opening_line(monkeypatch) -> None:
    """옛 플랫폼이 보내던 `openingLine` 은 받아도 버린다 — 첫 마디의 정본은 챕터 콘텐츠다.

    필드를 스키마에서 지웠으므로 값이 store 까지 닿지 않아야 하고, 보냈다고 400 이
    나서도 안 된다(구 호출자 호환).
    """
    client, store = _client_with_stub_store(monkeypatch)

    response = client.post(
        f"/v1/me/characters/{CHARACTER_UID}/chapters/{CHAPTER_UID}/session",
        headers={"Idempotency-Key": "key-1", "X-User-Id": "oauth-user-7"},
        json={"openingLine": "어… 혹시 맞죠?"},
    )

    assert response.status_code < 400
    assert "opening_line" not in store.session_calls[-1]


def test_open_chapter_session_without_user_display_name_sends_none(monkeypatch) -> None:
    """안 보내면 None 이다. 그때는 워커가 예전 상수로 떨어진다."""
    client, store = _client_with_stub_store(monkeypatch)

    client.post(
        f"/v1/me/characters/{CHARACTER_UID}/chapters/{CHAPTER_UID}/session",
        headers={"Idempotency-Key": "key-2", "X-User-Id": "oauth-user-7"},
        json={},
    )

    assert store.session_calls[-1]["user_display_name"] is None
