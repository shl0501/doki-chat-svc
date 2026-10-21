"""`POST /v1/runs/{run_id}/locale` 계약: 열린 run의 언어 전환과 거절 코드."""

from __future__ import annotations

import pytest

from relationship_quest_chat.application.errors import (
    LocaleNotAvailable,
    LocaleSwitchIncompatible,
)
from relationship_quest_chat.ports.chapter_run_repository import (
    RunLocaleSwitchBusy,
    RunLocaleSwitchRejected,
)
from tests.support.http_app import install_app


class _Store:
    def __init__(self, exc: BaseException | None = None) -> None:
        self.exc = exc
        self.calls: list[tuple] = []

    def switch_locale(self, run_id, *, user_id, locale, voice_id):
        self.calls.append((run_id, user_id, locale, voice_id))
        if self.exc is not None:
            raise self.exc
        return {"runId": run_id, "locale": locale, "voiceId": voice_id, "switched": True}


def test_switch_passes_owner_locale_and_voice(monkeypatch) -> None:
    store = _Store()
    client = install_app(monkeypatch, store=store)

    response = client.post(
        "/v1/runs/run-1/locale",
        json={"locale": "hi", "voiceId": "voice-hi"},
        headers={"X-User-Id": "user-1"},
    )

    assert response.status_code == 200
    assert response.json() == {
        "runId": "run-1", "locale": "hi", "voiceId": "voice-hi", "switched": True,
    }
    assert store.calls == [("run-1", "user-1", "hi", "voice-hi")]


@pytest.mark.parametrize(
    ("exc", "code", "retryable"),
    [
        (LocaleNotAvailable("no hi copy"), "LOCALE_NOT_AVAILABLE", False),
        (LocaleSwitchIncompatible("assessment"), "LOCALE_SWITCH_INCOMPATIBLE", False),
        (RunLocaleSwitchBusy("assessment in progress"), "RUN_LOCALE_SWITCH_BUSY", True),
        (RunLocaleSwitchRejected("not ACTIVE"), "RUN_LOCALE_SWITCH_REJECTED", False),
    ],
)
def test_refusals_are_conflicts(monkeypatch, exc, code, retryable) -> None:
    client = install_app(monkeypatch, store=_Store(exc), raise_server_exceptions=False)

    response = client.post("/v1/runs/run-1/locale", json={"locale": "hi", "voiceId": None})

    assert response.status_code == 409
    error = response.json()["detail"]["error"]
    assert error["code"] == code
    assert error["retryable"] is retryable


def test_unsupported_locale_is_rejected_before_the_store(monkeypatch) -> None:
    store = _Store()
    client = install_app(monkeypatch, store=store, raise_server_exceptions=False)

    response = client.post("/v1/runs/run-1/locale", json={"locale": "xx"})

    assert response.status_code == 400
    assert response.json()["detail"]["error"]["code"] == "LOCALE_UNSUPPORTED"
    assert store.calls == []
