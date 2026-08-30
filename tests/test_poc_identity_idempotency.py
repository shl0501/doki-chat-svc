"""태스크 6 — `X-User-Id` 소유자 검증과 `clientMessageId` 멱등(스펙 §11 2단계).

HTTP 경계부터 저장소까지 한 번에 지나가는 테스트다: `tests/test_poc_api_app.py`의 stub
store는 헤더가 store까지 실제로 흘러가는지를 증명하지 못하므로, 여기서는 진짜
`RunStore`를 `app._store`에 꽂고 `TestClient`로 호출한다. provider 호출은 여전히
없다(스크립트된 더블만).

멱등 검증의 핵심은 "같은 `clientMessageId` 재요청이 **스크립트를 소비하지 않는다**"는
것이다 — `ScriptedPipeline`은 준비된 스크립트를 넘겨 호출하면 즉시 `AssertionError`를
내므로, 재요청이 provider를 다시 부르면 이 파일의 테스트는 500으로 무너진다. 그 위에
호출 횟수까지 직접 고정한다.

소유·멱등의 실질은 저장소 계약이기도 하므로(`uq_dialogue_turns_client_msg` 부분 유니크
인덱스, `chapter_runs.user_id`) `repository` fixture로 in-memory와 (`RQC_DATABASE_URL`이
있으면) PostgreSQL 양쪽에 같은 스위트를 돌린다 — `tests/test_poc_store_persistence.py`와
같은 매개화다.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.http import app as app_module
from relationship_quest_chat.adapters.http.service import DEFAULT_LOCAL_USER_ID, RunStore
from relationship_quest_chat.application.errors import GenerationFailure
from relationship_quest_chat.assessment_worker.loop import AssessmentWorker, WorkerConfig
from relationship_quest_chat.chat_generation_worker.loop import GenerationWorker
from relationship_quest_chat.domain.chapter.models import ChapterStatus
from relationship_quest_chat.domain.turn_output import GenerationJob, TextSegment
from relationship_quest_chat.ports.turn_output import AudioResult, TtsUtterance, VideoResult
from tests.content_contracts import ACTIVE_CH1, ACTIVE_CH2, ACTIVE_CHARACTER_ID
from tests.test_poc_live_generation import (
    ScriptedPipeline,
    ScriptedPipelineFactory,
    StubAssessment,
    StubDialogue,
    final_dialogue_stage_failure,
    simple_assessment,
)
from tests.test_poc_store_persistence import (
    _CH1_PASS_MESSAGES,
    _CH1_PROPOSAL,
    _ch1_pass_pipeline,
)

_CREATE_CH1 = {"characterId": ACTIVE_CHARACTER_ID, "chapterId": ACTIVE_CH1}


class _ScriptedText:
    def __init__(self, pipeline: ScriptedPipeline) -> None:
        self._pipeline = pipeline

    def generate(self, job: GenerationJob, *, on_sentence=None) -> tuple[TextSegment, ...]:
        dialogue = self._pipeline._consume(self._pipeline._dialogue_script).dialogue
        segment = TextSegment(f"segment-{job.turn_no}", dialogue)
        if on_sentence is not None:
            on_sentence(segment)
        return (segment,)


class _Tts:
    def speak(self, utterance: TtsUtterance) -> AudioResult:
        return AudioResult(f"audio/{utterance.segment_id}")


class _Media:
    def render_turn(
        self,
        run_id: str,
        turn_no: int,
        preset_id: str,
        character_text: str,
        *,
        history=(),
    ) -> VideoResult:
        return VideoResult(f"video/{run_id}/{turn_no}")


def _drain_async_turn(repository, pipeline: ScriptedPipeline) -> None:
    """Run the durable text/presentation worker then project the assessment."""
    worker = GenerationWorker(
        repository, text=_ScriptedText(pipeline), tts=_Tts(), media=_Media()
    )
    assert worker.run_once() == 1
    worker = AssessmentWorker(
        repository=repository,
        pipeline_factory=ScriptedPipelineFactory(pipeline),
        content_source=FileContentSource(Path(__file__).resolve().parents[1] / "data"),
        config=WorkerConfig(),
    )
    assert worker.run_once() == 1


@pytest.fixture(params=["memory", pytest.param("postgres", marks=pytest.mark.pg)])
def repository(request):
    if request.param == "memory":
        from relationship_quest_chat.adapters.storage.in_memory import (
            InMemoryChapterRunRepository,
        )

        return InMemoryChapterRunRepository()
    if request.param == "postgres":
        # 빈 저장소 전제(계보 후보 목록을 센다) — 계약 스위트와 같은 `pg_clean`.
        engine = request.getfixturevalue("pg_clean")
        from tests.test_split_run_repository_contract import postgres_contract_repository

        return postgres_contract_repository(engine)
    raise AssertionError(request.param)


def _client(monkeypatch, repository, pipeline: ScriptedPipeline) -> TestClient:
    """`app._store`를 실제 store로 바꾼 `TestClient`."""

    store = RunStore(
        pipeline_factory=ScriptedPipelineFactory(pipeline), repository=repository
    )
    monkeypatch.setattr(app_module, "_store", store)
    return TestClient(app_module.app)


def _force_status(repository, run_id: str, status: str) -> None:
    """저장된 run의 status를 저장소 구현에 맞게 직접 바꾼다.

    in-memory는 `_runs`의 필드를 고치고, PostgreSQL은 같은 행을 SQL UPDATE로 고친다 —
    두 경로 모두 다음 요청이 저장소에서 다시 읽는 값을 바꾼다.
    """

    inner = getattr(repository, "_inner", repository)
    runs = getattr(inner, "_runs", None)
    if runs is not None:
        stored = runs[run_id]
        stored.run_fields = dict(stored.run_fields, status=status)
        return
    import sqlalchemy as sa

    engine = inner._engine
    with engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE runtime.chapter_runs SET status = :status WHERE id = :run_id"),
            {"status": status, "run_id": run_id},
        )


def _one_turn_pipeline() -> ScriptedPipeline:
    return ScriptedPipeline(
        dialogue_script=[StubDialogue("반가워요. 오늘 날씨가 참 좋네요.")],
        assess_script=[StubAssessment(simple_assessment())],
    )


def _two_turn_pipeline() -> ScriptedPipeline:
    return ScriptedPipeline(
        dialogue_script=[
            StubDialogue("반가워요. 오늘 날씨가 참 좋네요."),
            StubDialogue("저도 그런 날이 좋더라고요."),
        ],
        assess_script=[
            StubAssessment(simple_assessment()),
            StubAssessment(simple_assessment()),
        ],
    )


def test_other_users_run_is_hidden(monkeypatch, repository) -> None:
    """소유자가 아닌 사용자에게는 run이 **없는 것으로 보인다**(403이 아니라 404)."""

    client = _client(monkeypatch, repository, _one_turn_pipeline())
    created = client.post("/v1/runs", json=_CREATE_CH1, headers={"X-User-Id": "user-a"})
    run_id = created.json()["runId"]

    hidden = client.get(f"/v1/runs/{run_id}", headers={"X-User-Id": "user-b"})
    assert hidden.status_code == 404
    assert hidden.json()["detail"]["error"]["code"] == "RUN_NOT_FOUND"
    assert client.get(f"/v1/runs/{run_id}", headers={"X-User-Id": "user-a"}).status_code == 200


def test_finalize_of_an_abandoned_run_is_409_chapter_not_active(
    monkeypatch, repository
) -> None:
    """포기된 run의 finalize는 HTTP 409 CHAPTER_NOT_ACTIVE/retryable=false를 유지한다.

    정산 전용 재작성 전의 계약이 그랬고, 상태 자체가 되돌릴 수 없으므로 400
    RUNTIME_ERROR/retryable=true로 새는 것은 클라이언트에게 무의미한 재시도를 시킨다.
    """

    client = _client(monkeypatch, repository, _one_turn_pipeline())
    headers = {"X-User-Id": "user-a"}
    run_id = client.post("/v1/runs", json=_CREATE_CH1, headers=headers).json()["runId"]
    # 저장된 상태를 직접 바꾼다 — 매 요청이 저장소에서 run을 다시 읽는다.
    # ABANDONED로 가는 제품 API가 없으므로 저장소 종류별로 저장된 행을 직접 고친다.
    _force_status(repository, run_id, ChapterStatus.ABANDONED.value)

    response = client.post(
        f"/v1/runs/{run_id}/finalize",
        json={"clientActionId": "abandoned-action"},
        headers=headers,
    )

    assert response.status_code == 409
    error = response.json()["detail"]["error"]
    assert error["code"] == "CHAPTER_NOT_ACTIVE"
    assert error["retryable"] is False


def test_finalize_of_a_legacy_pending_final_run_is_409_chapter_not_active(
    monkeypatch, repository
) -> None:
    """레거시 pending_final run의 finalize도 409 CHAPTER_NOT_ACTIVE/retryable=false다.

    proposal은 커밋됐고 종단 대사만 없는 run이다. 정산 전용 finalize는 대사를 만들지
    않으므로 이 run을 끝낼 수 없다 — 400 RUNTIME_ERROR/retryable=true로 새면 절대
    성공할 수 없는 재시도를 client가 계속 하게 된다. 호환 격리이지 복구가 아니며,
    이 상태의 소유자는 레거시 send_message 재시도 경로 그대로다.

    이 상태는 제품 HTTP 경로로는 만들 수 없다 — POST /messages는 비동기 접수라
    제안형 문장도 일반 턴으로 처리한다. 그래서 레거시 동기 경로(store.send_message)로
    저장소에 그 shape을 만들어 두고, HTTP /finalize가 그것을 어떻게 답하는지만 본다.
    """

    pipeline = _ch1_pass_pipeline()
    # 종단 대사 생성만 실패시킨다 — 이 shape은 레거시 명시 제안 경로에서만 나온다.
    pipeline._final_script = [final_dialogue_stage_failure()]
    store = RunStore(
        pipeline_factory=ScriptedPipelineFactory(pipeline), repository=repository
    )
    monkeypatch.setattr(app_module, "_store", store)
    client = TestClient(app_module.app)
    headers = {"X-User-Id": "user-a"}
    run_id = client.post("/v1/runs", json=_CREATE_CH1, headers=headers).json()["runId"]
    for message in _CH1_PASS_MESSAGES:
        store.send_message(run_id, message, user_id="user-a")
    with pytest.raises(GenerationFailure):
        store.send_message(run_id, _CH1_PROPOSAL, user_id="user-a")
    stranded = repository.load_run(run_id, user_id="user-a").snapshot
    assert stranded.final_proposal is not None
    assert stranded.final_character_dialogue is None

    response = client.post(
        f"/v1/runs/{run_id}/finalize",
        json={"clientActionId": "legacy-pending-action"},
        headers=headers,
    )

    assert response.status_code == 409
    error = response.json()["detail"]["error"]
    assert error["code"] == "CHAPTER_NOT_ACTIVE"
    assert error["retryable"] is False


def test_product_messages_treat_proposal_like_text_as_an_ordinary_turn(
    monkeypatch, repository
) -> None:
    """제품 HTTP 경로는 제안형 문장도 그냥 일반 턴으로 처리한다 — pending_final을 못 만든다.

    POST /messages는 비동기 접수(202)이고 실제 대사는 generation worker가 만든다. 그
    워커에는 종단 라우팅도, begin_final_proposal도, 종단 대사 생성도 없다. 그래서
    "다음에 같이 뮤지컬 보러 가실래요?"처럼 레거시 라우터라면 FINAL_PROPOSAL로 갈
    문장을 보내도 run은 일반 턴 하나를 얻을 뿐이고, final_proposal은 끝까지 None이다.

    이것이 앞선 격리 테스트의 짝이다: 격리해야 하는 상태를 **제품 트래픽은 새로 만들지
    않는다**. 여기서 pending_final이 생긴다면 정산 전용 finalize가 영구히 끝낼 수 없는
    run을 제품이 매일 찍어내는 셈이 된다.
    """

    pipeline = ScriptedPipeline(
        dialogue_script=[StubDialogue("뮤지컬이라니, 생각만 해도 좋네요.")],
        assess_script=[StubAssessment(simple_assessment())],
        # 종단 생성은 한 번도 일어나면 안 된다 — 스크립트가 비어 있으므로 호출되면
        # ScriptedPipeline이 즉시 AssertionError를 낸다.
        final_script=[],
    )
    client = _client(monkeypatch, repository, pipeline)
    headers = {"X-User-Id": "user-a"}
    run_id = client.post("/v1/runs", json=_CREATE_CH1, headers=headers).json()["runId"]

    accepted = client.post(
        f"/v1/runs/{run_id}/messages",
        json={"userMessage": _CH1_PROPOSAL, "clientMessageId": "m-proposal"},
        headers=headers,
    )
    assert accepted.status_code == 202
    _drain_async_turn(repository, pipeline)

    body = client.get(f"/v1/runs/{run_id}", headers=headers).json()
    assert body["chapter"]["status"] == "ACTIVE"
    assert body["turn"]["used"] == 1
    assert body["settlement"] is None
    assert "userFinalMessage" not in body
    stored = repository.load_run(run_id, user_id="user-a").snapshot
    # pending_final의 정의 그대로: RESOLVING + proposal 있음 + 최종 대사 없음.
    assert stored.final_proposal is None
    assert stored.final_character_dialogue is None
    assert stored.status is ChapterStatus.ACTIVE
    # 종단 생성도, 사용자 종단 발화 생성도 없었다.
    assert pipeline.final_prompt_inputs == []
    assert pipeline.user_final_calls == []


def test_playthrough_history_is_owner_scoped(monkeypatch, repository) -> None:
    client = _client(monkeypatch, repository, _one_turn_pipeline())
    own = client.post("/v1/runs", json=_CREATE_CH1, headers={"X-User-Id": "user-a"})
    other = client.post("/v1/runs", json=_CREATE_CH1, headers={"X-User-Id": "user-b"})
    assert own.status_code == other.status_code == 200

    history = client.get("/v1/me/playthroughs", headers={"X-User-Id": "user-a"})
    assert history.status_code == 200
    payload = history.json()
    assert [item["latestRunId"] for item in payload["items"]] == [own.json()["runId"]]
    assert payload["items"][0]["runCount"] == 1

    playthrough_id = payload["items"][0]["playthroughId"]
    runs = client.get(
        f"/v1/me/playthroughs/{playthrough_id}/runs",
        headers={"X-User-Id": "user-a"},
    )
    assert [run["runId"] for run in runs.json()["runs"]] == [own.json()["runId"]]
    hidden = client.get(
        f"/v1/me/playthroughs/{playthrough_id}/runs",
        headers={"X-User-Id": "user-b"},
    )
    assert hidden.status_code == 404


def test_production_auth_requires_gateway_identity(monkeypatch, repository) -> None:
    monkeypatch.setenv("RQC_ENV", "production")
    monkeypatch.delenv("RQC_AUTH_MODE", raising=False)
    client = _client(monkeypatch, repository, _one_turn_pipeline())

    response = client.get("/v1/me/playthroughs")

    assert response.status_code == 401
    assert response.json()["detail"]["error"]["code"] == "AUTHENTICATION_REQUIRED"


def test_other_users_message_is_hidden_and_consumes_nothing(monkeypatch, repository) -> None:
    """소유자 검증은 조회뿐 아니라 턴 소비 경로에도 걸린다 — 남의 run에 보낸 메시지는
    404이고 provider 호출도, 턴 소비도 없다."""

    pipeline = _one_turn_pipeline()
    client = _client(monkeypatch, repository, pipeline)
    run_id = client.post(
        "/v1/runs", json=_CREATE_CH1, headers={"X-User-Id": "user-a"}
    ).json()["runId"]

    denied = client.post(
        f"/v1/runs/{run_id}/messages",
        json={"userMessage": "남의 run에 보내는 말", "clientMessageId": "cmid-foreign"},
        headers={"X-User-Id": "user-b"},
    )

    assert denied.status_code == 404
    assert denied.json()["detail"]["error"]["turnUnchanged"] is True
    assert pipeline.dialogue_prompt_inputs == []
    owner_view = client.get(f"/v1/runs/{run_id}", headers={"X-User-Id": "user-a"}).json()
    assert owner_view["turn"]["used"] == 0


def test_duplicate_client_message_id_returns_the_same_async_job(monkeypatch, repository) -> None:
    """Same message retry must not create a second durable generation job."""

    pipeline = _two_turn_pipeline()
    client = _client(monkeypatch, repository, pipeline)
    headers = {"X-User-Id": "user-a"}
    run_id = client.post("/v1/runs", json=_CREATE_CH1, headers=headers).json()["runId"]
    url = f"/v1/runs/{run_id}/messages"
    body = {"userMessage": "안녕하세요", "clientMessageId": "cmid-1"}

    first = client.post(url, json=body, headers=headers)
    second = client.post(url, json=body, headers=headers)

    assert first.status_code == 202
    assert second.status_code == 409
    assert second.json()["detail"]["error"]["code"] == "GENERATION_IN_PROGRESS"
    assert repository.generation_job_for_message(run_id, "cmid-1").job_id == first.json()[
        "generationJobId"
    ]
    _drain_async_turn(repository, pipeline)
    other = client.post(
        url,
        json={"userMessage": "다른 말", "clientMessageId": "cmid-2"},
        headers=headers,
    )
    assert other.status_code == 202
    _drain_async_turn(repository, pipeline)
    assert client.get(f"/v1/runs/{run_id}", headers=headers).json()["turn"]["used"] == 2


def test_async_job_retry_survives_a_store_restart(monkeypatch, repository) -> None:
    """멱등 키는 프로세스 캐시가 아니라 저장소에 있다 — 같은 repository 위에 store를
    새로 만들어도(=재기동) 같은 `clientMessageId`는 여전히 재반환이다."""

    pipeline = _one_turn_pipeline()
    client = _client(monkeypatch, repository, pipeline)
    headers = {"X-User-Id": "user-a"}
    run_id = client.post("/v1/runs", json=_CREATE_CH1, headers=headers).json()["runId"]
    url = f"/v1/runs/{run_id}/messages"
    body = {"userMessage": "안녕하세요", "clientMessageId": "cmid-1"}
    first = client.post(url, json=body, headers=headers)

    restarted = _client(monkeypatch, repository, pipeline)  # ← 재기동
    second = restarted.post(url, json=body, headers=headers)

    assert second.status_code == 409
    assert second.json()["detail"]["error"]["code"] == "GENERATION_IN_PROGRESS"
    assert repository.generation_job_for_message(run_id, "cmid-1").job_id == first.json()[
        "generationJobId"
    ]
    _drain_async_turn(repository, pipeline)
    assert restarted.get(f"/v1/runs/{run_id}", headers=headers).json()["turn"]["used"] == 1


def test_missing_header_defaults_to_local_dev_user(monkeypatch, repository) -> None:
    """게이트웨이가 없는 POC에서 헤더 부재는 고정 로컬 사용자다 — 헤더를 모르는 기존
    클라이언트가 그대로 동작하고, 저장된 소유자 컬럼도 그 값이다."""

    client = _client(monkeypatch, repository, _one_turn_pipeline())
    run_id = client.post("/v1/runs", json=_CREATE_CH1).json()["runId"]

    assert repository.load_run(run_id).user_id == DEFAULT_LOCAL_USER_ID
    assert client.get(f"/v1/runs/{run_id}").status_code == 200
    assert (
        client.get(
            f"/v1/runs/{run_id}", headers={"X-User-Id": DEFAULT_LOCAL_USER_ID}
        ).status_code
        == 200
    )
    assert client.get(f"/v1/runs/{run_id}", headers={"X-User-Id": "user-b"}).status_code == 404


def test_duplicate_finalize_action_replays_the_settled_result(monkeypatch, repository) -> None:
    """정산 전용 `/finalize`의 멱등은 **상태**로 성립한다 — action-key 조회가 아니라.

    이미 COMPLETED인 run은 어떤 clientActionId로 다시 들어와도 저장된 정산 결과를
    그대로 돌려준다: 같은 값이든 다른 값이든(재기동한 클라이언트가 키를 새로 만든
    경우) 정산이 끝난 챕터의 답은 하나뿐이기 때문이다. 어느 경로도 종단 생성이나
    TTS를 다시 부르지 않으며, 응답에는 일반 턴 메시지만 담긴다.
    """

    pipeline = _ch1_pass_pipeline()
    client = _client(monkeypatch, repository, pipeline)
    headers = {"X-User-Id": "user-a"}
    run_id = client.post("/v1/runs", json=_CREATE_CH1, headers=headers).json()["runId"]
    url = f"/v1/runs/{run_id}/messages"
    for index, message in enumerate(_CH1_PASS_MESSAGES):
        assert (
            client.post(
                url,
                json={"userMessage": message, "clientMessageId": f"cmid-final-{index}"},
                headers=headers,
            ).status_code
            == 202
        )
        _drain_async_turn(repository, pipeline)
    url = f"/v1/runs/{run_id}/finalize"
    body = {"clientActionId": "cmid-final"}

    first = client.post(url, json=body, headers=headers).json()
    second = client.post(url, json=body, headers=headers).json()

    assert first["settlement"]["outcome"] == "PASS"
    assert first["chapter"]["status"] == "COMPLETED"

    # 재기동한 프로세스가 **다른** clientActionId로 보내도 같은 답이어야 한다 —
    # 멱등의 근거가 저장된 키가 아니라 COMPLETED 상태라는 증거다.
    restarted = _client(monkeypatch, repository, pipeline)
    third = restarted.post(
        url, json={"clientActionId": "cmid-final-rotated"}, headers=headers
    ).json()

    for response in (second, third):
        assert response["debug"]["route"] == "FINALIZE_REPLAY"
        assert response["settlement"]["digest"] == first["settlement"]["digest"]
        assert response["settlement"] == first["settlement"]
        assert response["unlockedChapterId"] == first["unlockedChapterId"]
        assert response["chapter"]["status"] == "COMPLETED"
        assert response["messages"] == first["messages"]
        assert "userFinalMessage" not in response
        assert "characterDialogue" not in response
    # 정산 전용 경로는 종단 provider를 한 번도 부르지 않는다.
    assert pipeline.user_final_calls == []
    assert pipeline.final_prompt_inputs == []


def test_carryover_options_scoped_to_user(monkeypatch, repository) -> None:
    """계보 후보 목록은 호출자 소유의 run만 본다 — 남의 PASS run은 `options`에도
    `ineligible`에도 나타나지 않는다(runId 자체가 존재 은닉 대상)."""

    pipeline = _ch1_pass_pipeline()
    client = _client(monkeypatch, repository, pipeline)
    headers = {"X-User-Id": "user-a"}
    run_id = client.post("/v1/runs", json=_CREATE_CH1, headers=headers).json()["runId"]
    url = f"/v1/runs/{run_id}/messages"
    for index, message in enumerate(_CH1_PASS_MESSAGES):
        assert (
            client.post(
                url,
                json={
                    "userMessage": message,
                    "clientMessageId": f"cmid-carryover-{index}",
                },
                headers=headers,
            ).status_code
            == 202
        )
        _drain_async_turn(repository, pipeline)
    settled = client.post(
        f"/v1/runs/{run_id}/finalize",
        json={"clientActionId": "carryover-final"},
        headers=headers,
    ).json()
    assert settled["settlement"]["outcome"] == "PASS"

    params = {"characterId": ACTIVE_CHARACTER_ID, "chapterId": ACTIVE_CH2}
    owner = client.get("/v1/carryover-options", params=params, headers=headers).json()
    other = client.get(
        "/v1/carryover-options", params=params, headers={"X-User-Id": "user-b"}
    ).json()

    assert [option["runId"] for option in owner["options"]] == [run_id]
    assert other["options"] == []
    assert other["ineligible"] == []
