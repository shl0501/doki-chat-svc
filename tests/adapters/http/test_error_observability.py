"""오류 응답 하나가 원인을 남기는지: `http.error_mapped`, 5xx 경고 줄, 완료 이벤트의 errorCode.

운영에서 콘텐츠 릴리스 결함으로 세션 생성 500이 3,204건 났는데 원인 로그가 없었다. 이 시험은
그 경로(매핑된 예외 → 응답)에서 무엇이 남는지와, 플래그가 꺼져 있으면 아무것도 늘지 않는지를 본다.
"""

from __future__ import annotations

import json
import logging

import pytest
from fastapi.testclient import TestClient

from relationship_quest_chat.application.errors import (
    CatalogUnresolvable,
    CharacterNotFound,
    ContentNotPublished,
    ContentReleaseInvalid,
    InvalidPagination,
)
from relationship_quest_chat.ports.content_registry import ContentSourceError
from tests.support.http_app import install_app

FLAG = "RQC_ERROR_OBSERVABILITY_ENABLED"
HTTP_ERRORS_LOGGER = "relationship_quest_chat.adapters.http.http_errors"
CONTEXT = {
    "characterUid": "c6fca6ba-406f-4ec2-a3dd-9677f7215dfe",
    "chapterUid": "0b0f6c1e-2f38-4a51-9a39-7f1d1fd0a9a1",
    "locale": "ko",
    "releaseId": "release-" + "a" * 32,
}


class _RaisingCatalog:
    def __init__(self, exc: BaseException) -> None:
        self.exc = exc

    def list_characters(self, *, limit: int = 20, cursor: str | None = None):
        raise self.exc


def _client(monkeypatch, exc: BaseException, *, enabled: bool) -> TestClient:
    monkeypatch.setenv(FLAG, "true" if enabled else "false")
    return install_app(monkeypatch, store=_RaisingCatalog(exc), raise_server_exceptions=False)


def _events(caplog: pytest.LogCaptureFixture, name: str) -> list[dict[str, object]]:
    found = []
    for record in caplog.records:
        message = record.getMessage()
        if message.startswith('{"'):
            payload = json.loads(message)
            if payload.get("event") == name:
                found.append(payload)
    return found


def _warning_lines(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [
        record
        for record in caplog.records
        if record.name == HTTP_ERRORS_LOGGER and record.levelno == logging.WARNING
    ]


def _content_release_invalid() -> ContentReleaseInvalid:
    exc = ContentReleaseInvalid("recommendation role differs from chapter pin")
    exc.content_context = dict(CONTEXT)  # type: ignore[attr-defined]
    return exc


def test_content_release_failure_names_its_cause_and_content(
    monkeypatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    client = _client(monkeypatch, _content_release_invalid(), enabled=True)

    response = client.get("/v1/characters", headers={"X-Request-Id": "req-obs-1"})

    assert response.status_code == 500
    assert response.json()["detail"]["error"]["code"] == "CONTENT_RELEASE_INVALID"
    assert _events(caplog, "http.error_mapped") == [
        {
            "schemaVersion": "rqc-ops-event-v1",
            "event": "http.error_mapped",
            "httpStatus": 500,
            "errorCode": "CONTENT_RELEASE_INVALID",
            "exceptionType": "ContentReleaseInvalid",
            "route": "/v1/characters",
            "requestId": "req-obs-1",
            **CONTEXT,
        }
    ]
    [warning] = _warning_lines(caplog)
    assert warning.getMessage() == (
        "http.error_mapped CONTENT_RELEASE_INVALID ContentReleaseInvalid: "
        "recommendation role differs from chapter pin"
    )
    assert warning.exc_info is not None
    [completed] = _events(caplog, "http.request.completed")
    assert completed["errorCode"] == "CONTENT_RELEASE_INVALID"
    assert completed["statusClass"] == "5xx"
    assert completed["requestId"] == "req-obs-1"


@pytest.mark.parametrize(
    ("exc", "status", "code"),
    [
        (CatalogUnresolvable("catalog entry cannot be read"), 500, "CATALOG_UNRESOLVABLE"),
        (ContentSourceError("content source failed"), 500, "CATALOG_UNRESOLVABLE"),
        (ContentNotPublished("content has not been published"), 503, "CONTENT_NOT_PUBLISHED"),
        (CharacterNotFound("missing"), 404, "CHARACTER_NOT_FOUND"),
        (InvalidPagination("bad cursor"), 400, "INVALID_PAGINATION"),
    ],
)
def test_representative_mapped_errors_emit_a_valid_event(
    monkeypatch,
    caplog: pytest.LogCaptureFixture,
    exc: BaseException,
    status: int,
    code: str,
) -> None:
    caplog.set_level(logging.INFO)
    client = _client(monkeypatch, exc, enabled=True)

    response = client.get("/v1/characters")

    assert response.status_code == status
    [event] = _events(caplog, "http.error_mapped")
    assert event["httpStatus"] == status
    assert event["errorCode"] == code
    assert event["exceptionType"] == type(exc).__name__
    assert isinstance(event["requestId"], str)
    [completed] = _events(caplog, "http.request.completed")
    assert completed["errorCode"] == code
    # 4xx는 이벤트만 남긴다. 예외 메시지 줄은 5xx에만 있다.
    assert len(_warning_lines(caplog)) == (1 if status >= 500 else 0)


def test_flag_off_keeps_logging_unchanged(monkeypatch, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    client = _client(monkeypatch, _content_release_invalid(), enabled=False)

    response = client.get("/v1/characters")

    assert response.status_code == 500
    assert _events(caplog, "http.error_mapped") == []
    assert _warning_lines(caplog) == []
    [completed] = _events(caplog, "http.request.completed")
    assert "errorCode" not in completed


def test_invalid_content_context_is_dropped_and_the_event_still_lands(
    monkeypatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    exc = ContentReleaseInvalid("broken")
    exc.content_context = {**CONTEXT, "locale": "not a locale"}  # type: ignore[attr-defined]
    client = _client(monkeypatch, exc, enabled=True)

    response = client.get("/v1/characters")

    assert response.status_code == 500
    [event] = _events(caplog, "http.error_mapped")
    assert event["errorCode"] == "CONTENT_RELEASE_INVALID"
    assert not CONTEXT.keys() & event.keys()


def test_warning_line_folds_and_truncates_the_exception_message(
    monkeypatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    client = _client(monkeypatch, ContentReleaseInvalid("line\n" * 200), enabled=True)

    client.get("/v1/characters")

    [warning] = _warning_lines(caplog)
    detail = warning.getMessage().split(": ", 1)[1]
    assert "\n" not in detail
    assert len(detail) == 300

