"""HTTP contract for durable asynchronous character-turn output."""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from relationship_quest_chat.adapters.http import app as app_module
from relationship_quest_chat.adapters.http import generation_sse as generation_sse_module
from relationship_quest_chat.adapters.http.draft_stream import DraftStreamGap
from relationship_quest_chat.adapters.http.generation_sse import live_generation_stream
from relationship_quest_chat.adapters.http.service import RunStore
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.application.inline_generation import InlineGenerationService
from relationship_quest_chat.chat_generation_worker.dialogue import GeneratedTurnText
from relationship_quest_chat.domain.draft_stream import (
    DraftDelta,
    DraftEvent,
    DraftReset,
    DraftResetReason,
)
from relationship_quest_chat.domain.turn_output import (
    GenerationExecutionMode,
    GenerationJob,
    GenerationStatus,
    OpeningSource,
    TextSegment,
    TurnOutputEvent,
    character_text_segments,
)
from tests.content_contracts import (
    ACTIVE_CH1_UID,
    ACTIVE_CHARACTER_UID,
    OTHER_ACTIVE_CH1_UID,
    OTHER_ACTIVE_CHARACTER_UID,
)
from tests.test_poc_live_generation import ScriptedPipeline, ScriptedPipelineFactory


@pytest.fixture
def store() -> RunStore:
    store = RunStore(pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()))
    store.create(
        character_uid=OTHER_ACTIVE_CHARACTER_UID,
        chapter_uid=OTHER_ACTIVE_CH1_UID,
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


class FakeDraftSubscription:
    def __init__(self, run_id: str) -> None:
        self.run_id = run_id
        self.closed = False
        self._loop = asyncio.get_running_loop()
        self._queue: asyncio.Queue[DraftEvent | DraftStreamGap] = asyncio.Queue()

    async def get(self) -> DraftEvent | DraftStreamGap:
        return await self._queue.get()

    def put(self, item: DraftEvent | DraftStreamGap) -> None:
        self._loop.call_soon_threadsafe(self._queue.put_nowait, item)

    def close(self) -> None:
        self.closed = True


class FakeDraftHub:
    def __init__(self, *, ready: bool) -> None:
        self.ready = ready
        self.subscriptions: list[FakeDraftSubscription] = []
        self.last_subscription: FakeDraftSubscription | None = None
        self.start_calls = 0
        self.stop_calls = 0

    async def start(self) -> None:
        self.start_calls += 1

    async def stop(self) -> None:
        self.stop_calls += 1

    def subscribe(self, run_id: str) -> FakeDraftSubscription:
        subscription = FakeDraftSubscription(run_id)
        self.subscriptions.append(subscription)
        self.last_subscription = subscription
        return subscription

    def subscription_count(self, run_id: str) -> int:
        return sum(item.run_id == run_id and not item.closed for item in self.subscriptions)

    def publish(self, run_id: str, item: DraftEvent | DraftStreamGap) -> None:
        for subscription in self.subscriptions:
            if subscription.run_id == run_id and not subscription.closed:
                subscription.put(item)


def _complete_job(store: RunStore, job_id: str, *, text: str) -> None:
    claim = store._repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]
    assert claim.job_id == job_id
    _commit_claimed_job(store, job_id, claim, text=text)


def _commit_claimed_job(
    store: RunStore, job_id: str, claim, *, text: str, run_id: str = "run_1"
) -> None:
    before = store._repository.load_run(run_id)
    after = ChapterRuntime().commit_dialogue(
        before.snapshot,
        user_message=claim.user_text,
        character_dialogue=text,
    )
    store._repository.commit_generation_text(
        job_id,
        before=before.snapshot,
        after=after,
        expected_state_version=before.state_version,
        claim_attempt=claim.attempts,
        segments=(TextSegment("s1", text),),
    )


def _fail_job(store: RunStore, job_id: str) -> None:
    claim = store._repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]
    assert claim.job_id == job_id
    store._repository.fail_generation(
        job_id,
        error_code="TEXT_GENERATION_FAILED",
        retryable=False,
        message="Character response generation failed. Please try again.",
        claim_attempt=claim.attempts,
    )


def _parse_sse_frames(body: str) -> list[dict[str, object]]:
    frames: list[dict[str, object]] = []
    for block in body.strip().split("\n\n"):
        if block.startswith(":"):
            continue
        frame: dict[str, object] = {}
        for line in block.splitlines():
            field, value = line.split(": ", 1)
            frame[field] = json.loads(value) if field == "data" else value
        frames.append(frame)
    return frames


def _create_empty_opening_run(store: RunStore, run_id: str = "run_opening") -> None:
    """저작 첫 마디를 지운 콘텐츠로 run 을 열어 turn 0 생성 경로를 강제한다."""
    from tests.support.authored_opening import WithoutAuthoredOpening

    if not isinstance(store._ctx.content_repository, WithoutAuthoredOpening):
        store._ctx.content_repository = WithoutAuthoredOpening(store._ctx.content_repository)
    store.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
        run_id=run_id,
        user_id="user_1",
    )


def _commit_opening_job(store: RunStore, job_id: str, *, text: str) -> None:
    claim = store._repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]
    assert claim.job_id == job_id and claim.turn_no == 0
    before = store._repository.load_run(claim.run_id)
    after = ChapterRuntime().pin_opening(before.snapshot, text)
    store._repository.commit_opening_text(
        job_id,
        before=before.snapshot,
        after=after,
        expected_state_version=before.state_version,
        claim_attempt=claim.attempts,
        segments=character_text_segments(text),
        source=OpeningSource.GENERATED,
    )


def _commit_ordinary_turn(store: RunStore, run_id: str) -> None:
    before = store._repository.load_run(run_id)
    after = ChapterRuntime().commit_dialogue(
        before.snapshot,
        user_message="먼저 보낸 일반 메시지",
        character_dialogue="먼저 확정된 일반 답변",
    )
    store._repository.commit_turn(
        run_id,
        expected_state_version=before.state_version,
        before=before.snapshot,
        after=after,
        client_message_id="ordinary-first",
        enqueue_assessment=False,
    )


class _InlineCalls:
    async def run(self, operation, *args, **kwargs):
        return operation(*args, **kwargs)


class _InlineLease:
    async def release(self) -> None:
        return None


class _InlineCapacity:
    async def acquire(self) -> _InlineLease:
        return _InlineLease()


class _InlineOpeningText:
    def __init__(self, store: RunStore) -> None:
        self.store = store
        self.calls = 0

    async def stream_opening(self, job: GenerationJob):
        self.calls += 1
        yield "처음 "
        persisted = self.store._repository.load_run(job.run_id)
        dialogue = "처음 만나서 반가워."
        yield GeneratedTurnText(
            segments=character_text_segments(dialogue),
            dialogue=dialogue,
            snapshot=persisted.snapshot,
            persist_before=persisted.snapshot,
            state_version=persisted.state_version,
        )


def _streaming_acceptor(
    store: RunStore,
    hub: FakeDraftHub,
    item_factories: tuple[Callable[[str], DraftEvent | DraftStreamGap], ...],
    *,
    final_text: str,
    late_item_factories: tuple[Callable[[str], DraftEvent | DraftStreamGap], ...] = (),
):
    original = store.accept_message

    def accept(*args, **kwargs):
        assert hub.subscription_count("run_1") == 1
        accepted = original(*args, **kwargs)
        job_id = accepted["generationJobId"]
        for factory in item_factories:
            hub.publish("run_1", factory(job_id))
        _complete_job(store, job_id, text=final_text)
        for factory in late_item_factories:
            hub.publish("run_1", factory(job_id))
        return accepted

    return accept


class _TrackingSubscription:
    def __init__(self) -> None:
        self.closed = False
        self.get_calls = 0
        self._queue: asyncio.Queue[DraftEvent | DraftStreamGap] = asyncio.Queue()

    async def get(self) -> DraftEvent | DraftStreamGap:
        self.get_calls += 1
        return await self._queue.get()

    def close(self) -> None:
        self.closed = True


class _FixedDisconnectRequest:
    def __init__(self, disconnected: bool) -> None:
        self.disconnected = disconnected

    async def is_disconnected(self) -> bool:
        return self.disconnected


class _FixedSseClock:
    @staticmethod
    def monotonic() -> float:
        return 20.0

    @staticmethod
    def time_ns() -> int:
        return 1_000_000_000


class _OldTimestampSseClock(_FixedSseClock):
    @staticmethod
    def time_ns() -> int:
        return 86_401_001 * 1_000_000


def _accepted_event() -> TurnOutputEvent:
    return TurnOutputEvent(
        event_id=1,
        job_id="gen_1",
        run_id="run_1",
        turn_no=1,
        event_type="accepted",
        payload={"status": "PENDING"},
    )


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
    _commit_claimed_job(store, job_id, claim, text="반가워요.")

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

    assert first.status_code == 202 and second.status_code == 409
    assert second.json()["detail"]["error"]["code"] == "GENERATION_IN_PROGRESS"
    assert store._repository.generation_job_for_run("run_1").tts_client_id == "cl_first"


def test_message_stream_rejects_before_enqueue_when_listener_is_unavailable(
    client, headers, store, monkeypatch
) -> None:
    monkeypatch.setattr(app_module, "_draft_stream_hub", FakeDraftHub(ready=False))

    response = client.post(
        "/v1/runs/run_1/messages:stream",
        json={"userMessage": "안녕", "clientMessageId": "m_1"},
        headers={**headers, "Accept": "text/event-stream"},
    )

    assert response.status_code == 503
    assert response.json()["detail"]["error"]["code"] == "DRAFT_STREAM_UNAVAILABLE"
    assert store._repository.generation_job_for_run("run_1") is None


def test_message_stream_subscribes_before_the_job_becomes_claimable(
    client, headers, store, monkeypatch, caplog
) -> None:
    caplog.set_level("INFO")
    hub = FakeDraftHub(ready=True)
    monkeypatch.setattr(app_module, "_draft_stream_hub", hub)
    original = store.accept_message

    def accept_and_publish(*args, **kwargs):
        assert hub.subscription_count("run_1") == 1
        accepted = original(*args, **kwargs)
        hub.publish(
            "run_1",
            DraftDelta(
                generation_job_id=accepted["generationJobId"],
                run_id="run_1",
                turn_no=1,
                draft_id="draft_a",
                seq=0,
                text="첫 delta",
                published_at_unix_ms=1_000,
            ),
        )
        _complete_job(store, accepted["generationJobId"], text="첫 delta")
        return accepted

    monkeypatch.setattr(store, "accept_message", accept_and_publish)

    response = client.post(
        "/v1/runs/run_1/messages:stream",
        json={"userMessage": "안녕", "clientMessageId": "m_1"},
        headers={**headers, "Accept": "text/event-stream"},
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.text.index("event: accepted") < response.text.index("event: draft_delta")
    assert response.text.index("event: draft_delta") < response.text.index("event: output_ready")
    operational = [
        json.loads(record.message)
        for record in caplog.records
        if record.message.startswith("{")
        and json.loads(record.message).get("event") == "generation.draft.first_yielded"
    ]
    assert len(operational) == 1
    assert operational[0]["role"] == "api"
    assert operational[0]["runId"] == "run_1"
    accepted = _parse_sse_frames(response.text)[0]
    assert operational[0]["jobId"] == accepted["data"]["generationJobId"]
    assert isinstance(operational[0]["latencyMs"], int)
    assert 0 <= operational[0]["latencyMs"] <= 86_400_000
    assert isinstance(operational[0]["transportLatencyMs"], int)
    assert 0 <= operational[0]["transportLatencyMs"] <= 86_400_000
    assert "첫 delta" not in json.dumps(operational, ensure_ascii=False)


def test_first_yield_transport_latency_clamps_future_timestamp(
    store: RunStore,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("INFO")
    monkeypatch.setattr(generation_sse_module, "time", _FixedSseClock)

    async def scenario() -> None:
        subscription = _TrackingSubscription()
        subscription._queue.put_nowait(
            DraftDelta(
                generation_job_id="gen_1",
                run_id="run_1",
                turn_no=1,
                draft_id="draft_a",
                seq=0,
                text="미리 도착한 조각",
                published_at_unix_ms=2_000,
            )
        )
        stream = live_generation_stream(
            request=_FixedDisconnectRequest(False),
            store=store,
            subscription=subscription,
            run_id="run_1",
            user_id="user_1",
            accepted_event=_accepted_event(),
            request_started=19.0,
            poll_seconds=60,
        )
        await anext(stream)
        await anext(stream)
        await stream.aclose()

    asyncio.run(scenario())
    operational = [
        json.loads(record.message) for record in caplog.records if record.message.startswith("{")
    ]
    assert operational == [
        {
            "schemaVersion": "rqc-ops-event-v1",
            "event": "generation.draft.first_yielded",
            "jobId": "gen_1",
            "latencyMs": 1_000,
            "role": "api",
            "runId": "run_1",
            "transportLatencyMs": 0,
        }
    ]


def test_first_yield_transport_latency_clamps_old_timestamp(
    store: RunStore,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("INFO")
    monkeypatch.setattr(generation_sse_module, "time", _OldTimestampSseClock)

    async def scenario() -> None:
        subscription = _TrackingSubscription()
        subscription._queue.put_nowait(
            DraftDelta(
                generation_job_id="gen_1",
                run_id="run_1",
                turn_no=1,
                draft_id="draft_a",
                seq=0,
                text="오래된 조각",
                published_at_unix_ms=1_000,
            )
        )
        stream = live_generation_stream(
            request=_FixedDisconnectRequest(False),
            store=store,
            subscription=subscription,
            run_id="run_1",
            user_id="user_1",
            accepted_event=_accepted_event(),
            request_started=19.0,
            poll_seconds=60,
        )
        await anext(stream)
        await anext(stream)
        await stream.aclose()

    asyncio.run(scenario())
    operational = [
        json.loads(record.message) for record in caplog.records if record.message.startswith("{")
    ]
    assert len(operational) == 1
    assert operational[0]["transportLatencyMs"] == 86_400_000


def test_first_yield_event_is_emitted_once_for_multiple_deltas(
    store: RunStore,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("INFO")
    monkeypatch.setattr(generation_sse_module, "time", _FixedSseClock)

    async def scenario() -> None:
        subscription = _TrackingSubscription()
        for seq in range(2):
            subscription._queue.put_nowait(
                DraftDelta(
                    generation_job_id="gen_1",
                    run_id="run_1",
                    turn_no=1,
                    draft_id="draft_a",
                    seq=seq,
                    text=f"조각 {seq}",
                    published_at_unix_ms=1_000 + seq,
                )
            )
        stream = live_generation_stream(
            request=_FixedDisconnectRequest(False),
            store=store,
            subscription=subscription,
            run_id="run_1",
            user_id="user_1",
            accepted_event=_accepted_event(),
            request_started=19.0,
            poll_seconds=60,
        )
        await anext(stream)
        await anext(stream)
        await anext(stream)
        await stream.aclose()

    asyncio.run(scenario())
    operational = [
        json.loads(record.message)
        for record in caplog.records
        if record.message.startswith("{")
        and json.loads(record.message).get("event") == "generation.draft.first_yielded"
    ]
    assert len(operational) == 1


def test_live_draft_has_no_sse_id_and_output_ready_is_the_last_durable_frame(
    client, headers, store, monkeypatch
) -> None:
    hub = FakeDraftHub(ready=True)
    monkeypatch.setattr(app_module, "_draft_stream_hub", hub)
    factories = (
        lambda job_id: DraftDelta(
            generation_job_id=job_id,
            run_id="run_1",
            turn_no=1,
            draft_id="draft_a",
            seq=0,
            text="안녕",
            published_at_unix_ms=1_000,
        ),
        lambda job_id: DraftDelta(
            generation_job_id=job_id,
            run_id="run_1",
            turn_no=1,
            draft_id="draft_a",
            seq=1,
            text="하세요.",
            published_at_unix_ms=1_001,
        ),
    )
    monkeypatch.setattr(
        store,
        "accept_message",
        _streaming_acceptor(
            store,
            hub,
            factories,
            final_text="안녕하세요.",
            late_item_factories=(
                lambda job_id: DraftDelta(
                    generation_job_id=job_id,
                    run_id="run_1",
                    turn_no=1,
                    draft_id="draft_a",
                    seq=1,
                    text="늦은 조각",
                    published_at_unix_ms=1_001,
                ),
            ),
        ),
    )

    response = client.post(
        "/v1/runs/run_1/messages:stream",
        json={"userMessage": "안녕", "clientMessageId": "m_1"},
        headers={**headers, "Accept": "text/event-stream"},
    )
    frames = _parse_sse_frames(response.text)
    accepted = frames[0]
    drafts = [frame for frame in frames if frame["event"] == "draft_delta"]
    ready = frames[-1]

    assert accepted["id"].isdigit()
    assert len(drafts) == 2
    assert all("id" not in frame for frame in drafts)
    assert ready["event"] == "output_ready"
    assert ready["id"].isdigit()
    assert hub.last_subscription is not None
    assert hub.last_subscription.closed is True


def test_message_stream_suppresses_duplicate_stale_and_replaced_draft_deltas(
    client, headers, store, monkeypatch
) -> None:
    hub = FakeDraftHub(ready=True)
    monkeypatch.setattr(app_module, "_draft_stream_hub", hub)

    def delta(job_id: str, draft_id: str, seq: int, text: str) -> DraftDelta:
        return DraftDelta(
            generation_job_id=job_id,
            run_id="run_1",
            turn_no=1,
            draft_id=draft_id,
            seq=seq,
            text=text,
            published_at_unix_ms=1_000 + seq,
        )

    factories = (
        lambda job_id: delta(job_id, "draft_a", 0, "A0"),
        lambda job_id: delta(job_id, "draft_a", 0, "A0 duplicate"),
        lambda job_id: delta(job_id, "draft_a", 1, "A1"),
        lambda job_id: delta(job_id, "draft_a", 0, "A0 stale"),
        lambda job_id: delta(job_id, "draft_b", 0, "B0"),
        lambda job_id: delta(job_id, "draft_a", 2, "A2 late"),
        lambda job_id: delta(job_id, "draft_b", 1, "B1"),
    )
    monkeypatch.setattr(
        store,
        "accept_message",
        _streaming_acceptor(store, hub, factories, final_text="확정 응답."),
    )

    response = client.post(
        "/v1/runs/run_1/messages:stream",
        json={"userMessage": "안녕", "clientMessageId": "m_1"},
        headers={**headers, "Accept": "text/event-stream"},
    )

    drafts = [
        frame["data"]["text"]
        for frame in _parse_sse_frames(response.text)
        if frame["event"] == "draft_delta"
    ]
    assert drafts == ["A0", "A1", "B0", "B1"]


def test_explicit_draft_reset_suppresses_late_old_delta_then_accepts_new_draft(
    client, headers, store, monkeypatch
) -> None:
    hub = FakeDraftHub(ready=True)
    monkeypatch.setattr(app_module, "_draft_stream_hub", hub)
    factories = (
        lambda job_id: DraftDelta(
            generation_job_id=job_id,
            run_id="run_1",
            turn_no=1,
            draft_id="draft_a",
            seq=0,
            text="A0",
            published_at_unix_ms=1_000,
        ),
        lambda job_id: DraftReset(
            generation_job_id=job_id,
            run_id="run_1",
            turn_no=1,
            discarded_draft_id="draft_a",
            reason_code=DraftResetReason.GENERATION_RETRY,
            published_at_unix_ms=1_001,
        ),
        lambda job_id: DraftDelta(
            generation_job_id=job_id,
            run_id="run_1",
            turn_no=1,
            draft_id="draft_a",
            seq=1,
            text="late A1",
            published_at_unix_ms=1_002,
        ),
        lambda job_id: DraftDelta(
            generation_job_id=job_id,
            run_id="run_1",
            turn_no=1,
            draft_id="draft_b",
            seq=0,
            text="B0",
            published_at_unix_ms=1_003,
        ),
        lambda job_id: DraftDelta(
            generation_job_id=job_id,
            run_id="run_1",
            turn_no=1,
            draft_id="draft_b",
            seq=1,
            text="B1",
            published_at_unix_ms=1_004,
        ),
    )
    monkeypatch.setattr(
        store,
        "accept_message",
        _streaming_acceptor(store, hub, factories, final_text="확정 응답."),
    )

    response = client.post(
        "/v1/runs/run_1/messages:stream",
        json={"userMessage": "안녕", "clientMessageId": "m_1"},
        headers={**headers, "Accept": "text/event-stream"},
    )
    frames = _parse_sse_frames(response.text)
    drafts = [frame["data"]["text"] for frame in frames if frame["event"] == "draft_delta"]

    assert drafts == ["A0", "B0", "B1"]
    assert [frame["event"] for frame in frames] == [
        "accepted",
        "draft_delta",
        "draft_reset",
        "draft_delta",
        "draft_delta",
        "sentence",
        "output_ready",
    ]
    assert frames[2]["data"]["reasonCode"] == "GENERATION_RETRY"


def test_draft_seq_gap_emits_one_stream_reset_and_stops_live_delivery(
    client, headers, store, monkeypatch
) -> None:
    hub = FakeDraftHub(ready=True)
    monkeypatch.setattr(app_module, "_draft_stream_hub", hub)
    factories = (
        lambda job_id: DraftDelta(
            generation_job_id=job_id,
            run_id="run_1",
            turn_no=1,
            draft_id="draft_a",
            seq=0,
            text="A0",
            published_at_unix_ms=1_000,
        ),
        lambda job_id: DraftDelta(
            generation_job_id=job_id,
            run_id="run_1",
            turn_no=1,
            draft_id="draft_a",
            seq=2,
            text="A2 gap",
            published_at_unix_ms=1_002,
        ),
        lambda job_id: DraftDelta(
            generation_job_id=job_id,
            run_id="run_1",
            turn_no=1,
            draft_id="draft_a",
            seq=3,
            text="A3 late",
            published_at_unix_ms=1_003,
        ),
    )
    monkeypatch.setattr(
        store,
        "accept_message",
        _streaming_acceptor(store, hub, factories, final_text="확정 응답."),
    )

    response = client.post(
        "/v1/runs/run_1/messages:stream",
        json={"userMessage": "안녕", "clientMessageId": "m_1"},
        headers={**headers, "Accept": "text/event-stream"},
    )
    frames = _parse_sse_frames(response.text)

    assert [frame["event"] for frame in frames] == [
        "accepted",
        "draft_delta",
        "draft_reset",
        "sentence",
        "output_ready",
    ]
    assert frames[2]["data"]["reasonCode"] == "STREAM_GAP"


def test_message_stream_emits_matching_failed_terminal_last_and_drops_late_draft(
    client, headers, store, monkeypatch
) -> None:
    hub = FakeDraftHub(ready=True)
    monkeypatch.setattr(app_module, "_draft_stream_hub", hub)
    original = store.accept_message

    def accept_and_fail(*args, **kwargs):
        assert hub.subscription_count("run_1") == 1
        accepted = original(*args, **kwargs)
        job_id = accepted["generationJobId"]
        hub.publish(
            "run_1",
            DraftDelta(
                generation_job_id=job_id,
                run_id="run_1",
                turn_no=1,
                draft_id="draft_a",
                seq=0,
                text="실패 전 조각",
                published_at_unix_ms=1_000,
            ),
        )
        _fail_job(store, job_id)
        hub.publish(
            "run_1",
            DraftDelta(
                generation_job_id=job_id,
                run_id="run_1",
                turn_no=1,
                draft_id="draft_a",
                seq=0,
                text="실패 뒤 늦은 조각",
                published_at_unix_ms=1_000,
            ),
        )
        return accepted

    monkeypatch.setattr(store, "accept_message", accept_and_fail)

    response = client.post(
        "/v1/runs/run_1/messages:stream",
        json={"userMessage": "안녕", "clientMessageId": "m_1"},
        headers={**headers, "Accept": "text/event-stream"},
    )
    frames = _parse_sse_frames(response.text)

    assert [frame["event"] for frame in frames] == [
        "accepted",
        "draft_delta",
        "failed",
    ]
    assert frames[-1]["id"].isdigit()
    assert hub.last_subscription is not None
    assert hub.last_subscription.closed is True


def test_live_generation_stream_closes_subscription_on_disconnect(store: RunStore) -> None:
    async def scenario() -> None:
        subscription = _TrackingSubscription()
        frames = [
            frame
            async for frame in live_generation_stream(
                request=_FixedDisconnectRequest(True),
                store=store,
                subscription=subscription,
                run_id="run_1",
                user_id="user_1",
                accepted_event=_accepted_event(),
                request_started=0.0,
                poll_seconds=60,
            )
        ]

        assert len(frames) == 1
        assert "event: accepted" in frames[0]
        assert subscription.closed is True
        assert subscription.get_calls == 0

    asyncio.run(scenario())


def test_live_generation_stream_closes_subscription_when_cancelled_after_accepted(
    store: RunStore,
) -> None:
    async def scenario() -> None:
        subscription = _TrackingSubscription()
        stream = live_generation_stream(
            request=_FixedDisconnectRequest(False),
            store=store,
            subscription=subscription,
            run_id="run_1",
            user_id="user_1",
            accepted_event=_accepted_event(),
            request_started=0.0,
            poll_seconds=60,
        )

        first = await anext(stream)
        assert "event: accepted" in first
        await stream.aclose()
        assert subscription.closed is True

    asyncio.run(scenario())


def test_get_replay_ignores_stale_failed_attempt_and_closes_on_current_ready(
    client: TestClient, headers: dict[str, str], store: RunStore
) -> None:
    repository = store._repository
    first = repository.start_generation_attempt(
        "run_1",
        "m_retry",
        "hello",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=None,
        lease_seconds=30,
    )
    repository.fail_generation(
        first.job.job_id, error_code="PROVIDER_TIMEOUT", retryable=True, message="", claim_attempt=1
    )
    second = repository.start_generation_attempt(
        "run_1",
        "m_retry",
        "hello",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=None,
        lease_seconds=30,
    )
    before = repository.load_run("run_1")
    after = ChapterRuntime().commit_dialogue(
        before.snapshot, user_message="hello", character_dialogue="current"
    )
    repository.commit_generation_text(
        second.job.job_id,
        before=before.snapshot,
        after=after,
        expected_state_version=before.state_version,
        claim_attempt=2,
        segments=(TextSegment("s-current", "current"),),
    )

    with client.stream("GET", "/v1/runs/run_1/events", headers=headers) as response:
        body = "".join(response.iter_text())
    assert response.status_code == 200
    assert "event: failed" not in body
    assert '"attempt":2' in body
    assert "event: output_ready" in body


def test_stream_gap_resets_draft_then_waits_for_durable_final(
    client, headers, store, monkeypatch
) -> None:
    hub = FakeDraftHub(ready=True)
    monkeypatch.setattr(app_module, "_draft_stream_hub", hub)
    factories = (
        lambda job_id: DraftDelta(
            generation_job_id=job_id,
            run_id="run_1",
            turn_no=1,
            draft_id="draft_a",
            seq=0,
            text="일부",
            published_at_unix_ms=1_000,
        ),
        lambda _job_id: DraftStreamGap(discarded_draft_id="draft_a"),
    )
    monkeypatch.setattr(
        store,
        "accept_message",
        _streaming_acceptor(store, hub, factories, final_text="확정 응답."),
    )

    response = client.post(
        "/v1/runs/run_1/messages:stream",
        json={"userMessage": "안녕", "clientMessageId": "m_1"},
        headers={**headers, "Accept": "text/event-stream"},
    )

    assert "event: draft_reset" in response.text
    assert '"reasonCode":"STREAM_GAP"' in response.text
    assert response.text.index("event: draft_reset") < response.text.index("event: output_ready")


def test_event_stream_maps_accepted_pending_to_generating(
    client: TestClient, headers: dict[str, str], store: RunStore
) -> None:
    """Catch accepted events that leak the worker PENDING token."""
    job = store._repository.enqueue_generation("run_1", "m_1", "안녕")
    claim = store._repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]
    _commit_claimed_job(store, job.job_id, claim, text="반가워요.")

    response = client.get("/v1/runs/run_1/events", headers=headers)
    accepted = next(
        json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")
    )

    assert "event: accepted" in response.text
    assert accepted["status"] == "GENERATING"
    stored = store._repository.generation_events_after("run_1", after_event_id=0)[0]
    assert stored.payload == {"status": "GENERATING", "attempt": 1, "executionMode": "worker"}


def test_get_event_stream_keeps_numeric_durable_ids_and_terminal_close(
    client, headers, store
) -> None:
    job = store._repository.enqueue_generation("run_1", "m_1", "안녕")
    claim = store._repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]
    _commit_claimed_job(store, job.job_id, claim, text="반가워요.")

    body = client.get("/v1/runs/run_1/events", headers=headers).text

    assert "id: 1\nevent: accepted" in body
    assert "event: sentence" in body
    assert "event: output_ready" in body
    assert "event: audio" not in body
    assert "event: video" not in body
    assert body.index("event: sentence") < body.index("event: output_ready")
    assert '"executionMode":"worker"' in body


def test_event_stream_replays_after_last_event_id(
    client: TestClient, headers: dict[str, str], store: RunStore
) -> None:
    """Catch reconnects that replay already acknowledged durable events."""
    job = store._repository.enqueue_generation("run_1", "m_1", "안녕")
    claim = store._repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]
    _commit_claimed_job(store, job.job_id, claim, text="반가워요.")

    response = client.get(
        "/v1/runs/run_1/events",
        headers={**headers, "Last-Event-ID": "1"},
    )

    assert response.status_code == 200
    assert "id: 1" not in response.text
    assert "event: accepted" not in response.text
    assert "event: sentence" in response.text
    assert "event: output_ready" in response.text
    assert "event: audio" not in response.text
    assert "event: video" not in response.text
    assert '"attempt":1' in response.text
    assert f'"generationJobId":"{job.job_id}"' in response.text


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
    _commit_claimed_job(store, job.job_id, claim, text="반가워요.")
    thread.join(timeout=2)

    assert not thread.is_alive()
    body = response["value"].text
    assert "event: accepted" in body
    assert "event: output_ready" in body


def test_event_stream_replays_sentence_audio_and_video_before_ready(
    client: TestClient, headers: dict[str, str], store: RunStore
) -> None:
    """Catch a stream that hides incremental sentences behind the terminal ready event."""
    job = store._repository.enqueue_generation("run_1", "m_1", "안녕")
    claim = store._repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]
    _commit_claimed_job(store, job.job_id, claim, text="반가워요.")

    response = client.get("/v1/runs/run_1/events", headers=headers)

    assert response.status_code == 200
    body = response.text
    assert "event: sentence" in body
    assert "event: audio" not in body
    assert "event: video" not in body
    assert body.index("event: sentence") < body.index("event: output_ready")
    assert not hasattr(store._repository, "claim_presentation_jobs")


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


@pytest.mark.parametrize(
    "status",
    [GenerationStatus.READY, GenerationStatus.FAILED, GenerationStatus.GENERATING_TEXT],
)
def test_inline_http_rejects_different_text_reuse_in_every_existing_state(
    monkeypatch: pytest.MonkeyPatch,
    client: TestClient,
    headers: dict[str, str],
    status: GenerationStatus,
) -> None:
    job = GenerationJob(
        "job",
        "run_1",
        1,
        "m_1",
        "original text",
        status,
        1,
        execution_mode=GenerationExecutionMode.INLINE,
        last_error_retryable=False if status is GenerationStatus.FAILED else None,
    )

    class Repo:
        def generation_job_for_message(self, *_args):
            return job

    class Calls:
        async def run(self, operation, *args, **kwargs):
            return operation(*args, **kwargs)

    class Capacity:
        async def acquire(self):
            raise AssertionError("idempotency rejection acquired capacity")

    service = InlineGenerationService(
        Repo(),
        text=object(),
        capacity=Capacity(),
        calls=Calls(),
        lease_seconds=10,
        provider_timeout_seconds=5,
    )
    monkeypatch.setattr(app_module, "_inline_generation", service)
    monkeypatch.setattr(
        app_module.RuntimeSettings,
        "from_env",
        classmethod(
            lambda cls: SimpleNamespace(
                generation_execution_mode=GenerationExecutionMode.INLINE,
                text_only_beta=False,
            )
        ),
    )

    response = client.post(
        "/v1/runs/run_1/messages:stream",
        json={"userMessage": "different text", "clientMessageId": "m_1"},
        headers=headers,
    )

    assert response.status_code == 409
    assert response.json()["detail"]["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"


def test_finalize_is_rejected_while_text_is_committed(
    client: TestClient, headers: dict[str, str], store: RunStore
) -> None:
    """Catch finalization crossing the TEXT_COMMITTED boundary."""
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


def test_message_is_rejected_while_text_is_committed(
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


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"clientMessageId": "   "},
        {"clientMessageId": "x" * 129},
        {"clientMessageId": "opening", "ttsClientId": "   "},
        {"clientMessageId": "opening", "ttsClientId": "x" * 129},
        {"clientMessageId": "opening", "userMessage": "fabricated user turn"},
    ],
)
def test_opening_stream_body_rejects_missing_blank_long_and_user_message_fields(
    client: TestClient,
    headers: dict[str, str],
    payload: dict[str, str],
) -> None:
    response = client.post(
        "/v1/runs/run_1/opening:stream",
        json=payload,
        headers=headers,
    )

    assert response.status_code == 422


def test_opening_stream_inline_emits_turn_zero_generated_source(
    client: TestClient,
    headers: dict[str, str],
    store: RunStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _create_empty_opening_run(store)
    text = _InlineOpeningText(store)
    service = InlineGenerationService(
        store._repository,
        text=text,
        capacity=_InlineCapacity(),
        calls=_InlineCalls(),
        lease_seconds=30,
        provider_timeout_seconds=5,
    )
    monkeypatch.setattr(app_module, "_inline_generation", service)
    monkeypatch.setattr(
        app_module.RuntimeSettings,
        "from_env",
        classmethod(
            lambda cls: SimpleNamespace(
                generation_execution_mode=GenerationExecutionMode.INLINE,
                text_only_beta=False,
            )
        ),
    )

    response = client.post(
        "/v1/runs/run_opening/opening:stream",
        json={"clientMessageId": "opening-inline"},
        headers={**headers, "Accept": "text/event-stream"},
    )
    frames = _parse_sse_frames(response.text)

    assert response.status_code == 200
    assert frames[0]["event"] == "accepted"
    assert frames[-1]["event"] == "output_ready"
    assert all(frame["data"]["turnNo"] == 0 for frame in frames)
    assert frames[-1]["data"]["source"] == "generated"
    assert text.calls == 1


def test_opening_stream_worker_subscribes_and_replays_turn_zero_durably(
    client: TestClient,
    headers: dict[str, str],
    store: RunStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _create_empty_opening_run(store)
    hub = FakeDraftHub(ready=True)
    monkeypatch.setattr(app_module, "_draft_stream_hub", hub)
    original = store.accept_opening

    def accept_and_complete(*args, **kwargs):
        assert hub.subscription_count("run_opening") == 1
        accepted = original(*args, **kwargs)
        job_id = accepted["generationJobId"]
        hub.publish(
            "run_opening",
            DraftDelta(
                generation_job_id=job_id,
                run_id="run_opening",
                turn_no=0,
                draft_id="opening-draft",
                seq=0,
                text="처음 만나서 ",
                published_at_unix_ms=1_000,
            ),
        )
        _commit_opening_job(store, job_id, text="처음 만나서 반가워.")
        return accepted

    monkeypatch.setattr(store, "accept_opening", accept_and_complete)
    monkeypatch.setattr(
        app_module.RuntimeSettings,
        "from_env",
        classmethod(
            lambda cls: SimpleNamespace(
                generation_execution_mode=GenerationExecutionMode.WORKER,
                text_only_beta=False,
            )
        ),
    )

    response = client.post(
        "/v1/runs/run_opening/opening:stream",
        json={"clientMessageId": "opening-worker"},
        headers={**headers, "Accept": "text/event-stream"},
    )
    frames = _parse_sse_frames(response.text)

    assert response.status_code == 200
    assert [frame["event"] for frame in frames] == [
        "accepted",
        "draft_delta",
        "sentence",
        "output_ready",
    ]
    assert all(frame["data"]["turnNo"] == 0 for frame in frames)
    assert frames[-1]["data"]["source"] == "generated"

    replay = client.get("/v1/runs/run_opening/events", headers=headers)
    replay_frames = _parse_sse_frames(replay.text)
    assert replay_frames[-1]["data"]["source"] == "generated"


def test_opening_stream_hides_another_users_run(
    client: TestClient,
    store: RunStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(app_module, "_draft_stream_hub", FakeDraftHub(ready=True))

    response = client.post(
        "/v1/runs/run_1/opening:stream",
        json={"clientMessageId": "opening"},
        headers={"X-User-Id": "other-user"},
    )

    assert response.status_code == 404
    assert store._repository.opening_generation_job("run_1") is None


def test_opening_stream_rejects_tts_in_text_only_beta(
    client: TestClient,
    headers: dict[str, str],
    store: RunStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(app_module, "_draft_stream_hub", FakeDraftHub(ready=True))
    monkeypatch.setattr(
        app_module.RuntimeSettings,
        "from_env",
        classmethod(
            lambda cls: SimpleNamespace(
                generation_execution_mode=GenerationExecutionMode.WORKER,
                text_only_beta=True,
            )
        ),
    )

    response = client.post(
        "/v1/runs/run_1/opening:stream",
        json={"clientMessageId": "opening", "ttsClientId": "voice-channel"},
        headers=headers,
    )

    assert response.status_code == 422
    assert response.json()["detail"]["error"]["code"] == "TTS_DISABLED"
    assert store._repository.opening_generation_job("run_1") is None


def test_opening_stream_same_and_different_keys_replay_one_pinned_singleton(
    client: TestClient,
    headers: dict[str, str],
    store: RunStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(app_module, "_draft_stream_hub", FakeDraftHub(ready=True))

    first = client.post(
        "/v1/runs/run_1/opening:stream",
        json={"clientMessageId": "opening-first"},
        headers=headers,
    )
    same = client.post(
        "/v1/runs/run_1/opening:stream",
        json={"clientMessageId": "opening-first"},
        headers=headers,
    )
    different = client.post(
        "/v1/runs/run_1/opening:stream",
        json={"clientMessageId": "opening-second"},
        headers=headers,
    )

    frames = [_parse_sse_frames(response.text) for response in (first, same, different)]
    assert all(response.status_code == 200 for response in (first, same, different))
    assert {items[-1]["data"]["generationJobId"] for items in frames} == {
        frames[0][-1]["data"]["generationJobId"]
    }
    # 저작 첫 마디는 준비된 턴이다 — 매 요청이 `accepted` 없이 `output_ready` 하나로 끝난다.
    assert all([frame["event"] for frame in items] == ["output_ready"] for items in frames)
    authored = store._ctx.content_repository.run_content(
        character_uid=OTHER_ACTIVE_CHARACTER_UID, chapter_uid=OTHER_ACTIVE_CH1_UID
    ).chapter.definition.opening
    for items in frames:
        data = items[-1]["data"]
        assert data["source"] == "pinned"
        assert data["turnNo"] == 0
        assert data["executionMode"] == "worker"
        assert data["openingAssetId"] == authored.opening_asset_id
        assert [segment["text"] for segment in data["segments"]] == [
            segment.text for segment in character_text_segments(authored.text)
        ]
    assert not hasattr(store._repository, "claim_presentation_jobs")


def test_opening_stream_active_job_blocks_ordinary_message(
    client: TestClient,
    headers: dict[str, str],
    store: RunStore,
) -> None:
    _create_empty_opening_run(store)
    store.accept_opening(
        "run_opening",
        user_id="user_1",
        client_message_id="opening-active",
    )

    response = client.post(
        "/v1/runs/run_opening/messages",
        json={"userMessage": "일반 메시지", "clientMessageId": "ordinary"},
        headers=headers,
    )

    assert response.status_code == 409
    assert response.json()["detail"]["error"]["code"] == "GENERATION_IN_PROGRESS"


def test_ordinary_message_remains_allowed_when_opening_has_not_started(
    client: TestClient,
    headers: dict[str, str],
    store: RunStore,
) -> None:
    _create_empty_opening_run(store)

    response = client.post(
        "/v1/runs/run_opening/messages",
        json={"userMessage": "일반 메시지", "clientMessageId": "ordinary"},
        headers=headers,
    )

    assert response.status_code == 202
    assert store._repository.opening_generation_job("run_opening") is None


def test_opening_stream_returns_window_closed_after_ordinary_turn_commits(
    client: TestClient,
    headers: dict[str, str],
    store: RunStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _create_empty_opening_run(store)
    _commit_ordinary_turn(store, "run_opening")
    monkeypatch.setattr(app_module, "_draft_stream_hub", FakeDraftHub(ready=True))

    response = client.post(
        "/v1/runs/run_opening/opening:stream",
        json={"clientMessageId": "opening-too-late"},
        headers=headers,
    )

    assert response.status_code == 409
    error = response.json()["detail"]["error"]
    assert error["code"] == "OPENING_WINDOW_CLOSED"
    assert error["retryable"] is False
    assert store._repository.opening_generation_job("run_opening") is None


def test_opening_stream_retry_closes_when_ordinary_turn_commits_first(
    client: TestClient,
    headers: dict[str, str],
    store: RunStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _create_empty_opening_run(store)
    started = store.accept_opening(
        "run_opening",
        user_id="user_1",
        client_message_id="opening-retry",
    )
    claimed = store._repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]
    store._repository.fail_generation(
        claimed.job_id,
        error_code="PROVIDER_TIMEOUT",
        retryable=True,
        message="",
        claim_attempt=claimed.attempts,
    )
    _commit_ordinary_turn(store, "run_opening")
    monkeypatch.setattr(app_module, "_draft_stream_hub", FakeDraftHub(ready=True))

    response = client.post(
        "/v1/runs/run_opening/opening:stream",
        json={"clientMessageId": "opening-retry"},
        headers=headers,
    )

    assert response.status_code == 409
    assert response.json()["detail"]["error"]["code"] == "OPENING_WINDOW_CLOSED"
    job = store._repository.opening_generation_job("run_opening")
    assert job is not None
    assert job.job_id == started["generationJobId"]
    assert job.attempts == 1


def test_generation_result_returns_pending_message_snapshot(
    client: TestClient, headers: dict[str, str]
) -> None:
    accepted = client.post(
        "/v1/runs/run_1/messages",
        json={"userMessage": "  오래 기억할 말  ", "clientMessageId": "m_lookup_pending"},
        headers=headers,
    ).json()
    response = client.get(
        "/v1/runs/run_1/messages/m_lookup_pending/generation", headers=headers
    )
    assert response.status_code == 200
    assert response.json() == {
        "runId": "run_1",
        "clientMessageId": "m_lookup_pending",
        "generationJobId": accepted["generationJobId"],
        "turnNo": 1,
        "attempt": 1,
        "executionMode": "worker",
        "status": "generating",
        "userMessage": "오래 기억할 말",
        "terminal": None,
    }


def test_generation_result_returns_terminal_segments_in_committed_order(
    client: TestClient, headers: dict[str, str], store: RunStore
) -> None:
    accepted = client.post(
        "/v1/runs/run_1/messages",
        json={"userMessage": "대답해 줘", "clientMessageId": "m_lookup_ready"},
        headers=headers,
    ).json()
    claim = store._repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]
    before = store._repository.load_run("run_1")
    after = ChapterRuntime().commit_dialogue(
        before.snapshot, user_message=claim.user_text, character_dialogue="첫 문장. 둘째 문장."
    )
    store._repository.commit_generation_text(
        claim.job_id,
        before=before.snapshot,
        after=after,
        expected_state_version=before.state_version,
        claim_attempt=claim.attempts,
        segments=(TextSegment("s-first", "첫 문장."), TextSegment("s-second", "둘째 문장.")),
    )
    body = client.get(
        "/v1/runs/run_1/messages/m_lookup_ready/generation", headers=headers
    ).json()
    assert body["generationJobId"] == accepted["generationJobId"]
    assert body["status"] == "ready"
    assert body["userMessage"] == "대답해 줘"
    assert body["terminal"]["eventType"] == "output_ready"
    assert body["terminal"]["data"] == {
        "attempt": 1,
        "turnNo": 1,
        "segments": [
            {"segmentId": "s-first", "text": "첫 문장."},
            {"segmentId": "s-second", "text": "둘째 문장."},
        ],
    }
    assert isinstance(body["terminal"]["eventId"], int)


def test_generation_result_returns_exact_failure_payload(
    client: TestClient, headers: dict[str, str], store: RunStore
) -> None:
    client.post(
        "/v1/runs/run_1/messages",
        json={"userMessage": "실패할 말", "clientMessageId": "m_lookup_failed"},
        headers=headers,
    )
    claim = store._repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]
    store._repository.fail_generation(
        claim.job_id,
        error_code="PROVIDER_UNAVAILABLE",
        retryable=True,
        message="redacted",
        claim_attempt=claim.attempts,
    )
    body = client.get(
        "/v1/runs/run_1/messages/m_lookup_failed/generation", headers=headers
    ).json()
    assert body["status"] == "failed"
    assert body["terminal"]["eventType"] == "failed"
    assert body["terminal"]["data"] == {
        "errorCode": "PROVIDER_UNAVAILABLE",
        "retryable": True,
        "attempt": 1,
    }


def test_generation_result_hides_foreign_and_unknown_messages(
    client: TestClient, headers: dict[str, str]
) -> None:
    client.post(
        "/v1/runs/run_1/messages",
        json={"userMessage": "비밀", "clientMessageId": "m_private"},
        headers=headers,
    )
    foreign = client.get(
        "/v1/runs/run_1/messages/m_private/generation",
        headers={"X-User-Id": "other-user"},
    )
    unknown = client.get(
        "/v1/runs/run_1/messages/m_missing/generation", headers=headers
    )
    assert foreign.status_code == 404
    assert unknown.status_code == 404


def test_generation_result_replays_persisted_terminal_time(
    client: TestClient, headers: dict[str, str], store: RunStore
) -> None:
    client.post(
        "/v1/runs/run_1/messages",
        json={"userMessage": "시간을 남겨", "clientMessageId": "m_lookup_time"},
        headers=headers,
    )
    claim = store._repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]
    _commit_claimed_job(store, claim.job_id, claim, text="남겼어.")
    path = "/v1/runs/run_1/messages/m_lookup_time/generation"
    first = client.get(path, headers=headers).json()
    second = client.get(path, headers=headers).json()
    occurred_at = first["terminal"]["occurredAt"]
    assert second["terminal"]["occurredAt"] == occurred_at
    assert datetime.fromisoformat(occurred_at).tzinfo == UTC


def test_generation_result_does_not_hydrate_the_run_cache(
    client: TestClient,
    headers: dict[str, str],
    store: RunStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Catch the bounded result GET regressing to whole-run rehydration."""

    accepted = client.post(
        "/v1/runs/run_1/messages",
        json={"userMessage": "캐시에 넣지 마", "clientMessageId": "m_thin_lookup"},
        headers=headers,
    ).json()
    cold_store = RunStore(
        pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()),
        content_repository=store._content_repository,
        repository=store._repository,
    )
    monkeypatch.setattr(app_module, "_store", cold_store)

    response = client.get(
        "/v1/runs/run_1/generation",
        params={"clientMessageId": "m_thin_lookup"},
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["generationJobId"] == accepted["generationJobId"]
    assert cold_store._runs == {}
    assert len(cold_store._pipelines) == 0


@pytest.mark.parametrize(
    "client_message_id",
    ["path/segment", ".", "..", "percent%value", "space value"],
)
def test_generation_result_query_round_trips_accepted_message_ids(
    client: TestClient,
    headers: dict[str, str],
    client_message_id: str,
) -> None:
    accepted = client.post(
        "/v1/runs/run_1/messages",
        json={"userMessage": "그대로 찾아줘", "clientMessageId": client_message_id},
        headers=headers,
    )
    assert accepted.status_code == 202

    response = client.get(
        "/v1/runs/run_1/generation",
        params={"clientMessageId": client_message_id},
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["clientMessageId"] == client_message_id
