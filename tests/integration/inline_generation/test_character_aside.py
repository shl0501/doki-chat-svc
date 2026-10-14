"""캐릭터가 먼저 건네는 한마디(aside) — 턴을 쓰지 않고 아무것도 저장하지 않는다.

`/aside` → InlineGenerationService → PipelineTextGenerator → 대화 프롬프트 입력까지 실제 경로를
메모리 저장소 위에서 돌린다. 모델 파이프라인만 프롬프트 입력을 기록하는 가짜다.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from relationship_quest_chat.adapters.http import generation_sse as generation_sse_module
from relationship_quest_chat.adapters.http.service import RunStore
from relationship_quest_chat.application.chapter_generation import DialogueCompleted
from relationship_quest_chat.application.dialogue import ASIDE_CUES, PipelineTextGenerator
from relationship_quest_chat.domain.prompting.observation import ObservationItem
from tests.support.content import OTHER_ACTIVE_CH1_UID, OTHER_ACTIVE_CHARACTER_UID
from tests.support.http_app import LOCAL_ENV, install_app
from tests.support.inline_fakes import inline_service_for
from tests.support.scripted_pipeline import ScriptedPipeline, ScriptedPipelineFactory

_ASIDE = "어? 지금 하트 한 거예요?"
_HEART = {
    "v": 1,
    "camera": "on",
    "items": [{"key": "hand.finger_heart", "ago_s": 0.4, "for_s": 1.0}],
}


class _RecordingPipeline:
    def __init__(self) -> None:
        self.prompt_inputs: list[object] = []

    def generate_dialogue(self, *, persona, prompt_input, **_kwargs):
        self.prompt_inputs.append(prompt_input)
        return SimpleNamespace(dialogue=_ASIDE, completion=None)

    async def stream_dialogue(self, *, persona, prompt_input):
        self.prompt_inputs.append(prompt_input)
        yield DialogueCompleted(SimpleNamespace(dialogue="그랬구나.", completion=None))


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


def _aside(harness, observation, *, user: str = "user_1"):
    return harness.client.post(
        "/v1/runs/run_1/aside", json={"observation": observation}, headers={"X-User-Id": user}
    )


def _used_turns(harness) -> int:
    return len(harness.repository.load_run("run_1").snapshot.dialogue_turns)


def test_aside_reacts_without_using_a_turn(harness) -> None:
    before = _used_turns(harness)

    response = _aside(harness, _HEART)

    assert response.status_code == 200, response.text
    assert response.json() == {"runId": "run_1", "dialogue": _ASIDE}
    [prompt_input] = harness.pipeline.prompt_inputs
    assert prompt_input.current_user_message == ASIDE_CUES["ko"]
    assert prompt_input.observation == (ObservationItem("hand.finger_heart", 0.4, for_s=1.0),)
    # 턴·대화 기록이 늘지 않는다.
    assert _used_turns(harness) == before
    assert _ASIDE not in repr(vars(harness.repository))


def test_next_turn_prompt_knows_the_aside(harness) -> None:
    observation = {
        "v": 1,
        "camera": "on",
        "items": [{"key": "hand.finger_heart", "ago_s": 3.0, "for_s": 1.0}],
        "asides": [{"key": "hand.finger_heart", "ago_s": 3.0, "text": _ASIDE}],
    }
    response = harness.client.post(
        "/v1/runs/run_1/messages:stream",
        json={"userMessage": "응 하트야", "clientMessageId": "m_1", "observation": observation},
        headers={"X-User-Id": "user_1"},
    )

    assert response.status_code == 200
    [prompt_input] = harness.pipeline.prompt_inputs
    assert prompt_input.observation == (
        ObservationItem("hand.finger_heart", 3.0, for_s=1.0, reacted=_ASIDE),
    )


def test_aside_needs_a_usable_observation(harness) -> None:
    assert _aside(harness, {"v": 1, "camera": "off", "items": []}).status_code == 400
    unknown = {"v": 1, "camera": "on", "items": [{"key": "made.up", "ago_s": 0}]}
    assert _aside(harness, unknown).status_code == 400
    assert harness.pipeline.prompt_inputs == []


def test_aside_is_owner_only(harness) -> None:
    assert _aside(harness, _HEART, user="someone_else").status_code == 404
    assert harness.pipeline.prompt_inputs == []
