"""턴 카메라 관찰 — HTTP로 받아 이번 턴 프롬프트에만 쓰고, 어디에도 남기지 않는다.

`messages:stream` → InlineGenerationService → PipelineTextGenerator → 대화 프롬프트 입력까지
실제 경로를 메모리 저장소 위에서 돌린다. 모델 파이프라인만 프롬프트 입력을 기록하는 가짜다.
"""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace

import pytest

from relationship_quest_chat.adapters.http import generation_sse as generation_sse_module
from relationship_quest_chat.adapters.http.service import RunStore
from relationship_quest_chat.application.chapter_generation import DialogueCompleted
from relationship_quest_chat.application.dialogue import PipelineTextGenerator
from relationship_quest_chat.domain.prompting.observation import (
    ObservationItem,
    observation_vocabulary,
)
from tests.support.content import OTHER_ACTIVE_CH1_UID, OTHER_ACTIVE_CHARACTER_UID
from tests.support.http_app import LOCAL_ENV, install_app
from tests.support.inline_fakes import inline_service_for
from tests.support.scripted_pipeline import ScriptedPipeline, ScriptedPipelineFactory

_USER_TEXT = "오늘 좀 피곤해요."
_OBSERVATION = {
    "v": 1,
    "camera": "on",
    "items": [
        {"key": "face.smile", "ago_s": 0.0, "for_s": 3.4},
        {"key": "hand.v_sign", "ago_s": 0.0, "for_s": 2.0, "side": "right", "where": "beside_face"},
        {"key": "head.nod", "ago_s": 2.5},
        {"key": "made.up", "ago_s": 0.0},
    ],
}
_KO_PHRASES = tuple(
    observation_vocabulary()["keys"][key]["text"]["ko"]
    for key in ("face.smile", "hand.v_sign", "head.nod")
)
_TRACES = ("face.smile", "hand.v_sign", "head.nod", "beside_face", "observation", *_KO_PHRASES)


class _RecordingPipeline:
    def __init__(self) -> None:
        self.prompt_inputs: list[object] = []

    async def stream_dialogue(self, *, persona, prompt_input):
        self.prompt_inputs.append(prompt_input)
        yield DialogueCompleted(SimpleNamespace(dialogue="그랬구나, 푹 쉬어요.", completion=None))


class _Factory:
    user_display_name = "사용자"

    def __init__(self, pipeline: _RecordingPipeline) -> None:
        self._pipeline = pipeline

    def make(self, **_kwargs):
        return self._pipeline


@pytest.fixture
def harness(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(generation_sse_module, "ASSESSMENT_GRACE_SECONDS", 0.0)
    store = RunStore(pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()))
    store.create(
        character_uid=OTHER_ACTIVE_CHARACTER_UID,
        chapter_uid=OTHER_ACTIVE_CH1_UID,
        run_id="run_1",
        user_id="user_1",
    )
    pipeline = _RecordingPipeline()
    repository = store._repository
    service, calls, _capacity = inline_service_for(
        repository, PipelineTextGenerator(repository, _Factory(pipeline))
    )
    client = install_app(monkeypatch, store=store, inline=service, env=LOCAL_ENV)
    yield SimpleNamespace(client=client, store=store, pipeline=pipeline, repository=repository)

    async def close():
        await service.aclose()
        await calls.close()

    asyncio.run(close())


def _send(harness, observation, *, message_id: str = "m_1"):
    body = {"userMessage": _USER_TEXT, "clientMessageId": message_id}
    if observation is not None:
        body["observation"] = observation
    return harness.client.post(
        "/v1/runs/run_1/messages:stream", json=body, headers={"X-User-Id": "user_1"}
    )


def test_observation_reaches_only_this_turns_prompt(harness, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    response = _send(harness, _OBSERVATION)

    assert response.status_code == 200
    assert "event: output_ready" in response.text
    [prompt_input] = harness.pipeline.prompt_inputs
    assert prompt_input.current_user_message == _USER_TEXT
    assert prompt_input.observation_locale == "ko"
    assert prompt_input.observation == (
        ObservationItem("hand.v_sign", 0.0, for_s=2.0, side="right", where="beside_face"),
        ObservationItem("head.nod", 2.5),
        ObservationItem("face.smile", 0.0, for_s=3.4),
    )

    # 생성 작업·대화 기록·평가 대기열·durable event·로그·SSE 어디에도 관찰이 없다.
    job = harness.repository.generation_job_for_message("run_1", "m_1")
    assert job.user_text == _USER_TEXT
    turn = harness.repository.load_run("run_1").snapshot.dialogue_turns[-1]
    assert turn.user_message == _USER_TEXT
    events = harness.store.generation_events("run_1", user_id="user_1", after_event_id=0)
    persisted = repr(vars(harness.repository)) + repr(events)
    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert _USER_TEXT in persisted and "generation.accepted" in logged
    for trace in _TRACES:
        assert trace not in persisted
        assert trace not in logged
        assert trace not in response.text


@pytest.mark.parametrize(
    "observation",
    [
        None,
        {"v": 2, "camera": "on", "items": _OBSERVATION["items"]},
        {"v": 1, "camera": "off", "items": []},
        {"v": 1, "camera": "on", "items": "face.smile"},
        ["face.smile"],
        "camera on",
        7,
        True,
    ],
)
def test_missing_or_invalid_observation_never_fails_the_turn(harness, observation) -> None:
    response = _send(harness, observation)

    assert response.status_code == 200
    assert "event: output_ready" in response.text
    [prompt_input] = harness.pipeline.prompt_inputs
    assert prompt_input.observation == ()


def test_non_stream_accept_tolerates_observation(harness) -> None:
    response = harness.client.post(
        "/v1/runs/run_1/messages",
        json={"userMessage": _USER_TEXT, "clientMessageId": "m_x", "observation": _OBSERVATION},
        headers={"X-User-Id": "user_1"},
    )
    assert response.status_code == 202
    assert harness.pipeline.prompt_inputs == []
