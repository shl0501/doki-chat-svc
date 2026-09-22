"""Typed use-case exceptions map through one HTTP table.

Route handlers no longer translate KeyError/ValueError themselves. The table in
`adapters/http/http_errors.py` is the contract.
"""

from __future__ import annotations

import ast

import pytest
from fastapi.testclient import TestClient

from relationship_quest_chat.adapters.http.http_errors import HTTP_EXCEPTION_TABLE
from relationship_quest_chat.adapters.http.service import DEFAULT_LOCAL_USER_ID
from relationship_quest_chat.application.errors import (
    AssessmentBarrierTimeout,
    BadRequest,
    ChapterNotFound,
    ChapterNotInCharacter,
    CharacterNotFound,
    ContentNotPublished,
    ContentReleaseInvalid,
    GenerationFailure,
    InvalidPagination,
    LocaleNotAvailable,
    OpeningWindowClosed,
    RunNotFound,
)
from tests.support.http_app import install_app
from tests.support.paths import PACKAGE_DIR

SRC = PACKAGE_DIR

_FORBIDDEN_ROUTE_EXCEPTIONS = {
    "KeyError",
    "ValueError",
    "PermissionError",
    "RuntimeError",
    "GenerationInProgress",
    "AssessmentBarrierTimeout",
    "GenerationFailure",
    "ConcurrentRunUpdate",
    "ContentSourceError",
    "OpeningWindowClosed",
}


class _RaisingStore:
    def __init__(self, exc: BaseException) -> None:
        self.exc = exc

    def create(self, **kwargs):
        raise self.exc

    def get(self, run_id: str, *, user_id: str = DEFAULT_LOCAL_USER_ID):
        raise self.exc

    def accept_message(self, run_id: str, user_message: str, **kwargs):
        raise self.exc

    def finalize(self, run_id: str, **kwargs):
        raise self.exc

    def character_catalog(self, character_id: str):
        raise self.exc

    def list_characters(self, *, limit: int = 20, cursor: str | None = None):
        raise self.exc

    def character_journey(self, character_id: str, *, user_id: str):
        raise self.exc

    def resume_or_create_session(self, *args, **kwargs):
        raise self.exc


def _client(monkeypatch, exc: BaseException) -> TestClient:
    return install_app(monkeypatch, store=_RaisingStore(exc), raise_server_exceptions=False)


def _is_route_decorator(node: ast.expr) -> bool:
    call = node
    if isinstance(call, ast.Call):
        call = call.func
    if isinstance(call, ast.Attribute):
        return call.attr in {"get", "post", "put", "patch", "delete"}
    return False


def _except_type_names(handler: ast.ExceptHandler) -> set[str]:
    if handler.type is None:
        return {"Exception"}
    names: set[str] = set()

    def collect(expr: ast.expr) -> None:
        if isinstance(expr, ast.Name):
            names.add(expr.id)
        elif isinstance(expr, ast.Attribute):
            names.add(expr.attr)
        elif isinstance(expr, ast.Tuple):
            for item in expr.elts:
                collect(item)

    collect(handler.type)
    return names


def test_http_table_does_not_map_ambiguous_builtins() -> None:
    mapped = {exc_type for exc_type, _mapping in HTTP_EXCEPTION_TABLE}
    assert KeyError not in mapped
    assert ValueError not in mapped
    assert RuntimeError not in mapped
    assert PermissionError not in mapped


def test_http_routes_do_not_translate_use_case_exceptions() -> None:
    tree = ast.parse((SRC / "adapters" / "http" / "app.py").read_text())
    leaked: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if not any(_is_route_decorator(decorator) for decorator in node.decorator_list):
            continue
        if node.name == "ready":
            continue
        for child in ast.walk(node):
            if not isinstance(child, ast.ExceptHandler):
                continue
            overlap = _except_type_names(child) & _FORBIDDEN_ROUTE_EXCEPTIONS
            leaked.extend(f"{node.name}:{name}" for name in sorted(overlap))
    assert leaked == []


def test_character_not_found_is_not_run_not_found(monkeypatch) -> None:
    missing_uid = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    missing_character = _client(
        monkeypatch, CharacterNotFound(f"unknown characterUid: {missing_uid}")
    )
    catalog = missing_character.get(f"/v1/characters/{missing_uid}")
    journey = missing_character.get(f"/v1/me/characters/{missing_uid}/journey")
    create = missing_character.post(
        "/v1/runs",
        json={
            "characterUid": missing_uid,
            "chapterUid": "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
        },
    )

    assert catalog.status_code == journey.status_code == create.status_code == 404
    assert catalog.json()["detail"]["error"]["code"] == "CHARACTER_NOT_FOUND"
    assert "unknown characterUid" in catalog.json()["detail"]["error"]["message"]
    assert journey.json()["detail"]["error"]["message"] == "character not found"

    missing_run = _client(monkeypatch, RunNotFound("run_x"))
    gotten = missing_run.get("/v1/runs/run_x")
    sent = missing_run.post(
        "/v1/runs/run_x/messages",
        json={"userMessage": "hi", "clientMessageId": "cmid-1"},
    )

    assert gotten.status_code == sent.status_code == 404
    assert gotten.json()["detail"]["error"] == {
        "code": "RUN_NOT_FOUND",
        "message": "session not found",
        "retryable": False,
        "runId": "run_x",
    }
    assert sent.json()["detail"]["error"]["turnUnchanged"] is True
    assert "turnUnchanged" not in gotten.json()["detail"]["error"]




def test_generation_failure_and_barrier_keep_stage_envelopes(monkeypatch) -> None:
    generation = _client(
        monkeypatch, GenerationFailure(stage="DIALOGUE", turn_unchanged=True)
    ).post(
        "/v1/runs/run_x/messages",
        json={"userMessage": "hi", "clientMessageId": "cmid-2"},
    )
    barrier = _client(
        monkeypatch,
        AssessmentBarrierTimeout(
            run_id="run_x",
            cutoff_turn=3,
            assessed_through_turn=1,
            waited_seconds=10.0,
            turn_unchanged=False,
        ),
    ).post(
        "/v1/runs/run_x/finalize",
        json={"clientActionId": "action-1"},
    )

    assert generation.status_code == 502
    assert generation.json()["detail"]["error"] == {
        "code": "GENERATION_FAILED",
        "stage": "DIALOGUE",
        "retryable": True,
        "turnUnchanged": True,
    }
    assert barrier.status_code == 503
    assert barrier.json()["detail"]["error"] == {
        "code": "FINAL_BARRIER_TIMEOUT",
        "retryable": True,
        "turnUnchanged": False,
    }


def test_bad_request_is_not_runtime_error(monkeypatch) -> None:
    client = _client(monkeypatch, BadRequest("chapter is not in this character's quest"))
    response = client.post(
        "/v1/runs",
        json={
            "characterUid": "c6fca6ba-406f-4ec2-a3dd-9677f7215dfe",
            "chapterUid": "4a0d2292-c644-42ad-852f-97a892854fdd",
        },
    )

    assert response.status_code == 400
    assert response.json()["detail"]["error"]["code"] == "BAD_REQUEST"


def test_missing_chapter_has_a_distinct_not_found_code(monkeypatch) -> None:
    response = _client(
        monkeypatch,
        ChapterNotFound("4a0d2292-c644-42ad-852f-97a892854fdd"),
    ).post(
        "/v1/me/characters/c6fca6ba-406f-4ec2-a3dd-9677f7215dfe/"
        "chapters/4a0d2292-c644-42ad-852f-97a892854fdd/session",
        json={},
        headers={"Idempotency-Key": "missing-chapter"},
    )

    assert response.status_code == 404
    assert response.json()["detail"]["error"] == {
        "code": "CHAPTER_NOT_FOUND",
        "message": "4a0d2292-c644-42ad-852f-97a892854fdd",
        "retryable": False,
    }


def test_session_keeps_the_journey_specific_chapter_mismatch_code(monkeypatch) -> None:
    response = _client(
        monkeypatch,
        ChapterNotInCharacter("chapter is not bound by selected character"),
    ).post(
        "/v1/me/characters/c6fca6ba-406f-4ec2-a3dd-9677f7215dfe"
        "/chapters/4a0d2292-c644-42ad-852f-97a892854fdd/session",
        headers={"Idempotency-Key": "key-1"},
        json={},
    )

    assert response.status_code == 400
    assert response.json()["detail"]["error"]["code"] == "CHAPTER_NOT_IN_CHARACTER"


def test_locale_not_available_is_a_conflict(monkeypatch) -> None:
    """발행물이 없는 언어는 409 다 — 세션을 막는 충돌이고 재시도로 해소되지 않는다."""
    response = _client(
        monkeypatch,
        LocaleNotAvailable(
            "chapter 4a0d2292-c644-42ad-852f-97a892854fdd has no en content in this release"
        ),
    ).post(
        "/v1/me/characters/c6fca6ba-406f-4ec2-a3dd-9677f7215dfe"
        "/chapters/4a0d2292-c644-42ad-852f-97a892854fdd/session",
        json={},
        headers={"Idempotency-Key": "locale-not-available"},
    )

    assert response.status_code == 409
    assert response.json()["detail"]["error"] == {
        "code": "LOCALE_NOT_AVAILABLE",
        "message": "chapter 4a0d2292-c644-42ad-852f-97a892854fdd has no en content in this release",
        "retryable": False,
    }


def test_ja_locale_maps_unavailable_content_to_conflict(monkeypatch) -> None:
    """지원 토큰 ja에 대해 저장소의 LocaleNotAvailable을 HTTP 409로 매핑한다."""
    response = _client(
        monkeypatch,
        LocaleNotAvailable(
            "chapter 4a0d2292-c644-42ad-852f-97a892854fdd has no ja content in this release"
        ),
    ).post(
        "/v1/runs",
        json={
            "characterUid": "c6fca6ba-406f-4ec2-a3dd-9677f7215dfe",
            "chapterUid": "4a0d2292-c644-42ad-852f-97a892854fdd",
            "locale": "ja",
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"]["error"] == {
        "code": "LOCALE_NOT_AVAILABLE",
        "message": "chapter 4a0d2292-c644-42ad-852f-97a892854fdd has no ja content in this release",
        "retryable": False,
    }


@pytest.mark.parametrize("limit", ["0", "101", "not-a-number"])
def test_invalid_character_list_limit_is_invalid_pagination(monkeypatch, limit: str) -> None:
    response = _client(monkeypatch, AssertionError("store must not be called")).get(
        "/v1/characters", params={"limit": limit}
    )

    assert response.status_code == 400
    assert response.json()["detail"]["error"]["code"] == "INVALID_PAGINATION"


def test_invalid_character_list_cursor_is_invalid_pagination(monkeypatch) -> None:
    response = _client(monkeypatch, InvalidPagination("invalid catalog cursor")).get(
        "/v1/characters", params={"cursor": "not-an-opaque-cursor"}
    )

    assert response.status_code == 400
    assert response.json()["detail"]["error"] == {
        "code": "INVALID_PAGINATION",
        "message": "invalid catalog cursor",
        "retryable": False,
    }


@pytest.mark.parametrize(
    ("error", "status_code", "code", "retryable"),
    [
        (ContentNotPublished("content has not been published"), 503, "CONTENT_NOT_PUBLISHED", True),
        (
            ContentReleaseInvalid("published aggregate is corrupt"),
            500,
            "CONTENT_RELEASE_INVALID",
            False,
        ),
    ],
)
def test_catalog_release_failures_keep_distinct_http_meanings(
    monkeypatch,
    error: BaseException,
    status_code: int,
    code: str,
    retryable: bool,
) -> None:
    response = _client(monkeypatch, error).get("/v1/characters")

    assert response.status_code == status_code
    assert response.json()["detail"]["error"] == {
        "code": code,
        "message": str(error),
        "retryable": retryable,
    }


def test_bare_key_error_is_not_silently_mapped(monkeypatch) -> None:
    client = _client(monkeypatch, KeyError("run_x"))
    response = client.get("/v1/runs/run_x")

    assert response.status_code == 500
    assert "RUN_NOT_FOUND" not in response.text


def test_opening_window_closed_is_a_non_retryable_conflict(monkeypatch) -> None:
    response = _client(monkeypatch, OpeningWindowClosed("opening window closed")).post(
        "/v1/runs/run_x/messages",
        json={"userMessage": "hi", "clientMessageId": "cmid-open"},
    )

    assert response.status_code == 409
    error = response.json()["detail"]["error"]
    assert error["code"] == "OPENING_WINDOW_CLOSED"
    assert error["retryable"] is False
    assert error["turnUnchanged"] is True
