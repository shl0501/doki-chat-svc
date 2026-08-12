"""FastAPI route-contract tests for `poc_api.app` — Task 5's app-layer wiring:
`carryoverFromRunId` passthrough on `POST /v1/runs`, the new `GET
/v1/carryover-options`, and the `PocGenerationFailure -> 502 GENERATION_FAILED`
mapping (replacing the interim 400 mapping from Task 4).

Uses a stub store (not `PocRunStore`) so these tests exercise only the HTTP
contract — pipeline wiring itself is covered by `tests/test_poc_live_generation.py`.
`tests/test_poc_app.py` separately pins the import-without-`GEMINI_API_KEY`
constraint; this file does not repeat it.
"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from relationship_quest_chat.poc_api import app as app_module
from relationship_quest_chat.poc_api.service import (
    DEFAULT_POC_USER_ID,
    PocGenerationFailure,
)


class _StubStore:
    """A `PocRunStore`-shaped double.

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
        self.carryover_calls: list[tuple[str, str]] = []
        self.send_message_calls: list[tuple[str, str]] = []
        self.user_ids: list[str] = []
        self.client_message_ids: list[str | None] = []
        self.generation_failure: PocGenerationFailure | None = None
        self.provider_unconfigured: RuntimeError | None = None

    def create(
        self,
        *,
        character_id: str,
        chapter_id: str,
        meeting_context: str | None = None,
        carryover_from_run_id: str | None = None,
        user_id: str = DEFAULT_POC_USER_ID,
    ) -> dict[str, Any]:
        self.create_calls.append(
            {
                "character_id": character_id,
                "chapter_id": chapter_id,
                "meeting_context": meeting_context,
                "carryover_from_run_id": carryover_from_run_id,
            }
        )
        self.user_ids.append(user_id)
        if self.provider_unconfigured is not None:
            raise self.provider_unconfigured
        return {"runId": "run_stub"}

    def get(self, run_id: str, *, user_id: str = DEFAULT_POC_USER_ID) -> dict[str, Any]:
        self.user_ids.append(user_id)
        return {"runId": run_id}

    def carryover_options(
        self, character_id: str, chapter_id: str, *, user_id: str = DEFAULT_POC_USER_ID
    ) -> dict[str, Any]:
        self.carryover_calls.append((character_id, chapter_id))
        self.user_ids.append(user_id)
        if chapter_id == "NOT_A_CHAPTER":
            raise ValueError(f"unknown chapterId: {chapter_id}")
        return {"chapterId": chapter_id, "options": [], "ineligible": []}

    def send_message(
        self,
        run_id: str,
        user_message: str,
        *,
        user_id: str = DEFAULT_POC_USER_ID,
        client_message_id: str | None = None,
    ) -> dict[str, Any]:
        self.send_message_calls.append((run_id, user_message))
        self.user_ids.append(user_id)
        self.client_message_ids.append(client_message_id)
        if self.generation_failure is not None:
            raise self.generation_failure
        return {"runId": run_id}


def _client_with_stub_store(monkeypatch) -> tuple[TestClient, _StubStore]:
    store = _StubStore()
    monkeypatch.setattr(app_module, "_store", store)
    return TestClient(app_module.app), store


def test_create_run_passes_carryover_from_run_id_through(monkeypatch) -> None:
    client, store = _client_with_stub_store(monkeypatch)

    response = client.post(
        "/v1/runs",
        json={
            "characterId": "han-seoyun",
            "chapterId": "FIRST_DATE_MUSICAL",
            "carryoverFromRunId": "run_ch1_pass",
        },
    )

    assert response.status_code == 200
    assert store.create_calls == [
        {
            "character_id": "han-seoyun",
            "chapter_id": "FIRST_DATE_MUSICAL",
            "meeting_context": None,
            "carryover_from_run_id": "run_ch1_pass",
        }
    ]


def test_create_run_without_carryover_field_defaults_to_none(monkeypatch) -> None:
    client, store = _client_with_stub_store(monkeypatch)

    response = client.post(
        "/v1/runs",
        json={"characterId": "han-seoyun", "chapterId": "FIRST_MEETING_CAFE"},
    )

    assert response.status_code == 200
    assert store.create_calls[0]["carryover_from_run_id"] is None


def test_carryover_options_returns_store_payload(monkeypatch) -> None:
    client, store = _client_with_stub_store(monkeypatch)

    response = client.get(
        "/v1/carryover-options", params={"chapterId": "FIRST_DATE_MUSICAL"}
    )

    assert response.status_code == 200
    assert response.json() == {
        "chapterId": "FIRST_DATE_MUSICAL",
        "options": [],
        "ineligible": [],
    }
    assert store.carryover_calls == [("han-seoyun", "FIRST_DATE_MUSICAL")]


def test_carryover_options_passes_explicit_character_id(monkeypatch) -> None:
    client, store = _client_with_stub_store(monkeypatch)

    response = client.get(
        "/v1/carryover-options",
        params={
            "characterId": "wang-dagyeong",
            "chapterId": "FIRST_DATE_MUSICAL",
        },
    )

    assert response.status_code == 200
    assert store.carryover_calls == [("wang-dagyeong", "FIRST_DATE_MUSICAL")]


def test_create_run_missing_provider_key_maps_to_503(monkeypatch) -> None:
    """`_LazyPipelineFactory._ensure()` -> `build_role_clients()` raises a bare
    `RuntimeError` naming the missing `apiKeyEnv` variable when it is unset.
    `create_run` previously caught only `ValueError`, so that RuntimeError fell
    through to FastAPI's unhandled-exception path (a bare 500 with no error
    body). This pins the same `RuntimeError` -> 503 `PROVIDER_UNCONFIGURED`
    mapping, offline, via a stub store whose `create()` raises it directly."""
    client, store = _client_with_stub_store(monkeypatch)
    store.provider_unconfigured = RuntimeError(
        "model config dialogue-gemini-3-6-flash-minimal-v1 requires environment "
        "variable GEMINI_API_KEY; copy .env.example to .env and set it"
    )

    response = client.post(
        "/v1/runs",
        json={"characterId": "han-seoyun", "chapterId": "FIRST_MEETING_CAFE"},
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


def test_carryover_options_unknown_chapter_is_400(monkeypatch) -> None:
    client, _store = _client_with_stub_store(monkeypatch)

    response = client.get(
        "/v1/carryover-options", params={"chapterId": "NOT_A_CHAPTER"}
    )

    assert response.status_code == 400
    assert response.json()["detail"]["error"]["code"] == "BAD_REQUEST"


def test_generation_failure_maps_to_502(monkeypatch) -> None:
    client, store = _client_with_stub_store(monkeypatch)
    store.generation_failure = PocGenerationFailure(
        stage="FINAL_DIALOGUE", turn_unchanged=False
    )

    response = client.post("/v1/runs/run_x/messages", json={"userMessage": "안녕하세요"})

    assert response.status_code == 502
    body = response.json()
    assert body["detail"]["error"] == {
        "code": "GENERATION_FAILED",
        "stage": "FINAL_DIALOGUE",
        "retryable": True,
        "turnUnchanged": False,
    }
