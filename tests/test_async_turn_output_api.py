"""HTTP contract for durable asynchronous character-turn output."""

from __future__ import annotations

import json
import threading

import pytest
from fastapi.testclient import TestClient

from relationship_quest_chat.adapters.http import app as app_module
from relationship_quest_chat.adapters.http.service import RunStore
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.domain.turn_output import TextSegment, TurnOutput
from tests.test_poc_live_generation import ScriptedPipeline, ScriptedPipelineFactory


@pytest.fixture
def store() -> RunStore:
    store = RunStore(pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()))
    store.create(
        character_id="han-seoyun",
        chapter_id="FIRST_MEETING_CAFE",
        run_id="run_1",
        user_id="user_1",
    )
    return store


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, store: RunStore) -> TestClient:
    monkeypatch.setenv("RQC_ENV", "development")
    monkeypatch.setenv("RQC_AUTH_MODE", "local")
    monkeypatch.setattr(app_module, "_store", store)
    return TestClient(app_module.app)


@pytest.fixture
def headers() -> dict[str, str]:
    return {"X-User-Id": "user_1"}


def test_message_accepts_without_waiting_for_generation(
    client: TestClient, headers: dict[str, str]
) -> None:
    """Catch a POST route that still performs provider work before responding."""
    response = client.post(
        "/v1/runs/run_1/messages",
        json={"userMessage": "안녕", "clientMessageId": "m_1"},
        headers=headers,
    )

    assert response.status_code == 202
    assert response.json() == {
        "runId": "run_1",
        "generationJobId": response.json()["generationJobId"],
        "status": "GENERATING",
    }
    assert response.json()["generationJobId"].startswith("gen_")


def test_message_retry_returns_ready_after_the_same_job_completes(
    client: TestClient, headers: dict[str, str], store: RunStore
) -> None:
    """Catch a 202 that still says GENERATING after the job is READY."""
    first = client.post(
        "/v1/runs/run_1/messages",
        json={"userMessage": "안녕", "clientMessageId": "m_1"},
        headers=headers,
    )
    job_id = first.json()["generationJobId"]
    claim = store._repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]
    store._repository.complete_generation(
        job_id,
        TurnOutput.ready(
            run_id="run_1",
            turn_no=1,
            segments=(TextSegment("s1", "반가워요."),),
            audio_refs=(None,),
            preset_ref="preset/cafe",
            video_ref=None,
        ),
        correlation_id="m_1",
        claim_attempt=claim.attempts,
    )

    retry = client.post(
        "/v1/runs/run_1/messages",
        json={"userMessage": "안녕", "clientMessageId": "m_1"},
        headers=headers,
    )

    assert retry.status_code == 202
    assert retry.json() == {
        "runId": "run_1",
        "generationJobId": job_id,
        "status": "READY",
    }


def test_message_retry_returns_failed_after_the_same_job_fails(
    client: TestClient, headers: dict[str, str], store: RunStore
) -> None:
    """Catch a 202 that hides FAILED behind a hardcoded GENERATING."""
    first = client.post(
        "/v1/runs/run_1/messages",
        json={"userMessage": "안녕", "clientMessageId": "m_fail"},
        headers=headers,
    )
    job_id = first.json()["generationJobId"]
    claim = store._repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]
    store._repository.fail_generation(
        job_id,
        error_code="TEXT_GENERATION_FAILED",
        retryable=False,
        message="Character response generation failed. Please try again.",
        claim_attempt=claim.attempts,
    )

    retry = client.post(
        "/v1/runs/run_1/messages",
        json={"userMessage": "안녕", "clientMessageId": "m_fail"},
        headers=headers,
    )

    assert retry.status_code == 202
    assert retry.json()["generationJobId"] == job_id
    assert retry.json()["status"] == "FAILED"


def test_message_rejects_a_different_turn_while_a_generation_job_is_active(
    client: TestClient, headers: dict[str, str]
) -> None:
    """Catch active jobs accepting a second turn instead of returning the documented 409."""
    client.post(
        "/v1/runs/run_1/messages",
        json={"userMessage": "안녕", "clientMessageId": "m_1"},
        headers=headers,
    )

    response = client.post(
        "/v1/runs/run_1/messages",
        json={"userMessage": "다른 말", "clientMessageId": "m_2"},
        headers=headers,
    )

    assert response.status_code == 409
    assert response.json()["detail"]["error"]["code"] == "GENERATION_IN_PROGRESS"


def test_message_without_client_message_id_is_rejected(
    client: TestClient, headers: dict[str, str], store: RunStore
) -> None:
    """Catch optional clientMessageId minting a job the caller cannot retry."""
    response = client.post(
        "/v1/runs/run_1/messages",
        json={"userMessage": "안녕"},
        headers=headers,
    )

    assert response.status_code == 422
    assert store._repository.generation_job_for_run("run_1") is None


def test_message_with_blank_client_message_id_is_rejected(
    client: TestClient, headers: dict[str, str], store: RunStore
) -> None:
    response = client.post(
        "/v1/runs/run_1/messages",
        json={"userMessage": "안녕", "clientMessageId": "   "},
        headers=headers,
    )

    assert response.status_code == 422
    assert store._repository.generation_job_for_run("run_1") is None


def test_message_stores_the_voice_channel_id_on_the_generation_job(
    client: TestClient, headers: dict[str, str], store: RunStore
) -> None:
    response = client.post(
        "/v1/runs/run_1/messages",
        json={"userMessage": "안녕", "clientMessageId": "m_1", "ttsClientId": " cl_ab12cd "},
        headers=headers,
    )

    assert response.status_code == 202
    job = store._repository.generation_job_for_run("run_1")
    assert job is not None
    assert job.tts_client_id == "cl_ab12cd"


def test_message_without_voice_channel_id_enqueues_a_caption_only_job(
    client: TestClient, headers: dict[str, str], store: RunStore
) -> None:
    response = client.post(
        "/v1/runs/run_1/messages",
        json={"userMessage": "안녕", "clientMessageId": "m_1"},
        headers=headers,
    )

    assert response.status_code == 202
    assert store._repository.generation_job_for_run("run_1").tts_client_id is None


def test_message_with_blank_voice_channel_id_is_rejected(
    client: TestClient, headers: dict[str, str], store: RunStore
) -> None:
    """Same rule as clientMessageId: blank is 422, absent is allowed."""
    response = client.post(
        "/v1/runs/run_1/messages",
        json={"userMessage": "안녕", "clientMessageId": "m_1", "ttsClientId": "   "},
        headers=headers,
    )

    assert response.status_code == 422
    assert store._repository.generation_job_for_run("run_1") is None


def test_message_retry_keeps_the_first_voice_channel_id(
    client: TestClient, headers: dict[str, str], store: RunStore
) -> None:
    first = client.post(
        "/v1/runs/run_1/messages",
        json={"userMessage": "안녕", "clientMessageId": "m_1", "ttsClientId": "cl_first"},
        headers=headers,
    )
    second = client.post(
        "/v1/runs/run_1/messages",
        json={"userMessage": "안녕", "clientMessageId": "m_1", "ttsClientId": "cl_second"},
        headers=headers,
    )

    assert first.status_code == 202 and second.status_code == 202
    assert second.json()["generationJobId"] == first.json()["generationJobId"]
    assert store._repository.generation_job_for_run("run_1").tts_client_id == "cl_first"


def test_event_stream_maps_accepted_pending_to_generating(
    client: TestClient, headers: dict[str, str], store: RunStore
) -> None:
    """Catch accepted events that leak the worker PENDING token."""
    job = store._repository.enqueue_generation("run_1", "m_1", "안녕")
    claim = store._repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]
    store._repository.complete_generation(
        job.job_id,
        TurnOutput.ready(
            run_id="run_1",
            turn_no=1,
            segments=(TextSegment("segment_1", "반가워요."),),
            audio_refs=(None,),
            preset_ref="preset/cafe",
            video_ref=None,
        ),
        correlation_id="m_1",
        claim_attempt=claim.attempts,
    )

    response = client.get("/v1/runs/run_1/events", headers=headers)
    accepted = next(
        json.loads(line[6:])
        for line in response.text.splitlines()
        if line.startswith("data: ")
    )

    assert "event: accepted" in response.text
    assert accepted["status"] == "GENERATING"
    stored = store._repository.generation_events_after("run_1", after_event_id=0)[0]
    assert stored.payload["status"] == "PENDING"


def test_get_event_stream_keeps_numeric_durable_ids_and_terminal_close(
    client, headers, store
) -> None:
    job = store._repository.enqueue_generation("run_1", "m_1", "안녕")
    claim = store._repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]
    store._repository.complete_generation(
        job.job_id,
        TurnOutput.ready(
            run_id="run_1",
            turn_no=1,
            segments=(TextSegment("s1", "반가워요."),),
            audio_refs=(None,),
            preset_ref="preset/cafe",
            video_ref=None,
        ),
        correlation_id="m_1",
        claim_attempt=claim.attempts,
    )

    body = client.get("/v1/runs/run_1/events", headers=headers).text

    assert body == (
        f'id: 1\nevent: accepted\ndata: '
        f'{{"generationJobId":"{job.job_id}","runId":"run_1","turnNo":1,"status":"GENERATING"}}\n\n'
        f'id: 2\nevent: output_ready\ndata: '
        f'{{"generationJobId":"{job.job_id}","runId":"run_1","turnNo":1,"turnOutputId":"{job.job_id}","segments":[{{"segmentId":"s1","text":"반가워요."}}],"audioRefs":[null],"presetRef":"preset/cafe","videoRef":null,"correlationId":"m_1"}}\n\n'
    )


def test_event_stream_replays_after_last_event_id(
    client: TestClient, headers: dict[str, str], store: RunStore
) -> None:
    """Catch reconnects that replay already acknowledged durable events."""
    job = store._repository.enqueue_generation("run_1", "m_1", "안녕")
    claim = store._repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]
    store._repository.complete_generation(
        job.job_id,
        TurnOutput.ready(
            run_id="run_1",
            turn_no=1,
            segments=(TextSegment("s1", "반가워요."),),
            audio_refs=(None,),
            preset_ref="preset/cafe",
            video_ref=None,
        ),
        correlation_id="m_1",
        claim_attempt=claim.attempts,
    )

    response = client.get(
        "/v1/runs/run_1/events",
        headers={**headers, "Last-Event-ID": "1"},
    )

    assert response.status_code == 200
    assert "id: 1" not in response.text
    assert "event: accepted" not in response.text
    assert response.text == (
        f'id: 2\nevent: output_ready\ndata: '
        f'{{"generationJobId":"{job.job_id}","runId":"run_1","turnNo":1,"turnOutputId":"{job.job_id}","segments":[{{"segmentId":"s1","text":"반가워요."}}],"audioRefs":[null],"presetRef":"preset/cafe","videoRef":null,"correlationId":"m_1"}}\n\n'
    )


def test_event_stream_waits_for_output_ready_persisted_after_subscription(
    client: TestClient,
    headers: dict[str, str],
    store: RunStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Catch an SSE response closing after replay before its worker publishes output."""
    job = store._repository.enqueue_generation("run_1", "m_1", "안녕")
    subscribed = threading.Event()
    original = store.generation_events

    def watched_events(*args, **kwargs):
        subscribed.set()
        return original(*args, **kwargs)

    monkeypatch.setattr(store, "generation_events", watched_events)
    response: dict[str, object] = {}

    def subscribe() -> None:
        response["value"] = client.get("/v1/runs/run_1/events", headers=headers)

    thread = threading.Thread(target=subscribe)
    thread.start()
    assert subscribed.wait(timeout=1)
    claim = store._repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]
    store._repository.complete_generation(
        job.job_id,
        TurnOutput.ready(
            run_id="run_1",
            turn_no=1,
            segments=(TextSegment("segment_1", "반가워요."),),
            audio_refs=(None,),
            preset_ref="preset/cafe",
            video_ref=None,
        ),
        correlation_id="m_1",
        claim_attempt=claim.attempts,
    )
    thread.join(timeout=2)

    assert not thread.is_alive()
    body = response["value"].text
    assert "event: accepted" in body
    assert "event: output_ready" in body


def test_event_stream_replays_sentence_audio_and_video_before_ready(
    client: TestClient, headers: dict[str, str], store: RunStore
) -> None:
    """Catch a stream that hides incremental presentation behind the terminal ready event."""
    job = store._repository.enqueue_generation("run_1", "m_1", "안녕")
    claim = store._repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]
    store._repository.append_generation_event(
        job.job_id,
        "sentence",
        {"seq": 0, "segmentId": "s1", "text": "반가워요."},
        claim_attempt=claim.attempts,
    )
    store._repository.append_generation_event(
        job.job_id,
        "audio",
        {"seq": 0, "segmentId": "s1", "audioRef": "audio/s1"},
        claim_attempt=claim.attempts,
    )
    store._repository.append_generation_event(
        job.job_id,
        "video",
        {"videoRef": "video/1", "presetRef": None},
        claim_attempt=claim.attempts,
    )
    store._repository.complete_generation(
        job.job_id,
        TurnOutput.ready(
            run_id="run_1",
            turn_no=1,
            segments=(TextSegment("s1", "반가워요."),),
            audio_refs=("audio/s1",),
            preset_ref=None,
            video_ref="video/1",
        ),
        correlation_id="m_1",
        claim_attempt=claim.attempts,
    )

    response = client.get("/v1/runs/run_1/events", headers=headers)

    assert response.status_code == 200
    body = response.text
    assert body.index("event: sentence") < body.index("event: audio")
    assert "event: video" in body
    assert body.index("event: video") < body.index("event: output_ready")


def test_finalize_is_rejected_until_turn_output_is_ready(
    client: TestClient, headers: dict[str, str]
) -> None:
    """Catch terminal settlement starting while a character answer is pending."""
    accepted = client.post(
        "/v1/runs/run_1/messages",
        json={"userMessage": "안녕", "clientMessageId": "m_1"},
        headers=headers,
    )
    response = client.post(
        "/v1/runs/run_1/finalize",
        json={"clientActionId": "f_1"},
        headers=headers,
    )

    assert accepted.status_code == 202
    assert response.status_code == 409
    assert response.json()["detail"]["error"]["code"] == "GENERATION_IN_PROGRESS"


def test_finalize_is_rejected_while_text_is_committed_but_presentation_is_pending(
    client: TestClient, headers: dict[str, str], store: RunStore
) -> None:
    """Catch finalization crossing the TEXT_COMMITTED presentation boundary."""
    job = store._repository.enqueue_generation("run_1", "m_1", "안녕")
    claim = store._repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]
    before = store._repository.load_run("run_1")
    after = ChapterRuntime().commit_dialogue(
        before.snapshot,
        user_message=job.user_text,
        character_dialogue="반가워요.",
    )
    store._repository.project_generation_text(
        job.job_id,
        before=before.snapshot,
        after=after,
        expected_state_version=before.state_version,
        claim_attempt=claim.attempts,
        segments=(TextSegment("segment_1", "반가워요."),),
    )

    response = client.post(
        "/v1/runs/run_1/finalize",
        json={"clientActionId": "f_1"},
        headers=headers,
    )

    assert response.status_code == 409
    assert response.json()["detail"]["error"]["code"] == "GENERATION_IN_PROGRESS"


def test_message_is_rejected_while_text_is_committed_but_presentation_is_pending(
    client: TestClient, headers: dict[str, str], store: RunStore
) -> None:
    """Catch a second message slipping past an in-memory TEXT_COMMITTED job."""
    job = store._repository.enqueue_generation("run_1", "m_1", "안녕")
    claim = store._repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]
    before = store._repository.load_run("run_1")
    after = ChapterRuntime().commit_dialogue(
        before.snapshot, user_message=job.user_text, character_dialogue="반가워요."
    )
    store._repository.project_generation_text(
        job.job_id,
        before=before.snapshot,
        after=after,
        expected_state_version=before.state_version,
        claim_attempt=claim.attempts,
        segments=(TextSegment("segment_1", "반가워요."),),
    )

    response = client.post(
        "/v1/runs/run_1/messages",
        json={"userMessage": "다른 말", "clientMessageId": "m_2"},
        headers=headers,
    )

    assert response.status_code == 409
    assert response.json()["detail"]["error"]["code"] == "GENERATION_IN_PROGRESS"


def test_run_dto_exposes_current_generation_job_and_status(
    client: TestClient, headers: dict[str, str]
) -> None:
    """Catch clients being unable to reconcile a reconnect with the active job."""
    accepted = client.post(
        "/v1/runs/run_1/messages",
        json={"userMessage": "안녕", "clientMessageId": "m_1"},
        headers=headers,
    )
    response = client.get("/v1/runs/run_1", headers=headers)

    assert response.status_code == 200
    assert response.json()["generation"] == {
        "generationJobId": accepted.json()["generationJobId"],
        "status": "GENERATING",
    }


def test_finalize_body_accepts_optional_voice_channel_id_and_rejects_blank(
    client: TestClient, headers: dict[str, str]
) -> None:
    """Field-level contract only; the dispatch itself is covered at the application layer."""
    blank = client.post(
        "/v1/runs/run_1/finalize",
        json={"clientActionId": "a_1", "ttsClientId": "  "},
        headers=headers,
    )
    assert blank.status_code == 422

    too_long = client.post(
        "/v1/runs/run_1/finalize",
        json={"clientActionId": "a_1", "ttsClientId": "x" * 129},
        headers=headers,
    )
    assert too_long.status_code == 422
