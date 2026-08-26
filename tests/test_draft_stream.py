from __future__ import annotations

import json
from dataclasses import dataclass, field

import pytest

from relationship_quest_chat.chat_generation_worker.draft_stream import DraftDeltaEmitter
from relationship_quest_chat.domain.draft_stream import (
    DraftDelta,
    DraftEvent,
    DraftReset,
    DraftResetReason,
    decode_draft_event,
    encode_draft_event,
)
from relationship_quest_chat.domain.turn_output import GenerationJob


def test_draft_delta_round_trips_the_exact_transport_contract() -> None:
    event = DraftDelta(
        generation_job_id="gen_1",
        run_id="run_1",
        turn_no=3,
        draft_id="draft_a",
        seq=0,
        text="안녕 👋",
        published_at_unix_ms=1_777_777_777_000,
    )

    encoded = encode_draft_event(event)

    assert json.loads(encoded) == {
        "schemaVersion": "rqc-draft-event-v1",
        "event": "draft_delta",
        "generationJobId": "gen_1",
        "runId": "run_1",
        "turnNo": 3,
        "draftId": "draft_a",
        "seq": 0,
        "text": "안녕 👋",
        "publishedAtUnixMs": 1_777_777_777_000,
    }
    assert decode_draft_event(encoded) == event


def test_draft_reset_round_trips_without_a_text_or_sse_cursor() -> None:
    event = DraftReset(
        generation_job_id="gen_1",
        run_id="run_1",
        turn_no=3,
        discarded_draft_id="draft_a",
        reason_code=DraftResetReason.GENERATION_RETRY,
        published_at_unix_ms=1_777_777_777_001,
    )

    payload = json.loads(encode_draft_event(event))

    assert payload["event"] == "draft_reset"
    assert payload["reasonCode"] == "GENERATION_RETRY"
    assert "text" not in payload
    assert "id" not in payload
    assert decode_draft_event(json.dumps(payload)) == event


@pytest.mark.parametrize(
    "payload",
    [
        "{}",
        '{"schemaVersion":"wrong","event":"draft_delta"}',
        '{"schemaVersion":"rqc-draft-event-v1","event":"unknown"}',
    ],
)
def test_decoder_rejects_unknown_or_incomplete_wire_payloads(payload: str) -> None:
    with pytest.raises(ValueError, match="draft event"):
        decode_draft_event(payload)


@dataclass
class RecordingPublisher:
    events: list[DraftEvent] = field(default_factory=list)
    failure: Exception | None = None

    def publish(self, event: DraftEvent) -> None:
        if self.failure is not None:
            raise self.failure
        self.events.append(event)


def _job() -> GenerationJob:
    return GenerationJob(
        job_id="gen_1",
        run_id="run_1",
        turn_no=3,
        client_message_id="message_1",
        user_text="사용자 입력",
    )


def test_emitter_publishes_each_small_provider_delta_immediately() -> None:
    publisher = RecordingPublisher()
    emitter = DraftDeltaEmitter(
        _job(),
        publisher,
        draft_id_factory=lambda: "draft_a",
        clock_ms=lambda: 1_000,
    )

    emitter.emit("안녕")
    emitter.emit("하세요.")

    assert [(event.seq, event.text) for event in publisher.events] == [
        (0, "안녕"),
        (1, "하세요."),
    ]
    assert {event.draft_id for event in publisher.events} == {"draft_a"}


def test_emitter_splits_utf8_payloads_without_breaking_unicode_or_seq() -> None:
    publisher = RecordingPublisher()
    emitter = DraftDeltaEmitter(
        _job(),
        publisher,
        max_payload_bytes=240,
        draft_id_factory=lambda: "draft_a",
        clock_ms=lambda: 1_000,
    )
    text = "🙂가" * 80

    emitter.emit(text)

    deltas = [event for event in publisher.events if isinstance(event, DraftDelta)]
    assert "".join(event.text for event in deltas) == text
    assert [event.seq for event in deltas] == list(range(len(deltas)))
    assert all(len(encode_draft_event(event).encode("utf-8")) <= 240 for event in deltas)


def test_emitter_keeps_the_final_event_within_limit_when_clock_size_changes() -> None:
    sizing_event = DraftDelta(
        generation_job_id="gen_1",
        run_id="run_1",
        turn_no=3,
        draft_id="draft_a",
        seq=0,
        text="a",
        published_at_unix_ms=999,
    )
    max_payload_bytes = len(encode_draft_event(sizing_event).encode("utf-8"))
    timestamps = iter((999, 1_000))
    publisher = RecordingPublisher()
    emitter = DraftDeltaEmitter(
        _job(),
        publisher,
        max_payload_bytes=max_payload_bytes,
        draft_id_factory=lambda: "draft_a",
        clock_ms=lambda: next(timestamps),
    )

    emitter.emit("a")

    assert len(publisher.events) == 1
    assert len(encode_draft_event(publisher.events[0]).encode("utf-8")) <= max_payload_bytes


def test_emitter_reset_discards_only_a_draft_that_was_published() -> None:
    publisher = RecordingPublisher()
    emitter = DraftDeltaEmitter(
        _job(), publisher, draft_id_factory=lambda: "draft_a", clock_ms=lambda: 1_000
    )

    emitter.reset(DraftResetReason.GENERATION_RETRY)
    emitter.emit("일부")
    emitter.reset(DraftResetReason.GENERATION_RETRY)

    assert [type(event) for event in publisher.events] == [DraftDelta, DraftReset]
    assert publisher.events[-1].discarded_draft_id == "draft_a"


def test_publish_failure_disables_draft_without_raising_into_generation() -> None:
    failures: list[Exception] = []
    publisher = RecordingPublisher(failure=RuntimeError("private database detail"))
    emitter = DraftDeltaEmitter(
        _job(),
        publisher,
        draft_id_factory=lambda: "draft_a",
        clock_ms=lambda: 1_000,
        on_publish_failure=failures.append,
    )

    emitter.emit("첫 조각")
    emitter.emit("두 번째 조각")

    assert len(failures) == 1
    assert emitter.enabled is False
