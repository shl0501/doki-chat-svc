"""턴 칩의 발행과 재생 (SDD 09 §7).

칩은 새 수송을 타지 않는다. 평가 투영이 커서를 올린 직후 그 턴의 generation job에
`assessment_ready` durable event 한 행으로 붙고, 이미 있는 `GET /v1/runs/{runId}/events`
재생 루프가 SSE id와 함께 흘린다. 그래서 이 파일은 두 층을 같이 본다 — 투영이 무엇을
쓰는가와, 그 행이 재접속·종단과 어떻게 만나는가.
"""

from __future__ import annotations

import threading
import time

import pytest
from fastapi.testclient import TestClient

from relationship_quest_chat.adapters.http.service import RunStore
from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
from relationship_quest_chat.assessment_worker.loop import AssessmentWorker
from tests.support.content import ACTIVE_CH1_UID, ACTIVE_CHARACTER_UID
from tests.support.free_chat_ids import (
    PARK_SERA_CHARACTER_UID,
    PARK_SERA_VIDEO_CALL_UID,
)
from tests.support.free_chat_journey import completed_park_sera_playthrough, free_chat_store
from tests.support.generation_jobs import commit_ready_text
from tests.support.http_app import LOCAL_ENV, install_app
from tests.support.scripted_pipeline import ScriptedPipeline, StubDialogue
from tests.support.worker_harness import (
    WORKER_TURNS,
    TurnKeyedPipeline,
    assessment_store,
    assessment_worker,
)

OWNER = "user_1"


@pytest.fixture
def repository() -> InMemoryChapterRunRepository:
    return InMemoryChapterRunRepository()


@pytest.fixture
def pipeline() -> TurnKeyedPipeline:
    return TurnKeyedPipeline()


@pytest.fixture
def store(repository, pipeline) -> RunStore:
    return assessment_store(repository, pipeline)


@pytest.fixture
def worker(repository, pipeline) -> AssessmentWorker:
    return assessment_worker(repository, pipeline)


@pytest.fixture
def gated_run(store) -> str:
    """공략도 게이트가 있는 활성 ch1 run."""

    return store.create(
        character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH1_UID, user_id=OWNER
    )["runId"]


@pytest.fixture
def ungated_store() -> RunStore:
    """게이트도 평가 계약도 없는 자유 통화 store — 보낼 칩이 없는 쪽의 대조군.

    통화는 완주한 playthrough에서만 열리므로 제 저장소를 따로 쓴다. 이 run은
    pending_assessment_count가 언제나 0이라 종단 뒤 유예에 들어가지 않는다.
    """

    store = free_chat_store()
    completed_park_sera_playthrough(store, user_id=OWNER)
    store._pipeline_factory.pipeline = ScriptedPipeline(
        dialogue_script=[StubDialogue("통화 대사")]
    )
    return store


@pytest.fixture
def ungated_run(ungated_store) -> str:
    return ungated_store.resume_or_create_session(
        PARK_SERA_CHARACTER_UID,
        PARK_SERA_VIDEO_CALL_UID,
        user_id=OWNER,
        idempotency_key="call-1",
    )["runId"]


@pytest.fixture
def ungated_worker(ungated_store, pipeline) -> AssessmentWorker:
    return assessment_worker(ungated_store._repository, pipeline)


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, store: RunStore) -> TestClient:
    return install_app(monkeypatch, store=store, env=LOCAL_ENV)


@pytest.fixture
def headers() -> dict[str, str]:
    return {"X-User-Id": OWNER}


def _begin_turn(store, run_id: str, index: int = 0, *, user_text: str | None = None):
    """생성 잡 하나를 열어 accepted까지만 간다 — 대사는 아직 없다."""

    user, _line = WORKER_TURNS[index]
    repository = store._repository
    job = repository.enqueue_generation(run_id, f"m_{index}", user_text or user)
    claim = repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]
    return job, claim


def _finish_turn(store, run_id: str, job, claim, index: int = 0) -> None:
    _user, line = WORKER_TURNS[index]
    commit_ready_text(store._repository, run_id, job.job_id, claim, text=line)


def _commit_turn(store, run_id: str, index: int = 0, *, user_text: str | None = None) -> None:
    """durable 생성 경로로 한 턴을 커밋한다 — accepted·sentence·output_ready가 남는다.

    칩은 그 턴의 generation job에 붙으므로(job_id FK) 잡을 만들지 않는 동기 경로로는
    이 계약을 확인할 수 없다.
    """

    job, claim = _begin_turn(store, run_id, index, user_text=user_text)
    _finish_turn(store, run_id, job, claim, index)


def _chips(store, run_id: str):
    return [
        event
        for event in store._repository.generation_events_after(run_id, after_event_id=0)
        if event.event_type == "assessment_ready"
    ]


def test_projection_publishes_one_chip_for_the_assessed_turn(store, worker, gated_run) -> None:
    """Catch a turn whose score reaches the ledger but never reaches the user."""
    _commit_turn(store, gated_run)

    worker.run_once()

    chips = _chips(store, gated_run)
    assert len(chips) == 1
    assert chips[0].turn_no == 1
    assert chips[0].payload["reaction"]["category"] is None
    assert chips[0].payload["affinity"]["target"] == 50
    assert chips[0].payload["affinity"]["score"] == chips[0].payload["reaction"]["turnTotal"]


def test_projection_publishes_nothing_for_a_run_without_an_affinity_gate(
    ungated_store, ungated_worker, ungated_run
) -> None:
    """Catch a free-talk session being sent a chip it has no contract for."""
    _commit_turn(ungated_store, ungated_run, user_text="요즘 어떻게 지내요")

    ungated_worker.run_once()

    assert _chips(ungated_store, ungated_run) == []


def test_repeated_projection_sweeps_do_not_republish_the_same_chip(
    store, worker, gated_run
) -> None:
    """Catch a retried sweep showing the user the same chip twice."""
    _commit_turn(store, gated_run)
    worker.run_once()

    worker._project_batch()
    worker._project_batch()

    assert len(_chips(store, gated_run)) == 1


def test_batch_projection_publishes_one_chip_for_the_newest_turn(
    store, worker, gated_run
) -> None:
    """밀린 투영이 한 번에 여러 턴을 올리면 칩은 가장 새 턴 하나만 나간다.

    일반 턴에서는 한 번에 한 턴이고, 여러 턴이 밀리는 것은 워커가 뒤처졌을 때뿐이다.
    그때도 누적 점수는 run DTO의 affinity 블록이 이미 들고 있어 값이 사라지지 않는다.
    """

    _commit_turn(store, gated_run, 0)
    _commit_turn(store, gated_run, 1)

    worker.run_once()

    assert [chip.turn_no for chip in _chips(store, gated_run)] == [2]


# --- SSE 재생과 스트림 수명 ------------------------------------------------

_CHIP_PAYLOAD = {
    "turnNo": 1,
    "affinity": {"score": 7, "target": 50},
    "reaction": {"polarity": "POSITIVE", "category": "INTEREST", "turnTotal": 7},
}


def _publish_chip(store, run_id: str, *, turn_no: int = 1):
    return store._repository.publish_assessment_ready(
        run_id, turn_no=turn_no, payload=dict(_CHIP_PAYLOAD)
    )


def _publish_chip_after(delay: float, store, run_id: str, *, turn_no: int = 1) -> threading.Thread:
    def publish() -> None:
        time.sleep(delay)
        _publish_chip(store, run_id, turn_no=turn_no)

    thread = threading.Thread(target=publish, daemon=True)
    thread.start()
    return thread


def _terminal(store, run_id: str):
    return next(
        event
        for event in store._repository.generation_events_after(run_id, after_event_id=0)
        if event.event_type == "output_ready"
    )


def test_assessment_ready_replays_after_last_event_id(
    client, headers, store, worker, gated_run
) -> None:
    """Catch a reconnect that loses the chip because the terminal closed the replay first.

    칩은 id를 달고 저장되므로 Last-Event-ID 재접속에서 반드시 다시 나와야 한다. 이 run에서
    칩은 output_ready보다 **뒤**에 있다 — 같은 재생 묶음에서 종단을 먼저 만난다고 뒤에 있는
    칩을 버리면 사용자는 그 턴의 점수를 영영 못 본다.
    """

    _commit_turn(store, gated_run)
    worker.run_once()
    terminal = _terminal(store, gated_run)
    chip = _chips(store, gated_run)[0]
    assert chip.event_id > terminal.event_id

    body = client.get(
        f"/v1/runs/{gated_run}/events",
        headers={**headers, "Last-Event-ID": str(terminal.event_id - 1)},
    ).text

    assert f"id: {chip.event_id}" in body
    assert "event: assessment_ready" in body
    assert "event: output_ready" in body


def test_assessment_ready_does_not_close_the_dialogue_stream(
    client, headers, store, gated_run
) -> None:
    """Catch a chip frame truncating a stream that is still waiting for the character line.

    칩이 종단보다 먼저 도착해도 그것은 종단이 아니다. 이 연결은 대사를 기다리고 있으므로
    칩을 흘린 뒤에도 output_ready까지 살아 있어야 한다.
    """

    job, claim = _begin_turn(store, gated_run)
    _publish_chip(store, gated_run)
    _finish = threading.Timer(0.2, lambda: _finish_turn(store, gated_run, job, claim))
    _finish.start()

    body = client.get(f"/v1/runs/{gated_run}/events", headers=headers).text

    assert "event: assessment_ready" in body
    assert "event: output_ready" in body
    assert body.index("event: assessment_ready") < body.index("event: output_ready")


def test_event_stream_waits_for_the_chip_after_output_ready(
    client, headers, store, gated_run
) -> None:
    """Catch a stream closing at output_ready while this turn's assessment is still running."""
    _commit_turn(store, gated_run)
    assert store._repository.pending_assessment_count(gated_run) == 1
    _publish_chip_after(0.2, store, gated_run)

    body = client.get(f"/v1/runs/{gated_run}/events", headers=headers).text

    assert "event: output_ready" in body
    assert "event: assessment_ready" in body


def test_event_stream_closes_at_output_ready_when_no_assessment_is_pending(
    monkeypatch, ungated_store, ungated_run
) -> None:
    """Catch the grace window holding a free-talk stream that has no chip coming."""
    ungated_client = install_app(monkeypatch, store=ungated_store, env=LOCAL_ENV)
    _commit_turn(ungated_store, ungated_run, user_text="요즘 어떻게 지내요")
    assert ungated_store._repository.pending_assessment_count(ungated_run) == 0

    started = time.monotonic()
    body = ungated_client.get(
        f"/v1/runs/{ungated_run}/events", headers={"X-User-Id": OWNER}
    ).text
    elapsed = time.monotonic() - started

    assert "event: output_ready" in body
    assert "event: assessment_ready" not in body
    # 유예에 들어갔다면 이 응답은 유예 초 단위로 늦는다.
    assert elapsed < 5


# --- 종단을 받은 뒤의 재조회 --------------------------------------------------
# 앱은 종단을 받은 뒤 칩만 더 기다리며 Last-Event-ID 로 다시 붙는다. 그 재생에는 종단이 다시
# 오지 않는다 — 종단을 만날 때만 닫던 루프는 칩이 없는 run 에서 끝나지 않았다(2026-10-29,
# 안드로이드 통화가 이 연결에 붙은 채 2턴째를 못 보냄).


def test_replay_after_the_terminal_closes_when_no_chip_is_coming(
    monkeypatch, ungated_store, ungated_run
) -> None:
    """Catch a reconnect past the terminal hanging forever on a run that never sends a chip."""
    ungated_client = install_app(monkeypatch, store=ungated_store, env=LOCAL_ENV)
    _commit_turn(ungated_store, ungated_run, user_text="요즘 어떻게 지내요")
    terminal = _terminal(ungated_store, ungated_run)

    started = time.monotonic()
    body = ungated_client.get(
        f"/v1/runs/{ungated_run}/events",
        headers={"X-User-Id": OWNER, "Last-Event-ID": str(terminal.event_id)},
    ).text

    assert "event: " not in body
    assert time.monotonic() - started < 5


def test_replay_after_the_terminal_waits_for_the_pending_chip_then_closes(
    client, headers, store, gated_run
) -> None:
    """Catch a reconnect past the terminal that never delivers the chip it reconnected for."""
    _commit_turn(store, gated_run)
    terminal = _terminal(store, gated_run)
    assert store._repository.pending_assessment_count(gated_run) == 1
    _publish_chip_after(0.2, store, gated_run)

    body = client.get(
        f"/v1/runs/{gated_run}/events",
        headers={**headers, "Last-Event-ID": str(terminal.event_id)},
    ).text

    assert "event: assessment_ready" in body
    assert "event: output_ready" not in body


def test_replay_after_the_delivered_chip_closes_at_once(
    client, headers, store, worker, gated_run
) -> None:
    """Catch a reconnect after the chip holding the connection for a chip that already came."""
    _commit_turn(store, gated_run)
    worker.run_once()
    chip = _chips(store, gated_run)[0]

    started = time.monotonic()
    body = client.get(
        f"/v1/runs/{gated_run}/events",
        headers={**headers, "Last-Event-ID": str(chip.event_id)},
    ).text

    assert "event: " not in body
    assert time.monotonic() - started < 5
