from __future__ import annotations

import json
from urllib.error import HTTPError

import pytest

from relationship_quest_chat.adapters.outbound.catalog import (
    OUTBOUND_INTERNAL_APIS,
    VOD_RENDER,
)
from relationship_quest_chat.adapters.outbound.vod import (
    HttpVodClient,
    LocalVodClient,
    VodHttpError,
    vod_client_for,
)
from relationship_quest_chat.chat_generation_worker.loop import chapter_session_history
from relationship_quest_chat.config import RuntimeSettings
from tests.test_split_serde import _start


class _Response:
    def __init__(self, payload: object) -> None:
        self._raw = json.dumps(payload).encode()

    def read(self) -> bytes:
        return self._raw

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *args: object) -> None:
        return None


def test_outbound_catalog_lists_vod_render_with_history_and_full_text() -> None:
    assert VOD_RENDER.service == "vod-svc"
    assert VOD_RENDER.method == "POST"
    assert VOD_RENDER.path == "/v1/render"
    assert VOD_RENDER.request_fields == ("history", "text")
    assert VOD_RENDER.response_fields == ("videoUrl",)
    assert VOD_RENDER.wired is True
    assert VOD_RENDER in OUTBOUND_INTERNAL_APIS


def test_http_vod_posts_session_history_and_the_full_new_line() -> None:
    seen: dict[str, object] = {}
    history = (
        {"role": "character", "text": "안녕하세요, 반가워요."},
        {"role": "user", "text": "안녕"},
    )

    def opener(request, timeout):
        seen["url"] = request.full_url
        seen["method"] = request.get_method()
        seen["body"] = json.loads(request.data)
        seen["timeout"] = timeout
        seen["token"] = request.get_header("X-rqc-internal-token")
        return _Response({"videoUrl": "https://cdn.example/v.mp4"})

    client = HttpVodClient(
        base_url="http://vod-svc:8080/",
        internal_token="svc-secret",
        timeout_seconds=30.0,
        opener=opener,
    )
    result = client.render_turn(
        "run_1",
        1,
        "preset/cafe",
        "  반가워요. 오늘 좋아요.  ",
        history=history,
    )

    assert result.video_ref == "https://cdn.example/v.mp4"
    assert seen == {
        "url": "http://vod-svc:8080/v1/render",
        "method": "POST",
        "body": {
            "history": [
                {"role": "character", "text": "안녕하세요, 반가워요."},
                {"role": "user", "text": "안녕"},
            ],
            "text": "반가워요. 오늘 좋아요.",
        },
        "timeout": 30.0,
        "token": "svc-secret",
    }


def test_http_vod_rejects_a_body_without_video_url() -> None:
    client = HttpVodClient(
        base_url="http://vod-svc:8080",
        opener=lambda request, timeout: _Response({"ok": True}),
    )
    with pytest.raises(VodHttpError, match="videoUrl"):
        client.render_turn("run_1", 1, "preset/cafe", "안녕하세요.")


@pytest.mark.parametrize("status", [400, 404, 409, 429, 503])
def test_http_vod_preserves_status_and_retryability(status: int) -> None:
    def rejecting(request, timeout):
        raise HTTPError(request.full_url, status, "rejected", hdrs=None, fp=None)

    with pytest.raises(VodHttpError) as caught:
        HttpVodClient(base_url="http://vod-svc:8080", opener=rejecting).render_turn(
            "run_1", 1, "preset/cafe", "안녕하세요."
        )

    assert caught.value.status_code == status
    assert caught.value.retryable is (status == 429 or status >= 500)


def test_factory_uses_local_stub_until_a_base_url_is_set() -> None:
    assert isinstance(vod_client_for(base_url=None), LocalVodClient)
    assert isinstance(vod_client_for(base_url="http://vod-svc:8080"), HttpVodClient)
    assert (
        vod_client_for(base_url=None).render_turn("run_1", 2, "preset/cafe", "hi").video_ref
        == "local-video://run_1/2"
    )


def test_chapter_session_history_drops_the_new_character_line() -> None:
    runtime, snapshot = _start("run_1", "FIRST_MEETING_CAFE")
    snapshot = runtime.commit_dialogue(
        snapshot, user_message="안녕", character_dialogue="반가워요. 오늘 좋아요."
    )
    history = chapter_session_history(
        snapshot, generated_text="반가워요. 오늘 좋아요."
    )
    assert history[-1] == {"role": "user", "text": "안녕"}
    assert all(item["text"] != "반가워요. 오늘 좋아요." for item in history)
    if snapshot.opening_dialogue:
        assert history[0] == {"role": "character", "text": snapshot.opening_dialogue}


def test_settings_read_optional_vod_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RQC_VOD_BASE_URL", "https://vod.internal")
    monkeypatch.setenv("RQC_VOD_TIMEOUT_SECONDS", "45")
    settings = RuntimeSettings.from_env()
    assert settings.vod_base_url == "https://vod.internal"
    assert settings.vod_timeout_seconds == 45.0
